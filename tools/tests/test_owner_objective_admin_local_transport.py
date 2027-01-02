"""Fixture-only local audit and fixed Graph transport checks; no actual login."""
from dataclasses import replace
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_owner_objective_admin_admission_contract import sample_scope
from tools.owner_objective_admin_admission_contract import Denied, Intent
from tools.owner_objective_admin_teams_handoff import (
    AdministrativeReadback, TeamsScope, validate_authenticated_admin_readback,
    retained_readback_material, verify_retained_readback_material,
)
from tools.owner_objective_admin_local_transport import (
    ATTESTATION, _actual_session, _read_graph_decision, _graph_get, _read_hidden_token, validate_session_evidence,
)


class LocalTransportTests(unittest.TestCase):
    def setUp(self):
        packet = sample_scope()
        self.scope = TeamsScope(packet, packet.tenant, "fixture-chat", "fixture-admin", 1, 100)
        self.readback = AdministrativeReadback(packet.tenant, "fixture-chat", "fixture-admin",
            "fixture-message", packet.owner_oid, None, self.scope.decision_text,
            "1970-01-01T00:00:10Z", None, None, 20, 1000, 41, "/dev/tty", ATTESTATION)
        p = patch("tools.owner_objective_admin_local_transport.pwd.getpwnam",
                  return_value=SimpleNamespace(pw_name="fixture-admin", pw_uid=1000))
        p.start(); self.addCleanup(p.stop)

    def test_attested_fields_bound_to_exact_decision_and_retained(self):
        self.assertEqual(validate_session_evidence(self.scope, self.readback), self.readback)
        proof = validate_authenticated_admin_readback(self.scope, self.readback, now=25)
        intent = Intent(self.scope.packet.fingerprint, proof, 25)
        raw = retained_readback_material(self.scope, self.readback, intent)
        self.assertEqual(verify_retained_readback_material(self.scope, intent, raw), proof)
        changed = replace(self.readback, local_audit_session=42)
        self.assertNotEqual(validate_authenticated_admin_readback(self.scope, changed, now=25), proof)
        with self.assertRaises(Denied): retained_readback_material(self.scope, changed, intent)

    def test_denies_missing_wrong_or_unset_audit_identity(self):
        for change in ({"local_uid": None}, {"local_uid": 0}, {"local_uid": 2000},
                       {"local_audit_session": None}, {"local_audit_session": 4294967295},
                       {"local_terminal": "stdin"}, {"direct_readback_attestation": "Approved"}):
            with self.subTest(change=change), self.assertRaises(Denied):
                validate_session_evidence(self.scope, replace(self.readback, **change))

    def test_kernel_session_and_foreground_terminal_not_environment(self):
        prefix = "tools.owner_objective_admin_local_transport."
        with patch(prefix+"os.geteuid", return_value=0), \
             patch(prefix+"sys.flags", SimpleNamespace(isolated=True)), \
             patch(prefix+"sys.dont_write_bytecode", True), \
             patch(prefix+"_audit_number", side_effect=[1000, 41]), \
             patch(prefix+"os.fstat", return_value=SimpleNamespace(st_mode=stat.S_IFCHR)), \
             patch(prefix+"os.isatty", return_value=True), \
             patch(prefix+"os.tcgetpgrp", return_value=12), \
             patch(prefix+"os.getpgrp", return_value=12):
            self.assertEqual(_actual_session(self.scope, 9), (1000, 41))

    def test_nonroot_or_wrong_audit_session_denied(self):
        prefix = "tools.owner_objective_admin_local_transport."
        with patch(prefix+"os.geteuid", return_value=1000), self.assertRaises(Denied):
            _actual_session(self.scope, 9)
        with patch(prefix+"os.geteuid", return_value=0), \
             patch(prefix+"sys.flags", SimpleNamespace(isolated=True)), \
             patch(prefix+"sys.dont_write_bytecode", True), \
             patch(prefix+"_audit_number", side_effect=[2000, 41]), self.assertRaises(Denied):
            _actual_session(self.scope, 9)


    def test_graph_fetches_actor_and_exact_message(self):
        from copy import deepcopy
        prefix = "tools.owner_objective_admin_local_transport."
        message = {"id":"12345", "chatId": self.scope.conversation_id,
                   "messageType":"message", "lastEditedDateTime":None,
                   "deletedDateTime":None, "createdDateTime":"1970-01-01T00:00:10Z",
                   "from":{"application":None, "user":{"id":self.scope.packet.owner_oid,
                        "tenantId":self.scope.actual_tenant, "userIdentityType":"aadUser"}},
                   "body":{"contentType":"html", "content":"<div><p>"+self.scope.decision_text+"</p></div>"}}
        actor = {"id":self.scope.packet.owner_oid}
        with patch(prefix+"_graph_get", side_effect=[actor,message]) as get, \
             patch(prefix+"time.time", return_value=20):
            evidence = _read_graph_decision(self.scope,"fixture_token","12345",1000,41)
            self.assertEqual(evidence.exact_text,self.scope.decision_text)
            self.assertEqual(evidence.direct_readback_attestation,ATTESTATION)
            self.assertEqual([c.args[0] for c in get.call_args_list],
                ["/v1.0/me?$select=id","/v1.0/me/chats/fixture-chat/messages/12345"])
            validate_authenticated_admin_readback(self.scope,evidence,now=25)
        for mutate in (
            lambda m:m.update(id="bad"),
            lambda m:m.update(chatId="foreign"),
            lambda m:m.update(lastEditedDateTime="1970-01-01T00:00:13Z"),
            lambda m:m.pop("deletedDateTime"),
            lambda m:m.update(deletedDateTime="1970-01-01T00:00:13Z"),
            lambda m:m["from"].update(application={"id":"bot"}),
            lambda m:m["from"]["user"].update(tenantId="foreign"),
            lambda m:m["from"]["user"].update(id="foreign"),
            lambda m:m["body"].update(content="<span hidden>"+self.scope.decision_text+"</span>"),
            lambda m:m["body"].update(content="APPROVED"),
            lambda m:m.update(onBehalfOf={"id":"foreign"}),
            lambda m:m.update(attachments=[{"id":"file"}])):
            modified=deepcopy(message); mutate(modified)
            with patch(prefix+"_graph_get", side_effect=[actor,modified]), self.assertRaises(Denied):
                _read_graph_decision(self.scope,"fixture_token","12345",1000,41)
        with patch(prefix+"_graph_get", return_value={"id":"foreign"}) as get, self.assertRaises(Denied):
            _read_graph_decision(self.scope,"fixture_token","12345",1000,41)
        self.assertEqual(get.call_count,1)
        with patch(prefix+"_graph_get") as get, self.assertRaises(Denied):
            _read_graph_decision(self.scope,"fixture_token","../foreign",1000,41)
        get.assert_not_called()

    def test_direct_graph_fetch_rejects_redirect_and_bad_response(self):
        prefix = "tools.owner_objective_admin_local_transport."
        with patch(prefix+"ssl.create_default_context") as tls, \
             patch(prefix+"http.client.HTTPSConnection") as ctor:
            conn=ctor.return_value
            conn.getresponse.return_value.status=302
            with self.assertRaises(Denied):
                _graph_get("/v1.0/me?$select=id","fixture_token_"*3)
            ctor.assert_called_once_with("graph.microsoft.com",timeout=15,context=tls.return_value)
            tls.assert_called_once_with(cafile="/etc/ssl/certs/ca-certificates.crt")
            conn.request.assert_called_once()
            conn.close.assert_called_once()
            conn.getresponse.return_value.status=200
            conn.getresponse.return_value.read.return_value=b'{"id":"owner"}'
            self.assertEqual(_graph_get("/v1.0/me?$select=id","fixture_token_"*3),{"id":"owner"})


    def test_long_hidden_token_reads_full_real_pty_and_restores_mode(self):
        import os
        import pty
        import termios
        import threading
        import time
        master, slave = pty.openpty()
        before = termios.tcgetattr(slave)
        token = "z"*5000
        try:
            def supply():
                # Wait for the actual terminal reader to turn off canonical
                # mode and echo, then deliver the real long token.
                for _ in range(500):
                    mode = termios.tcgetattr(slave)[3]
                    if not mode & (termios.ICANON | termios.ECHO):
                        payload=(token+"\n").encode()
                        while payload:
                            payload=payload[os.write(master,payload):]
                        return
                    time.sleep(.002)
                os.close(master)
            worker=threading.Thread(target=supply, daemon=True)
            worker.start()
            self.assertEqual(_read_hidden_token(slave),token)
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(termios.tcgetattr(slave),before)
        finally:
            os.close(slave)
            try: os.close(master)
            except OSError: pass


