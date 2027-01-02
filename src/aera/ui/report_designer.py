"""Report designer: a transaction detail report whose columns, filters, sorting and subtotals the company chooses,
saved by name (records group "report_designs") and run like any other report (kind "design:<name>").

One row is one line of one saved entry. Nothing is posted or changed. Amounts are the lines' own values (debit
positive); a design that filters to some accounts shows only those lines, so its total need not be zero.
"""
from decimal import Decimal, InvalidOperation

from aera.company_records import load_state, update_group
from aera.storage import CompanyStore

BASE_COLUMNS = (("date", "Date"), ("entry", "Entry"), ("description", "Description"), ("account", "Account"),
                ("account_type", "Account type"), ("debit", "Debit"), ("credit", "Credit"), ("amount", "Amount"))
MONEY = ("debit", "credit", "amount")
SORTS = ("date", "account", "amount", "description")
GROUP = "report_designs"
PREFIX = "design:"


class DesignError(ValueError):
    """Refused with a reason; nothing was saved."""


def columns(workspace):
    """(key, heading) of every column a design can use: the fixed ones, then each kind of tag."""
    from aera.ui import services
    return [*BASE_COLUMNS, *((f"tag:{word}", name) for word, name in services.tag_kinds(workspace))]


def _number(text, label):
    text = str(text or "").strip().replace(",", "")
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise DesignError(f"{label} must be a number, not {text!r}.") from None
    if not value.is_finite():
        raise DesignError(f"{label} must be a number.")
    return value


def clean(workspace, design):
    """A checked design: {name, columns, accounts, contains, minimum, maximum, tag, tag_value, sort, descending,
    subtotal}. Refuses unknown columns, accounts and sorts."""
    from aera.ui import services
    name = " ".join(str(design.get("name", "")).split())
    if not name or len(name) > 60:
        raise DesignError("Give the report a name of at most 60 characters.")
    known = dict(columns(workspace))
    picked = [c for c in design.get("columns") or () if c]
    if not picked:
        raise DesignError("Choose at least one column.")
    wrong = [c for c in picked if c not in known]
    if wrong:
        raise DesignError(f"Unknown column: {', '.join(wrong)}.")
    if len(set(picked)) != len(picked):
        raise DesignError("A column is chosen twice.")
    types, _names, _cash = services.company_types(workspace)
    accounts = [a for a in design.get("accounts") or () if a]
    if any(a not in types for a in accounts):
        raise DesignError("One of the accounts is not in this company.")
    sort = design.get("sort") or "date"
    if sort not in SORTS:
        raise DesignError(f"Sort by one of: {', '.join(SORTS)}.")
    subtotal = design.get("subtotal") or ""
    if subtotal and subtotal not in ("account", *(k for k in known if k.startswith("tag:"))):
        raise DesignError("Subtotal by the account or a kind of tag.")
    tag = design.get("tag") or ""
    if tag and f"tag:{tag}" not in known:
        raise DesignError("Filter by a kind of tag the company has.")
    minimum, maximum = _number(design.get("minimum"), "The smallest amount"), _number(design.get("maximum"),
                                                                                       "The largest amount")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise DesignError("The smallest amount is more than the largest.")
    return {"name": name, "columns": picked, "accounts": accounts, "contains": str(design.get("contains") or "").strip(),
            "minimum": "" if minimum is None else str(minimum), "maximum": "" if maximum is None else str(maximum),
            "tag": tag, "tag_value": str(design.get("tag_value") or "").strip(), "sort": sort,
            "descending": bool(design.get("descending")), "subtotal": subtotal}


def saved(workspace):
    if workspace is None:
        return {}
    return dict(load_state(CompanyStore(workspace.path)).get(GROUP) or {})


def save(workspace, design):
    from aera.ui import services
    services.require(workspace, "records")
    design = clean(workspace, design)
    update_group(CompanyStore(workspace.path), GROUP, dict, lambda current: ({**current, design["name"]: design}, None))
    return design


def delete(workspace, name):
    from aera.ui import services
    services.require(workspace, "records")
    if name not in saved(workspace):
        raise DesignError(f"There is no saved report called {name}.")
    update_group(CompanyStore(workspace.path), GROUP, dict,
                 lambda current: ({k: v for k, v in current.items() if k != name}, None))


def run(workspace, design, start, end):
    """The design as a ReportResult over lines dated start..end."""
    from aera.ui import services
    from aera.ui.report_view import ReportResult, _money, posting_tags
    design = clean(workspace, design)
    types, names, _cash = services.company_types(workspace)
    headings = dict(columns(workspace))
    low, high = _number(design["minimum"], "min"), _number(design["maximum"], "max")
    wanted, text = set(design["accounts"]), design["contains"].casefold()
    lines = []
    for posting in services.tagged_postings(workspace):
        if not start <= posting["posted_on"] <= end:
            continue
        if text and text not in (posting.get("description") or "").casefold():
            continue
        for position, (account, value) in enumerate(posting["splits"]):
            amount = Decimal(str(value))
            if wanted and account not in wanted:
                continue
            if (low is not None and abs(amount) < low) or (high is not None and abs(amount) > high):
                continue
            tags = posting_tags(posting, line=position)
            if design["tag"] and (tags.get(design["tag"]) or "").casefold() != design["tag_value"].casefold():
                continue
            cells = {"date": posting["posted_on"], "entry": posting["command_id"][:8],
                     "description": posting.get("description") or "", "account": names.get(account) or account,
                     "account_type": str(types.get(account, "")).title(), "amount": amount,
                     "debit": amount if amount > 0 else Decimal("0"), "credit": -amount if amount < 0 else Decimal("0")}
            cells.update({f"tag:{word}": tags.get(word, "") for word, _name in services.tag_kinds(workspace)})
            lines.append(cells)
    key = {"date": lambda c: (c["date"], c["entry"]), "account": lambda c: (c["account"].casefold(), c["date"]),
           "amount": lambda c: (c["amount"], c["date"]), "description": lambda c: (c["description"].casefold(), c["date"])}
    lines.sort(key=key[design["sort"]], reverse=design["descending"])
    title = f"{design['name']} ({start} to {end})"
    if not lines:
        return ReportResult(PREFIX + design["name"], title, (), "no data", "No line in these dates fits this report.")
    picked = design["columns"]

    def row(cells, label=None):
        out = []
        for column in picked:
            value = cells.get(column, "")
            out.append(_money(value) if column in MONEY else ("" if value is None else str(value)))
        if label is not None:
            spot = next((i for i, column in enumerate(picked) if column not in MONEY), None)
            if spot is not None:
                out[spot] = label
        return out

    def totals(group):
        return {"debit": sum((c["debit"] for c in group), Decimal("0")),
                "credit": sum((c["credit"] for c in group), Decimal("0")),
                "amount": sum((c["amount"] for c in group), Decimal("0"))}

    rows = [[headings[c] for c in picked]]
    if design["subtotal"]:
        field = design["subtotal"]
        groups = {}
        for cells in sorted(lines, key=lambda c: str(c.get(field, "")).casefold()):
            groups.setdefault(cells.get(field, "") or "(none)", []).append(cells)
        for value, group in groups.items():
            rows += [row(c) for c in group]
            rows.append(row(totals(group), f"Total {value}"))
    else:
        rows += [row(c) for c in lines]
    rows.append(row(totals(lines), "Total"))
    trailing = 0
    for column in reversed(picked):
        if column not in MONEY:
            break
        trailing += 1
    return ReportResult(PREFIX + design["name"], title, tuple(rows), amount_columns=trailing or 1)
