from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from kernel.client_boundaries import (
    BoundaryConflictError, BoundaryStatus, SQLiteClientBoundaryRepository,
    SQLiteClientBoundaryStore, SQLiteOnboardingTransactionRepository,
)
from kernel.client_boundaries.enrollment import WholeOrganizationMapping, stage_verified_mapping


class CreateOnlyEnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "boundaries.sqlite3"
        self.store = SQLiteClientBoundaryStore(self.path)
        self.addCleanup(self.store.close)
        self.repo = SQLiteClientBoundaryRepository(self.store)
        self.transactions = SQLiteOnboardingTransactionRepository(self.store)
        self.mapping = WholeOrganizationMapping("client-fixture", "provider-fixture", "org-exact",
            "example.test", "whole-org-read", "existing-app")
        self.now = datetime(2026, 12, 20, tzinfo=timezone.utc)

    def stage(self, mapping=None):
        return stage_verified_mapping(mapping or self.mapping, correlation_id="signed-plan-fixture", now=self.now)

    def test_atomic_create_and_independent_bidirectional_readback(self):
        staged = self.stage()
        self.assertIsNone(self.repo.get(staged.boundary.id))
        self.assertIsNone(self.transactions.get(staged.transaction.id))
        self.repo.commit_create_only(staged.boundary, staged.transaction)
        reader = SQLiteClientBoundaryStore(self.path, read_only=True)
        self.addCleanup(reader.close)
        repo = SQLiteClientBoundaryRepository(reader)
        self.assertEqual(repo.find_active_for_client(client_id=self.mapping.client_id,
                         provider=self.mapping.provider), staged.boundary)
        self.assertEqual(repo.find_active_for_external_tenant(provider=self.mapping.provider,
                         external_tenant_id=self.mapping.external_tenant_id), staged.boundary)
        self.assertEqual(SQLiteOnboardingTransactionRepository(reader).get(staged.transaction.id),
                         staged.transaction)
        self.assertEqual(staged.boundary.external_scope_ids, ())

    def test_no_duplicate_or_historical_reactivation(self):
        staged = self.stage()
        self.repo.commit_create_only(staged.boundary, staged.transaction)
        for status in (BoundaryStatus.VALIDATED, BoundaryStatus.OFFBOARDED, BoundaryStatus.REVOKED):
            self.repo.replace(replace(staged.boundary, status=status))
            candidate = self.stage()
            with self.assertRaises(BoundaryConflictError):
                self.repo.commit_create_only(candidate.boundary, candidate.transaction)
            self.assertIsNone(self.transactions.get(candidate.transaction.id))
            self.assertIsNone(self.repo.get(candidate.boundary.id))
            self.assertEqual(self.repo.get(staged.boundary.id).status, status)

    def test_cross_client_and_cross_external_organization_conflicts(self):
        staged = self.stage()
        self.repo.commit_create_only(staged.boundary, staged.transaction)
        for candidate in (replace(self.mapping, client_id="other-client"),
                          replace(self.mapping, external_tenant_id="other-org")):
            new = self.stage(candidate)
            with self.assertRaises(BoundaryConflictError):
                self.repo.commit_create_only(new.boundary, new.transaction)
            self.assertIsNone(self.transactions.get(new.transaction.id))

    def test_mismatched_and_scoped_staging_are_denied(self):
        staged = self.stage()
        for boundary in (replace(staged.boundary, external_scope_ids=("site",)),
                         replace(staged.boundary, application_id="other"),
                         replace(staged.boundary, status=BoundaryStatus.PENDING)):
            with self.assertRaises(BoundaryConflictError):
                self.repo.commit_create_only(boundary, staged.transaction)
        self.assertIsNone(self.transactions.get(staged.transaction.id))

    def test_failed_second_insert_rolls_back_transaction(self):
        staged = self.stage()
        self.repo.commit_create_only(staged.boundary, staged.transaction)
        candidate = self.stage(replace(self.mapping, client_id="other", external_tenant_id="other"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.repo.commit_create_only(replace(candidate.boundary, id=staged.boundary.id), candidate.transaction)
        self.assertIsNone(self.transactions.get(candidate.transaction.id))
        self.assertEqual(self.repo.get(staged.boundary.id), staged.boundary)

    def test_second_connection_cannot_replace_first_mapping(self):
        second = SQLiteClientBoundaryStore(self.path)
        self.addCleanup(second.close)
        staged = self.stage()
        candidate = self.stage()
        self.repo.commit_create_only(staged.boundary, staged.transaction)
        with self.assertRaises(BoundaryConflictError):
            SQLiteClientBoundaryRepository(second).commit_create_only(candidate.boundary, candidate.transaction)
        self.assertIsNone(self.transactions.get(candidate.transaction.id))

    def test_read_only_store_denies_enrollment(self):
        reader = SQLiteClientBoundaryStore(self.path, read_only=True)
        self.addCleanup(reader.close)
        staged = self.stage()
        with self.assertRaises(sqlite3.OperationalError):
            SQLiteClientBoundaryRepository(reader).commit_create_only(staged.boundary, staged.transaction)
        self.assertIsNone(self.transactions.get(staged.transaction.id))

    def test_existing_only_writer_does_not_create_or_repair_database(self):
        missing = self.path.with_name("missing.sqlite3")
        with self.assertRaises(FileNotFoundError):
            SQLiteClientBoundaryStore(missing, existing_only=True)
        self.assertFalse(missing.exists())
        self.path.chmod(0o644)
        with self.assertRaises(PermissionError):
            SQLiteClientBoundaryStore(self.path, existing_only=True)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)
        self.path.chmod(0o600)

    def test_no_wildcard_or_unbounded_scope(self):
        for value in ("*", "?", "tenant/child", "", " client-fixture", "a" * 257):
            with self.assertRaises(ValueError):
                replace(self.mapping, external_tenant_id=value)


if __name__ == "__main__":
    unittest.main()
