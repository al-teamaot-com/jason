from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from pathlib import Path
import sqlite3
from typing import Any, Mapping, Callable
from uuid import uuid4

from .contracts import ArtifactReference, OrchestrationRequest, OrchestrationResult, OrchestrationStatus, ExecutionStage
from .execution_plan import ExecutionPlan


def intent_fingerprint(*, principal_id: str, organization_id: str, client_id: str | None, capability_name: str, arguments: Mapping[str, Any]) -> str:
    payload = {
        "principal_id": principal_id,
        "organization_id": organization_id,
        "client_id": client_id,
        "capability_name": capability_name,
        "arguments": arguments,
    }
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


# Compatibility alias retained for older callers/audit readers.
action_fingerprint = intent_fingerprint


@dataclass(frozen=True, slots=True)
class ApprovalReservation:
    approval_id: str
    intent_fingerprint: str
    idempotency_key: str
    request_id: str
    created: bool
    expires_at: datetime

    @property
    def action_fingerprint(self) -> str:
        return self.intent_fingerprint


@dataclass(frozen=True, slots=True)
class IntentCheck:
    intent_fingerprint: str
    replay_result: OrchestrationResult | None = None


@dataclass(frozen=True, slots=True)
class ExecutionPlanBinding:
    intent_fingerprint: str
    execution_plan_fingerprint: str


