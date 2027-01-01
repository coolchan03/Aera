"""The Aera to Taxora hand-off: what the export must say so a return is not built on wrong figures.

Synthetic data only. The last class runs Taxora's own code when AERA_TAXORA_PATH names a checkout."""
from decimal import Decimal as D
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

from aera import taxora_groups
from aera.ar_ap import ReceivablesBook
from aera.book_reports import cash_basis_entries, cash_basis_profit_and_loss
from aera.company_records import load_state, update_group
from aera.taxora_export import PRIOR_YEARS, build_export
from aera.taxora_import import TaxoraImportError, book_sha256
from aera.ui import entry_service, services
from tests import test_itemized_inventory as base
from tests.test_book_reports import Link, posting

COMPANY = "11111111-2222-3333-4444-555555555555"
TYPES = {"bank": "BANK", "ar": "RECEIVABLE", "tax": "LIABILITY", "stock": "ASSET", "sales": "INCOME",
         "cogs": "EXPENSE", "rent": "EXPENSE", "bad": "EXPENSE", "equity": "EQUITY"}
TWO_YEARS = [posting("a", "2025-05-01", ("bank", "500.00"), ("sales", "-500.00")),
             posting("b", "2025-06-01", ("rent", "120.00"), ("bank", "-120.00")),
             posting("c", "2026-02-01", ("bank", "300.00"), ("sales", "-300.00")),
             posting("d", "2027-01-05", ("bank", "70.00"), ("sales", "-70.00"))]


def export(postings=TWO_YEARS, **changes):
    options = dict(company_id=COMPANY, tax_year=2026, accounting_basis="accrual", period_start="2026-01-01",
                   period_end="2026-12-31", postings=postings, account_types=TYPES)
    return build_export(**{**options, **changes})


def balances(payload):
    return {r["account_id"]: D(r["debit"]) - D(r["credit"]) for r in payload["trial_balance"]}


