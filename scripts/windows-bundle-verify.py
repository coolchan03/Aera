#!/usr/bin/env python3
"""Build the Windows onedir exe with the bundled GnuCash engine and verify it.

Stages (each logged, with exit code and duration in stages.tsv):
  01-default-tests     pytest -q on Windows with PYTHONPATH=src
  02-pyinstaller       PyInstaller onedir build from packaging/aera-windows.spec
  03-bundle-engine     copy the downloaded engine next to the exe at dist/Aera/engine
  04-verify-layout     check the exe, engine layout and packaged worker sources exist
  05-probe-bundled     run the bundled engine interpreter with the packaged worker code

Run from the repository root on Windows. Full logs are uploaded by the workflow;
scripts/windows-ci-evidence.py turns stages.tsv and the logs into the evidence JSON.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

PROBE = r"""
import os
from pathlib import Path
import sys

engine = Path(sys.executable).resolve().parents[1]
worker_root = Path(sys.argv[1]).resolve()
book = Path(sys.argv[2])
sys.path.insert(0, str(worker_root))

from unittest import mock
import aera.engine as worker_engine

meipass = worker_root.parent
with mock.patch.object(sys, "frozen", True, create=True), \
        mock.patch.object(sys, "_MEIPASS", str(meipass), create=True):
    worker = worker_engine._worker_script()
expected = (worker_root / "aera" / "_gnucash_worker.py").resolve()
assert worker == expected, worker
assert worker.is_file(), worker

import aera._gnucash_worker as native
request = {
    "expected_version": "5.17",
    "expected_revision": "0e302675fff4bf6dccf62ba876c7d306b7152d0e",
    "dll_paths": [str(engine / "bin")],
}
gnc, info, handles = native.runtime(request)
print("worker", worker)
print("gnucash", gnc.__file__)
print("version", info["version"], "revision", info["revision"], "build_id", info["build_id"])
assert info["version"] == "5.17", info
assert Path(gnc.__file__).resolve().is_relative_to((engine / "lib").resolve()), gnc.__file__

from gnucash import Session, SessionOpenMode
if book.exists():
    book.unlink()
