"""Synthetic checks for the native build child-environment boundary.

No test reads or prints the host environment, starts native tools, or writes
files. The only credential-shaped values are fixed, synthetic sentinels.
Run with the existing Windows Python and -B.
"""
import os
from pathlib import Path
import runpy
import unittest

namespace = runpy.run_path(str(Path(__file__).with_name("gnucash-build-runner.py")))
build_environment = namespace["build_environment"]
runtime_directories = namespace["RUNTIME_DIRECTORIES"]


@unittest.skipUnless(os.name == "nt", "The baseline runner targets native Windows")
class BuildEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(r"D:\AI Projects\Aera")
        self.msys = self.root / ".runtime/toolchains/msys64"
        self.runtime = self.root / "build/gnucash-runtime-user"

    def test_only_windows_identity_is_inherited(self):
        parent = {
            "SystemRoot": r"C:\Windows",
            "WINDIR": r"C:\ignored-windir",
            "CONTROL_PLANE_API_KEY": "synthetic-control-plane-sentinel",
            "UNRELATED_SERVICE_TOKEN": "synthetic-service-sentinel",
            "PATH": r"C:\untrusted-bin",
            "HOME": r"C:\untrusted-home",
            "BASH_ENV": r"C:\untrusted-shell-startup",
            "PYTHONPATH": r"C:\untrusted-python",
            "PYTHONHOME": r"C:\untrusted-python-home",
            "GUILE_LOAD_PATH": r"C:\untrusted-guile",
            "GNC_UNINSTALLED": "1",
            "GNC_BUILDDIR": r"C:\untrusted-build",
            "GNC_AUTO_SCRUB_LOTS": "0",
            "CC": r"C:\untrusted-compiler.exe",
            "GSETTINGS_BACKEND": "registry",
        }
        original = dict(parent)
        child = build_environment(self.msys, self.runtime, parent)
        forbidden = set(parent) - {"SystemRoot", "WINDIR", "PATH", "GSETTINGS_BACKEND"}
        self.assertTrue(all(child.get(key) != parent[key] for key in forbidden),
                        "A host-only value reached the child unchanged")
        self.assertTrue(parent == original, "Parent environment was changed")
        self.assertTrue(child["SYSTEMROOT"] == r"C:\Windows", "Windows identity differs")
        self.assertTrue(child["WINDIR"] == r"C:\Windows", "Windows identities are inconsistent")
        self.assertTrue(all("synthetic-" not in value for value in child.values()),
                        "A synthetic credential reached the child")

    def test_path_is_constructed_without_ambient_entries(self):
        child = build_environment(self.msys, self.runtime, {
            "SYSTEMROOT": r"C:\Windows", "PATH": r"C:\untrusted-bin",
            "COMSPEC": r"C:\untrusted-cmd.exe", "GNC_SHELL": r"C:\untrusted-shell.exe",
        })
        expected = [str(self.msys / "ucrt64/bin"), str(self.msys / "usr/bin"),
                    r"C:\Windows\System32", r"C:\Windows"]
        self.assertTrue(child["PATH"].split(os.pathsep) == expected, "Child PATH is not exact")
        self.assertTrue(child["COMSPEC"] == r"C:\Windows\System32\cmd.exe", "COMSPEC differs")
        self.assertTrue(child["PATHEXT"] == ".COM;.EXE;.BAT;.CMD", "PATHEXT differs")
        self.assertTrue(child["GNC_SHELL"] == str(self.msys / "usr/bin/bash.exe"),
                        "Build shell is outside the explicit toolchain")

    def test_all_writable_runtime_paths_are_explicitly_on_the_workspace(self):
        child = build_environment(self.msys, self.runtime, {"windir": r"C:\Windows"})
        for key, suffix in runtime_directories.items():
            self.assertTrue(child[key] == str(self.runtime / suffix),
                            "A runtime directory differs from the explicit P path")
        self.assertTrue(child["HOMEDRIVE"] == "D:", "Profile drive differs")
        self.assertTrue(child["HOMEPATH"] == str(self.runtime / "profile")[2:],
                        "Profile path differs")
        self.assertTrue(child["HOME"] == "/d/AI Projects/Aera/build/gnucash-runtime-user/profile",
                        "MSYS home is outside the isolated runtime")
        self.assertTrue(child["PYTHONDONTWRITEBYTECODE"] == "1", "Bytecode writes enabled")
        self.assertTrue(child["PYTHONNOUSERSITE"] == "1", "User site packages enabled")
        self.assertTrue(child["PYTHONUTF8"] == "1", "UTF-8 mode differs")
        self.assertTrue(child["GUILE_AUTO_COMPILE"] == "0", "Guile cache writes enabled")
        self.assertTrue(child["GSETTINGS_BACKEND"] == "memory", "Persistent preferences enabled")

    def test_alias_removes_workspace_spaces_from_msys_paths(self):
        alias = Path("R:/")
        child = build_environment(self.msys, self.runtime,
                                  {"SYSTEMROOT": r"C:\Windows"}, alias, self.root)
        self.assertTrue(child["PATH"].split(os.pathsep)[:2] == [
            r"R:\.runtime\toolchains\msys64\ucrt64\bin",
            r"R:\.runtime\toolchains\msys64\usr\bin"], "Toolchain PATH retained spaces")
        self.assertTrue(child["TEMP"] == r"R:\build\gnucash-runtime-user\tmp",
                        "Temporary path bypasses the workspace alias")
        self.assertTrue(child["HOME"] == "/r/build/gnucash-runtime-user/profile",
                        "MSYS home bypasses the workspace alias")

    def test_missing_or_relative_windows_identity_fails_closed(self):
        for parent in ({}, {"SYSTEMROOT": "relative"}):
            with self.assertRaises(RuntimeError):
                build_environment(self.msys, self.runtime, parent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
