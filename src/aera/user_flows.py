"""End-to-end user flows over the company file.

Bank feed: sync -> review -> build_commands -> CompanyService.post -> save postings and sync state.
Invoices: receivables book operations, each saved through the company file.
Reports: P&L and trial balance from saved postings, HTML/CSV output, and a saved snapshot.

Native posting goes only through CompanyService.post with the engine interface. Receivables
operations are records and do not post to the ledger yet.
"""
from decimal import Decimal
import hashlib
import json

from aera.ar_ap import ReceivablesBook
from aera.company_records import load_state, update_group
from aera.export import profit_and_loss_rows, to_csv, to_html
from aera.feed_import import feed_to_rows
from aera.feeds import sync_feed
from aera.import_posting import ReviewedRow, build_commands
from aera.reports import ReportError, Split, profit_and_loss, trial_balance
from aera.snapshots import make_snapshot
from aera.storage import CompanyStore


def _generation(path):
    return CompanyStore(path).read().generation


def bank_feed_flow(service, path, *, adapter, credential, consent, since, bank_account_id,
                   category_account_id, batch_id, actor):
    store = CompanyStore(path)
    known = load_state(store).get("feeds", {}).get("known", {})
    result = sync_feed(adapter, credential, consent, known, since)
    reviewed = [ReviewedRow(row, "new", category_account_id) for row in feed_to_rows(result.new)]
    metadata = store.read().metadata
    commands = build_commands(reviewed, metadata["company_id"], metadata["currency"],
                              bank_account_id, batch_id)
    recorded = 0
    for command in commands:
        # The engine boundary is idempotent: a replayed command returns its stored receipt.
        service.post(path, command, expected_generation=_generation(path), actor=actor, approved=True)

        def append(postings, command=command):
            if any(p["command_id"] == command.command_id for p in postings):
                return postings, False
            entry = {"command_id": command.command_id, "posted_on": command.posted_on,
                     "splits": [[s.account_id, s.value] for s in command.splits]}
            return postings + [entry], True

        if update_group(CompanyStore(path), "postings", list, append):
            recorded += 1
    update_group(CompanyStore(path), "feeds", dict, lambda _old: ({"known": dict(result.known)}, None))
    return {"fetched": len(result.new) + len(result.duplicates) + len(result.changed),
            "new": len(result.new), "submitted": len(commands), "recorded": recorded,
            "changed_needs_review": len(result.changed), "generation": _generation(path)}


def create_invoice_flow(path, operations):
    results = []
    for op in operations:
        kind = op[0]
        if kind == "create":
            _, doc_kind, doc_id, party, total, posted_on = op
            def step(b, a=(doc_kind, doc_id, party, Decimal(total), posted_on)):
                b.create(*a)
                return b, None
        elif kind == "pay":
            _, doc_id, pay_id, amount = op
            def step(b, a=(doc_id, pay_id, Decimal(amount))):
                b.pay(*a)
                return b, None
        elif kind == "credit":
            _, doc_id, credit_id, amount = op
            def step(b, a=(doc_id, credit_id, Decimal(amount))):
                b.credit(*a)
                return b, None
        elif kind == "deposit":
            _, party, gross, fee, deposit_id = op
            def step(b, a=(party, Decimal(gross), Decimal(fee), deposit_id)):
                outcome = b.deposit(*a)
                return b, outcome
        else:
            raise ValueError(f"unknown invoice operation {kind!r}")
        results.append(update_group(CompanyStore(path), "receivables", ReceivablesBook, step))
    return results


def invoice_state(path, as_of, buckets):
    book = load_state(CompanyStore(path)).get("receivables") or ReceivablesBook()
    ids = [d["id"] for d in book.to_dict()["documents"]]
    def fmt(summary):
        return {party: {"total": str(v["total"]), "buckets": {k: str(x) for k, x in v["buckets"].items()}}
                for party, v in summary.items()}
    ar = book.summary("AR", as_of, buckets)
    ap = book.summary("AP", as_of, buckets)
    return {"balances": {i: str(book.balance(i)) for i in ids}, "ar": fmt(ar), "ap": fmt(ap),
            "fees": book.to_dict()["fees"]}


def _splits(postings):
    out = []
    for entry in postings:
        for index, item in enumerate(entry["splits"]):
            account, value = item[0], item[1]
            dimensions = item[2] if len(item) > 2 and isinstance(item[2], dict) else {}
            out.append(Split(f"{entry['command_id']}:{index}", entry["command_id"], entry["posted_on"],
                             account, Decimal(value), dict(dimensions)))
    return out


def reports_flow(service, path, *, start, end, account_types, definition_id, save_snapshot=True):
    store = CompanyStore(path)
    generation = store.read().generation
    postings = load_state(store).get("postings", [])
    splits = _splits(postings)
    pnl = profit_and_loss(splits, account_types, start, end, generation)
    try:
        trial_balance(splits, end, generation)
        balanced = True
    except ReportError:
        balanced = False
    rows = profit_and_loss_rows(pnl)
    html = to_html(rows, "Profit and loss")
    csv_text = to_csv(rows)
    snapshot_hash = None
    if save_snapshot:
        definition_hash = hashlib.sha256(json.dumps(
            {"definition_id": definition_id, "kind": "profit_and_loss", "version": 1,
             "start": str(start), "end": str(end),
             "account_types": sorted((str(a), str(t)) for a, t in account_types.items())},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
        metadata = store.read().metadata
        snapshot = make_snapshot(definition_id, 1, definition_hash, generation,
                                 [[str(c) for c in r] for r in rows], basis="accrual",
                                 company_id=str(metadata.get("company_id", "")),
                                 period=f"{start} to {end}")
        update_group(CompanyStore(path), "snapshots", list, lambda lst: (lst + [snapshot], None))
        snapshot_hash = snapshot.snapshot_hash
    return {"pnl": {"net_income": str(pnl.net_income),
                    "income": {a: str(f.amount) for a, f in pnl.income.items()},
                    "expenses": {a: str(f.amount) for a, f in pnl.expenses.items()}},
            "tb_balanced": balanced, "html": html, "csv": csv_text,
            "snapshot_hash": snapshot_hash}
