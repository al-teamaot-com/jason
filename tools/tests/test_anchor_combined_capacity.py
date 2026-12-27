"""Synthetic combined-closure checks; no trust enrollment or Root effects."""
import ast
from pathlib import Path
import types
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

def capacity_probe(action_limit=13, extension_limit=33):
    """Change bounds in memory only; this does not enroll a successor."""
    text=Path(scope.__file__).read_text()
    for old,new in (("3 <= len(actions) <= 13",f"3 <= len(actions) <= {action_limit}"),
                    ("len(extensions) <= 33",f"len(extensions) <= {extension_limit}")):
        if text.count(old)!=1:
            raise AssertionError('unexpected parser version')
        text=text.replace(old,new)
    probe=types.ModuleType('synthetic_scope_probe')
    exec(compile(text,scope.__file__,'exec'),probe.__dict__)
    return probe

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

    def test_bounded_successor_probe_preserves_existing_declarations(self):
        action={'action_id':'RECOVER-EXACT-DNSFILTER-IDENTITY',
                'scope_schema_id':'dnsfilter-identity-recovery-v1',
                'title':'Synthetic DNSFilter recovery'}
        tree=ast.parse(extended('MAINTENANCE_ACTION_SCOPES',action))
        for node in tree.body:
            if isinstance(node,ast.Assign) and isinstance(node.targets[0],ast.Name) and node.targets[0].id=='ANCHOR_EXTENSION_FILES':
                node.value.elts.append(ast.Constant('tools/dnsfilter_synthetic_fixture.py'))
                break
        candidate=ast.unparse(ast.fix_missing_locations(tree)).encode()
        for action_limit,extension_limit in ((13,33),(14,33),(13,34)):
            with self.subTest(action_limit=action_limit,extension_limit=extension_limit):
                with self.assertRaises(PermissionError):
                    capacity_probe(action_limit,extension_limit).anchor_source_declarations(candidate,scope.ANCHOR_FILES)
        existing_actions,existing_files=scope.anchor_source_declarations(SOURCE.encode(),scope.ANCHOR_FILES)
        actions,files=capacity_probe(14,34).anchor_source_declarations(candidate,scope.ANCHOR_FILES)
        self.assertEqual(actions[:-1],existing_actions)
        self.assertEqual(set(files)-set(existing_files),{'tools/dnsfilter_synthetic_fixture.py'})
        self.assertEqual((len(actions),len(files)),(14,48))

    def test_probe_still_denies_duplicate_action(self):
        actions,_=scope.anchor_source_declarations(SOURCE.encode(),scope.ANCHOR_FILES)
        with self.assertRaisesRegex(PermissionError,'DUPLICATE_ACTION'):
            capacity_probe(14,34).anchor_source_declarations(
                extended('MAINTENANCE_ACTION_SCOPES',actions[0]),scope.ANCHOR_FILES)

if __name__=='__main__': unittest.main()
