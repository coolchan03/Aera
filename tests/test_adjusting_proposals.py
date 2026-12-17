import unittest
from decimal import Decimal as D

from aera.controls import (ControlError, Line, approve_adjusting_entry,
                           plan_reversal_record, propose_adjusting_entry)

LINES = (Line("prepaid-rent", D("-200.00")), Line("rent-expense", D("200.00")))


class AdjustingProposalTests(unittest.TestCase):
    def test_proposal_is_nonposting_and_pending_native(self):
        p = propose_adjusting_entry("AJE-1", LINES, "Release prepaid rent", proposed_by="alice")
        self.assertEqual(p.status, "proposed")
        self.assertFalse(p.posts_to_ledger)
        self.assertEqual(p.native_status, "pending native")

    def test_unbalanced_proposal_is_rejected(self):
        bad = (Line("a", D("10.00")), Line("b", D("-9.99")))
        with self.assertRaises(ControlError):
            propose_adjusting_entry("AJE-2", bad, "x", proposed_by="alice")

    def test_reason_and_proposer_are_required(self):
        with self.assertRaises(ControlError):
            propose_adjusting_entry("AJE-3", LINES, "", proposed_by="alice")
        with self.assertRaises(ControlError):
            propose_adjusting_entry("AJE-3", LINES, "why", proposed_by="")

    def test_float_amounts_are_rejected(self):
        with self.assertRaises(ControlError):
            propose_adjusting_entry("AJE-4", (Line("a", 1.0), Line("b", -1.0)), "x", proposed_by="alice")

    def test_proposer_cannot_approve_own_entry(self):
        p = propose_adjusting_entry("AJE-1", LINES, "why", proposed_by="alice")
        with self.assertRaises(ControlError):
            approve_adjusting_entry(p, approver="alice")

    def test_approval_is_recorded_once(self):
        p = propose_adjusting_entry("AJE-1", LINES, "why", proposed_by="alice")
        a = approve_adjusting_entry(p, approver="bob")
        self.assertEqual((a.status, a.approved_by), ("approved", "bob"))
        with self.assertRaises(ControlError):
            approve_adjusting_entry(a, approver="carol")


class ReversalPlanningTests(unittest.TestCase):
    def approved(self):
        p = propose_adjusting_entry("AJE-1", LINES, "why", proposed_by="alice")
        return approve_adjusting_entry(p, approver="bob")

    def test_reversal_plan_negates_lines_and_stays_nonposting(self):
        plan = plan_reversal_record(self.approved(), "2026-04-01", closed_through="2026-03-31")
        self.assertEqual(plan.reversal_of, "AJE-1")
        self.assertEqual([l.amount for l in plan.lines], [D("200.00"), D("-200.00")])
        self.assertEqual(plan.native_status, "pending native")
        self.assertFalse(plan.posts_to_ledger)

    def test_only_approved_proposals_can_be_reversed(self):
        p = propose_adjusting_entry("AJE-1", LINES, "why", proposed_by="alice")
        with self.assertRaises(ControlError):
            plan_reversal_record(p, "2026-04-01", closed_through=None)

    def test_reversal_date_inside_locked_period_is_rejected(self):
        with self.assertRaises(ControlError):
            plan_reversal_record(self.approved(), "2026-03-31", closed_through="2026-03-31")
