"""Statement page viewer: show the saved PDF page or picture behind an imported line.

The viewer draws the page, reads its text with the PDF text layer or Tesseract, and shows how sure that
reading is. It never posts or changes anything in the ledger. A reviewed correction changes only the saved bank
line and keeps a reason and audit record; wrong dates, amounts or signs can also be corrected with Edit line in
Bank review before posting.
"""
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from aera import ocr

LINE_HEADERS = ("Date", "Description", "Amount")
REVIEW_NOTE = ("This window never posts or changes the ledger. Check each date, amount and sign against the "
               "page. Correct wrong values here or with Edit line in Bank review before posting; a correction "
               "changes only the saved bank line and keeps a reason and audit record.")
DEFAULT_CONFIDENCE = ("The text has not been read in this window yet. Choose Read page to see the text, its "
                      "method (PDF text layer or OCR) and its confidence.")


class StatementViewerDialog(QDialog):
    """Show one page of a saved statement. A reviewed correction saves the bank line, never the ledger."""

    def __init__(self, parent=None, *, data, file_name="", page=1, provider_id="", line=None, confidence=None,
                 extract=None, dpi=ocr.STATEMENT_DPI, store=None, actor="", on_saved=None):
        super().__init__(parent)
        self.setWindowTitle("Statement page")
        self._data = bytes(data or b"")
        self._file_name = str(file_name or "")
        self.file_name = self._file_name
        self._dpi = dpi
        self._extract = extract
        self.provider_id = str(provider_id or "")
        self.line = dict(line or {})
        self.store = store
        self.actor = str(actor or "aera-statement-viewer")
        self.on_saved = on_saved
        self.saved_result = None
        self._statement_report = None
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

        # Reviewed corrections change the saved bank line only, never the ledger. Opened from Bank review
        # the dialog receives the company store and provider id; opened for another attachment it stays read-only.
        self.correction_box = QGroupBox("Correct this bank line")
        correction_layout = QVBoxLayout(self.correction_box)
        correction_form = QFormLayout()
        self.correct_date = QLineEdit(str(self.line.get("date", "")))
        self.correct_date.setAccessibleName("Corrected bank line date (YYYY-MM-DD)")
        self.correct_description = QLineEdit(str(self.line.get("description", "")))
        self.correct_description.setAccessibleName("Corrected bank line description")
        self.correct_amount = QLineEdit(str(self.line.get("amount", "")))
        self.correct_amount.setAccessibleName("Corrected bank line amount (minus for money out)")
        self.correct_reason = QLineEdit()
        self.correct_reason.setAccessibleName("Reason for the bank line correction")
        self.correct_reason.setPlaceholderText("Required: why the page shows a different value")
        correction_form.addRow("Date (YYYY-MM-DD)", self.correct_date)
        correction_form.addRow("Description", self.correct_description)
        correction_form.addRow("Amount", self.correct_amount)
        correction_form.addRow("Reason", self.correct_reason)
        correction_layout.addLayout(correction_form)
        self.save_correction_button = QPushButton("Save correction to bank line")
        self.save_correction_button.setAccessibleName("Save reviewed bank line correction")
        self.save_correction_button.clicked.connect(lambda _c=False: self.save_correction())
        self.correct_hint = QLabel("Only unmatched or categorised imported lines can be corrected. "
                                   "Nothing is posted and the ledger does not change. Matched or posted lines "
                                   "are refused.")
        self.correct_hint.setWordWrap(True)
        correction_layout.addWidget(self.correct_hint)
        correction_layout.addWidget(self.save_correction_button)
        can_correct = bool(self.store is not None and self.provider_id)
        for widget in (self.correct_date, self.correct_description, self.correct_amount, self.correct_reason,
                       self.save_correction_button):
            widget.setEnabled(can_correct)
        if not can_correct:
            self.correct_hint.setText("Open this statement page from Bank review for an imported line to correct "
                                      "its date, description or amount. This view stays read-only.")
        self.history_label = QLabel("")
        self.history_label.setWordWrap(True)
        self.history_label.setAccessibleName("Bank line correction history")
        self.diagnostics_label = QLabel("")
        self.diagnostics_label.setWordWrap(True)
        self.diagnostics_label.setAccessibleName("Statement review diagnostics")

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
        for widget in (self.confidence_label, self.text, self.lines_table, self.diagnostics_label,
                       self.correction_box, self.history_label, self.notice):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        self.resize(980, 900)
        self._refresh_diagnostics()
        self._refresh_history()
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
        self.notice.setText("Page read. Check each value against the page. Correct wrong values here or with Edit "
                            "line in Bank review before posting. This window does not post.")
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
            self._statement_report = None
            self._refresh_diagnostics()
            return
        pages = [dict(entry, page=self.page, text=text, confidence=confidence)]
        report = ocr.statement_lines_report(pages, year)
        self._statement_report = report
        for found in report["lines"]:
            if found["page"] != self.page:
                continue
            row = self.lines_table.rowCount()
            self.lines_table.insertRow(row)
            for column, value in enumerate((found["date"], found["description"], format(found["amount"], "f"))):
                self.lines_table.setItem(row, column, QTableWidgetItem(str(value)))
        self._refresh_diagnostics()

    def _page_statement_report(self):
        report = self._statement_report
        if not report:
            return None
        lines = [line for line in report.get("lines", []) if line.get("page") == self.page]
        unresolved = [row for row in report.get("unresolved", []) if row.get("page") == self.page]
        return {"lines": lines, "unresolved": unresolved, "pages": report.get("pages", [])}

    def _refresh_diagnostics(self):
        """Show statement-vs-saved mismatches for this page. Reads only; changes nothing."""
        report = self._page_statement_report()
        if report is None:
            self.diagnostics_label.setText("Read the page to compare its lines with the saved bank lines.")
            return
        flags = []
        for line in report["lines"]:
            if line.get("flags"):
                flags.extend(str(flag) for flag in line["flags"])
        prefix = (f"Page lines: {len(report['lines'])} read, {len(report['unresolved'])} unresolved"
                  + (f" (flags: {', '.join(sorted(set(flags)))})" if flags else "") + ".")
        if self.store is None:
            self.diagnostics_label.setText(prefix)
            return
        try:
            from aera import statement_review
            result = statement_review.diagnose_saved(self.store, report, page=self.page)
        except (ValueError, PermissionError) as error:
            self.diagnostics_label.setText(f"{prefix} Comparison not available: {error}")
            return
        counts = result["counts"]
        rows = [row for row in result["rows"] if row.get("matched_provider_id") == self.provider_id]
        mine = rows[0] if rows else None
        if mine is not None and mine.get("differences"):
            statement_row = mine.get("statement") or {}
            saved_row = mine.get("saved") or {}
            detail = "; ".join(f"{field}: page {statement_row.get(field)} vs saved {saved_row.get(field)}"
                               for field in mine["differences"])
            prefix += f" This line differs: {detail}."
        elif mine is not None and mine.get("unresolved"):
            prefix += f" This line needs review: {', '.join(mine['unresolved'])}."
        prefix += (f" Page comparison: {counts.get('match', 0)} match, {counts.get('mismatch', 0)} different, "
                   f"{counts.get('missing_in_books', 0)} missing in books, "
                   f"{counts.get('missing_from_statement', 0)} saved not on page.")
        self.diagnostics_label.setText(prefix)

    def _refresh_history(self):
        if self.store is None or not self.provider_id:
            self.history_label.setText("No correction history is available for this view.")
            return
        try:
            from aera import statement_review
            rows = statement_review.review_history(self.store, self.provider_id)
        except (ValueError, PermissionError) as error:
            self.history_label.setText(f"Correction history not available: {error}")
            return
        if not rows:
            self.history_label.setText("No corrections saved for this bank line yet.")
            return
        latest = rows[-1]
        self.history_label.setText(
            f"{len(rows)} saved correction(s) for this line. Last: {latest.get('reviewed_at', '')} by "
            f"{latest.get('actor', '')} - {latest.get('reason', '')}. Ledger changed: no.")

    def _statement_line_for_page(self):
        report = self._page_statement_report()
        if not report or not report["lines"]:
            return None
        target = self.line
        for field in ("description", "date", "amount"):
            wanted = str(target.get(field, "")).strip()
            if wanted:
                for row in report["lines"]:
                    value = str(row.get(field, "")).strip()
                    if value == wanted or (field == "amount" and value.lstrip("-").lstrip("0") == wanted.lstrip("-").lstrip("0")):
                        return dict(row)
        return None

    def save_correction(self, reason=None):
        """Save the reviewed date, description or amount to the saved bank line, with an audit record.

        Nothing is posted; matched and posted lines are refused by statement_review. Returns the result or None.
        """
        if self.store is None or not self.provider_id:
            self.notice.setText("Not corrected: open this page from Bank review for an imported line first.")
            return None
        reason_text = str(self.correct_reason.text() if reason is None else reason).strip()
        if not reason_text:
            self.notice.setText("Not corrected: enter a reason for the change. Nothing was changed.")
            return None
        values = {"date": self.correct_date.text().strip(), "description": self.correct_description.text().strip(),
                  "amount": self.correct_amount.text().strip()}
        try:
            from aera import statement_review
            statement_line = self._statement_line_for_page()
            flags = list((statement_line or {}).get("flags") or [])
            confidence = (statement_line or {}).get("confidence")
            result = statement_review.apply_reviewed_correction(
                self.store, self.provider_id, date=values["date"], amount=values["amount"],
                description=values["description"], actor=self.actor, reason=reason_text, page=self.page,
                statement_line=statement_line, flags=flags, confidence=confidence)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not corrected: {error} Nothing was changed.")
            return None
        self.saved_result = result
        self.line = dict(result["line"])
        self.line_label.setText(f"Imported line: {self.line.get('date', '')}  {self.line.get('description', '')}  "
                                f"{self.line.get('amount', '')}")
        self.line_label.setVisible(True)
        self.correct_reason.clear()
        self._refresh_history()
        self._refresh_diagnostics()
        if self.on_saved is not None:
            self.on_saved(self.line)
        self.notice.setText("Correction saved to the imported bank line with a reason and audit record. "
                            "The ledger was not changed and nothing was posted.")
        return result
