"""Year-end snapshot comparison using the existing balance sheet engine.

Balances are stocks, never summed across as-of dates. No ledger writes.
"""
from decimal import Decimal
from datetime import date
from app.services.a1_report_periods import selected_year_columns

SIDES = ("assets", "liabilities", "equity")
COMPUTED_ORDER = {"retained_earnings": 0, "net_income": 1}


def year_end_columns(years):
    return [{"key": c["name"], "name": c["name"], "as_of_date": c["end_date"]}
            for c in selected_year_columns(years)]


def combine_snapshots(columns, snapshots, total_keys):
    """Union stable account IDs and computed line IDs, preserving each date."""
    if not columns or len(columns) != len(snapshots):
        raise ValueError("Selected year ends must match report results")
    if any(c["as_of_date"] != r["as_of_date"] for c, r in zip(columns, snapshots)):
        raise ValueError("Snapshot as-of date mismatch")
    if len({r["basis"] for r in snapshots}) != 1:
        raise ValueError("Snapshot accounting basis mismatch")
    keys = tuple(f"c{i}" for i in range(len(columns)))
    data = dict(max(snapshots, key=lambda r: r["as_of_date"]))
    data["columns"] = [{**c, "basis_note": r.get("basis_note"),
                        **{k: r[k] for k in total_keys}} for c, r in zip(columns, snapshots)]
    for side in SIDES:
        union = {}
        for i, snap in enumerate(snapshots):
            seen = set()
            for item in snap[side]:
                aid = item.get("account_id")
                line = item.get("line")
                if aid is None and line not in COMPUTED_ORDER:
                    raise ValueError("Unknown computed balance sheet line")
                identity = ("account", aid) if aid is not None else ("computed", line)
                if identity in seen:
                    raise ValueError("Duplicate balance sheet identity")
                seen.add(identity)
                if identity not in union:
                    union[identity] = {**item, **dict.fromkeys(keys, 0.0), "amount": 0.0}
                row = union[identity]
                row[keys[i]] = item["amount"]
                # _name_prior_years needs a nonzero representative, not a sum.
                if not row["amount"]:
                    row["amount"] = item["amount"]
        data[side] = list(union.values())
        if side == "equity":
            data[side].sort(key=lambda r: (r.get("account_id") is None,
                                          COMPUTED_ORDER.get(r.get("line"), -1)))
    return data, keys


def grid_rows(data, keys, words):
    """Flatten the established account-group layout for UI, PDF and exports."""
    out = []
    def row(label, kind, section, side, depth, amounts=None, account_id=None, number=""):
        out.append(dict(label=label, kind=kind, section=section, side=side,
                        depth=depth, amounts=amounts, account_id=account_id,
                        account_number=number or ""))
    def rows(tree, section, side, indent):
        for r in tree:
            kind = r["kind"]
            row(r["label"], kind, section, side, indent+r["depth"],
                None if kind == "heading" else [r.get(k, 0.0) for k in keys],
                r.get("account_id") if kind in ("account", "direct") else None,
                r.get("account_number") if kind in ("account", "direct") else "")
    def totals(key):
        return [c[key] for c in data["columns"]]
    for side, title in (("assets", "Assets"), ("liabilities", "Liabilities"), ("equity", words("Equity"))):
        row(title, "section", title, title, 0)
        if side in data["groups"]:
            for g in data["groups"][side]:
                label = g["heading"]
                row(label, "heading", label, title, 1)
                rows(g["tree"], label, title, 2)
                row(f"Total {label}", "subtotal", label, title, 1, totals(g["total_key"]))
        else:
            rows(data["tree"][side], title, title, 1)
        row(f"Total {title}", "subtotal", title, title, 0, totals("total_"+side))
    row(words("Liabilities + Equity"), "grand-total", "", "", 0,
        [float(Decimal(str(c["total_liabilities"]))+Decimal(str(c["total_equity"])))
         for c in data["columns"]])
    return out


def report_period(data):
    text = "As of " + ", ".join(c["as_of_date"] for c in data["columns"])
    text += " (" + data["basis"] + " basis; separate snapshots, not additive)"
    if data.get("hide_zero"):
        text += " (zero balances hidden)"
    return text


def note_lines(data):
    return [c["as_of_date"]+": "+c["basis_note"] for c in data["columns"]
            if c.get("basis_note")]
