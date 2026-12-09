import unittest
from datetime import datetime, timedelta, timezone

from aera.bank_feeds import BankFeedBook, BankFeedError, BankFeedScheduler


class Adapter:
    provider = "simplefin"

    def __init__(self):
        self.calls = 0
        self.failures_remaining = 0

    def fetch(self, *, account_id, credential):
        self.calls += 1
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise RuntimeError("transport rejected secret-token")
        return {"sync_id": f"sync-{self.calls}",
                "transactions": ({"id": f"tx-{self.calls}", "amount": "4.20"},)}


class BankFeedSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
        self.book = BankFeedBook()
        self.book.grant_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        self.adapter = Adapter()
        self.resolved = []

        def resolve(reference):
            self.resolved.append(reference)
            return "secret-token"

        self.scheduler = BankFeedScheduler(self.book, {"simplefin": self.adapter}, resolve)

    def test_due_schedule_resolves_external_credential_once_and_advances_cadence(self):
        self.scheduler.create_schedule("daily-1", provider="simplefin", account_id="bank-1",
                                       consent_id="consent-1", credential_ref="secret-store/bank-1",
                                       interval_seconds=3600, next_run_at=self.now)
        self.assertEqual(self.scheduler.run_due(now=self.now - timedelta(seconds=1)), ())
        result = self.scheduler.run_due(now=self.now)
        self.assertEqual(result[0]["status"], "succeeded")
        self.assertEqual(result[0]["sync_id"], "sync-1")
        self.assertEqual(self.resolved, ["secret-store/bank-1"])
        self.assertNotIn("secret-token", repr(self.scheduler.schedules))
        self.assertEqual(self.scheduler.schedules[0]["next_run_at"], self.now + timedelta(seconds=3600))
        self.assertEqual(self.scheduler.run_due(now=self.now + timedelta(minutes=30)), ())

    def test_failed_runs_use_bounded_exponential_retry_without_secret_leaks(self):
        self.adapter.failures_remaining = 2
        self.scheduler.create_schedule("daily-1", provider="simplefin", account_id="bank-1",
                                       consent_id="consent-1", credential_ref="vault:bank-1",
                                       interval_seconds=300, next_run_at=self.now)
        failed = self.scheduler.run_due(now=self.now)
        self.assertEqual(failed[0]["status"], "failed")
        self.assertNotIn("secret-token", repr(failed))
        self.assertEqual(failed[0]["retry_at"], self.now + timedelta(seconds=60))
        self.assertEqual(self.scheduler.schedules[0]["next_run_at"], failed[0]["retry_at"])
        self.assertEqual(self.scheduler.run_due(now=self.now + timedelta(seconds=59)), ())
        retried = self.scheduler.run_due(now=self.now + timedelta(seconds=60))
        self.assertEqual(retried[0]["status"], "failed")
        self.assertEqual(retried[0]["retry_at"], self.now + timedelta(seconds=180))
        self.assertEqual(self.scheduler.run_due(now=self.now + timedelta(seconds=179)), ())
        succeeded = self.scheduler.run_due(now=self.now + timedelta(seconds=180))
        self.assertEqual(succeeded[0]["status"], "succeeded")
        self.assertEqual(self.scheduler.schedules[0]["failure_count"], 0)

    def test_revoked_consent_blocks_due_run_and_authorization_precedes_secret_resolution(self):
        from aera.permissions import Role, UserPermissions, PermissionDenied
        self.scheduler.create_schedule("daily-1", provider="simplefin", account_id="bank-1",
                                       consent_id="consent-1", credential_ref="vault:bank-1",
                                       interval_seconds=300, next_run_at=self.now)
        denied = UserPermissions("reader", Role.VIEWER, ("another-company",))
        with self.assertRaises(PermissionDenied):
            self.scheduler.run_due(now=self.now, permissions=denied, company_id="company-1")
        self.assertEqual(self.resolved, [])
        self.book.revoke_consent(provider="simplefin", account_id="bank-1", consent_id="consent-1")
        result = self.scheduler.run_due(now=self.now)
        self.assertEqual(result[0]["status"], "consent_revoked")
        self.assertEqual(self.adapter.calls, 0)

    def test_schedule_rejects_naive_time_duplicate_and_unconsented_account(self):
        with self.assertRaises(BankFeedError):
            self.scheduler.create_schedule("bad", provider="simplefin", account_id="bank-1",
                                           consent_id="consent-1", credential_ref="vault:bank-1",
                                           interval_seconds=30, next_run_at=self.now)
        with self.assertRaises(BankFeedError):
            self.scheduler.create_schedule("bad", provider="simplefin", account_id="bank-1",
                                           consent_id="consent-1", credential_ref="vault:bank-1",
                                           interval_seconds=300,
                                           next_run_at=datetime(2026, 12, 9, 12))
        with self.assertRaises(BankFeedError):
            self.scheduler.create_schedule("bad", provider="simplefin", account_id="bank-2",
                                           consent_id="consent-1", credential_ref="vault:bank-2",
                                           interval_seconds=300, next_run_at=self.now)


if __name__ == "__main__":
    unittest.main()
