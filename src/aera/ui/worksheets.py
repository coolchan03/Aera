"""Screens for estimates and purchase orders, mileage, funds and HOA owners, job costs, group companies
and the close checklist. Each keeps its rows in the company file and works results out with the existing
calculation modules. Only "Convert" creates anything outside the screen."""
from datetime import date
from decimal import Decimal

from pathlib import Path

from PySide6.QtWidgets import (QFileDialog, QMessageBox, QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QPushButton, QStyledItemDelegate, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import documents, schedules
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import book_links, services
from aera.ui import worksheet_logic as wl
from aera.ui.worksheet_logic import SAMPLE, _money, _whole  # noqa: F401
from aera.ui.party_credits import PartyCreditsSheet
from aera.ui.statement_reconcile_sheet import StatementReconcileSheet
from aera.ui.taxora_sheet import TaxoraSheet
from aera.ui.inventory_page import add_row, editable_table, table_rows


class PickList(QStyledItemDelegate):
    """Edits a cell with a list to pick from. Typing still works, and finds the entry that starts that way."""

    def __init__(self, page, name):
        super().__init__(page)
        self.page, self.name = page, name

    def _options(self, index):
        return self.page.choices(self.name).get(index.column())

    def createEditor(self, parent, option, index):
        options = self._options(index)
        if not options:
            return super().createEditor(parent, option, index)
        box = QComboBox(parent)
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.NoInsert)
        box.addItems(["", *options])
        box.setAccessibleName(self.page.grids[self.name].horizontalHeaderItem(index.column()).text())
        return box

    def setEditorData(self, editor, index):
        if isinstance(editor, QComboBox):
            editor.setCurrentText(index.data() or "")
            editor.lineEdit().selectAll()
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText().strip())
        else:
            super().setModelData(editor, model, index)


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
            table.setItemDelegate(PickList(self, name))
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

    def choices(self, name):
        """{column: values to pick from} for a table as it stands on screen."""
        if self.window.workspace is None:
            return {}
        return self.logic(self.window.workspace).choices(name, {n: self.rows(n) for n in self.grids})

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
            services.require(workspace, getattr(self.logic, "permission", "records"))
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

    def _show_converted(self, lines):
        """Write the converted quantities back to the lines table, matching rows by their first six columns."""
        grid = self.grids["lines"]
        waiting = [list(x) + [""] * 8 for x in lines]
        for r in range(grid.rowCount()):
            key = [grid.item(r, c).text().strip() if grid.item(r, c) else "" for c in range(6)]
            for line in waiting:
                if [str(v).strip() for v in line[:6]] == key:
                    for column in (6, 7):
                        item = grid.item(r, column)
                        if item is None:
                            item = QTableWidgetItem()
                            grid.setItem(r, column, item)
                        item.setText(str(line[column]))
                    waiting.remove(line)
                    break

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
            sheet = self.logic(workspace)
            data = {name: self.rows(name) for name in self.grids}
            take = sheet.take_lines(data, order.document_id)
            if take:
                if not self.save():
                    return
                done_row = list(row)
                sheet.convert_lines(data, order.document_id, done_row, party["id"],
                                    "AR" if wanted == "customer" else "AP", take)
                table.item(index, 4).setText(done_row[4])
                self._show_converted(data["lines"])
                self.save()
                self.notice.setText("Converted. See Invoices and bills.")
                return
            amount, done, status = sheet.next_part(row)
            if not self.save():
                return
            if wanted == "customer":
                documents.convert_to_invoice(order, order.document_id, True)
            else:
                documents.convert_po_to_bill(order, order.document_id, True)
            services.create_document(workspace, "AR" if wanted == "customer" else "AP", party["id"],
                                     str(amount), date.today().isoformat())
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        for column, value in ((4, status), (5, f"{done:.2f}"), (6, "")):
            table.item(index, column).setText(value)
        self.save()
        self.notice.setText("Converted. See Invoices and bills.")


class MileagePage(WorksheetPage):
    logic = wl.MileageSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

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


class OwnersPage(WorksheetPage):
    logic = wl.OwnersSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class LoanRatesPage(WorksheetPage):
    logic = wl.LoanRatesSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class SalesReceiptPage(WorksheetPage):
    logic = wl.SalesReceiptSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Record sales receipt...", "record", "Record this sale and post it to the ledger?"

    def extra_buttons(self, layout):
        self._button(layout, self.button, self.asked)

    def asked(self):
        if QMessageBox.question(self, self.title, self.question) == QMessageBox.Yes:
            self.run_action()

    def run_action(self):
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return
        try:
            message = getattr(self.logic(workspace), self.action)({name: self.rows(name) for name in self.grids})
        except (ValueError, PermissionError, RuntimeError) as error:
            self.notice.setText(str(error))
            return
        self.window.refresh_receivables()  # reloads the saved rows, which the action has updated
        self.notice.setText(message)


