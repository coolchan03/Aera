import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aera.ui.services import EngineUnavailable, create_company, load_demo, open_company, engine_from_environment


class ServiceTests(unittest.TestCase):
    def test_demo_loads_labelled_and_reopens_without_reposting(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            first = load_demo(folder)
            self.assertTrue(first.demo)
            self.assertEqual(first.summary()["generation"], 2)
            again = load_demo(folder)
            self.assertEqual(again.summary()["generation"], 2)
            self.assertIn("DEMO", again.summary()["name"])

    def test_demo_file_lives_only_in_demo_folder(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            ws = load_demo(folder)
            self.assertEqual(ws.path, Path(folder) / "demo" / "DEMO-Synthetic-v2.aera")

    def test_demo_postings_are_readable_from_the_saved_file(self):
        from aera.postings import read_postings
        from aera.storage import CompanyStore
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            ws = load_demo(folder)
            postings = read_postings(CompanyStore(ws.path))
            self.assertEqual(len(postings), 2)
            self.assertEqual(postings[0]["posted_on"], "2026-03-01")

    def test_open_real_company_is_not_demo(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            demo = load_demo(folder)
            ws = open_company(demo.path)
            self.assertFalse(ws.demo)
            self.assertIsNone(ws.service)

    def test_create_without_engine_is_refused_not_faked(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            with self.assertRaises(EngineUnavailable):
                create_company(Path(folder) / "Real.aera", name="Real", engine=None)
            self.assertFalse((Path(folder) / "Real.aera").exists())

    def test_engine_is_only_built_when_configured(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            with mock.patch.dict("os.environ", {"AERA_GNUCASH_PYTHON": ""}):
                self.assertIsNone(engine_from_environment("/synthetic/stage"))
