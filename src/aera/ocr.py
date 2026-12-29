"""Text from scanned receipts and statements (owner decision 2026-12-24: OCR on).

The engine is Tesseract (Apache-2.0), run as its own program so Aera links none of its code. Aera looks for it
at AERA_TESSERACT, then beside the packaged app (the Tesseract folder copied into the Windows build), then on
PATH, then where the Windows installer puts it. A PDF's own text layer is read first (pypdf); only pages with
no text are drawn (pypdfium2) and read by Tesseract. Nothing here posts: a receipt gives proposed fields and a
statement gives lines for the normal bank review, each with how sure it is.
"""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

WINDOWS_PATHS = (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")
BUNDLED_NAMES = ("tesseract.exe", "tesseract")
BUNDLED_SUBDIRS = ("tesseract", "_internal/tesseract")
INSTALL_HINT = ("Text recognition needs Tesseract. The Windows desktop build includes it. Otherwise set "
                "AERA_TESSERACT to the Tesseract program, install the tesseract-ocr package on Linux, or use the "
                "Windows Tesseract installer.")
STATEMENT_DPI = 120
OCR_DPI = 300


class OcrError(ValueError):
    """Refused or failed with a reason; nothing was saved."""


def _bundle_roots():
    """Folders where a packaged Aera keeps its bundled programs. Empty when running from source."""
    if not getattr(sys, "frozen", False):
        return []
    roots = []
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        roots.append(Path(meipass))
    beside = Path(sys.executable).resolve().parent
    for folder in (beside, beside / "_internal"):
        if folder not in roots:
            roots.append(folder)
    return roots


def bundled_tesseract():
    """(program, tessdata folder) for the Tesseract copied with a packaged build, or ("", "")."""
    for root in _bundle_roots():
        for subdir in BUNDLED_SUBDIRS:
            folder = root / subdir
            for name in BUNDLED_NAMES:
                program = folder / name
                if program.is_file():
                    tessdata = folder / "tessdata"
                    return str(program), str(tessdata) if tessdata.is_dir() else ""
    return "", ""


def find_tesseract():
    """The Tesseract program's path, or "" when it isn't installed."""
    named = os.environ.get("AERA_TESSERACT", "").strip()
    if named:
        return named if Path(named).is_file() else ""
    bundled, _data = bundled_tesseract()
    if bundled:
        return bundled
    found = shutil.which("tesseract")
    if found:
        return found
    return next((p for p in WINDOWS_PATHS if os.name == "nt" and Path(p).is_file()), "")


def _tesseract_env(program):
    """Environment for Tesseract. A bundled copy points TESSDATA_PREFIX at its own language data."""
    env = os.environ.copy()
    bundled, tessdata = bundled_tesseract()
    if bundled and tessdata and Path(program).resolve() == Path(bundled).resolve():
        env["TESSDATA_PREFIX"] = tessdata
    return env


def image_text(data, *, run=None):
    """(text, confidence 0..1) from an image's bytes. run is for tests: it gets the argument list and returns
    Tesseract's TSV output."""
    if run is None:
        program = find_tesseract()
        if not program:
            raise OcrError(INSTALL_HINT)

        def run(args):
            try:
                done = subprocess.run([program, *args], capture_output=True, timeout=120,
                                      env=_tesseract_env(program))
            except subprocess.TimeoutExpired:
                raise OcrError("Tesseract took too long to read the picture. Try a smaller or clearer image.") from None
            except OSError as error:
                raise OcrError(f"Tesseract could not start ({error.__class__.__name__}). {INSTALL_HINT}") from None
            if done.returncode != 0:
                raise OcrError("Tesseract could not read the picture: "
                               + done.stderr.decode("utf-8", "replace").strip()[:200])
            return done.stdout.decode("utf-8", "replace")
    with tempfile.TemporaryDirectory() as folder:
        picture = Path(folder) / "page"
        picture.write_bytes(data)
        tsv = run([str(picture), "stdout", "--psm", "6", "tsv"])
    lines, scores = {}, []
    for row in tsv.splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) < 12 or not cells[11].strip():
            continue
        try:
            confidence = float(cells[10])
        except ValueError:
            continue
        if confidence < 0:
            continue
        key = (int(cells[2]), int(cells[3]), int(cells[4]))  # block, paragraph, line
        lines.setdefault(key, []).append(cells[11])
        scores.append(confidence)
    text = "\n".join(" ".join(words) for _key, words in sorted(lines.items()))
    return text, (sum(scores) / len(scores) / 100 if scores else 0.0)


