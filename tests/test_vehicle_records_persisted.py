"""Persisted vehicle records: stable IDs, evidence hashes, annual exports, claims and tie-out."""
import base64
import csv
from decimal import Decimal as D
import io
from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader

from aera import vehicle_records as vr
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from tests.test_company import WorkflowOnlyEngine

RATE = D("0.50")
RATE_SOURCE = "Synthetic rate table 2026 (test fixture only)"
ACCOUNT = "e" * 32
BANK = "a" * 32


class VehicleRecordBase(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-vehicle-records-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Vehicles.aera"
        self.store = CompanyService(WorkflowOnlyEngine()).create(self.path, name="Synthetic vehicles")
        vr.add_vehicle(self.store, "V1", "Synthetic sedan")
        vr.add_trip(self.store, "T1", "V1", "2026-01-05", "40", "business", 1000, 1040)
        vr.add_trip(self.store, "T2", "V1", "2026-01-06", "10", "personal", 1040, 1050)

    def add_trip_evidence(self, trip_id="T1", data=b"synthetic odometer photo", file_name="odometer.jpg",
                          kind="odometer_photo", year=None, vehicle_id=None):
        return vr.add_evidence(self.store, file_name, data, kind, trip_id=trip_id,
                               year=year, vehicle_id=vehicle_id)

    def report(self, **kwargs):
        return vr.annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE, **kwargs)

    def add_postings(self, postings):
        update_group(self.store, "postings", list, lambda current: (list(current) + postings, None))


class PersistedVehicleTripTests(VehicleRecordBase):
    def test_vehicles_and_trips_persist_across_reopen_with_stable_ids(self):
        store = CompanyStore(self.path)
        self.assertEqual(vr.list_vehicles(store), [{"vehicle_id": "V1", "description": "Synthetic sedan"}])
        self.assertEqual([t["trip_id"] for t in vr.list_trips(store)], ["T1", "T2"])
        self.assertEqual(vr.get_trip(store, "T1")["miles"], D("40"))
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_vehicle(store, "V1", "Duplicate")
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_trip(store, "T1", "V1", "2026-01-07", "5", "business", 1050, 1055)
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_trip(store, "T3", "NOPE", "2026-01-07", "5", "business", 1050, 1055)

    def test_trip_validation_rejects_bad_readings_dates_purposes_and_floats(self):
        cases = (
            {"trip_id": "X1", "vehicle_id": "V1", "trip_date": "2026-01-07", "miles": "6",
             "purpose": "business", "odometer_start": 1050, "odometer_end": 1055},  # miles mismatch
            {"trip_id": "X2", "vehicle_id": "V1", "trip_date": "2026-02-30", "miles": "5",
             "purpose": "business", "odometer_start": 1050, "odometer_end": 1055},
            {"trip_id": "X3", "vehicle_id": "V1", "trip_date": "2026-01-07", "miles": "5",
             "purpose": "misc", "odometer_start": 1050, "odometer_end": 1055},
            {"trip_id": "X4", "vehicle_id": "V1", "trip_date": "2026-01-07", "miles": 5.0,
             "purpose": "business", "odometer_start": 1050, "odometer_end": 1055},
        )
        before = load_state(self.store).get("mileage")
        for item in cases:
            with self.subTest(trip=item["trip_id"]), self.assertRaises(vr.VehicleRecordError):
                vr.add_trip_record(self.store, item)
        self.assertEqual(load_state(self.store).get("mileage"), before)

    def test_existing_worksheet_row_shape_is_read_without_conversion(self):
        # The worksheet screen saves every cell as text. New functions must still read it.
        legacy = {"vehicles": [["VAN", "Old van"]],
                  "trips": [["L1", "VAN", "2026-02-02", "40", "business", "1000", "1040"]],
                  "years": [["VAN", "2026", "1000", "1040", "0.50", "Test rate"]]}
        update_group(self.store, "mileage", dict, lambda _current: (legacy, None))
        store = CompanyStore(self.path)
        self.assertEqual(vr.get_trip(store, "L1")["odometer_end"], 1040)
        report = vr.annual_report(store, "VAN", 2026, "1000", "1040", "0.50", "Test rate",
                                  require_evidence=False)
        self.assertEqual(report["business_miles"], D("40"))
        self.assertEqual(report["evidence_ids"], ())