class ExportTests(unittest.TestCase):
    def test_income_and_expense_cover_the_tax_year_only(self):
        payload = export()
        self.assertEqual(balances(payload), {"bank": D("680.00"), "sales": D("-300.00"),
                                             PRIOR_YEARS: D("-380.00")})
        sheet = payload["balance_sheet"]
        self.assertEqual((sheet["current_earnings"], sheet["prior_years_earnings"]), ("300.00", "380.00"))
        ids = [i for row in payload["trial_balance"] for i in row["source_split_ids"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_an_account_without_a_type_is_refused_by_name(self):
        with self.assertRaisesRegex(ValueError, "mystery"):
            export([posting("x", "2026-01-01", ("mystery", "5"), ("bank", "-5"))])

    def test_an_empty_section_says_why(self):
        status = export()["section_status"]
        self.assertEqual(status["ownership"]["status"], "unavailable")
        self.assertTrue(status["ownership"]["reason"])
        self.assertEqual(export(ownership=[])["section_status"]["ownership"], {"status": "available"})

    def test_assets_bought_after_the_year_are_left_out(self):
        rows = [{"asset_id": "A", "acquisition_date": "2026-03-01"},
                {"asset_id": "B", "acquisition_date": "2027-01-02"}]
        self.assertEqual([a["asset_id"] for a in export(assets=rows)["assets"]], ["A"])

    def test_groups_go_on_the_rows_and_free_text_codes_do_not_break_the_import(self):
        payload = export(tax_type="1120-S", tax_mapping={"sales": "gross_receipts", "bank": "balance_sheet_asset"})
        rows = {r["account_id"]: r for r in payload["trial_balance"]}
        self.assertEqual(payload["tax_type"], "1120-S")
        self.assertEqual(rows["sales"]["account_group"], "gross_receipts")
        self.assertEqual(rows[PRIOR_YEARS]["account_group"], "balance_sheet_equity")
        self.assertTrue(all(r["tax_mapping"] is None for r in payload["trial_balance"]))
        old = export(tax_mapping={"sales": "Line 1a"})
        row = next(r for r in old["trial_balance"] if r["account_id"] == "sales")
        self.assertEqual((row["tax_mapping"], row["tax_category"]), (None, "Line 1a"))

    def test_the_same_books_exported_twice_differ_only_in_identity_and_time(self):
        one, two = export(generated_at="t1"), export(generated_at="t2")
        for payload in (one, two):
            payload.pop("export_id"), payload.pop("created_at")
        self.assertEqual(one, two)


class CashBasisTests(unittest.TestCase):
    def setUp(self):
        self.book = ReceivablesBook()
        self.book.create("AR", "I1", "c", D("100"), "2025-12-10")
        self.book.pay("I1", "p1", D("40"), "2025-12-20")
        self.book.pay("I1", "p2", D("60"), "2026-01-15")
        self.book.create("AR", "I2", "c", D("50"), "2026-11-01")
        self.links = {"I1": Link("i1", "2025-12-10"), "I2": Link("i2", "2026-11-01")}
        self.postings = [
            posting("i1", "2025-12-10", ("ar", "100"), ("sales", "-100"), ("cogs", "30"), ("stock", "-30")),
            posting("p1", "2025-12-20", ("bank", "40"), ("ar", "-40")),
            posting("p2", "2026-01-15", ("bank", "60"), ("ar", "-60")),
            posting("i2", "2026-11-01", ("ar", "50"), ("sales", "-50")),
            posting("r", "2026-03-01", ("rent", "15"), ("bank", "-15"))]

    def test_export_matches_the_cash_basis_report_and_balances(self):
        entries, missing = cash_basis_entries(self.postings, self.book, self.links, TYPES)
        self.assertEqual(missing, 0)
        payload = export(self.postings, accounting_basis="cash", basis_entries=entries)
        report, _ = cash_basis_profit_and_loss(self.postings, self.book, self.links, TYPES, "2026-01-01",
                                               "2026-12-31", {})
        self.assertEqual(payload["profit_and_loss"]["net_income"], report[-1][-1])
        found = balances(payload)
        self.assertEqual((found["sales"], found["cogs"], found["rent"]), (D("-60"), D("18"), D("15")))
        self.assertEqual(found["ar"], 0)  # the unpaid invoice is not income yet, so nothing is owed on this basis
        self.assertEqual(found["stock"], D("-30"))  # all of it was paid for by year end
        self.assertEqual(found[PRIOR_YEARS], D("-28"))
        self.assertEqual(sum(found.values()), 0)

    def test_cash_without_the_cash_entries_is_refused(self):
        with self.assertRaisesRegex(ValueError, "cash"):
            export(self.postings, accounting_basis="cash")

    def test_the_book_hash_is_of_the_ledger_not_of_the_basis(self):
        entries, _ = cash_basis_entries(self.postings, self.book, self.links, TYPES)
        payload = export(self.postings, accounting_basis="cash", basis_entries=entries)
        self.assertEqual(payload["source"]["book_payload_sha256"], book_sha256(self.postings, TYPES))


class CompanyTests(base.ItemizedInventoryBase):
    def prepared(self, year=2026, basis="accrual"):
        return services.build_taxora_export(self.ws, year, basis)

    def proposal(self, value="25.00", **changes):
        snapshot = self.store.read()
        company = snapshot.metadata["company_id"]
        types = services.company_types(self.ws)[0]
        return {"proposal_id": str(uuid4()), "company_id": company, "source_package_id": str(uuid4()),
                "source_book_sha256": book_sha256(self.postings(), types), "scope": "financial_book",
                "tax_year": 2026, "reason": "Reclassify a repair", "source_company_generation": snapshot.generation,
                "journal": {"command_id": str(uuid4()), "company_id": company, "posted_on": "2026-12-31",
                            "currency": "USD", "description": "Reclassify", "kind": "journal", "splits": [
                                {"account_id": self.materials, "value": value, "memo": ""},
                                {"account_id": self.office, "value": "-" + value, "memo": ""}]}, **changes}

    def test_fiscal_year_companies_export_their_own_year(self):
        metadata = dict(self.store.read().metadata, fiscal_year_start_month=7)
        with patch.object(services.CompanyStore, "read", autospec=True, side_effect=(
                lambda store, _real=services.CompanyStore.read: _with_metadata(_real(store), metadata))):
            self.assertEqual(self.prepared()["period"], {"start": "2026-07-01", "end": "2027-06-30"})

    def test_mileage_reaches_the_export(self):
        update_group(self.store, "mileage", dict, lambda _c: ({
            "vehicles": [["V1", "Truck"]], "years": [["V1", "2026", "100", "150", "0.725", "synthetic"]],
            "trips": [["T1", "V1", "2026-02-01", "50", "business", "100", "150"],
                      ["T0", "V1", "2025-02-01", "9", "personal", "91", "100"]]}, None))
        payload = self.prepared()
        self.assertEqual(payload["vehicles"][0]["vehicle_id"], "V1")
        self.assertEqual([t["trip_id"] for t in payload["trips"]], ["T1"])
        self.assertEqual(payload["section_status"]["vehicles"], {"status": "available"})

    def test_adjustment_can_be_sent_again_and_is_remembered(self):
        proposals = [self.proposal(), self.proposal("5.00")]
        first = services.import_taxora_adjustments(self.ws, proposals, actor="Alex", approved=True)
        count = len(self.postings())
        again = services.import_taxora_adjustments(self.ws, proposals, actor="Alex", approved=True)
        self.assertEqual([r["native_transaction_id"] for r in first], [r["native_transaction_id"] for r in again])
        self.assertEqual(len(self.postings()), count)
        saved = load_state(self.store)["taxora_imports"]
        self.assertEqual([(r["proposal_id"], r["reason"], r["approved_by"]) for r in saved],
                         [(p["proposal_id"], "Reclassify a repair", "Alex") for p in proposals])

    def test_an_interrupted_batch_can_be_finished(self):
        proposals = [self.proposal(), self.proposal("5.00")]
        services.import_taxora_adjustments(self.ws, proposals[:1], actor="Alex", approved=True)
        done = services.import_taxora_adjustments(self.ws, proposals, actor="Alex", approved=True)
        self.assertEqual(len(done), 2)

    def test_new_proposal_from_old_books_and_reused_proposal_id_are_refused(self):
        old, kept = self.proposal(), self.proposal()
        services.import_taxora_adjustments(self.ws, [kept], actor="Alex", approved=True)
        with self.assertRaisesRegex(TaxoraImportError, "different book revision"):
            services.import_taxora_adjustments(self.ws, [old], actor="Alex", approved=True)
        with self.assertRaisesRegex(TaxoraImportError, "already used"):
            services.import_taxora_adjustments(self.ws, [self.proposal(proposal_id=kept["proposal_id"])],
                                               actor="Alex", approved=True)


class ScreenTests(base.ItemizedInventoryBase):
    def setUp(self):
        super().setUp()
        from aera.ui.taxora_sheet import TaxoraSheet
        self.sheet = TaxoraSheet(self.ws)
        bank = self.ids["Operating bank"]
        for day, amount in (("2025-06-01", D("900.00")), ("2026-06-01", D("250.00"))):
            entry_service.post_command(self.ws, entry_service.new_register_command(
                self.ws, bank, self.sales, day, "Sale", amount, None))

    def loaded(self):
        return self.sheet.from_books({"settings": [["1120-S", "2026", "accrual"]], "accounts": []})

    def test_load_lists_accounts_with_suggestions_to_review(self):
        groups = {row[0]: row[2] for row in self.loaded()["accounts"]}
        self.assertNotIn("Assets", groups)  # a heading holds no money
        self.assertEqual((groups["Sales"], groups["Operating bank"]), ("gross_receipts", "balance_sheet_asset"))
        self.assertIn("gross_receipts", self.sheet.choices("accounts", self.loaded())[2])
        self.assertNotIn("supplies", self.sheet.choices("accounts", self.loaded())[2])  # a Schedule C group

    def test_result_totals_each_group_and_names_what_is_missing(self):
        data = self.loaded()
        for row in data["accounts"]:
            if row[0] == "Sales":
                row[2] = ""
        lines = self.sheet.compute(data)
        self.assertIn(("Needs a group", "Sales", "-250.00"), lines)
        ready = self.sheet.compute(self.loaded())
        self.assertIn(("gross_receipts", "Sales", "250.00"), ready)
        self.assertEqual(ready[0][0], "Ready")

    def test_balance_on_the_wrong_side_is_pointed_out(self):
        data = self.loaded()
        for row in data["accounts"]:
            if row[0] == "Sales":
                row[2] = "sales_returns"
        self.assertTrue(any(line[0] == "Wrong side" and line[1].startswith("Sales") for line in self.sheet.compute(data)))

    def test_save_keeps_the_groups_by_account_and_refuses_unknown_ones(self):
        data = self.loaded()
        self.sheet.before_save(data)
        self.assertEqual(services.read_tax_mapping(self.ws)[self.sales], "gross_receipts")
        data["accounts"][0][2] = "nonsense"
        with self.assertRaisesRegex(ValueError, "nonsense"):
            self.sheet.before_save(data)

    def test_export_uses_what_is_on_screen(self):
        name, content, message = self.sheet.export(self.loaded())
        payload = json.loads(content)
        self.assertEqual((name, payload["tax_type"], payload["tax_year"]), (
            "taxora-2026-accrual.json", "1120-S", 2026))
        self.assertIn("Ready", message)


def _with_metadata(snapshot, metadata):
    from dataclasses import replace
    return replace(snapshot, metadata=metadata)


TAXORA = os.environ.get("AERA_TAXORA_PATH", "")


@unittest.skipUnless(TAXORA and (Path(TAXORA) / "taxora").is_dir(),
                     "Set AERA_TAXORA_PATH to a Taxora checkout; this is not a passed integration test.")
class RealTaxoraTests(base.ItemizedInventoryBase):
    def setUp(self):
        super().setUp()
        if TAXORA not in sys.path:
            sys.path.append(TAXORA)

    def test_groups_are_the_ones_taxora_accepts(self):
        from taxora import aera_line_mapping as theirs
        self.assertEqual(set(theirs.TAX_TYPES), set(taxora_groups.TAX_TYPES))
        for name, table in theirs.TAX_TYPES.items():
            self.assertEqual({g: side for g, (_field, side) in table["groups"].items()},
                             taxora_groups.TAX_TYPES[name], name)
        self.assertEqual(theirs._NON_TAX, taxora_groups.NON_TAX)

    def test_taxora_reads_two_years_without_counting_the_first_twice(self):
        from taxora.aera_line_mapping import map_trial_balance
        bank = self.ids["Operating bank"]
        for day, amount in (("2025-06-01", D("900.00")), ("2026-06-01", D("250.00"))):
            entry_service.post_command(self.ws, entry_service.new_register_command(
                self.ws, bank, self.sales, day, "Sale", amount, None))
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, self.ids["Equipment"], self.office, "2026-12-31", "Depreciation", D("-40.00"), None))
        options = dict(tax_type="1120-S", groups=services.suggested_tax_groups(self.ws, "1120-S"))
        payload = json.loads(json.dumps(services.build_taxora_export(self.ws, 2026, "accrual", **options)))
        result = map_trial_balance(payload, selected_tax_type="1120-S", expected_company_id=payload["company_id"],
                                   expected_tax_year=2026)
        self.assertEqual([d["account_id"] for d in result["diagnostics"] if d["code"] == "OPPOSITE_SIDE_BALANCE"],
                         [self.ids["Equipment"]])  # a contra balance is for review, not refused
        totals = {t["field"]: t["amount"] for t in result["target_totals"]}
        self.assertEqual(totals["gross_receipts"], "250.00")

        import taxora.integration as integration
        again = services.build_taxora_export(self.ws, 2026, "accrual", **options)
        first = integration.prepare_import(payload, expected_company_id=payload["company_id"], expected_tax_year=2026)
        second = integration.prepare_import(again, expected_company_id=payload["company_id"], expected_tax_year=2026,
                                            previous_imports={first["import_key"]: first["content_digest"]})
        self.assertEqual(second["status"], "duplicate")


if __name__ == "__main__":
    unittest.main()
