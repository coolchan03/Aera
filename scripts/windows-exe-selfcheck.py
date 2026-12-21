#!/usr/bin/env python3
"""Build the bundled Windows exe and run its packaged native self-check.

Stages (each logged, with exit code and duration in stages.tsv):
  01-bundle-build    scripts/windows-bundle-verify.py: default tests, PyInstaller, engine copy, layout, engine probe
  02-exe-selfcheck   dist/Aera/Aera.exe --native-selfcheck with all AERA_GNUCASH_* variables removed

The exe self-check must create, post to, save and reopen a real synthetic company with the
bundled engine. scripts/windows-ci-evidence.py turns stages.tsv, logs and counts.json into
evidence/windows-exe-selfcheck.json.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback


def parse_pytest(log: Path) -> dict:
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    if not log.is_file():
        return counts
    for line in reversed(log.read_text(encoding="utf-8", errors="replace").splitlines()):
        if not re.search(r"\b(passed|failed|skipped|error|errors)\b", line) or not re.search(r"\bin\s+[\d.]+s\b", line):
            continue
        found = False
        for name, key in (("passed", "passed"), ("failed", "failed"), ("skipped", "skipped"),
                          ("error", "errors"), ("errors", "errors")):
            match = re.search(rf"(\d+) {name}\b", line)
            if match:
                counts[key] += int(match.group(1))
                found = True
        if found:
            counts["summary"] = line.strip()
            break
    return counts


class Runner:
    def __init__(self, logs: Path):
        self.logs = logs
        self.logs.mkdir(parents=True, exist_ok=True)
        self.stages_file = logs / "stages.tsv"
        if self.stages_file.exists():
            self.stages_file.unlink()
        self.selfcheck = {}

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
        code = 0 if code is None else int(code)
        with self.stages_file.open("a", encoding="utf-8") as stages:
            stages.write(f"{name}\t{code}\t{seconds}\n")
        print(f"stage {name} exit={code} seconds={seconds}")
        return code


def stage_bundle_build(runner: Runner, root: Path, engine: Path, dist: Path, workpath: Path, bundle_logs: Path):
    def action(log):
        command = [sys.executable, str(root / "scripts" / "windows-bundle-verify.py"),
                   "--engine", str(engine), "--dist", str(dist), "--workpath", str(workpath),
                   "--logs", str(bundle_logs)]
        # The build and its default tests must not depend on a host engine setting either.
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("AERA_GNUCASH_") and key not in ("AERA_RUN_NATIVE", "AERA_CONFIG_DIR")}
        return subprocess.run(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                              check=False).returncode
    return action


def stage_exe_selfcheck(runner: Runner, dist: Path, logs: Path, work: Path):
    def action(log):
        exe = dist / "Aera" / "Aera.exe"
        if not exe.is_file():
            print(f"exe not found: {exe}", file=log)
            return 1
        result_file = logs / "exe-result.json"
        if result_file.exists():
            result_file.unlink()
        work.mkdir(parents=True, exist_ok=True)
        config = work / "config"
        config.mkdir(parents=True, exist_ok=True)
        env = {}
        removed = []
        for key, value in os.environ.items():
            if key.startswith("AERA_GNUCASH_") or key in ("AERA_RUN_NATIVE", "AERA_CONFIG_DIR"):
                removed.append(key)
                continue
            env[key] = value
        env["AERA_CONFIG_DIR"] = str(config)
        print(f"removed environment variables: {sorted(removed)}", file=log)
        start = time.monotonic()
        try:
            completed = subprocess.run(
                [str(exe), "--native-selfcheck", str(result_file), str(work)],
                cwd=str(exe.parent), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace", timeout=600, check=False)
            output = completed.stdout or ""
            code = completed.returncode
        except subprocess.TimeoutExpired:
            output = "self-check timed out after 600 seconds\n"
            code = 124
        print(f"exe exit={code} seconds={round(time.monotonic() - start, 2)}", file=log)
        if output.strip():
            print(output, file=log)
        if not result_file.is_file():
            print("result JSON was not written", file=log)
            return 1
        record = json.loads(result_file.read_text(encoding="utf-8"))
        print(json.dumps(record, indent=2), file=log)
        checks = record.get("checks", [])
        company = Path(record.get("company_path", ""))
        company_bytes = company.stat().st_size if company.is_file() else 0
        ok = (code == 0 and record.get("result") == "passed" and bool(checks)
              and all(item.get("ok") for item in checks)
              and record.get("checks_passed") == len(checks) and company_bytes > 0)
        if company_bytes <= 0:
            print(f"company file missing or empty: {company}", file=log)
        runner.selfcheck = {
            "exit_code": code,
            "result": record.get("result"),
            "checks_passed": record.get("checks_passed", 0),
            "checks_total": record.get("checks_total", 0),
            "check_names": [item.get("name") for item in checks],
            "company_path": str(company),
            "company_bytes": company_bytes,
            "removed_environment": sorted(removed),
        }
        return 0 if ok else 1
    return action


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=Path("build/gnucash-engine"))
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--workpath", type=Path, default=Path("build"))
    parser.add_argument("--logs", type=Path, default=Path("build/selfcheck-logs"))
    parser.add_argument("--work", type=Path, default=Path("build/selfcheck-work"))
    args = parser.parse_args()

    root = Path.cwd()
    logs = (root / args.logs).resolve()
    engine = (root / args.engine).resolve()
    dist = (root / args.dist).resolve()
    workpath = (root / args.workpath).resolve()
    bundle_logs = workpath / "bundle-logs"
    work = (root / args.work).resolve()

    runner = Runner(logs)
    stages = [
        ("01-bundle-build", stage_bundle_build(runner, root, engine, dist, workpath, bundle_logs)),
        ("02-exe-selfcheck", stage_exe_selfcheck(runner, dist, logs, work)),
    ]
    result = 0
    for name, action in stages:
        result = runner.run_stage(name, action)
        if result != 0:
            break

    done = []
    if runner.stages_file.is_file():
        done = [line.split("\t") for line in runner.stages_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    counts = {
        "stages_passed": sum(1 for row in done if int(row[1]) == 0),
        "stages_total": len(stages),
        "bundle_pytest": parse_pytest(bundle_logs / "01-default-tests.log"),
        "selfcheck_checks_passed": runner.selfcheck.get("checks_passed", 0),
        "selfcheck_checks_total": runner.selfcheck.get("checks_total", 0),
        "selfcheck": runner.selfcheck,
    }
    (logs / "counts.json").write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
    (logs / "selfcheck-summary.json").write_text(json.dumps(runner.selfcheck, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"exit_code": result, "counts": counts}))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
