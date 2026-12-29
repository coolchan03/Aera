"""Screens for estimates and purchase orders, mileage, funds and HOA owners, job costs, group companies
and the close checklist. Each keeps its rows in the company file and works results out with the existing
calculation modules. Only "Convert" creates anything outside the screen."""
from datetime import date
from pathlib import Path
from decimal import Decimal

from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QInputDialog, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from aera import documents, schedules
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import book_links, services
from aera.ui import worksheet_logic as wl
from aera.ui.worksheet_logic import SAMPLE, _money, _whole  # noqa: F401
from aera.ui.inventory_page import add_row, editable_table, table_rows


class WorksheetPage(QWidget):
    """Editable tables saved together as one record group, with a results table."""
    group = title = hint = ""
    tables = ()  # (name, accessible title, column titles)
    result_headers = ()
    logic = None  # the worksheet_logic class that does the working out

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
        if self.logic.load_label:
            self._button(buttons, self.logic.load_label, self.load_requested)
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
            self.logic(workspace).before_save(data)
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
        return self.logic(self.window.workspace).compute(data)

    def load_requested(self):
        if not self.logic.load_ask:
            self.load_from_books()
            return
        answer, ok = QInputDialog.getText(self, self.logic.load_label, self.logic.load_ask + ":")
        if ok:
            self.load_from_books(answer)

    def load_from_books(self, answer=""):
        """Put the rows from the books on screen; Save keeps them."""
        if self.window.workspace is None:
            return
        try:
            data = {name: self.rows(name) for name in self.grids}
            loaded = self.logic(self.window.workspace).from_books(data, answer)
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        for name, rows in loaded.items():
            self.grids[name].setRowCount(0)
            for values in rows:
                self.add(name, list(values))
        self.calculate()
        if not self.notice.text():
            self.notice.setText("Loaded from your books. Press Save to keep the rows.")


