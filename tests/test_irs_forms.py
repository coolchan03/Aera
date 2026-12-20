import logging
import shutil
import tempfile
import unittest
from pathlib import Path

from aera import irs_forms

CACHE = Path("/tmp/irs")
HAVE_FORMS = (CACHE / "f941.pdf").is_file() and (CACHE / "fw9.pdf").is_file()


def _page_keys(path, suffix):
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    return [name for name in PdfReader(str(path)).get_fields() if name.endswith(suffix)]


@unittest.skipUnless(HAVE_FORMS, "official IRS PDFs not present in /tmp/irs")
class IrsFormsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        for name in ("f941.pdf", "fw9.pdf"):
            shutil.copy(CACHE / name, self.cache / name)
        self.folder = self.cache

    def test_fill_repeated_short_names_on_different_pages(self):
        source = self.cache / "f941.pdf"
        page1 = _page_keys(source, "Page1[0].Header[0].EntityArea[0].f1_1[0]")[0]
        page2 = _page_keys(source, "Page2[0].EIN_Number[0].f1_1[0]")[0]
        self.assertNotEqual(page1, page2)
        self.assertEqual(page1.split(".")[-1], page2.split(".")[-1])
        output = self.root / "out" / "941.pdf"
        target = irs_forms.fill_form("941", {page1: "Alpha LLC", page2: "Beta LLC"}, output,
                                     folder=self.folder)
        self.assertEqual(target, output)
        self.assertTrue(output.read_bytes().startswith(b"%PDF"))
        from pypdf import PdfReader
        fields = PdfReader(str(output)).get_fields()
        self.assertTrue(str(fields[page1]["/V"]).endswith("Alpha LLC"))
        self.assertTrue(str(fields[page2]["/V"]).endswith("Beta LLC"))
        self.assertEqual(list(output.parent.glob("*.pdf")), [output])

    def test_unknown_field_refused_without_output(self):
        output = self.root / "bad.pdf"
        with self.assertRaises(irs_forms.IrsFormError) as caught:
            irs_forms.fill_form("w9", {"nope": "x"}, output, folder=self.folder)
        self.assertIn("not on the supported", str(caught.exception))
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob("aera-form-*")), [])

    def test_bad_checkbox_value_refused(self):
        source = self.cache / "fw9.pdf"
        from pypdf import PdfReader
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        buttons = [name for name, field in PdfReader(str(source)).get_fields().items()
                   if field.get("/FT") == "/Btn"]
        self.assertTrue(buttons)
        output = self.root / "bad-check.pdf"
        with self.assertRaises(irs_forms.IrsFormError) as caught:
            irs_forms.fill_form("w9", {buttons[0]: "/9"}, output, folder=self.folder)
        self.assertIn("not allowed for checkbox", str(caught.exception))
        self.assertFalse(output.exists())

    def test_revision_mismatch_refused(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with (self.cache / "fw9.pdf").open("wb") as stream:
            writer.write(stream)
        with self.assertRaises(irs_forms.IrsFormError) as caught:
            irs_forms.check_form("w9", folder=self.folder)
        self.assertIn("not the supported Form W-9", str(caught.exception))

    def test_download_once_then_cache(self):
        empty = self.root / "empty"
        calls = []

        def fetch(url, target):
            calls.append(url)
            target.write_bytes((CACHE / "f941.pdf").read_bytes())

        first = irs_forms.form_path("941", folder=empty, fetch=fetch)
        second = irs_forms.form_path("941", folder=empty, fetch=fetch)
        self.assertEqual(first, second)
        self.assertTrue(first.is_file())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], "https://www.irs.gov/pub/irs-pdf/f941.pdf")

    def test_non_pdf_download_refused(self):
        empty = self.root / "empty2"

        def fetch(url, target):
            target.write_bytes(b"<html>not a pdf</html>")

        with self.assertRaises(irs_forms.IrsFormError) as caught:
            irs_forms.check_form("940", folder=empty, fetch=fetch)
        self.assertIn("is not a PDF", str(caught.exception))
        self.assertFalse((empty / "f940.pdf").exists())
        self.assertEqual(list(empty.glob("*.part")), [])

    def test_unknown_form_key_refused(self):
        with self.assertRaises(irs_forms.IrsFormError):
            irs_forms.form_path("1040", folder=self.folder)


if __name__ == "__main__":
    unittest.main()
