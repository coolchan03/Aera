import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from aera import bundled_runtime
from aera.bundled_runtime import (BundledRuntimeError, ENV_OVERRIDE, MANIFEST_NAME, RUNTIME_FOLDER,
                                  describe, environment_for, find_runtime)


def make_runtime(parent, *, name=RUNTIME_FOLDER, version="5.17", python="python/python.exe",
                 module_paths=("modules/gnucash",), dll_paths=("bin",), build_dir="",
                 extra=None, write_manifest=True, make_python=True, make_dirs=True):
    """Build a synthetic runtime folder under parent and return its path."""
    folder = Path(parent) / name
    (folder / "python").mkdir(parents=True, exist_ok=True)
    if make_python and isinstance(python, str) and not Path(python).is_absolute():
        (folder / python).parent.mkdir(parents=True, exist_ok=True)
        (folder / python).write_text("synthetic python", encoding="utf-8")
    if make_dirs:
        for item in (*module_paths, *dll_paths, *([build_dir] if build_dir else [])):
            if isinstance(item, str) and item and not Path(item).is_absolute() and ".." not in item:
                (folder / item).mkdir(parents=True, exist_ok=True)
    if write_manifest:
        manifest = {"version": version, "python": python, "module_paths": list(module_paths),
                    "dll_paths": list(dll_paths)}
        if build_dir:
            manifest["build_dir"] = build_dir
        if extra:
            manifest.update(extra)
        (folder / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    return folder


class FindRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.empty_env = {}

    def test_none_when_no_folder_exists(self):
        self.assertIsNone(find_runtime(env=self.empty_env, executable=self.base / "app" / "Aera.exe",
                                       frozen=False, project_root=self.base / "project"))

    def test_env_override_wins_over_exe_folder(self):
        env_folder = make_runtime(self.base / "env", name="custom-runtime")
        exe_folder = Path(self.base / "app") / RUNTIME_FOLDER
        exe_folder.mkdir(parents=True)
        bundle = find_runtime(env={ENV_OVERRIDE: str(env_folder)}, executable=self.base / "app" / "Aera.exe",
                              frozen=False, project_root=self.base / "project")
        self.assertEqual(bundle.folder, env_folder.resolve())
        self.assertEqual(bundle.python, (env_folder / "python" / "python.exe").resolve())

    def test_env_override_missing_or_without_manifest_raises(self):
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(self.base / "missing")}, executable=self.base / "Aera",
                         project_root=self.base)
        empty = self.base / "empty-runtime"
        empty.mkdir()
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(empty)}, executable=self.base / "Aera", project_root=self.base)

    def test_folder_next_to_executable_is_found(self):
        folder = make_runtime(self.base / "app")
        bundle = find_runtime(env=self.empty_env, executable=self.base / "app" / "Aera.exe", frozen=False,
                              project_root=self.base / "project")
        self.assertEqual(bundle.folder, folder.resolve())
        self.assertEqual(bundle.version, "5.17")

    def test_frozen_meipass_folder_is_used_when_exe_folder_has_none(self):
        folder = make_runtime(self.base / "meipass")
        bundle = find_runtime(env=self.empty_env, executable=self.base / "elsewhere" / "Aera.exe", frozen=True,
                              meipass=self.base / "meipass", project_root=self.base / "project")
        self.assertEqual(bundle.folder, folder.resolve())

    def test_exe_folder_wins_over_meipass(self):
        exe_folder = make_runtime(self.base / "app")
        make_runtime(self.base / "meipass")
        bundle = find_runtime(env=self.empty_env, executable=self.base / "app" / "Aera.exe", frozen=True,
                              meipass=self.base / "meipass", project_root=self.base / "project")
        self.assertEqual(bundle.folder, exe_folder.resolve())

    def test_project_runtime_fallback_in_development(self):
        project = self.base / "project"
        folder = make_runtime(project / ".runtime")
        bundle = find_runtime(env=self.empty_env, executable=self.base / "venv" / "python", frozen=False,
                              project_root=project)
        self.assertEqual(bundle.folder, folder.resolve())

    def test_empty_runtime_folder_next_to_exe_raises(self):
        folder = self.base / "app" / RUNTIME_FOLDER
        folder.mkdir(parents=True)
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env=self.empty_env, executable=self.base / "app" / "Aera.exe", project_root=self.base / "p")

    def test_bad_json_raises(self):
        folder = make_runtime(self.base / "app", write_manifest=False)
        (folder / MANIFEST_NAME).write_text("{not json", encoding="utf-8")
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder)})

    def test_manifest_must_be_an_object(self):
        folder = make_runtime(self.base / "app", write_manifest=False)
        (folder / MANIFEST_NAME).write_text("[]", encoding="utf-8")
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder)})

    def test_wrong_version_raises(self):
        folder = make_runtime(self.base / "app", version="5.16")
        with self.assertRaises(BundledRuntimeError) as caught:
            find_runtime(env={ENV_OVERRIDE: str(folder)})
        self.assertIn("5.17", str(caught.exception))

    def test_missing_python_file_raises(self):
        folder = make_runtime(self.base / "app", python="python/python.exe", make_python=False)
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder)})

    def test_absolute_paths_are_refused(self):
        for manifest in ({"version": "5.17", "python": "/usr/bin/python3", "module_paths": [], "dll_paths": []},
                         {"version": "5.17", "python": "python/python.exe", "module_paths": ["/tmp"], "dll_paths": []}):
            folder = make_runtime(self.base / f"abs-{len(list(self.base.iterdir()))}", write_manifest=False)
            (folder / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(BundledRuntimeError):
                find_runtime(env={ENV_OVERRIDE: str(folder)})

    def test_escaping_paths_are_refused(self):
        outside = self.base / "outside-python.exe"
        outside.write_text("x", encoding="utf-8")
        folder = make_runtime(self.base / "app", python="../outside-python.exe", make_python=False)
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder)})
        folder2 = make_runtime(self.base / "app2", write_manifest=False)
        (folder2 / MANIFEST_NAME).write_text(json.dumps(
            {"version": "5.17", "python": "python/python.exe", "module_paths": ["../app2/modules/gnucash"],
             "dll_paths": []}), encoding="utf-8")
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder2)})

    def test_missing_module_path_and_bad_list_types_raise(self):
        folder = make_runtime(self.base / "app", module_paths=("modules/missing",), make_dirs=False)
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder)})
        folder2 = make_runtime(self.base / "app2", write_manifest=False)
        (folder2 / MANIFEST_NAME).write_text(json.dumps(
            {"version": "5.17", "python": "python/python.exe", "module_paths": "not-a-list", "dll_paths": []}),
            encoding="utf-8")
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder2)})
        folder3 = make_runtime(self.base / "app3", write_manifest=False)
        (folder3 / MANIFEST_NAME).write_text(json.dumps(
            {"version": "5.17", "python": "python/python.exe", "module_paths": [1], "dll_paths": []}),
            encoding="utf-8")
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder3)})

    def test_unknown_keys_and_missing_python_entry_raise(self):
        folder = make_runtime(self.base / "app", extra={"extra_key": 1})
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder)})
        folder2 = make_runtime(self.base / "app2", write_manifest=False)
        (folder2 / MANIFEST_NAME).write_text(json.dumps({"version": "5.17"}), encoding="utf-8")
        with self.assertRaises(BundledRuntimeError):
            find_runtime(env={ENV_OVERRIDE: str(folder2)})

    def test_build_dir_is_resolved_when_present(self):
        folder = make_runtime(self.base / "app", build_dir="build")
        bundle = find_runtime(env={ENV_OVERRIDE: str(folder)})
        self.assertEqual(bundle.build_dir, (folder / "build").resolve())
        folder2 = make_runtime(self.base / "app2")
        self.assertIsNone(find_runtime(env={ENV_OVERRIDE: str(folder2)}).build_dir)

    def test_build_dir_dot_resolves_to_the_runtime_folder(self):
        folder = make_runtime(self.base / "app", build_dir=".")
        bundle = find_runtime(env={ENV_OVERRIDE: str(folder)})
        self.assertEqual(bundle.build_dir, folder.resolve())
        self.assertEqual(environment_for(bundle)["AERA_GNUCASH_BUILD_DIR"], str(folder.resolve()))

    def test_environment_for_and_describe(self):
        folder = make_runtime(self.base / "app", build_dir="build")
        bundle = find_runtime(env={ENV_OVERRIDE: str(folder)})
        env = environment_for(bundle)
        self.assertEqual(env["AERA_GNUCASH_PYTHON"], str((folder / "python" / "python.exe").resolve()))
        self.assertEqual(env["AERA_GNUCASH_MODULE_PATH"], str((folder / "modules" / "gnucash").resolve()))
        self.assertEqual(env["AERA_GNUCASH_DLL_PATH"], str((folder / "bin").resolve()))
        self.assertEqual(env["AERA_GNUCASH_BUILD_DIR"], str((folder / "build").resolve()))
        self.assertIn("5.17", describe(bundle))
        self.assertIn(str(folder.resolve()), describe(bundle))
        plain = find_runtime(env={ENV_OVERRIDE: str(make_runtime(self.base / "plain"))})
        self.assertNotIn("AERA_GNUCASH_BUILD_DIR", environment_for(plain))

    def test_multiple_module_paths_are_joined_with_pathsep(self):
        folder = make_runtime(self.base / "app", module_paths=("modules/one", "modules/two"))
        bundle = find_runtime(env={ENV_OVERRIDE: str(folder)})
        env = environment_for(bundle)
        self.assertEqual(len(bundle.module_paths), 2)
        self.assertEqual(env["AERA_GNUCASH_MODULE_PATH"],
                         os.pathsep.join(str(p) for p in bundle.module_paths))


