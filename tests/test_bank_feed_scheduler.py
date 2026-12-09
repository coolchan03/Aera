import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from aera.bank_feeds import (BankFeedBook, BankFeedError, BankFeedScheduler,
                             SQLiteBankFeedScheduleStore)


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

    def test_schedule_and_run_history_survive_scheduler_restart_without_saving_consent_secret(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            store = SQLiteBankFeedScheduleStore(path)
            first = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                      lambda reference: "secret-token", schedule_store=store)
            first.create_schedule("durable-1", provider="simplefin", account_id="bank-1",
                                  consent_id="consent-1", credential_ref="vault:bank-1",
                                  interval_seconds=3600, next_run_at=self.now)

            restarted = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token",
                                          schedule_store=SQLiteBankFeedScheduleStore(path))
            self.assertEqual(restarted.schedules[0]["schedule_id"], "durable-1")
            self.assertNotIn("consent_id", restarted.schedules[0])
            result = restarted.run_due(now=self.now)
            self.assertEqual(result[0]["status"], "succeeded")

            reopened = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                         lambda reference: "secret-token",
                                         schedule_store=SQLiteBankFeedScheduleStore(path))
            self.assertEqual(reopened.schedules[0]["status"], "succeeded")
            self.assertEqual(reopened.schedules[0]["last_sync_id"], "sync-1")
            self.assertEqual(reopened.history[0]["status"], "succeeded")
            stored_bytes = path.read_bytes()
            self.assertNotIn(b"consent-1", stored_bytes)
            self.assertNotIn(b"secret-token", stored_bytes)

    def test_two_workers_cannot_claim_the_same_due_schedule(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            store = SQLiteBankFeedScheduleStore(path)
            competing = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token",
                                          schedule_store=SQLiteBankFeedScheduleStore(path))
            nested_results = []

            def resolve_after_competing_worker(reference):
                nested_results.extend(competing.run_due(now=self.now))
                return "secret-token"

            first = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                      resolve_after_competing_worker, schedule_store=store)
            first.create_schedule("shared-1", provider="simplefin", account_id="bank-1",
                                  consent_id="consent-1", credential_ref="vault:bank-1",
                                  interval_seconds=3600, next_run_at=self.now)
            competing = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token",
                                          schedule_store=SQLiteBankFeedScheduleStore(path))

            result = first.run_due(now=self.now)

            self.assertEqual(len(result), 1)
            self.assertEqual(nested_results, [])
            self.assertEqual(self.adapter.calls, 1)

    def test_abandoned_schedule_claim_can_be_recovered_after_lease_expiry(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            store = SQLiteBankFeedScheduleStore(path)
            self.scheduler = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                               lambda reference: "secret-token", schedule_store=store)
            self.scheduler.create_schedule("lease-1", provider="simplefin", account_id="bank-1",
                                           consent_id="consent-1", credential_ref="vault:bank-1",
                                           interval_seconds=3600, next_run_at=self.now)

            first = store.claim_due("lease-1", self.now)

            self.assertIsNotNone(first)
            self.assertIsNone(store.claim_due("lease-1", self.now + timedelta(seconds=899)))
            recovered = store.claim_due("lease-1", self.now + timedelta(seconds=900))
            self.assertIsNotNone(recovered)
            self.assertNotEqual(recovered, first)

    def test_live_schedule_claim_can_be_renewed_and_expired_claim_cannot_be_revived(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            store = SQLiteBankFeedScheduleStore(path)
            scheduler = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token", schedule_store=store)
            scheduler.create_schedule("renew-1", provider="simplefin", account_id="bank-1",
                                      consent_id="consent-1", credential_ref="vault:bank-1",
                                      interval_seconds=3600, next_run_at=self.now)
            token = store.claim_due("renew-1", self.now, lease_seconds=900)

            store.renew_claim("renew-1", token, self.now + timedelta(seconds=800),
                              lease_seconds=1200)
            self.assertIsNone(store.claim_due(
                "renew-1", self.now + timedelta(seconds=1000), lease_seconds=900))
            with self.assertRaises(BankFeedError):
                store.renew_claim("renew-1", "another-worker", self.now + timedelta(seconds=1001))
            replacement = store.claim_due(
                "renew-1", self.now + timedelta(seconds=2000), lease_seconds=900)
            self.assertIsNotNone(replacement)
            with self.assertRaises(BankFeedError):
                store.renew_claim("renew-1", token, self.now + timedelta(seconds=2001))

    def test_schedule_cancellation_survives_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            store = SQLiteBankFeedScheduleStore(path)
            scheduler = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token", schedule_store=store)
            scheduler.create_schedule("cancel-1", provider="simplefin", account_id="bank-1",
                                      consent_id="consent-1", credential_ref="vault:bank-1",
                                      interval_seconds=3600, next_run_at=self.now)
            scheduler.cancel_schedule("cancel-1")

            restarted = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token",
                                          schedule_store=SQLiteBankFeedScheduleStore(path))
            self.assertEqual(restarted.schedules[0]["status"], "cancelled")
            self.assertFalse(restarted.schedules[0]["enabled"])
            self.assertEqual(restarted.run_due(now=self.now), ())

    def test_failed_run_backoff_and_count_survive_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            store = SQLiteBankFeedScheduleStore(path)
            self.adapter.failures_remaining = 1
            scheduler = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token", schedule_store=store)
            scheduler.create_schedule("retry-1", provider="simplefin", account_id="bank-1",
                                      consent_id="consent-1", credential_ref="vault:bank-1",
                                      interval_seconds=300, next_run_at=self.now)
            failed = scheduler.run_due(now=self.now)
            self.assertEqual(failed[0]["status"], "failed")

            restarted = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token",
                                          schedule_store=SQLiteBankFeedScheduleStore(path))
            self.assertEqual(restarted.schedules[0]["failure_count"], 1)
            self.assertEqual(restarted.run_due(now=self.now + timedelta(seconds=59)), ())
            retried = restarted.run_due(now=self.now + timedelta(seconds=60))
            self.assertEqual(retried[0]["status"], "succeeded")

    def test_persisted_schedule_with_revoked_consent_never_resolves_credentials(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bank-feed-schedules.sqlite"
            scheduler = BankFeedScheduler(self.book, {"simplefin": self.adapter},
                                          lambda reference: "secret-token",
                                          schedule_store=SQLiteBankFeedScheduleStore(path))
            scheduler.create_schedule("revoke-1", provider="simplefin", account_id="bank-1",
                                      consent_id="consent-1", credential_ref="vault:bank-1",
                                      interval_seconds=3600, next_run_at=self.now)
            self.book.revoke_consent(provider="simplefin", account_id="bank-1",
                                     consent_id="consent-1")
            resolved = []
            restarted = BankFeedScheduler(
                self.book, {"simplefin": self.adapter},
                lambda reference: resolved.append(reference) or "secret-token",
                schedule_store=SQLiteBankFeedScheduleStore(path))

            result = restarted.run_due(now=self.now)

            self.assertEqual(result[0]["status"], "consent_revoked")
            self.assertEqual(resolved, [])



if __name__ == "__main__":
    unittest.main()
