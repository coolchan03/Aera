"""Runs only under the native GnuCash interpreter (never imported by pytest).

Opens a real saved GnuCash book written by the native build, applies one
negative-fixture mutation through the GnuCash Python bindings, saves it, and
reports the worker's own integrity verdict for the in-memory book. The test
side then reopens the saved bytes in a fresh worker.

Usage: native_book_mutator.py request.json response.json
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import gnucash as gnc  # noqa: E402  (native-only import)
from aera._gnucash_worker import NativeInvariantError, dangling_split_accounts, state  # noqa: E402


def _leaf(root, kind):
    wanted = getattr(gnc, "ACCT_TYPE_" + kind)
    return next(a for a in root.get_descendants()
                if a.GetType() == wanted and not a.GetPlaceholder())


def _split(book, account, minor):
    split = gnc.Split(book)
    split.SetAccount(account)
    split.SetAmount(gnc.GncNumeric(minor, 100))
    split.SetValue(gnc.GncNumeric(minor, 100))
    return split


def _transaction(book, currency, legs):
    txn = gnc.Transaction(book)
    txn.BeginEdit()
    txn.SetCurrency(currency)
    txn.SetDate(14, 11, 2026)
    txn.SetDescription("Native negative fixture")
    for account, minor in legs:
        _split(book, account, minor).SetParent(txn)
    txn.CommitEdit()
    return txn


def mutate(request, session):
    book = session.book
    root = book.get_root_account()
    usd = book.get_table().lookup("CURRENCY", "USD")
    eur = book.get_table().lookup("CURRENCY", "EUR")
    mode = request["mode"]
    cash, income = _leaf(root, "BANK"), _leaf(root, "INCOME")
    if mode == "orphan_split":
        # Created natively but never attached under the root: a split refers to it.
        lost = gnc.Account(book)
        lost.SetName("Detached")
        lost.SetType(gnc.ACCT_TYPE_BANK)
        lost.SetCommodity(usd)
        lost.SetCommoditySCU(100)
        _transaction(book, usd, ((lost, 12525), (income, -12525)))
    elif mode == "transaction_unit":
        _transaction(book, eur, ((cash, 12525), (income, -12525)))
    elif mode == "account_unit":
        cash.BeginEdit()
        cash.SetCommodity(eur)
        cash.SetCommoditySCU(100)
        cash.CommitEdit()
    elif mode == "balanced_control":
        _transaction(book, usd, ((cash, 12525), (income, -12525)))
    elif mode != "clean":
        raise ValueError("Unknown mutation mode.")


def main():
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    response_path = Path(sys.argv[2])
    path = Path(request["book_path"]).resolve()
    uri = "xml:///" + path.as_posix().lstrip("/")
    if dangling_split_accounts(path):
        # Same pre-open check as the worker: refuse before GnuCash repairs the split.
        response_path.write_text(json.dumps({"accepted": False, "reason":
            "A native split refers to an orphan account."}), encoding="utf-8")
        return
    session = gnc.Session(uri, gnc.SessionOpenMode.SESSION_NORMAL_OPEN)
    try:
        mutate(request, session)
        try:
            state(gnc, session.book, request["metadata"])
            verdict = {"accepted": True, "reason": None}
        except NativeInvariantError as error:
            verdict = {"accepted": False, "reason": str(error)}
        session.save()
    finally:
        session.end()
        session.destroy()
    response_path.write_text(json.dumps(verdict, ensure_ascii=True), encoding="utf-8")


if __name__ == "__main__":
    main()
