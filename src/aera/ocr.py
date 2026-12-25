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
