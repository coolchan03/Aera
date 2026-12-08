import unittest
from dataclasses import replace
from aera.models import SplitInput
from aera.validation import ValidationError, validate_posting
from test_validation import book, command, CASH, SALES, COMPANY

class BoundaryTests(unittest.TestCase):
    def test_company_uuid_aliases_are_canonicalized(self):
        aliases = (COMPANY.upper(), COMPANY.replace("-", ""),
                   "{" + COMPANY + "}", "urn:uuid:" + COMPANY)
        for value in aliases:
            with self.subTest(value=value):
                result = validate_posting(command(company_id=value), book())
                self.assertEqual(result.company_id, COMPANY)

    def test_uuid_aliases_have_one_idempotency_identity(self):
        canonical = "abcdefab-cdef-4abc-8def-abcdefabcdef"
        forms = (canonical, canonical.upper(), canonical.replace("-", ""),
                 "{" + canonical + "}", "urn:uuid:" + canonical)
        results = [validate_posting(command(command_id=value), book()) for value in forms]
        self.assertEqual({r.command_id for r in results}, {canonical})
        self.assertEqual(len({r.request_hash for r in results}), 1)

    def test_split_account_uuid_aliases_are_canonicalized(self):
        alias = CASH.replace("-", "").upper()
        result = validate_posting(command(splits=(SplitInput(alias, "1"),
                                                  SplitInput(SALES, "-1"))), book())
        self.assertEqual(result.splits[0].account_id, CASH)

    def test_dates_obey_native_range(self):
        for value in ("0001-01-01", "1399-12-31"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_posting(command(posted_on=value), book())
        for value in ("1400-01-01", "9999-12-31"):
            self.assertEqual(validate_posting(command(posted_on=value), book()).posted_on.isoformat(), value)

    def test_text_must_roundtrip_through_native_utf8_xml(self):
        for bad in (chr(0xD800), chr(0), chr(1), chr(0xFFFE)):
            with self.subTest(field="description", code=ord(bad)), self.assertRaises(ValidationError):
                validate_posting(command(description="Receipt " + bad), book())
            with self.subTest(field="memo", code=ord(bad)), self.assertRaises(ValidationError):
                validate_posting(command(splits=(SplitInput(CASH, "1", bad),
                                                SplitInput(SALES, "-1"))), book())
        good = "Receipt " + chr(0x00E9) + " " + chr(0x1F33F)
        result = validate_posting(command(description=good), book())
        self.assertEqual(len(result.request_hash), 64)
        self.assertEqual(result.description, good)

    def test_malformed_native_catalogue_is_structured_error(self):
        for fields in ({"account_id": []}, {"account_type": []}, {"currency": []},
                       {"fraction": True}, {"company_id": None}, {"placeholder": "false"}):
            with self.subTest(fields=fields):
                with self.assertRaises(ValidationError) as caught:
                    validate_posting(command(), book(accounts=(
                        replace(book().accounts[0], **fields), book().accounts[1])))
                self.assertIn("book.accounts", {issue.code for issue in caught.exception.issues})

if __name__ == "__main__":
    unittest.main()
