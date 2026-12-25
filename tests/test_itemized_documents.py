"""Itemized invoices and bills: totals, drafts, approvals, native posting, settlements and void rules.

ControlledLedgerEngine is a labelled in-memory test double, not GnuCash. Native round trips
remain in tests/test_native_arap.py.
"""
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest

from aera import arap_posting, itemized_documents as docs
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.party_book import RecordError
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def line(description, qty, price, account_id, *, taxable=False, item="", account_name=""):
    return {"description": description, "quantity": qty, "unit_price": price, "account_id": account_id,
            "taxable": taxable, "item_id": item, "account_name": account_name}


class TotalsTests(unittest.TestCase):
    def test_line_amounts_discount_tax_and_total_are_exact(self):
        fields = {"kind": "AR", "lines": [line("Widgets", "3", "19.99", "sales", taxable=True),
                                           line("Service", "1.5", "100.00", "other")],
                  "discount": "10.00", "tax_rate": "8.25"}
        result = docs.preview(fields)
        self.assertEqual(result["lines"][0]["amount"], "59.97")
        self.assertEqual(result["lines"][1]["amount"], "150.00")
        self.assertEqual(result["subtotal"], "209.97")
        self.assertEqual(result["discount"], "10.00")
        # Discount is shared in proportion to line amounts; largest remainder gets the odd cent.
        self.assertEqual([row["discount_share"] for row in result["lines"]], ["2.86", "7.14"])
        self.assertEqual([row["net_amount"] for row in result["lines"]], ["57.11", "142.86"])
        self.assertEqual(result["taxable"], "57.11")
        self.assertEqual(result["tax"], "4.71")  # 57.11 x 8.25% = 4.711575, rounded half up
        self.assertEqual(result["total"], "204.68")
        self.assertEqual(sum(D(row["net_amount"]) for row in result["lines"]) + D(result["tax"]),
                         D(result["total"]))

    def test_half_cent_rounding_is_half_up_and_quantities_keep_precision(self):
        result = docs.preview({"kind": "AP", "lines": [line("Stock", "3", "0.335", "exp"),
                                                        line("Odd", "0.5", "19.99", "exp")]})
        self.assertEqual(result["lines"][0]["quantity"], "3")
        self.assertEqual(result["lines"][0]["unit_price"], "0.335")
        self.assertEqual(result["lines"][0]["amount"], "1.01")  # 1.005 rounds up
        self.assertEqual(result["lines"][1]["amount"], "10.00")  # 9.995 rounds up
        self.assertEqual(result["subtotal"], "11.01")
        self.assertEqual(result["total"], "11.01")

    def test_largest_remainder_always_sums_to_total(self):
        for total in ("0.01", "0.02", "1.00", "10.00"):
            for weights in ([1, 1, 1], [0.01, 0.01, 0.01], [59.97, 150.00], [1, 999]):
                shares = docs.largest_remainder(D(total), [D(w) for w in weights])
                self.assertEqual(sum(shares), D(total))
                self.assertTrue(all(share >= 0 for share in shares))

    def test_invalid_lines_and_document_values_are_refused(self):
        good = line("Widgets", "1", "10.00", "sales")
        many = [dict(good, description=f"Line {n}") for n in range(201)]
        cases = [
            ({"kind": "AR", "lines": []}, "at least one line"),
            ({"kind": "AR", "lines": many}, "at most 200"),
            ({"kind": "AR", "lines": [dict(good, description=" ")]}, "description is required"),
            ({"kind": "AR", "lines": [dict(good, quantity="0")]}, "quantity must be greater than zero"),
            ({"kind": "AR", "lines": [dict(good, quantity="-1")]}, "quantity must be greater than zero"),
            ({"kind": "AR", "lines": [dict(good, quantity="1.00001")]}, "more than four decimal places"),
            ({"kind": "AR", "lines": [dict(good, unit_price="-1")]}, "unit price must not be negative"),
            ({"kind": "AR", "lines": [dict(good, unit_price="abc")]}, "unit price must be a number"),
            ({"kind": "AR", "lines": [dict(good, quantity="0.01", unit_price="0.01")]}, "at least 0.01"),
            ({"kind": "AR", "lines": [dict(good, account_id="")]}, "account is required"),
            ({"kind": "AR", "lines": [dict(good, taxable="maybe")]}, "must be true or false"),
            ({"kind": "AR", "lines": [good], "discount": "-1"}, "Discount must not be negative"),
            ({"kind": "AR", "lines": [good], "discount": "10.01"}, "Discount cannot exceed the subtotal"),
            ({"kind": "AR", "lines": [good], "tax_rate": "-1"}, "Tax rate must be between 0 and 100"),
            ({"kind": "AR", "lines": [good], "tax_rate": "100.1"}, "Tax rate must be between 0 and 100"),
            ({"kind": "AR", "lines": [good], "tax_rate": "1.00001"}, "more than four decimal places"),
            ({"kind": "AR", "lines": [good], "discount": "10.00"}, "total must be greater than zero"),
        ]
        for fields, expected in cases:
            with self.subTest(expected=expected, fields=fields):
                with self.assertRaisesRegex(docs.ItemizedError, expected):
                    docs.preview(fields)

    def test_missing_kind_and_control_characters_are_refused(self):
        good = line("Widgets", "1", "10.00", "sales")
        with self.assertRaisesRegex(docs.ItemizedError, "Choose Invoice or Bill"):
            docs.preview({"kind": "XX", "lines": [good]})
        with self.assertRaisesRegex(docs.ItemizedError, "control characters"):
            docs.preview({"kind": "AR", "lines": [dict(good, description="bad\x00line")]})


class ChartedCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Itemized.aera"
        self.engine = ControlledLedgerEngine()
        CompanyService(self.engine).create(self.path, name="Synthetic Itemized Co")
        self.ws = services.open_company(self.path, self.engine)
        self.store = CompanyStore(self.path)
        self.customer = services.save_party(self.ws, {"kind": "customer", "name": "Synthetic Customer",
                                                      "address": "1 Test Way", "default_terms": "Net 30"})["id"]
        self.vendor = services.save_party(self.ws, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]
        parent = next(a["account_id"] for a in load_state(self.store)["chart"]["accounts"]
                      if a["name"] == "Liabilities")
        services.change_account(self.ws, "create", name="Sales tax payable", account_type="LIABILITY",
                                parent_id=parent, code="2300", description="", placeholder=False)
        self.ids = {name: identity for identity, name, _type in entry_service.accounts(self.ws)}
        self.sales = self.ids["Sales"]
        self.other = self.ids["Other income"]
        self.materials = self.ids["Operating expenses"]
        self.office = self.ids["Office and administration"]
        self.tax = self.ids["Sales tax payable"]

    def invoice_fields(self, **changes):
        fields = {"kind": "AR", "party_id": self.customer, "posted_on": "2026-03-01", "due_date": "2026-03-31",
                  "terms": "Net 30", "lines": [line("Consulting", "2", "100.00", self.sales,
                                                     taxable=True, account_name="Sales"),
                                                line("Training", "1", "50.00", self.other,
                                                     account_name="Other income")],
                  "discount": "10.00", "tax_rate": "8.25", "tax_account": self.tax,
                  "class_name": "Advisory", "project": "Spring", "location": "Main", "memo": "March work"}
        fields.update(changes)
        return fields

    def bill_fields(self, **changes):
        fields = {"kind": "AP", "party_id": self.vendor, "posted_on": "2026-04-02", "due_date": "2026-04-16",
                  "terms": "Net 14", "lines": [line("Materials", "3", "20.00", self.materials),
                                                line("Office supplies", "1", "25.50", self.office, taxable=True)],
                  "discount": "5.50", "tax_rate": "5", "tax_account": self.tax}
        fields.update(changes)
        return fields

    def splits_for(self, link):
        entry = next(p for p in read_postings(self.store) if p["command_id"] == link.command_id)
        out = {}
        for account, value in entry["splits"]:
            out[account] = out.get(account, D("0")) + D(value)
        return out, entry

    def ledger_balance(self, account):
        total = D("0")
        for posting in read_postings(self.store):
            for account_id, value in posting["splits"]:
                if account_id == account:
                    total += D(value)
        return total

    def native_posting_count(self):
        payload = json.loads(CompanyStore(self.path).read().native_payload.decode("utf-8"))
        return len(payload.get("postings", []))

    def approve(self, fields, **kwargs):
        return docs.approve_document(self.store, fields, **kwargs)


