"""Synthetic Graph deliveries. Keys are ephemeral. No DNS, Graph or file I/O."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from connectors.core.contracts import ConnectorContext, ConnectorRequest
from connectors.microsoft_graph.mailbox_connector import MicrosoftGraphMailboxConnector
from connectors.microsoft_graph.mailbox_reader import MicrosoftGraphMailboxReader, _exchange_sender_verified
from jason_runtime.financial_document_discovery import finance_service_scope


SENDER = "billing@example.invalid"
SEALER = "gateway.example.invalid"
MSGID = "<invoice@example.invalid>"
MAIL = "accounts@example.invalid"
FINAL = ("spf=fail; dkim=fail (body hash did not verify) header.d=example.invalid; "
         "dmarc=fail action=none header.from=example.invalid")
ORIGINAL = ("spf=pass; dkim=pass header.d=example.invalid; arc=none; "
            "dmarc=pass header.from=example.invalid policy.dmarc=none")
OVERRIDE = "arc=pass (0 oda=1 ltdi=1)"
UPPER = "relay.region.prod.outlook.com"
EDGE = "edge.mail.protection.outlook.com"


def keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(serialization.Encoding.DER,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
    return key, {"trusted_sealers": [SEALER], "microsoft_keys": {"test": b64encode(public).decode()}}


def example(key, *, original=ORIGINAL, result=OVERRIDE, auth=FINAL, reason="130", cv="pass",
            sealer=SEALER, signer="microsoft.com", signed_from=SENDER, issuer="mx.microsoft.com 1"):
    """Build independent wire-format inputs in RFC 8617 section 5.1.1 order."""
    def sign(text):
        return b64encode(key.sign(text.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())).decode()

    identity = [f"from:{signed_from}", "date:Tue, 1 Dec 2026 10:00:00 +0000",
                "subject:Invoice", f"message-id:{MSGID}"]
    body_hash = b64encode(sha256(b"fixture\r\n").digest()).decode()

    def arc_set(i, domain, aar, chain, prior):
        tags = f"i={i}; a=rsa-sha256; d={domain}; s=test;"
        results = f"arc-authentication-results:i={i}; {aar}"
        signature = (f"arc-message-signature:{tags} c=relaxed/relaxed; "
                     f"h=From:Date:Subject:Message-ID; bh={body_hash}; b=")
        signature += sign("\r\n".join([*identity, signature]))
        seal = f"arc-seal:{tags} cv={chain}; b="
        seal += sign("\r\n".join([*prior, results, signature, seal]))
        return [results, signature, seal]

    first = arc_set(1, sealer, f"{sealer}; {original}", "none", [])
    last = arc_set(2, signer, f"{issuer}; {auth}; {result}", cv, first)
    lines = [f"received:from {UPPER} by mailbox.region.prod.outlook.com with TLS",
             *reversed(last),
             f"authentication-results:{auth}; compauth=pass reason={reason}",
             f"received:from filter.example.invalid by {EDGE} with ESMTP",
             *reversed(first), f"authentication-results-original:{original}",
             "received:from mx.example.invalid by original.mail.protection.outlook.com with TLS",
             *identity, "x-ms-exchange-organization-authas:Anonymous",
             "x-ms-exchange-organization-messagedirectionality:Incoming",
             f"x-ms-exchange-organization-authsource:{UPPER}"]
    return [{"name": k, "value": v} for k, v in (line.split(":", 1) for line in lines)]


def graph_message(rows):
    author = {"emailAddress": {"address": SENDER}}
    return {"id": "item", "from": author, "sender": author, "subject": "Invoice",
            "isDraft": False, "internetMessageId": MSGID, "internetMessageHeaders": rows}


class MicrosoftArcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key, cls.trust = keypair()
        cls.rows = example(cls.key)

    def verified(self, rows):
        return _exchange_sender_verified(graph_message(rows), SENDER, microsoft_arc=self.trust)

    def test_two_edges_and_authorized_override(self):
        self.assertTrue(self.verified(self.rows))
        folded = deepcopy(self.rows)
        for row in folded:
            row["name"] = row["name"].title()
            row["value"] = row["value"].replace("; ", ";\r\n\t")
        self.assertTrue(self.verified(folded))

    def test_no_config_or_wrong_signing_key(self):
        message = graph_message(self.rows)
        self.assertFalse(_exchange_sender_verified(message, SENDER))
        self.assertFalse(_exchange_sender_verified(message, SENDER, microsoft_arc=keypair()[1]))
        self.assertFalse(self.verified(example(keypair()[0])))

    def test_invalid_policy_boundaries(self):
        scope = {"enabled": True, "approved_mailboxes": [MAIL],
                 "service_identity": {"mailbox": MAIL, "microsoft_arc": self.trust}}
        self.assertEqual(finance_service_scope(scope)["microsoft_arc"], self.trust)
        for bad in (None, {}, dict(self.trust, trusted_sealers=["*.example.invalid"]),
                    dict(self.trust, trusted_sealers=["microsoft.com"]),
                    dict(self.trust, microsoft_keys={"test": "malformed"}),
                    dict(self.trust, microsoft_keys={}), dict(self.trust, allow_any=True)):
            scope["service_identity"]["microsoft_arc"] = bad
            with self.assertRaises(ValueError):
                finance_service_scope(scope)

    def test_signed_but_unacceptable_evidence(self):
        for kw in ({"sealer": "untrusted.invalid"}, {"sealer": SEALER + ".invalid"},
                   {"signer": "microsoft.com.invalid"}, {"issuer": "mx.microsoft.com.invalid"},
                   {"reason": "100"}, {"reason": "130 reason=100"}, {"cv": "fail"},
                   {"result": "arc=pass (0 oda=0)"}, {"result": "arc=fail (0 oda=1)"},
                   {"result": "arc=pass (0 oda=1 oda=0)"}, {"result": "arc=pass (0 oda=10)"},
                   {"result": "arc=pass (0 other=oda=1)"}, {"result": "arc=pass (0)"},
                   {"result": OVERRIDE + "; arc=fail"}, {"auth": FINAL + "; compauth=fail"},
                   {"auth": FINAL.replace("header.from=", "header.from=other.")},
                   {"original": ORIGINAL.replace("dkim=pass", "dkim=fail (dkim=pass)")},
                   {"original": ORIGINAL.replace("dmarc=pass", "dmarc=none")},
                   {"original": ORIGINAL.replace("header.d=", "header.d=other.")},
                   {"original": ORIGINAL.replace("header.from=", "header.from=other.")},
                   {"original": ORIGINAL + "; dkim=fail"}, {"signed_from": "other@example.invalid"}):
            with self.subTest(kw=kw):
                self.assertFalse(self.verified(example(self.key, **kw)))

    def test_missing_extra_reordered_or_tampered_headers(self):
        for i, row in enumerate(self.rows):
            with self.subTest(index=i):
                if i not in (0, 9):  # Internal relay trace and untrusted original verdict.
                    self.assertFalse(self.verified(self.rows + [row]))
                if row["name"] != "authentication-results-original":
                    self.assertFalse(self.verified(self.rows[:i] + self.rows[i+1:]))
        self.assertTrue(self.verified([r for r in self.rows if not r["name"].endswith("-original")]))
        for i, old, new in [(1, "b=", "b=AAAA"), (2, "b=", "b=AAAA"), (3, "ltdi=1", "ltdi=2"),
                            (6, "b=", "b=AAAA"), (7, "b=", "b=AAAA"), (8, "spf=pass", "spf=fail"),
                            (4, "pass", "none"), (11, "billing", "another"),
                            (12, "Dec", "Nov"), (13, "Invoice", "Other"), (14, "invoice", "other"),
                            (15, "Anonymous", "Internal"), (16, "Incoming", "Originating"),
                            (17, UPPER, "unrelated.region.prod.outlook.com")]:
            with self.subTest(index=i):
                changed = deepcopy(self.rows)
                self.assertIn(old, changed[i]["value"])
                changed[i]["value"] = changed[i]["value"].replace(old, new, 1)
                self.assertFalse(self.verified(changed))
        swapped = list(self.rows)
        swapped[3], swapped[4] = swapped[4], swapped[3]
        self.assertFalse(self.verified(swapped))

    def test_copied_headers_and_unsigned_route(self):
        for changes in ({"isDraft": True}, {"subject": "Replacement"},
                        {"internetMessageId": "<another@example.invalid>"},
                        {"sender": {"emailAddress": {"address": "other@example.invalid"}}}):
            self.assertFalse(_exchange_sender_verified(dict(graph_message(self.rows), **changes),
                                                       SENDER, microsoft_arc=self.trust))
        unsealed = [r for r in self.rows if not r["name"].startswith("arc-")]
        self.assertFalse(self.verified(unsealed))
        self.assertFalse(self.verified(unsealed + [{"name": "X-IPW-Processed", "value": "OK"}]))
        self.assertFalse(self.verified(self.rows + [{"name": "X-Test", "value": "a\nInjected: b"}]))

    def test_direct_path_still_requires_its_own_evidence(self):
        direct = [{"name": "Authentication-Results", "value":
                   "dkim=pass header.d=example.invalid; dmarc=pass header.from=example.invalid; "
                   "compauth=pass reason=100"}, self.rows[5], *self.rows[-3:-1],
                  {"name": "X-MS-Exchange-Organization-AuthSource", "value": EDGE}]
        self.assertTrue(self.verified(direct))
        self.assertTrue(_exchange_sender_verified(graph_message(direct), SENDER))
        direct[0]["value"] = direct[0]["value"].replace("100", "130")
        self.assertFalse(self.verified(direct))
        self.assertFalse(_exchange_sender_verified(graph_message(direct), SENDER))

    def test_service_scope_only_and_no_header_leak(self):
        graph = Mock()
        graph.access_token_for_tenant.return_value = "fixture"
        graph.request.return_value = graph_message(self.rows)
        binding = SimpleNamespace(status="active", microsoft_tenant_id="tenant",
                                  microsoft_object_id="object", client_id="internal")
        scope = {"mailbox": MAIL, "enabled": True, "client_id": "internal",
                 "microsoft_tenant_id": "tenant", "microsoft_object_id": "object"}
        connector = MicrosoftGraphMailboxConnector(
            MicrosoftGraphMailboxReader(graph, graph),
            Mock(find_active_by_jason_identity=Mock(return_value=binding)),
            frozenset({MAIL}), Mock(), lambda: {"service": scope})
        request = ConnectorRequest(ConnectorContext("corr", "service", "aot", "internal",
            "microsoft_graph.mail.message.read", requester_kind="service"),
            {"mailbox": MAIL, "message_id": "item", "microsoft_arc": self.trust})
        self.assertFalse(connector.execute(request).data["item"]["sender_verified"])
        scope["microsoft_arc"] = self.trust
        item = connector.execute(request).data["item"]
        self.assertTrue(item["sender_verified"])
        self.assertNotIn("internetMessageHeaders", item)
        self.assertNotIn(SEALER, repr(item))
        self.assertNotIn(SEALER, repr(connector.audit.mock_calls))
        graph.request.return_value = dict(graph_message(self.rows), id="wrong")
        self.assertFalse(connector.execute(request).data["item"]["sender_verified"])
