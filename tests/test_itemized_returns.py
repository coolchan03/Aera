"""Stock returns (credit notes) and posted document reversal for item-linked invoices and bills.

Controlled ledger double and synthetic data only. Native GnuCash is not tested here.
"""
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera import arap_posting, inventory, inventory_posting, itemized_documents as docs, party_book
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import inventory_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine
from tests.test_itemized_inventory import ItemizedInventoryBase

D = Decimal


class ReturnTests(ItemizedInventoryBase):
    def postings(self):
        return read_postings(self.store)

    def totals(self, entry):
        out = {}
        for account, value in entry["splits"]:
            out[account] = out.get(account, D("0")) + D(value)
        return out

    def ledger(self):
        return inventory_service.item_ledger(self.ws)

    def test_invoice_partial_return_restores_stock_at_original_cost_and_reconciles(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        credit_id = docs.credit_with_returns(
            self.ws.service, self.path, doc_id, "65.00", "2026-03-12",
            [{"line_index": 2, "quantity": "1"}])
        self.assertTrue(credit_id.startswith("CRD-"))
        postings = self.postings()
        self.assertEqual(len(postings), before + 1)
        credit = postings[-1]
        totals = self.totals(credit)
        self.assertEqual(sum(totals.values()), D("0"))
        self.assertEqual(totals[self.ids["Accounts receivable"]], D("-65.00"))
        self.assertEqual(totals[self.sales], D("65.00"))
        self.assertEqual(totals[self.inventory_account], D("12.00"))
        self.assertEqual(totals[self.cogs_account], D("-12.00"))
        self.assertNotIn(self.office, totals)

        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("185.00", "partial"))
        returns = inventory_posting.saved_returns(self.store)
        self.assertEqual(len(returns), 1)
        self.assertEqual(returns[0]["credit_id"], credit_id)
        self.assertEqual(returns[0]["lines"][0]["cost"], "12.00")
        return_move = [r for r in self.ledger() if r["movement_id"].startswith("RET:")]
        self.assertEqual(len(return_move), 1)
        self.assertEqual((return_move[0]["kind"], return_move[0]["quantity_in"], return_move[0]["on_hand"],
                          return_move[0]["posted"]), ("adjustment_in", "1", "8", True))
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("96.00", "96.00", "24.00", "24.00", True))

        # Posting the same adjustment id again cannot post twice.
        retry = arap_posting.post_adjustment(
            self.ws.service, self.path, doc_id, credit_id, "credit", "65.00", "2026-03-12",
            actor="test", returns=[{"line_index": 2, "quantity": "1"}])
        self.assertTrue(retry.native_transaction_id)
        self.assertEqual(len(self.postings()), before + 1)

    def test_invoice_full_credit_auto_returns_all_remaining_units(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        # A partial credit still needs explicit quantities and changes nothing.
        with self.assertRaises(Exception) as raised:
            services.credit_document(self.ws, doc_id, "25.00", "2026-03-12")
        self.assertIn("needs the returned line quantities", str(raised.exception))
        self.assertEqual(inventory_posting.saved_returns(self.store), [])

        # A credit for the full open balance returns all 3 units and closes the document.
        before = len(self.postings())
        services.credit_document(self.ws, doc_id, "250.00", "2026-03-15")
        self.assertEqual(len(self.postings()), before + 1)
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("0.00", "paid"))
        moves = [r for r in self.ledger() if r["movement_id"].startswith("RET:")]
        self.assertEqual([(r["quantity_in"], r["on_hand"]) for r in moves], [("3", "10")])
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("120.00", "120.00", "0.00", "0.00", True))
        self.assertEqual(self.totals(self.postings()[-1])[self.ids["Accounts receivable"]], D("-250.00"))

    def test_full_credit_after_partial_return_returns_only_the_remaining_units(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        docs.credit_with_returns(self.ws.service, self.path, doc_id, "65.00", "2026-03-12",
                                 [{"line_index": 2, "quantity": "1"}])
        self.assertEqual(inventory_service.reconcile(self.ws)["inventory_ledger"], "96.00")
        # 250.00 invoice less the 65.00 credit leaves 185.00: closing the document returns 2 more units.
        services.credit_document(self.ws, doc_id, "185.00", "2026-03-16")
        moves = [r for r in self.ledger() if r["movement_id"].startswith("RET:")]
        self.assertEqual([(r["quantity_in"], r["on_hand"]) for r in moves], [("1", "8"), ("2", "10")])
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("120.00", "120.00", "0.00", "0.00", True))
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("0.00", "paid"))

    def test_over_return_and_early_return_are_refused_with_no_writes(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.credit_with_returns(self.ws.service, self.path, doc_id, "10.00", "2026-03-12",
                                     [{"line_index": 2, "quantity": "4"}])
        self.assertIn("exceeds", str(raised.exception))
        self.assertEqual(len(self.postings()), before)
        saved = load_state(self.store)["receivables"].to_dict()["documents"][0]
        self.assertEqual(saved["credits"], [])
        self.assertEqual(inventory_posting.saved_returns(self.store), [])

        # A return dated before the posted sale would change already-posted costing.
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.credit_with_returns(self.ws.service, self.path, doc_id, "10.00", "2026-02-20",
                                     [{"line_index": 2, "quantity": "1"}])
        self.assertIn("comes on or before posted inventory movement", str(raised.exception))
        self.assertEqual(len(self.postings()), before)
        self.assertEqual(inventory_posting.saved_returns(self.store), [])

        # The line that is not inventory-linked cannot be returned as stock.
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.credit_with_returns(self.ws.service, self.path, doc_id, "10.00", "2026-03-12",
                                     [{"line_index": 1, "quantity": "1"}])
        self.assertIn("not linked to an inventory item", str(raised.exception))
        self.assertEqual(len(self.postings()), before)

    def test_bill_vendor_return_reduces_stock_and_balances_without_inventing_cost(self):
        doc_id = docs.approve_document(self.store, self.bill_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        # The bill's widget line is 55.71 for 4 units; a 1-unit return credits 13.93 (its share).
        credit_id = docs.credit_with_returns(
            self.ws.service, self.path, doc_id, "13.93", "2026-03-12",
            [{"line_index": 1, "quantity": "1"}])
        postings = self.postings()
        self.assertEqual(len(postings), before + 1)
        totals = self.totals(postings[-1])
        self.assertEqual(sum(totals.values()), D("0"))
        self.assertEqual(totals[self.ids["Accounts payable"]], D("13.93"))
        # FIFO costing removes one unit from the oldest layer (10 units bought at 12.00), never 15.00
        # and never a number stored in the credit note.
        self.assertEqual(totals[self.inventory_account], D("-12.00"))
        self.assertEqual(totals[self.office], D("-1.93"))
        self.assertEqual(totals.get(self.cogs_account, D("0")), D("0"))
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("51.07", "partial"))
        return_row = next(r for r in self.ledger() if r["movement_id"].startswith("RET:"))
        self.assertEqual((return_row["kind"], return_row["quantity_out"], return_row["on_hand"]),
                         ("adjustment_out", "1", "13"))
        self.assertIn(credit_id, return_row["movement_id"])
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("163.71", "163.71", "0.00", "0.00", True))
        # Direct posting of the derived return movement is refused.
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "posted with that credit note"):
            inventory_service.post_movement(self.ws, return_row["movement_id"])
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "would not reverse"):
            inventory_service.void_movement(self.ws, return_row["movement_id"], void_on="2026-03-13",
                                            reason="Try")

    def test_vendor_return_uses_adjustment_account_when_other_lines_do_not_cover_remainder(self):
        doc_id = docs.approve_document(self.store, self.bill_fields())
        services.post_document(self.ws, doc_id)
        # Full 65.00 credit returns all 4 widgets. FIFO removes 48.00 of stock cost (4 x 12.00);
        # 9.29 reverses the office expense, and the 7.71 purchase-return difference goes to the
        # named inventory adjustment account (the same office account in this synthetic mapping).
        docs.credit_with_returns(self.ws.service, self.path, doc_id, "65.00", "2026-03-12",
                                 [{"line_index": 1, "quantity": "4"}])
        totals = self.totals(self.postings()[-1])
        self.assertEqual(sum(totals.values()), D("0"))
        self.assertEqual(totals[self.ids["Accounts payable"]], D("65.00"))
        self.assertEqual(totals[self.inventory_account], D("-48.00"))
        self.assertEqual(totals[self.office], D("-17.00"))
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("0.00", "paid"))
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("127.71", "127.71", "0.00", "0.00", True))

    def test_bill_return_refuses_over_return_and_insufficient_stock(self):
        doc_id = docs.approve_document(self.store, self.bill_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.credit_with_returns(self.ws.service, self.path, doc_id, "20.00", "2026-03-12",
                                     [{"line_index": 1, "quantity": "5"}])
        self.assertIn("exceeds", str(raised.exception))
        self.assertEqual(len(self.postings()), before)
        self.assertEqual(inventory_posting.saved_returns(self.store), [])
        # Take all stock out with a manual sale, then try to return one unit to the vendor.
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", __import__("datetime").date(2026, 1, 10), "purchase", "10", "12.00"),
            inventory.Movement("M2", "WIDGET", __import__("datetime").date(2026, 3, 10), "sale", "14")])
        inventory_service.post_movement(self.ws, "M2", unit_price="20.00")
        before_credit = len(self.postings())
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.credit_with_returns(self.ws.service, self.path, doc_id, "13.93", "2026-03-12",
                                     [{"line_index": 1, "quantity": "1"}])
        self.assertIn("incomplete", str(raised.exception))
        self.assertEqual(len(self.postings()), before_credit)
        saved = next(d for d in load_state(self.store)["receivables"].to_dict()["documents"] if d["id"] == doc_id)
        self.assertEqual(saved["credits"], [])
        self.assertEqual(inventory_posting.saved_returns(self.store), [])

    def test_credit_return_transient_link_failure_keeps_posted_credit_and_retries(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        real = inventory_posting.publish_credit_return
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise inventory_posting.InventoryPostingError("synthetic link failure")
            return real(*args, **kwargs)

        from unittest import mock
        with mock.patch.object(inventory_posting, "publish_credit_return", side_effect=flaky):
            credit_id = docs.credit_with_returns(
                self.ws.service, self.path, doc_id, "65.00", "2026-03-12",
                [{"line_index": 2, "quantity": "1"}])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.postings()), before + 1)
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual(row["balance"], "185.00")
        self.assertEqual([r["credit_id"] for r in inventory_posting.saved_returns(self.store)], [credit_id])
        moves = [r for r in self.ledger() if r["movement_id"].startswith("RET:")]
        self.assertEqual(len(moves), 1)
        self.assertTrue(inventory_service.reconcile(self.ws)["reconciled"])

    def test_credit_return_retry_after_lost_arap_link_reuses_same_posting(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        credit_id = party_book.record_adjustment(self.store, "credit", doc_id, "65.00", "2026-03-12")
        returns = [{"line_index": 2, "quantity": "1"}]
        first = arap_posting.post_adjustment(self.ws.service, self.path, doc_id, credit_id, "credit",
                                             "65.00", "2026-03-12", actor="test", returns=returns)
        posts = len(self.postings())
        links = arap_posting.read_links(self.store)
        key = f"{doc_id}/{credit_id}"
        update_group(self.store, arap_posting.LINK_GROUP, list,
                     lambda rows: ([r for r in rows if r.get("key") != key], None))
        again = arap_posting.post_adjustment(self.ws.service, self.path, doc_id, credit_id, "credit",
                                             "65.00", "2026-03-12", actor="test", returns=returns)
        self.assertEqual((again.command_id, again.native_transaction_id),
                         (first.command_id, first.native_transaction_id))
        self.assertEqual(len(self.postings()), posts)
        self.assertEqual(len(inventory_posting.saved_returns(self.store)), 1)
        self.assertEqual(len([r for r in self.ledger() if r["movement_id"].startswith("RET:")]), 1)
        self.assertTrue(inventory_service.reconcile(self.ws)["reconciled"])


class DocumentReversalTests(ItemizedInventoryBase):
    def totals(self, entry):
        out = {}
        for account, value in entry["splits"]:
            out[account] = out.get(account, D("0")) + D(value)
        return out

    def test_posted_item_linked_invoice_void_reverses_ledger_and_stock_once(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        # Without the ledger service, nothing changes and there is no manual-journal instruction.
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.void_document(self.store, doc_id, "Entered twice", "2026-03-15")
        self.assertIn("needs the ledger engine", str(raised.exception))
        self.assertNotIn("manual journal", str(raised.exception).lower())
        self.assertEqual(len(self.postings()), before)

        record = docs.void_document(self.store, doc_id, "Entered twice", "2026-03-15",
                                    service=self.ws.service, actor="tester")
        self.assertEqual((record["id"], record["reason"], record["voided_on"]), (doc_id, "Entered twice", "2026-03-15"))
        reversal = record["reversal"]
        self.assertTrue(reversal["native_transaction_id"])
        self.assertTrue(reversal["command_id"])
        postings = self.postings()
        self.assertEqual(len(postings), before + 1)
        original, undo = postings[-2], postings[-1]
        self.assertEqual(undo["posted_on"], "2026-03-15")
        self.assertEqual(undo["description"], f"Void Invoice {doc_id}: Entered twice")
        self.assertEqual(self.totals(undo), {a: -v for a, v in self.totals(original).items()})
        self.assertEqual(services.list_documents(self.ws), [])
        voided = docs.voided_rows(self.store)
        self.assertEqual(len(voided), 1)
        self.assertEqual(voided[0]["reversal"]["reversed_native_transaction_id"],
                         arap_posting.read_links(self.store)[doc_id].native_transaction_id)
        links = inventory_posting.read_links(self.store)
        base = links[inventory_posting.document_movement_id(doc_id, 2)]
        self.assertEqual(base["void_native_transaction_id"], reversal["native_transaction_id"])
        self.assertEqual(base["void_reason"], "Entered twice")
        ledger = inventory_service.item_ledger(self.ws)
        self.assertEqual([(r["movement_id"], r["on_hand"], r["posted"]) for r in ledger], [("M1", "10", True)])
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("120.00", "120.00", "0.00", "0.00", True))

        # A retry returns the saved void record and posts nothing more.
        again = docs.void_document(self.store, doc_id, "Entered twice", "2026-03-15",
                                   service=self.ws.service, actor="tester")
        self.assertEqual(again, record)
        self.assertEqual(len(self.postings()), before + 1)

    def test_posted_item_linked_bill_void_reverses_stock_and_payable(self):
        doc_id = docs.approve_document(self.store, self.bill_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        record = docs.void_document(self.store, doc_id, "Wrong vendor", "2026-03-15",
                                    service=self.ws.service, actor="tester")
        self.assertIn("reversal", record)
        postings = self.postings()
        self.assertEqual(len(postings), before + 1)
        self.assertEqual(self.totals(postings[-1]), {a: -v for a, v in self.totals(postings[-2]).items()})
        self.assertEqual(inventory_service.item_ledger(self.ws)[-1]["movement_id"], "M1")
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"],
                          report["cogs_ledger"], report["cogs_expected"], report["reconciled"]),
                         ("120.00", "120.00", "0.00", "0.00", True))

    def test_posted_document_with_a_credit_note_cannot_be_voided(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        docs.credit_with_returns(self.ws.service, self.path, doc_id, "65.00", "2026-03-12",
                                 [{"line_index": 2, "quantity": "1"}])
        before = len(self.postings())
        with self.assertRaises(docs.ItemizedError) as raised:
            docs.void_document(self.store, doc_id, "Try void", "2026-03-15",
                               service=self.ws.service, actor="tester")
        self.assertIn("payments, credits or refunds", str(raised.exception))
        self.assertEqual(len(self.postings()), before)
        self.assertEqual(len(services.list_documents(self.ws)), 1)
        self.assertTrue(inventory_service.reconcile(self.ws)["reconciled"])


if __name__ == "__main__":
    unittest.main()
