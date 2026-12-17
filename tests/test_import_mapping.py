import unittest

from aera.imports import parse_csv, apply_mapping, ImportFormatError, ColumnMapping


BANK = b"Posted On,Payee,Value\n2026-01-05,Synthetic deposit,125.25\n"


class MappingTests(unittest.TestCase):
    def test_saved_mapping_renames_bank_columns_to_aera_fields(self):
        mapping = ColumnMapping(name="Synthetic bank", fields={"date": "Posted On", "payee": "Payee", "amount": "Value"})
        out = apply_mapping(parse_csv(BANK), mapping)
        self.assertEqual(out[0].fields, {"date": "2026-01-05", "payee": "Synthetic deposit", "amount": "125.25"})
        self.assertEqual(out[0].source_row, 2)

    def test_mapping_to_missing_source_column_is_rejected(self):
        mapping = ColumnMapping(name="Bad", fields={"date": "Posted On", "amount": "Missing"})
        with self.assertRaises(ImportFormatError):
            apply_mapping(parse_csv(BANK), mapping)

    def test_mapping_round_trips_through_dict(self):
        mapping = ColumnMapping(name="Synthetic bank", fields={"date": "Posted On", "amount": "Value"})
        self.assertEqual(ColumnMapping.from_dict(mapping.to_dict()), mapping)


if __name__ == "__main__":
    unittest.main()