if __name__ == "__main__":
    unittest.main()


class LocalInvocationAuthorityTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from test_owner_objective_admin_admission_contract import sample_scope
        from tools.owner_objective_admin_local_transport import LocalAdminScope
        self.scope = LocalAdminScope(sample_scope(), "fixture-admin", 10, 910)

    def test_only_actual_local_audit_session_can_supply_invocation(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools.owner_objective_admin_local_transport import (
            ExactLocalAdministratorInvocation, LOCAL_AUTHORITY_KIND, validate_local_decision,
        )
        from tools.owner_objective_admin_admission_contract import Denied
        with patch("tools.owner_objective_admin_local_transport.os.open", return_value=91), \
             patch("tools.owner_objective_admin_local_transport.os.close"), \
             patch("tools.owner_objective_admin_local_transport._actual_session", return_value=(1000, 444)), \
             patch("tools.owner_objective_admin_local_transport.time.time", return_value=30), \
             patch("tools.owner_objective_admin_local_transport.pwd.getpwnam",
                   return_value=SimpleNamespace(pw_name="fixture-admin", pw_uid=1000)):
            proof = ExactLocalAdministratorInvocation().observe(self.scope)
            self.assertEqual(proof.authority_kind, LOCAL_AUTHORITY_KIND)
            self.assertEqual((proof.local_uid, proof.local_audit_session), (1000, 444))
            self.assertFalse(hasattr(proof, "message_id"))
            self.assertEqual(validate_local_decision(self.scope, proof, now=30), proof)
            with self.assertRaises(Denied):
                validate_local_decision(self.scope, proof, now=910)
        with patch("tools.owner_objective_admin_local_transport.os.open", return_value=91), \
             patch("tools.owner_objective_admin_local_transport.os.close"), \
             patch("tools.owner_objective_admin_local_transport._actual_session", side_effect=[(1000, 444), (1000, 445)]), \
             patch("tools.owner_objective_admin_local_transport.time.time", return_value=30):
            with self.assertRaises(Denied):
                ExactLocalAdministratorInvocation().observe(self.scope)

    def test_local_record_is_not_a_teams_receipt_and_rejects_mutation(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools.owner_objective_admin_local_transport import (
            VerifiedLocalDecision, LOCAL_AUTHORITY_KIND, retained_local_material,
            verify_retained_local_material, validate_local_decision)
        from tools.owner_objective_admin_admission_contract import Intent, canonical, digest, Denied
        material = dict(scope_sha256=self.scope.packet.fingerprint, administrator="fixture-admin",
                        local_uid=1000, local_audit_session=444,
                        issued=30, expires=910, authority_kind=LOCAL_AUTHORITY_KIND)
        proof = VerifiedLocalDecision(**material, evidence_sha256=digest(canonical(material)))
        with patch("tools.owner_objective_admin_local_transport.pwd.getpwnam",
                   return_value=SimpleNamespace(pw_name="fixture-admin", pw_uid=1000)):
            intent = Intent(self.scope.packet.fingerprint, proof, 31)
            raw = retained_local_material(self.scope, intent)
            self.assertEqual(verify_retained_local_material(self.scope, intent, raw), proof)
            self.assertNotIn(b"message_id", raw)
            self.assertNotIn(b"native_receipt", raw)
            for changed in (replace(proof, local_uid=0), replace(proof, local_audit_session=445),
                            replace(proof, administrator="other"), replace(proof, scope_sha256="a"*64)):
                with self.subTest(changed=changed), self.assertRaises(Denied):
                    validate_local_decision(self.scope, changed, now=31)
            with self.assertRaises(Denied):
                verify_retained_local_material(self.scope, intent, raw+b" ")