class EvidenceTests(VehicleRecordBase):
    def test_evidence_round_trip_verification_filters_and_link_inference(self):
        added = self.add_trip_evidence("T1", b"first bytes", "first.jpg")
        self.assertEqual(added["vehicle_id"], "V1")
        self.assertEqual(added["trip_id"], "T1")
        self.assertEqual(added["year"], 2026)
        self.assertEqual(added["sha256"], __import__("hashlib").sha256(b"first bytes").hexdigest())
        meta, data = vr.read_evidence(self.store, added["evidence_id"])
        self.assertEqual(data, b"first bytes")
        self.assertNotIn("content_b64", meta)
        self.assertEqual(vr.verify_all_evidence(self.store), 1)
        self.assertEqual(len(vr.list_evidence(self.store, vehicle_id="V1", trip_id="T1", year=2026)), 1)
        self.assertEqual(vr.list_evidence(self.store, year=2025), [])
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_evidence(self.store, "x.pdf", b"bytes", "receipt", trip_id="T1", vehicle_id="OTHER")
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_evidence(self.store, "x.pdf", b"bytes", "receipt", trip_id="T1", year=2025)

    def test_duplicate_ids_content_links_and_unsafe_inputs_are_refused(self):
        first = self.add_trip_evidence("T1", b"same", "a.jpg")
        with self.assertRaises(vr.VehicleRecordError):
            self.add_trip_evidence("T1", b"same", "b.jpg")  # duplicate content on same link
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_evidence(self.store, "c.jpg", b"other", "other", vehicle_id="V1", year=2026,
                            evidence_id=first["evidence_id"])
        for name in ("../escape.jpg", "a/b.jpg", "a\\b.jpg", "", " spaced.jpg"):
            with self.subTest(name=name), self.assertRaises(vr.VehicleRecordError):
                vr.add_evidence(self.store, name, b"x", "receipt", vehicle_id="V1")
        with self.assertRaises(vr.VehicleRecordError):
            self.add_trip_evidence("T1", b"x", "x.jpg", kind="invented")
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_evidence(self.store, "x.jpg", b"x", "receipt")

    def test_tampered_content_and_missing_evidence_are_refused(self):
        record = self.add_trip_evidence("T1")

        def tamper(current):
            rows = current["evidence"]
            rows[0]["content_b64"] = base64.b64encode(b"different bytes").decode("ascii")
            return current, None

        update_group(self.store, "mileage", dict, tamper)
        with self.assertRaises(vr.VehicleRecordError):
            vr.read_evidence(self.store, record["evidence_id"])
        with self.assertRaises(vr.VehicleRecordError):
            vr.verify_all_evidence(self.store)
        with self.assertRaises(vr.VehicleRecordError):
            self.report()

    def test_report_requires_evidence_for_every_trip_by_default(self):
        self.add_trip_evidence("T1")
        with self.assertRaises(vr.VehicleRecordError) as caught:
            self.report()
        self.assertIn("T2", str(caught.exception))
        # Explicit opt-out is available for a draft report, but never hides a missing link by default.
        draft = self.report(require_evidence=False)
        self.assertEqual(draft["trip_evidence"]["T1"][0]["evidence_id"], draft["evidence_ids"][0])
        self.assertEqual(draft["trip_evidence"]["T2"], ())


