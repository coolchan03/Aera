"""Screens for estimates and purchase orders, mileage, funds and HOA owners, job costs, group companies
and the close checklist. Each keeps its rows in the company file and works results out with the existing
calculation modules. Only "Convert" creates anything outside the screen."""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QInputDialog, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from aera import (controls, documents, forecasts, funds, hoa, intercompany, job_costing, loans, mileage, schedules,
                  vehicles, workpapers)
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import book_links, services
from aera.ui.inventory_page import add_row, editable_table, table_rows


def _money(value, name):
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(f"{name}: {value!r} is not a number") from None
    if not number.is_finite():
        raise ValueError(f"{name}: {value!r} is not a number")
    return number


def _whole(value, name):
    number = _money(value, name)
    if number != number.to_integral_value():
        raise ValueError(f"{name}: {value!r} must be a whole number")
    return int(number)


def _day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{value!r} is not a date (YYYY-MM-DD)") from None


class WorksheetPage(QWidget):
    """Editable tables saved together as one record group, with a results table."""
    group = title = hint = ""
    tables = ()  # (name, accessible title, column titles)
    result_headers = ()

    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"<h2>{self.title}</h2>"))
        note = QLabel(self.hint)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.grids, buttons = {}, QHBoxLayout()
        for name, spoken, headers in self.tables:
            table = editable_table(headers, spoken)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.grids[name] = table
            layout.addWidget(QLabel(spoken))
            layout.addWidget(table)
            self._button(buttons, f"Add {spoken.lower()} row",
                         lambda n=name: self.add(n, [""] * self.grids[n].columnCount()))
        self._button(buttons, "Save", self.save)
        self._button(buttons, "Calculate", self.calculate)
        self.extra_buttons(buttons)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.results = editable_table(self.result_headers, f"{self.title} results")
        self.results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.results)
        layout.addWidget(self.notice)
        self.refresh()

    def _button(self, layout, text, action):
        button = QPushButton(text)
        button.clicked.connect(lambda _c=False: action())
        layout.addWidget(button)

    def extra_buttons(self, layout):
        pass

    def add(self, name, values):
        add_row(self.grids[name], values)

    def rows(self, name):
        table = self.grids[name]
        fields = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
        return [list(r.values()) for r in table_rows(table, fields)]

    def refresh(self):
        for table in (*self.grids.values(), self.results):
            table.setRowCount(0)
        self.notice.setText("")
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        saved = load_state(CompanyStore(self.window.workspace.path)).get(self.group) or {}
        for name in self.grids:
            for values in saved.get(name, []):
                self.add(name, values)

    def save(self):
        workspace = self.window.workspace
        if workspace is None:
            return False
        try:
            services.require(workspace, "records")
            data = {name: self.rows(name) for name in self.grids}
            self.compute(data)  # refuse rows that cannot be worked out, so nothing bad is stored
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        update_group(CompanyStore(workspace.path), self.group, dict, lambda _current: (data, data))
        self.notice.setText("Saved in the company file.")
        return True

    def calculate(self):
        self.results.setRowCount(0)
        try:
            out = self.compute({name: self.rows(name) for name in self.grids})
        except ValueError as error:
            self.notice.setText(str(error))
            return
        for values in out:
            add_row(self.results, values)
        self.notice.setText("" if out else "Nothing to work out yet.")

    def compute(self, data):
        raise NotImplementedError


