"""Itemized invoice and bill editors, plus a printable preview dialog.

The editor collects lines and document fields, and calls aera.itemized_documents for
checking, drafts, approvals, edits and voids. Posting goes through services.post_document.
No totals or ledger entries are computed here.
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from aera import terms
from aera import itemized_documents as documents
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import entry_service, services

DESCRIPTION, QUANTITY, UNIT_PRICE, AMOUNT, ACCOUNT, TAXABLE, ITEM = range(7)
LINE_HEADERS = ("Description", "Qty", "Unit price", "Amount", "Account", "Taxable",
                "Inventory item (moves stock)")
_TAX_TYPES = documents.TAX_ACCOUNT_TYPES
_ACCOUNT_TYPES = documents.LINE_ACCOUNT_TYPES


class DocumentPreviewDialog(QDialog):
    """Read-only printable plain-text preview of one invoice or bill."""

    def __init__(self, workspace, parent=None, *, doc_id=None, fields=None, draft=False):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Preview / Print")
        self.resize(780, 640)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("Document preview")
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        body = ""
        try:
            store = CompanyStore(workspace.path)
            if fields is not None:
                body = documents.form_text(store, fields, draft=draft, doc_id=doc_id)
            else:
                body = documents.document_text(store, doc_id)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Preview not available: {error}")
        self.text.setPlainText(body)
        self.print_button = QPushButton("Print...")
        self.print_button.setEnabled(bool(body))
        self.print_button.clicked.connect(self.print_document)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(self.print_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.notice)
        layout.addLayout(buttons)

    def to_text(self):
        return self.text.toPlainText()

    def print_document(self):
        if not self.to_text().strip():
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        dialog.setWindowTitle("Print invoice or bill")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.text.print_(printer)


class ItemizedDocumentDialog(QDialog):
    """Create, edit, approve or post one itemized invoice or bill.

    read_only is set for documents that are already posted or have payments, credits or
    refunds. All numbers are checked by aera.itemized_documents; refusals stay visible.
    """

    def __init__(self, workspace, parent=None, *, kind="AR", doc_id=None, draft_id=None, on_draft_saved=None):
        super().__init__(parent)
        self.workspace = workspace
        self.store = CompanyStore(workspace.path)
        self.on_draft_saved = on_draft_saved
        self.doc_id = doc_id
        self.draft_id = draft_id
        self._edit_mode = doc_id is not None
        self.read_only = False
        self.kind_code = kind if kind in documents.KINDS else "AR"
        self._updating = True
        self._draft = None
        self._saved = None
        self.setWindowTitle("Itemized invoice or bill")
        self.resize(980, 760)

        self.heading = QLabel()
        self.heading.setWordWrap(True)
        if workspace is None:
            raise ValueError("No company is open.")
        if draft_id:
            self._draft = documents.get_draft(self.store, draft_id)
            self.kind_code = self._draft["kind"]
        if doc_id:
            row = next((d for d in services.list_documents(workspace) if d["id"] == doc_id), None)
            self._saved = documents.get_itemized(self.store, doc_id)
            if row is None or self._saved is None:
                raise ValueError(f"{doc_id} is not an itemized invoice or bill.")
            self.kind_code = row["kind"]

        self.kind = QComboBox()
        self.kind.addItem("Invoice (customer)", "AR")
        self.kind.addItem("Bill (vendor)", "AP")
        self.kind.setCurrentIndex(self.kind.findData(self.kind_code))
        self.party = QComboBox()
        self.party.setAccessibleName("Customer or vendor")
        self.document_number = QLineEdit()
        self.document_number.setAccessibleName("Document number")
        self.date = QLineEdit(date.today().isoformat())
        self.date.setAccessibleName("Document date")
        self.due_date = QLineEdit()
        self.due_date.setAccessibleName("Due date")
        self.due_date.setPlaceholderText("YYYY-MM-DD")
        self.terms = QLineEdit()
        self.terms.setAccessibleName("Terms")
        self.terms.setPlaceholderText("e.g. Net 30")
        self.discount = QLineEdit("0.00")
        self.discount.setAccessibleName("Discount")
        self.tax_rate = QLineEdit("0")
        self.tax_rate.setAccessibleName("Tax rate percent")
        self.tax_account = QComboBox()
        self.tax_account.setAccessibleName("Tax account")
        self.class_name = QLineEdit()
        self.class_name.setAccessibleName("Class")
        self.project = QLineEdit()
        self.project.setAccessibleName("Project")
        self.location = QLineEdit()
        self.location.setAccessibleName("Location")
        self.memo = QLineEdit()
        self.memo.setAccessibleName("Memo")

        form_box = QGroupBox("Document")
        form = QFormLayout(form_box)
        form.addRow("Type", self.kind)
        form.addRow("Customer" if self.kind_code == "AR" else "Vendor", self.party)
        form.addRow("Document number (blank = automatic)", self.document_number)
        dates = QHBoxLayout()
        dates.addWidget(self.date)
        dates.addWidget(QLabel("Due"))
        dates.addWidget(self.due_date)
        dates.addWidget(QLabel("Terms"))
        dates.addWidget(self.terms)
        form.addRow("Date", dates)
        money_row = QHBoxLayout()
        money_row.addWidget(QLabel("Discount"))
        money_row.addWidget(self.discount)
        money_row.addWidget(QLabel("Tax rate %"))
        money_row.addWidget(self.tax_rate)
        money_row.addWidget(QLabel("Tax account"))
        money_row.addWidget(self.tax_account, 1)
        form.addRow("Discount and tax", money_row)
        extras = QHBoxLayout()
        extras.addWidget(QLabel("Class"))
        extras.addWidget(self.class_name)
        extras.addWidget(QLabel("Project"))
        extras.addWidget(self.project)
        extras.addWidget(QLabel("Location"))
        extras.addWidget(self.location)
        form.addRow("Class / project / location", extras)
        form.addRow("Memo", self.memo)
        self.vendor_ref = QLineEdit()
        self.vendor_ref.setAccessibleName("Bill number from the vendor")
        if self.kind_code == "AP":
            form.addRow("Bill number from the vendor", self.vendor_ref)

        self.lines = QTableWidget(0, len(LINE_HEADERS))
        self.lines.setHorizontalHeaderLabels(list(LINE_HEADERS))
        self.lines.verticalHeader().setVisible(False)
        self.lines.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.lines.horizontalHeader().setSectionResizeMode(DESCRIPTION, QHeaderView.Stretch)
        self.lines.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.lines.setSelectionMode(QAbstractItemView.SingleSelection)
        self.lines.setAccessibleName("Invoice or bill lines")
        self.lines.itemChanged.connect(self._line_changed)
        self.add_line_button = QPushButton("Add line")
        self.add_line_button.setAccessibleName("Add line to invoice or bill")
        self.add_line_button.clicked.connect(lambda _checked=False: self.add_line())
        self.remove_line_button = QPushButton("Remove line")
        self.remove_line_button.clicked.connect(lambda _checked=False: self.remove_line())
        line_buttons = QHBoxLayout()
        line_buttons.addWidget(self.add_line_button)
        line_buttons.addWidget(self.remove_line_button)
        line_buttons.addStretch(1)
        lines_box = QGroupBox("Lines")
        lines_layout = QVBoxLayout(lines_box)
        lines_layout.addWidget(self.lines)
        item_note = QLabel("Choose a saved Inventory item to move stock with the document. An invoice line "
                           "reduces stock and posts cost of goods sold; a bill line adds stock and debits the "
                           "Inventory asset account from Inventory posting settings. Leave it blank for no "
                           "stock effect. Add items and posting accounts on the Inventory page.")
        item_note.setWordWrap(True)
        lines_layout.addWidget(item_note)
        lines_layout.addLayout(line_buttons)

        self.totals = QLabel()
        self.totals.setWordWrap(True)
        self.totals.setAccessibleName("Document totals")
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setAccessibleName("Editor message")

        self.save_button = QPushButton("Save changes" if self._edit_mode else "Save draft")
        self.approve_button = QPushButton("Approve for posting")
        self.post_button = QPushButton("Save and post to ledger" if self._edit_mode else "Approve and post to ledger")
        self.preview_button = QPushButton("Preview / Print...")
        self.close_button = QPushButton("Close")
        self.save_button.clicked.connect(lambda _checked=False: self._save_clicked())
        self.approve_button.clicked.connect(lambda _checked=False: self.approve())
        self.post_button.clicked.connect(lambda _checked=False: self.approve_and_post())
        self.preview_button.clicked.connect(lambda _checked=False: self.show_preview())
        self.close_button.clicked.connect(self.reject)
        action_row = QHBoxLayout()
        for button in (self.save_button, self.approve_button, self.post_button, self.preview_button):
            action_row.addWidget(button)
        action_row.addStretch(1)
        action_row.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(form_box)
        layout.addWidget(lines_box, 1)
        layout.addWidget(self.totals)
        layout.addWidget(self.notice)
        layout.addLayout(action_row)

        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.party.currentIndexChanged.connect(self._party_changed)
        for field in (self.discount, self.tax_rate):
            field.textChanged.connect(lambda _text: self.update_preview())
        for field in (self.date, self.due_date):
            field.textChanged.connect(lambda _text: self.update_preview())
        self.tax_account.currentIndexChanged.connect(lambda _index: self.update_preview())

        self._populate()
        self._load_initial()
        self._apply_mode()

    # ---- population and loading -----------------------------------------------------------------

    def _account_choices(self):
        try:
            return entry_service.accounts(self.workspace)
        except (ValueError, PermissionError):
            return []

    def _line_accounts(self):
        wanted = _ACCOUNT_TYPES[self.kind_code]
        return [(identity, name, kind) for identity, name, kind in self._account_choices() if kind in wanted]

    def _fill_parties(self, selected_id=None):
        current = selected_id
        if current is None and self.party.count():
            current = self.party.currentData()
        self.party.blockSignals(True)
        self.party.clear()
        wanted = documents.PARTY_KIND[self.kind_code]
        for party in services.list_parties(self.workspace):
            if party["kind"] != wanted:
                continue
            if party["inactive"] and party["id"] != current:
                continue
            self.party.addItem(party["name"] + (" (inactive)" if party["inactive"] else ""), party["id"])
        if current:
            index = self.party.findData(current)
            if index >= 0:
                self.party.setCurrentIndex(index)
        self.party.blockSignals(False)
        self._apply_party_terms()

    def _apply_party_terms(self):
        if self.terms.text().strip():
            return
        party_id = self.party.currentData()
        if not party_id:
            return
        party = next((p for p in services.list_parties(self.workspace) if p["id"] == party_id), None)
        if party and party.get("default_terms"):
            self.terms.setText(party["default_terms"])

    def _fill_tax_accounts(self, selected=""):
        self.tax_account.blockSignals(True)
        self.tax_account.clear()
        self.tax_account.addItem("(choose a tax account)", "")
        for identity, name, kind in self._account_choices():
            if kind in _TAX_TYPES:
                self.tax_account.addItem(f"{name} ({kind.title()})", identity)
        if selected:
            index = self.tax_account.findData(selected)
            if index >= 0:
                self.tax_account.setCurrentIndex(index)
        self.tax_account.blockSignals(False)

    def _set_row_account(self, row, selected_id=""):
        combo = QComboBox()
        combo.setAccessibleName(f"Line {row + 1} account")
        for identity, name, _kind in self._line_accounts():
            combo.addItem(name, identity)
        if combo.count() == 0:
            combo.addItem("(no account in chart)", "")
        if selected_id:
            index = combo.findData(selected_id)
            if index >= 0:
                combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(lambda _index: self.update_preview())
        self.lines.setCellWidget(row, ACCOUNT, combo)
        return combo

    def _refresh_row_accounts(self):
        for row in range(self.lines.rowCount()):
            combo = self.lines.cellWidget(row, ACCOUNT)
            selected = combo.currentData() if isinstance(combo, QComboBox) else ""
            self._set_row_account(row, selected)

    def _populate(self):
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(self.kind_code))
        self.kind.blockSignals(False)
        self._fill_parties()
        self._fill_tax_accounts()

    def _load_initial(self):
        if self._draft is not None:
            self._load_fields(self._draft)
            self.document_number.setPlaceholderText("Automatic number")
            return
        if self._saved is not None:
            details = self._saved["details"]
            fields = {
                "kind": self._saved["kind"], "party_id": self._saved["party"], "document_number": self._saved["id"],
                "posted_on": self._saved["posted_on"], "due_date": details.get("due_date", ""),
                "terms": details.get("terms", ""), "lines": details.get("lines", []),
                "discount": details.get("discount", "0.00"), "tax_rate": details.get("tax_rate", "0"),
                "tax_account": details.get("tax_account", ""), "class_name": details.get("class_name", ""),
                "project": details.get("project", ""), "location": details.get("location", ""),
                "memo": details.get("memo", ""), "vendor_ref": details.get("vendor_ref", ""),
            }
            self._load_fields(fields)
            self.document_number.setEnabled(False)
            editable, reason = documents.editable_reason(self.store, self.doc_id)
            if not editable:
                self._set_read_only(reason)
            return
        self._updating = False
        self._update_heading()
        self.update_preview()

    def _load_fields(self, fields):
        kind = fields.get("kind", self.kind_code)
        self.kind_code = kind if kind in documents.KINDS else self.kind_code
        self._updating = True
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(self.kind_code))
        self.kind.blockSignals(False)
        self._fill_parties(fields.get("party_id", "") or "")
        self.document_number.setText(fields.get("document_number") or (self.doc_id or ""))
        self.date.setText(fields.get("posted_on", "") or "")
        self.due_date.setText(fields.get("due_date", "") or "")
        self.terms.setText(fields.get("terms", "") or "")
        self.discount.setText(fields.get("discount", "0.00") or "0.00")
        self.tax_rate.setText(fields.get("tax_rate", "0") or "0")
        self._fill_tax_accounts(fields.get("tax_account", "") or "")
        self.class_name.setText(fields.get("class_name", "") or "")
        self.project.setText(fields.get("project", "") or "")
        self.location.setText(fields.get("location", "") or "")
        self.memo.setText(fields.get("memo", "") or "")
        self.vendor_ref.setText(fields.get("vendor_ref", "") or "")
        self.lines.blockSignals(True)
        self.lines.setRowCount(0)
        for line in fields.get("lines", []):
            row = self.lines.rowCount()
            self.lines.insertRow(row)
            self._write_line_cells(row, line.get("description", ""), line.get("quantity", "1"),
                                   line.get("unit_price", ""), line.get("account_id", ""),
                                   bool(line.get("taxable")), line.get("item_id", ""))
        self.lines.blockSignals(False)
        self._updating = False
        self._update_heading()
        self.update_preview()

    def _write_line_cells(self, row, description="", quantity="1", unit_price="", account_id="",
                          taxable=False, item_id=""):
        description_item = QTableWidgetItem(str(description or ""))
        self.lines.setItem(row, DESCRIPTION, description_item)
        self.lines.setItem(row, QUANTITY, QTableWidgetItem(str(quantity or "")))
        self.lines.setItem(row, UNIT_PRICE, QTableWidgetItem(str(unit_price or "")))
        amount_item = QTableWidgetItem("")
        amount_item.setFlags(amount_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        amount_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lines.setItem(row, AMOUNT, amount_item)
        self._set_row_account(row, account_id or "")
        taxable_item = QTableWidgetItem("")
        taxable_item.setFlags((taxable_item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                              & ~Qt.ItemFlag.ItemIsEditable)
        taxable_item.setCheckState(Qt.CheckState.Checked if taxable else Qt.CheckState.Unchecked)
        self.lines.setItem(row, TAXABLE, taxable_item)
        picker = QComboBox()
        picker.setAccessibleName("Inventory item for this line")
        picker.addItem("(no inventory item)", "")
        for item_key, item_name in self._item_choices():
            picker.addItem(f"{item_key} - {item_name}".strip(" -"), item_key)
        wanted = str(item_id or "").strip()
        picked = picker.findData(wanted) if wanted else 0
        if wanted and picked < 0:
            picker.addItem(f"{wanted} (not a saved item)", wanted)
            picked = picker.count() - 1
        picker.setCurrentIndex(picked if picked >= 0 else 0)
        self.lines.setCellWidget(row, ITEM, picker)

    def _apply_mode(self):
        if self.doc_id or self.draft_id:
            self.kind.setEnabled(False)
            self.setWindowTitle(("Edit " if self.doc_id else "Draft ") + documents.KIND_LABEL[self.kind_code].lower())
        else:
            self.setWindowTitle("New itemized " + documents.KIND_LABEL[self.kind_code].lower())
        self._update_heading()
        if self.read_only:
            for widget in (self.kind, self.party, self.document_number, self.date, self.due_date, self.terms,
                           self.discount, self.tax_rate, self.tax_account, self.class_name, self.project,
                           self.location, self.memo, self.vendor_ref, self.lines, self.add_line_button, self.remove_line_button):
                widget.setEnabled(False)
            self.lines.setEditTriggers(QAbstractItemView.NoEditTriggers)
            for button in (self.save_button, self.approve_button, self.post_button):
                button.setVisible(False)
            return
        self.save_button.setVisible(not self._edit_mode)
        self.approve_button.setVisible(True)
        if self._edit_mode:
            self.save_button.setText("Save changes")
        self.approve_button.setText("Save changes" if self._edit_mode else "Approve for posting")
        self.post_button.setText("Save and post to ledger" if self._edit_mode else "Approve and post to ledger")
        if self._edit_mode:
            self.save_button.setVisible(False)  # the approve button is labelled Save changes in this mode
            self.save_button.setEnabled(False)

    def _update_heading(self):
        name = documents.KIND_LABEL[self.kind_code].lower()
        if self.doc_id:
            prefix = "View itemized" if self.read_only else "Edit itemized"
        elif self.draft_id:
            prefix = "Draft itemized"
        else:
            prefix = "New itemized"
        self.heading.setText(f"<h2>{prefix} {name}</h2>")

    def _set_read_only(self, reason):
        self.read_only = True
        self.notice.setText(reason)
        self._apply_mode()

    # ---- fields and live totals -----------------------------------------------------------------

    def _item_choices(self):
        """Saved inventory items as (item id, name). The picker never invents an item."""
        try:
            raw = load_state(self.store).get("inventory")
        except (ValueError, OSError):
            return []
        rows = raw.get("items") if isinstance(raw, dict) else None
        out = []
        for row in rows or []:
            if isinstance(row, dict) and str(row.get("item_id") or "").strip():
                out.append((str(row["item_id"]).strip(), str(row.get("name") or "")))
        return out

    def add_line(self, description="", quantity="1", unit_price="", account_id="", taxable=False, item_id=""):
        """Append one editable line and return its row number."""
        self._updating = True
        self.lines.blockSignals(True)
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        self._write_line_cells(row, description, quantity, unit_price, account_id, taxable, item_id)
        self.lines.blockSignals(False)
        self._updating = False
        self.update_preview()
        return row

    def remove_line(self):
        row = self.lines.currentRow()
        if row < 0:
            row = self.lines.rowCount() - 1
        if row >= 0:
            self.lines.removeRow(row)
            self.update_preview()

    def _line_rows(self):
        rows = []
        for row in range(self.lines.rowCount()):
            combo = self.lines.cellWidget(row, ACCOUNT)
            account_id = combo.currentData() if isinstance(combo, QComboBox) else ""
            description = self._cell(row, DESCRIPTION)
            quantity = self._cell(row, QUANTITY)
            price = self._cell(row, UNIT_PRICE)
            item_picker = self.lines.cellWidget(row, ITEM)
            item_id = (str(item_picker.currentData() or "") if isinstance(item_picker, QComboBox)
                       else self._cell(row, ITEM))
            taxable_item = self.lines.item(row, TAXABLE)
            taxable = bool(taxable_item and taxable_item.checkState() == Qt.CheckState.Checked)
            if not any((description, quantity, price, item_id, account_id, taxable)):
                continue
            rows.append({"description": description, "quantity": quantity or "1", "unit_price": price,
                         "account_id": account_id, "taxable": taxable, "item_id": item_id})
        return rows

    def _cell(self, row, column):
        item = self.lines.item(row, column)
        return item.text().strip() if item is not None else ""

    def fields(self):
        """Document fields as entered, for itemized_documents to check."""
        return {
            "kind": self.kind_code, "party_id": self.party.currentData() or "",
            "document_number": self.document_number.text().strip(),
            "posted_on": self.date.text().strip(), "due_date": self.due_date.text().strip(),
            "terms": self.terms.text().strip(), "lines": self._line_rows(),
            "discount": self.discount.text().strip() or "0", "tax_rate": self.tax_rate.text().strip() or "0",
            "tax_account": self.tax_account.currentData() or "", "class_name": self.class_name.text().strip(),
            "project": self.project.text().strip(), "location": self.location.text().strip(),
            "memo": self.memo.text().strip(),
            "vendor_ref": self.vendor_ref.text().strip() if self.kind_code == "AP" else "",
        }

    def _line_changed(self, item=None):
        if item is not None and item.column() == DESCRIPTION and self.kind_code == "AR":
            self._fill_product(item.row(), item.text())
        self.update_preview()

    def _fill_product(self, row, name):
        """A description that names a product fills in its price (when empty) and income account."""
        known = terms.product(CompanyStore(self.workspace.path), name)
        if not known:
            return
        price_item = self.lines.item(row, UNIT_PRICE)
        if price_item is not None and not price_item.text().strip():
            buyer = next((p for p in services.list_parties(self.workspace) if p["id"] == self.party.currentData()), None)
            try:
                price_item.setText(terms.level_price(CompanyStore(self.workspace.path), buyer, known[0]))
            except ValueError as error:
                self.notice.setText(str(error))
        combo = self.lines.cellWidget(row, ACCOUNT)
        if isinstance(combo, QComboBox):
            for index in range(combo.count()):
                if combo.itemText(index).lower() == known[1].lower():
                    combo.setCurrentIndex(index)
                    break

    def _party_changed(self, _index=None):
        self._apply_party_terms()
        self.update_preview()

    def _kind_changed(self, _index=None):
        self.kind_code = self.kind.currentData() or self.kind_code
        self._updating = True
        self._fill_parties()
        self._refresh_row_accounts()
        self._updating = False
        self._update_heading()
        self.update_preview()

    def update_preview(self):
        if self._updating:
            return
        try:
            preview = documents.preview(self.fields())
        except ValueError as error:
            self.totals.setText("Totals not ready: " + str(error))
            return
        self._updating = True
        for row, line in enumerate(preview["lines"]):
            item = self.lines.item(row, AMOUNT)
            if item is not None:
                item.setText(line["amount"])
        self._updating = False
        self.totals.setText(f"Subtotal {preview['subtotal']}   Discount {preview['discount']}   "
                            f"Tax {preview['tax']}   Total {preview['total']}")

    def preview_text(self):
        """Plain-text preview of the fields as they stand, or raises ItemizedError."""
        return documents.form_text(self.store, self.fields(), draft=self.doc_id is None, doc_id=self.doc_id)

    def show_preview(self):
        try:
            self.preview_text()
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Preview not available: {error}")
            return None
        dialog = DocumentPreviewDialog(self.workspace, self, fields=self.fields(),
                                       draft=self.doc_id is None, doc_id=self.doc_id)
        dialog.exec()
        return dialog

    # ---- saving, approving, posting --------------------------------------------------------------

    def _require(self, action, prefix):
        try:
            services.require(self.workspace, action)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"{prefix}: {error}")
            return False
        return True

    def _persist(self):
        try:
            return documents.approve_document(self.store, self.fields(), draft_id=self.draft_id, doc_id=self.doc_id)
        except (ValueError, PermissionError) as error:
            prefix = "Not saved" if self._edit_mode else "Not approved"
            self.notice.setText(f"{prefix}: {error}")
            return None

    def _save_clicked(self):
        if self._edit_mode:
            return self.approve()
        return self.save_draft()

    def save_draft(self):
        """Save the fields as a draft. Returns the draft id, or None on refusal."""
        if self.read_only or not self._require("records", "Not saved"):
            return None
        try:
            draft_id = documents.save_draft(self.store, self.fields(), draft_id=self.draft_id)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return None
        self.draft_id = draft_id
        self.notice.setText(f"Draft {draft_id} saved. Not in balances or the ledger until approved and posted.")
        self._update_heading()
        if self.on_draft_saved is not None:
            self.on_draft_saved()
        return draft_id

    def approve(self):
        """Approve a new or draft document, or save edits to an unposted itemized one."""
        if self.read_only or not self._require("records", "Not saved"):
            return None
        was_edit = self._edit_mode
        doc_id = self._persist()
        if doc_id is None:
            return None
        self.doc_id = doc_id
        self.draft_id = None
        if was_edit:
            self.notice.setText(f"{doc_id} saved. Pending native until posted to the ledger.")
        else:
            self.notice.setText(f"{doc_id} approved for posting. Pending native until posted to the ledger.")
        if self.on_draft_saved is not None:
            self.on_draft_saved()
        self.accept()
        return doc_id

    def approve_and_post(self):
        """Approve (or save edits) and try to post once. A posting refusal keeps the saved document."""
        if self.read_only or not self._require("records", "Not saved"):
            return None
        doc_id = self._persist()
        if doc_id is None:
            return None
        self.doc_id = doc_id
        self.draft_id = None
        if self.on_draft_saved is not None:
            self.on_draft_saved()
        try:
            link = services.post_document(self.workspace, doc_id)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Approved as {doc_id}, but not posted: {error}")
        else:
            self.notice.setText(f"{doc_id} posted to the ledger as transaction {link.native_transaction_id}.")
        self.accept()
        return doc_id
