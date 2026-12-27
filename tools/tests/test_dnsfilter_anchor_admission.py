"""Synthetic exact DNSFilter anchor admission; no Root or production effects."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch
import json
import sys

from tools import owner_objective_maintenance_anchor as anchor
from tools import owner_objective_root_worker as worker
from tools import owner_objective_current_scope as scope


class DNSFilterAnchorAdmission(TestCase):
    def setUp(self):
        self.row={'action_id':'RECOVER-EXACT-DNSFILTER-IDENTITY',
                  'scope_schema_id':'dnsfilter-identity-recovery-v1',
                  'title':'Recover the exact DNSFilter identity',
                  'component_id':'dnsfilter-identity-recovery',
                  'capability_name':'identity.dnsfilter.recover','capability_version':'1.0.0'}
        self.pins={'schema_version':'3.0','source_sha':'a'*40,'files_sha256':{},
                   'admitted_actions':[self.row], 'generation_id':'bootstrap','bootstrap_sha256':'b'*64}

    def call(self):
        out=StringIO()
        with patch.object(anchor,'verify_anchor',return_value=(self.pins,None)), \
             patch.object(anchor,'route_bootstrap'), \
             patch.object(sys,'argv',['anchor','dnsfilter-identity-admission']),redirect_stdout(out):
            anchor.main()
        return json.loads(out.getvalue())

    def test_exact_admission_is_read_only_and_typed(self):
        self.assertEqual(self.call(),{'action_id':self.row['action_id'],
            'scope_schema_id':self.row['scope_schema_id'],
            'capability_name':self.row['capability_name'],'capability_version':'1.0.0'})

    def test_unregistered_or_wrong_contract_is_denied(self):
        for rows in ([],[dict(self.row,capability_name='release.production.native.promote')],
                     [dict(self.row,component_id='coordinated-release')], [self.row,self.row]):
            with self.subTest(rows=rows):
                self.pins['admitted_actions']=rows
                with self.assertRaises(PermissionError): self.call()

    def test_no_requester_selected_arguments_or_shell(self):
        with patch('subprocess.run') as run:
            with self.assertRaisesRegex(PermissionError,'DNSFILTER_ADMISSION_EXACT'):
                worker.anchor_call('dnsfilter-identity-admission','unexpected')
            run.assert_not_called()

    def test_read_only_anchor_call_is_fixed_and_bounded(self):
        expected={'action_id':self.row['action_id'],
                  'scope_schema_id':self.row['scope_schema_id'],
                  'capability_name':self.row['capability_name'],'capability_version':'1.0.0'}
        with patch('subprocess.run',return_value=SimpleNamespace(
                returncode=0,stdout=json.dumps(expected).encode())) as run:
            self.assertEqual(worker.anchor_call('dnsfilter-identity-admission'),expected)
        argv=run.call_args.args[0]
        self.assertEqual(argv[-1],'dnsfilter-identity-admission')
        self.assertEqual(run.call_args.kwargs['timeout'],10)

    def test_literal_catalogue_keeps_existing_bound(self):
        source=Path(anchor.__file__).read_bytes()
        actions,_=scope.anchor_source_declarations(source,scope.ANCHOR_FILES)
        self.assertEqual(len(actions),13)
        self.assertIn(self.row,actions)
        self.assertEqual(sum(1 for x in actions if x['action_id']==self.row['action_id']),1)


if __name__ == '__main__': main()
