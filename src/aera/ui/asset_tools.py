"""Dialogs for leases, tax depreciation, property purchases, market values and the repair check.

The calculations are in aera.lease_accounting, aera.tax_depreciation, aera.assets and aera.ui.services;
these dialogs collect the inputs, show the results and post lease journals once. Nothing here decides
tax treatment on its own: missing or unsupported rules stay visible.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.plain_errors import plain
from aera.assets import PROPERTY_FIELDS, REPAIR_QUESTIONS, repair_text, review_repair
from aera.leases import LeaseInputs, LeaseRules, classify_lease
from aera.ui import entry_service, services


def _form_dialog(parent, title, fields, check=None):
    """A dialog with one line edit per (key, label, default); returns the dialog and its edits."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    form = QFormLayout(dialog)
    edits = {}
    for key, label, default in fields:
        edits[key] = QLineEdit(default)
        edits[key].setAccessibleName(label)
        form.addRow(label, edits[key])
    if check is not None:
        form.addRow("", check)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    return dialog, edits


def account_box(workspace, kinds, hint=""):
    box = QComboBox()
    box.addItem("Choose an account", "")
    for identity, name, kind in entry_service.accounts(workspace):
        if kind in kinds:
            box.addItem(name, identity)
    match = next((i for i in range(box.count()) if hint and hint in box.itemText(i).lower()), 0)
    box.setCurrentIndex(match)
    return box


def _table(headers, rows, name):
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAccessibleName(name)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.verticalHeader().hide()
    fill(table, rows)
    return table


def fill(table, rows):
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            table.setItem(r, c, item)
    table.resizeColumnsToContents()


# --- property purchase, market value, repair check ----------------------------------------------------------

