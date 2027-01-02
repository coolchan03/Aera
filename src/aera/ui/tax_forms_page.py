"""Tax forms screen: enter the taxpayer details, preview the lines, save the filled official PDF."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.tax_forms import TaxFormError
from aera.ui import tax_forms_service as svc

BANNER = ("Tax year 2026; the Texas wage file can also be made for 2027. Filled from approved pay runs and bill payments on the official IRS forms. Nothing "
          "is filed. W-2 Copy A, W-3, W-3c and 1096 cannot be filed from a printout: file those electronically or on "
          "the official red forms. On 941-X you choose the process, tick the certifications and sign. Check every figure before using it.")


def _table(headers, editable_column=None):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    if editable_column is None:
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return table


class TaxFormsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        heading = QLabel("<h2>Tax forms</h2>")
        banner = QLabel(BANNER)
        banner.setWordWrap(True)
        self.form = QComboBox()
        for key, label in svc.FORMS.items():
            self.form.addItem(label, key)
        self.quarter = QComboBox()
        for number in range(1, 5):
            self.quarter.addItem(f"Quarter {number}", number)
        self.year = QComboBox()
        self.year.addItems(svc.YEARS)
        self.deposits = QLineEdit("0")
        self.subject = QComboBox()
        self.subject.currentIndexChanged.connect(lambda _i: self._show_details())
        self.form.currentIndexChanged.connect(lambda _i: self._follow_form())
        self.details = _table(("Detail", "Value"), editable_column=1)
        self.details.setAccessibleName("Taxpayer details")
        self.lines = _table(("Line", "Value"))
        self.lines.setAccessibleName("Form lines")
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        top = QHBoxLayout()
        for label, widget in (("Form", self.form), ("Year", self.year), ("Quarter", self.quarter), ("Deposits made", self.deposits),
                              ("Details for", self.subject)):
            caption = QLabel(label)
            caption.setBuddy(widget)
            top.addWidget(caption)
            top.addWidget(widget)
        buttons = QHBoxLayout()
        for text, action in (("Save details", self.save_details), ("Preview", self.preview),
                             ("Save PDF...", self.save_pdf)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            buttons.addWidget(button)
        buttons.addStretch(1)
        tables = QHBoxLayout()
        tables.addWidget(self.details)
        tables.addWidget(self.lines)

        layout = QVBoxLayout(self)
        for part in (heading, banner):
            layout.addWidget(part)
        layout.addLayout(top)
        layout.addLayout(tables)
        layout.addLayout(buttons)
        layout.addWidget(self.notice)
        self.refresh()

    def refresh(self):
        chosen = self.subject.currentData()
        self.subject.blockSignals(True)
        self.subject.clear()
        self.lines.setRowCount(0)
        try:
            for label, value in svc.subjects(self.window.workspace):
                self.subject.addItem(label, value)
            self.notice.setText("")
        except (TaxFormError, ValueError) as error:
            self.notice.setText(str(error))
        index = self._index_of(chosen)
        self.subject.setCurrentIndex(index if index >= 0 else 0)
        self.subject.blockSignals(False)
        self._show_details()

    def _index_of(self, value):
        for index in range(self.subject.count()):
            if value and tuple(self.subject.itemData(index)) == tuple(value):
                return index
        return -1

    def select_subject(self, group, key):
        self.subject.setCurrentIndex(self._index_of((group, key)))

    def _follow_form(self):
        """W-2 and 1099-NEC are for one person: move to an entry they apply to."""
        self.lines.setRowCount(0)
        try:
            value = svc.default_subject(self.window.workspace, self.form.currentData(), self._subject())
        except (TaxFormError, ValueError) as error:
            self.notice.setText(str(error))
            return
        if value and self._index_of(value) >= 0:
            self.subject.setCurrentIndex(self._index_of(value))

    def _subject(self):
        value = self.subject.currentData()
        return tuple(value) if value else None

    def _show_details(self):
        self.details.setRowCount(0)
        chosen = self._subject()
        if chosen is None:
            return
        group, key = chosen
        saved = svc.profile(self.window.workspace)[group]
        saved = saved if group == "employer" else saved.get(key, {})
        for row, field in enumerate(svc.FIELDS[group]):
            self.details.insertRow(row)
            name = QTableWidgetItem(field)
            name.setFlags(Qt.ItemIsEnabled)
            self.details.setItem(row, 0, name)
            self.details.setItem(row, 1, QTableWidgetItem(saved.get(field, "")))

    def set_detail(self, field, value):
        for row in range(self.details.rowCount()):
            if self.details.item(row, 0).text() == field:
                self.details.item(row, 1).setText(value)
                return
        raise KeyError(field)

    def save_details(self):
        chosen = self._subject()
        if chosen is None:
            return
        values = {self.details.item(r, 0).text(): self.details.item(r, 1).text()
                  for r in range(self.details.rowCount())}
        try:
            svc.save_details(self.window.workspace, chosen[0], chosen[1], values)
        except (TaxFormError, ValueError) as error:
            self.notice.setText(f"Not saved: {error}")
            return
        self.notice.setText("Details saved in the company file.")

    def preview(self):
        """Returns the PDF maker, or None with the reason shown."""
        self.lines.setRowCount(0)
        try:
            lines, make = svc.build(self.window.workspace, self.form.currentData(),
                                    quarter=self.quarter.currentData(), subject=self._subject() or ("employer", ""),
                                    deposits=self.deposits.text(), year=int(self.year.currentText()))
        except (TaxFormError, ValueError) as error:
            self.notice.setText(str(error))
            return None
        for row, (name, value) in enumerate(lines):
            self.lines.insertRow(row)
            self.lines.setItem(row, 0, QTableWidgetItem(name))
            cell = QTableWidgetItem(value)
            cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.lines.setItem(row, 1, cell)
        self.notice.setText("")
        return make

    def save_to(self, path):
        make = self.preview()
        if make is None:
            return False
        try:
            data = make()
            Path(path).write_bytes(data)
        except (TaxFormError, ValueError, OSError) as error:
            self.notice.setText(f"No file was written: {error}")
            return False
        self.notice.setText(f"Saved {path}. The file contains taxpayer numbers; store it safely.")
        return True

    def save_pdf(self):
        form = self.form.currentData()
        name, kind = f"{form}-2026.pdf", "PDF (*.pdf)"
        if form == "dewages":
            name, kind = f"de-leave-wages-2026-Q{self.quarter.currentIndex() + 1}.csv", "CSV (*.csv)"
        if form == "txwages":
            name, kind = f"tx-wages-{self.year.currentText()}-Q{self.quarter.currentIndex() + 1}.csv", "CSV (*.csv)"
        if form == "mswages":
            name, kind = "UIWAGE.TXT", "Text (*.txt)"
        if form == "deuiwages":
            name, kind = f"de-ui-wages-{self.year.currentText()}-Q{self.quarter.currentIndex() + 1}.txt", "Text (*.txt)"
        path, _ = QFileDialog.getSaveFileName(self, "Save tax form", name, kind)
        if path:
            self.save_to(path)