class ServicesRuntimeTests(unittest.TestCase):
    def test_explicit_python_env_wins_over_broken_bundled_folder(self):
        from aera.ui.services import engine_from_environment
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict("os.environ", {"AERA_GNUCASH_PYTHON": "/synthetic/python",
                                                ENV_OVERRIDE: str(Path(folder) / "missing")}):
                engine = engine_from_environment(Path(folder) / "stage")
        self.assertIsNotNone(engine)
        self.assertEqual(engine.python_executable, Path("/synthetic/python").absolute())

    def test_bundled_folder_builds_engine_with_its_paths(self):
        from aera.ui.services import engine_from_environment
        with tempfile.TemporaryDirectory() as folder:
            runtime = make_runtime(folder, build_dir="build")
            with mock.patch.dict("os.environ", {"AERA_GNUCASH_PYTHON": "", ENV_OVERRIDE: str(runtime)}):
                engine = engine_from_environment(Path(folder) / "stage")
            self.assertEqual(engine.python_executable, (runtime / "python" / "python.exe").resolve())
            self.assertEqual(engine.module_paths, (str((runtime / "modules" / "gnucash").resolve()),))
            self.assertEqual(engine.dll_paths, (str((runtime / "bin").resolve()),))
            self.assertEqual(engine.build_dir, str((runtime / "build").resolve()))

    def test_broken_bundled_folder_raises_with_reason(self):
        from aera.ui.services import engine_from_environment
        with tempfile.TemporaryDirectory() as folder:
            runtime = make_runtime(folder, version="4.0")
            with mock.patch.dict("os.environ", {"AERA_GNUCASH_PYTHON": "", ENV_OVERRIDE: str(runtime)}):
                with self.assertRaises(BundledRuntimeError):
                    engine_from_environment(Path(folder) / "stage")

    def test_no_bundled_or_env_returns_none(self):
        from aera.ui.services import engine_from_environment
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict("os.environ", {"AERA_GNUCASH_PYTHON": ""}), \
                    mock.patch.object(bundled_runtime, "find_runtime", return_value=None):
                self.assertIsNone(engine_from_environment(Path(folder) / "stage"))


if __name__ == "__main__":
    unittest.main()
