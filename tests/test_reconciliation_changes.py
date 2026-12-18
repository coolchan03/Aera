from aera.audit_log import _hash_of
"""Changes to posted transactions since the last reconciliation. Synthetic audit entries only.

Audit entries follow the audited-edits record shape: sequence, timestamp, actor, command_id, action,
transaction_id, before, after, reason, reconciled_touched, hash, previous_hash.
"""
import unittest
from decimal import Decimal as D

from aera.reconciliation_changes import ChangeError, reconciliation_changes, verify_chain

BANK = "acct-bank"
INCOME = "acct-income"


def side(bank, income=None):
    income = income if income is not None else str(-D(bank))
    return {"posted_on": "2026-04-02", "description": "Synthetic", "splits": [
        {"account_id": BANK, "value": bank, "memo": ""}, {"account_id": INCOME, "value": income, "memo": ""}]}


def chain(*entries):
    """Fill in hash and previous_hash so the chain links; hashes are synthetic labels, not a real digest."""
    out, prev = [], ""
    for number, entry in enumerate(entries, start=1):
        item = dict(entry)
        item["sequence"] = number
        item["previous_hash"] = prev
        item["entry_hash"] = _hash_of({k: v for k, v in item.items() if k != "entry_hash"})
        prev = item["entry_hash"]
        out.append(item)
    return out


def entry(day, action, before, after=None, *, touched=False, transaction="txn-1", reason="Synthetic correction"):
    return {"timestamp": f"{day}T12:00:00+00:00", "actor": "synthetic-user",
            "command_id": "cmd-" + transaction, "action": action, "transaction_id": transaction,
            "before": before, "after": after, "reason": reason, "reconciled_touched": touched}


class ReconciliationChangesTests(unittest.TestCase):
    def test_only_entries_after_last_reconciliation_and_up_to_statement_date_are_returned(self):
        entries = chain(
            entry("2026-03-31", "edit", side("10.00"), side("11.00")),          # on last reconciled date: out
            entry("2026-04-02", "edit", side("20.00"), side("21.00")),          # in
            entry("2026-04-30", "delete", side("30.00"), None),                 # statement date: in
            entry("2026-05-01", "delete", side("40.00"), None),                 # after statement: out
        )
        result = reconciliation_changes(entries, "2026-03-31", "2026-04-30")
        self.assertEqual([c.sequence for c in result], [2, 3])

    def test_no_last_reconciliation_means_everything_up_to_statement_date(self):
        entries = chain(entry("2026-01-05", "delete", side("7.00"), None))
        result = reconciliation_changes(entries, None, "2026-04-30")
        self.assertEqual([c.sequence for c in result], [1])

    def test_deleted_transaction_effect_is_its_prior_value(self):
        entries = chain(entry("2026-04-02", "delete", side("125.25", "-125.25"), None))
        (change,) = reconciliation_changes(entries, "2026-03-31", "2026-04-30")
        self.assertEqual(change.effect_on(BANK), D("125.25"))
        self.assertEqual(change.effect_on(INCOME), D("-125.25"))

    def test_edit_effect_is_before_minus_after_exactly(self):
        entries = chain(entry("2026-04-02", "edit", side("100.10", "-100.10"), side("120.05", "-120.05"),
                              touched=True))
        (change,) = reconciliation_changes(entries, "2026-03-31", "2026-04-30")
        self.assertEqual(change.effect_on(BANK), D("-19.95"))
        self.assertEqual(change.effect_on(INCOME), D("19.95"))
        self.assertIsInstance(change.effect_on(BANK), D)

    def test_account_not_in_the_transaction_has_no_effect(self):
        entries = chain(entry("2026-04-02", "edit", side("5.00"), side("6.00")))
        (change,) = reconciliation_changes(entries, None, "2026-04-30")
        self.assertEqual(change.effect_on("acct-other"), D("0"))

    def test_several_splits_on_one_account_are_summed(self):
        before = {"posted_on": "2026-04-02", "description": "Synthetic", "splits": [
            {"account_id": BANK, "value": "4.00", "memo": ""}, {"account_id": BANK, "value": "6.00", "memo": ""},
            {"account_id": INCOME, "value": "-10.00", "memo": ""}]}
        (change,) = reconciliation_changes(chain(entry("2026-04-02", "delete", before, {})), None, "2026-04-30")
        self.assertEqual(change.effect_on(BANK), D("10.00"))

    def test_missing_audit_history_is_refused_not_reported_as_no_changes(self):
        with self.assertRaises(ChangeError) as ctx:
            reconciliation_changes(None, "2026-03-31", "2026-04-30")
        self.assertIn("not available", str(ctx.exception))

    def test_malformed_entries_are_refused(self):
        good = chain(entry("2026-04-02", "delete", side("1.00"), None))[0]
        cases = [
            {**good, "action": "rename"},
            {**good, "reason": "   "},
            {**good, "transaction_id": ""},
            {**good, "reconciled_touched": "yes"},
            {**good, "before": {"accounts": [BANK], "values": ["1.00"]}, "after": None,
             "action": "delete", "timestamp": "2026-04-02T12:00:00"},
            {**good, "before": {"accounts": [BANK], "values": [1.0]}},
            {**good, "before": {"accounts": [BANK], "values": ["NaN"]}},
            {**good, "action": "edit", "after": None},
            {**good, "action": "delete", "after": side("1.00")},
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ChangeError):
                    reconciliation_changes([bad], None, "2026-04-30")

    def test_naive_timestamp_is_refused(self):
        bad = chain(entry("2026-04-02", "delete", side("1.00"), None))
        bad[0]["timestamp"] = "2026-04-02T12:00:00"
        with self.assertRaises(ChangeError):
            reconciliation_changes(bad, None, "2026-04-30")