class OrdersPage(WorksheetPage):
    logic = wl.OrdersSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def extra_buttons(self, layout):
        self._button(layout, "Convert selected", self.convert_selected)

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
            order = self.logic(self.window.workspace)._order(row)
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
    logic = wl.MileageSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def save(self):
        """Save worksheet rows without erasing evidence, expenses or claims kept in the mileage group."""
        workspace = self.window.workspace
        if workspace is None:
            return False
        try:
            services.require(workspace, "records")
            data = {name: self.rows(name) for name in self.grids}
            self.compute(data)
            self.logic(workspace).before_save(data)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        store = CompanyStore(workspace.path)
        preserved = dict(load_state(store).get(self.group) or {})
        preserved.update(data)
        update_group(store, self.group, dict, lambda _current: (preserved, preserved))
        self.notice.setText("Saved in the company file. Evidence, expenses and deduction claims were kept.")
        return True

    def extra_buttons(self, layout):
        for text, action in (("Add evidence...", self.evidence_requested),
                             ("Add expense...", self.expense_requested),
                             ("Verify evidence", self.verify_evidence),
                             ("Compare methods", self.compare_selected),
                             ("Claim mileage", lambda: self.claim_selected("mileage")),
                             ("Claim actual", lambda: self.claim_selected("actual")),
                             ("Tie out ledger", self.tie_out_selected),
                             ("Export annual report...", self.export_requested),
                             ("Post reimbursement...", self.reimbursement_requested)):
            self._button(layout, text, action)

    def _selected_year(self):
        table = self.grids["years"]
        row = table.currentRow()
        if row < 0:
            raise ValueError("Select a vehicle-year row first.")
        values = [table.item(row, c).text().strip() if table.item(row, c) else ""
                  for c in range(table.columnCount())]
        if len(values) < 6 or not all(values[:4]):
            raise ValueError("The selected vehicle-year row needs a vehicle, year, start and end odometer.")
        return {"vehicle_id": values[0], "year": _whole(values[1], "year"),
                "odometer_start": values[2], "odometer_end": values[3],
                "rate": values[4], "rate_source": values[5]}

    def add_evidence_file(self, file_path, kind="other", trip_id=None):
        """Attach one evidence file to the selected year, or to an explicit trip."""
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            data = Path(file_path).read_bytes()
            from aera import vehicle_records
            if trip_id:
                record = vehicle_records.add_evidence(CompanyStore(workspace.path), Path(file_path).name, data,
                                                      kind, trip_id=trip_id, added_by="desktop")
            else:
                selected = self._selected_year()
                record = vehicle_records.add_evidence(CompanyStore(workspace.path), Path(file_path).name, data,
                                                      kind, vehicle_id=selected["vehicle_id"],
                                                      year=selected["year"], added_by="desktop")
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Evidence not added: {error}")
            return None
        self.notice.setText(f"Evidence {record['evidence_id']} saved for "
                            f"{record.get('trip_id') or record.get('vehicle_id')}; SHA-256 {record['sha256'][:12]}...")
        return record

    def evidence_requested(self):
        if self.window.workspace is None:
            return
        try:
            selected = self._selected_year()
        except ValueError as error:
            self.notice.setText(str(error))
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Attach vehicle evidence", "", "All files (*.*)")
        if not path:
            return
        kind, ok = QInputDialog.getItem(self, "Evidence kind", "Kind:", list(self._evidence_kinds()), 0, False)
        if ok:
            self.add_evidence_file(path, kind)

    @staticmethod
    def _evidence_kinds():
        from aera.vehicle_records import EVIDENCE_KINDS
        return EVIDENCE_KINDS

    def verify_evidence(self):
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            from aera import vehicle_records
            count = vehicle_records.verify_all_evidence(CompanyStore(workspace.path))
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Evidence not verified: {error}")
            return None
        self.notice.setText(f"Verified {count} evidence file(s); all SHA-256 hashes match.")
        return count

    def add_expense_row(self, vehicle_id, expense_date, amount, account, description="", posting_id=None):
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            from aera import vehicle_records
            row = vehicle_records.add_expense(CompanyStore(workspace.path), vehicle_id, expense_date, amount,
                                              account, description, posting_id=posting_id)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Expense not recorded: {error}")
            return None
        self.notice.setText(f"Actual expense {row['expense_id']} saved for {vehicle_id}; nothing was posted.")
        return row

    def expense_requested(self):
        if self.window.workspace is None:
            return
        try:
            selected = self._selected_year()
        except ValueError as error:
            self.notice.setText(str(error))
            return
        values = []
        for title, label in (("Actual vehicle expense", "Date (YYYY-MM-DD)"),
                             ("Actual vehicle expense", "Amount"),
                             ("Actual vehicle expense", "Expense account (name or ID)"),
                             ("Actual vehicle expense", "Description (optional)")):
            text, ok = QInputDialog.getText(self, title, label + ":")
            if not ok:
                return
            values.append(text.strip())
        self.add_expense_row(selected["vehicle_id"], values[0], values[1], values[2], values[3])

    def compare_selected(self):
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            selected = self._selected_year()
            from aera import vehicle_records
            report = vehicle_records.compare_deductions(
                CompanyStore(workspace.path), selected["vehicle_id"], selected["year"],
                selected["odometer_start"], selected["odometer_end"], selected["rate"], selected["rate_source"])
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Methods not compared: {error}")
            return None
        claim = report.get("claimed_method") or "none claimed"
        self.notice.setText(f"{report['vehicle_id']} {report['year']}: mileage {report['mileage_amount']}, "
                            f"actual {report['actual_amount']} (higher: {report['higher']}); claim: {claim}. "
                            "Nothing was claimed.")
        return report

    def claim_selected(self, method="mileage", source=None):
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            selected = self._selected_year()
            from aera import vehicle_records
            store = CompanyStore(workspace.path)
            if method == "mileage":
                claim = vehicle_records.claim_mileage(
                    store, selected["vehicle_id"], selected["year"], selected["odometer_start"],
                    selected["odometer_end"], selected["rate"], selected["rate_source"])
            else:
                claim = vehicle_records.claim_actual(
                    store, selected["vehicle_id"], selected["year"], selected["odometer_start"],
                    selected["odometer_end"], source or selected["rate_source"])
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not claimed: {error}")
            return None
        self.notice.setText(f"Claimed the {claim['method']} method for {claim['vehicle_id']} {claim['year']}: "
                            f"{claim['amount']}. It cannot be changed later.")
        return claim

    def tie_out_selected(self):
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            selected = self._selected_year()
            from aera import vehicle_records
            report = vehicle_records.ledger_tie_out(CompanyStore(workspace.path),
                                                    selected["vehicle_id"], selected["year"])
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not tied out: {error}")
            return None
        state = "ties out" if report["ties"] else "does not tie out"
        self.notice.setText(f"{report['vehicle_id']} {report['year']} {state}: recorded {report['recorded_total']}, "
                            f"matched ledger {report['ledger_total']}, difference {report['difference']}; "
                            f"{len(report['unmatched_expenses'])} unmatched expense(s), "
                            f"{len(report['unmatched_ledger_lines'])} unmatched ledger line(s).")
        return report

    def export_report(self, fmt="csv", path=None, row=None):
        """Write an annual vehicle report to path; returns path or bytes. Nothing is posted."""
        workspace = self.window.workspace
        if workspace is None:
            return None
        try:
            table = self.grids["years"]
            target_row = table.currentRow() if row is None else row
            values = [table.item(target_row, c).text().strip() if table.item(target_row, c) else ""
                      for c in range(table.columnCount())] if target_row >= 0 else []
            if len(values) < 6:
                raise ValueError("Select a vehicle-year row first.")
            from aera import vehicle_records
            result = vehicle_records.export_annual_report(
                CompanyStore(workspace.path), values[0], _whole(values[1], "year"), values[2], values[3],
                values[4], values[5], fmt=fmt, path=None if path is None else str(path))
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Report not exported: {error}")
            return None
        self.notice.setText(f"Annual report exported ({fmt}) to {path}. Evidence hashes were verified.")
        return result

    def export_requested(self):
        if self.window.workspace is None:
            return
        fmt, ok = QInputDialog.getItem(self, "Export annual report", "Format:", ["csv", "pdf"], 0, False)
        if not ok:
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Export annual report", f"vehicle-report.{fmt}",
                                              f"{fmt.upper()} (*.{fmt})")
        if path:
            self.export_report(fmt, path)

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


