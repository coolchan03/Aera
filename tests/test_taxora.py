import unittest
from uuid import uuid4

from aera.taxora import AdjustmentInbox, TaxoraContractError, validate_adjustment_proposal
from aera.permissions import PermissionDenied, Role, UserPermissions


def proposal(scope="financial_book"):
    company = str(uuid4())
    return {
        "proposal_id": str(uuid4()), "company_id": company,
        "source_package_id": str(uuid4()), "source_book_sha256": "a" * 64,
        "scope": scope, "tax_year": 2026, "reason": "Synthetic adjustment",
        "source_company_generation": 3,
        "journal": {"command_id": str(uuid4()), "company_id": company,
                     "posted_on": "2026-12-01", "currency": "USD",
                     "description": "Synthetic adjustment", "kind": "journal",
                     "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                {"account_id": "b" * 32, "value": "-1.00", "memo": ""}]},
    }


class TaxoraTests(unittest.TestCase):
    def test_zero_contract_identities_are_rejected(self):
        value = proposal()
        value["proposal_id"] = "00000000-0000-0000-0000-000000000000"
        with self.assertRaises(TaxoraContractError):
            validate_adjustment_proposal(value)

    def test_valid_proposal_is_canonicalized(self):
        checked = validate_adjustment_proposal(proposal())
        self.assertEqual(checked["scope"], "financial_book")

    def test_proposal_scope_is_canonicalized(self):
        value = proposal()
        value["scope"] = " financial_book "
        checked = validate_adjustment_proposal(value)
        self.assertEqual(checked["scope"], "financial_book")

    def test_proposal_text_fields_are_canonicalized(self):
        value = proposal()
        value["reason"] = "  Synthetic adjustment  "
        value["journal"]["description"] = "  Adjustment  "
        value["journal"]["splits"][0]["memo"] = "  memo  "
        checked = validate_adjustment_proposal(value)
        self.assertEqual(checked["reason"], "Synthetic adjustment")
        self.assertEqual(checked["journal"]["description"], "Adjustment")
        self.assertEqual(checked["journal"]["splits"][0]["memo"], "memo")

    def test_journal_account_ids_are_canonicalized_before_validation(self):
        value = proposal()
        value["journal"]["splits"][0]["account_id"] = "  " + ("a" * 32) + "  "
        checked = validate_adjustment_proposal(value)
        self.assertEqual(checked["journal"]["splits"][0]["account_id"], "a" * 32)

    def test_tax_only_proposal_cannot_be_locally_approved_for_posting(self):
        inbox = AdjustmentInbox()
        checked = validate_adjustment_proposal(proposal("tax_only"))
        with self.assertRaises(TaxoraContractError):
            inbox.approve_for_posting(checked, "reviewer")

    def test_mixed_company_journal_is_rejected(self):
        value = proposal()
        value["journal"]["company_id"] = str(uuid4())
        with self.assertRaises(TaxoraContractError):
            validate_adjustment_proposal(value)

    def test_unbalanced_financial_journal_is_rejected(self):
        value = proposal()
        value["journal"]["splits"][1]["value"] = "-0.99"
        with self.assertRaises(TaxoraContractError):
            validate_adjustment_proposal(value)

    def test_proposal_rejects_journal_outside_tax_year(self):
        value = proposal()
        value["journal"]["posted_on"] = "2025-12-31"
        with self.assertRaises(TaxoraContractError):
            validate_adjustment_proposal(value)

    def test_nonstring_journal_currency_fails_with_contract_error(self):
        value = proposal()
        value["journal"]["currency"] = 123
        with self.assertRaises(TaxoraContractError):
            validate_adjustment_proposal(value)

    def test_approval_is_idempotent_and_proposal_reuse_conflicts(self):
        inbox = AdjustmentInbox()
        value = proposal()
        first = inbox.approve_for_posting(value, " reviewer ")
        second = inbox.approve_for_posting(value, "other-reviewer")
        self.assertEqual(second, first)
        self.assertEqual(len(inbox.approvals), 1)
        self.assertEqual(inbox.approval_history(value["proposal_id"]), (first,))
        self.assertEqual(inbox.approval_history(value["proposal_id"].upper()), (first,))
        changed = {**value, "reason": "Changed adjustment"}
        with self.assertRaises(TaxoraContractError):
            inbox.approve_for_posting(changed, "reviewer")

    def test_approval_result_is_defensive_against_nested_mutation(self):
        inbox = AdjustmentInbox()
        value = proposal()
        approved = inbox.approve_for_posting(value, "reviewer")
        approved["proposal"]["reason"] = "tampered"
        again = inbox.approve_for_posting(value, "reviewer")
        self.assertEqual(again["proposal"]["reason"], "Synthetic adjustment")

    def test_approval_honors_company_scoped_permissions(self):
        value = proposal()
        permissions = UserPermissions("reviewer", Role.ACCOUNTANT, ("other-company",))
        with self.assertRaises(PermissionDenied):
            AdjustmentInbox().approve_for_posting(value, "reviewer", permissions=permissions)

    def test_approval_rejects_company_scope_override_not_matching_proposal(self):
        value = proposal()
        override = str(uuid4())
        permissions = UserPermissions("reviewer", Role.ACCOUNTANT, (override,))
        with self.assertRaises(TaxoraContractError):
            AdjustmentInbox().approve_for_posting(
                value, "reviewer", permissions=permissions, company_id=override)

    def test_approval_accepts_equivalent_canonical_company_scope(self):
        value = proposal()
        compact_upper = value["company_id"].replace("-", "").upper()
        permissions = UserPermissions("reviewer", Role.ACCOUNTANT, (value["company_id"],))
        approved = AdjustmentInbox().approve_for_posting(
            value, "reviewer", permissions=permissions, company_id=compact_upper)
        self.assertEqual(approved["proposal"]["company_id"], value["company_id"])

    def test_approval_can_reject_stale_current_book_metadata(self):
        value = proposal()
        inbox = AdjustmentInbox()
        with self.assertRaises(TaxoraContractError):
            inbox.approve_for_posting(value, "reviewer", current_company_generation=4,
                                      current_book_sha256="a" * 64)
        approved = inbox.approve_for_posting(value, "reviewer", current_company_generation=3,
                                             current_book_sha256="a" * 64)
        self.assertEqual(approved["proposal"]["source_company_generation"], 3)


if __name__ == "__main__":
    unittest.main()