def _read_pdf(data):
    """A pypdf reader for data. Refuses empty, encrypted, malformed or page-less PDFs with a clear reason."""
    payload = bytes(data) if isinstance(data, (bytes, bytearray)) else b""
    if not payload:
        raise OcrError("The file is empty.")
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(payload))
    except Exception as error:
        raise OcrError(f"This PDF can't be read ({error.__class__.__name__}).") from None
    try:
        encrypted = bool(reader.is_encrypted)
        pages = len(reader.pages) if not encrypted else 0
    except Exception as error:
        raise OcrError(f"This PDF can't be read ({error.__class__.__name__}).") from None
    if encrypted:
        raise OcrError("This PDF is password-protected. Remove the password and try again.")
    if pages == 0:
        raise OcrError("This PDF has no pages.")
    return reader


def pdf_page_count(data):
    """How many pages a PDF has. Raises OcrError when it can't be read, is encrypted or is empty."""
    return len(_read_pdf(data).pages)


def _page_bitmap(pdf, number, dpi):
    """A rendered PDF page as an image that can be saved or converted. The caller closes it."""
    pdf_page = pdf[number - 1]
    try:
        return pdf_page.render(scale=max(24, float(dpi)) / 72)
    finally:
        pdf_page.close()


def _pdf_png(pdf, number, dpi):
    try:
        bitmap = _page_bitmap(pdf, number, dpi)
    except OcrError:
        raise
    except Exception as error:
        raise OcrError(f"Page {number} of this PDF can't be drawn ({error.__class__.__name__}).") from None
    try:
        image = bitmap.to_pil()
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()
    except Exception as error:
        raise OcrError(f"Page {number} of this PDF can't be drawn ({error.__class__.__name__}).") from None
    finally:
        bitmap.close()


def _open_pdfium(data):
    try:
        import pypdfium2
    except ImportError:
        raise OcrError("Reading or drawing PDF pages needs the pypdfium2 package. Install pypdfium2, or use a "
                       "Windows build of Aera, which includes it.") from None
    try:
        return pypdfium2.PdfDocument(bytes(data))
    except Exception as error:
        raise OcrError(f"This PDF can't be drawn ({error.__class__.__name__}).") from None


def pdf_pages(data, *, ocr=None):
    """[{page, text, confidence, method}] for each page of a PDF: "text" pages have a text layer (confidence 1),
    "ocr" pages were drawn and read. ocr is for tests: it takes PNG bytes and returns (text, confidence)."""
    reader = _read_pdf(data)
    layers = []
    for number, page in enumerate(reader.pages, 1):
        try:
            layers.append((page.extract_text() or "").strip())
        except Exception as error:
            raise OcrError(f"Page {number} of this PDF can't be read ({error.__class__.__name__}).") from None
    engine = None
    out = []
    try:
        for number, text in enumerate(layers, 1):
            if text:
                out.append({"page": number, "text": text, "confidence": 1.0, "method": "text"})
                continue
            if engine is None:
                engine = _open_pdfium(data)
            png = _pdf_png(engine, number, OCR_DPI)
            found, confidence = (ocr or image_text)(png)
            out.append({"page": number, "text": found, "confidence": round(confidence, 2), "method": "ocr"})
    finally:
        if engine is not None:
            engine.close()
    return out


def render_statement_page(data, file_name="", page=1, *, dpi=STATEMENT_DPI):
    """(png_bytes, page, page_count) for one page of a PDF statement or for a picture.

    A PDF page is drawn with pypdfium2 (which applies the page's rotation and needs no external program). Pictures
    are turned upright from their EXIF rotation and saved as PNG. Raises OcrError with a clear reason for an empty,
    password-protected, damaged or out-of-range page. Nothing is saved or posted.
    """
    payload = bytes(data) if isinstance(data, (bytes, bytearray)) else b""
    if not payload:
        raise OcrError("The file is empty.")
    name = str(file_name or "").lower()
    if payload[:5] == b"%PDF-" or name.endswith(".pdf"):
        reader = _read_pdf(payload)
        pages = len(reader.pages)
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= pages:
            raise OcrError(f"Page {page} is not in this PDF. It has {pages} page{'s' if pages != 1 else ''}.")
        engine = _open_pdfium(payload)
        try:
            return _pdf_png(engine, page, dpi), page, pages
        finally:
            if engine is not None:
                engine.close()
    if isinstance(page, bool) or page != 1:
        raise OcrError(f"A picture has only one page; page {page} was requested.")
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise OcrError("Showing a picture needs the Pillow package. Install Pillow, or use a Windows build of "
                       "Aera, which includes it.") from None
    try:
        with Image.open(io.BytesIO(payload)) as picture:
            picture.load()
            fixed = ImageOps.exif_transpose(picture)
            if fixed.mode not in ("RGB", "RGBA"):
                fixed = fixed.convert("RGB")
            out = io.BytesIO()
            fixed.save(out, format="PNG")
            return out.getvalue(), 1, 1
    except Exception as error:
        raise OcrError(f"This picture can't be read ({error.__class__.__name__}).") from None