class OrdersPage(WorksheetPage):
    group, title = "orders", "Estimates and purchase orders"
    hint = ("Kind is estimate or purchase order. Neither posts anything. Select one row and Convert to make "
            "it an invoice (estimate) or a bill (purchase order) dated today.")
    tables = (("orders", "Order", ("Number", "Kind", "Customer or vendor", "Total", "Status")),)
    result_headers = ("Kind", "Open", "Open total")

    def extra_buttons(self, layout):
        self._button(layout, "Convert selected", self.convert_selected)

    def _order(self, row):
        number, kind, _party, total, status = row
        if not number or kind not in ("estimate", "purchase order"):
            raise ValueError("Every order needs a number, and a kind of estimate or purchase order.")
        cls = documents.Estimate if kind == "estimate" else documents.PurchaseOrder
        return cls(number, _party, _money(total, number), status or "draft")

    def compute(self, data):
        orders = [(row[1], self._order(row)) for row in data["orders"]]
        numbers = [o.document_id for _k, o in orders]
        if len(numbers) != len(set(numbers)):
            raise ValueError("Two orders have the same number.")
        out = []
        for kind in ("estimate", "purchase order"):
            open_ones = [o.total for k, o in orders if k == kind and o.status != "converted"]
            if any(k == kind for k, _o in orders):
                out.append((kind, len(open_ones), f"{sum(open_ones, Decimal('0')):.2f}"))
        return out

    def convert_selected(self):
        table = self.grids["orders"]
        selected = table.selectionModel().selectedRows()
        workspace = self.window.workspace
        if workspace is None or not selected:
            self.notice.setText("Select one order first.")
            return
        index = selected[0].row()
        row = [table.item(index, c).text().strip() for c in range(table.columnCount())]
        try:
            order = self._order(row)
            wanted = "customer" if row[1] == "estimate" else "vendor"
            party = next((p for p in services.list_parties(workspace)
                          if p["kind"] == wanted and p["name"].lower() == row[2].lower()), None)
            if party is None:
                raise ValueError(f"There is no {wanted} called {row[2]!r}. Add them first.")
            if not self.save():
                return
            if wanted == "customer":
                documents.convert_to_invoice(order, order.document_id, True)
            else:
                documents.convert_po_to_bill(order, order.document_id, True)
            services.create_document(workspace, "AR" if wanted == "customer" else "AP", party["id"],
                                     str(order.total), date.today().isoformat())
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        table.item(index, 4).setText("converted")
        self.save()
        self.notice.setText("Converted. See Invoices and bills.")


class MileagePage(WorksheetPage):
    group, title = "mileage", "Vehicles and mileage"
    hint = ("Purpose is business, personal, commuting or other. Trip miles must add up to the year's odometer "
            "readings. Enter the mileage rate and where it comes from; no rate is built in.")
    tables = (("vehicles", "Vehicle", ("Vehicle ID", "Description")),
              ("trips", "Trip", ("Trip ID", "Vehicle ID", "Date", "Miles", "Purpose", "Odometer start",
                                 "Odometer end")),
              ("years", "Year", ("Vehicle ID", "Year", "Odometer at start", "Odometer at end", "Rate per mile",
                                 "Rate source")))
    result_headers = ("Vehicle", "Year", "Business miles", "Business use %", "Mileage amount")

    def extra_buttons(self, layout):
        self._button(layout, "Post reimbursement...", self.reimbursement_requested)

    def reimbursement_requested(self):
        expense, ok = QInputDialog.getText(self, "Reimbursement", "Expense account:")
        if not ok:
            return
        paid_from, ok = QInputDialog.getText(self, "Reimbursement", "Paid from account:")
        if ok:
            self.post_reimbursement(expense, paid_from, date.today().isoformat())

    def post_reimbursement(self, expense, paid_from, posted_on):
        """Post each vehicle-year's mileage amount once."""
        workspace = self.window.workspace
        if workspace is None:
            return
        try:
            rows = self.compute({name: self.rows(name) for name in self.grids})
            posted = 0
            for vehicle, year, _miles, _pct, amount in rows:
                book_links.post_once(workspace, f"mileage|{vehicle}|{year}", posted_on,
                                     f"Mileage {vehicle} {year}", expense, paid_from, amount)
                posted += 1
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.notice.setText(f"Posted {posted} reimbursement(s).")

    def compute(self, data):
        log = vehicles.VehicleLog()
        for identity, description in data["vehicles"]:
            log = log.add_vehicle(identity, description)
        for trip, vehicle, day, miles, purpose, start, end in data["trips"]:
            log = log.add_trip({"trip_id": trip, "vehicle_id": vehicle, "trip_date": _day(day),
                                "miles": str(_money(miles, trip)), "purpose": purpose,
                                "odometer_start": _whole(start, trip), "odometer_end": _whole(end, trip)})
        out = []
        for vehicle, year, start, end, rate, source in data["years"]:
            report = vehicles.annual_vehicle_report(log, vehicle, _whole(year, "year"), _money(start, "start"),
                                                    _money(end, "end"), _money(rate, "rate"), source)
            out.append((vehicle, year, report["business_miles"], report["business_use_pct"],
                        report["mileage_amount"]))
        return out


