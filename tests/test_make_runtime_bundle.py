import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from aera.bundled_runtime import MANIFEST_NAME, find_runtime

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_runtime_bundle.py"


def load_script():
    spec = importlib.util.spec_from_file_location("make_runtime_bundle", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assembled(parent):
    """An assembled runtime folder without runtime.json."""
    root = Path(parent) / "gnucash-runtime"
    (root / "python").mkdir(parents=True)
    (root / "python" / "python.exe").write_text("synthetic python", encoding="utf-8")
    (root / "modules" / "gnucash").mkdir(parents=True)
    (root / "bin").mkdir(parents=True)
    return root


class MakeRuntimeBundleTests(unittest.TestCase):
    def setUp(self):
        self.script = load_script()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def run_script(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.script.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_writes_manifest_that_bundled_runtime_accepts(self):
        root = assembled(self.base)
        code, out, err = self.run_script(["--runtime-dir", str(root), "--python", "python/python.exe",
                                          "--module-path", "modules/gnucash", "--dll-path", "bin"])
        self.assertEqual(code, 0, err)
        manifest = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest, {"version": "5.17", "python": "python/python.exe",
                                    "module_paths": ["modules/gnucash"], "dll_paths": ["bin"]})
        bundle = find_runtime(env={"AERA_GNUCASH_BUNDLED_DIR": str(root)})
        self.assertEqual(bundle.python, (root / "python" / "python.exe").resolve())
        self.assertIn("GnuCash 5.17", out)

    def test_build_dir_and_repeated_paths(self):
        root = assembled(self.base)
        (root / "extra").mkdir()
        (root / "build").mkdir()
        code, _out, err = self.run_script([
            "--runtime-dir", str(root), "--python", "python/python.exe",
            "--module-path", "modules/gnucash", "--module-path", "extra",
            "--dll-path", "bin", "--build-dir", "build"])
        self.assertEqual(code, 0, err)
        manifest = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["module_paths"], ["modules/gnucash", "extra"])
        self.assertEqual(manifest["build_dir"], "build")

    def test_refuses_to_replace_existing_manifest_without_force(self):
        root = assembled(self.base)
        (root / MANIFEST_NAME).write_text("keep me", encoding="utf-8")
        code, _out, err = self.run_script(["--runtime-dir", str(root), "--python", "python/python.exe"])
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertEqual((root / MANIFEST_NAME).read_text(encoding="utf-8"), "keep me")
        code, _out, err = self.run_script(["--runtime-dir", str(root), "--python", "python/python.exe", "--force"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))["version"], "5.17")

    def test_refuses_missing_runtime_folder_and_bad_python(self):
        code, _out, err = self.run_script(["--runtime-dir", str(self.base / "missing"), "--python", "python.exe"])
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)
        root = assembled(self.base)
        code, _out, err = self.run_script(["--runtime-dir", str(root), "--python", "python/missing.exe"])
        self.assertEqual(code, 1)
        self.assertIn("not a file", err)
        self.assertFalse((root / MANIFEST_NAME).exists())
        code, _out, err = self.run_script(["--runtime-dir", str(root), "--python", "python"])
        self.assertEqual(code, 1)
        self.assertFalse((root / MANIFEST_NAME).exists())

    def test_refuses_absolute_escaping_and_missing_paths(self):
        root = assembled(self.base)
        outside = self.base / "outside"
        outside.mkdir()
        for argv, needle in (
            (["--python", str(root / "python" / "python.exe")], "relative path"),
            (["--python", "python/python.exe", "--module-path", "../outside"], "outside"),
            (["--python", "python/python.exe", "--dll-path", "bin/missing"], "does not exist"),
            (["--python", "python/python.exe", "--build-dir", "build/missing"], "does not exist"),
        ):
            code, _out, err = self.run_script(["--runtime-dir", str(root), *argv])
            self.assertEqual(code, 1, argv)
            self.assertIn(needle, err)
            self.assertFalse((root / MANIFEST_NAME).exists(), argv)


if __name__ == "__main__":
    unittest.main()
