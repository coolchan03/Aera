#!/usr/bin/env python3
"""Run one test command and record its result as evidence JSON.

Usage:
  python scripts/record-test-run.py --output evidence/run.json --workflow NAME \
      --log build/logs/pytest.log -- python -m pytest -q

The record holds the runner identity, the command, pytest counts parsed from the
summary line, the exit code and the tail of the output. The full log is written
to --log and uploaded by the workflow. The script exits with the command's code.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import sys
import time


def parse_pytest(text: str) -> dict:
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0,
              "subtests_passed": 0, "subtests_failed": 0}
    summary = ""
    for line in reversed(text.splitlines()):
        if not re.search(r"\b(passed|failed|skipped|error|errors|subtests?)\b", line):
            continue
        if not re.search(r"\bin\s+[\d.]+s\b", line):
            continue
        found = False
        for name, key in (("passed", "passed"), ("failed", "failed"), ("skipped", "skipped"),
                          ("error", "errors"), ("errors", "errors"),
                          ("subtests passed", "subtests_passed"), ("subtests failed", "subtests_failed")):
            match = re.search(rf"(\d+) {name}\b", line)
            if match:
                counts[key] += int(match.group(1))
                found = True
        if found:
            summary = line.strip()
            break
    counts["summary"] = summary
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--tail-lines", type=int, default=150)
    parser.add_argument("--timeout", type=int, default=0, help="seconds; 0 means no limit")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("a test command is required after --")

    args.log.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    timed_out = False
    with args.log.open("w", encoding="utf-8", errors="replace") as log:
        log.write("== command: " + " ".join(command) + "\n")
        log.flush()
        try:
            completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, errors="replace", check=False,
                                       timeout=args.timeout or None)
            output = completed.stdout or ""
            code = completed.returncode
        except subprocess.TimeoutExpired as error:
            output = (error.stdout or "") if isinstance(error.stdout, str) else ""
            code = 124
            timed_out = True
        except OSError as error:
            output = f"unable to start command: {error}\n"
            code = 127
        log.write(output)
        log.flush()
    seconds = round(time.monotonic() - start, 2)
    sys.stdout.write(output)
    sys.stdout.flush()

    counts = parse_pytest(output)
    passed = code == 0 and not timed_out
    record = {
        "workflow": args.workflow,
        "result": "passed" if passed else "failed",
        "exit_code": code,
        "timed_out": timed_out,
        "duration_seconds": seconds,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "runner": {
            "os": os.environ.get("RUNNER_OS", ""),
            "arch": os.environ.get("RUNNER_ARCH", ""),
            "name": os.environ.get("RUNNER_NAME", ""),
            "image": os.environ.get("ImageOS", ""),
        },
        "github": {
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
            "head_sha": os.environ.get("GITHUB_SHA", ""),
            "ref": os.environ.get("GITHUB_REF_NAME", ""),
        },
        "command": command,
        "runtime": {
            key: os.environ.get(key, "")
            for key in ("AERA_RUN_NATIVE", "AERA_GNUCASH_PYTHON", "AERA_GNUCASH_MODULE_PATH",
                        "AERA_GNUCASH_DLL_PATH", "AERA_GNUCASH_BUILD_DIR")
        },
        "counts": counts,
        "log_file": str(args.log),
        "log_tail": output.splitlines()[-args.tail_lines:],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"result": record["result"], "exit_code": code, "counts": counts}))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