class AnnualReportAndExportTests(VehicleRecordBase):
    def setUp(self):
        super().setUp()
        self.first = self.add_trip_evidence("T1", b"trip one evidence", "odometer.jpg")
        self.second = self.add_trip_evidence("T2", b"trip two evidence", "parking.txt", kind="receipt")
        self.year_item = vr.add_evidence(self.store, "insurance.pdf", b"policy bytes", "insurance",
                                         vehicle_id="V1", year=2026)

    def test_report_has_totals_evidence_ids_and_per_trip_evidence(self):
        report = self.report()
        self.assertEqual(report["total_miles"], D("50"))
        self.assertEqual(report["business_miles"], D("40"))
        self.assertEqual(report["business_use_pct"], D("80.00"))
        self.assertEqual(report["mileage_amount"], D("20.00"))
        self.assertEqual(report["evidence_trip_ids"], ("T1", "T2"))
        self.assertEqual(report["evidence_ids"], (self.first["evidence_id"], self.second["evidence_id"],
                                                  self.year_item["evidence_id"]))
        self.assertEqual(report["trip_evidence"]["T1"][0]["sha256"], self.first["sha256"])
        self.assertEqual(report["actual_expenses_total"], D("0.00"))
        self.assertIsNone(report["claimed_method"])

    def test_csv_export_contains_totals_per_trip_evidence_and_hashes(self):
        text = vr.export_annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        rows = list(csv.reader(io.StringIO(text)))
        self.assertIn(["summary", "vehicle_id", "V1"], rows)
        self.assertIn(["summary", "business_miles", "40"], rows)
        flat = "\n".join(",".join(row) for row in rows)
        self.assertIn(self.first["evidence_id"], flat)
        self.assertIn(self.first["sha256"], flat)
        self.assertIn(self.second["sha256"], flat)
        self.assertIn("Not an official tax form", flat)
        target = Path(self.folder.name) / "report.csv"
        written = vr.export_annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE,
                                          RATE_SOURCE, fmt="csv", path=target)
        self.assertEqual(written, str(target))
        self.assertEqual(target.read_text(encoding="utf-8"), text)

    def test_pdf_export_contains_totals_and_evidence_hashes(self):
        data = vr.export_annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE,
                                       RATE_SOURCE, fmt="pdf")
        self.assertTrue(data.startswith(b"%PDF-"))
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        compact = "".join(text.split())
        self.assertIn("Annualvehiclebusiness-usereport:V1(2026)", compact)
        self.assertIn("Businessmiles40", compact)
        self.assertIn("Mileagemethodamount20.00", compact)
        self.assertIn(self.first["evidence_id"], compact)
        self.assertIn(self.first["sha256"], compact)
        self.assertIn(self.year_item["sha256"], compact)
        target = Path(self.folder.name) / "report.pdf"
        written = vr.export_annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE,
                                          RATE_SOURCE, fmt="pdf", path=target)
        self.assertEqual(written, str(target))
        self.assertTrue(Path(written).read_bytes().startswith(b"%PDF-"))
        written_text = "".join("".join((page.extract_text() or "") for page in
                                      PdfReader(written).pages).split())
        self.assertIn(self.first["evidence_id"], written_text)
        self.assertIn(self.year_item["sha256"], written_text)
        with self.assertRaises(vr.VehicleRecordError):
            vr.export_annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE,
                                    RATE_SOURCE, fmt="xlsx")

    def test_export_and_view_work_without_a_signed_in_user(self):
        # All three saved roles include view, records and export; this records the owner-mode path.
        self.assertEqual(self.report()["business_miles"], D("40"))
        text = vr.export_annual_report(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        self.assertIn("business_miles,40", text)


class DeductionClaimTests(VehicleRecordBase):
    def setUp(self):
        super().setUp()
        self.add_trip_evidence("T1")
        self.add_trip_evidence("T2")

    def test_claim_mileage_persists_and_blocks_method_switch_and_record_changes(self):
        claim = vr.claim_mileage(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        self.assertEqual(claim["method"], "mileage")
        self.assertEqual(claim["amount"], "20.00")
        self.assertEqual(vr.get_claim(CompanyStore(self.path), "V1", 2026)["claim_id"], "claim:V1:2026")
        self.assertEqual([c["method"] for c in vr.list_claims(self.store)], ["mileage"])
        with self.assertRaises(vr.VehicleRecordError):
            vr.claim_mileage(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        with self.assertRaises(vr.VehicleRecordError):
            vr.claim_actual(self.store, "V1", 2026, D("1000"), D("1050"), "ledger", require_tied=False)
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_trip(self.store, "T3", "V1", "2026-02-01", "5", "business", 1050, 1055)
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_expense(self.store, "V1", "2026-03-01", "10.00", ACCOUNT)

    def test_claims_are_independent_by_vehicle_year_and_survive_reopen(self):
        vr.claim_mileage(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        vr.add_trip(self.store, "T3", "V1", "2027-01-05", "50", "business", 1050, 1100)
        vr.add_evidence(self.store, "y2027.jpg", b"2027 evidence", "odometer_photo", trip_id="T3")
        second = vr.claim_mileage(self.store, "V1", 2027, D("1050"), D("1100"), RATE, RATE_SOURCE)
        self.assertEqual(second["amount"], "25.00")
        reopened = CompanyStore(self.path)
        self.assertEqual([c["year"] for c in vr.list_claims(reopened)], [2026, 2027])

    def test_compare_deductions_shows_both_amounts_and_never_claims(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "100.00", ACCOUNT, "Fuel")
        comparison = vr.compare_deductions(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        self.assertEqual(comparison["mileage_amount"], D("20.00"))
        self.assertEqual(comparison["total_expenses"], D("100.00"))
        self.assertEqual(comparison["actual_amount"], D("80.00"))
        self.assertEqual(comparison["difference"], D("60.00"))
        self.assertEqual(comparison["higher"], "actual")
        self.assertIsNone(comparison["claimed_method"])
        self.assertIsNone(vr.get_claim(self.store, "V1", 2026))

    def test_actual_claim_requires_tie_out_and_then_locks_the_year(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "100.00", ACCOUNT, "Fuel", posting_id="p-fuel")
        with self.assertRaises(vr.VehicleTieOutError) as caught:
            vr.claim_actual(self.store, "V1", 2026, D("1000"), D("1050"), "synthetic expense ledger")
        self.assertEqual(caught.exception.report["difference"], D("100.00"))
        self.add_postings([{"command_id": "p-fuel", "posted_on": "2026-03-01", "description": "Fuel",
                            "splits": [[ACCOUNT, "100.00"], [BANK, "-100.00"]]}])
        claim = vr.claim_actual(self.store, "V1", 2026, D("1000"), D("1050"), "synthetic expense ledger")
        self.assertEqual(claim["method"], "actual")
        self.assertEqual(claim["amount"], "80.00")
        self.assertEqual(claim["expense_ids"], [vr.list_expenses(self.store, "V1", 2026)[0]["expense_id"]])
        with self.assertRaises(vr.VehicleRecordError):
            vr.claim_mileage(self.store, "V1", 2026, D("1000"), D("1050"), RATE, RATE_SOURCE)
        with self.assertRaises(vr.VehicleRecordError):
            vr.add_expense(self.store, "V1", "2026-04-01", "5.00", ACCOUNT)

    def test_actual_claim_with_explicit_untied_choice_and_source_required(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "25.00", ACCOUNT)
        with self.assertRaises(vr.VehicleRecordError):
            vr.claim_actual(self.store, "V1", 2026, D("1000"), D("1050"), "", require_tied=False)
        claim = vr.claim_actual(self.store, "V1", 2026, D("1000"), D("1050"), "manual review pending posting",
                                require_tied=False)
        self.assertEqual(claim["amount"], "20.00")


class LedgerTieOutTests(VehicleRecordBase):
    def test_tie_out_matches_saved_postings_and_accepts_supplied_postings(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "100.00", ACCOUNT, "Fuel", posting_id="p1")
        postings = [
            {"command_id": "p1", "posted_on": "2026-03-01", "description": "Fuel",
             "splits": [[ACCOUNT, "100.00"], [BANK, "-100.00"]]},
            {"command_id": "other", "posted_on": "2026-03-02", "description": "Unrelated office cost",
             "splits": [[ACCOUNT, "45.00"], [BANK, "-45.00"]]},
        ]
        supplied = vr.ledger_tie_out(self.store, "V1", 2026, postings, strict=True)
        self.assertTrue(supplied["ties"])
        self.assertEqual(supplied["difference"], D("0.00"))
        self.assertEqual(supplied["matched"][0]["posting_id"], "p1")
        # Unrelated same-account lines that do not match any expense are out of this vehicle's scope.
        self.assertEqual(supplied["unmatched_ledger_lines"], [])
        self.add_postings(postings)
        saved = vr.ledger_tie_out(self.store, "V1", 2026, strict=True)
        self.assertEqual(saved["matched"], supplied["matched"])

    def test_mismatch_is_flagged_with_difference_and_strict_raises(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "100.00", ACCOUNT, "Fuel", posting_id="p1")
        self.add_postings([{"command_id": "p1", "posted_on": "2026-03-01", "description": "Fuel",
                            "splits": [[ACCOUNT, "90.00"], [BANK, "-90.00"]]}])
        report = vr.ledger_tie_out(self.store, "V1", 2026)
        self.assertFalse(report["ties"])
        self.assertEqual(report["recorded_total"], D("100.00"))
        self.assertEqual(report["ledger_total"], D("0.00"))
        self.assertEqual(report["difference"], D("100.00"))
        self.assertEqual(report["unmatched_expenses"][0]["expense_id"], vr.list_expenses(self.store)[0]["expense_id"])
        with self.assertRaises(vr.VehicleTieOutError) as caught:
            vr.ledger_tie_out(self.store, "V1", 2026, strict=True)
        self.assertEqual(caught.exception.report["difference"], D("100.00"))

    def test_duplicate_posted_lines_and_ambiguous_matches_are_flagged_not_guessed(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "10.00", ACCOUNT, "First")
        vr.add_expense(self.store, "V1", "2026-03-01", "10.00", ACCOUNT, "Second")
        self.add_postings([
            {"command_id": "p-dup-a", "posted_on": "2026-03-01", "description": "Fuel",
             "splits": [[ACCOUNT, "10.00"], [BANK, "-10.00"]]},
            {"command_id": "p-dup-b", "posted_on": "2026-03-01", "description": "Duplicate fuel",
             "splits": [[ACCOUNT, "10.00"], [BANK, "-10.00"]]},
        ])
        report = vr.ledger_tie_out(self.store, "V1", 2026)
        self.assertFalse(report["ties"])
        self.assertEqual(len(report["unmatched_expenses"]), 2)
        self.assertTrue(all("ambiguous" in row["reason"] for row in report["unmatched_expenses"]))
        self.assertEqual(len(report["unmatched_ledger_lines"]), 2)
        self.assertEqual(report["difference"], D("20.00"))

    def test_linked_posting_with_wrong_date_or_missing_is_reported(self):
        vr.add_expense(self.store, "V1", "2026-03-01", "10.00", ACCOUNT, "Fuel", posting_id="p-late")
        self.add_postings([{"command_id": "p-other", "posted_on": "2026-03-01", "description": "Fuel",
                            "splits": [[ACCOUNT, "10.00"], [BANK, "-10.00"]]}])
        report = vr.ledger_tie_out(self.store, "V1", 2026)
        self.assertFalse(report["ties"])
        self.assertIn("not in the supplied postings", report["unmatched_expenses"][0]["reason"])
        self.assertEqual(len(report["unmatched_ledger_lines"]), 1)


if __name__ == "__main__":
    unittest.main()
