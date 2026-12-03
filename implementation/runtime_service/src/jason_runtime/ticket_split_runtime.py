from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping


class TicketSplitError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TicketSplitTarget:
    target_key: str
    title: str
    description: str
    configuration_item_id: int

    def __post_init__(self) -> None:
        if not self.target_key.strip():
            raise ValueError("target_key must be non-empty")
        if not self.title.strip():
            raise ValueError("title must be non-empty")
        if self.configuration_item_id <= 0:
            raise ValueError("configuration_item_id must be positive")


@dataclass(frozen=True, slots=True)
class TicketSplitRequest:
    source_ticket_id: int
    source_ticket_number: str
    company_id: int
    queue_id: int | str
    priority: int
    targets: tuple[TicketSplitTarget, ...]
    status: int | str | None = None
    issue_type: int | None = None
    sub_issue_type: int | None = None
    ticket_type: int | None = None

    def __post_init__(self) -> None:
        if self.source_ticket_id <= 0:
            raise ValueError("source_ticket_id must be positive")
        if not self.source_ticket_number.strip():
            raise ValueError("source_ticket_number must be non-empty")
        if self.company_id < 0:
            raise ValueError("company_id must be non-negative")
        if isinstance(self.queue_id, str):
            if not self.queue_id.strip():
                raise ValueError("queue_id must be a non-empty label or positive integer")
        elif int(self.queue_id) <= 0:
            raise ValueError("queue_id must be a non-empty label or positive integer")
        if self.priority <= 0:
            raise ValueError("priority must be positive")
        if len(self.targets) < 2:
            raise ValueError("ticket split requires at least two targets")
        keys = [target.target_key.casefold() for target in self.targets]
        if len(set(keys)) != len(keys):
            raise ValueError("ticket split target_key values must be unique")
        if len({target.configuration_item_id for target in self.targets}) != len(self.targets):
            raise ValueError("ticket split configuration items must be unique")


@dataclass(frozen=True, slots=True)
class TicketSplitChild:
    source_ticket_id: int
    target_key: str
    child_ticket_id: int
    marker: str


@dataclass(frozen=True, slots=True)
class TicketSplitResult:
    source_ticket_id: int
    children: tuple[TicketSplitChild, ...]
    created_count: int
    reused_count: int


