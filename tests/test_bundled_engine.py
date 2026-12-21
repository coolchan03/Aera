"""Controlled tests for bundled-engine discovery and the frozen worker path. No real GnuCash needed."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from aera.engine import GnuCashEngine, _worker_script, bundled_engine
from aera.ui import services


def fake_engine(root):
    """Create a synthetic engine layout: python, site-packages marker and GnuCash package marker."""
    root = Path(root) / "engine"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "python.exe").write_bytes(b"")
    site = root / "lib" / "python3.14" / "site-packages"
    (site / "gnucash").mkdir(parents=True)
    (site / "gnucash" / "__init__.py").write_text("", encoding="utf-8")
    return root


class BundledEngineTests(unittest.TestCase):
    def test_bundled_engine_requires_interpreter(self):
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "Aera.exe"
            exe.write_bytes(b"")
            self.assertIsNone(bundled_engine(exe))
            (Path(folder) / "engine").mkdir()
            self.assertIsNone(bundled_engine(exe))

    def test_bundled_engine_finds_sibling_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            root = fake_engine(folder)
            exe = Path(folder) / "Aera.exe"
            self.assertEqual(bundled_engine(exe), root.resolve())

    def test_source_checkout_has_no_bundled_engine(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            self.assertIsNone(bundled_engine())

    def test_frozen_app_uses_bundled_engine_without_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = fake_engine(folder)
            exe = Path(folder) / "Aera.exe"
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe)):
                engine = services.engine_from_environment(Path(folder) / "stage")
            self.assertIsInstance(engine, GnuCashEngine)
            self.assertEqual(engine.python_executable, (root / "bin" / "python.exe").resolve())
            self.assertEqual(engine.build_dir, str(root.resolve()))
            self.assertEqual(engine.module_paths, (str((root / "lib" / "python3.14" / "site-packages").resolve()),))
            self.assertEqual(engine.dll_paths, (str((root / "bin").resolve()),))
            self.assertEqual(engine.stage_root, (Path(folder) / "stage").absolute())

    def test_explicit_python_environment_wins_over_bundled_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            fake_engine(folder)
            exe = Path(folder) / "Aera.exe"
            chosen = Path(folder) / "chosen" / "python.exe"
            env = {"AERA_GNUCASH_PYTHON": str(chosen)}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe)):
                engine = services.engine_from_environment(Path(folder) / "stage")
            self.assertIsInstance(engine, GnuCashEngine)
            self.assertEqual(engine.python_executable, chosen.absolute().resolve())
            self.assertIsNone(engine.build_dir)

    def test_explicit_build_dir_argument_sets_uninstalled_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = fake_engine(folder)
            engine = GnuCashEngine(root / "bin" / "python.exe", Path(folder) / "stage",
                                   module_paths=(), dll_paths=(), build_dir=root)
            with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(Path, "mkdir"):
                child = engine._environment(engine.stage_root)
            self.assertEqual(child["GNC_UNINSTALLED"], "1")
            self.assertEqual(child["GNC_BUILDDIR"], str(root.absolute()))


class FrozenWorkerPathTests(unittest.TestCase):
    def test_source_run_uses_sibling_worker(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            worker = _worker_script()
        self.assertEqual(worker, Path(__file__).parents[1].joinpath("src", "aera", "_gnucash_worker.py").resolve())
        self.assertTrue(worker.is_file())

    def test_frozen_run_uses_packaged_worker_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            meipass = Path(folder) / "_internal"
            packaged = meipass / "aera-worker" / "aera" / "_gnucash_worker.py"
            packaged.parent.mkdir(parents=True)
            packaged.write_text("# synthetic worker placeholder\n", encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "_MEIPASS", str(meipass), create=True):
                self.assertEqual(_worker_script(), packaged.resolve())

    def test_frozen_run_without_worker_copy_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "_MEIPASS", str(Path(folder) / "_internal"), create=True):
                self.assertFalse(_worker_script().is_file())


if __name__ == "__main__":
    unittest.main()
