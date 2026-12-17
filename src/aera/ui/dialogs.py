"""Company switcher dialog. It only chooses a path; services open the company."""
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout)

COMPANY_FILTER = "Aera company (*.aera)"


class CompanySwitcher(QDialog):
    """Lists recent company files. Enter or Open accepts the selected row; Browse opens a file dialog."""

    def __init__(self, recent_paths, start_dir, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Switch company")
        self.selected_path = None
        self._start_dir = start_dir
        layout = QVBoxLayout(self)
        self.empty_notice = QLabel("No recent companies. Use Browse to choose a company file.")
        self.list = QListWidget()
        for path in recent_paths:
            self.list.addItem(QListWidgetItem(str(path)))
        self.list.itemActivated.connect(lambda _item: self.open_selected())
        self.empty_notice.setVisible(not recent_paths)
        self.list.setVisible(bool(recent_paths))
        layout.addWidget(self.empty_notice)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        self.open_button = QPushButton("Open")
        self.browse_button = QPushButton("Browse...")
        self.cancel_button = QPushButton("Cancel")
        self.open_button.clicked.connect(self.open_selected)
        self.browse_button.clicked.connect(self.browse)
        self.cancel_button.clicked.connect(self.reject)
        self.open_button.setEnabled(bool(recent_paths))
        for button in (self.open_button, self.browse_button, self.cancel_button):
            row.addWidget(button)
        layout.addLayout(row)
        if recent_paths:
            self.list.setCurrentRow(0)

    def open_selected(self):
        item = self.list.currentItem()
        if item is None:
            return
        self.selected_path = item.text()
        self.accept()

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open company", self._start_dir, COMPANY_FILTER)
        if path:
            self.selected_path = path
            self.accept()
