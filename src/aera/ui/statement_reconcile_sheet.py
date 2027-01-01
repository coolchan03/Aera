"""Reconcile a statement by hand: tick the entries on a bank or card statement until the difference is zero.
The work is in aera.statement_reconcile; the desktop and the web both draw this sheet."""
from decimal import Decimal

from aera import bank_review, statement_reconcile
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.worksheet_logic import Sheet, _money, _only_row

ACTOR = "desktop-user"


class StatementReconcileSheet(Sheet):
    group, title, permission = "statementreconcile", "Reconcile a statement", "reconcile"
    hint = ("Works from a paper or PDF statement, with no bank feed. Give the account, the statement date and its ending "
            "balance (for a card, what you owe) and List what is open. Tick what is on the statement until the "
            "difference is zero, then Finish. The first time, tick the opening balance too. Save keeps your place.")
    load_label = "List what is open"
    tables = (("statement", "Statement", ("Account", "Statement date", "Ending balance")),
              ("items", "Entries", ("Entry ID", "Date", "Description", "Amount", "On the statement")))
    result_headers = ("Line", "Entries", "Amount")

    def _accounts(self):
        """{name: (id, sign)}. A card statement shows what you owe as a plain amount, so its signs are turned."""
        return {name: (identity, -1 if kind.upper() in ("CREDIT", "LIABILITY") else 1)
                for identity, name, kind in entry_service.accounts(self.workspace)
                if kind.upper() in services.RECONCILED_KINDS}

    def choices(self, name, data):
        return {0: sorted(self._accounts(), key=str.lower)} if name == "statement" else {4: ["yes"]}

    def _service(self):
        services._post_refusal_guard(self.workspace)
        services.require(self.workspace, "reconcile")
        return self.workspace.service

    def _statement(self, data):
        """(account id, sign, date, ending in the ledger's sign or None, what is open)."""
        name, day, ending = (str(v).strip() for v in
                             (list(_only_row(data, "statement", "Statement")) + [""] * 3)[:3])
        match = {n.lower(): v for n, v in self._accounts().items()}.get(name.lower())
        if match is None:
            raise ValueError("Choose the account the statement is for.")
        account, sign = match
        opened = statement_reconcile.read(CompanyStore(self.workspace.path), self._service(), account, day)
        return account, sign, day, sign * _money(ending, "Ending balance") if ending else None, opened

    @staticmethod
    def _ticked(data):
        out = []
        for row in data.get("items", []):
            entry, mark = str(row[0]).strip(), str((list(row) + [""] * 5)[4]).strip().lower()
            if mark not in ("", "yes", "y", "x", "no", "n"):
                raise ValueError(f"On the statement must be yes or empty, not {mark!r}.")
            if entry and mark in ("yes", "y", "x"):
                out.append(entry)
        return out

    def compute(self, data):
        if not data.get("statement"):
            return []
        _account, sign, _day, ending, opened = self._statement(data)
        ticked = set(self._ticked(data))
        cleared = [i.amount for i in opened.items if i.entry_id in ticked]
        moneys = lambda value: f"{sign * value + 0:.2f}"
        total = opened.beginning + sum(cleared, Decimal("0"))
        rows = []
        if opened.beginning != opened.previous_ending:
            rows.append(("Last statement's ending balance", "", moneys(opened.previous_ending)))
            rows.append(("Changed since in reconciled entries", str(len(opened.changes)),
                         moneys(opened.beginning - opened.previous_ending)))
        rows.append(("Beginning balance", "", moneys(opened.beginning)))
        ins, outs = [v for v in cleared if v > 0], [v for v in cleared if v <= 0]
        words = ("Payments and credits", "Charges") if sign < 0 else ("Deposits and other money in",
                                                                     "Checks and other money out")
        rows += [(words[0], str(len(ins)), moneys(sum(ins, Decimal("0")))),
                 (words[1], str(len(outs)), moneys(sum(outs, Decimal("0")))),
                 ("Balance of what is ticked", "", moneys(total)),
                 ("Not ticked", str(len(opened.items) - len(cleared)), "")]
        if ending is not None:
            rows.append(("Statement ending balance", "", moneys(ending)))
            rows.insert(0, ("Difference", "", moneys(ending - total)))  # the figure to watch while ticking
        return rows

    def from_books(self, data, answer=""):
        """Everything open up to the statement date. Ticks already made are kept."""
        _account, sign, _day, _ending, opened = self._statement(data)
        ticked = set(self._ticked(data))
        return {"items": [[i.entry_id, i.posted_on, i.description, f"{sign * i.amount:.2f}",
                           "yes" if i.entry_id in ticked else ""] for i in opened.items]}

    def tick_all(self, data):
        """Every listed entry ticked, or none when all of them were."""
        rows = [(list(r) + [""] * 5)[:5] for r in data.get("items", []) if str(r[0]).strip()]
        if not rows:
            raise ValueError("List what is open first.")
        mark = "" if len(self._ticked(data)) == len(rows) else "yes"
        return {"items": [[*row[:4], mark] for row in rows]}

    def finish(self, data, actor=ACTOR):
        account, _sign, day, ending, _opened = self._statement(data)
        if ending is None:
            raise ValueError("Give the statement's ending balance.")
        count = statement_reconcile.finish(self.workspace.path, self._service(), account, day, ending,
                                           self._ticked(data), actor=actor)
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return (f"Reconciled through {day}: {count} entr{'y' if count == 1 else 'ies'} cleared, difference 0.00. "
                "The Bank Reconciliation report prints it.")

    def undo(self, data, actor=ACTOR):
        """Undo the newest reconciliation of the account chosen above."""
        name = str(_only_row(data, "statement", "Statement")[0]).strip()
        match = {n.lower(): v for n, v in self._accounts().items()}.get(name.lower())
        if match is None:
            raise ValueError("Choose the account whose last reconciliation should be undone.")
        day = bank_review.undo_reconciliation(CompanyStore(self.workspace.path), self._service(), actor=actor,
                                              account_id=match[0])
        return f"The reconciliation of {day} is undone. Its entries wait for a statement again."
