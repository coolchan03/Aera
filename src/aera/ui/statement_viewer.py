"""Statement page viewer: show the saved PDF page or picture behind an imported line.

Review only. The viewer draws the page, can read its text with the PDF text layer or Tesseract, and shows how
sure that reading is. It never saves, changes or posts anything in the ledger. Correct wrong dates, amounts or
signs with Edit line in Bank review before posting.
"""
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
                               QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from aera import ocr

LINE_HEADERS = ("Date", "Description", "Amount")
REVIEW_NOTE = ("Review only: this window never posts or changes the ledger. Check each date, amount and sign "
               "against the page. Correct wrong dates, amounts or signs with Edit line in Bank review before posting.")
DEFAULT_CONFIDENCE = ("The text has not been read in this window yet. Choose Read page to see the text, its "
                      "method (PDF text layer or OCR) and its confidence.")


class StatementViewerDialog(QDialog):
    """Show one page of a saved statement. Nothing is saved or posted from this dialog."""

    def __init__(self, parent=None, *, data, file_name="", page=1, provider_id="", line=None, confidence=None,
                 extract=None, dpi=ocr.STATEMENT_DPI):
        super().__init__(parent)
        self.setWindowTitle("Statement page")
        self._data = bytes(data or b"")
        self._file_name = str(file_name or "")
        self.file_name = self._file_name
        self._dpi = dpi
        self._extract = extract
        self.provider_id = str(provider_id or "")
        self.line = dict(line or {})
        self.page = max(1, int(page or 1))
        self.page_count = 0
        self.image_bytes = b""
        self.image_error = ""
        self.extracted_pages = []

        self.heading = QLabel("<h2>Statement page</h2>")
        self.file_label = QLabel(self._file_name or "Statement")
        self.file_label.setWordWrap(True)
        self.file_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.source_label = QLabel("")
        self.source_label.setWordWrap(True)
        self.source_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if self.provider_id:
            self.source_label.setText(f"Source line: {self.provider_id}")
        self.source_label.setVisible(bool(self.provider_id))
        self.line_label = QLabel("")
        self.line_label.setWordWrap(True)
        if self.line:
            self.line_label.setText(
                f"Imported line: {self.line.get('date', '')}  {self.line.get('description', '')}  "
                f"{self.line.get('amount', '')}")
        self.line_label.setVisible(bool(self.line))
        self.review_note = QLabel(REVIEW_NOTE)
        self.review_note.setObjectName("warning")
        self.review_note.setWordWrap(True)

        self.image_label = QLabel()
        self.image_label.setObjectName("statementImage")
        self.image_label.setAccessibleName("Statement page picture")
        self.image_label.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.image_label.setWordWrap(True)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.image_label)

        self.previous = QPushButton("Previous page")
        self.previous.setAccessibleName("Previous statement page")
        self.next = QPushButton("Next page")
        self.next.setAccessibleName("Next statement page")
        self.page_spin = QSpinBox()
        self.page_spin.setAccessibleName("Statement page number")
        self.page_label = QLabel("")
        self.read_button = QPushButton("Read page")
        self.read_button.setAccessibleName("Read the text on this statement page")
        self.close_button = QPushButton("Close")
        self.previous.clicked.connect(lambda: self.go_to_page(self.page - 1))
        self.next.clicked.connect(lambda: self.go_to_page(self.page + 1))
        self.page_spin.valueChanged.connect(self.go_to_page)
        self.read_button.clicked.connect(self.read_page)
        self.close_button.clicked.connect(self.accept)

        page_row = QHBoxLayout()
        for widget in (self.previous, self.page_spin, self.page_label, self.next):
            page_row.addWidget(widget)
        page_row.addStretch(1)

        self.confidence_label = QLabel("")
        self.confidence_label.setWordWrap(True)
        if confidence is not None:
            try:
                self.confidence_label.setText(
                    f"Reading confidence recorded at import: {float(confidence):.0%}. Check it against the page.")
            except (TypeError, ValueError):
                self.confidence_label.setText(DEFAULT_CONFIDENCE)
        else:
            self.confidence_label.setText(DEFAULT_CONFIDENCE)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("Text read from the statement page")
        self.text.setPlaceholderText("The text read from this page appears here after you choose Read page.")
        self.text.setMaximumHeight(130)
        self.lines_table = QTableWidget(0, len(LINE_HEADERS))
        self.lines_table.setAccessibleName("Lines read on this statement page")
        self.lines_table.setHorizontalHeaderLabels(list(LINE_HEADERS))
        self.lines_table.verticalHeader().setVisible(False)
        self.lines_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.lines_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.lines_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.lines_table.setMaximumHeight(130)
        self.notice = QLabel("")
        self.notice.setWordWrap(True)

        buttons = QHBoxLayout()
        buttons.addWidget(self.read_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        for widget in (self.heading, self.file_label, self.source_label, self.line_label, self.review_note,
                       self.scroll):
            layout.addWidget(widget)
        layout.addLayout(page_row)
        for widget in (self.confidence_label, self.text, self.lines_table, self.notice):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        self.resize(980, 840)
        self._render(self.page)

    def _is_pdf(self):
        return self._data[:5] == b"%PDF-" or self._file_name.lower().endswith(".pdf")

    def _render(self, page):
        try:
            png, actual, pages = ocr.render_statement_page(self._data, self._file_name, page, dpi=self._dpi)
        except ocr.OcrError as error:
            self.image_bytes = b""
            self.image_error = str(error)
            self.page = max(1, int(page or 1))
            self.page_count = 0
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(f"Page not shown: {error}")
            self.page_spin.blockSignals(True)
            self.page_spin.setRange(1, 1)
            self.page_spin.setValue(1)
            self.page_spin.blockSignals(False)
            self.page_label.setText("Page not shown")
            self.previous.setEnabled(False)
            self.next.setEnabled(False)
            self._show_extracted_for_page()
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(png, "PNG"):
            self.image_bytes = b""
            self.image_error = "The page picture could not be shown."
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(f"Page not shown: {self.image_error}")
            return
        self.image_bytes = png
        self.image_error = ""
        self.image_label.setText("")
        self.image_label.setPixmap(pixmap)
        self.page, self.page_count = actual, pages
        self.page_spin.blockSignals(True)
        self.page_spin.setRange(1, pages)
        self.page_spin.setValue(actual)
        self.page_spin.blockSignals(False)
        self.page_label.setText(f"Page {actual} of {pages}")
        self.previous.setEnabled(actual > 1)
        self.next.setEnabled(actual < pages)
        self._show_extracted_for_page()

    def go_to_page(self, number):
        """Show another page of the same statement, when it has one."""
        target = max(1, min(int(number or 1), self.page_count or 1))
        if target == self.page and not self.image_error:
            return
        self.page = target
        self.notice.setText("")
        self._render(target)

    def read_page(self):
        """Read the current statement (PDF text layer or OCR) and show its confidence. Never posts."""
        if not self._data:
            self.notice.setText("Not read: the file is empty.")
            return
        try:
            if self._extract is not None:
                pages = list(self._extract(self._data))
            elif self._is_pdf():
                pages = ocr.pdf_pages(self._data)
            else:
                text, confidence = ocr.image_text(self._data)
                pages = [{"page": 1, "text": text, "confidence": round(float(confidence), 2), "method": "ocr"}]
        except ocr.OcrError as error:
            self.extracted_pages = []
            self.confidence_label.setText("The page was not read.")
            self.notice.setText(f"Not read: {error}")
            self._show_extracted_for_page()
            return
        self.extracted_pages = pages
        self.notice.setText("Page read. Check each value against the page. Correct wrong dates, amounts or signs "
                            "with Edit line in Bank review before posting. This window does not post.")
        self._show_extracted_for_page()

    def _line_year(self):
        day = str(self.line.get("date", ""))
        if len(day) >= 4 and day[:4].isdigit():
            return int(day[:4])
        found = re.search(r"\b(?:19|20)\d{2}\b", self.text.toPlainText())
        return int(found.group(0)) if found else None

    def _show_extracted_for_page(self):
        self.text.clear()
        self.lines_table.setRowCount(0)
        entry = next((item for item in self.extracted_pages if item.get("page") == self.page), None)
        if entry is None:
            if self.extracted_pages:
                self.confidence_label.setText(f"No text was recorded for page {self.page}.")
            return
        text = str(entry.get("text") or "")
        method = str(entry.get("method") or "")
        try:
            confidence = float(entry.get("confidence", 0.0) or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if method == "text":
            self.confidence_label.setText("Method: PDF text layer (the file's own text). Confidence: 100%.")
        else:
            label = "OCR (Tesseract)" if method == "ocr" else (method or "text recognition")
            low = " Low confidence: check every value." if confidence < 0.8 else ""
            self.confidence_label.setText(f"Method: {label}. Confidence: {confidence:.0%}.{low}")
        self.text.setPlainText(text if text.strip() else "(no text was found on this page)")
        year = self._line_year()
        if not year or not text.strip():
            return
        pages = [dict(entry, page=self.page, text=text, confidence=confidence)]
        for found in ocr.statement_lines(pages, year):
            if found["page"] != self.page:
                continue
            row = self.lines_table.rowCount()
            self.lines_table.insertRow(row)
            for column, value in enumerate((found["date"], found["description"], format(found["amount"], "f"))):
                self.lines_table.setItem(row, column, QTableWidgetItem(str(value)))