uri = "xml:///" + book.as_posix().lstrip("/")
session = Session(uri, SessionOpenMode.SESSION_NEW_STORE)
assert session.book.get_root_account() is not None
session.save()
session.end()
assert book.is_file() and book.stat().st_size > 0
reopened = Session(uri, SessionOpenMode.SESSION_NORMAL_OPEN)
assert reopened.book.get_root_account() is not None
reopened.end()
print("BUNDLED_ENGINE_AND_PACKAGED_WORKER_OK", book.stat().st_size)
"""


def tail(path: Path, lines: int = 120) -> list[str]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return text[-lines:]


def parse_pytest(log: Path) -> dict:
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    if not log.is_file():
        return counts
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in reversed(lines):
        if not re.search(r"\b(passed|failed|skipped|error|errors)\b", line):
            continue
        found = False
        for name in ("passed", "failed", "skipped", "error", "errors"):
            match = re.search(rf"(\d+) {name}\b", line)
            if match:
                key = "errors" if name.startswith("error") else name
                counts[key] = int(match.group(1))
                found = True
        if found:
            counts["summary"] = line.strip()
            break
    return counts


class Runner:
    def __init__(self, root: Path, logs: Path):
        self.root = root
        self.logs = logs
        self.logs.mkdir(parents=True, exist_ok=True)
        self.stages_file = logs / "stages.tsv"
        if self.stages_file.exists():
            self.stages_file.unlink()
        self.counts = {}

    def run_stage(self, name: str, action) -> int:
        log_path = self.logs / f"{name}.log"
        start = time.monotonic()
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            log.write(f"== stage {name}\n")
            log.flush()
            try:
                code = action(log)
            except Exception:
                traceback.print_exc(file=log)
                code = 1
            finally:
                log.flush()
        seconds = int(round(time.monotonic() - start))
        if code is None:
            code = 0
        with self.stages_file.open("a", encoding="utf-8") as stages:
            stages.write(f"{name}\t{int(code)}\t{seconds}\n")
        print(f"stage {name} exit={code} seconds={seconds}")
        return int(code)


def stage_default_tests(runner: Runner):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(runner.root / "src")
    env.setdefault("QT_QPA_PLATFORM", "offscreen")

    def action(log):
        return subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=runner.root,
                              env=env, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    return action


def stage_pyinstaller(runner: Runner):
    def action(log):
        return subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm",
                               "--distpath", "dist", "--workpath", "build",
                               "packaging/aera-windows.spec"],
                              cwd=runner.root, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    return action


def stage_bundle_engine(runner: Runner, engine: Path, dist: Path):
    def action(log):
        target = dist / "Aera" / "engine"
        if not (dist / "Aera" / "Aera.exe").is_file():
            print("dist/Aera/Aera.exe is missing; PyInstaller did not produce the exe.", file=log)
            return 1
        if not (engine / "bin" / "python.exe").is_file():
            print(f"{engine} is not an engine directory.", file=log)
            return 1
        shutil.copytree(engine, target, dirs_exist_ok=True)
        files = [p for p in target.rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        print(f"copied engine {engine} -> {target}: {len(files)} files, {size} bytes", file=log)
        return 0
    return action


def stage_verify_layout(runner: Runner, dist: Path):
    def action(log):
        bundle = dist / "Aera"
        missing = []
        required = [bundle / "Aera.exe", bundle / "engine" / "bin" / "python.exe"]
        internal = bundle / "_internal"
        if not internal.is_dir():
            internal = bundle
        worker_aera = internal / "aera-worker" / "aera"
        for source in sorted((runner.root / "src" / "aera").glob("*.py")):
            required.append(worker_aera / source.name)
        for item in required:
            present = item.is_file()
            print(f"{'OK' if present else 'MISSING'} {item}", file=log)
            if not present:
                missing.append(str(item))
        sites = sorted((bundle / "engine" / "lib").glob("python*/site-packages/gnucash"))
        print(f"gnucash package directories: {[str(p) for p in sites]}", file=log)
        if not sites:
            missing.append("engine/lib/python*/site-packages/gnucash")
        else:
            for name in ("__init__.py", "_gnucash_core_c.pyd", "_sw_core_utils.pyd", "_sw_app_utils.pyd"):
                item = sites[0] / name
                present = item.is_file()
                print(f"{'OK' if present else 'MISSING'} {item}", file=log)
                if not present:
                    missing.append(str(item))
        guile = bundle / "engine" / "share" / "guile" / "site" / "3.0" / "gnucash" / "engine.scm"
        print(f"{'OK' if guile.is_file() else 'MISSING'} {guile}", file=log)
        if not guile.is_file():
            missing.append(str(guile))
        if missing:
            print(f"layout check failed: {len(missing)} missing item(s)", file=log)
            return 1
        print("layout check passed", file=log)
        return 0
    return action


def stage_probe_bundled(runner: Runner, dist: Path, workpath: Path):
    def action(log):
        bundle = dist / "Aera"
        engine = bundle / "engine"
        internal = bundle / "_internal"
        if not internal.is_dir():
            internal = bundle
        worker_parent = internal / "aera-worker"
        sites = sorted((engine / "lib").glob("python*/site-packages"))
        if not sites or not (worker_parent / "aera" / "_gnucash_worker.py").is_file():
            print("bundle layout incomplete; cannot probe", file=log)
            return 1
        probe_dir = workpath / "bundle-probe"
        for name in ("data", "config", "cache"):
            (probe_dir / name).mkdir(parents=True, exist_ok=True)
        env = {key: value for key, value in os.environ.items()
               if key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}
        native_path = [str(engine / "bin")]
        windows_root = env.get("SYSTEMROOT") or env.get("WINDIR")
        if windows_root:
            native_path.extend((str(Path(windows_root) / "System32"), windows_root))
        env["PATH"] = os.pathsep.join(native_path)
        env["PYTHONPATH"] = os.pathsep.join(str(p) for p in sites)
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["GSETTINGS_BACKEND"] = "memory"
        env["GUILE_AUTO_COMPILE"] = "0"
        env["GNC_UNINSTALLED"] = "1"
        env["GNC_BUILDDIR"] = str(engine)
        env["GNC_DATA_HOME"] = str(probe_dir / "data")
        env["GNC_CONFIG_HOME"] = str(probe_dir / "config")
        env["XDG_DATA_HOME"] = str(probe_dir / "data")
        env["XDG_CONFIG_HOME"] = str(probe_dir / "config")
        env["XDG_CACHE_HOME"] = str(probe_dir / "cache")
        book = probe_dir / "probe-book.gnucash"
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as script_log:
            completed = subprocess.run(
                [str(engine / "bin" / "python.exe"), "-B", "-", str(worker_parent), str(book)],
                input=PROBE, cwd=probe_dir, env=env, text=True,
                stdout=script_log, stderr=subprocess.STDOUT, check=False,
            )
            script_log.seek(0)
            log.write(script_log.read())
        return completed.returncode
    return action


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=Path("build/gnucash-engine"))
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--workpath", type=Path, default=Path("build"))
    parser.add_argument("--logs", type=Path, default=Path("build/bundle-logs"))
    args = parser.parse_args()

    root = Path.cwd()
    runner = Runner(root, (root / args.logs).resolve())
    engine = (root / args.engine).resolve()
    dist = (root / args.dist).resolve()
    workpath = (root / args.workpath).resolve()

    stages = [
        ("01-default-tests", stage_default_tests(runner)),
        ("02-pyinstaller", stage_pyinstaller(runner)),
        ("03-bundle-engine", stage_bundle_engine(runner, engine, dist)),
        ("04-verify-layout", stage_verify_layout(runner, dist)),
        ("05-probe-bundled", stage_probe_bundled(runner, dist, workpath)),
    ]
    result = 0
    for name, action in stages:
        result = runner.run_stage(name, action)
        if result != 0:
            break

    stages_file = runner.stages_file
    done = []
    if stages_file.is_file():
        done = [line.split("\t") for line in stages_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    counts = {
        "stages_passed": sum(1 for row in done if int(row[1]) == 0),
        "stages_total": len(stages),
        "pytest": parse_pytest(runner.logs / "01-default-tests.log"),
    }
    (runner.logs / "counts.json").write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"exit_code": result, "counts": counts}))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
