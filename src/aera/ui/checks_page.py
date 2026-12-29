"""Write and print checks: numbered register, void, positive-pay export.

The page layout is a plain default for blank or pre-printed stock. Printer and bank alignment are not
claimed: print on plain paper first and move the print with the offsets."""
from datetime import date
from pathlib import Path

from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from aera.ui import check_service, services
from aera.ui.check_service import amount_in_words, check_pdf  # noqa: F401 (re-exported)
from aera.ui.inventory_page import add_row, editable_table

class ChecksPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.payee, self.amount, self.memo = QLineEdit(), QLineEdit(), QLineEdit()
        self.day, self.account_name = QLineEdit(date.today().isoformat()), QLineEdit("Operating expenses")
        self.first_number, self.offset_x, self.offset_y = QLineEdit("1001"), QLineEdit("0"), QLineEdit("0")
        form = QFormLayout()
        for label, widget in (("Payee", self.payee), ("Amount", self.amount), ("Date", self.day),
                              ("Memo", self.memo), ("Expense account", self.account_name),
                              ("First check number", self.first_number), ("Move right (mm)", self.offset_x),
                              ("Move down (mm)", self.offset_y)):
            form.addRow(label, widget)
        buttons = QHBoxLayout()
        for text, action in (("Print check...", self.print_requested), ("Designer...", self.designer_requested),
                             ("Legacy layout...", self.layout_requested), ("Bank profiles...", self.bank_profile_requested),
                             ("Void selected...", self.void_requested),
                             ("Export positive pay...", self.export_requested)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.table = editable_table(("Number", "Date", "Payee", "Amount", "Status"), "Check register")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        note = QLabel("Printing records the check but posts nothing: enter the payment in the register. "
                      "Use Designer to place each field and save printer X/Y calibration offsets, then print "
                      "a test page on plain paper and hold it against your check stock. Physical alignment "
                      "is not guaranteed.")
        note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Checks</h2>"))
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        self.refresh()

    def layout_requested(self, values=None, sample_path=None):
        """Edit where each item prints; values and sample_path are given by tests instead of the dialogs."""
        workspace = self.window.workspace
        if workspace is None:
            return
        if values is None:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox
            current = check_service.layout_values(check_service.check_layout(workspace))
            dialog = QDialog(self)
            dialog.setWindowTitle("Check layout")
            form = QFormLayout(dialog)
            edits = {}
            for key, label in check_service.LAYOUT_FIELDS:
                for axis, word in (("x", "across"), ("y", "down")):
                    edits[f"{key}_{axis}"] = QLineEdit(current[f"{key}_{axis}"])
                    form.addRow(f"{label}: {word} (mm)", edits[f"{key}_{axis}"])
            edits["font_size"] = QLineEdit(current["font_size"])
            form.addRow("Font size (8 to 14)", edits["font_size"])
            box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            sample = box.addButton("Print sample...", QDialogButtonBox.ActionRole)
            box.accepted.connect(dialog.accept)
            box.rejected.connect(dialog.reject)
            form.addRow(box)

            def print_sample():
                path, _ = QFileDialog.getSaveFileName(dialog, "Save sample", "check-sample.pdf", "PDF (*.pdf)")
                if path:
                    self.layout_requested({k: e.text() for k, e in edits.items()}, sample_path=path)
            sample.clicked.connect(lambda _c=False: print_sample())
            if dialog.exec() != QDialog.Accepted:
                return
            values = {k: e.text() for k, e in edits.items()}
        try:
            layout = check_service.clean_layout(values)
        except ValueError as error:
            self.notice.setText(str(error))
            return
        if sample_path:
            Path(sample_path).write_bytes(check_service.sample_pdf(layout))
            self.notice.setText("Sample page saved; nothing was recorded. Print it on plain paper and hold it "
                                "against your check stock.")
            return
        check_service.save_layout(workspace, layout)
        self.notice.setText("Check layout saved.")

    def refresh(self):
        self.table.setRowCount(0)
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        rows = check_service.rows(self.window.workspace)
        if rows:
            self.first_number.setEnabled(False)
        for row in rows:
            add_row(self.table, row)

    def print_check(self, path):
        if self.window.workspace is None:
            return False
        try:
            ws = self.window.workspace
            services.require(ws, "post")
            if check_service.has_designer(ws):
                layout = check_service.designer_layout(ws)
                try:
                    extra_x = Decimal(self.offset_x.text().strip() or "0")
                    extra_y = Decimal(self.offset_y.text().strip() or "0")
                except InvalidOperation:
                    raise ValueError("Printer move values must be numbers in millimetres") from None
                book, pdf = check_service.write_designed(
                    ws, payee=self.payee.text(), amount=self.amount.text(), day=self.day.text(),
                    memo=self.memo.text(), account=self.account_name.text(), first_number=self.first_number.text(),
                    layout=layout, offset_x=layout.offset_x_mm + extra_x, offset_y=layout.offset_y_mm + extra_y)
            else:
                book, pdf = check_service.write(
                    ws, payee=self.payee.text(), amount=self.amount.text(), day=self.day.text(),
                    memo=self.memo.text(), account=self.account_name.text(), first_number=self.first_number.text(),
                    offset_x=self.offset_x.text(), offset_y=self.offset_y.text())
            with open(path, "wb") as handle:
                handle.write(pdf)
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Not printed: {error or 'check the amount'}")
            return False
        check_service.save(self.window.workspace, book)  # only after the file exists
        self.refresh()
        self.notice.setText(f"Check {book.vouchers[-1].number} saved to {path}.")
        return True

    def void_selected(self, reason):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            self.notice.setText("Select a check first.")
            return
        try:
            services.require(self.window.workspace, "delete")
            check_service.void(self.window.workspace, self.table.item(selected[0].row(), 0).text(), reason)
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()

    def print_requested(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save check", "check.pdf", "PDF (*.pdf)")
        if path:
            self.print_check(path)

    def void_requested(self):
        reason, ok = QInputDialog.getText(self, "Void check", "Reason:")
        if ok:
            self.void_selected(reason)

    def export_requested(self, path=None, profile=None):
        """Export positive pay with a saved bank profile, or the generic CSV when none is chosen."""
        if self.window.workspace is None:
            return False
        ws = self.window.workspace
        names = list(check_service.positive_pay_library(ws).names())
        choice = profile
        if path is None:
            labels = ["Generic CSV (not bank-certified)"] + names
            picked, ok = QInputDialog.getItem(self, "Positive pay", "Layout:", labels, 0, False)
            if not ok:
                return False
            choice = None if picked == labels[0] else picked
            path, _ = QFileDialog.getSaveFileName(self, "Positive pay", "positive-pay.csv", "Text or CSV (*.csv *.txt)")
        if not path:
            return False
        try:
            if choice:
                check_service.export_positive_pay_file(ws, path, choice)
            else:
                text = check_service.positive_pay_with_profile(ws, None)
                Path(path).write_text(text, encoding="utf-8", newline="")
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Not exported: {error}")
            return False
        label = f" with bank profile {choice!r}" if choice else " as generic CSV (not bank-certified)"
        self.notice.setText(f"Saved {path}{label}. Check the bank's specification and test before sending.")
        return True

    # ---- designer layouts, printer calibration and bank positive-pay profiles -------------------------

    def designer_requested(self, values=None, sample_path=None):
        """Edit/save the named check designer layout and print a calibration test page.

        ``values`` and ``sample_path`` let tests skip the dialogs. A sample never saves the layout.
        """
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open.")
            return None
        current = check_service.designer_layout(ws)
        if values is None:
            from aera import check_designer as designer
            dialog = QDialog(self)
            dialog.setWindowTitle("Check designer")
            form = QFormLayout()
            name = QLineEdit(current.name)
            name.setAccessibleName("Layout name")
            page = QComboBox()
            page.setAccessibleName("Page preset")
            for key, label in check_service.PAGE_CHOICES:
                page.addItem(label, key)
            page.setCurrentIndex(max(page.findData(current.page_preset), 0))
            ox = QLineEdit(str(current.offset_x_mm))
            ox.setAccessibleName("Printer X offset in millimetres")
            oy = QLineEdit(str(current.offset_y_mm))
            oy.setAccessibleName("Printer Y offset in millimetres")
            form.addRow("Layout name", name)
            form.addRow("Page", page)
            form.addRow("Printer X offset (mm; negative moves left)", ox)
            form.addRow("Printer Y offset (mm; negative moves up)", oy)
            grid = QGridLayout()
            for column, heading in enumerate(("Field", "X (mm)", "Y (mm)", "Width", "Height", "Font", "Align")):
                grid.addWidget(QLabel(heading), 0, column)
            edits = {}
            for row, field in enumerate(current.fields, 1):
                grid.addWidget(QLabel(field.label), row, 0)
                for column, key in enumerate(("x_mm", "y_mm", "width_mm", "height_mm", "font_size", "align"), 1):
                    edit = QLineEdit(str(getattr(field, key)))
                    edit.setAccessibleName(f"{field.label} {key.replace('_mm', '').replace('_', ' ')}")
                    edits[f"{field.name}_{key.replace('_mm', '').replace('font_size', 'font_size')}"] = edit
                    grid.addWidget(edit, row, column)
            box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            sample = box.addButton("Save test page...", QDialogButtonBox.ActionRole)
            box.accepted.connect(dialog.accept)
            box.rejected.connect(dialog.reject)
            layout = QVBoxLayout(dialog)
            layout.addLayout(form)
            layout.addLayout(grid)
            layout.addWidget(box)

            def collect():
                data = {"name": name.text(), "page_preset": page.currentData(),
                        "offset_x": ox.text(), "offset_y": oy.text()}
                data.update({k: e.text() for k, e in edits.items()})
                return data

            def print_test():
                path, _ = QFileDialog.getSaveFileName(dialog, "Save test page", "check-test-page.pdf", "PDF (*.pdf)")
                if path:
                    self.designer_requested(collect(), sample_path=path)
            sample.clicked.connect(lambda _c=False: print_test())
            if dialog.exec() != QDialog.Accepted:
                return None
            values = collect()
        try:
            layout = check_service.clean_designer_values(values, current)
        except (ValueError, TypeError) as error:
            self.notice.setText(str(error))
            return None
        if sample_path:
            try:
                Path(sample_path).write_bytes(check_service.sample_designer_pdf(layout))
            except (ValueError, OSError) as error:
                self.notice.setText(f"Sample not saved: {error}")
                return None
            offsets = f"X {layout.offset_x_mm} mm, Y {layout.offset_y_mm} mm"
            self.notice.setText(f"Test page saved with {offsets}; nothing was recorded. Print it at 100% on plain "
                                "paper and hold it against your check stock. Adjust the offsets and repeat.")
            return layout
        try:
            check_service.save_designer_layout(ws, layout)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Layout not saved: {error}")
            return None
        self.notice.setText(f"Check designer layout {layout.name!r} saved with printer offsets "
                            f"X {layout.offset_x_mm} mm, Y {layout.offset_y_mm} mm.")
        return layout

    def bank_profile_requested(self, values=None, name=None, export_path=None, delete=False):
        """Create/edit/delete a bank positive-pay profile, or export checks with a saved profile."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open.")
            return None
        if export_path is not None:
            return self.export_requested(str(export_path), name)
        if delete:
            if not name:
                self.notice.setText("Choose a saved bank profile to delete first.")
                return None
            try:
                check_service.delete_positive_pay_profile(ws, name)
            except (ValueError, PermissionError) as error:
                self.notice.setText(f"Profile not deleted: {error}")
                return None
            self.notice.setText(f"Bank positive-pay profile {name!r} deleted.")
            return None
        if values is None:
            values = self._profile_dialog()
            if values is None:
                return None
        try:
            profile = check_service.clean_positive_pay_profile(values)
            check_service.save_positive_pay_profile(ws, profile)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Profile not saved: {error}")
            return None
        self.notice.setText(f"Bank positive-pay profile {profile.name!r} saved. No bank format is certified; "
                            "confirm the layout with your bank before sending.")
        return profile

    def _profile_dialog(self):
        """Dialog for one bank positive-pay profile. Returns form values or None."""
        from aera import positive_pay as pp
        ws = self.window.workspace
        library = check_service.positive_pay_library(ws)
        dialog = QDialog(self)
        dialog.setWindowTitle("Bank positive-pay profiles")
        layout = QVBoxLayout(dialog)
        picker_row = QHBoxLayout()
        picker_row.addWidget(QLabel("Saved profile"))
        picker = QComboBox()
        picker.setAccessibleName("Saved bank positive-pay profile")
        picker.addItem("New profile", "")
        for existing in library.names():
            picker.addItem(existing, existing)
        picker_row.addWidget(picker, 1)
        layout.addLayout(picker_row)
        form = QFormLayout()
        fields = (("name", "Profile name"), ("bank_name", "Bank name"), ("format", "Format (delimited or fixed)"),
                  ("delimiter", "Delimiter"), ("date_format", "Date format"), ("amount_places", "Amount places"),
                  ("amount_style", "Amount style (decimal or implied)"),
                  ("void_mode", "Void mode (status or debit_credit)"),
                  ("include_voids", "Include voids (1 or 0)"), ("issued_code", "Issued code"),
                  ("void_code", "Void code"), ("column_header", "Column header row (1 or 0)"),
                  ("fields", "Fields in order, comma separated"),
                  ("headers", "Column headings, comma separated"),
                  ("widths", "Fixed widths, comma separated"), ("aligns", "Alignments, comma separated"),
                  ("header_lines", "Header lines, one per line"),
                  ("trailer_template", "Trailer template"), ("line_ending", "Line ending (LF or CRLF)"))
        edits = {}
        for key, label in fields:
            edit = QLineEdit()
            edit.setAccessibleName(label)
            edits[key] = edit
            form.addRow(label, edit)
        layout.addLayout(form)

        def load_profile():
            chosen = picker.currentData()
            if not chosen:
                sample = pp.PositivePayProfile("Bank profile", (
                    pp.PositivePayField("account"), pp.PositivePayField("check_number"),
                    pp.PositivePayField("issue_date"), pp.PositivePayField("amount"),
                    pp.PositivePayField("status")))
                data = check_service.positive_pay_profile_values(sample)
            else:
                try:
                    data = check_service.positive_pay_profile_values(library.get(chosen))
                except (ValueError, KeyError):
                    return
            for key, edit in edits.items():
                edit.setText(str(data.get(key, "")))

        picker.currentIndexChanged.connect(lambda _i: load_profile())
        load_profile()
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        delete = box.addButton("Delete saved profile", QDialogButtonBox.DestructiveRole)
        export = box.addButton("Export with this profile...", QDialogButtonBox.ActionRole)
        box.accepted.connect(dialog.accept)
        box.rejected.connect(dialog.reject)

        def remove():
            chosen = picker.currentData()
            if chosen and self.bank_profile_requested(name=chosen, delete=True) is None:
                dialog.accept()

        def export_now():
            chosen = picker.currentData()
            if chosen:
                path, _ = QFileDialog.getSaveFileName(dialog, "Positive pay", "positive-pay.csv",
                                                      "Text or CSV (*.csv *.txt)")
                if path:
                    self.export_requested(path, chosen)
            else:
                self.notice.setText("Save the profile before exporting with it.")
        delete.clicked.connect(lambda _c=False: remove())
        export.clicked.connect(lambda _c=False: export_now())
        layout.addWidget(box)
        if dialog.exec() != QDialog.Accepted:
            return None
        return {key: edit.text() for key, edit in edits.items()}
