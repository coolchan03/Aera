"""Who changed a customer, vendor, product or other list, when, and from what to what.

Record group "list_history": [{"at": UTC time, "who", "list", "record", "change"}], oldest first. It is written in
the same save as the change (company_records.update_group), so a change cannot be kept without its history. Ledger
changes have their own hash-chained log (audit_log); this one is a plain list for lists that do not post."""
import json
from datetime import datetime, timezone

GROUP = "list_history"
# group -> what one of its records is called in the audit trail
TRACKED = {"parties": "contact", "products": "product", "pricelevels": "price level", "creditlimits": "credit limit",
           "document_accounts": "posting account", "businessinfo": "company information",
           "employer_rates": "employer rate"}


def who(path):
    from aera import security
    session = security.current_user(path) or security.current_request(path)
    return (session[0] if session else None) or "owner"


def _rows(value):
    """{key: (name to show, {field: text})} for a group stored as contacts, worksheet tables or settings."""
    if isinstance(value, dict):
        out = {}
        for table, rows in value.items():
            if not isinstance(rows, (list, tuple)):
                out[table] = (table, {"": str(rows)})
                continue
            for index, row in enumerate(rows):
                cells = [str(v).strip() for v in row] if isinstance(row, (list, tuple)) else [str(row)]
                if any(cells):
                    key = (table, cells[0] or index)
                    while key in out:  # two rows that start the same way
                        key += (index,)
                    out[key] = (cells[0] or f"row {index + 1}", {"": ", ".join(cells[1:])})
        return out
    return {row["id"]: (row.get("name") or row["id"], {k: str(v) for k, v in row.items() if k not in ("id", "kind")})
            for row in value or ()}


def copy_of(value):
    return json.loads(json.dumps(value))


def changes(before, after):
    """[(record name, what changed)] between two values of one group."""
    old, new = _rows(before), _rows(after)
    out = []
    for key in dict.fromkeys([*old, *new]):
        if key not in old:
            out.append((new[key][0], "added"))
        elif key not in new:
            out.append((old[key][0], "removed"))
        else:
            was, now = old[key][1], new[key][1]
            for field in dict.fromkeys([*was, *now]):
                a, b = was.get(field, ""), now.get(field, "")
                if a != b:
                    label = f"{field.replace('_', ' ')}: " if field else ""
                    out.append((new[key][0], f"{label}{a or 'blank'} to {b or 'blank'}"))
    return out


def extended(history, path, list_name, found):
    """history with an entry for each (record name, what changed)."""
    at, user = datetime.now(timezone.utc).isoformat(timespec="seconds"), who(path)
    return [*(history or ()), *({"at": at, "who": user, "list": list_name, "record": name, "change": text}
                                for name, text in found)]