class FundsPage(WorksheetPage):
    group, title = "funds", "Funds and HOA owners"
    hint = ("Restriction is " + ", ".join(funds.RESTRICTIONS) + ". Name a ledger account to take a fund's "
            "balance from your books. For HOA rows, kind is assessment or payment.")
    tables = (("funds", "Fund", ("Fund ID", "Name", "Restriction", "Ledger account")),
              ("lines", "Fund amount", ("Fund ID", "Amount")),
              ("reserves", "Reserve", ("Reserve ID", "Fund ID", "Amount", "Purpose")),
              ("owners", "Owner entry", ("Unit", "Kind", "Period or date", "Amount", "Reference")))
    result_headers = ("Fund or unit", "Balance", "Reserved", "Available or owed")

    def compute(self, data):
        definitions = [funds.FundDefinition(*row[:3]) for row in data["funds"]]
        lines = [funds.FundLine(f, _money(a, f)) for f, a in data["lines"]]
        lines += [funds.FundLine(row[0], book_links.balance(self.window.workspace, row[3]))
                  for row in data["funds"] if len(row) > 3 and row[3]]
        balances = funds.fund_balances(definitions, lines)
        check = funds.reserve_check(definitions, balances,
                                    [funds.Reserve(r, f, _money(a, r), why) for r, f, a, why in data["reserves"]])
        out = [(d.name, balances.by_fund[d.fund_id], check.reserved_by_fund[d.fund_id],
                check.available_by_fund[d.fund_id]) for d in definitions]
        ledger = hoa.OwnerLedger()
        for unit, kind, when, amount, reference in data["owners"]:
            if kind not in ("assessment", "payment"):
                raise ValueError(f"{unit}: kind must be assessment or payment")
            add = ledger.assess if kind == "assessment" else ledger.pay
            ledger = add(unit, _money(amount, unit), when, reference) if kind == "payment" \
                else add(unit, when, _money(amount, unit), reference)
        for unit in dict.fromkeys(e.unit for e in ledger.entries):
            out.append((f"Unit {unit}", ledger.balance(unit), "", max(ledger.balance(unit), Decimal("0"))))
        return out


class JobCostsPage(WorksheetPage):
    group, title = "job_costs", "Job costing"
    hint = "One row per cost. Figures are for review; nothing is posted."
    tables = (("costs", "Job cost", ("Job", "Category", "Amount")),)
    result_headers = ("Job", "Category", "Total")

    def extra_buttons(self, layout):
        self._button(layout, "Load from books", self.load_from_books)

    def load_from_books(self):
        """Replace the rows with costs from entries tagged [Job: name] in their description."""
        if self.window.workspace is None:
            return
        found = book_links.job_costs(self.window.workspace)
        if not found:
            self.notice.setText("No entries are tagged. Put [Job: name] in an expense entry's description.")
            return
        self.grids["costs"].setRowCount(0)
        for job, account, total in found:
            self.add("costs", [job, account, f"{total:.2f}"])
        self.calculate()

    def compute(self, data):
        ledger = job_costing.JobLedger()
        for job, category, amount in data["costs"]:
            ledger = ledger.add_cost(job, category, _money(amount, job))
        out = []
        for job in dict.fromkeys(j for j, _c, _a in ledger.entries):
            out += [(job, category, total) for category, total in ledger.by_category(job).items()]
            out.append((job, "All", ledger.job_total(job)))
        return out


class GroupCompaniesPage(WorksheetPage):
    group, title = "group_companies", "Group companies"
    hint = ("Amounts are debit positive. Each intercompany pair shares a link ID. Each company's balances "
            "and each elimination must sum to zero. The books of the companies are not changed.")
    tables = (("intercompany", "Intercompany entry", ("Company", "Other company", "Link ID", "Amount", "Date")),
              ("balances", "Company balance", ("Company", "Account", "Amount")),
              ("eliminations", "Elimination line", ("Elimination ID", "Account", "Amount", "Approved by")))
    result_headers = ("Item", "Detail", "Amount")

    def compute(self, data):
        matched = intercompany.match_intercompany(
            [intercompany.IcEntry(a, b, link, _money(amount, link), _day(day))
             for a, b, link, amount, day in data["intercompany"]])
        out = [(f"Link {link}", "matched", "") for link in matched.matched]
        out += [(f"Link {i.link_id}", f"{i.kind}: {i.detail}", i.difference) for i in matched.issues]
        books = {}
        for company, account, amount in data["balances"]:
            accounts = books.setdefault(company, {})
            accounts[account] = accounts.get(account, Decimal("0")) + _money(amount, account)
        grouped = {}
        for identity, account, amount, approver in data["eliminations"]:
            entry = grouped.setdefault(identity, ({}, approver))
            entry[0][account] = entry[0].get(account, Decimal("0")) + _money(amount, identity)
        eliminations = [intercompany.Elimination(k, adjustments, who, k)
                        for k, (adjustments, who) in grouped.items()]
        if books:
            combined = intercompany.consolidate(books, eliminations)
            out += [("Consolidated", account, total) for account, total in sorted(combined.balances.items())]
        return out


