"""The Taxora screen: choose a tax return, put each account in one of its groups, check, and export the books.

Shared by the desktop and web apps. Taxora reviews the file; nothing here changes a return or the books."""
import json
from datetime import date
from decimal import Decimal

from aera import taxora_groups
from aera.ui import services
from aera.ui.worksheet_logic import Sheet, _whole


def _labels(workspace):
    """account id -> name, with part of the id added when two accounts share a name."""
    _types, names, _cash = services.company_types(workspace)
    shared = {n for n in names.values() if list(names.values()).count(n) > 1}
    return {a: f"{n} [{a[:6]}]" if n in shared else n for a, n in names.items()}


class TaxoraSheet(Sheet):
    group, title = "taxora_settings", "Taxora export"
    hint = ("Sends this company's books to Taxora for the tax return. Pick the return, year and basis, then Load "
            "accounts. Each account goes in one group; the suggestions come from account names, so check every one. "
            "Calculate shows each group's total for the year and anything Taxora would refuse. The tax year is the "
            "calendar year your fiscal year starts in.")
    tables = (("settings", "Return", ("Tax return", "Tax year", "Basis")),
              ("accounts", "Account", ("Account", "Type", "Tax group")))
    result_headers = ("Check", "Accounts", "Amount")
    load_label = "Load accounts"

    def _settings(self, data):
        rows = data.get("settings") or []
        if len(rows) != 1:
            raise ValueError("Fill in one Return row: tax return, tax year and basis.")
        tax_type, year, basis = (str(v).strip() for v in (list(rows[0]) + [""] * 3)[:3])
        if tax_type not in taxora_groups.TAX_TYPES:
            raise ValueError(f"Tax return: choose {', '.join(taxora_groups.TAX_TYPES)}. Taxora does not read books "
                             "for other returns yet.")
        if basis not in ("accrual", "cash"):
            raise ValueError("Basis is accrual or cash.")
        return tax_type, _whole(year, "Tax year"), basis

    def choices(self, name, data):
        if name == "settings":
            year = date.today().year
            return {0: list(taxora_groups.TAX_TYPES), 1: [str(y) for y in range(year, year - 5, -1)],
                    2: ["accrual", "cash"]}
        rows = data.get("settings") or [[""]]
        groups = taxora_groups.TAX_TYPES.get(str(rows[0][0]).strip() if rows[0] else "", {})
        return {2: [*sorted(groups), *taxora_groups.NON_TAX]}

    def _groups(self, data, tax_type):
        """{account id: group} from the rows on screen."""
        found = {label.lower(): a for a, label in _labels(self.workspace).items()}
        out = {}
        for row in data.get("accounts", []):
            label, _kind, group = (str(v).strip() for v in (list(row) + [""] * 3)[:3])
            account = found.get(label.lower())
            if account is None:
                raise ValueError(f"There is no account called {label!r}. Press Load accounts to refresh the list.")
            if group and taxora_groups.side(tax_type, group) is None:
                raise ValueError(f"{label}: {tax_type} has no group called {group!r}.")
            out[account] = group
        return out

    def from_books(self, data, answer=""):
        if not data.get("settings"):
            data = dict(data, settings=[["1120-S", str(date.today().year - 1), "accrual"]])
        tax_type = self._settings(data)[0]
        types, _names, _cash = services.company_types(self.workspace)
        ledger = services.read_accounts(self.workspace)
        used = {a for p in ledger["postings"] for a, _v in p["splits"]}
        headings = {a["account_id"] for a in (ledger["chart"] or {}).get("accounts", []) if a.get("placeholder")}
        groups, labels = services.suggested_tax_groups(self.workspace, tax_type), _labels(self.workspace)
        return {"settings": data["settings"],
                "accounts": [[labels[a], types[a].title(), groups[a]]
                             for a in sorted(set(types) - (headings - used), key=lambda a: (types[a], labels[a].lower()))]}

    def _payload(self, data):
        tax_type, year, basis = self._settings(data)
        return services.build_taxora_export(self.workspace, year, basis, tax_type=tax_type,
                                            groups=self._groups(data, tax_type))

    def _check(self, payload):
        """(problems, totals) as result rows."""
        labels, tax_type = _labels(self.workspace), payload["tax_type"]
        problems, totals = [], {}
        for row in payload["trial_balance"]:
            amount, group = Decimal(row["debit"]) - Decimal(row["credit"]), row.get("account_group")
            label = labels.get(row["account_id"], row["account_name"])
            if not group:
                problems.append(("Needs a group", label, f"{amount:.2f}"))
                continue
            side = taxora_groups.side(tax_type, group)
            if group not in taxora_groups.NON_TAX and amount and (amount > 0) != (side == "debit"):
                problems.append(("Wrong side", f"{label}: {group} is normally a {side}", f"{amount:.2f}"))
            entry = totals.setdefault(group, [[], Decimal("0")])
            entry[0].append(label)
            entry[1] += amount if side == "debit" else -amount
        return problems, [(g, ", ".join(names), f"{total:.2f}") for g, (names, total) in sorted(totals.items())]

    def compute(self, data):
        if not data.get("settings") and not data.get("accounts"):
            return []
        payload = self._payload(data)
        problems, totals = self._check(payload)
        period = f"{payload['period']['start']} to {payload['period']['end']}, {payload['accounting_basis']}"
        first = ("Not ready", f"{len(problems)} to fix. {period}", "") if problems else ("Ready", period, "")
        missing = [("Not included", f"{name.replace('_', ' ').capitalize()}: {status['reason']}", "")
                   for name, status in payload["section_status"].items() if status["status"] != "available"]
        return [first, *problems, *totals, *missing]

    def before_save(self, data):
        services.save_tax_mapping(self.workspace, self._groups(data, self._settings(data)[0]))

    def export(self, data):
        """(file name, file bytes, what to tell the person) for the rows on screen."""
        services.require(self.workspace, "export")
        payload = self._payload(data)
        problems, _totals = self._check(payload)
        message = (f"Exported, but Taxora will refuse {len(problems)} account(s). Press Calculate to see them."
                   if problems else "Exported. Ready for Taxora.")
        held = services.unused_deposits(self.workspace, payload["period"]["end"])
        if held and payload["accounting_basis"] == "cash":
            message += (f" {held:.2f} of customer deposits was not used on an invoice by the end of the year and is not "
                        "in the cash-basis income. Decide whether it is income for this return.")
        return (f"taxora-{payload['tax_year']}-{payload['accounting_basis']}.json",
                json.dumps(payload, indent=2).encode("utf-8"), message)

    def read_adjustments(self, content):
        """(proposals, what they would post) from a file Taxora made."""
        services.require(self.workspace, "post")
        return services.read_taxora_adjustments(self.workspace, content)

    def post_adjustments(self, proposals):
        done = services.import_taxora_adjustments(self.workspace, proposals, actor=services.POST_ACTOR, approved=True)
        return f"{len(done)} adjustment(s) are in the books."