class SQLiteTicketSplitStore:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS ticket_split_children (
        source_ticket_id INTEGER NOT NULL,
        target_key TEXT NOT NULL,
        child_ticket_id INTEGER NOT NULL,
        marker TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY(source_ticket_id, target_key)
    );
    CREATE TABLE IF NOT EXISTS ticket_split_source_plans (
        source_ticket_id INTEGER PRIMARY KEY,
        plan_sha256 TEXT NOT NULL,
        plan_json TEXT
    );
    CREATE TABLE IF NOT EXISTS ticket_split_intents (
        source_ticket_id INTEGER NOT NULL,
        operation_key TEXT NOT NULL,
        intent_sha256 TEXT NOT NULL,
        state TEXT NOT NULL,
        verified_id INTEGER,
        PRIMARY KEY(source_ticket_id, operation_key)
    );
    """

    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        self.path = Path(path)
        if read_only:
            # Match the existing registry's read-only custody requirements:
            # these receipts may release held children into another worker lane.
            if (not self.path.is_absolute() or self.path.is_symlink()
                    or self.path.parent.is_symlink() or not self.path.is_file()
                    or "?" in str(self.path) or "#" in str(self.path)):
                raise TicketSplitError("ticket split read-only path is untrusted")
            info = self.path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.geteuid() or info.st_mode & 0o022):
                raise TicketSplitError("ticket split read-only path is untrusted")
            self._connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True,
                                               timeout=10.0, isolation_level=None)
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA query_only=ON")
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.executescript(self._SCHEMA)
        columns = {row[1] for row in self._connection.execute("PRAGMA table_info(ticket_split_source_plans)")}
        if "plan_json" not in columns:
            self._connection.execute("ALTER TABLE ticket_split_source_plans ADD COLUMN plan_json TEXT")
        os.chmod(self.path, 0o600)

    def bind_plan(self, source_ticket_id: int, plan_sha256: str, *, plan_material=None) -> None:
        """Persist the exact source plan before any child effect."""
        encoded = None
        if plan_material is not None:
            encoded = json.dumps(plan_material, sort_keys=True, separators=(",", ":"), allow_nan=False)
            if hashlib.sha256(encoded.encode()).hexdigest() != plan_sha256:
                raise TicketSplitError("ticket split material does not match its source-plan hash")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            row = self._connection.execute(
                "SELECT plan_sha256,plan_json FROM ticket_split_source_plans WHERE source_ticket_id=?",
                (source_ticket_id,),
            ).fetchone()
            if row is None:
                self._connection.execute(
                    "INSERT INTO ticket_split_source_plans(source_ticket_id,plan_sha256,plan_json) VALUES(?,?,?)",
                    (source_ticket_id, plan_sha256, encoded),
                )
            elif row["plan_sha256"] != plan_sha256:
                raise TicketSplitError("ticket split source plan changed; reconcile before execution")
            elif encoded is not None:
                if row["plan_json"] not in (None, encoded):
                    raise TicketSplitError("ticket split retained source-plan material changed")
                self._connection.execute("UPDATE ticket_split_source_plans SET plan_json=? WHERE source_ticket_id=?",
                                         (encoded, source_ticket_id))
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def source_plan(self, source_ticket_id: int):
        row = self._connection.execute(
            "SELECT plan_sha256,plan_json FROM ticket_split_source_plans WHERE source_ticket_id=?",
            (source_ticket_id,)).fetchone()
        if row is None or row["plan_json"] is None:
            return None
        if hashlib.sha256(row["plan_json"].encode()).hexdigest() != row["plan_sha256"]:
            raise TicketSplitError("ticket split retained source-plan hash changed")
        return json.loads(row["plan_json"])

    def has_plan(self, source_ticket_id: int) -> bool:
        return self._connection.execute(
            "SELECT 1 FROM ticket_split_source_plans WHERE source_ticket_id=?",
            (source_ticket_id,),
        ).fetchone() is not None

    def operation(self, source_ticket_id: int, key: str, intent_sha256: str):
        row = self._connection.execute(
            "SELECT intent_sha256,state,verified_id FROM ticket_split_intents "
            "WHERE source_ticket_id=? AND operation_key=?", (source_ticket_id,key),
        ).fetchone()
        if row is None:
            return None
        if row["intent_sha256"] != intent_sha256:
            raise TicketSplitError("ticket split exact operation intent changed")
        if row["state"] not in {"indeterminate", "verified"}:
            raise TicketSplitError("ticket split operation state invalid")
        return dict(row)

    def claim(self, source_ticket_id: int, key: str, intent_sha256: str) -> bool:
        """Claim once under SQLite's write lock, before calling the action port."""
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.operation(source_ticket_id, key, intent_sha256)
            if row is None:
                self._connection.execute(
                    "INSERT INTO ticket_split_intents VALUES(?,?,?,'indeterminate',NULL)",
                    (source_ticket_id, key, intent_sha256),
                )
            self._connection.commit()
            return row is None
        except BaseException:
            self._connection.rollback()
            raise

    def verify(self, source_ticket_id: int, key: str, intent_sha256: str,
               verified_id: int, *, child: TicketSplitChild | None = None) -> None:
        """Commit exact verified operation and child mapping atomically."""
        if type(verified_id) is not int or verified_id < 1:
            raise TicketSplitError("ticket split verification id invalid")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.operation(source_ticket_id, key, intent_sha256)
            if row is None:
                raise TicketSplitError("ticket split operation was not claimed")
            if row["state"] == "verified" and row["verified_id"] != verified_id:
                raise TicketSplitError("ticket split verified operation identity changed")
            if child is not None:
                if (child.source_ticket_id != source_ticket_id
                        or child.child_ticket_id != verified_id):
                    raise TicketSplitError("ticket split child verification scope changed")
                self._put_child(child)
            self._connection.execute(
                "UPDATE ticket_split_intents SET state='verified',verified_id=? "
                "WHERE source_ticket_id=? AND operation_key=? AND intent_sha256=?",
                (verified_id, source_ticket_id, key, intent_sha256),
            )
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def get(self, source_ticket_id: int, target_key: str) -> TicketSplitChild | None:
        row = self._connection.execute(
            "SELECT source_ticket_id,target_key,child_ticket_id,marker FROM ticket_split_children "
            "WHERE source_ticket_id=? AND target_key=?",
            (source_ticket_id, target_key.casefold()),
        ).fetchone()
        if row is None:
            return None
        return TicketSplitChild(
            source_ticket_id=int(row["source_ticket_id"]),
            target_key=str(row["target_key"]),
            child_ticket_id=int(row["child_ticket_id"]),
            marker=str(row["marker"]),
        )

    def _put_child(self, child: TicketSplitChild) -> None:
        payload = json.dumps(asdict(child), sort_keys=True, separators=(",", ":"))
        existing = self._connection.execute(
            "SELECT child_ticket_id,marker FROM ticket_split_children "
            "WHERE source_ticket_id=? AND target_key=?",
            (child.source_ticket_id, child.target_key.casefold()),
        ).fetchone()
        if existing is not None:
            if (int(existing["child_ticket_id"]) == child.child_ticket_id
                    and str(existing["marker"]) == child.marker):
                return
            raise TicketSplitError("ticket split target already maps to a different child")
        if self._connection.execute(
                "SELECT 1 FROM ticket_split_children WHERE source_ticket_id=? AND child_ticket_id=?",
                (child.source_ticket_id,child.child_ticket_id)).fetchone() is not None:
            raise TicketSplitError("ticket split child already maps to another target")
        if child.child_ticket_id == child.source_ticket_id:
            raise TicketSplitError("ticket split child is the source ticket")
        self._connection.execute(
            "INSERT INTO ticket_split_children VALUES (?,?,?,?,?)",
            (child.source_ticket_id, child.target_key.casefold(),
             child.child_ticket_id, child.marker, payload),
        )

    def put(self, child: TicketSplitChild) -> None:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._put_child(child)
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def list_for_source(self, source_ticket_id: int) -> tuple[TicketSplitChild, ...]:
        rows = self._connection.execute(
            "SELECT source_ticket_id,target_key,child_ticket_id,marker "
            "FROM ticket_split_children WHERE source_ticket_id=? ORDER BY target_key",
            (source_ticket_id,),
        ).fetchall()
        return tuple(
            TicketSplitChild(
                source_ticket_id=int(row["source_ticket_id"]),
                target_key=str(row["target_key"]),
                child_ticket_id=int(row["child_ticket_id"]),
                marker=str(row["marker"]),
            )
            for row in rows
        )

    def close(self) -> None:
        self._connection.close()