class FinanceChargePage(SalesReceiptPage):
    logic = wl.FinanceChargeSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Charge late customers...", "charge", "Add finance charge invoices and post them?"


class CopyDocumentPage(SalesReceiptPage):
    logic = wl.CopyDocumentSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Make the copy...", "make", "Create this copy and post it?"


class MemorizedPage(SalesReceiptPage):
    logic = wl.MemorizedSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Enter what is due...", "enter_due", "Create and post everything that is due?"


class PayBillsPage(SalesReceiptPage):
    logic = wl.PayBillsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Pay these bills...", "pay", "Record and post these payments?"


class WriteOffPage(SalesReceiptPage):
    logic = wl.WriteOffSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Write off...", "write", "Write this off and post it?"


class PaySalesTaxPage(SalesReceiptPage):
    logic = wl.PaySalesTaxSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Record the payment...", "pay", "Record and post this sales tax payment?"


class CancelReceiptPage(SalesReceiptPage):
    logic = wl.CancelReceiptSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Cancel the receipt...", "cancel", "Refund this receipt and reverse the sale?"


class DepositsPage(SalesReceiptPage):
    logic = wl.DepositsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Make the deposit...", "make", "Post this deposit?"


class BookDepreciationPage(SalesReceiptPage):
    logic = wl.BookDepreciationSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Post depreciation...", "post", "Post this depreciation to the ledger?"

    def extra_buttons(self, layout):
        self._button(layout, "Load assets", self.load_assets)
        super().extra_buttons(layout)

    def load_assets(self):
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return
        try:
            loaded = self.logic(workspace).from_books({name: self.rows(name) for name in self.grids})
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        for name, rows in loaded.items():
            self.grids[name].setRowCount(0)
            for values in rows:
                self.add(name, values)
        self.notice.setText("Loaded. Enter each useful life, then Post depreciation.")


class AssetDisposalPage(SalesReceiptPage):
    logic = wl.AssetDisposalSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Remove the asset...", "dispose", "Post this disposal to the ledger?"


class ReceivePaymentsPage(SalesReceiptPage):
    logic = wl.ReceivePaymentsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Record these payments...", "receive", "Record and post these payments?"


class OpeningBalancesPage(SalesReceiptPage):
    logic = wl.OpeningBalancesSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Enter opening balances...", "enter", "Post the opening balances?"


class SearchPage(WorksheetPage):
    logic = wl.SearchSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class BusinessInfoPage(WorksheetPage):
    logic = wl.BusinessInfoSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def extra_buttons(self, layout):
        self._button(layout, "Choose logo...", self.choose_logo)
        self._button(layout, "Remove logo", lambda: self.set_logo(b""))

    def choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Logo for printed documents", "", "Pictures (*.png *.jpg *.jpeg)")
        if path:
            self.set_logo(Path(path).read_bytes())

    def set_logo(self, data):
        from aera.ui import services
        try:
            services.set_logo(self.window.workspace, data)
        except (ValueError, PermissionError, OSError, RuntimeError) as error:
            self.notice.setText(str(error))
            return
        self.notice.setText("Logo saved. It prints on invoices and statements." if data else "Logo removed.")


class DiscountPage(SalesReceiptPage):
    logic = wl.DiscountSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    button, action, question = "Apply the discount...", "give", "Apply this discount and post it?"


class PriceLevelsPage(WorksheetPage):
    logic = wl.PriceLevelsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class ProductsPage(WorksheetPage):
    logic = wl.ProductsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class CreditLimitsPage(WorksheetPage):
    logic = wl.CreditLimitsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class PartyCreditsPage(SalesReceiptPage):
    logic = PartyCreditsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    ACTIONS = (("Record the credit...", "record", "Record this credit and post it?"),
               ("Use these credits...", "use", "Use these credits? Amounts going to a bank account are posted."),
               ("Undo a credit...", "undo", "Take this credit off its invoices or bills, or cancel it if it is unused?"))

    def extra_buttons(self, layout):
        row = QHBoxLayout()  # the three steps, on their own line
        for button, action, question in self.ACTIONS:
            self._button(row, button, lambda a=action, q=question: self.ask(a, q))
        row.addStretch(1)
        self.layout().addLayout(row)

    def ask(self, action, question):
        if QMessageBox.question(self, self.title, question) == QMessageBox.Yes:
            self.act(action)

    def act(self, action):
        self.action = action
        self.run_action()


