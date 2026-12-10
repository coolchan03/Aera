import unittest
from datetime import date
from types import MappingProxyType
import tempfile
from pathlib import Path

from aera.schedules import (AccrualSchedule, PrepaidSchedule, ScheduleError,
                            SQLitePrepaidScheduleStore)


class ScheduleTests(unittest.TestCase):
    def test_company_scopes_identical_schedule_ids_to_separate_durable_books(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePrepaidScheduleStore(Path(folder) / "schedules.sqlite")
            first = PrepaidSchedule("shared-id", "100.00", company_id="company-a",
                                    store=store, create=True)
            second = PrepaidSchedule("shared-id", "200.00", company_id="company-b",
                                     store=store, create=True)
            first.record(entry_id="add", entry_date=date(2026, 1, 1), kind="addition",
                         amount="10.00", source_id="source-a")

            reopened_second = PrepaidSchedule("shared-id", company_id="company-b", store=store)

            self.assertEqual(reopened_second.balance, "200.00")
            self.assertEqual(second.balance, "200.00")

    def test_durable_schedule_reopens_across_periods_and_prevents_duplicate_release(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePrepaidScheduleStore(Path(folder) / "schedules.sqlite")
            schedule = PrepaidSchedule("prepaid-durable", "100.00", company_id="company-1",
                                       store=store, create=True)
            schedule.record(entry_id="release-2026-12", entry_date=date(2026, 12, 31),
                            kind="release", amount="10.00", source_id="release-source-12",
                            run_id="2026-12")
            schedule.record(entry_id="release-2027-01", entry_date=date(2027, 1, 31),
                            kind="release", amount="15.00", source_id="release-source-01",
                            run_id="2027-01")

            reopened = PrepaidSchedule("prepaid-durable", company_id="company-1", store=store)

            self.assertEqual(reopened.balance, "75.00")
            self.assertEqual(reopened.balance_as_of(date(2026, 12, 31)), "90.00")
            self.assertEqual(reopened.balance_as_of(date(2027, 1, 31)), "75.00")
            tie_out = reopened.reconcile_to_ledger(date(2027, 1, 31), "75.00")
            self.assertEqual((tie_out["scheduled_balance"], tie_out["difference"], tie_out["tied"]),
                             ("75.00", "0.00", True))
            self.assertEqual([item["revision"] for item in reopened.revision_history], [1, 2, 3])
            self.assertEqual([item["snapshot"]["balance"] for item in reopened.revision_history],
                             ["100.00", "90.00", "75.00"])
            with self.assertRaises(TypeError):
                reopened.revision_history[1]["snapshot"]["entries"][0]["amount"] = "0"
            with self.assertRaises(ScheduleError):
                reopened.record(entry_id="duplicate", entry_date=date(2027, 1, 31),
                                kind="release", amount="15.00", source_id="new-source",
                                run_id="2027-01")

    def test_schedule_snapshot_rejects_stale_writers_and_retains_revision_number(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePrepaidScheduleStore(Path(folder) / "schedules.sqlite")
            first = PrepaidSchedule("prepaid-stale", "10.00", company_id="company-1",
                                    store=store, create=True)
            stale = PrepaidSchedule("prepaid-stale", company_id="company-1", store=store)
            first.record(entry_id="add-1", entry_date=date(2026, 1, 1), kind="addition",
                         amount="1.00", source_id="source-1")
            self.assertEqual(first.revision, 2)
            with self.assertRaises(ScheduleError):
                stale.record(entry_id="add-2", entry_date=date(2026, 1, 2), kind="addition",
                             amount="2.00", source_id="source-2")
            self.assertEqual(stale.balance, "10.00")
            reopened = PrepaidSchedule("prepaid-stale", company_id="company-1", store=store)
            self.assertEqual((reopened.revision, reopened.balance), (2, "11.00"))

    def test_accrual_liability_schedule_reopens_with_period_balances(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePrepaidScheduleStore(Path(folder) / "schedules.sqlite")
            schedule = AccrualSchedule("accrual-durable", company_id="company-1",
                                       store=store, create=True)
            schedule.record(entry_id="accrue-december", entry_date=date(2026, 12, 31),
                            kind="addition", amount="250.00", source_id="expense-recognition")
            schedule.record(entry_id="pay-january", entry_date=date(2027, 1, 15),
                            kind="release", amount="100.00", source_id="liability-payment",
                            run_id="2027-01")

            reopened = AccrualSchedule("accrual-durable", company_id="company-1", store=store)

            self.assertEqual(reopened.balance, "150.00")
            self.assertEqual(reopened.balance_as_of(date(2026, 12, 31)), "250.00")
            self.assertEqual(reopened.balance_as_of(date(2027, 1, 31)), "150.00")
            tie_out = reopened.reconcile_to_ledger(date(2027, 1, 31), "-150.00")
            self.assertEqual((tie_out["scheduled_balance"], tie_out["ledger_balance"], tie_out["tied"]),
                             ("150.00", "150.00", True))
    def test_release_cannot_make_historical_balance_negative_before_funding(self):
        schedule = PrepaidSchedule("prepaid-dated")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="release-before-add", entry_date=date(2026, 1, 1),
                            kind="release", amount="20.00", source_id="release-source")
        schedule.record(entry_id="funding", entry_date=date(2026, 2, 1), kind="addition",
                        amount="30.00", source_id="funding-source")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="backdated-release", entry_date=date(2026, 1, 15),
                            kind="release", amount="20.00", source_id="release-source-2")
        self.assertEqual(schedule.balance, "30.00")
        self.assertEqual(schedule.balance_as_of(date(2026, 1, 31)), "0")

    def test_addition_release_and_reversal_retain_closing_balance(self):
        schedule = PrepaidSchedule("prepaid-1", "100.00")
        schedule.record(entry_id="add-1", entry_date=date(2026, 1, 1), kind="addition", amount="50.00", source_id="invoice")
        schedule.record(entry_id="release-1", entry_date=date(2026, 2, 1), kind="release", amount="25.00", source_id="release")
        schedule.record(entry_id="reverse-1", entry_date=date(2026, 3, 1), kind="reversal", amount="10.00", source_id="correction",
                        reverses_entry_id="release-1")
        self.assertEqual(schedule.balance, "135.00")
        self.assertEqual(schedule.balance_as_of(date(2026, 1, 31)), "150.00")
        self.assertEqual(schedule.balance_as_of(date(2026, 2, 28)), "125.00")

    def test_release_cannot_exceed_balance_or_reuse_entry(self):
        schedule = PrepaidSchedule("prepaid-1", "10.00")
        schedule.record(entry_id="release-1", entry_date=date(2026, 1, 1), kind="release", amount="10.00", source_id="release")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="release-1", entry_date=date(2026, 1, 2), kind="release", amount="1.00", source_id="release")

    def test_entry_ids_are_normalized_before_duplicate_check(self):
        schedule = PrepaidSchedule("prepaid-1", "10.00")
        schedule.record(entry_id=" release-1 ", entry_date=date(2026, 1, 1),
                        kind="release", amount="1.00", source_id="release")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="release-1", entry_date=date(2026, 1, 2),
                            kind="release", amount="1.00", source_id="release-2")

    def test_entry_kind_is_normalized(self):
        entry = PrepaidSchedule("prepaid-1", "10.00").record(
            entry_id="release-1", entry_date=date(2026, 1, 1), kind=" release ",
            amount="1.00", source_id="release")
        self.assertEqual(entry.kind, "release")

    def test_entries_are_exposed_in_deterministic_id_order(self):
        schedule = PrepaidSchedule("prepaid-1", "10.00")
        schedule.record(entry_id="z-entry", entry_date=date(2026, 1, 1),
                        kind="addition", amount="1.00", source_id="source-z")
        schedule.record(entry_id="a-entry", entry_date=date(2026, 1, 2),
                        kind="addition", amount="1.00", source_id="source-a")
        self.assertEqual(tuple(entry.entry_id for entry in schedule.entries),
                         ("a-entry", "z-entry"))

    def test_source_ids_are_unique_across_schedule_entries(self):
        schedule = PrepaidSchedule("prepaid-1", "10.00")
        schedule.record(entry_id="add-1", entry_date=date(2026, 1, 1),
                        kind="addition", amount="1.00", source_id="source-1")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="release-1", entry_date=date(2026, 1, 2),
                            kind="release", amount="1.00", source_id="source-1")

    def test_release_run_id_prevents_duplicate_scheduled_release(self):
        schedule = PrepaidSchedule("prepaid-1", "100.00")
        schedule.record(entry_id="release-1", entry_date=date(2026, 1, 31),
                        kind="release", amount="10.00", source_id="release-1",
                        run_id="2026-01")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="release-2", entry_date=date(2026, 1, 31),
                            kind="release", amount="10.00", source_id="release-2",
                            run_id="2026-01")
        self.assertEqual(schedule.balance, "90.00")
        self.assertEqual(schedule.release_history[0]["entry_id"], "release-1")
        self.assertIsInstance(schedule.release_history[0], MappingProxyType)
        history = list(schedule.release_history)
        with self.assertRaises(TypeError):
            history[0]["entry_id"] = "tampered"
        self.assertEqual(schedule.release_history[0]["entry_id"], "release-1")

    def test_run_id_is_only_required_to_be_nonempty_when_supplied(self):
        with self.assertRaises(ScheduleError):
            PrepaidSchedule("prepaid-1", "10.00").record(
                entry_id="release-1", entry_date=date(2026, 1, 1), kind="release",
                amount="1.00", source_id="source-1", run_id=" ")

    def test_reversal_can_link_to_a_prior_release(self):
        schedule = PrepaidSchedule("prepaid-1", "100.00")
        schedule.record(entry_id="release-1", entry_date=date(2026, 1, 1),
                        kind="release", amount="25.00", source_id="release-1")
        reversal = schedule.record(entry_id="reverse-1", entry_date=date(2026, 2, 1),
                                   kind="reversal", amount="25.00", source_id="reverse-1",
                                   reverses_entry_id="release-1")
        self.assertEqual(reversal.reverses_entry_id, "release-1")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="reverse-2", entry_date=date(2026, 2, 2),
                            kind="reversal", amount="1.00", source_id="reverse-2",
                            reverses_entry_id="missing")

    def test_reversal_requires_release_lineage(self):
        with self.assertRaises(ScheduleError):
            PrepaidSchedule("prepaid-1", "100.00").record(
                entry_id="reverse-1", entry_date=date(2026, 2, 1), kind="reversal",
                amount="5.00", source_id="reverse-1")
        with self.assertRaises(ScheduleError):
            PrepaidSchedule("prepaid-1", "100.00").record(
                entry_id="reverse-2", entry_date=date(2026, 2, 1), kind=" reversal ",
                amount="5.00", source_id="reverse-2")

    def test_partial_reversals_cannot_cumulatively_exceed_release(self):
        schedule = PrepaidSchedule("prepaid-1", "100.00")
        schedule.record(entry_id="release-1", entry_date=date(2026, 1, 1),
                        kind="release", amount="25.00", source_id="release-1")
        schedule.record(entry_id="reverse-1", entry_date=date(2026, 2, 1),
                        kind="reversal", amount="15.00", source_id="reverse-1",
                        reverses_entry_id="release-1")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="reverse-2", entry_date=date(2026, 3, 1),
                            kind="reversal", amount="11.00", source_id="reverse-2",
                            reverses_entry_id="release-1")

    def test_reversal_cannot_precede_original_release(self):
        schedule = PrepaidSchedule("prepaid-1", "100.00")
        schedule.record(entry_id="release-1", entry_date=date(2026, 2, 1),
                        kind="release", amount="25.00", source_id="release-1")
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="reverse-1", entry_date=date(2026, 1, 31),
                            kind="reversal", amount="5.00", source_id="reverse-1",
                            reverses_entry_id="release-1")

    def test_entry_batch_is_atomic(self):
        schedule = PrepaidSchedule("prepaid-1", "10.00")
        with self.assertRaises(ScheduleError):
            schedule.record_batch((
                {"entry_id": "release-1", "entry_date": date(2026, 1, 1),
                 "kind": "release", "amount": "5.00", "source_id": "source-1"},
                {"entry_id": "release-2", "entry_date": date(2026, 1, 2),
                 "kind": "release", "amount": "6.00", "source_id": "source-2"},
            ))
        self.assertEqual(schedule.balance, "10.00")
        self.assertEqual(schedule.entries, ())

    def test_entry_batch_returns_recorded_entries(self):
        schedule = PrepaidSchedule("prepaid-1", "10.00")
        entries = schedule.record_batch((
            {"entry_id": "add-1", "entry_date": date(2026, 1, 1),
             "kind": "addition", "amount": "5.00", "source_id": "source-1"},
            {"entry_id": "release-1", "entry_date": date(2026, 1, 2),
             "kind": "release", "amount": "3.00", "source_id": "source-2"},
        ))
        self.assertEqual(tuple(entry.entry_id for entry in entries), ("add-1", "release-1"))
        self.assertEqual(schedule.balance, "12.00")

    def test_schedule_posting_receipts_must_match_scheduled_amount(self):
        schedule = PrepaidSchedule("prepaid-receipt", "10.00")
        invalid = {
            "command_id": "command-1", "generation": 1, "payload_hash": "a" * 64,
            "native_transaction_id": "native-1", "posted_on": "2026-01-01",
            "currency": "USD",
            "splits": ({"account_id": "cash", "value": "10.00", "memo": "cash"},
                       {"account_id": "income", "value": "-10.00", "memo": "income"}),
        }
        with self.assertRaises(ScheduleError):
            schedule.record(entry_id="funding", entry_date=date(2026, 1, 1),
                            kind="addition", amount="5.00", source_id="fund-source",
                            ledger_receipt=invalid)
        self.assertEqual(schedule.balance, "10.00")
        self.assertEqual(schedule.entries, ())


if __name__ == "__main__":
    unittest.main()