class TicketSplitExecutor:
    """Provider-neutral composite ticket split primitive.

    The caller supplies the playbook/workflow scope and therefore the exact
    standing authority. This primitive never grants service.ticket.create
    authority by itself.
    """

    def __init__(self, *, actions, store: SQLiteTicketSplitStore) -> None:
        self.actions = actions
        self.store = store

    @staticmethod
    def marker(source_ticket_number: str, target_key: str) -> str:
        digest = hashlib.sha256(
            f"{source_ticket_number.casefold()}|{target_key.casefold()}".encode("utf-8")
        ).hexdigest()[:20]
        return f"JASON-SPLIT:{source_ticket_number}:{digest}"

    @classmethod
    def is_split_child_description(cls, description: str) -> bool:
        # A generated child retains the original multi-node finding. Its exact
        # deterministic lineage suffix must prevent a recursive split.
        match = re.search(
            r"\nSource ticket: ([^\r\n]+)\r?\nSplit target: ([^\r\n]+)"
            r"\r?\nSplit marker: ([^\r\n]+)\s*$", description)
        return bool(match and match[3] == cls.marker(match[1], match[2]))

    @staticmethod
    def _action_data(output: Mapping[str, Any]) -> Mapping[str, Any]:
        data = output.get("data")
        return data if isinstance(data, Mapping) else output

    @classmethod
    def _verified_ticket_id(cls, output: Mapping[str, Any]) -> int:
        data = cls._action_data(output)
        verification = data.get("jasonVerification")
        if isinstance(verification, Mapping):
            if verification.get("readbackVerified") is not True:
                raise TicketSplitError("created child ticket did not pass provider readback")
            raw = verification.get("ticketId") or data.get("itemId") or data.get("id")
        else:
            if data.get("readback_verified") is not True:
                raise TicketSplitError("created child ticket did not pass provider readback")
            raw = data.get("ticket_id")
        try:
            ticket_id = int(raw)
        except (TypeError, ValueError) as error:
            raise TicketSplitError("created child ticket id is missing") from error
        if ticket_id <= 0:
            raise TicketSplitError("created child ticket id is invalid")
        return ticket_id

    @staticmethod
    def digest(value: Any) -> str:
        return hashlib.sha256(json.dumps(
            value,sort_keys=True,separators=(",",":"),allow_nan=False
        ).encode()).hexdigest()

    @classmethod
    def child_payload(cls, request: TicketSplitRequest,
                      target: TicketSplitTarget) -> dict[str, Any]:
        marker = cls.marker(request.source_ticket_number, target.target_key)
        payload = {
            "companyID": request.company_id,
            "title": target.title.strip()[:512],
            "description": (
                f"{target.description.strip()}\n\n"
                f"Source ticket: {request.source_ticket_number}\n"
                f"Split target: {target.target_key}\n"
                f"Split marker: {marker}"
            ).strip(),
            "priority": request.priority,
            "queueID": request.queue_id,
            "configurationItemID": target.configuration_item_id,
        }
        for field,value in (("status",request.status),("issueType",request.issue_type),
                            ("subIssueType",request.sub_issue_type),("ticketType",request.ticket_type)):
            if value is not None:
                payload[field]=value
        return payload

    def bind(self, *, scope, request: TicketSplitRequest, definition_binding: str | None = None,
             selection_binding: str | None = None):
        """Use one source-plan identity for legacy and registered execution.

        A reviewed JSON binding is additional to, never a substitute for, the
        actual action port's promotion and authority checks.
        """
        material = {
            "request":asdict(request),
            "scope":[getattr(scope,key,None) for key in (
                "playbook_id","playbook_version","policy_id","required_action_capabilities")],
            "definition_binding":definition_binding,
        }
        if selection_binding is not None:
            material["selection_binding"] = selection_binding
        self.store.bind_plan(request.source_ticket_id,self.digest(material),plan_material=material)

    def execute_verified_operation(self, *, scope, source_ticket_id: int,
                                   key: str, capability: str, arguments: Mapping[str, Any],
                                   observe_effect, verify_receipt) -> int:
        """Use the same exact persisted claim for source claim/note/completion.

        A successful authoritative observation can settle an uncertain
        operation; no observation (or ambiguous evidence) can authorize
        re-dispatch. The existing governed action port remains the authority.
        """
        if not self.store.has_plan(source_ticket_id):
            raise TicketSplitError("ticket split source plan missing")
        intent=self.digest({"capability":capability,"arguments":arguments})
        prior=self.store.operation(source_ticket_id,key,intent)
        observed=observe_effect()
        if observed is not None:
            if (prior is not None and prior["state"]=="verified"
                    and prior["verified_id"]!=observed):
                raise TicketSplitError("ticket split verified operation identity changed")
            self.store.claim(source_ticket_id,key,intent)
            self.store.verify(source_ticket_id,key,intent,observed)
            return observed
        if prior is not None:
            raise TicketSplitError("ticket split operation effect indeterminate or changed; no replay")
        if not self.store.claim(source_ticket_id,key,intent):
            raise TicketSplitError("ticket split operation already claimed; readback required")
        result=self.actions.execute(scope,capability,dict(arguments))
        receipt_id=verify_receipt(result)
        observed=observe_effect()
        if observed is None or observed!=receipt_id:
            raise TicketSplitError("ticket split operation exact independent readback unverified")
        self.store.verify(source_ticket_id,key,intent,observed)
        return observed

    def execute(self, *, scope, request: TicketSplitRequest,
                definition_binding: str | None = None, selection_binding: str | None = None,
                observe_child=None,
                before_create=None, after_create=None) -> TicketSplitResult:
        """One bounded fanout with durable, never replayed uncertain intents.

        The legacy worker continues using its existing provider readback
        receipt. Registered execution supplies an independent read-only
        child observer and source-bound interpreter callbacks. An observer
        returns a verified exact child ID or None, never execution authority.
        """
        if definition_binding is not None and (
                not callable(observe_child) or not callable(before_create)
                or not callable(after_create)):
            raise TicketSplitError("registered split requires exact child verification")
        self.bind(scope=scope,request=request,definition_binding=definition_binding,
                  selection_binding=selection_binding)
        expected={target.target_key.casefold() for target in request.targets}
        if any(row.target_key not in expected for row in
               self.store.list_for_source(request.source_ticket_id)):
            raise TicketSplitError("ticket split persisted target set changed")
        children=[]
        created=reused=0
        for target in request.targets:
            key="child:"+target.target_key.casefold()
            marker=self.marker(request.source_ticket_number,target.target_key)
            payload=self.child_payload(request,target)
            intent=self.digest({"capability":"service.ticket.create","payload":payload})
            existing=self.store.get(request.source_ticket_id,target.target_key)
            prior=self.store.operation(request.source_ticket_id,key,intent)
            observed=(observe_child(target,payload,marker) if observe_child is not None else None)
            if existing is not None:
                if (existing.marker != marker
                        or (observe_child is not None and observed != existing.child_ticket_id)
                        or (prior is not None and prior["state"]=="verified"
                            and prior["verified_id"]!=existing.child_ticket_id)):
                    raise TicketSplitError("ticket split persisted child readback changed")
                if after_create is not None:
                    after_create(target,payload,existing.child_ticket_id)
                children.append(existing)
                reused+=1
                continue
            if prior is not None and prior["state"]=="verified":
                raise TicketSplitError("ticket split verified child mapping missing")
            if observed is not None:
                # Recover an earlier provider effect; absence after an
                # indeterminate claim is never permission to retry a create.
                self.store.claim(request.source_ticket_id,key,intent)
                child_id=observed
                if after_create is not None:
                    after_create(target,payload,child_id)
                child=TicketSplitChild(request.source_ticket_id,target.target_key.casefold(),
                                       child_id,marker)
                self.store.verify(request.source_ticket_id,key,intent,child_id,child=child)
                children.append(child)
                reused+=1
                continue
            if before_create is not None:
                before_create(target,payload)
            if not self.store.claim(request.source_ticket_id,key,intent):
                raise TicketSplitError("ticket split child effect indeterminate; readback required before any retry")
            output=self.actions.execute(scope,"service.ticket.create",{"payload":payload})
            child_id=self._verified_ticket_id(output)
            if observe_child is not None and observe_child(target,payload,marker)!=child_id:
                raise TicketSplitError("ticket split child exact independent readback unverified")
            if after_create is not None:
                after_create(target,payload,child_id)
            child=TicketSplitChild(request.source_ticket_id,target.target_key.casefold(),
                                   child_id,marker)
            self.store.verify(request.source_ticket_id,key,intent,child_id,child=child)
            children.append(child)
            created+=1
        return TicketSplitResult(request.source_ticket_id,tuple(children),created,reused)
