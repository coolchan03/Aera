# DRAFT (M23.03): run a batch of ordinary operations and record timing and failures.
# Results are returned as plain data so a caller can retain them.

from __future__ import annotations

import time


def run_batch(operation, count: int) -> dict:
    failures: list[str] = []
    started = time.perf_counter()
    done = 0
    for i in range(count):
        try:
            operation(i)
            done += 1
        except Exception as exc:  # recorded, not hidden
            failures.append(f"{i}: {type(exc).__name__}: {exc}")
    elapsed = time.perf_counter() - started
    return {"requested": count, "completed": done, "failed": len(failures),
            "failures": failures, "seconds": round(elapsed, 3)}