class DraftAndLifecycleTests(ChartedCase):
    def test_draft_is_saved_outside_balances_and_approved_with_custom_number(self):
        draft_id = docs.save_draft(self.store, self.invoice_fields(document_number="INV-2001"))
        self.assertTrue(draft_id.startswith("DRF-"))
        self.assertEqual(services.list_documents(self.ws), [])
        drafts = docs.list_drafts(self.store)
        self.assertEqual([(d["draft_id"], d["document_number"], d["total"]) for d in drafts],
                         [(draft_id, "INV-2001", "255.84")])
        self.assertEqual(docs.get_draft(self.store, draft_id)["lines"][0]["description"], "Consulting")
        doc_id = self.approve(self.invoice_fields(document_number="INV-2001"), draft_id=draft_id)
        self.assertEqual(doc_id, "INV-2001")
        self.assertEqual(docs.list_drafts(self.store), [])
        row = services.list_documents(self.ws)[0]
        self.assertEqual((row["id"], row["total"], row["balance"], row["status"], row["ledger"]),
                         ("INV-2001", "255.84", "255.84", "open", "pending native"))
        saved = docs.get_itemized(self.store, doc_id)
        self.assertEqual(saved["details"]["due_date"], "2026-03-31")
        self.assertEqual(saved["details"]["terms"], "Net 30")
        self.assertEqual(len(saved["details"]["lines"]), 2)
        reopened = CompanyStore(self.path)
        self.assertEqual(docs.get_itemized(reopened, doc_id)["details"]["class_name"], "Advisory")
        extras = docs.list_extras(reopened)
        self.assertEqual((extras[doc_id]["itemized"], extras[doc_id]["due_date"], extras[doc_id]["lifecycle"],
                          extras[doc_id]["lifecycle_label"]),
                         (True, "2026-03-31", "approved", "Approved, pending native"))

    def test_auto_numbers_skip_existing_voided_and_reserved_drafts(self):
        first = services.create_document(self.ws, "AR", self.customer, "10.00", "2026-03-01")
        self.assertEqual(first, "INV-0001")
        second = self.approve(self.invoice_fields(discount="0", tax_rate="0", tax_account=""))
        self.assertEqual(second, "INV-0002")
        docs.void_document(self.store, second, "Entered by mistake", "2026-03-05")
        third = self.approve(self.invoice_fields(document_number="INV-0004", discount="0", tax_rate="0",
                                                 tax_account=""))
        self.assertEqual(third, "INV-0004")
        docs.save_draft(self.store, self.invoice_fields(document_number="INV-0005"))
        with self.assertRaisesRegex(docs.ItemizedError, "already used"):
            docs.save_draft(self.store, self.invoice_fields(document_number="INV-0005"))
        fourth = self.approve(self.invoice_fields(discount="0", tax_rate="0", tax_account=""))
        self.assertEqual(fourth, "INV-0003")  # INV-0002 is voided; 0003 is the next free number
        auto = docs.approve_document(self.store, self.bill_fields(discount="0", tax_rate="0", tax_account=""))
        self.assertEqual(auto, "BILL-0001")

    def test_validation_refuses_wrong_party_wrong_accounts_and_bad_dates(self):
        with self.assertRaisesRegex(docs.ItemizedError, "needs a customer"):
            self.approve(self.invoice_fields(party_id=self.vendor))
        with self.assertRaisesRegex(docs.ItemizedError, "needs a vendor"):
            self.approve(self.bill_fields(party_id=self.customer))
        inactive = services.save_party(self.ws, {"kind": "customer", "name": "Closed Customer"})["id"]
        services.set_party_active(self.ws, inactive, False)
        with self.assertRaisesRegex(docs.ItemizedError, "inactive"):
            self.approve(self.invoice_fields(party_id=inactive))
        with self.assertRaisesRegex(docs.ItemizedError, "needs an active, non-group income account"):
            self.approve(self.invoice_fields(lines=[line("Consulting", "1", "100.00", self.tax,
                                                         account_name="Sales tax payable")]))
        with self.assertRaisesRegex(docs.ItemizedError, "needs an active, non-group expense account"):
            self.approve(self.bill_fields(lines=[line("Materials", "1", "10.00", self.sales)]))
        with self.assertRaisesRegex(docs.ItemizedError, "Choose a tax account"):
            self.approve(self.invoice_fields(tax_account=""))
        with self.assertRaisesRegex(docs.ItemizedError, "tax account must be"):
            self.approve(self.invoice_fields(tax_account=self.sales))
        with self.assertRaisesRegex(docs.ItemizedError, "Due date cannot be before"):
            self.approve(self.invoice_fields(due_date="2026-02-28"))
        with self.assertRaisesRegex(docs.ItemizedError, "Document number must be"):
            self.approve(self.invoice_fields(document_number="bad number!"))
        with self.assertRaisesRegex(docs.ItemizedError, "Date is missing"):
            self.approve(self.invoice_fields(posted_on=""))
        self.assertEqual(services.list_documents(self.ws), [])
        self.assertEqual(docs.list_drafts(self.store), [])

    def test_editing_rules_before_and_after_posting_and_payments(self):
        doc_id = self.approve(self.invoice_fields(document_number="INV-3001"))
        edited = self.invoice_fields(document_number="INV-3001", discount="0", tax_rate="0", tax_account="",
                                     memo="Edited before posting")
        self.assertEqual(self.approve(edited, doc_id=doc_id), doc_id)
        self.assertEqual(docs.get_itemized(self.store, doc_id)["total"], "250.00")
        self.assertEqual(docs.get_itemized(self.store, doc_id)["details"]["memo"], "Edited before posting")
        with self.assertRaisesRegex(docs.ItemizedError, "cannot become a bill"):
            self.approve(self.bill_fields(document_number=doc_id), doc_id=doc_id)
        with self.assertRaisesRegex(docs.ItemizedError, "cannot change after approval"):
            self.approve(self.invoice_fields(document_number="INV-9999"), doc_id=doc_id)
        services.post_document(self.ws, doc_id)
        editable, reason = docs.editable_reason(self.store, doc_id)
        self.assertFalse(editable)
        self.assertIn("posted to the ledger", reason)
        with self.assertRaisesRegex(docs.ItemizedError, "posted to the ledger"):
            self.approve(edited, doc_id=doc_id)
        with self.assertRaisesRegex(docs.ItemizedError, "cannot be voided here"):
            docs.void_document(self.store, doc_id, "Try to void", "2026-03-10")

        second = self.approve(self.invoice_fields(document_number="INV-3002", discount="0", tax_rate="0",
                                                  tax_account=""))
        pay = services.record_payment(self.ws, second, "25.00", "2026-03-04")
        editable, reason = docs.editable_reason(self.store, second)
        self.assertFalse(editable)
        self.assertIn("payments, credits or refunds", reason)
        with self.assertRaisesRegex(docs.ItemizedError, "cannot be edited"):
            self.approve(self.invoice_fields(document_number="INV-3002", discount="0", tax_rate="0",
                                             tax_account=""), doc_id=second)
        with self.assertRaisesRegex(docs.ItemizedError, "has payments, credits or refunds"):
            docs.void_document(self.store, second, "Try to void", "2026-03-10")
        self.assertTrue(pay.startswith("PAY-"))

    def test_void_records_reason_and_keeps_audit_snapshot(self):
        doc_id = self.approve(self.invoice_fields(document_number="INV-4001"))
        with self.assertRaisesRegex(docs.ItemizedError, "Reason is required"):
            docs.void_document(self.store, doc_id, "   ", "2026-03-05")
        with self.assertRaisesRegex(docs.ItemizedError, "Void date cannot be before"):
            docs.void_document(self.store, doc_id, "Mistake", "2026-02-01")
        record = docs.void_document(self.store, doc_id, "Wrong customer", "2026-03-05")
        self.assertEqual((record["id"], record["reason"], record["voided_on"], record["total"]),
                         ("INV-4001", "Wrong customer", "2026-03-05", "255.84"))
        self.assertEqual(services.list_documents(self.ws), [])
        self.assertEqual([r["id"] for r in docs.voided_rows(self.store)], ["INV-4001"])
        self.assertEqual(docs.voided_rows(self.store)[0]["details"]["lines"][0]["description"], "Consulting")
        with self.assertRaisesRegex(docs.ItemizedError, "already used"):
            self.approve(self.invoice_fields(document_number="INV-4001"))
        with self.assertRaisesRegex(docs.ItemizedError, "No invoice or bill"):
            docs.void_document(self.store, "INV-9999", "Mistake", "2026-03-05")

    def test_draft_can_be_edited_and_discarded(self):
        draft_id = docs.save_draft(self.store, self.invoice_fields(document_number="INV-5001"))
        changed = self.invoice_fields(document_number="INV-5001", lines=[line("Only", "1", "75.00", self.sales)])
        self.assertEqual(docs.save_draft(self.store, changed, draft_id=draft_id), draft_id)
        self.assertEqual(docs.get_draft(self.store, draft_id)["lines"][0]["description"], "Only")
        with self.assertRaisesRegex(docs.ItemizedError, "cannot become a bill draft"):
            docs.save_draft(self.store, self.bill_fields(), draft_id=draft_id)
        docs.drop_draft(self.store, draft_id)
        self.assertEqual(docs.list_drafts(self.store), [])
        with self.assertRaisesRegex(docs.ItemizedError, "no longer exists"):
            docs.drop_draft(self.store, draft_id)