class PropertyPurchaseDialog(QDialog):
    """Collect a property purchase and show how the price is shared between land and building."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Property purchase")
        self.resize(560, 520)
        form = QFormLayout(self)
        self.fields = {}
        for key, label, default in PROPERTY_FIELDS:
            edit = QLineEdit(default)
            edit.setAccessibleName(label)
            self.fields[key] = edit
            form.addRow(label, edit)
        self.preview_button = QPushButton("Preview split")
        self.preview_button.clicked.connect(self.preview)
        form.addRow(self.preview_button)
        self.preview_label = QLabel("Enter the price and the values on the allocation document, then preview.")
        self.preview_label.setWordWrap(True)
        form.addRow(self.preview_label)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {key: edit.text().strip() for key, edit in self.fields.items()}

    def preview(self):
        from aera.assets import split_purchase_price
        values = self.values()
        try:
            if not values["allocation_basis"]:
                raise ValueError("Say what the land and building values come from, such as the county assessment.")
            land_cost, building_cost = split_purchase_price(values["total_cost"], values["land_value"],
                                                             values["building_value"])
        except (ValueError, InvalidOperation) as error:
            self.preview_label.setText(f"Not checked: {error}")
            return None
        self.preview_label.setText(
            f"Building {values['building_id']}: {building_cost:,.2f}, depreciable. "
            f"Land {values['land_id']}: {land_cost:,.2f}, not depreciated. "
            f"Values come from: {values['allocation_basis']}. Nothing is posted to the ledger; "
            "both assets are saved in the asset register.")
        return land_cost, building_cost

    def accept(self):
        if self.preview() is not None:
            super().accept()


class MarketValueDialog(QDialog):
    """Recorded market values for one asset: history, a manual value and an optional quote provider."""

    def __init__(self, workspace, parent=None, asset_id=None, provider=None):
        super().__init__(parent)
        self.workspace = workspace
        self.provider = provider
        self.setWindowTitle("Market values")
        self.resize(900, 580)
        layout = QVBoxLayout(self)
        note_text = ("Aera ships no live quote service. Record a value from an appraiser, dealer or quote service. "
                     "Market values are information only and never change book or tax figures.")
        if provider is not None and getattr(provider, "name", None):
            note_text += f" Connected provider: {provider.name}."
        note = QLabel(note_text)
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        self.asset = QComboBox()
        self.asset.setAccessibleName("Asset")
        for asset in services.list_assets(workspace):
            self.asset.addItem(f"{asset.asset_id}: {asset.description}", asset.asset_id)
        if asset_id is not None:
            at = self.asset.findData(asset_id)
            if at >= 0:
                self.asset.setCurrentIndex(at)
        form.addRow("Asset", self.asset)
        self.as_of = QLineEdit(date.today().isoformat())
        self.value = QLineEdit()
        self.provider_edit = QLineEdit()
        self.source = QLineEdit()
        for label, widget in (("As of (YYYY-MM-DD)", self.as_of), ("Value", self.value),
                              ("From (appraiser, dealer, quote service)", self.provider_edit),
                              ("Reference", self.source)):
            widget.setAccessibleName(label)
            form.addRow(label, widget)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.record_button = QPushButton("Record market value")
        self.record_button.clicked.connect(lambda _checked=False: self.record())
        self.refresh_button = QPushButton("Refresh from connected provider")
        self.refresh_button.clicked.connect(lambda _checked=False: self.refresh_values())
        self.refresh_button.setEnabled(provider is not None)
        actions.addWidget(self.record_button)
        actions.addWidget(self.refresh_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.history = _table(["Asset", "As of", "Value", "Provider", "Source"], [], "Market value history")
        layout.addWidget(self.history, 1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.asset.currentIndexChanged.connect(lambda _index: self.reload())
        self.reload()

    def reload(self):
        from aera.assets import list_market_values
        from aera.storage import CompanyStore
        chosen = self.asset.currentData()
        rows = [r for r in list_market_values(CompanyStore(self.workspace.path)) if r.get("asset_id") == chosen]
        fill(self.history, [[r.get("asset_id", ""), r.get("as_of", ""), r.get("value", ""), r.get("provider", ""),
                             r.get("source", "")] for r in rows])

    def record(self, values=None):
        if values is None:
            values = {"as_of": self.as_of.text().strip(), "value": self.value.text().strip(),
                      "provider": self.provider_edit.text().strip(), "source": self.source.text().strip()}
        asset_id = self.asset.currentData() or values.get("asset_id", "")
        try:
            services.record_market_value(self.workspace, asset_id, as_of=values.get("as_of", ""),
                                         value=values.get("value", ""), source=values.get("source", ""),
                                         provider=values.get("provider", ""))
        except (ValueError, InvalidOperation) as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        self.reload()
        self.value.clear()
        self.notice.setText("Saved. Book and tax figures do not change.")
        return True

    def refresh_values(self, on=None):
        if self.provider is None:
            self.notice.setText("No quote provider is connected. Enter a value by hand.")
            return None
        on = on or self.as_of.text().strip() or date.today().isoformat()
        try:
            result = services.refresh_market_values(self.workspace, self.provider, on)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not refreshed: {error}")
            return None
        self.reload()
        text = (f"Recorded {len(result['recorded'])} market value(s) from "
                f"{getattr(self.provider, 'name', 'the provider')} as of {on}.")
        if result["no_quote"]:
            text += " No quote for: " + ", ".join(result["no_quote"]) + "."
        self.notice.setText(text)
        return result


REPAIR_DIALOG_QUESTIONS = (("per_invoice_or_item", "The amount is per invoice or per item"),
                            ("de_minimis_election", "The business has a de minimis safe harbor election for the year"))


class RepairCheckDialog(QDialog):
    """Review whether work may have to be capitalized, and record an improvement on an asset."""

    def __init__(self, workspace=None, parent=None, asset_id=None, on=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Repair or improvement?")
        self.resize(620, 560)
        form = QFormLayout(self)
        self.amount = QLineEdit()
        self.amount.setAccessibleName("Amount on the invoice")
        form.addRow("Amount on the invoice", self.amount)
        self.asset = QComboBox()
        self.asset.setAccessibleName("Asset this work is for")
        self.asset.addItem("No asset (just check)", "")
        if workspace is not None:
            for asset in services.list_assets(workspace):
                self.asset.addItem(f"{asset.asset_id}: {asset.description}", asset.asset_id)
            if asset_id is not None:
                at = self.asset.findData(asset_id)
                if at >= 0:
                    self.asset.setCurrentIndex(at)
        form.addRow("Asset (optional)", self.asset)
        self.on = QLineEdit(on or date.today().isoformat())
        self.on.setAccessibleName("Date (YYYY-MM-DD)")
        form.addRow("Date (YYYY-MM-DD)", self.on)
        self.checks = {}
        defaults_on = {key for key, _label in REPAIR_DIALOG_QUESTIONS}
        for key, label in (*REPAIR_QUESTIONS, *REPAIR_DIALOG_QUESTIONS):
            self.checks[key] = QCheckBox(label)
            self.checks[key].setChecked(key in defaults_on)
            form.addRow("", self.checks[key])
        self.improvement_id = QLineEdit()
        self.improvement_id.setAccessibleName("Improvement ID")
        self.improvement_id.setPlaceholderText("Given automatically if empty")
        form.addRow("Improvement ID (optional)", self.improvement_id)
        actions = QHBoxLayout()
        self.check_button = QPushButton("Check")
        self.check_button.clicked.connect(self.check)
        self.improve_button = QPushButton("Record as improvement")
        self.improve_button.clicked.connect(self.record_improvement)
        actions.addWidget(self.check_button)
        actions.addWidget(self.improve_button)
        form.addRow(actions)
        self.result = QLabel()
        self.result.setWordWrap(True)
        form.addRow(self.result)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        form.addRow(self.notice)

    def answers(self):
        return {key: box.isChecked() for key, box in self.checks.items()}

    def check(self):
        amount = self.amount.text().strip() or "0"
        try:
            result = review_repair(amount, **self.answers())
        except (ValueError, InvalidOperation) as error:
            self.result.setText(f"Not checked: {error}")
            return None
        self.result.setText(repair_text(amount, self.answers()))
        return result

    def record_improvement(self):
        from aera.assets import add_improvement
        if self.workspace is None:
            self.notice.setText("Open a company to record an improvement.")
            return False
        asset_id = self.asset.currentData()
        if not asset_id:
            self.notice.setText("Choose the asset this work improves.")
            return False
        try:
            amount = Decimal(self.amount.text().strip())
            on = self.on.text().strip()
            date.fromisoformat(on)
            asset = next((a for a in services.list_assets(self.workspace) if a.asset_id == asset_id), None)
            if asset is None:
                raise ValueError("That asset is not in this company.")
            improvement_id = self.improvement_id.text().strip() or f"IMP-{on}-{len(asset.improvements) + 1}"
            changed = add_improvement(asset, improvement_id, on, amount)
            services.save_asset(self.workspace, changed)
        except (ValueError, InvalidOperation) as error:
            self.notice.setText(f"Not recorded: {error}")
            return False
        self.notice.setText(f"Improvement {improvement_id} is recorded on {asset_id}. Cost basis is now "
                            f"{changed.cost_basis}. It is not posted to the ledger.")
        return True


# --- tax depreciation -----------------------------------------------------------------------------------------

def _attribute_key(attribute):
    return f"{attribute.asset_id}\t{attribute.jurisdiction}"


class TaxDepreciationDialog(QDialog):
    """Saved tax attributes, the tax-ready report and a book-versus-tax worksheet for one asset."""

    def __init__(self, workspace, parent=None, asset_id=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Tax depreciation")
        self.resize(1000, 680)
        self._attributes = []
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.asset = QComboBox()
        for asset in services.list_assets(workspace):
            if asset.depreciable:
                self.asset.addItem(f"{asset.asset_id}: {asset.description}", asset.asset_id)
        if asset_id is not None:
            at = self.asset.findData(asset_id)
            if at >= 0:
                self.asset.setCurrentIndex(at)
        self.jurisdiction = QLineEdit("US-federal")
        self.method = QComboBox()
        self.method.addItem("MACRS (IRS Publication 946)", "MACRS")
        self.method.addItem("Another method (enter its figures by hand)", "other")
        self.years = QComboBox()
        for value in ("3", "5", "7", "10", "15", "20", "27.5", "39"):
            self.years.addItem(f"{value} years", value)
        self.convention = QComboBox()
        for label, value in (("Chosen by the 40% test", ""), ("Half-year", "half_year"),
                             ("Mid-quarter", "mid_quarter"), ("Mid-month", "mid_month")):
            self.convention.addItem(label, value)
        self.section_179 = QLineEdit("0")
        self.bonus = QLineEdit("0")
        self.basis = QLineEdit()
        self.basis.setPlaceholderText("Empty = book cost basis from the asset register")
        self.disposed_on = QLineEdit()
        self.source = QLineEdit()
        self.year = QLineEdit(str(date.today().year))
        for label, widget in (("Asset", self.asset), ("Return", self.jurisdiction), ("Method", self.method),
                              ("Recovery period", self.years), ("Convention", self.convention),
                              ("Section 179", self.section_179), ("Special allowance %", self.bonus),
                              ("Tax basis (optional)", self.basis), ("Disposed of (YYYY-MM-DD)", self.disposed_on),
                              ("Source of these choices", self.source), ("Report year", self.year)):
            if isinstance(widget, QLineEdit):
                widget.setAccessibleName(label)
            form.addRow(label, widget)
        layout.addLayout(form)
        saved_row = QHBoxLayout()
        saved_row.addWidget(QLabel("Saved attribute"))
        self.saved = QComboBox()
        self.saved.setAccessibleName("Saved tax attribute")
        self.saved.currentIndexChanged.connect(self.load_saved)
        saved_row.addWidget(self.saved, 1)
        layout.addLayout(saved_row)
        buttons = QHBoxLayout()
        for label, handler in (("Save for this asset", self.save), ("Delete saved attribute", self.delete_saved),
                               ("Show the report", self.report), ("Show book vs tax", self.book_vs_tax)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.tabs = QTabWidget()
        self.attributes_table = _table(
            ["Asset", "Return", "Method", "Recovery", "Convention", "Section 179", "Allowance %", "Disposed", "Source"],
            [], "Saved tax attributes")
        self.table = _table(["Asset", "Amount", "Source", "Note"], [], "Tax depreciation report")
        self.book_tab = QWidget()
        book_layout = QVBoxLayout(self.book_tab)
        book_note = QLabel("Book depreciation is straight-line on the asset's business basis (cost plus improvements "
                           "times business use %). Aera computes no other book method. Worksheet only; nothing is "
                           "posted, and tax treatment belongs to your tax adviser.")
        book_note.setWordWrap(True)
        book_layout.addWidget(book_note)
        book_inputs = QHBoxLayout()
        book_inputs.addWidget(QLabel("Book useful life (years)"))
        self.book_life = QLineEdit()
        self.book_life.setAccessibleName("Book useful life in years")
        self.book_life.setPlaceholderText("e.g. 5")
        book_inputs.addWidget(self.book_life)
        book_inputs.addWidget(QLabel("Salvage value"))
        self.book_salvage = QLineEdit("0")
        self.book_salvage.setAccessibleName("Book salvage value")
        book_inputs.addWidget(self.book_salvage)
        book_inputs.addStretch(1)
        book_layout.addLayout(book_inputs)
        self.schedule_table = _table(["Year", "Book straight-line", "Tax MACRS", "Tax minus book", "Note"],
                                      [], "Book vs tax depreciation")
        book_layout.addWidget(self.schedule_table)
        self.tabs.addTab(self.attributes_table, "Saved attributes")
        self.tabs.addTab(self.table, "Tax report")
        self.tabs.addTab(self.book_tab, "Book vs tax")
        layout.addWidget(self.tabs, 1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.reload_saved()

    def reload_saved(self, select=None):
        self._attributes = services.list_tax_attributes(self.workspace)
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItem("New attribute (not loaded)", None)
        for attribute in self._attributes:
            self.saved.addItem(f"{attribute.asset_id} - {attribute.jurisdiction} ({attribute.method})",
                               _attribute_key(attribute))
        if select is not None:
            at = self.saved.findData(select)
            if at >= 0:
                self.saved.setCurrentIndex(at)
        self.saved.blockSignals(False)
        fill(self.attributes_table, [
            [a.asset_id, a.jurisdiction, a.method, "" if a.recovery_years is None else a.recovery_years,
             a.convention, a.section_179, a.bonus_percent, a.disposed_on, a.source] for a in self._attributes])
        self.attributes_table.resizeColumnsToContents()

    def load_saved(self, _index=0):
        key = self.saved.currentData()
        if not key:
            return
        attribute = next((a for a in self._attributes if _attribute_key(a) == key), None)
        if attribute is None:
            return
        at = self.asset.findData(attribute.asset_id)
        if at >= 0:
            self.asset.setCurrentIndex(at)
        self.jurisdiction.setText(attribute.jurisdiction)
        self.method.setCurrentIndex(self.method.findData(attribute.method))
        years = "" if attribute.recovery_years is None else str(attribute.recovery_years)
        at = self.years.findData(years) if years else -1
        self.years.setCurrentIndex(at if at >= 0 else 0)
        self.convention.setCurrentIndex(self.convention.findData(attribute.convention))
        self.section_179.setText(str(attribute.section_179))
        self.bonus.setText(str(attribute.bonus_percent))
        self.basis.setText("" if attribute.basis is None else str(attribute.basis))
        self.disposed_on.setText(attribute.disposed_on)
        self.source.setText(attribute.source)
        self.notice.setText("Loaded the saved attribute. Save to replace it, or change the fields for a new one.")

    def attribute(self):
        from aera.tax_depreciation import TaxAttribute
        years = self.years.currentData()
        basis_text = self.basis.text().strip()
        try:
            return TaxAttribute(self.asset.currentData() or "", self.jurisdiction.text().strip(),
                                self.method.currentData(), self.source.text().strip(),
                                (years if years == "27.5" else int(years)) if self.method.currentData() == "MACRS"
                                else None,
                                self.convention.currentData(), Decimal(self.section_179.text().strip() or "0"),
                                Decimal(self.bonus.text().strip() or "0"),
                                Decimal(basis_text) if basis_text else None, self.disposed_on.text().strip())
        except InvalidOperation:
            raise ValueError("Section 179, the special allowance and the tax basis must be numbers.") from None

    def save(self):
        try:
            attribute = self.attribute()
            services.save_tax_attribute(self.workspace, attribute)
        except ValueError as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        self.reload_saved(select=_attribute_key(attribute))
        self.notice.setText("Saved.")
        return True

    def delete_saved(self):
        key = self.saved.currentData()
        if not key:
            self.notice.setText("Choose a saved tax attribute first.")
            return False
        asset_id, jurisdiction = key.split("\t", 1)
        try:
            services.delete_tax_attribute(self.workspace, asset_id, jurisdiction)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not deleted: {error}")
            return False
        self.reload_saved()
        self.notice.setText("Deleted.")
        return True

    def report(self):
        try:
            result = services.tax_depreciation_report(self.workspace, int(self.year.text().strip()),
                                                      self.jurisdiction.text().strip())
        except ValueError as error:
            self.notice.setText(f"No report: {error}")
            return None
        fill(self.table, [[l["asset_id"], l["amount"], l["source"], l.get("note", "")] for l in result["lines"]])
        missing = f" Missing: {', '.join(result['missing'])}." if result["missing"] else ""
        self.notice.setText(f"Total {result['total']:,.2f}.{missing}")
        self.tabs.setCurrentWidget(self.table)
        return result

    def book_vs_tax(self):
        from aera.depreciation import straight_line_schedule
        from aera.tax_depreciation import asset_tax_years
        fill(self.schedule_table, [])
        asset_id = self.asset.currentData()
        assets = services.list_assets(self.workspace)
        asset = next((a for a in assets if a.asset_id == asset_id), None)
        if asset is None:
            self.notice.setText("Choose a depreciable asset first.")
            return None
        attributes = services.list_tax_attributes(self.workspace)
        jurisdiction = self.jurisdiction.text().strip()
        attribute = next((a for a in attributes
                          if a.asset_id == asset.asset_id and a.jurisdiction == jurisdiction), None)
        if attribute is None:
            self.notice.setText("Save the tax attribute for this asset and return first.")
            return None
        placed_year = date.fromisoformat(asset.placed_in_service).year
        try:
            life = int(self.book_life.text().strip())
        except ValueError:
            self.notice.setText("No book schedule: enter the book useful life in whole years.")
            return None
        try:
            if asset.business_basis <= 0:
                raise ValueError("The asset has no positive business basis.")
            if life <= 0:
                raise ValueError("The book useful life must be a whole number above zero.")
            salvage = Decimal(self.book_salvage.text().strip() or "0")
            disposed_in = None
            if attribute.disposed_on:
                disposal_year = date.fromisoformat(attribute.disposed_on).year
                if disposal_year < placed_year:
                    raise ValueError("The disposal date is before the asset was placed in service.")
                disposed_in = disposal_year - placed_year + 1
            book_rows = straight_line_schedule(asset.business_basis, salvage, life, disposed_in_year=disposed_in)
        except (ValueError, InvalidOperation) as error:
            self.notice.setText(f"No book schedule: {error}")
            return None
        tax = asset_tax_years(asset, attribute, attributes, assets)
        if tax["missing"]:
            self.notice.setText(f"No tax schedule: {tax['missing']}")
            return None
        book = {placed_year + index: row.amount for index, row in enumerate(book_rows)}
        tax_by_year = {row["tax_year"]: row for row in tax["years"]}
        if not tax_by_year:
            self.notice.setText("No tax schedule: the attribute has no tax years.")
            return None
        last_tax_year = max(tax_by_year)
        rows = []
        for year in sorted(set(book) | set(tax_by_year)):
            book_amount = book.get(year, Decimal("0.00"))
            tax_row = tax_by_year.get(year)
            if tax_row is None:
                tax_amount, note = Decimal("0.00"), "After the tax recovery period."
            elif tax_row["amount"] is None:
                rows.append([year, f"{book_amount:,.2f}", "Missing", "", tax_row["note"]])
                continue
            else:
                tax_amount, note = tax_row["amount"], tax_row["note"]
            rows.append([year, f"{book_amount:,.2f}", f"{tax_amount:,.2f}", f"{tax_amount - book_amount:,.2f}", note])
        fill(self.schedule_table, rows)
        self.tabs.setCurrentWidget(self.book_tab)
        self.notice.setText(f"Book vs tax worksheet for {asset.asset_id} ({jurisdiction}) through {last_tax_year}. "
                            "Nothing is posted.")
        return rows


# --- leases --------------------------------------------------------------------------------------------------

LEASE_JOURNAL_ROLES = (("right_of_use", "Right-of-use asset", ("ASSET",), "right"),
                       ("liability", "Lease liability", ("LIABILITY",), "lease"),
                       ("cash", "Paid from", ("BANK", "CASH", "CREDIT"), "bank"),
                       ("expense", "Lease expense", ("EXPENSE",), "lease"),
                       ("gain", "Gain account", ("INCOME",), "gain"),
                       ("loss", "Loss account", ("EXPENSE",), "loss"))

LEASE_POLICY_LABELS = {"asc842_operating": "ASC 842 operating lease",
                       "short_term_straight_line": "Short-term lease (straight-line rent)"}


def lease_from_values(values):
    """Build a LeaseAccounting from form values; raises ValueError naming a bad field."""
    from aera.lease_accounting import LeaseAccounting
    values = dict(values)
    try:
        months = int(str(values.get("months", "")).strip())
        commencement = date.fromisoformat(str(values.get("commencement", "")).strip())
    except ValueError:
        raise ValueError("Enter the start date as YYYY-MM-DD and the months as a whole number.") from None
    policy = values.get("policy") or "asc842_operating"
    short = policy == "short_term_straight_line"
    return LeaseAccounting(
        lease_id=str(values.get("lease_id", "")).strip(), policy=policy, commencement=commencement,
        payments=(str(values.get("payment", "")),) * months, timing=values.get("timing") or "arrears",
        annual_rate_percent=None if short else str(values.get("rate", "")),
        source_id=str(values.get("source", "")).strip(), approved_by=str(values.get("approved_by", "")).strip())


class NewLeaseDialog(QDialog):
    """Collect the lease terms used by aera.lease_accounting."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New lease")
        self.resize(520, 420)
        form = QFormLayout(self)
        self.lease_id = QLineEdit()
        self.commencement = QLineEdit()
        self.months = QLineEdit("12")
        self.payment = QLineEdit()
        self.rate = QLineEdit()
        self.policy = QComboBox()
        self.policy.addItem("ASC 842 operating lease", "asc842_operating")
        self.policy.addItem("Short-term lease election (12 months or less)", "short_term_straight_line")
        self.timing = QComboBox()
        self.timing.addItem("In arrears (end of month)", "arrears")
        self.timing.addItem("In advance (start of month)", "advance")
        self.source = QLineEdit()
        self.approved_by = QLineEdit()
        for label, widget in (("Lease ID", self.lease_id), ("Starts (YYYY-MM-DD)", self.commencement),
                              ("Months", self.months), ("Monthly payment", self.payment),
                              ("Treatment", self.policy), ("Annual discount rate % (not for short-term)", self.rate),
                              ("Paid", self.timing), ("Lease document", self.source),
                              ("Treatment approved by", self.approved_by)):
            widget.setAccessibleName(label)
            form.addRow(label, widget)
        self.policy.currentIndexChanged.connect(self._policy_changed)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _policy_changed(self, _index=0):
        self.rate.setEnabled(self.policy.currentData() != "short_term_straight_line")

    def values(self):
        return {"lease_id": self.lease_id.text().strip(), "commencement": self.commencement.text().strip(),
                "months": self.months.text().strip(), "payment": self.payment.text().strip(),
                "policy": self.policy.currentData(), "rate": self.rate.text().strip(),
                "timing": self.timing.currentData(), "source": self.source.text().strip(),
                "approved_by": self.approved_by.text().strip()}

    def lease(self):
        return lease_from_values(self.values())


