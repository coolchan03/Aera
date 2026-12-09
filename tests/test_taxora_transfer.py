import unittest
from datetime import date
from uuid import UUID, uuid4

from aera.taxora_transfer import (TransferError, build_transfer, transfer_hash,
                                  validate_transfer_freshness, validate_transfer_package,
                                  verify_transfer_hash)


class TaxoraTransferTests(unittest.TestCase):
    def test_fiscal_year_period_can_span_calendar_years(self):
        args = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                    currency="USD", accounting_basis="cash",
                    period=(date(2025, 10, 1), date(2026, 9, 30)), company_generation=0,
                    book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                    aera_version="0.1", engine_version="5.17")
        trip = {"trip_id": str(uuid4()), "vehicle_id": str(uuid4()),
                "date": "2025-12-01", "purpose_category": "business", "distance": "1",
                "distance_unit": "mile", "business_purpose": "Work"}
        build_transfer(**args, sections={"mileage": {"status": "available",
            "records": [trip]}})

    def test_tax_year_must_overlap_transfer_period(self):
        args = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                    currency="USD", accounting_basis="cash",
                    period=(date(2025, 1, 1), date(2025, 12, 31)), company_generation=0,
                    book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                    aera_version="0.1", engine_version="5.17")
        with self.assertRaises(TransferError):
            build_transfer(**args)
        args["period"] = (date(2025, 10, 1), date(2026, 9, 30))
        build_transfer(**args)

    def test_typed_activity_dates_must_match_transfer_period(self):
        base = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                    currency="USD", accounting_basis="accrual",
                    period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
                    book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                    aera_version="0.1", engine_version="5.17")
        asset = {"asset_id": str(uuid4()), "acquisition_date": "2025-12-31",
                 "placed_in_service_date": "2026-02-01", "depreciable": True,
                 "cost": "100", "business_use_percent": "100", "book_basis": "100",
                 "tax_basis": None}
        build_transfer(**base, sections={"fixed_assets": {"status": "available",
            "records": [asset]}})
        trip = {"trip_id": str(uuid4()), "vehicle_id": str(uuid4()),
                "date": "2025-12-31", "purpose_category": "business", "distance": "1",
                "distance_unit": "mile", "business_purpose": "Work"}
        with self.assertRaises(TransferError):
            build_transfer(**base, sections={"mileage": {"status": "available",
                "records": [trip]}})

    def test_transfer_rejects_reused_trial_balance_and_mileage_sources(self):
        base = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                    currency="USD", accounting_basis="cash",
                    period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
                    book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                    aera_version="0.1", engine_version="5.17")
        split_id = "b" * 32
        rows = [{"account_id": identity * 32, "account_name": "Account",
                 "net_debit_balance": "5", "source_split_ids": [split_id]}
                for identity in ("a", "c")]
        with self.assertRaises(TransferError):
            build_transfer(**base, sections={"trial_balance": {"status": "available",
                "records": rows}})

        shared = "mileage-source"
        trips = [{"trip_id": str(uuid4()), "vehicle_id": str(uuid4()),
                  "date": f"2026-01-0{index}", "purpose_category": "business",
                  "distance": "1", "distance_unit": "mile", "business_purpose": "Work",
                  "source_record_ids": [shared]} for index in (1, 2)]
        with self.assertRaises(TransferError):
            build_transfer(**base, sections={"mileage": {"status": "available",
                "records": trips}})

    def test_transfer_rejects_duplicate_typed_record_identities(self):
        base = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                    currency="USD", accounting_basis="cash",
                    period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
                    book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                    aera_version="0.1", engine_version="5.17")
        account = {"account_id": "a" * 32, "account_name": "Cash",
                   "net_debit_balance": "10.00", "source_split_ids": ["b" * 32]}
        with self.assertRaises(TransferError):
            build_transfer(**base, sections={"trial_balance": {"status": "available",
                "records": [account, dict(account)]}})
    def test_typed_sections_reject_float_amounts_invalid_ids_and_out_of_range_values(self):
        base = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                    currency="USD", accounting_basis="cash",
                    period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
                    book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                    aera_version="0.1", engine_version="5.17")
        bad_records = [
            ("trial_balance", {"account_id": "bad", "account_name": "Cash",
                                "net_debit_balance": 1.25, "source_split_ids": []}),
            ("fixed_assets", {"asset_id": str(uuid4()), "acquisition_date": "2026-01-01",
                              "placed_in_service_date": "2026-01-01", "depreciable": True,
                              "cost": "-1.00", "business_use_percent": "101",
                              "book_basis": "-1", "tax_basis": None}),
            ("mileage", {"trip_id": str(uuid4()), "vehicle_id": str(uuid4()),
                          "date": "2026-01-01", "purpose_category": "business",
                          "distance": "-1", "distance_unit": "mile",
                          "business_purpose": "Travel"}),
        ]
        for section, record in bad_records:
            with self.subTest(section=section), self.assertRaises(TransferError):
                build_transfer(**base, sections={section: {"status": "available",
                                                           "records": [record]}})

    def test_zero_transfer_identities_are_rejected(self):
        with self.assertRaises(TransferError):
            build_transfer(
                package_id="00000000-0000-0000-0000-000000000000",
                company_id=str(uuid4()), tax_year=2026, currency="USD",
                accounting_basis="cash", period=(date(2026, 1, 1), date(2026, 12, 31)),
                company_generation=0, book_payload=b"native",
                generated_at="2026-12-07T12:00:00+00:00", aera_version="0.1",
                engine_version="5.17")

    def test_transfer_contains_all_sections_and_source_identity(self):
        company = str(uuid4())
        package = build_transfer(
            package_id=str(uuid4()), company_id=company, tax_year=2026,
            currency="USD", accounting_basis="accrual",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=4,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17",
        )
        self.assertEqual(package["company_id"], company)
        self.assertEqual(package["sections"]["payroll"]["status"], "unavailable")
        self.assertEqual(set(package["sections"]), {
            "trial_balance", "accounts", "tax_mappings", "transactions", "fixed_assets",
            "vehicles", "mileage", "actual_vehicle_expenses", "payroll", "ownership",
            "supporting_records"})
        self.assertEqual(package["transfer_sha256"], transfer_hash(package))
        self.assertTrue(verify_transfer_hash(package))
        self.assertEqual(validate_transfer_package(package)["package_id"], package["package_id"])

    def test_transfer_hash_changes_when_content_changes(self):
        kwargs = dict(package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                      currency="USD", accounting_basis="cash",
                      period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
                      book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                      aera_version="0.1", engine_version="5.17")
        package = build_transfer(**kwargs)
        changed = {**package, "tax_year": 2027}
        self.assertNotEqual(package["transfer_sha256"], transfer_hash(changed))
        with self.assertRaises(TransferError):
            verify_transfer_hash(changed)

    def test_unavailable_sections_have_reasons(self):
        with self.assertRaises(TransferError):
            build_transfer(
                package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
                currency="USD", accounting_basis="cash",
                period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
                book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
                aera_version="0.1", engine_version="5.17",
                sections={"payroll": {"status": "unavailable", "records": None}},
            )

    def test_validation_retains_canonical_section_metadata(self):
        package = build_transfer(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis="cash",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17",
            sections={"payroll": {"status": "unavailable", "records": None,
                                  "reason": "  Not supported by this fixture  "}})
        checked = validate_transfer_package(package)
        self.assertEqual(checked["sections"]["payroll"]["reason"],
                         "Not supported by this fixture")

    def test_transfer_rejects_malformed_sections_and_versions(self):
        kwargs = dict(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis="cash",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17")
        with self.assertRaises(TransferError):
            build_transfer(**kwargs, sections=[])
        with self.assertRaises(TransferError):
            build_transfer(**{**kwargs, "aera_version": ""})

    def test_transfer_requires_timezone_aware_generation_timestamp(self):
        kwargs = dict(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis="cash",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
            book_payload=b"native", aera_version="0.1", engine_version="5.17")
        with self.assertRaises(TransferError):
            build_transfer(**kwargs, generated_at="2026-12-07T12:00:00")
        package = build_transfer(**kwargs, generated_at=" 2026-12-07T12:00:00+00:00 ")
        self.assertEqual(package["source"]["generated_at"], "2026-12-07T12:00:00+00:00")

    def test_validation_rejects_timezone_naive_generated_at_even_with_valid_hash(self):
        package = build_transfer(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis="cash",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17")
        package["source"]["generated_at"] = "2026-12-07T12:00:00"
        package["transfer_sha256"] = transfer_hash(package)
        with self.assertRaises(TransferError):
            validate_transfer_package(package)

    def test_validation_canonicalizes_transfer_identity_uuids(self):
        package = build_transfer(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis="cash",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17")
        package["package_id"] = package["package_id"].replace("-", "").upper()
        package["transfer_sha256"] = transfer_hash(package)
        checked = validate_transfer_package(package)
        self.assertEqual(checked["package_id"], str(UUID(package["package_id"])))
        self.assertTrue(verify_transfer_hash(checked))

    def test_transfer_accounting_basis_is_canonicalized(self):
        package = build_transfer(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis=" ACCRUAL ",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=0,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17")
        self.assertEqual(package["accounting_basis"], "accrual")

    def test_transfer_freshness_rejects_generation_or_book_changes(self):
        package = build_transfer(
            package_id=str(uuid4()), company_id=str(uuid4()), tax_year=2026,
            currency="USD", accounting_basis="cash",
            period=(date(2026, 1, 1), date(2026, 12, 31)), company_generation=4,
            book_payload=b"native", generated_at="2026-12-07T12:00:00+00:00",
            aera_version="0.1", engine_version="5.17")
        self.assertEqual(validate_transfer_freshness(
            package, company_generation=4, book_payload=b"native"), package)
        with self.assertRaises(TransferError):
            validate_transfer_freshness(package, company_generation=5, book_payload=b"native")
        with self.assertRaises(TransferError):
            validate_transfer_freshness(package, company_generation=4, book_payload=b"changed")


if __name__ == "__main__":
    unittest.main()
