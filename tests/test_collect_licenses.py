"""Third-party licence notices that ship beside the packaged app (LGPL requires them for PySide6)."""
import importlib.util
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("collect_licenses", ROOT / "scripts" / "collect_licenses.py")
collect_licenses = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect_licenses)

STATIC = ROOT / "packaging" / "licenses"


class CollectLicenseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)

    def collect(self, packages=collect_licenses.BUNDLED):
        collect_licenses.collect(self.out, STATIC, packages)
        return (self.out / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")

    def test_every_bundled_package_is_listed_with_version_and_licence_text(self):
        notices = self.collect()
        for name in collect_licenses.BUNDLED:
            self.assertIn(f"{name} ", notices)
        self.assertTrue(any((self.out / "openpyxl").iterdir()))
        self.assertTrue(any((self.out / "pypdf").iterdir()))

    def test_lgpl_and_gpl_texts_ship_because_the_pyside_wheels_carry_none(self):
        notices = self.collect()
        self.assertIn("LGPL-3.0.txt", notices)
        for name in ("LGPL-3.0.txt", "GPL-3.0.txt", "GPL-2.0.txt"):
            self.assertIn("GNU", (self.out / name).read_text(encoding="utf-8"))

    def test_engine_and_limits_are_stated(self):
        notices = self.collect()
        self.assertIn("GnuCash 5.17", notices)
        self.assertIn("not inventoried", notices)
        self.assertIn("No distribution licence has been chosen", notices)

    def test_python_licence_is_included(self):
        self.collect()
        self.assertTrue((self.out / "Python-LICENSE.txt").stat().st_size > 1000)

    def test_a_missing_package_fails_the_collection(self):
        with self.assertRaises(collect_licenses.LicenseError):
            self.collect(("aera-no-such-package",))

    def test_a_package_with_no_text_and_no_known_licence_fails(self):
        with self.assertRaises(collect_licenses.LicenseError):
            collect_licenses.collect(self.out, self.out / "empty", ("PySide6",))

    def test_a_commercial_licence_file_does_not_replace_the_lgpl_text(self):
        # The Windows Qt for Python wheels carry only the commercial licence reference.
        wheel = self.out / "wheel"
        wheel.mkdir()
        (wheel / "LicenseRef-Qt-Commercial.txt").write_text("commercial terms", encoding="utf-8")

        class Wheel:
            version = "0"
            metadata = {"License-Expression": "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only"}
            files = [Path("LicenseRef-Qt-Commercial.txt")]

            def locate_file(self, entry):
                return wheel / entry

        with mock.patch.object(collect_licenses, "distribution", return_value=Wheel()):
            notices = self.collect(("PySide6",))
            self.assertIn("LGPL-3.0.txt", notices)
            self.assertNotIn("Commercial", notices)
            with self.assertRaises(collect_licenses.LicenseError):
                collect_licenses.collect(self.out / "none", self.out / "empty", ("PySide6",))

    def test_the_windows_spec_packages_the_notices(self):
        text = (ROOT / "packaging" / "aera-windows.spec").read_text(encoding="utf-8")
        self.assertIn("collect_licenses", text)
        self.assertIn('"licenses"', text)
