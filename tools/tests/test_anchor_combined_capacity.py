"""Synthetic combined-closure checks; no trust enrollment or Root effects."""
import ast
from pathlib import Path
import unittest
from tools import owner_objective_current_scope as scope

SOURCE=(Path(__file__).resolve().parents[1]/'owner_objective_maintenance_anchor.py').read_text()

def extended(name, value):
    tree=ast.parse(SOURCE)
    for node in tree.body:
        if (isinstance(node,ast.Assign) and len(node.targets)==1
                and isinstance(node.targets[0],ast.Name) and node.targets[0].id==name):
            node.value.elts.append(ast.parse(repr(value),mode='eval').body)
            ast.fix_missing_locations(tree)
            return ast.unparse(tree).encode()
    raise AssertionError('declaration missing')

class CombinedCapacityTests(unittest.TestCase):
    def test_combined_closure_preserves_both_dependencies(self):
        actions, files=scope.anchor_source_declarations(SOURCE.encode(),scope.ANCHOR_FILES)
        self.assertEqual(len(actions),13)
        self.assertEqual(len(files),47)
        self.assertIn('implementation/kernel/native_release_selection.py',files)
        self.assertIn('tools/owner_objective_sharepoint_release.py',files)
        self.assertFalse(any('DNSFILTER' in row['action_id'] for row in actions))

    def test_dnsfilter_action_exceeds_current_catalogue(self):
        action={'action_id':'RECOVER-EXACT-DNSFILTER-IDENTITY',
                'scope_schema_id':'dnsfilter-identity-recovery-v1',
                'title':'Synthetic DNSFilter recovery'}
        with self.assertRaisesRegex(PermissionError,'ACTION_CATALOGUE'):
            scope.anchor_source_declarations(extended('MAINTENANCE_ACTION_SCOPES',action),scope.ANCHOR_FILES)

    def test_new_dependency_exceeds_current_extension_cap(self):
        with self.assertRaisesRegex(PermissionError,'REQUIRED_RECOVERY_ACTIONS'):
            scope.anchor_source_declarations(
                extended('ANCHOR_EXTENSION_FILES','tools/dnsfilter_synthetic_fixture.py'),scope.ANCHOR_FILES)

if __name__=='__main__': unittest.main()
