"""Desktop dialog for the report designer (aera.ui.report_designer)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QVBoxLayout)

from aera.ui import report_designer as rd
from aera.ui import services


class ReportDesignDialog(QDialog):
    """Choose columns (ticked, in list order; drag to reorder), accounts, filters, sorting and a subtotal."""

    def __init__(self, workspace, parent=None, design=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Design a report")
        design = design or {}
        form = QFormLayout()
        self.name = QLineEdit(design.get("name", ""))
        form.addRow("Report name", self.name)
        self.columns = QListWidget()
        self.columns.setAccessibleName("Columns, ticked ones shown in this order")
        self.columns.setDragDropMode(QListWidget.InternalMove)
        chosen = design.get("columns") or ["date", "description", "account", "amount"]
        headings = dict(rd.columns(workspace))
        for key in [*chosen, *(k for k in headings if k not in chosen)]:
            item = QListWidgetItem(headings.get(key, key))
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if key in chosen else Qt.Unchecked)
            self.columns.addItem(item)
        form.addRow("Columns (drag to reorder)", self.columns)
        types, names, _cash = services.company_types(workspace)
        self.accounts = QListWidget()
        self.accounts.setAccessibleName("Only these accounts; none ticked means all")
        for identity in sorted(types, key=lambda a: (names.get(a) or a).casefold()):
            item = QListWidgetItem(names.get(identity) or identity)
            item.setData(Qt.UserRole, identity)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if identity in (design.get("accounts") or ()) else Qt.Unchecked)
            self.accounts.addItem(item)
        form.addRow("Only these accounts", self.accounts)
        self.contains = QLineEdit(design.get("contains", ""))
        self.minimum, self.maximum = QLineEdit(design.get("minimum", "")), QLineEdit(design.get("maximum", ""))
        form.addRow("Description contains", self.contains)
        form.addRow("Smallest amount", self.minimum)
        form.addRow("Largest amount", self.maximum)
        tags = [(k[4:], n) for k, n in rd.columns(workspace) if k.startswith("tag:")]
        self.tag, self.subtotal = QComboBox(), QComboBox()
        self.tag.addItem("(any)", "")
        self.subtotal.addItem("(none)", "")
        self.subtotal.addItem("Account", "account")
        for word, label in tags:
            self.tag.addItem(label, word)
            self.subtotal.addItem(label, f"tag:{word}")
        self.tag.setCurrentIndex(max(self.tag.findData(design.get("tag", "")), 0))
        self.subtotal.setCurrentIndex(max(self.subtotal.findData(design.get("subtotal", "")), 0))
        self.tag_value = QLineEdit(design.get("tag_value", ""))
        form.addRow("Only lines tagged with", self.tag)
        form.addRow("Tag value", self.tag_value)
        self.sort = QComboBox()
        for key in rd.SORTS:
            self.sort.addItem(key.capitalize(), key)
        self.sort.setCurrentIndex(max(self.sort.findData(design.get("sort", "date")), 0))
        self.descending = QCheckBox("Largest or latest first")
        self.descending.setChecked(bool(design.get("descending")))
        form.addRow("Sort by", self.sort)
        form.addRow("", self.descending)
        form.addRow("Subtotal by", self.subtotal)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.notice)
        layout.addWidget(buttons)

    def design(self):
        def ticked(box):
            return [box.item(i).data(Qt.UserRole) for i in range(box.count())
                    if box.item(i).checkState() == Qt.Checked]
        return {"name": self.name.text(), "columns": ticked(self.columns), "accounts": ticked(self.accounts),
                "contains": self.contains.text(), "minimum": self.minimum.text(), "maximum": self.maximum.text(),
                "tag": self.tag.currentData(), "tag_value": self.tag_value.text(), "sort": self.sort.currentData(),
                "descending": self.descending.isChecked(), "subtotal": self.subtotal.currentData()}

    def save(self):
        try:
            self.saved = rd.save(self.workspace, self.design())
        except (rd.DesignError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.accept()