@dataclass(frozen=True, slots=True)
class SQLiteGovernedExecutionLedger:
    database_path: str
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

    def initialize(self) -> None:
        path = Path(self.database_path)
        if path.parent != Path("."):
            path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS governed_action_approvals (
              approval_id TEXT PRIMARY KEY,
              action_fingerprint TEXT NOT NULL UNIQUE,
              idempotency_key TEXT NOT NULL UNIQUE,
              principal_id TEXT NOT NULL, organization_id TEXT NOT NULL, client_id TEXT,
              capability_name TEXT NOT NULL, request_id TEXT NOT NULL, state TEXT NOT NULL,
              execution_id TEXT, correlation_id TEXT, result_json TEXT,
              created_at TEXT NOT NULL, expires_at TEXT NOT NULL, consumed_at TEXT, completed_at TEXT,
              intent_fingerprint TEXT, execution_plan_fingerprint TEXT,
              execution_plan_json TEXT, failure_reason TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_governed_action_state ON governed_action_approvals(state, expires_at);
            """)
            columns = {row["name"] for row in c.execute("PRAGMA table_info(governed_action_approvals)")}
            migrations = {
                "request_id": "TEXT NOT NULL DEFAULT ''",
                "intent_fingerprint": "TEXT",
                "execution_plan_fingerprint": "TEXT",
                "execution_plan_json": "TEXT",
                "failure_reason": "TEXT",
                "parent_approval_id": "TEXT",
                "approved_plan_fingerprint": "TEXT",
            }
            for name, ddl in migrations.items():
                if name not in columns:
                    c.execute(f"ALTER TABLE governed_action_approvals ADD COLUMN {name} {ddl}")
            c.execute(
                "UPDATE governed_action_approvals SET intent_fingerprint=action_fingerprint "
                "WHERE intent_fingerprint IS NULL OR intent_fingerprint=''"
            )

    def reserve_approval(self, *, principal_id: str, organization_id: str, client_id: str | None, capability_name: str, arguments: Mapping[str, Any], request_id: str, ttl_seconds: int = 300) -> ApprovalReservation:
        fp = intent_fingerprint(principal_id=principal_id, organization_id=organization_id, client_id=client_id, capability_name=capability_name, arguments=arguments)
        now = self.clock(); expires = now + timedelta(seconds=ttl_seconds)
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT * FROM governed_action_approvals WHERE action_fingerprint=?", (fp,)).fetchone()
            if row is not None:
                exp=datetime.fromisoformat(row['expires_at'])
                state=str(row['state'] or '')
                # A consumed approval represents an indeterminate provider mutation
                # until durable completion evidence exists. Never expire/delete that
                # claim merely to mint a fresh approval for the same action: doing so
                # could duplicate a provider side effect. Return the original binding
                # so the orchestrator fails closed and the caller can reconcile the
                # exact provider state through the governed recovery path.
                if state == 'consumed':
                    c.commit()
                    return ApprovalReservation(
                        row['approval_id'], fp, row['idempotency_key'],
                        row['request_id'], False, exp,
                    )
                if exp > now:
                    c.commit(); return ApprovalReservation(row['approval_id'], fp, row['idempotency_key'], row['request_id'], False, exp)
                c.execute("DELETE FROM governed_action_approvals WHERE action_fingerprint=?", (fp,))
            approval_id=f"approval_mcp_{uuid4().hex}"; idem=f"idem_mcp_action_{uuid4().hex}"
            c.execute(
                "INSERT INTO governed_action_approvals(approval_id,action_fingerprint,intent_fingerprint,idempotency_key,principal_id,organization_id,client_id,capability_name,request_id,state,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (approval_id,fp,fp,idem,principal_id,organization_id,client_id,capability_name,request_id,'reserved',now.isoformat(),expires.isoformat())
            )
            c.commit(); return ApprovalReservation(approval_id, fp, idem, request_id, True, expires)

    def reserve_approved_plan_step(self, *, approval_id: str, parent_approval_id: str,
            plan_fingerprint: str, request: OrchestrationRequest, expires_at: datetime) -> ApprovalReservation:
        """Reserve exact child intent after a verified plan decision; never grant authority.

        This uses the existing execution ledger and consumes through its normal
        concrete provider-plan checks. Different reviewed plan steps cannot collide
        with legacy action-only reservations or inherit their expired decisions.
        """
        import re
        if (not re.fullmatch(r'planstep-[0-9a-f]{64}',approval_id)
                or not parent_approval_id.startswith('planapproval-')
                or not re.fullmatch(r'[0-9a-f]{64}',plan_fingerprint)):
            raise ValueError('exact approved plan and child identifiers required')
        now=self.clock()
        if expires_at.tzinfo is None or now.tzinfo is None or expires_at<=now:
            raise PermissionError('approved plan step has expired')
        fp=intent_fingerprint(principal_id=request.principal_id,organization_id=request.organization_id,
            client_id=request.client_id,capability_name=request.capability_name,arguments=request.arguments)
        key=sha256((parent_approval_id+'|'+request.execution_id+'|'+plan_fingerprint+'|'+fp).encode()).hexdigest()
        idem='idem_plan_step_'+key
        unique_action='plan_step_'+key
        with self._connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT * FROM governed_action_approvals WHERE approval_id=?',(approval_id,)).fetchone()
            if row is not None:
                if (row['intent_fingerprint']!=fp or row['request_id']!=request.execution_id
                        or row['idempotency_key']!=idem or row['parent_approval_id']!=parent_approval_id
                        or row['approved_plan_fingerprint']!=plan_fingerprint
                        or datetime.fromisoformat(row['expires_at'])!=expires_at):
                    raise PermissionError('approved plan step reservation changed')
                c.commit()
                return ApprovalReservation(approval_id,fp,idem,request.execution_id,False,expires_at)
            c.execute(
                'INSERT INTO governed_action_approvals(approval_id,action_fingerprint,intent_fingerprint,'
                'idempotency_key,principal_id,organization_id,client_id,capability_name,request_id,state,'
                'created_at,expires_at,parent_approval_id,approved_plan_fingerprint) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (approval_id,unique_action,fp,idem,request.principal_id,request.organization_id,request.client_id,
                 request.capability_name,request.execution_id,'reserved',now.isoformat(),expires_at.isoformat(),
                 parent_approval_id,plan_fingerprint))
            c.commit()
            return ApprovalReservation(approval_id,fp,idem,request.execution_id,True,expires_at)

    def require_original_approved_plan(self, request: OrchestrationRequest) -> tuple[str, str]:
        """Read the exact parent Teams plan of an already reserved JKD step.

        This is not approval authority. It binds the executable child to the
        existing immutable parent and exact original plan fingerprint, without
        trusting an argument, browser value, or a guessed parent identifier.
        """
        row, _ = self._validated_row(request)
        parent = str(row["parent_approval_id"] or "")
        fingerprint = str(row["approved_plan_fingerprint"] or "")
        if (not re.fullmatch(r"planapproval-[A-Za-z0-9][A-Za-z0-9._:-]{7,114}", parent)
                or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
                or row["request_id"] != request.execution_id
                or not re.fullmatch(r"planstep-[0-9a-f]{64}", str(request.approval_id))
                or row["state"] not in {"reserved", "consumed"}):
            raise PermissionError("approved plan child has no exact canonical parent")
        expected = "planstep-" + sha256(
            (parent + "|" + request.execution_id + "|" + fingerprint).encode()
        ).hexdigest()
        if expected != request.approval_id:
            raise PermissionError("planstep child id not bound to original parent")
        return parent, fingerprint

    def check_intent(self, request: OrchestrationRequest) -> IntentCheck:
        row, fp = self._validated_row(request)
        if row['state'] == 'succeeded' and row['result_json']:
            return IntentCheck(fp, self._result_from_json(json.loads(row['result_json'])))
        if row['state'] != 'reserved':
            raise PermissionError("approval has already been consumed")
        return IntentCheck(fp, None)

    def authorize_execution_plan(self, request: OrchestrationRequest, plan: ExecutionPlan) -> ExecutionPlanBinding:
        if not request.approval_id:
            raise PermissionError("approval_id is required for approval-governed execution")
        fp = intent_fingerprint(
            principal_id=request.principal_id,
            organization_id=request.organization_id,
            client_id=request.client_id,
            capability_name=request.capability_name,
            arguments=request.arguments,
        )
        plan_fp = plan.fingerprint
        plan_json = json.dumps(plan.canonical_material(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        now = self.clock()
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT * FROM governed_action_approvals WHERE approval_id=?", (request.approval_id,)).fetchone()
            self._validate_row_values(row, request=request, fp=fp, now=now)
            if row['state'] != 'reserved':
                raise PermissionError("approval has already been consumed")
            c.execute(
                "UPDATE governed_action_approvals SET state='consumed',execution_id=?,correlation_id=?,consumed_at=?,execution_plan_fingerprint=?,execution_plan_json=? WHERE approval_id=? AND state='reserved'",
                (request.execution_id,request.correlation_id,now.isoformat(),plan_fp,plan_json,request.approval_id),
            )
            if c.total_changes != 1:
                raise PermissionError("approval has already been consumed")
            c.commit()
        return ExecutionPlanBinding(fp, plan_fp)

    def verify_execution_plan(self, request: OrchestrationRequest, plan: ExecutionPlan) -> ExecutionPlanBinding:
        if not request.approval_id:
            raise PermissionError("approval_id is required for approval-governed execution")
        fp = intent_fingerprint(
            principal_id=request.principal_id,
            organization_id=request.organization_id,
            client_id=request.client_id,
            capability_name=request.capability_name,
            arguments=request.arguments,
        )
        now=self.clock()
        with self._connect() as c:
            row=c.execute("SELECT * FROM governed_action_approvals WHERE approval_id=?", (request.approval_id,)).fetchone()
            self._validate_row_values(row, request=request, fp=fp, now=now)
            if row['state'] != 'consumed':
                raise PermissionError("approval is not in executable consumed state")
            expected=str(row['execution_plan_fingerprint'] or '')
            if not expected:
                raise PermissionError("approval has no authorized execution plan")
            if expected != plan.fingerprint:
                raise PermissionError("concrete execution plan does not match authorized execution plan")
            return ExecutionPlanBinding(fp, expected)

    # Compatibility method for callers that have not yet adopted concrete plans.
    # It intentionally cannot consume a new approval because that would recreate
    # the post-approval normalization gap.
    def begin(self, request: OrchestrationRequest) -> IntentCheck:
        return self.check_intent(request)

    def complete(self, request: OrchestrationRequest, result: OrchestrationResult) -> None:
        if not request.approval_id: return
        payload=self._result_to_json(result); now=self.clock().isoformat()
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE governed_action_approvals SET state='succeeded',result_json=?,completed_at=?,failure_reason=NULL WHERE approval_id=? AND state='consumed'", (json.dumps(payload,sort_keys=True,separators=(",",":"),default=str),now,request.approval_id))
            if c.total_changes != 1: raise PermissionError("approval completion state mismatch")
            c.commit()

    def fail(self, request: OrchestrationRequest, *, reason: str | None = None) -> None:
        if not request.approval_id: return
        with self._connect() as c:
            c.execute(
                "UPDATE governed_action_approvals SET state='failed',completed_at=?,failure_reason=? WHERE approval_id=? AND state='consumed'",
                (datetime.now(timezone.utc).isoformat(), reason, request.approval_id),
            )

    def reconcile_consumed_success(
        self,
        request: OrchestrationRequest,
        *,
        output: Mapping[str, Any],
        reason_code: str = "indeterminate_provider_readback_confirmed",
    ) -> None:
        """Close one consumed approval only after independent provider readback.

        This is intentionally narrower than resetting or retrying an approval.
        It preserves the original execution-plan binding and marks the existing
        consumed claim successful only when the caller has already proven the
        authorized provider state through a governed read.
        """
        if not request.approval_id:
            raise PermissionError("approval_id is required for consumed reconciliation")
        fp = intent_fingerprint(
            principal_id=request.principal_id,
            organization_id=request.organization_id,
            client_id=request.client_id,
            capability_name=request.capability_name,
            arguments=request.arguments,
        )
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT * FROM governed_action_approvals WHERE approval_id=?",
                (request.approval_id,),
            ).fetchone()
            if row is None:
                raise PermissionError("approval is not registered for governed execution")
            stored_intent = str(row["intent_fingerprint"] or row["action_fingerprint"] or "")
            if stored_intent != fp:
                raise PermissionError("approval arguments do not match approved intent fingerprint")
            if row["idempotency_key"] != request.idempotency_key:
                raise PermissionError("idempotency key does not match approval")
            if str(row["state"] or "") == "succeeded":
                c.commit()
                return
            if str(row["state"] or "") != "consumed":
                raise PermissionError("approval is not in indeterminate consumed state")
            provider_id = None
            try:
                plan = json.loads(str(row["execution_plan_json"] or "{}"))
                if isinstance(plan, Mapping):
                    provider_id = plan.get("selected_provider_id")
            except Exception:
                provider_id = None
            payload = {
                "execution_id": str(row["execution_id"] or request.execution_id),
                "correlation_id": str(row["correlation_id"] or request.correlation_id),
                "capability_name": request.capability_name,
                "status": "succeeded",
                "stage": "completed",
                "reason_codes": [reason_code],
                "output": dict(output),
                "artifact_references": [],
                "attempts": 1,
                "provider_id": provider_id,
                "error_code": None,
            }
            c.execute(
                "UPDATE governed_action_approvals "
                "SET state='succeeded',result_json=?,completed_at=?,failure_reason=NULL "
                "WHERE approval_id=? AND state='consumed'",
                (
                    json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str),
                    now,
                    request.approval_id,
                ),
            )
            if c.total_changes != 1:
                raise PermissionError("approval reconciliation state mismatch")
            c.commit()

    def reconcile_consumed_no_effect(self, request, *, output, parent_approval_id, plan_fingerprint):
        """Retain an independently verified expired no-effect or rollback result.

        The typed native receipt reader has already checked the original
        signed claim, exact reviewed plan and absence of the native intent.
        This method closes, but never resets or reauthorizes, the consumed
        execution. Reconciliation remains idempotent across process loss.
        """
        args = request.arguments
        rollback=output.get("status")=="verified_rolled_back"
        if (not request.approval_id or output.get("status") not in ("verified_not_started","verified_rolled_back")
                or output.get("approval_id") != parent_approval_id
                or output.get("plan_fingerprint") != plan_fingerprint
                or any(output.get(k) != args.get(k) or not args.get(k)
                       for k in ("candidate_sha","scope_sha256","manifest_sha256"))):
            raise PermissionError("exact native no-effect receipt required")
        fp = intent_fingerprint(principal_id=request.principal_id,
            organization_id=request.organization_id,client_id=request.client_id,
            capability_name=request.capability_name,arguments=args)
        reason = "native_verified_rolled_back" if rollback else "native_expired_verified_not_started"
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM governed_action_approvals WHERE approval_id=?",
                            (request.approval_id,)).fetchone()
            if (row is None or row["parent_approval_id"]!=parent_approval_id
                    or row["approved_plan_fingerprint"]!=plan_fingerprint
                    or row["request_id"]!=request.execution_id
                    or row["execution_id"]!=request.execution_id
                    or row["intent_fingerprint"]!=fp or row["idempotency_key"]!=request.idempotency_key
                    or not row["execution_plan_fingerprint"] or not row["execution_plan_json"]):
                raise PermissionError("native no-effect execution binding changed")
            try:
                verified=datetime.fromisoformat(output["verified_at"])
                if rollback:
                    if (not re.fullmatch(r"[0-9a-f]{64}",output["native_result_sha256"])
                            or verified < datetime.fromisoformat(row["consumed_at"])):
                        raise ValueError("rollback evidence")
                else:
                    expiry=datetime.fromisoformat(output["scope_expires_at"])
                    if not (verified >= expiry >= datetime.fromisoformat(row["expires_at"])):
                        raise ValueError("unexpired")
            except (ValueError,TypeError,KeyError) as exc:
                raise PermissionError("native no-effect receipt expiry is not verified") from exc
            plan=json.loads(row["execution_plan_json"])
            result=OrchestrationResult(execution_id=request.execution_id,
                correlation_id=str(row["correlation_id"]),capability_name=request.capability_name,
                status=OrchestrationStatus.FAILED,stage=ExecutionStage.FAILED,
                reason_codes=(reason,),resolution=None,output=dict(output),attempts=1 if rollback else 0,
                provider_id=plan.get("selected_provider_id"),error_code=reason)
            payload=self._result_to_json(result)
            if row["state"]=="failed":
                if row["failure_reason"]!=reason or json.loads(row["result_json"] or "{}")!=payload:
                    raise PermissionError("native no-effect result changed")
            elif row["state"]=="consumed":
                c.execute("UPDATE governed_action_approvals SET state='failed',result_json=?,completed_at=?,"
                          "failure_reason=? WHERE approval_id=? AND state='consumed'",
                          (json.dumps(payload,sort_keys=True,separators=(",",":"),default=str),
                           self.clock().isoformat(),reason,request.approval_id))
                if c.total_changes!=1:
                    raise PermissionError("native no-effect reconciliation state mismatch")
            else:
                raise PermissionError("native no-effect reconciliation requires consumed execution")
            c.commit()
            return result

    def cancel_unconsumed_plan_step(self, request, *, parent_approval_id, plan_fingerprint):
        """Cancel only this unstarted child before releasing its local work claim.

        The compare-and-set races safely with normal provider-plan consumption.
        A consumed/failed/succeeded effect is never reset or made executable.
        Expiry is deliberately not an obstacle to cancelling an unstarted child.
        """
        fp = intent_fingerprint(principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=request.client_id, capability_name=request.capability_name, arguments=request.arguments)
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM governed_action_approvals WHERE approval_id=?",
                            (request.approval_id,)).fetchone()
            if (row is None or row["parent_approval_id"] != parent_approval_id
                    or row["approved_plan_fingerprint"] != plan_fingerprint
                    or row["request_id"] != request.execution_id
                    or row["intent_fingerprint"] != fp or row["idempotency_key"] != request.idempotency_key):
                raise PermissionError("unstarted plan cancellation binding changed")
            if row["state"] == "failed" and row["failure_reason"] == "ticket_closeout_not_started":
                return True
            if row["state"] != "reserved":
                return False
            c.execute("UPDATE governed_action_approvals SET state='failed',failure_reason=?,completed_at=? "
                      "WHERE approval_id=? AND state='reserved'",
                      ("ticket_closeout_not_started", self.clock().isoformat(), request.approval_id))
            return c.total_changes == 1

    def completed_legacy_result(self, request, *, approval_id):
        """Read a held direct action's original success; never reserve or execute.

        The current requester/client/action must exactly match that historical
        result. Its original execution identity is returned, never replaced by
        the identity of this readback attempt. No expiry extension is made.
        """
        fp = intent_fingerprint(principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=request.client_id, capability_name=request.capability_name, arguments=request.arguments)
        row = self.evidence(approval_id)
        if (row is None or row["parent_approval_id"] is not None or row["state"] != "succeeded"
                or not row["result_json"] or row["intent_fingerprint"] != fp
                or row["principal_id"] != request.principal_id
                or row["organization_id"] != request.organization_id or row["client_id"] != request.client_id
                or row["capability_name"] != request.capability_name or not row["execution_id"]):
            raise PermissionError("no exact successful direct ticket result")
        result = self._result_from_json(json.loads(row["result_json"]))
        if (result.status is not OrchestrationStatus.SUCCEEDED
                or result.execution_id != row["execution_id"]
                or result.capability_name != request.capability_name):
            raise PermissionError("successful direct ticket result changed")
        return result

    def completed_plan_result(self, request, *, parent_approval_id, plan_fingerprint):
        """Historical exact result, not a reservation or execution authorization."""
        fp=intent_fingerprint(principal_id=request.principal_id,organization_id=request.organization_id,
            client_id=request.client_id,capability_name=request.capability_name,arguments=request.arguments)
        row=self.evidence(request.approval_id or "")
        if (row is None or row["state"]!="succeeded" or not row["result_json"]
                or row["parent_approval_id"]!=parent_approval_id
                or row["approved_plan_fingerprint"]!=plan_fingerprint
                or row["request_id"]!=request.execution_id
                or row["execution_id"]!=request.execution_id
                or row["intent_fingerprint"]!=fp or row["idempotency_key"]!=request.idempotency_key):
            raise PermissionError("no exact completed plan result")
        result=self._result_from_json(json.loads(row["result_json"]))
        if (result.status is not OrchestrationStatus.SUCCEEDED or result.execution_id!=request.execution_id
                or result.capability_name!=request.capability_name):
            raise PermissionError("completed plan result changed")
        return result

    def has_plan_claims(self, parent_approval_id: str) -> bool:
        """Read-only absence check; even an unconsumed child prevents orphan renewal."""
        with self._connect() as c:
            return c.execute('SELECT 1 FROM governed_action_approvals WHERE parent_approval_id=? LIMIT 1',
                             (parent_approval_id,)).fetchone() is not None

    def assert_legacy_intent_settled(self, request: OrchestrationRequest, *, explicit_new_operation: bool) -> None:
        """An empty new intake history never erases a prior legacy effect fence."""
        fp=intent_fingerprint(principal_id=request.principal_id,organization_id=request.organization_id,
            client_id=request.client_id,capability_name=request.capability_name,arguments=request.arguments)
        now=self.clock()
        with self._connect() as c:
            rows=c.execute("SELECT * FROM governed_action_approvals WHERE "
                "(intent_fingerprint=? OR action_fingerprint=?) AND COALESCE(parent_approval_id,'')=''",
                (fp,fp)).fetchall()
        for row in rows:
            if (row['state']=='reserved' and row['consumed_at'] is None
                    and datetime.fromisoformat(row['expires_at'])<=now):
                continue  # Its existing execution gate can no longer consume it.
            if row['state']=='succeeded' and row['result_json']:
                result=json.loads(row['result_json'])
                if (result.get('status')=='succeeded' and result.get('stage')=='completed'
                        and result.get('execution_id')==row['execution_id']
                        and result.get('capability_name')==request.capability_name
                        and row['completed_at'] and row['execution_plan_fingerprint']):
                    if not explicit_new_operation:
                        raise PermissionError('REQUEST_LEGACY_TERMINAL_RENEWAL_REQUIRED')
                    continue
            # Consumed, failed/uncertain, malformed success and live reservations
            # require their original reconciliation; neither expiry nor a new key
            # creates a second action or edits the existing evidence.
            raise PermissionError('REQUEST_LEGACY_INTENT_UNSETTLED')

    def evidence(self, approval_id: str) -> dict[str, Any] | None:
        with self._connect() as c:
            r=c.execute("SELECT * FROM governed_action_approvals WHERE approval_id=?", (approval_id,)).fetchone()
            return dict(r) if r else None

    def _validated_row(self, request: OrchestrationRequest) -> tuple[sqlite3.Row, str]:
        if not request.approval_id:
            raise PermissionError("approval_id is required for approval-governed execution")
        fp=intent_fingerprint(principal_id=request.principal_id, organization_id=request.organization_id, client_id=request.client_id, capability_name=request.capability_name, arguments=request.arguments)
        now=self.clock()
        with self._connect() as c:
            row=c.execute("SELECT * FROM governed_action_approvals WHERE approval_id=?", (request.approval_id,)).fetchone()
            self._validate_row_values(row, request=request, fp=fp, now=now)
            return row, fp

    @staticmethod
    def _validate_row_values(row: sqlite3.Row | None, *, request: OrchestrationRequest, fp: str, now: datetime) -> None:
        if row is None: raise PermissionError("approval is not registered for governed execution")
        stored_intent=str(row['intent_fingerprint'] or row['action_fingerprint'] or '')
        if stored_intent != fp: raise PermissionError("approval arguments do not match approved intent fingerprint")
        if row['idempotency_key'] != request.idempotency_key: raise PermissionError("idempotency key does not match approval")
        if datetime.fromisoformat(row['expires_at']) <= now: raise PermissionError("approval has expired")

    @staticmethod
    def _result_to_json(r: OrchestrationResult) -> dict[str, Any]:
        return {
            "execution_id": r.execution_id,
            "correlation_id": r.correlation_id,
            "capability_name": r.capability_name,
            "status": r.status.value,
            "stage": r.stage.value,
            "reason_codes": list(r.reason_codes),
            "output": dict(r.output),
            "artifact_references": [
                {"reference": a.reference, "media_type": a.media_type, "sha256": a.sha256}
                for a in r.artifact_references
            ],
            "attempts": r.attempts,
            "provider_id": r.provider_id,
            "error_code": r.error_code,
        }

    @staticmethod
    def _result_from_json(d: Mapping[str, Any]) -> OrchestrationResult:
        return OrchestrationResult(
            execution_id=str(d["execution_id"]),
            correlation_id=str(d["correlation_id"]),
            capability_name=str(d["capability_name"]),
            status=OrchestrationStatus(str(d["status"])),
            stage=ExecutionStage(str(d["stage"])),
            reason_codes=tuple(d["reason_codes"]),
            resolution=None,
            output=dict(d.get("output") or {}),
            artifact_references=tuple(
                ArtifactReference(
                    reference=str(item["reference"]),
                    media_type=item.get("media_type"),
                    sha256=item.get("sha256"),
                )
                for item in d.get("artifact_references") or []
            ),
            attempts=int(d.get("attempts") or 0),
            provider_id=d.get("provider_id"),
            error_code=d.get("error_code"),
        )

    def _connect(self) -> sqlite3.Connection:
        c=sqlite3.connect(self.database_path,timeout=10.0,isolation_level=None); c.row_factory=sqlite3.Row; c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA synchronous=FULL"); return c
