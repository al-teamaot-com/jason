import copy
import hashlib
import json
import tempfile
from pathlib import Path
import unittest

from jason_runtime.autotask_notification_catalog import AutotaskNotificationCatalog, NotificationCatalogError, REFERENCE_POLICY_FILE, REFERENCE_CATALOG_FILE

GROUPS = ('Projects', 'Service Desk')


def record(id, group, i, *, active=True, body=True, events=(), rules='0', name=None):
    meta = {'name': name or f'Template {id}', 'active': active, 'updated': '12/17/2026 01:00 PM', 'rules': rules, 'description': 'follow-up'}
    return {'id': id, 'group': group, 'metadata': meta, 'subject': 'Approved subject', 'html': '<p>Fixed message</p>' if body else None,
            'bodyStatus': 'html_extracted' if body else 'masked_plain_text', 'associatedEventCandidates': list(events),
            'sourceOccurrences': [{'group': group, 'sourceRowIndex': i, 'metadata': copy.deepcopy(meta), 'checkedControls': []}], 'dispatchVerified': True}


def snapshot(records, day='2026-12-17'):
    return {'schemaVersion': '1.0', 'captureDate': day, 'summary': {'uniqueTemplateIds': len(records), 'listedOccurrences': sum(len(r['sourceOccurrences']) for r in records),
        'unresolvedRecordReads': 0, 'categories': {g: {'listedOccurrences': sum(len(r['sourceOccurrences']) for r in records if r['group'] == g)} for g in GROUPS}}, 'templates': records}


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = AutotaskNotificationCatalog()
        self.rows = [record(1, 'Projects', 0), record(2, 'Service Desk', 0, events=('Ticket created',), rules='1'),
                     record(3, 'Service Desk', 1, active=False), record(4, 'Service Desk', 2, body=False)]
    def load(self, rows=None, day='2026-12-17'):
        return self.catalog.import_snapshot(snapshot(rows if rows is not None else self.rows, day), expected_categories=GROUPS)
    def test_import_idempotent(self):
        self.assertEqual(self.load().added, (1,2,3,4))
        self.assertEqual(self.load().unchanged, (1,2,3,4))
    def test_exact_context_and_no_authority(self):
        self.load()
        self.assertEqual([x['template_id'] for x in self.catalog.candidates(entity_group='Projects', event=None)], [1])
        self.assertEqual(self.catalog.candidates(entity_group='Service Desk', event=None), ())
        match = self.catalog.candidates(entity_group='Service Desk', event='Ticket created')[0]
        self.assertEqual(match['workflow_rule_count'], 1)
        self.assertFalse(match['send_authorized'])
        self.assertEqual(self.catalog.candidates(entity_group='Projects', event='Ticket created'), ())
        self.assertEqual(self.catalog.candidates(entity_group='Service Desk', event='Wrong event'), ())
    def test_update_deactivate_remove(self):
        self.load()
        rows = copy.deepcopy(self.rows[:2]); rows[1]['metadata']['active'] = False; rows[1]['sourceOccurrences'][0]['metadata']['active'] = False
        delta = self.load(rows)
        self.assertEqual(delta.changed, (2,)); self.assertEqual(delta.removed, (3,4))
        self.assertEqual(self.catalog.candidates(entity_group='Service Desk', event='Ticket created'), ())
        self.assertEqual(self.catalog.record_count, 2)
    def test_partial_does_not_retire(self):
        self.load(); partial = snapshot(copy.deepcopy(self.rows)); partial['summary']['unresolvedRecordReads'] = 1
        with self.assertRaises(NotificationCatalogError): self.catalog.import_snapshot(partial, expected_categories=GROUPS)
        self.assertEqual(self.catalog.record_count, 4)
    def test_duplicate_id_and_bad_row(self):
        with self.assertRaises(NotificationCatalogError): self.load(self.rows + [self.rows[0]])
        altered = copy.deepcopy(self.rows); altered[1]['sourceOccurrences'][0]['sourceRowIndex'] = 9
        with self.assertRaises(NotificationCatalogError): self.load(altered)
    def test_stale_snapshot_does_not_change(self):
        self.load(day='2026-12-18')
        with self.assertRaises(NotificationCatalogError): self.load(day='2026-12-17')
    def test_missing_category_fails(self):
        bad = snapshot(self.rows); del bad['summary']['categories']['Projects']
        with self.assertRaises(NotificationCatalogError): self.catalog.import_snapshot(bad, expected_categories=GROUPS)
    def test_listing_refresh(self):
        self.load(); listing = {g: [copy.deepcopy(r['metadata']) for r in self.rows if r['group']==g] for g in GROUPS}
        self.assertEqual(self.catalog.plan_listing_refresh(listing, expected_categories=GROUPS)['detail_reads'], ())
        listing['Service Desk'][0]['updated']='12/17/2026 02:00 PM'; listing['Service Desk'].pop(); listing['Projects'].append({'name':'New'})
        plan = self.catalog.plan_listing_refresh(listing, expected_categories=GROUPS)
        self.assertEqual({x['name'] for x in plan['detail_reads']}, {'New','Template 2'})
        self.assertEqual(plan['missing_candidate_ids'], (4,)); self.assertFalse(plan['retire_authorized'])
    def test_config_load_reload_and_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raw = json.dumps(snapshot(self.rows)).encode()
            (folder / REFERENCE_CATALOG_FILE).write_bytes(raw)
            policy = {'version': 1, 'enabled': True, 'catalog_filename': REFERENCE_CATALOG_FILE,
                      'snapshot_sha256': hashlib.sha256(raw).hexdigest(), 'expected_categories': list(GROUPS)}
            path = folder / REFERENCE_POLICY_FILE
            path.write_text(json.dumps(policy))
            self.assertEqual(self.catalog.reload_config(path).added, (1, 2, 3, 4))
            self.assertEqual(self.catalog.reload_config(path).unchanged, (1, 2, 3, 4))
            self.assertEqual(self.catalog.snapshot_sha256, policy['snapshot_sha256'])
            (folder / REFERENCE_CATALOG_FILE).write_bytes(raw + b' ')
            with self.assertRaises(NotificationCatalogError): self.catalog.reload_config(path)
            self.assertEqual(self.catalog.record_count, 0)
            self.assertIsNone(self.catalog.snapshot_sha256)
            self.assertEqual(self.catalog.candidates(entity_group='Projects', event=None), ())

    def test_disabled_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / REFERENCE_POLICY_FILE
            for policy in ({'version': 1, 'enabled': False}, {'version': 1, 'enabled': True, 'catalog_filename': '../approved.json'}):
                self.load()
                path.write_text(json.dumps(policy))
                with self.assertRaises(NotificationCatalogError): self.catalog.reload_config(path)
                self.assertEqual(self.catalog.record_count, 0)

    def test_duplicate_json_keys_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / REFERENCE_POLICY_FILE
            path.write_text('{"version":1,"enabled":true,"enabled":false}')
            with self.assertRaises(NotificationCatalogError): self.catalog.reload_config(path)

    def test_same_name_different_ids_requires_detail(self):
        x=record(5,'Projects',1,name='Template 1'); self.load(self.rows+[x]); listing={g:[copy.deepcopy(r['metadata']) for r in self.rows+[x] if r['group']==g] for g in GROUPS}
        plan=self.catalog.plan_listing_refresh(listing,expected_categories=GROUPS)
        self.assertEqual(len(plan['detail_reads']),2)


if __name__ == '__main__': unittest.main()
