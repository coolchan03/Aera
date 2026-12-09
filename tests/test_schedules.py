import unittest
from datetime import date
from types import MappingProxyType

from aera.schedules import PrepaidSchedule, ScheduleError


class ScheduleTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
