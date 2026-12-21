"""Write a small evidence JSON record from staged Windows CI logs.

Reads the stages.tsv written by scripts/windows-gnucash-build.sh (stage, exit code,
seconds) and the per-stage logs, and writes a record with runner identity, counts,
exit codes and the tail of each log. Full logs are uploaded as artifacts.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def tail(path: Path, lines: int) -> list[str]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return text[-lines:]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stages", required=True, type=Path)
    parser.add_argument("--logs", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--driver-log", type=Path)
    parser.add_argument("--counts", type=Path)
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--job-status", required=True)
    parser.add_argument("--exit-code", required=True, type=int)
    parser.add_argument("--tail-lines", type=int, default=120)
    args = parser.parse_args()

    stages = []
    if args.stages.is_file():
        for raw in args.stages.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            label, code, seconds = raw.split("\t")
            stages.append({
                "name": label,
                "exit_code": int(code),
                "duration_seconds": int(seconds),
                "log_tail": tail(args.logs / f"{label}.log", args.tail_lines),
            })
    passed = args.job_status == "success" and args.exit_code == 0 and stages and all(
        stage["exit_code"] == 0 for stage in stages)
    record = {
        "workflow": args.workflow,
        "result": "passed" if passed else "failed",
        "job_status": args.job_status,
        "exit_code": args.exit_code,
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
        "stages": stages,
    }
    if args.driver_log is not None:
        record["driver_log_tail"] = tail(args.driver_log, args.tail_lines)
    if args.counts is not None and args.counts.is_file():
        try:
            record["counts"] = json.loads(args.counts.read_text(encoding="utf-8"))
        except ValueError:
            record["counts"] = {"error": "counts file is not valid JSON"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"result": record["result"], "stages": [
        [s["name"], s["exit_code"], s["duration_seconds"]] for s in stages]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