class LeaseClassificationDialog(QDialog):
    """Classify a lease with caller-supplied rules; finance leases are refused, not computed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Classify a lease")
        self.resize(560, 480)
        form = QFormLayout(self)
        self.lease_id = QLineEdit("lease")
        self.term_months = QLineEdit()
        self.economic_life = QLineEdit()
        self.pv = QLineEdit()
        self.fair_value = QLineEdit()
        self.rule_reference = QLineEdit()
        self.term_threshold = QLineEdit()
        self.pv_threshold = QLineEdit()
        for label, widget in (("Lease ID", self.lease_id), ("Term (months)", self.term_months),
                              ("Economic life (months)", self.economic_life),
                              ("Present value of payments", self.pv), ("Fair value", self.fair_value),
                              ("Rule reference (policy memo)", self.rule_reference),
                              ("Term threshold (fraction)", self.term_threshold),
                              ("Present-value threshold (fraction)", self.pv_threshold)):
            widget.setAccessibleName(label)
            form.addRow(label, widget)
        self.transfers = QCheckBox("Ownership transfers at the end of the term")
        self.purchase_option = QCheckBox("Purchase option is reasonably certain to be taken")
        form.addRow("", self.transfers)
        form.addRow("", self.purchase_option)
        self.classify_button = QPushButton("Classify")
        self.classify_button.clicked.connect(self.classify)
        form.addRow(self.classify_button)
        self.result = QLabel()
        self.result.setWordWrap(True)
        form.addRow(self.result)

    def classify(self):
        try:
            inputs = LeaseInputs(
                lease_id=self.lease_id.text().strip() or "lease",
                term_months=int(self.term_months.text().strip()),
                economic_life_months=int(self.economic_life.text().strip()),
                pv_of_payments=Decimal(self.pv.text().strip()),
                fair_value=Decimal(self.fair_value.text().strip()),
                transfers_ownership=self.transfers.isChecked(),
                purchase_option_reasonably_certain=self.purchase_option.isChecked())
            rules = LeaseRules(self.rule_reference.text().strip(), Decimal(self.term_threshold.text().strip()),
                               Decimal(self.pv_threshold.text().strip()))
            result = classify_lease(inputs, rules)
        except (ValueError, InvalidOperation) as error:
            self.result.setText(f"Not classified: {plain(error)}")
            return None
        criteria = ", ".join(result.criteria_met) if result.criteria_met else "none"
        text = f"{result.classification.capitalize()} lease under {result.rule_reference}. Criteria met: {criteria}."
        if result.classification == "finance":
            text += " Aera does not compute finance lease accounting; it will not save a finance lease as supported."
        else:
            text += " Aera computes the operating lease schedule (ASC 842 operating) when you add it."
        self.result.setText(text)
        return result


class LeasesDialog(QDialog):
    """Saved leases: terms, schedule, changes, book-versus-tax worksheet and journals posted once."""

    def __init__(self, workspace, parent=None, lease_id=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Leases")
        self.resize(1080, 740)
        self.rows = []
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.lease = QComboBox()
        self.lease.setAccessibleName("Lease")
        self.lease.currentIndexChanged.connect(self.refresh)
        top.addWidget(QLabel("Lease"))
        top.addWidget(self.lease, 1)
        add = QPushButton("New lease")
        add.clicked.connect(lambda _checked=False: self.new_lease())
        top.addWidget(add)
        self.classify_button = QPushButton("Classify a lease")
        self.classify_button.clicked.connect(lambda _checked=False: self.classify_lease())
        top.addWidget(self.classify_button)
        layout.addLayout(top)
        self.details = QLabel()
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.tabs = QTabWidget()
        self.table = _table(["Month", "Due", "Payment", "Interest", "Lease cost", "Liability", "Right of use",
                             "Paid", "In the books", "Bank record"], [], "Lease schedule")
        self.tabs.addTab(self.table, "Schedule")
        self.tax_tab = QWidget()
        tax_layout = QVBoxLayout(self.tax_tab)
        tax_note = QLabel("Book lease cost beside cash rent paid. Worksheet only: Aera does not decide tax "
                          "deductibility or post tax entries.")
        tax_note.setWordWrap(True)
        tax_layout.addWidget(tax_note)
        self.tax_table = _table(["Month", "Due", "Book lease cost", "Cash rent", "Difference",
                                 "Cumulative difference"], [], "Book vs tax lease worksheet")
        tax_layout.addWidget(self.tax_table)
        self.tabs.addTab(self.tax_tab, "Book vs tax")
        self.activity_tab = QWidget()
        activity_layout = QVBoxLayout(self.activity_tab)
        self.activity_table = _table(["Event", "Effective / date", "Terms", "Source", "Reason / approved by"],
                                     [], "Lease terms and changes")
        activity_layout.addWidget(self.activity_table)
        self.tabs.addTab(self.activity_tab, "Terms and changes")
        layout.addWidget(self.tabs, 1)
        form = QFormLayout()
        self.accounts = {}
        for role, label, kinds, hint in LEASE_JOURNAL_ROLES:
            self.accounts[role] = account_box(workspace, kinds, hint)
            self.accounts[role].setAccessibleName(label)
            form.addRow(label, self.accounts[role])
        self.paid_on = QLineEdit()
        self.paid_on.setAccessibleName("Date paid")
        self.source = QLineEdit()
        self.source.setAccessibleName("Bank record")
        form.addRow("Date paid (YYYY-MM-DD)", self.paid_on)
        form.addRow("Bank record", self.source)
        layout.addLayout(form)
        primary = QHBoxLayout()
        for label, handler in (("Record payment", self.record_payment),
                               ("Post commencement", self.post_commencement),
                               ("Post payment entry", self.post_payment), ("Post month's cost", self.post_cost),
                               ("Tie out to the ledger", self.tie_out), ("Preview journal", self.preview)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            primary.addWidget(button)
        layout.addLayout(primary)
        secondary = QHBoxLayout()
        for label, handler in (("Post remeasurement", self.post_remeasurement),
                               ("Post termination", self.post_termination), ("Modify lease", self.modify_lease),
                               ("End lease", self.terminate_lease)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            secondary.addWidget(button)
        layout.addLayout(secondary)
        self.preview_label = QLabel()
        self.preview_label.setWordWrap(True)
        self.preview_label.setAccessibleName("Journal preview")
        layout.addWidget(self.preview_label)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.reload(select=lease_id)

    def reload(self, select=None):
        self.lease.blockSignals(True)
        self.lease.clear()
        for lease in services.list_leases(self.workspace):
            self.lease.addItem(f"{lease.lease_id} ({lease.policy.replace('_', ' ')})", lease.lease_id)
        if select is not None:
            at = self.lease.findData(select)
            if at >= 0:
                self.lease.setCurrentIndex(at)
        self.lease.blockSignals(False)
        self.refresh()

    def _current_lease(self):
        lease_id = self.lease.currentData()
        if not lease_id:
            return None
        return next((lease for lease in services.list_leases(self.workspace) if lease.lease_id == lease_id), None)

    def refresh(self):
        from aera.lease_accounting import book_tax_worksheet
        self.preview_label.setText("")
        lease = self._current_lease()
        if lease is None:
            self.rows = []
            fill(self.table, [])
            fill(self.tax_table, [])
            fill(self.activity_table, [])
            self.details.setText("No lease saved yet. Choose New lease to add the terms.")
            return
        payload = lease.to_payload()
        self.rows = services.lease_schedule(self.workspace, lease.lease_id)
        sources = {item["period"]: item["source_id"] for item in lease.payments_made()}
        fill(self.table, [[r["period"], r["due_date"].isoformat(), r["payment"], r["interest"], r["lease_cost"],
                           r["liability"], r["right_of_use"], r["paid_on"] or "",
                           ", ".join(k for k, done in (("payment", r["payment_posted"]), ("cost", r["cost_posted"]))
                                     if done), sources.get(r["period"], "")] for r in self.rows])
        fill(self.tax_table, [[r["period"], r["due_date"].isoformat(), f"{Decimal(r['book_cost']):,.2f}",
                               f"{Decimal(r['cash_rent']):,.2f}", f"{Decimal(r['difference']):,.2f}",
                               f"{Decimal(r['cumulative_difference']):,.2f}"] for r in book_tax_worksheet(lease)])
        activity = [("Original terms", payload["commencement"],
                     f"{len(payload['payments'])} month(s) at " + " / ".join(dict.fromkeys(payload["payments"]))
                     + f", paid in {payload['timing']}", payload["source_id"],
                     f"Approved by {payload['approved_by']}")]
        for change in lease.modifications:
            activity.append(("Modification", change["effective_on"].isoformat(),
                             f"month {change['from_period']} onward: " + " / ".join(change["payments"]),
                             change["source_id"], f"{change['reason']} (approved by {change['approved_by']})"))
        for paid in lease.payments_made():
            activity.append(("Payment", paid["paid_on"], f"month {paid['period']}: {paid['amount']}",
                             paid["source_id"], ""))
        ended = lease.termination
        if ended is not None:
            activity.append(("Termination", ended["terminated_on"].isoformat(),
                             f"after month {ended['after_period']}; penalty {ended['penalty']}; "
                             f"gain or loss {ended['gain_or_loss']}", ended["source_id"], ended["reason"]))
        fill(self.activity_table, activity)
        details = (f"{LEASE_POLICY_LABELS.get(lease.policy, lease.policy)}. Starts {lease.commencement.isoformat()}; "
                   f"{len(payload['payments'])} month(s), paid in {payload['timing']}. "
                   f"Source: {payload['source_id']}; approved by {payload['approved_by']}.")
        if ended is not None:
            details += f" Ended after month {ended['after_period']}: {ended['reason']}."
        self.details.setText(details)
        waiting = next((i for i, r in enumerate(self.rows) if not r["cost_posted"]), None)
        if waiting is not None:
            self.table.selectRow(waiting)

    def new_lease(self, values=None):
        try:
            if values is None:
                dialog = NewLeaseDialog(self)
                if dialog.exec() != QDialog.Accepted:
                    return False
                lease = dialog.lease()
            else:
                lease = lease_from_values(values)
            services.save_new_lease(self.workspace, lease)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        self.reload(select=lease.lease_id)
        self.tabs.setCurrentWidget(self.table)
        self.notice.setText("Saved.")
        return True

    def modify_lease(self, values=None):
        lease = self._current_lease()
        if lease is None:
            self.notice.setText("Choose a lease first.")
            return False
        if values is None:
            waiting = next((r["period"] for r in self.rows if not r["cost_posted"]), len(self.rows) or 1)
            dialog, edits = _form_dialog(self, "Modify lease", (
                ("effective_period", "Change starts after month (completed months)", str(waiting)),
                ("payment", "Monthly payment from then", self.rows[0]["payment"] if self.rows else ""),
                ("months", "Number of months from then", str(max(1, len(self.rows) - waiting))),
                ("rate", "Annual discount rate % (not for short-term)", lease.to_payload()["annual_rate_percent"]),
                ("source", "Amendment document", ""), ("reason", "Reason", ""), ("approved_by", "Approved by", "")))
            if dialog.exec() != QDialog.Accepted:
                return False
            values = {key: edit.text().strip() for key, edit in edits.items()}
        try:
            effective = int(str(values.get("effective_period", "")).strip())
            months = int(str(values.get("months", "") or (len(self.rows) - effective)).strip())
            payments = (str(values.get("payment", "")),) * months
            rate = None if lease.policy == "short_term_straight_line" else str(values.get("rate", ""))
            services.modify_lease(self.workspace, lease.lease_id, effective_period=effective, payments=payments,
                                  annual_rate_percent=rate, source_id=str(values.get("source", "")),
                                  reason=str(values.get("reason", "")), approved_by=str(values.get("approved_by", "")))
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not changed: {error}")
            return False
        changed = self._current_lease()
        self.refresh()
        remeasure = next((m for m in changed.schedule()["measurements"][1:] if m["period"] == effective), None)
        text = f"Lease changed after month {effective}; new terms begin at month {effective + 1}."
        if remeasure is not None:
            text += (f" The liability was remeasured by {remeasure['adjustment']}; "
                     f"post remeasurement:{effective} to record it.")
        self.notice.setText(text)
        return True

    def terminate_lease(self, values=None):
        lease = self._current_lease()
        if lease is None:
            self.notice.setText("Choose a lease first.")
            return False
        if values is None:
            dialog, edits = _form_dialog(self, "End lease", (
                ("after_period", "Ends after month (1-based)", str(max(1, len(self.rows) - 1))),
                ("penalty", "Termination penalty", "0"), ("source", "Ending document", ""),
                ("reason", "Reason", "")))
            if dialog.exec() != QDialog.Accepted:
                return False
            values = {key: edit.text().strip() for key, edit in edits.items()}
        try:
            after = int(str(values.get("after_period", "")).strip())
            services.terminate_lease(self.workspace, lease.lease_id, after_period=after,
                                     penalty=str(values.get("penalty", "0") or "0"),
                                     source_id=str(values.get("source", "")), reason=str(values.get("reason", "")))
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not ended: {error}")
            return False
        ended = self._current_lease().termination
        self.refresh()
        self.notice.setText(f"Lease ended after month {after}. Gain or loss {ended['gain_or_loss']}. "
                            "Post termination to record it.")
        return True

    def _period(self):
        at = self.table.currentRow()
        return self.rows[at]["period"] if at >= 0 and self.rows else None

    def _do(self, action, done):
        try:
            action()
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not done: {error}")
            return False
        self.refresh()
        self.notice.setText(done)
        return True

    def record_payment(self):
        period = self._period()
        if period is None or self._current_lease() is None:
            self.notice.setText("Select a month first.")
            return False
        row = self.rows[period - 1]
        paid_on = self.paid_on.text().strip() or row["due_date"].isoformat()
        return self._do(lambda: services.record_lease_payment(
            self.workspace, self.lease.currentData(), period, paid_on=paid_on, amount=row["payment"],
            source_id=self.source.text().strip()), f"Month {period}'s payment is recorded.")

    def _post(self, journal_id):
        lease = self._current_lease()
        if lease is None:
            self.notice.setText("Choose a lease first.")
            return False
        accounts = {role: box.currentData() for role, box in self.accounts.items()}
        return self._do(lambda: services.post_lease_entry(self.workspace, lease.lease_id, journal_id, accounts),
                        f"{journal_id} is in the books.")

    def post_commencement(self):
        return self._post("commencement")

    def post_payment(self):
        period = self._period()
        if period is None:
            self.notice.setText("Select a month first.")
            return False
        return self._post(f"payment:{period}")

    def post_cost(self):
        period = self._period()
        if period is None:
            self.notice.setText("Select a month first.")
            return False
        return self._post(f"cost:{period}")

    def post_remeasurement(self):
        from aera.ui import book_links
        lease = self._current_lease()
        if lease is None:
            self.notice.setText("Choose a lease first.")
            return False
        for measure in reversed(lease.schedule()["measurements"][1:]):
            if Decimal(measure["adjustment"]) == 0:
                continue
            journal_id = f"remeasurement:{measure['period']}"
            if not book_links.already_posted(self.workspace, f"lease:{lease.lease_id}:{journal_id}"):
                return self._post(journal_id)
        self.notice.setText("No remeasurement journal to post.")
        return False

    def post_termination(self):
        lease = self._current_lease()
        if lease is None:
            self.notice.setText("Choose a lease first.")
            return False
        if lease.termination is None:
            self.notice.setText("The lease has not ended.")
            return False
        return self._post("termination")

    def preview(self, journal_id=None):
        from aera.ui import book_links
        lease = self._current_lease()
        if lease is None:
            self.notice.setText("Choose a lease first.")
            self.preview_label.setText("")
            return None
        if journal_id is None:
            journal_id = self._suggest_journal(lease)
        if not journal_id:
            self.preview_label.setText("Nothing to post: every journal for this lease is already in the books.")
            return None
        try:
            posted_on, lines = lease.journal(journal_id)
        except ValueError as error:
            self.preview_label.setText(f"Not previewed: {error}")
            return None
        names = {box.currentData(): box.currentText() for box in self.accounts.values() if box.currentData()}
        role_labels = {"right_of_use": "Right-of-use asset", "liability": "Lease liability", "cash": "Paid from",
                       "expense": "Lease expense", "gain": "Gain account", "loss": "Loss account"}
        parts = []
        for role, value in lines:
            label = role_labels.get(role, role.replace("_", " ").capitalize())
            account = names.get(self.accounts[role].currentData(), "Choose an account")
            side = "debit" if value > 0 else "credit"
            parts.append(f"{label}: {account} {side} {abs(value):,.2f}")
        posted = book_links.already_posted(self.workspace, f"lease:{lease.lease_id}:{journal_id}")
        text = (f"{journal_id} on {posted_on.isoformat()}: " + "; ".join(parts) + ". "
                + ("Already in the books." if posted else "Not posted yet."))
        self.preview_label.setText(text)
        return text

    def _suggest_journal(self, lease):
        from aera.ui import book_links

        def posted(journal_id):
            return book_links.already_posted(self.workspace, f"lease:{lease.lease_id}:{journal_id}")

        ended = lease.termination
        if ended is not None and not posted("termination"):
            return "termination"
        for measure in reversed(lease.schedule()["measurements"][1:]):
            if Decimal(measure["adjustment"]) != 0 and not posted(f"remeasurement:{measure['period']}"):
                return f"remeasurement:{measure['period']}"
        at = self.table.currentRow()
        if 0 <= at < len(self.rows):
            row = self.rows[at]
            if not row["cost_posted"]:
                return f"cost:{row['period']}"
            if row["paid_on"] and not row["payment_posted"]:
                return f"payment:{row['period']}"
        if lease.policy == "asc842_operating" and not posted("commencement"):
            return "commencement"
        return None

    def classify_lease(self):
        dialog = LeaseClassificationDialog(self)
        dialog.exec()
        return dialog

    def tie_out(self):
        lease_id = self.lease.currentData()
        if not lease_id:
            self.notice.setText("Choose a lease first.")
            return None
        period = self._period()
        try:
            tie = services.lease_tie_out(self.workspace, lease_id, period or 0,
                                         liability_account=self.accounts["liability"].currentData(),
                                         right_of_use_account=self.accounts["right_of_use"].currentData())
        except ValueError as error:
            self.notice.setText(f"Not tied out: {error}")
            return None
        self.notice.setText(("Ties out. " if tie["reconciled"] else "Does not tie out. ")
                            + f"Liability: schedule {tie['scheduled_liability']}, ledger {tie['ledger_liability']}. "
                            + f"Right of use: schedule {tie['scheduled_right_of_use']}, "
                            + f"ledger {tie['ledger_right_of_use']}.")
        return tie