class CloseChecklistPage(WorksheetPage):
    group, title = "close_checklist", "Close checklist"
    hint = "Enter each period's tasks. Fill in who completed a task when it is done."
    tables = (("tasks", "Task", ("Period", "Task", "Completed by")),)
    result_headers = ("Period", "Still open", "Ready to close")

    def compute(self, data):
        periods = {}
        for period, task, who in data["tasks"]:
            if not period or not task:
                raise ValueError("Every task needs a period and a description.")
            periods.setdefault(period, []).append((task, who))
        out = []
        for period, tasks in periods.items():
            checklist = controls.ClosingChecklist(period, [t for t, _w in tasks])
            for task, who in tasks:
                if who:
                    checklist = checklist.complete(task, who)
            out.append((period, "; ".join(checklist.open_items()), "yes" if checklist.can_close() else "no"))
        return out


class AccrualsPage(WorksheetPage):
    group, title = "accruals", "Prepaid and accrual schedules"
    hint = ("Start month is YYYY-MM. Amounts are released evenly. Name the expense account and the prepaid or "
            "accrual account, then 'Post a month' posts that month's releases once.")
    tables = (("schedules", "Schedule", ("Name", "Amount", "Start month", "Months", "Expense account",
                                         "Balance sheet account")),)
    result_headers = ("Name", "Month", "Release")

    def compute(self, data):
        return [(name, row.period, f"{row.amount:.2f}") for name, amount, start, months, *_ in data["schedules"]
                for row in schedules.prepaid_schedule(_money(amount, name), start, _whole(months, name))]

    def extra_buttons(self, layout):
        self._button(layout, "Post a month...", self.month_requested)

    def month_requested(self):
        month, ok = QInputDialog.getText(self, "Post releases", "Month (YYYY-MM):",
                                         text=date.today().strftime("%Y-%m"))
        if ok:
            self.post_month(month.strip())

    def post_month(self, month):
        workspace = self.window.workspace
        if workspace is None:
            return
        posted, messages = 0, []
        for row in self.rows("schedules"):
            name, amount, start, months, expense, balance = (list(row) + [""] * 6)[:6]
            try:
                release = next((r for r in schedules.prepaid_schedule(_money(amount, name), start,
                                                                      _whole(months, name))
                                if r.period == month), None)
                if release is None:
                    continue
                if not expense or not balance:
                    raise ValueError("name both accounts first")
                book_links.post_once(workspace, f"accrual|{name}|{month}", f"{month}-01",
                                     f"{name} release {month}", expense, balance, release.amount)
                posted += 1
            except (ValueError, PermissionError) as error:
                messages.append(f"{name}: {error}")
        self.notice.setText(" ".join([f"Posted {posted} release(s)."] + messages))


class ForecastsPage(WorksheetPage):
    group, title = "forecasts", "Customer and vendor forecasts"
    hint = "Enter past monthly amounts. The forecast is their average; no growth is assumed."
    tables = (("history", "Past month", ("Customer or vendor", "Month", "Amount")),
              ("horizon", "Forecast length", ("Customer or vendor", "Months ahead")))
    result_headers = ("Customer or vendor", "Per month", "Total")

    def compute(self, data):
        history = {}
        for party, month, amount in data["history"]:
            history.setdefault(party, {})[month] = _money(amount, party)
        out = []
        for party, months in data["horizon"]:
            made = forecasts.forecast_from_inputs(party, history.get(party, {}), _whole(months, party))
            out.append((party, f"{made['monthly_forecast']:.2f}", f"{made['horizon_total']:.2f}"))
        return out


