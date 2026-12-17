import copy
import sqlite3
import unittest

from jason_runtime.autotask_notification_catalog import AutotaskNotificationCatalog, NotificationCatalogError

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
        self.db = sqlite3.connect(':memory:', isolation_level=None)
        self.catalog = AutotaskNotificationCatalog(self.db)
        self.rows = [record(1, 'Projects', 0), record(2, 'Service Desk', 0, events=('Ticket created',), rules='1'),
                     record(3, 'Service Desk', 1, active=False), record(4, 'Service Desk', 2, body=False)]
    def tearDown(self): self.db.close()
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
        self.assertEqual(self.db.execute('SELECT present FROM autotask_notification_catalog WHERE template_id=3').fetchone()[0], 0)
    def test_partial_does_not_retire(self):
        self.load(); partial = snapshot(copy.deepcopy(self.rows)); partial['summary']['unresolvedRecordReads'] = 1
        with self.assertRaises(NotificationCatalogError): self.catalog.import_snapshot(partial, expected_categories=GROUPS)
        self.assertEqual(self.db.execute('SELECT count(*) FROM autotask_notification_catalog WHERE present=1').fetchone()[0], 4)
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
    def test_same_name_different_ids_requires_detail(self):
        x=record(5,'Projects',1,name='Template 1'); self.load(self.rows+[x]); listing={g:[copy.deepcopy(r['metadata']) for r in self.rows+[x] if r['group']==g] for g in GROUPS}
        plan=self.catalog.plan_listing_refresh(listing,expected_categories=GROUPS)
        self.assertEqual(len(plan['detail_reads']),2)


if __name__ == '__main__': unittest.main()
