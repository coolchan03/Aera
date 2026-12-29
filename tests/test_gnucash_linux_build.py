"""Pure checks for the locked headless Linux GnuCash 5.17 build definition."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "gnucash-linux-build.py"
LOCK = ROOT / "scripts" / "gnucash-linux-lock.json"

spec = importlib.util.spec_from_file_location("gnucash_linux_build", SCRIPT)
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class LockFileTests(unittest.TestCase):
    def setUp(self):
        self.lock = build.load_lock(LOCK)

    def test_committed_lock_is_valid_and_pins_the_source(self):
        self.assertEqual(build.validate_lock(self.lock), [])
        gnc = self.lock["gnucash"]
        self.assertEqual(gnc["version"], "5.17")
        self.assertEqual(gnc["commit"], "0e302675fff4bf6dccf62ba876c7d306b7152d0e")
        self.assertEqual(gnc["release_archive"]["sha256"],
                         "bb5a2196a6ac3a3947ad2213d3e60678a8823dd93acb9ca96b41e20168c56052")
        self.assertGreaterEqual(len(self.lock["conda_packages"]), 50)

    def test_every_package_and_native_library_has_a_digest_and_https_url(self):
        for item in self.lock["conda_packages"] + self.lock["native_libraries"]:
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$", item.get("name"))
            self.assertTrue(item["url"].startswith("https://"), item.get("name"))
            self.assertTrue(item["name"])

    def test_explicit_environment_carries_one_hashed_url_per_package(self):
        lines = build.explicit_environment(self.lock).splitlines()
        self.assertEqual(lines[0], "@EXPLICIT")
        self.assertEqual(len(lines) - 1, len(self.lock["conda_packages"]))
        for line, item in zip(lines[1:], self.lock["conda_packages"]):
            self.assertEqual(line, item["url"] + "#" + item["sha256"])

    def test_invalid_locks_are_refused(self):
        bad = json.loads(json.dumps(self.lock))
        bad["gnucash"]["commit"] = "main"
        self.assertTrue(any("commit" in error for error in build.validate_lock(bad)))
        bad = json.loads(json.dumps(self.lock))
        bad["conda_packages"].append(dict(bad["conda_packages"][0]))
        self.assertTrue(any("duplicate" in error for error in build.validate_lock(bad)))
        bad = json.loads(json.dumps(self.lock))
        bad["build"]["cmake_options"]["WITH_GNUCASH"] = "ON"
        self.assertTrue(any("WITH_GNUCASH" in error for error in build.validate_lock(bad)))
        bad = json.loads(json.dumps(self.lock))
        bad["conda_packages"][0]["sha256"] = "not-a-hash"
        self.assertTrue(any("sha256" in error for error in build.validate_lock(bad)))

    def test_cli_check_outputs_lock_summary(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = build.main(["--check"])
        self.assertEqual(code, 0)
        self.assertIn("LOCK OK", out.getvalue())


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.lock = build.load_lock(LOCK)
        self.lock["conda_packages"] = [
            {"name": "one", "version": "1.0", "build": "h1", "channel": "test",
             "url": "https://example.invalid/one-1.0-h1.conda", "sha256": "a" * 64},
            {"name": "two", "version": "2.0", "build": "h2", "channel": "test",
             "url": "https://example.invalid/two-2.0-h2.conda", "sha256": "b" * 64},
        ]

    def write_meta(self, folder, packages):
        meta = Path(folder) / "conda-meta"
        meta.mkdir(parents=True, exist_ok=True)
        for index, item in enumerate(packages):
            (meta / f"{item['name']}-{index}.json").write_text(json.dumps(item), encoding="utf-8")

    def test_matching_conda_meta_has_no_differences(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write_meta(folder, self.lock["conda_packages"])
            self.assertEqual(build.conda_inventory(folder)["one"]["version"], "1.0")
            self.assertEqual(build.compare_inventory(folder, self.lock), [])

    def test_missing_and_extra_packages_are_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            installed = [dict(item) for item in self.lock["conda_packages"][:1]]
            installed.append({"name": "extra", "version": "3", "build": "x", "channel": "test",
                              "url": "https://example.invalid/extra.conda", "sha256": "d" * 64})
            self.write_meta(folder, installed)
            problems = build.compare_inventory(folder, self.lock)
            self.assertTrue(any("missing package: two" in p for p in problems))
            self.assertTrue(any("extra package: extra" in p for p in problems))

    def test_changed_package_fields_are_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            installed = [dict(item) for item in self.lock["conda_packages"]]
            installed[0]["version"] = "1.1"
            installed[1]["sha256"] = "c" * 64
            self.write_meta(folder, installed)
            problems = build.compare_inventory(folder, self.lock)
            self.assertTrue(any(p.startswith("one: version differs") for p in problems))
            self.assertTrue(any(p.startswith("two: sha256 differs") for p in problems))

    def test_missing_conda_meta_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                build.conda_inventory(folder)

    def test_make_locales_creates_aliases_when_localedef_is_available(self):
        import shutil
        if not shutil.which("localedef"):
            self.skipTest("localedef is not installed")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "locales"
            build.make_locales(target, ["en_US.UTF-8"])
            self.assertTrue((target / "en_US.UTF-8").is_dir())
            self.assertTrue((target / "en_US").exists())


class HelperTests(unittest.TestCase):
    def test_source_commit_reads_the_pinned_submodule_without_global_config(self):
        source = ROOT / "third_party" / "gnucash"
        if not (source / "CMakeLists.txt").is_file():
            self.skipTest("GnuCash submodule is not initialized")
        lock = build.load_lock(LOCK)
        self.assertEqual(build.source_commit(source), lock["gnucash"]["commit"])

    def test_live_lock_verification_when_local_build_exists(self):
        env_dir = ROOT / ".runtime" / "gnc-env"
        if not env_dir.is_dir():
            self.skipTest("local GnuCash build environment is not present")
        done = subprocess.run([sys.executable, str(SCRIPT), "--verify"], cwd=ROOT,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("LOCK VERIFIED", done.stdout)


if __name__ == "__main__":
    unittest.main()
