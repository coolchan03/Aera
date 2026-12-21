"""Packaged-app self-check: create, post to, save and reopen a real synthetic company.

Run inside the frozen exe:  Aera.exe --native-selfcheck <result.json> [work_folder]

The frozen app finds its bundled engine next to the exe without any AERA_GNUCASH_*
environment. The launcher script removes those variables before it starts the exe,
so a pass proves the packaged app works with no setup. Writes a JSON result with
one entry per check and returns 0 on success, 1 on failure, 2 on usage error.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import traceback
from uuid import uuid4

COMPANY_NAME = "AERA packaged self-check (synthetic)"
ACTOR = "aera-packaged-selfcheck"
POSTED_ON = "2026-11-30"
AMOUNT = "125.25"


def _write(path, record):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(arguments):
    if len(arguments) not in (1, 2):
        return 2
    result_path = Path(arguments[0])
    work = Path(arguments[1]) if len(arguments) == 2 else Path(tempfile.mkdtemp(prefix="aera-selfcheck-"))
    work.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="selfcheck-", dir=work))
    record = {"result": "failed", "checks": [], "company_path": "", "work_folder": str(work)}
    checks = record["checks"]

    def check(name, condition, detail=""):
        ok = bool(condition)
        checks.append({"name": name, "ok": ok, "detail": detail if isinstance(detail, (int, float, str)) else str(detail)})
        if not ok:
            raise AssertionError(f"{name}: {detail}" if detail != "" else name)

    try:
        from aera.engine import GnuCashEngine
        from aera.models import PostingCommand, SplitInput
        from aera.postings import post_and_record, read_postings
        from aera.storage import CompanyStore
        from aera.ui.services import create_company, engine_from_environment, open_company

        engine = engine_from_environment(folder / "stage")
        check("bundled_engine", isinstance(engine, GnuCashEngine),
              str(engine.python_executable) if engine is not None else "no engine found")
        record["engine"] = {"python_executable": str(engine.python_executable),
                            "build_dir": engine.build_dir,
                            "module_paths": list(engine.module_paths),
                            "dll_paths": list(engine.dll_paths)}
        path = folder / "Synthetic packaged company.aera"
        record["company_path"] = str(path)

        workspace = create_company(path, COMPANY_NAME, engine)
        check("create_company", path.is_file() and workspace.service is not None,
              f"{path.stat().st_size} bytes" if path.is_file() else "file missing")
        snapshot = CompanyStore(path).read()
        check("initial_generation", snapshot.generation == 0, snapshot.generation)
        native = engine.inspect(snapshot.native_payload, snapshot.metadata)
        bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)

        command = PostingCommand(str(uuid4()), snapshot.metadata["company_id"], POSTED_ON, "USD",
                                 "Packaged self-check receipt",
                                 (SplitInput(bank.account_id, AMOUNT), SplitInput(income.account_id, "-" + AMOUNT)))
        receipt = post_and_record(workspace.service, path, command, actor=ACTOR)
        check("post_transaction", bool(receipt.native_transaction_id), receipt.native_transaction_id)

        # Reopen the saved company file with a new engine instance and a new store.
        reopened_engine = engine_from_environment(folder / "reopen-stage")
        restored = open_company(path, reopened_engine)
        snapshot2 = CompanyStore(path).read()
        check("save_generation", snapshot2.generation == 1, snapshot2.generation)
        check("reopen_company", restored.service is not None and snapshot2.metadata.get("name") == COMPANY_NAME,
              snapshot2.metadata.get("name"))
        postings = read_postings(CompanyStore(path))
        check("saved_posting", any(p.get("native_transaction_id") == receipt.native_transaction_id
                                   and p.get("posted_on") == POSTED_ON for p in postings), len(postings))
        native2 = reopened_engine.inspect(snapshot2.native_payload, snapshot2.metadata)
        transaction_ids = {t["id"] for t in native2.details["transactions"]}
        check("native_transaction_present", receipt.native_transaction_id in transaction_ids, len(transaction_ids))
        balance = native2.details["balances"][bank.account_id]
        check("native_balance", balance["num"] * 100 == 12525 * balance["denom"], balance)
        record["result"] = "passed"
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {error}"
        record["traceback"] = traceback.format_exc()
    record["checks_passed"] = sum(1 for item in checks if item["ok"])
    record["checks_total"] = len(checks)
    try:
        _write(result_path, record)
    except OSError:
        return 1
    return 0 if record["result"] == "passed" else 1