class SameDayWindowTests(unittest.TestCase):
    """A reconciliation stores its UTC time. Only changes made after that moment are listed, so a change made
    later on the same UTC day is not lost. Records without a time keep the date-only rule."""

    def test_change_made_later_the_same_day_is_listed(self):
        early = entry("2026-04-30", "edit", side("10.00"), side("11.00"))
        early["timestamp"] = "2026-04-30T09:00:00+00:00"   # before the reconciliation
        later = entry("2026-04-30", "delete", side("20.00"), None)
        later["timestamp"] = "2026-04-30T15:30:00+00:00"   # later the same day
        entries = chain(early, later)
        result = reconciliation_changes(entries, "2026-04-30", "2026-05-31",
                                        last_reconciled_at="2026-04-30T12:00:00.250000+00:00")
        self.assertEqual([c.sequence for c in result], [2])

    def test_change_at_exactly_the_reconciliation_instant_is_not_listed(self):
        item = entry("2026-04-30", "delete", side("20.00"), None)
        item["timestamp"] = "2026-04-30T12:00:00+00:00"
        entries = chain(item)
        self.assertEqual(reconciliation_changes(entries, "2026-04-30", "2026-05-31",
                                                last_reconciled_at="2026-04-30T12:00:00+00:00"), ())

    def test_timestamp_window_uses_utc_across_offsets(self):
        item = entry("2026-04-30", "delete", side("20.00"), None)
        item["timestamp"] = "2026-04-30T20:00:00-05:00"   # 2026-05-01T01:00Z, after the cutoff
        entries = chain(item)
        self.assertEqual(len(reconciliation_changes(entries, "2026-04-30", "2026-05-31",
                                                    last_reconciled_at="2026-04-30T12:00:00+00:00")), 1)

    def test_without_a_time_the_date_rule_still_applies(self):
        entries = chain(entry("2026-04-30", "delete", side("20.00"), None))
        self.assertEqual(reconciliation_changes(entries, "2026-04-30", "2026-05-31"), ())
        self.assertEqual(len(reconciliation_changes(entries, "2026-04-29", "2026-05-31")), 1)

    def test_naive_reconciliation_time_is_refused(self):
        entries = chain(entry("2026-04-30", "delete", side("20.00"), None))
        with self.assertRaises(ChangeError):
            reconciliation_changes(entries, "2026-04-30", "2026-05-31",
                                   last_reconciled_at="2026-04-30T12:00:00")


class ChainVerificationTests(unittest.TestCase):
    def test_valid_chain_passes(self):
        self.assertEqual(verify_chain(chain(entry("2026-04-02", "delete", side("1.00"), None),
                                            entry("2026-04-03", "delete", side("2.00"), None))), 2)

    def test_broken_previous_hash_is_refused_with_reason(self):
        entries = chain(entry("2026-04-02", "delete", side("1.00"), None),
                        entry("2026-04-03", "delete", side("2.00"), None))
        entries[1]["previous_hash"] = "synthetic-wrong"
        with self.assertRaises(ChangeError) as ctx:
            verify_chain(entries)
        self.assertIn("sequence 2", str(ctx.exception))

    def test_gap_in_sequence_is_refused(self):
        entries = chain(entry("2026-04-02", "delete", side("1.00"), None),
                        entry("2026-04-03", "delete", side("2.00"), None))
        entries[1]["sequence"] = 3
        with self.assertRaises(ChangeError):
            verify_chain(entries)

    def test_failed_chain_stops_reconciliation_changes(self):
        entries = chain(entry("2026-04-02", "delete", side("1.00"), None))
        entries[0]["entry_hash"] = ""
        with self.assertRaises(ChangeError):
            reconciliation_changes(entries, None, "2026-04-30")

    def test_hasher_detects_altered_content(self):
        entries = chain(entry("2026-04-02", "delete", side("1.00"), None))
        self.assertEqual(verify_chain(entries, hasher=_hash_of), 1)
        entries[0]["reason"] = "Changed after the fact"
        with self.assertRaises(ChangeError):
            verify_chain(entries, hasher=_hash_of)


if __name__ == "__main__":
    unittest.main()