class WorkpapersPage(WorksheetPage):
    group, title = "workpapers", "Workpapers and review notes"
    hint = "One note per row. Fill in who resolved a note; keep resolved notes as the record."
    tables = (("notes", "Review note", ("Workpaper", "Author role", "Note", "Resolved by")),)
    result_headers = ("Workpaper", "Notes", "Open")

    def compute(self, data):
        log = workpapers.WorkpaperLog()
        for paper, role, text, resolver in data["notes"]:
            note = log.add_note(paper, role, text)
            if resolver:
                log.resolve(note.note_id, resolver)
        return [(paper, len(log.notes(paper)), sum(not n.resolved for n in log.notes(paper)))
                for paper in dict.fromkeys(row[0] for row in data["notes"])]


class LoanRatesPage(WorksheetPage):
    group, title = "loan_rates", "Variable-rate loans"
    hint = ("Payments a year can be 12, 4, 26, 52 and so on; rates are annual, as fractions (0.06 is 6%). The payment is worked out again "
            "at each rate change.")
    tables = (("loans", "Loan", ("Name", "Principal", "Starting rate", "Payments", "Payments a year")),
              ("changes", "Rate change", ("Name", "From payment", "New rate")))
    result_headers = ("Name", "No.", "Payment", "Interest", "Principal", "Balance")

    def compute(self, data):
        out = []
        for name, principal, rate, months, *rest in data["loans"]:
            changes = {_whole(month, name): str(_money(new, name))
                       for loan, month, new in data["changes"] if loan == name}
            for row in loans.variable_rate_schedule(str(_money(principal, name)), str(_money(rate, name)),
                                                    _whole(months, name), changes,
                                                    _whole(rest[0], name) if rest and rest[0] else 12):
                out.append((name, row.period, row.payment, row.interest, row.principal, row.closing_balance))
        return out


PAGES = {"loanrates": LoanRatesPage, "accruals": AccrualsPage, "forecasts": ForecastsPage, "workpapers": WorkpapersPage, "orders": OrdersPage, "mileage": MileagePage, "funds": FundsPage, "jobs": JobCostsPage,
         "group": GroupCompaniesPage, "close": CloseChecklistPage}

SAMPLE = {
    "loan_rates": {"loans": [["Test line", "12000.00", "0.06", "12", "12"]], "changes": [["Test line", "7", "0.09"]]},
    "accruals": {"schedules": [["Insurance", "1200.00", "2026-01", "12", "Operating expenses", "Operating bank"]]},
    "forecasts": {"history": [["Example Bakery (test)", "2026-10", "150.00"],
                              ["Example Bakery (test)", "2026-11", "250.00"]],
                  "horizon": [["Example Bakery (test)", "3"]]},
    "workpapers": {"notes": [["Bank", "manager", "Confirm statement balance", ""]]},
    "orders": {"orders": [["EST-1", "estimate", "Example Bakery (test)", "750.00", "draft"],
                          ["PO-1", "purchase order", "Placeholder Supplies (test)", "320.00", "draft"]]},
    "mileage": {"vehicles": [["VAN", "Test van"]],
                "trips": [["T1", "VAN", "2026-02-02", "40", "business", "1000", "1040"],
                          ["T2", "VAN", "2026-02-03", "10", "personal", "1040", "1050"]],
                "years": [["VAN", "2026", "1000", "1050", "0.50", "Test rate, not an official rate"]]},
    "funds": {"funds": [["OP", "Operating", "unrestricted", ""], ["RES", "Reserve", "temporarily_restricted", ""]],
              "lines": [["OP", "5000.00"], ["RES", "12000.00"]],
              "reserves": [["R1", "RES", "8000.00", "Roof replacement"]],
              "owners": [["101", "assessment", "2026-Q1", "300.00", "A1"],
                         ["101", "payment", "2026-02-01", "200.00", "P1"]]},
    "job_costs": {"costs": [["Job A", "labor", "400.00"], ["Job A", "materials", "250.00"]]},
    "group_companies": {
        "intercompany": [["North", "South", "L1", "500.00", "2026-03-31"],
                         ["South", "North", "L1", "-500.00", "2026-03-31"]],
        "balances": [["North", "Due from affiliate", "500.00"], ["North", "Equity", "-500.00"],
                     ["South", "Cash", "500.00"], ["South", "Due to affiliate", "-500.00"]],
        "eliminations": [["E1", "Due from affiliate", "-500.00", "Test approver"],
                         ["E1", "Due to affiliate", "500.00", "Test approver"]]},
    "close_checklist": {"tasks": [["2026-11", "Reconcile bank", "Test approver"],
                                  ["2026-11", "Review open bills", ""]]},
}