_MONEY = r"-?\$?\(?\d{1,3}(?:,\d{3})*\.\d{2}\)?-?"
_DATES = ((re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), ("y", "m", "d")),
          (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), ("m", "d", "y")),
          (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2})\b"), ("m", "d", "yy")))


def money(text):
    """A Decimal from "1,234.56", "$12.00", "(5.00)" or "5.00-" (the last two negative)."""
    clean = text.strip()
    negative = clean.startswith("-") or clean.endswith("-") or (clean.startswith("(") and clean.endswith(")"))
    try:
        value = Decimal(re.sub(r"[^\d.]", "", clean))
    except InvalidOperation:
        raise OcrError(f"{text!r} is not an amount") from None
    return -value if negative else value


def _first_date(text):
    for pattern, order in _DATES:
        for found in pattern.finditer(text):
            parts = dict(zip(order, found.groups()))
            year = int(parts["y"]) if "y" in parts else 2000 + int(parts["yy"])
            try:
                return date(year, int(parts["m"]), int(parts["d"])).isoformat()
            except ValueError:
                continue
    return ""


def receipt_fields(text, confidence=1.0):
    """Proposed {vendor, date, total, confidence, notes} from a receipt's text. A field that can't be found is
    left empty, never guessed."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    notes = []
    vendor = next((line for line in lines if re.search(r"[A-Za-z]{3}", line) and not re.search(_MONEY, line)), "")
    total = ""
    for line in lines:
        if re.search(r"\b(grand\s+)?total\b|\bamount\s+due\b|\bbalance\s+due\b", line, re.I) \
                and not re.search(r"\bsub\s*-?total\b", line, re.I):
            amounts = re.findall(_MONEY, line)
            if amounts:
                total = format(money(amounts[-1]), "f")
    if not total:
        amounts = [money(a) for line in lines for a in re.findall(_MONEY, line)]
        if amounts:
            total = format(max(amounts), "f")
            notes.append("No line says Total; the largest amount was taken.")
    day = _first_date(text)
    for name, value in (("vendor", vendor), ("date", day), ("total", total)):
        if not value:
            notes.append(f"No {name} was found.")
    unresolved = [name for name, value in (("vendor", vendor), ("date", day), ("total", total)) if not value]
    return {"vendor": vendor, "date": day, "total": total, "confidence": round(confidence, 2), "notes": notes,
            "unresolved": unresolved}


# --- statement rows ---------------------------------------------------------------------------------
# A single amount column is read as signed (positive means money in, as the importer has always done).
# Explicit markers win: leading or trailing minus, parentheses or DR mean money out; + or CR mean money in.
# Debit/Credit columns need a header, a delimiter that keeps empty cells, a running balance that ties, or all
# three numeric columns. Anything else is put in the unresolved list instead of being guessed.
_DATE_TOKEN = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)"
_ROW_START = re.compile(rf"^(?P<date>{_DATE_TOKEN})(?=\s|\||$)\s*\|?\s*(?P<rest>.*)$")
_AMOUNT_NUM = r"(?:\d{1,3}(?:,\d{3})*|\d+)\.\d{2}"
_MONEY_FIELD = rf"(?:[+-]?\(?[$£€]?{_AMOUNT_NUM}\)?-?(?:\s*(?:DR|CR))?)"
_END_AMOUNT = re.compile(rf"(?:^|\s)(?P<token>{_MONEY_FIELD})\s*$", re.I)
_PLAIN_NUMBER = re.compile(rf"^{_AMOUNT_NUM}$")

_HEADER_LABELS = (
    ("transaction date", "date"), ("posted date", "date"), ("posting date", "date"),
    ("amount debited", "debit"), ("amount credited", "credit"), ("running balance", "balance"),
    ("withdrawals", "debit"), ("withdrawal", "debit"), ("debits", "debit"), ("debit", "debit"),
    ("payments", "debit"), ("payment", "debit"), ("credits", "credit"), ("credit", "credit"),
    ("deposits", "credit"), ("deposit", "credit"), ("balance", "balance"), ("amount", "amount"),
    ("description", "description"), ("details", "description"), ("narrative", "description"),
    ("transaction", "description"), ("payee", "description"), ("memo", "description"), ("date", "date"),
)
_HEADER_RE = re.compile(r"\b(?:" + "|".join(re.escape(label) for label, _kind in _HEADER_LABELS) + r")\b",
                        re.I)
_HEADER_KIND = dict(_HEADER_LABELS)


class _RowProblem(ValueError):
    """One statement row cannot be read without guessing. It is reported, never imported."""


def _header_columns(line):
    """Column kinds in order when the line is a statement table header, else None."""
    found = [(match.start(), _HEADER_KIND[match.group(0).lower()]) for match in _HEADER_RE.finditer(line)]
    kinds = [kind for _start, kind in found]
    if len(kinds) < 3 or "date" not in kinds:
        return None
    if not any(kind in ("amount", "debit", "credit") for kind in kinds):
        return None
    if any(kind in ("debit", "credit") for kind in kinds) and not {"debit", "credit"} <= set(kinds):
        return None
    if kinds.count("date") != 1:
        return None
    return kinds


def _money_token(token, *, allow_zero=False):
    """(amount, explicit sign marker present) from one statement amount field. Raises _RowProblem."""
    text = str(token or "").strip().upper()
    if not text:
        raise _RowProblem("missing amount")
    marker = ""
    for suffix in (" DR", " CR"):
        if text.endswith(suffix):
            marker, text = suffix.strip(), text[:-len(suffix)].rstrip()
            break
    parenthesized = text.startswith("(") and text.endswith(")")
    if parenthesized:
        text = text[1:-1].strip()
    trailing_minus = text.endswith("-")
    if trailing_minus:
        text = text[:-1].strip()
    currency = ""
    if text[:1] in ("+", "-"):
        currency, text = text[:1], text[1:].strip()
    if text[:1] in ("$", "£", "€"):
        text = text[1:].strip()
    if currency and (marker or parenthesized or trailing_minus):
        raise _RowProblem("conflicting sign marks on an amount")
    if marker == "DR" and trailing_minus:
        raise _RowProblem("conflicting sign marks on an amount")
    if marker == "CR" and (currency == "-" or trailing_minus):
        raise _RowProblem("conflicting sign marks on an amount")
    if not _PLAIN_NUMBER.fullmatch(text):
        raise _RowProblem("amount is not written with two decimal places")
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        raise _RowProblem("amount is not a decimal") from None
    if value == 0 and not allow_zero:
        raise _RowProblem("amount is zero")
    negative = bool(parenthesized or trailing_minus or currency == "-" or marker == "DR")
    explicit = bool(parenthesized or trailing_minus or currency or marker)
    return (-value if negative else value), explicit


def _peel_amounts(text):
    """(description text, [amount tokens]) by taking amount fields from the end only."""
    amounts = []
    rest = text.rstrip()
    while len(amounts) < 5:
        match = _END_AMOUNT.search(rest)
        if match is None:
            break
        token = match.group("token")
        try:
            _money_token(token, allow_zero=True)
        except _RowProblem:
            break
        amounts.insert(0, token)
        rest = rest[:match.start()].rstrip()
    return rest, amounts


def _statement_date(token, year):
    token = token.strip()
    if "-" in token:
        try:
            return date.fromisoformat(token).isoformat()
        except ValueError:
            raise _RowProblem("date is not a real calendar date") from None
    parts = token.split("/")
    if len(parts) == 2:
        if year is None:
            raise _RowProblem("year is missing and no statement year was given")
        full = year
    elif len(parts[2]) == 4:
        full = int(parts[2])
    else:
        if year is None:
            raise _RowProblem("year is missing and no statement year was given")
        full = 2000 + int(parts[2])
    try:
        return date(full, int(parts[0]), int(parts[1])).isoformat()
    except (ValueError, IndexError):
        raise _RowProblem("date is not a real calendar date") from None


def _clean_description(text):
    clean = re.sub(r"\s+", " ", str(text or "").replace("|", " ").replace("\t", " ")).strip()
    if not clean:
        raise _RowProblem("description is missing")
    return clean


def _check_balance(previous, amount, balance, flags):
    if previous is not None and balance is not None and previous + amount != balance:
        flags.append("running_balance_mismatch")
    return balance if balance is not None else previous


def _amounts_from_header(header, raw_text, amounts, previous_balance):
    """Resolve amount and optional balance using header columns. Returns (amount, balance, flags)."""
    flags = []
    numeric_kinds = [kind for kind in header if kind in ("amount", "debit", "credit", "balance")]
    if len(numeric_kinds) != len(set(numeric_kinds)):
        raise _RowProblem("statement header has duplicate amount columns")

    # Pipe or tab delimiters keep empty cells, so map every cell to its header column.
    if "|" in raw_text or "\t" in raw_text:
        parts = raw_text.split("|") if "|" in raw_text else raw_text.split("\t")
        parts = [part.strip() for part in parts]
        expected_after_date = len(header) - 1
        if len(parts) == expected_after_date:
            columns = list(zip(header[1:], parts))
            desc = _clean_description(" ".join(value for kind, value in columns if kind == "description"))
            cells = {}
            for kind, value in columns:
                if kind in numeric_kinds:
                    cells[kind] = value
            debit = _money_token(cells.get("debit", ""), allow_zero=True)[0] if cells.get("debit", "").strip() not in ("", "-") else Decimal("0")
            credit = _money_token(cells.get("credit", ""), allow_zero=True)[0] if cells.get("credit", "").strip() not in ("", "-") else Decimal("0")
            if debit < 0 or credit < 0:
                raise _RowProblem("debit or credit column has a negative marker")
            if "debit" in numeric_kinds or "credit" in numeric_kinds:
                if debit and credit:
                    raise _RowProblem("both debit and credit are filled")
                if "amount" in numeric_kinds:
                    raise _RowProblem("statement header mixes amount with debit or credit columns")
                amount = credit - debit
                if amount == 0:
                    raise _RowProblem("amount is zero")
                if (credit or debit) and not (cells.get("credit", "").strip() or cells.get("debit", "").strip()):
                    raise _RowProblem("debit or credit is missing")
            else:
                if not cells.get("amount", "").strip():
                    raise _RowProblem("amount is missing")
                amount, explicit = _money_token(cells["amount"])
                if not explicit and amount > 0:
                    flags.append("sign_unmarked")
            balance = None
            if "balance" in numeric_kinds and cells.get("balance", "").strip() not in ("", "-"):
                balance, _explicit = _money_token(cells["balance"], allow_zero=True)
            previous = _check_balance(previous_balance, amount, balance, flags)
            return desc, amount, balance, previous, flags

    # Rows whose blank cells were collapsed to spaces.
    if not numeric_kinds:
        raise _RowProblem("statement header has no amount column")
    if "debit" in numeric_kinds or "credit" in numeric_kinds:
        parsed = [_money_token(token, allow_zero=True) for token in amounts]
        if "amount" in numeric_kinds:
            raise _RowProblem("statement header mixes amount with debit or credit columns")
        if len(parsed) == len(numeric_kinds):
            values = {kind: parsed[i][0] for i, kind in enumerate(numeric_kinds)}
        elif (len(parsed) == 2 and set(numeric_kinds) == {"debit", "credit", "balance"}
              and previous_balance is not None):
            first, balance_value = parsed[0][0], parsed[1][0]
            if previous_balance - first == balance_value:
                values = {"debit": first, "balance": balance_value}
                flags.append("sign_from_running_balance")
            elif previous_balance + first == balance_value:
                values = {"credit": first, "balance": balance_value}
                flags.append("sign_from_running_balance")
            else:
                raise _RowProblem("amount column is ambiguous and the running balance does not tie")
        else:
            raise _RowProblem("amount columns are ambiguous without separate empty cells")
        debit, credit = values.get("debit", Decimal("0")), values.get("credit", Decimal("0"))
        if debit < 0 or credit < 0:
            raise _RowProblem("debit or credit column has a negative marker")
        if debit and credit:
            raise _RowProblem("both debit and credit are filled")
        amount = credit - debit
        if amount == 0:
            raise _RowProblem("amount is zero")
        balance = values.get("balance")
    else:
        parsed = [_money_token(token) for token in amounts]
        if len(parsed) == 1 and numeric_kinds == ["amount"]:
            amount, explicit = parsed[0]
            if not explicit and amount > 0:
                flags.append("sign_unmarked")
            balance = None
        elif len(parsed) == len(numeric_kinds) and numeric_kinds[0] == "amount":
            amount, explicit = parsed[0]
            if not explicit and amount > 0:
                flags.append("sign_unmarked")
            balance = _money_token(amounts[1], allow_zero=True)[0] if len(amounts) > 1 else None
        else:
            raise _RowProblem("amount columns cannot be matched to the header")
    previous = _check_balance(previous_balance, amount, balance, flags)
    return None, amount, balance, previous, flags


def _resolve_statement_row(line, year, header, previous_balance, page_confidence, method):
    """(row dict, new previous balance) or raises _RowProblem."""
    match = _ROW_START.match(line)
    if match is None:
        raise _RowProblem("row does not start with a date")
    day = _statement_date(match.group("date"), year)
    raw_rest = match.group("rest").strip()
    flags = ["low_confidence"] if method == "ocr" and page_confidence < 0.8 else []
    desc = None
    balance = previous_balance
    if header is not None:
        rest_text, amounts = _peel_amounts(raw_rest)
        desc, amount, row_balance, balance, header_flags = _amounts_from_header(
            header, raw_rest, amounts, previous_balance)
        flags.extend(header_flags)
        if desc is None:
            desc = _clean_description(rest_text)
    else:
        rest_text, amounts = _peel_amounts(raw_rest)
        if not amounts:
            raise _RowProblem("no amount was found")
        if len(amounts) > 2:
            raise _RowProblem("more than two amounts without a header: ambiguous columns")
        amount, explicit = _money_token(amounts[0])
        if not explicit and amount > 0:
            flags.append("sign_unmarked")
        row_balance = _money_token(amounts[1], allow_zero=True)[0] if len(amounts) == 2 else None
        balance = _check_balance(previous_balance, amount, row_balance, flags)
        desc = _clean_description(rest_text)
    row = {"date": day, "description": desc, "amount": amount, "page": None,
           "confidence": page_confidence, "method": method, "flags": flags}
    if row_balance is not None:
        row["running_balance"] = format(row_balance, "f")
    return row, balance


def statement_lines_report(pages, year=None):
    """Parse statement pages into resolved rows plus explicit unresolved rows and per-page summaries.

    Returns {"lines", "unresolved", "pages"}. Each line keeps its page, confidence and method, and carries
    flags (for example low_confidence, sign_unmarked, running_balance_mismatch). A row whose amount or
    columns cannot be determined without guessing is never returned as a line; it is listed under
    "unresolved" with its page, line number, raw text and reason. year fills dates written without a year.
    """
    year_value = None
    if isinstance(year, int) and not isinstance(year, bool) and 1000 <= year <= 9999:
        year_value = year
    elif isinstance(year, str) and year.strip().isdigit() and len(year.strip()) == 4:
        year_value = int(year.strip())
    out, unresolved, summaries = [], [], []
    header = None
    previous_balance = None
    for page_index, page in enumerate(pages or (), 1):
        page_no = page.get("page", page_index)
        try:
            page_no = int(page_no)
        except (TypeError, ValueError):
            page_no = page_index
        text = str(page.get("text") or "")
        try:
            confidence = float(page.get("confidence", 0.0) or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        method = str(page.get("method") or "")
        page_lines = page_unresolved = 0
        for line_number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line:
                continue
            parsed_header = _header_columns(line)
            if parsed_header:
                header = parsed_header
                continue
            if _ROW_START.match(line) is None:
                continue
            try:
                row, previous_balance = _resolve_statement_row(line, year_value, header, previous_balance,
                                                               confidence, method)
            except _RowProblem as problem:
                page_unresolved += 1
                unresolved.append({"page": page_no, "line": line_number, "text": line,
                                   "reason": str(problem), "flags": ["unresolved"]})
                continue
            row["page"] = page_no
            out.append(row)
            page_lines += 1
        summaries.append({"page": page_no, "confidence": round(confidence, 2), "method": method,
                          "lines": page_lines, "unresolved": page_unresolved})
    return {"lines": out, "unresolved": unresolved, "pages": summaries}


def statement_lines(pages, year=None):
    """Resolved [{date, description, amount, page, confidence, method, flags}] statement rows. Pages are
    kept; rows that cannot be read without guessing are omitted here and returned by statement_lines_report."""
    return statement_lines_report(pages, year)["lines"]