class StatementReconcilePage(PartyCreditsPage):
    def __init__(self, window):
        super().__init__(window)
        self.grids["statement"].setMaximumHeight(76)  # one row; the room goes to the entries
        self.results.setMaximumHeight(130)
        self.layout().setStretchFactor(self.grids["items"], 1)
        self.grids["items"].setColumnHidden(0, True)  # an internal number
        self.grids["items"].itemChanged.connect(self.retotal)

    logic = StatementReconcileSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers
    ACTIONS = (("Finish...", "finish", "Mark the ticked entries reconciled and record this statement?"),
               ("Undo the last one...", "undo", "Undo the newest reconciliation of the account chosen above?"))

    def extra_buttons(self, layout):
        self._button(layout, "Tick or untick selected", self.tick_selected)
        self._button(layout, "Tick all or none", self.tick_all)
        super().extra_buttons(layout)

    def load_from_books(self, answer=""):
        self.filling = True  # one total at the end, not one for each cell
        try:
            super().load_from_books(answer)
        finally:
            self.filling = False

    def refresh(self):
        self.filling = True
        try:
            super().refresh()
        finally:
            self.filling = False

    def retotal(self, item):
        if item.column() == 4 and not self.filling:
            self.calculate()

    def _mark(self, rows):
        grid = self.grids["items"]
        self.filling = True
        try:
            for row, mark in rows:
                grid.item(row, 4).setText(mark)
        finally:
            self.filling = False
        self.calculate()

    def tick_selected(self):
        grid = self.grids["items"]
        rows = sorted({i.row() for i in grid.selectedIndexes()})
        if not rows:
            self.notice.setText("Select one or more entries first.")
            return
        mark = "" if all(grid.item(r, 4).text() for r in rows) else "yes"
        self._mark([(r, mark) for r in rows])

    def tick_all(self):
        try:
            rows = self.logic(self.window.workspace).tick_all({n: self.rows(n) for n in self.grids})["items"]
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self._mark([(r, row[4]) for r, row in enumerate(rows)])


class TaxoraPage(WorksheetPage):
    def __init__(self, window):
        super().__init__(window)
        # One short row of settings; the room goes to the accounts and the check.
        self.grids["settings"].setMaximumHeight(96)
        self.layout().setStretchFactor(self.grids["accounts"], 3)
        self.layout().setStretchFactor(self.results, 2)

    logic = TaxoraSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def extra_buttons(self, layout):
        self._button(layout, "Export file...", self.export_requested)
        self._button(layout, "Import adjustments...", self.import_requested)

    def export_requested(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        try:
            name, content, message = self.logic(self.window.workspace).export(
                {n: self.rows(n) for n in self.grids})
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not exported: {error}")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export for Taxora", name, "Taxora files (*.json)")
        if path:
            self.write_file(path, content, message)

    def write_file(self, path, content, message):
        try:
            Path(path).write_bytes(content)
        except OSError as error:
            self.notice.setText(f"Not exported: {error}")
            return
        self.notice.setText(message)

    def import_requested(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Adjustments from Taxora", "", "Taxora files (*.json)")
        if not path:
            return
        try:
            proposals, text = self.logic(self.window.workspace).read_adjustments(Path(path).read_bytes())
        except (ValueError, OSError) as error:
            self.notice.setText(f"Nothing was posted: {error}")
            return
        if QMessageBox.question(self, "Post these adjustments?", text) == QMessageBox.Yes:
            self.post_adjustments(proposals)

    def post_adjustments(self, proposals):
        try:
            self.notice.setText(self.logic(self.window.workspace).post_adjustments(proposals))
        except (ValueError, PermissionError, RuntimeError) as error:
            self.notice.setText(f"Nothing more was posted: {error}")


PAGES = {"statementreconcile": StatementReconcilePage, "partycredits": PartyCreditsPage, "taxora": TaxoraPage, "bookdepreciation": BookDepreciationPage, "assetdisposal": AssetDisposalPage, "paysalestax": PaySalesTaxPage, "cancelreceipt": CancelReceiptPage, "deposits": DepositsPage, "pricelevels": PriceLevelsPage, "products": ProductsPage, "creditlimits": CreditLimitsPage, "discount": DiscountPage, "receivepayments": ReceivePaymentsPage, "search": SearchPage, "businessinfo": BusinessInfoPage, "openingbalances": OpeningBalancesPage, "copydoc": CopyDocumentPage, "memorized": MemorizedPage, "paybills": PayBillsPage, "writeoff": WriteOffPage, "salesreceipt": SalesReceiptPage, "financecharge": FinanceChargePage, "loanrates": LoanRatesPage, "accruals": AccrualsPage, "forecasts": ForecastsPage, "workpapers": WorkpapersPage, "owners": OwnersPage, "orders": OrdersPage, "mileage": MileagePage, "funds": FundsPage, "jobs": JobCostsPage,
         "group": GroupCompaniesPage, "close": CloseChecklistPage}
