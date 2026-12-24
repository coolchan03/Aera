"""Text from scanned receipts and statements (owner decision 2026-12-24: OCR on).

The engine is Tesseract (Apache-2.0), run as its own program so Aera links none of its code. Aera looks for it
at AERA_TESSERACT, then on PATH, then where the Windows installer puts it. A PDF's own text layer is read first
(pypdf); only pages with no text are drawn (pypdfium2, optional) and read by Tesseract. Nothing here posts: a
receipt gives proposed fields and a statement gives lines for the normal bank review, each with how sure it is.
"""
import io
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

WINDOWS_PATHS = (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")
INSTALL_HINT = ("Text recognition needs Tesseract. On Windows, install it from the UB Mannheim Tesseract installer; "
                "on Linux, install the tesseract-ocr package; or set AERA_TESSERACT to its path.")


class OcrError(ValueError):
    """Refused or failed with a reason; nothing was saved."""


def find_tesseract():
    """The Tesseract program's path, or "" when it isn't installed."""
    named = os.environ.get("AERA_TESSERACT", "").strip()
    if named:
        return named if Path(named).is_file() else ""
    found = shutil.which("tesseract")
    if found:
        return found
    return next((p for p in WINDOWS_PATHS if os.name == "nt" and Path(p).is_file()), "")


def image_text(data, *, run=None):
    """(text, confidence 0..1) from an image's bytes. run is for tests: it gets the argument list and returns
    Tesseract's TSV output."""
    if run is None:
        program = find_tesseract()
        if not program:
            raise OcrError(INSTALL_HINT)

        def run(args):
            done = subprocess.run([program, *args], capture_output=True, timeout=120)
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


def pdf_pages(data, *, ocr=None):
    """[{page, text, confidence, method}] for each page of a PDF: "text" pages have a text layer (confidence 1),
    "ocr" pages were drawn and read. ocr is for tests: it takes PNG bytes and returns (text, confidence)."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        layers = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as error:
        raise OcrError(f"This PDF can't be read ({error.__class__.__name__}).") from None
    out = []
    for number, text in enumerate(layers, 1):
        if text:
            out.append({"page": number, "text": text, "confidence": 1.0, "method": "text"})
            continue
        try:
            import pypdfium2
        except ImportError:
            raise OcrError(f"Page {number} is a scan. Reading scans needs the pypdfium2 package and Tesseract.") from None
        pdf = pypdfium2.PdfDocument(data)
        bitmap = pdf[number - 1].render(scale=300 / 72).to_pil()
        png = io.BytesIO()
        bitmap.save(png, format="PNG")
        found, confidence = (ocr or image_text)(png.getvalue())
        out.append({"page": number, "text": found, "confidence": round(confidence, 2), "method": "ocr"})
    return out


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
    return {"vendor": vendor, "date": day, "total": total, "confidence": round(confidence, 2), "notes": notes}


_STATEMENT_LINE = re.compile(r"^(\d{1,2}/\d{1,2}(?:/\d{2,4})?)\s+(.+?)\s+(" + _MONEY + r")(?:\s+" + _MONEY + r")?$")


def statement_lines(pages, year):
    """[{date, description, amount, page, confidence}] from statement pages: each line that starts with a date
    and ends with an amount (an optional running balance after it is left out). year fills dates without one."""
    out = []
    for page in pages:
        for raw in page["text"].splitlines():
            found = _STATEMENT_LINE.match(raw.strip())
            if not found:
                continue
            when, description, amount = found.groups()
            parts = when.split("/")
            full = int(parts[2]) + (2000 if len(parts[2]) == 2 else 0) if len(parts) == 3 else int(year)
            try:
                day = date(full, int(parts[0]), int(parts[1])).isoformat()
            except ValueError:
                continue
            out.append({"date": day, "description": description.strip(), "amount": money(amount),
                        "page": page["page"], "confidence": page["confidence"]})
    return out
