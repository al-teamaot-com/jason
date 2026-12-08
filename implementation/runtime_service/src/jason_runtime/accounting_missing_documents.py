"""Read-only accounting document gap notices using the existing governed Teams sender.

The caller supplies verified SharePoint and approved-mailbox search results.
No separate Teams bot, mailbox grant, scheduler, or provider client exists here.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .financial_statement_maintenance import SQLiteFinancialStatementState

_PERIOD = re.compile(r"20[0-9]{2}-(?:0[1-9]|1[0-2])\Z")
_LAST4 = re.compile(r"[0-9]{4}\Z")
_EMAIL = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}\Z")
_EVENT = "accounting.missing_documents"


@dataclass(frozen=True)
class RequiredStatement:
    institution: str
    account_name: str
    last4: str
    period: str

    def __post_init__(self):
        if (not _LAST4.fullmatch(self.last4) or not _PERIOD.fullmatch(self.period)
                or not 1 <= len(self.institution.strip()) <= 90
                or not 1 <= len(self.account_name.strip()) <= 90
                or "\n" in self.institution or "\r" in self.institution
                or "\n" in self.account_name or "\r" in self.account_name):
            raise ValueError("verified accounting statement identity required")

    @property
    def key(self) -> str:
        return f"{self.institution.casefold().strip()}|{self.last4}|{self.period}"

    @property
    def label(self) -> str:
        return f"{self.institution} - {self.account_name} ending {self.last4} - {self.period}"


@dataclass(frozen=True)
class SourceReview:
    """Only positively identified statements, never keyword or filename guesses."""
    complete: bool
    verified: frozenset[str]
    detail: str = ""


@dataclass(frozen=True)
class MissingDocumentSettings:
    """Reviewed, disabled-by-default source policy; routing authority is external."""
    enabled: bool
    recipients: tuple[str, ...]
    approved_mailboxes: tuple[str, ...]
    accounts: tuple[tuple[str, str, str], ...]

    @classmethod
    def from_file(cls, path: str | Path) -> "MissingDocumentSettings":
        data = json.loads(Path(path).read_text())
        if set(data) != {"schema_version", "enabled", "recipients",
                         "approved_mailboxes", "accounts"} or data["schema_version"] != "1.0":
            raise ValueError("unreviewed accounting notice settings")
        if type(data["enabled"]) is not bool:
            raise ValueError("accounting notice enabled flag must be explicit")
        for name in ("recipients", "approved_mailboxes"):
            values = data[name]
            if (not isinstance(values, list) or not 1 <= len(values) <= 12
                    or len(values) != len(set(values))
                    or any(not isinstance(v, str) or not _EMAIL.fullmatch(v) for v in values)):
                raise ValueError("validated accounting mailbox or recipient list required")
        rows = data["accounts"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 80:
            raise ValueError("bounded account registry required")
        accounts = []
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"institution", "account_name", "last4"}:
                raise ValueError("exact accounting account identity fields required")
            statement = RequiredStatement(row["institution"], row["account_name"],
                                          row["last4"], "2026-01")
            accounts.append((statement.institution, statement.account_name, statement.last4))
        if len(accounts) != len(set((x[0].casefold(), x[2]) for x in accounts)):
            raise ValueError("ambiguous account registry")
        return cls(data["enabled"], tuple(data["recipients"]),
                   tuple(data["approved_mailboxes"]), tuple(accounts))

    def requirements(self, period: str) -> tuple[RequiredStatement, ...]:
        return tuple(RequiredStatement(institution, name, last4, period)
                     for institution, name, last4 in self.accounts)


class MissingAccountingDocumentNotice:
    """One request per missing account/period/recipient; uncertain sends are not retried."""

    def __init__(self, *, state: SQLiteFinancialStatementState,
                 send_via_existing_teams: Callable[[str, str, str], Mapping[str, str]],
                 verify_teams_readback: Callable[[str, str, str], bool],
                 event_policy, settings: MissingDocumentSettings):
        if not isinstance(settings, MissingDocumentSettings):
            raise ValueError("reviewed accounting settings required")
        recipients = settings.recipients
        if not recipients or len(recipients) > 8 or len(set(recipients)) != len(recipients):
            raise ValueError("explicit unique recipients required")
        if any(not _EMAIL.fullmatch(email) for email in recipients):
            raise ValueError("recipients must be exact approved email addresses")
        self.settings = settings
        self.state = state
        self.send = send_via_existing_teams
        self.verify = verify_teams_readback
        self.policy = event_policy
        self.recipients = recipients

    def _claim_new(self, recipient: str, expected: list[RequiredStatement], now: datetime) -> list[RequiredStatement]:
        # Existing statement audit database and append-only hash chain are reused.
        with self.state.db:
            self.state.db.execute("BEGIN IMMEDIATE")
            claimed = set()
            for (metadata,) in self.state.db.execute(
                "SELECT metadata_json FROM financial_statement_events "
                "WHERE event_type='missing_notice_claimed'"
            ):
                item = json.loads(metadata)
                if item.get("recipient") == recipient:
                    claimed.update(item.get("statement_keys", []))
            fresh = [x for x in expected if x.key not in claimed]
            if fresh:
                self.state._append_event_unlocked(now.date().isoformat(), now,
                    "missing_notice_claimed", {
                        "recipient": recipient,
                        "statement_keys": [x.key for x in fresh],
                        "event": _EVENT,
                    })
            return fresh

    def request(self, *, expected: Iterable[RequiredStatement],
                sharepoint: SourceReview,
                approved_mail_search: Callable[[], SourceReview],
                now: datetime | None = None) -> Mapping[str, object]:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            raise ValueError("aware timestamp required")
        # A disabled accounting policy must not be bypassed merely because
        # some other Teams workflow has an enabled shared event policy.
        if not self.settings.enabled:
            return {"status": "disabled", "sent": 0}
        if not isinstance(sharepoint, SourceReview):
            raise ValueError("verified SharePoint scan required")
        # The shared Teams event registry is the presentation source of truth.
        event = self.policy.event(_EVENT)
        if not sharepoint.complete:
            return {"status": "blocked_source_incomplete", "sent": 0}
        rows = sorted(expected, key=lambda x: x.key)
        if len(rows) > 40 or len({x.key for x in rows}) != len(rows):
            raise ValueError("bounded unique statement requirements expected")
        configured = {(institution.casefold().strip(), name, last4)
                      for institution, name, last4 in self.settings.accounts}
        if any((x.institution.casefold().strip(), x.account_name, x.last4)
               not in configured for x in rows):
            raise PermissionError("unapproved account in accounting notice")
        try:
            mail = approved_mail_search()
            if not isinstance(mail, SourceReview):
                raise ValueError("mail result must indicate verified evidence and completeness")
        except (PermissionError, ConnectionError, TimeoutError):
            mail = SourceReview(complete=False, verified=frozenset(), detail="Email could not be checked")
        # If approved mail cannot be fully checked, a missing-document
        # assertion is not established and no request is sent.
        if not mail.complete:
            return {"status": "blocked_email_incomplete", "sent": 0,
                    "email_checked": False}
        found = sharepoint.verified | mail.verified
        missing = [x for x in rows if x.key not in found]
        if not missing:
            return {"status": "nothing_missing", "sent": 0, "missing": 0,
                    "email_checked": True}
        mail_note = "Checked approved email as well."
        outcomes = []
        for recipient in self.recipients:
            fresh = self._claim_new(recipient, missing, current)
            if not fresh:
                outcomes.append({"recipient": recipient, "status": "already_requested"})
                continue
            text = (f"{event['title']}\n\n"
                    f"Please provide the following statements for reconciliation:\n"
                    + "\n".join("- " + x.label for x in fresh)
                    + "\n\n" + mail_note
                    + "\nPlease upload the PDFs to AOT Accounting SharePoint or reply with their location. "
                      "No action is needed for documents already on file.")
            if len(text) > 12000:
                raise ValueError("accounting notice exceeds existing Teams message limit")
            material = recipient + "|" + "|".join(x.key for x in fresh)
            reference = "comm-" + hashlib.sha256(material.encode("utf-8")).hexdigest()
            # 'send' must delegate to the existing governed Teams message capability;
            # it may not use a personal chat, new bot or other provider identity.
            try:
                receipt = self.send(recipient, text, reference)
                message_id = receipt.get("message_id", "")
                if not message_id or not self.verify(recipient, message_id, text):
                    outcome = "delivery_unverified"
                else:
                    outcome = "verified_sent"
                self.state.event(current.date().isoformat(), current,
                                 "missing_notice_result", {
                                     "recipient": recipient, "status": outcome,
                                     "message_id": message_id,
                                     "statement_keys": [x.key for x in fresh]})
            except Exception as exc:
                outcome = "send_unknown"
                self.state.event(current.date().isoformat(), current,
                                 "missing_notice_result", {
                                     "recipient": recipient, "status": outcome,
                                     "error_type": type(exc).__name__,
                                     "statement_keys": [x.key for x in fresh]})
            outcomes.append({"recipient": recipient, "status": outcome,
                             "documents": len(fresh)})
        return {"status": "requests_processed", "sent": sum(x["status"] == "verified_sent"
                    for x in outcomes), "missing": len(missing),
                "email_checked": mail.complete, "outcomes": outcomes}
