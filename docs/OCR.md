# Text recognition (OCR) and the statement page viewer

Status as of 2026-12-28. This note covers the OCR reading of receipts and PDF statements, the statement
parsing/review corrections and the desktop statement page viewer. It does not claim that a new Windows
installer was built or tested in this session. Tesseract 5.5.6 and pypdfium2 were run on Linux from a
portable local install; the Windows bundle remains unverified.

## How reading works

- PDF text layers are read first with `pypdf`. Only pages with no text layer are drawn and read by OCR.
- Tesseract (Apache-2.0) is a separate program. Aera runs it with `--psm 6 tsv` and reads the words and
  confidence values from the TSV output. No Tesseract code is linked into Aera.
- `pypdfium2==5.15.2` draws PDF pages (it carries PDFium). `pillow==11.3.0` turns rendered pages and pictures
  into PNG and fixes EXIF rotation on phone pictures. Both are pinned in `packaging/requirements-ocr.txt`.
- A scanned page is only accepted with a year, because statement dates often have no year. Nothing is posted
  automatically: OCR results go to the normal bank review or receipt check, where the user must review them.

## Where Aera looks for Tesseract

`aera.ocr.find_tesseract()` uses the first one that exists:

1. `AERA_TESSERACT`, when set (an explicit path; a missing file does not silently fall back).
2. The copy bundled beside a packaged Aera: `tesseract/tesseract.exe` (or `tesseract/tesseract`) under
   `sys._MEIPASS` (PyInstaller's `_internal` folder) or beside the program, and `_internal/tesseract` beside it.
   Its `tessdata` folder is passed as `TESSDATA_PREFIX`.
3. `tesseract` on `PATH`.
4. On Windows, `C:\Program Files\Tesseract-OCR\tesseract.exe` and the `Program Files (x86)` path.

When no program is found, the message tells the user that the Windows desktop build includes Tesseract and that
`AERA_TESSERACT` or an install is the fallback. `pypdfium2` or Pillow missing gives a separate clear message.

## Windows build wiring

- `packaging/requirements-ocr.txt`: `pypdfium2==5.15.2`, `pillow==11.3.0`. Installed by the Windows
  workflows and by `scripts/build-windows.ps1`.
- `packaging/stage-tesseract.ps1`: downloads the official Tesseract 5.5.6 installer for Windows x64
  (`tesseract-ocr-w64-setup-5.5.6.20261219.exe` from the `tesseract-ocr/tesseract` 5.5.6 GitHub release),
  checks SHA-256 `094084a2c183be3b2d834ae5e15a942ebb85695ea164b1364e50d650c931d7e8`, and installs it silently
  into `build/tesseract`. It requires `tesseract.exe` and `tessdata/eng.traineddata` after install.
  The upstream installer is not code-signed. Source read 2026-12-25:
  <https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.6>.
- `packaging/aera-windows.spec`: copies `build/tesseract` (or `AERA_TESSERACT_BUNDLE_DIR`) into the bundle as
  `tesseract/`, and collects `pypdfium2`, `pypdfium2_raw` (the PDFium library), `pypdfium2_cfg` and `PIL`.
  When `AERA_REQUIRE_BUNDLED_OCR=1` (set by the Windows workflows and `scripts/build-windows.ps1 -Package`), a
  missing `tesseract.exe`, English language data or OCR Python package stops the build.
- `.github/workflows/windows-build.yml`, `windows-bundled-build.yml`, `windows-exe-selfcheck.yml`: install the
  OCR requirements, stage Tesseract, build with `AERA_REQUIRE_BUNDLED_OCR=1`, and check that the built folder
  contains `tesseract.exe`, `tessdata/eng.traineddata` and a PDFium library. `windows-native-gate.yml` installs
  the OCR requirements so the scanned-page test can run on Windows.
- **Not verified here:** the staging script and PyInstaller spec changes were written on Linux and were not run
  on a Windows runner. The package layout check and a real bundled Tesseract run still need a Windows build.

## Statement page viewer (desktop)

On **Documents: attachments per transaction** choose **Statement pages...**:

- Every line imported from a kept PDF statement is listed with its date, description, amount, page and status.
  Choosing one opens the saved statement file at that page. The imported line's fields and source id are shown
  above the page picture.
- Other saved PDF and picture attachments (for example a receipt or a statement attached to a transaction) are
  listed too; they open at page 1. Text files and other formats are not listed.
- The dialog draws the page with `pypdfium2` (PDF pages keep their rotation) or shows a picture with EXIF rotation
  fixed. **Previous page** / **Next page** and the page number box move through a PDF.
- **Read page** reads the page: a PDF page with a text layer shows `PDF text layer ... Confidence: 100%`; a scan
  or picture shows `OCR (Tesseract) ... Confidence: N%`, with a low-confidence warning under 80%. The text read
  from the page appears below, and lines on that page that fit the statement pattern are listed for checking.
- Password-protected, damaged, empty and out-of-range PDFs show the reason in the dialog instead of failing
  silently; the same applies to damaged pictures.
- The window never posts or changes anything in the ledger. A reviewed correction (with a reason) updates only
  the saved bank line and appends an audit record to `statement_reviews`; wrong values can also be corrected with
  Edit line in Bank review before posting.

The Bank review page now also has a **Statement page...** button that opens the selected PDF-imported line's
kept statement page directly in the same viewer (added 2026-12-25). Lines without a kept PDF page show a plain
message. The button does not post or change the line; saving a correction requires a reason and keeps history.

**Statement parsing and corrections (2026-12-28):** statement rows with ambiguous debit/credit cells, a missing
reliable amount, a missing year or an invalid date are marked unresolved instead of guessed. Balance mismatches
and low OCR confidence are flagged. PDF import fails closed while unresolved rows remain. The Bank review
statement viewer can save a reviewed correction for an imported line; the correction updates only the saved
bank line, keeps the category, requires the records permission, refuses matched or posted lines, and appends an
audit record to `statement_reviews`. It does not post to the ledger or change a posted entry. The earlier notes
about itemized documents not posting inventory/COGS are also closed (see the feature registry).

## Licences and notices

- Tesseract OCR: Apache-2.0. Full text kept at `packaging/licenses/Tesseract-Apache-2.0.txt`.
- PDFium (inside pypdfium2): BSD-3-Clause / Apache-2.0. Apache text kept at
  `packaging/licenses/PDFium-Apache-2.0.txt`.
- pypdfium2: BSD-3-Clause (declared by the package, with build-dependency notices in its wheel).
  `packaging/licenses/pypdfium2-BSD-3-Clause.txt` is the copy from its wheel.
- Pillow: HPND; already collected by `scripts/collect_licenses.py` (`pillow` is in its list).
- `scripts/collect_licenses.py` now lists `pypdfium2` in `BUNDLED` (with its BSD-3-Clause / Apache-2.0 fallback
  texts) and adds Tesseract and PDFium entries to `THIRD_PARTY_NOTICES.txt`. `collect()` was run on Linux after
  the change and wrote the notices and the three OCR licence files.

## What was checked

- `tests/test_ocr.py`: bundled lookup and override, `TESSDATA_PREFIX` for the bundled program, timeouts and start
  failures, PDF and picture page drawing, rotated pages, out-of-range pages, encrypted, damaged and empty PDFs,
  and scanned pages with an injected OCR function. The real Tesseract picture test passed on Linux 2026-12-28
  with portable Tesseract 5.5.6.
- `tests/test_statement_parsing.py` and `tests/test_statement_review.py` (added 2026-12-28): unresolved-row
  fail-closed parsing, correction history, posted/matched refusal and permission checks.
- `tests/ui/test_attachments_ocr.py`: statement source listing for imported PDF lines and attachments, opening a
  line at its page, page navigation, text-layer and OCR confidence display, low-confidence warning, refused
  files, picture pages, and a check that reading changes no saved bank line.
- `tests/test_package_bundle.py` (`OcrPackagingTests`): pins, spec, staging script, workflows and license files
  are present as expected. These are text checks, not a Windows build.
- `tests/ui/test_banking_statement_page.py` (added 2026-12-25): the Bank review **Statement page...** path opens
  page 2 of a synthetic PDF statement, reads its text layer at 100% confidence, leaves postings and bank line
  statuses unchanged, and reports lines without a kept PDF page.