class FundsPage(WorksheetPage):
    logic = wl.FundsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class JobCostsPage(WorksheetPage):
    logic = wl.JobCostsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class GroupCompaniesPage(WorksheetPage):
    logic = wl.GroupCompaniesSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def load_from_books(self, answer="", ask=None):
        """Load balances; a company with its own password or users is asked for its sign-in, which is used for
        this load only and never saved. ask(title, label, secret) answers the questions in tests."""
        ask = ask or self._ask
        credentials = {}
        for _attempt in range(10):
            sheet = self.logic(self.window.workspace)
            sheet.credentials = credentials
            try:
                loaded = sheet.from_books({name: self.rows(name) for name in self.grids}, answer)
            except (ValueError, PermissionError) as error:
                text = str(error)
                company = text.split(" has its own ")[0] if " has its own " in text else None
                if company is None or company in credentials:
                    self.notice.setText(text)
                    return
                if "own password" in text:
                    secret = ask(company, f"{company}'s company password", True)
                    if secret is None:
                        self.notice.setText(text)
                        return
                    credentials[company] = {"password": secret}
                else:
                    user = ask(company, f"Username in {company}", False)
                    secret = None if user is None else ask(company, f"Password for {user}", True)
                    if secret is None:
                        self.notice.setText(text)
                        return
                    credentials[company] = {"username": user, "user_password": secret}
                continue
            for name, rows in loaded.items():
                self.grids[name].setRowCount(0)
                for values in rows:
                    self.add(name, list(values))
            self.calculate()
            if not self.notice.text():
                self.notice.setText("Loaded from your books. Press Save to keep the rows.")
            return

    def _ask(self, title, label, secret):
        from PySide6.QtWidgets import QLineEdit
        text, ok = QInputDialog.getText(self, title, label + ":", QLineEdit.Password if secret else QLineEdit.Normal)
        return text if ok and text else None


class CloseChecklistPage(WorksheetPage):
    logic = wl.CloseChecklistSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class AccrualsPage(WorksheetPage):
    logic = wl.AccrualsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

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
    logic = wl.ForecastsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class WorkpapersPage(WorksheetPage):
    logic = wl.WorkpapersSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class LoanRatesPage(WorksheetPage):
    logic = wl.LoanRatesSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


PAGES = {"loanrates": LoanRatesPage, "accruals": AccrualsPage, "forecasts": ForecastsPage, "workpapers": WorkpapersPage, "orders": OrdersPage, "mileage": MileagePage, "funds": FundsPage, "jobs": JobCostsPage,
         "group": GroupCompaniesPage, "close": CloseChecklistPage}