class PostingAndSettlementTests(ChartedCase):
    def test_multiline_invoice_posts_once_settles_credits_refunds_and_reports(self):
        doc_id = self.approve(self.invoice_fields(document_number="INV-1001"))
        link = services.post_document(self.ws, doc_id)
        self.assertTrue(link.native_transaction_id)

        splits, entry = self.splits_for(link)
        self.assertEqual(splits, {self.ids["Accounts receivable"]: D("255.84"), self.sales: D("-192.00"),
                                  self.other: D("-48.00"), self.tax: D("-15.84")})
        self.assertEqual(sum(splits.values()), D("0"))
        self.assertEqual((entry["posted_on"], entry["description"]), ("2026-03-01", "Invoice INV-1001"))
        self.assertEqual(len(read_postings(self.store)), 1)
        # Retry is idempotent in both the saved postings and the engine double.
        again = services.post_document(self.ws, doc_id)
        self.assertEqual(again, link)
        self.assertEqual(len(read_postings(self.store)), 1)
        self.assertEqual(self.native_posting_count(), 1)
        self.assertEqual(docs.list_extras(self.store)[doc_id]["lifecycle"], "posted")

        # Reopen the company and read back the itemized document and its link.
        reopened_ws = services.open_company(self.path, self.engine)
        row = next(d for d in services.list_documents(reopened_ws) if d["id"] == doc_id)
        self.assertEqual((row["total"], row["balance"], row["status"]),
                         ("255.84", "255.84", "open"))
        self.assertEqual(row["ledger"], f"posted native {link.native_transaction_id}")
        saved = docs.get_itemized(CompanyStore(self.path), doc_id)
        self.assertEqual(saved["details"]["lines"][0]["account_name"], "Sales")
        self.assertEqual(saved["details"]["tax"], "15.84")
        text = docs.document_text(CompanyStore(self.path), doc_id)
        for wanted in ("INVOICE INV-1001", "Synthetic Customer", "Consulting", "Training", "Net 30",
                       "Due: 2026-03-31", "Memo: March work", "Subtotal", "255.84", "Posted"):
            self.assertIn(wanted, text)

        # Partial payment posts once against the same receivable account.
        pay = services.record_payment(reopened_ws, doc_id, "100.00", "2026-03-10")
        pay_link = services.post_payment(reopened_ws, doc_id, pay)
        pay_splits, _ = self.splits_for(pay_link)
        self.assertEqual(pay_splits, {self.ids["Operating bank"]: D("100.00"),
                                      self.ids["Accounts receivable"]: D("-100.00")})
        row = next(d for d in services.list_documents(reopened_ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("155.84", "partial"))
        self.assertEqual(docs.list_extras(self.store)[doc_id]["lifecycle"], "partial")

        # A credit note reverses the original income and tax accounts in proportion, and AR by the credit.
        services.credit_document(reopened_ws, doc_id, "55.84", "2026-03-12")
        credits = [p for p in read_postings(self.store) if p["description"].startswith("Credit ")]
        self.assertEqual(len(credits), 1)
        credit_splits = {}
        for account, value in credits[0]["splits"]:
            credit_splits[account] = credit_splits.get(account, D("0")) + D(value)
        self.assertEqual(sum(credit_splits.values()), D("0"))
        self.assertEqual(credit_splits[self.ids["Accounts receivable"]], D("-55.84"))
        for account in (self.sales, self.other, self.tax):
            self.assertGreater(credit_splits[account], D("0"))
        self.assertEqual(sum(v for a, v in credit_splits.items() if a != self.ids["Accounts receivable"]),
                         D("55.84"))
        row = next(d for d in services.list_documents(reopened_ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("100.00", "partial"))

        # Refund part of the payment: bank is credited and AR reopens.
        services.refund_document(reopened_ws, doc_id, pay, "40.00", "2026-03-13")
        refund = next(p for p in read_postings(self.store) if p["description"].startswith("Refund "))
        refund_splits = {a: D(v) for a, v in refund["splits"]}
        self.assertEqual(refund_splits, {self.ids["Accounts receivable"]: D("40.00"),
                                         self.ids["Operating bank"]: D("-40.00")})
        row = next(d for d in services.list_documents(reopened_ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("140.00", "partial"))
        self.assertEqual(self.ledger_balance(self.ids["Accounts receivable"]), D("140.00"))
        self.assertEqual(len(read_postings(self.store)), 4)

        # Reports read the same ledger and saved documents.
        sales_report = services.sales_by_customer(reopened_ws, "2026-01-01", "2026-12-31")
        self.assertEqual(sales_report.rows[-1], ["Total", "200.00"])
        trial = services.run_report(reopened_ws, "trial_balance", "2026-01-01", "2026-12-31")
        self.assertEqual(trial.state, "ok", trial.reason)
        profit = services.run_report(reopened_ws, "profit_and_loss", "2026-01-01", "2026-12-31")
        self.assertEqual(profit.state, "ok", profit.reason)

    def test_full_credit_reverses_each_line_account_exactly(self):
        fields = {"kind": "AR", "party_id": self.customer, "posted_on": "2026-03-02",
                  "lines": [line("Alpha", "1", "60.00", self.sales), line("Beta", "1", "40.00", self.other)],
                  "discount": "0", "tax_rate": "0", "tax_account": ""}
        doc_id = self.approve(fields, )
        services.post_document(self.ws, doc_id)
        services.credit_document(self.ws, doc_id, "100.00", "2026-03-03")
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("0.00", "paid"))
        ar = self.ledger_balance(self.ids["Accounts receivable"])
        sales = self.ledger_balance(self.sales)
        other = self.ledger_balance(self.other)
        self.assertEqual((ar, sales, other), (D("0.00"), D("0.00"), D("0.00")))
        self.assertEqual(self.ledger_balance(self.ids["Operating expenses"]), D("0.00"))

    def test_repeated_partial_credits_leave_every_account_at_zero(self):
        fields = {"kind": "AR", "party_id": self.customer, "posted_on": "2026-03-02",
                  "lines": [line("Alpha", "1", "100.00", self.sales), line("Beta", "1", "50.00", self.other)],
                  "discount": "0", "tax_rate": "0", "tax_account": ""}
        doc_id = self.approve(fields)
        services.post_document(self.ws, doc_id)
        for day in ("03", "04", "05"):
            services.credit_document(self.ws, doc_id, "50.00", f"2026-03-{day}")
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("0.00", "paid"))
        self.assertEqual(self.ledger_balance(self.ids["Accounts receivable"]), D("0.00"))
        self.assertEqual(self.ledger_balance(self.sales), D("0.00"))
        self.assertEqual(self.ledger_balance(self.other), D("0.00"))
        self.assertEqual(len([p for p in read_postings(self.store) if p["description"].startswith("Credit ")]), 3)

    def test_multiline_bill_posts_settles_credits_and_reports(self):
        doc_id = self.approve(self.bill_fields())
        self.assertEqual(doc_id, "BILL-0001")
        link = services.post_document(self.ws, doc_id)
        splits, entry = self.splits_for(link)
        # Subtotal 85.50, discount 5.50 shared 3.86 / 1.64, taxable base 23.86, tax 5% = 1.19.
        self.assertEqual(splits, {self.materials: D("56.14"), self.office: D("23.86"), self.tax: D("1.19"),
                                  self.ids["Accounts payable"]: D("-81.19")})
        self.assertEqual(sum(splits.values()), D("0"))
        self.assertEqual(entry["description"], "Bill BILL-0001")
        self.assertEqual(services.post_document(self.ws, doc_id), link)
        self.assertEqual(len(read_postings(self.store)), 1)

        pay = services.record_payment(self.ws, doc_id, "30.00", "2026-04-10")
        pay_link = services.post_payment(self.ws, doc_id, pay)
        pay_splits, _ = self.splits_for(pay_link)
        self.assertEqual(pay_splits, {self.ids["Accounts payable"]: D("30.00"),
                                      self.ids["Operating bank"]: D("-30.00")})
        services.credit_document(self.ws, doc_id, "11.15", "2026-04-12")
        credit = next(p for p in read_postings(self.store) if p["description"].startswith("Credit "))
        credit_splits = {}
        for account, value in credit["splits"]:
            credit_splits[account] = credit_splits.get(account, D("0")) + D(value)
        self.assertEqual(credit_splits[self.ids["Accounts payable"]], D("11.15"))
        for account in (self.materials, self.office, self.tax):
            self.assertLess(credit_splits[account], D("0"))
        self.assertEqual(sum(credit_splits.values()), D("0"))

        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("40.04", "partial"))
        self.assertEqual(self.ledger_balance(self.ids["Accounts payable"]), D("-40.04"))
        report = services.sales_by_customer(self.ws, "2026-01-01", "2026-12-31", kind="by_vendor")
        self.assertEqual(report.rows[-1], ["Total", "70.04"])
        text = docs.document_text(self.store, doc_id)
        for wanted in ("BILL BILL-0001", "Vendor: Synthetic Vendor", "Materials", "Office supplies",
                       "Account: Operating expenses", "Total", "81.19", "Partly paid"):
            self.assertIn(wanted, text)

    def test_link_lost_after_publish_is_repaired_without_second_native_post(self):
        doc_id = self.approve(self.invoice_fields(document_number="INV-1002"))
        first = services.post_document(self.ws, doc_id)
        update_group(self.store, arap_posting.LINK_GROUP, list, lambda rows: ([], None))
        repaired = services.post_document(self.ws, doc_id)
        self.assertEqual(repaired.native_transaction_id, first.native_transaction_id)
        self.assertEqual(len(read_postings(self.store)), 1)
        self.assertEqual(self.native_posting_count(), 1)

    def test_engine_missing_refuses_and_leaves_documented_pending(self):
        doc_id = self.approve(self.invoice_fields(document_number="INV-1003"))
        ws_without_engine = services.open_company(self.path, None)
        with self.assertRaises(RecordError) as raised:
            services.post_document(ws_without_engine, doc_id)
        self.assertIn("pending native", str(raised.exception))
        row = next(d for d in services.list_documents(ws_without_engine) if d["id"] == doc_id)
        self.assertEqual(row["ledger"], "pending native")
        self.assertFalse(arap_posting.read_links(self.store))
        # The same document posts once when the engine is available.
        link = services.post_document(self.ws, doc_id)
        self.assertTrue(link.native_transaction_id)
        self.assertEqual(services.post_document(self.ws, doc_id), link)
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_posting_account_checks_refuse_wrong_or_missing_native_accounts(self):
        doc_id = self.approve(self.invoice_fields())
        doc = arap_posting._document(self.store, doc_id)
        self.assertEqual(doc["details"]["itemized"], True)

        def account(account_id, account_type, placeholder=False, inactive=False):
            return SimpleNamespace(account_id=account_id, account_type=account_type, placeholder=placeholder,
                                   inactive=inactive)

        good = [account(self.sales, "INCOME"), account(self.other, "INCOME"), account(self.tax, "LIABILITY")]
        docs.validate_posting_accounts(doc, good)
        with self.assertRaisesRegex(docs.ItemizedError, "Line 1 needs an active, non-group income account"):
            docs.validate_posting_accounts(doc, [account(self.sales, "EXPENSE"), account(self.other, "INCOME"),
                                                 account(self.tax, "LIABILITY")])
        with self.assertRaisesRegex(docs.ItemizedError, "Line 1 account is not in this company's chart"):
            docs.validate_posting_accounts(doc, [account(self.other, "INCOME"), account(self.tax, "LIABILITY")])
        with self.assertRaisesRegex(docs.ItemizedError, "tax account must be"):
            docs.validate_posting_accounts(doc, [account(self.sales, "INCOME"), account(self.other, "INCOME"),
                                                 account(self.tax, "INCOME")])
        command = arap_posting.document_command(doc, arap_posting.choose_accounts(self._native_accounts()),
                                                CompanyStore(self.path).read().metadata["company_id"])
        self.assertEqual(sum(D(split.value) for split in command.splits), D("0"))
        self.assertEqual(len(command.splits), 4)
        self.assertEqual(command.kind, "document")
        memos = {split.account_id: split.memo for split in command.splits}
        self.assertIn("Consulting", memos[self.sales])
        self.assertIn("Training", memos[self.other])
        self.assertEqual(memos[self.tax], "Tax")

    def _native_accounts(self):
        from aera.models import AccountView
        company = CompanyStore(self.path).read().metadata["company_id"]
        chart = load_state(self.store)["chart"]["accounts"]
        return tuple(AccountView(a["account_id"], company, "USD", 100, a["account_type"], a["placeholder"])
                     for a in chart)

    def test_missing_tax_account_in_a_crafted_document_is_refused_when_posting(self):
        doc_id = self.approve(self.invoice_fields())
        doc = arap_posting._document(self.store, doc_id)
        doc["details"]["tax_account"] = ""
        accounts = arap_posting.choose_accounts(self._native_accounts())
        with self.assertRaisesRegex(arap_posting.ArapPostingError, "tax account"):
            arap_posting.document_command(doc, accounts, CompanyStore(self.path).read().metadata["company_id"])


class DocumentTextTests(ChartedCase):
    def test_form_text_labels_drafts_and_previews_without_saving(self):
        draft_id = docs.save_draft(self.store, self.invoice_fields(document_number="INV-6001"))
        draft = docs.get_draft(self.store, draft_id)
        draft["party_id"] = self.customer
        text = docs.form_text(self.store, draft, draft=True)
        for wanted in ("INVOICE INV-6001", "Synthetic Customer", "Consulting", "Subtotal", "255.84",
                       "DRAFT - not yet approved"):
            self.assertIn(wanted, text)
        fresh = docs.form_text(self.store, self.invoice_fields(), doc_id=None)
        self.assertIn("Preview only. Nothing was saved or posted.", fresh)
        self.assertEqual(services.list_documents(self.ws), [])

    def test_document_text_for_a_quick_single_amount_document(self):
        doc_id = services.create_document(self.ws, "AR", self.customer, "125.20", "2026-01-05")
        text = docs.document_text(self.store, doc_id)
        for wanted in ("INVOICE INV-0001", "Synthetic Customer", "Amount", "125.20", "Pending native"):
            self.assertIn(wanted, text)
        self.assertIsNone(docs.preview_saved(self.store, doc_id))


if __name__ == "__main__":
    unittest.main()
