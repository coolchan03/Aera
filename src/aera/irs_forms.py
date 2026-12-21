"""Fill official IRS form PDFs with saved Aera figures.

Aera does not ship the official form PDFs. The first time a form is needed, the official PDF is
downloaded from irs.gov into a local cache folder (``AERA_IRS_FORM_DIR`` when set, otherwise the
user config folder under ``irs_forms``). If the download is not possible and no cached copy
exists, the fill is refused with the URL and the expected local path; nothing is guessed.

Only the exact form revisions read for this project are supported. Before filling, the first
page text must contain the expected revision marker. If the IRS replaces the PDF on its site,
the fill is refused instead of writing figures into different boxes. Field names come from each
form's own AcroForm; every name is checked against the PDF before any value is written.

The filled PDF is a copy of the official form with values in its fields. The user is still
responsible for reviewing every figure and for signature, dates and filing.
"""
import logging
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

FORM_URL_BASE = "https://www.irs.gov/pub/irs-pdf/"

# key: (file name, text that must be present on some page, printed name). A tuple means any of them.
FORMS = {
    "941": ("f941.pdf", "Form 941 for 2026: (Rev. March 2026)", "Form 941 (2026)"),
    "940": ("f940.pdf", "Form 940 for 2026", "Form 940 (2026)"),
    "w2": ("fw2.pdf", ("Form W-2 Wage and Tax Statement 2026", "Form W-2 Wage and Tax Statement 2027"),
           "Form W-2 (2026 or 2027)"),
    "w3": ("fw3.pdf", ("Form 2027 W-3", "Form 2026 W-3", "Form W-3 transmittal"), "Form W-3 (2026 or 2027)"),
    "1099nec": ("f1099nec.pdf", "Form 1099-NEC (Rev. December 2026)", "Form 1099-NEC (Rev. December 2026)"),
    "1099msc": ("f1099msc.pdf", "Form 1099-MISC (Rev. December 2026)", "Form 1099-MISC (Rev. December 2026)"),
    "w9": ("fw9.pdf", "Form W-9 (Rev. March 2024)", "Form W-9 (Rev. March 2024)"),
    "w4": ("fw4.pdf", "Form W-4 2027", "Form W-4 (2027)"),
    "1096": ("f1096.pdf", "Annual Summary and Transmittal of U.S. Information Returns",
             "Form 1096 (2026)"),
    "944": ("f944.pdf", "Form 944 for 2026:", "Form 944 (2026)"),
    "w2c": ("fw2c.pdf", "Corrected SSN and/or name", "Form W-2c"),
}


class IrsFormError(ValueError):
    """The official form cannot be read, downloaded, checked or filled. Nothing was written."""


def form_url(key):
    if key not in FORMS:
        raise IrsFormError(f"Unknown official form {key!r}.")
    return FORM_URL_BASE + FORMS[key][0]


def default_cache_dir():
    """Folder that holds the downloaded official PDFs. It is outside the company file and Git."""
    chosen = os.environ.get("AERA_IRS_FORM_DIR", "").strip()
    if chosen:
        return Path(chosen)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "Aera" / "irs_forms"
    return Path.home() / ".config" / "aera" / "irs_forms"


def _download(url, target):
    request = urllib.request.Request(url, headers={"User-Agent": "Aera-Desktop"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    if not data.startswith(b"%PDF"):
        raise IrsFormError(f"The download from {url} is not a PDF.")
    target.write_bytes(data)


def form_path(key, folder=None, fetch=None):
    """Path to the official PDF for key. Downloads it once when missing. fetch(url, target) is
    injectable for tests; when it raises OSError/urllib.error.URLError a clear refusal is raised."""
    if key not in FORMS:
        raise IrsFormError(f"Unknown official form {key!r}.")
    cache = Path(folder) if folder is not None else default_cache_dir()
    target = cache / FORMS[key][0]
    if target.is_file():
        return target
    url = form_url(key)
    fetcher = fetch or _download
    try:
        cache.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=cache)
        os.close(handle)
        temp = Path(temp_name)
        try:
            fetcher(url, temp)
            if not temp.is_file() or not temp.read_bytes().startswith(b"%PDF"):
                raise IrsFormError(f"The download from {url} is not a PDF.")
            temp.replace(target)
        finally:
            if temp.exists():
                temp.unlink()
    except IrsFormError:
        raise
    except (OSError, urllib.error.URLError) as error:
        raise IrsFormError(
            f"The official form {FORMS[key][2]} is not downloaded and cannot be fetched now "
            f"({error}). Download {url} and save it as {target}, then try again.") from None
    return target


def _field_states(field):
    return [str(state) for state in (field.get("/_States_") or [])]


def form_text(key, folder=None, fetch=None):
    """Text of the official PDF (all pages), used to check the form revision."""
    path = form_path(key, folder, fetch)
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise IrsFormError("pypdf is required to read and fill official form PDFs.") from error
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as error:
        raise IrsFormError(f"The official form PDF at {path} cannot be read: {error}") from None


def check_form(key, folder=None, fetch=None):
    """Return the cached PDF path after checking it is the supported revision."""
    path = form_path(key, folder, fetch)
    text = " ".join(form_text(key, folder, fetch).split()).casefold()
    raw = FORMS[key][1]
    markers = raw if isinstance(raw, tuple) else (raw,)
    if not any(marker.casefold() in text for marker in markers):
        raise IrsFormError(
            f"The PDF at {path} is not the supported {FORMS[key][2]} on irs.gov. Aera did not "
            "fill it because the boxes may have changed. Delete the cached file to fetch the "
            "current official form; if the IRS changed the form, a new Aera version is needed.")
    return path


def fill_form(key, values, output, folder=None, fetch=None):
    """Write a filled copy of the official form to output. values maps AcroForm field names to
    text, or to a checkbox export value such as '/1' (None or '' leaves a field blank). Every
    field name and checkbox value is checked first; all checks pass before anything is written.
    Returns the output Path. The official PDF is not changed."""
    if not isinstance(values, dict):
        raise IrsFormError("Field values must be a mapping.")
    path = check_form(key, folder, fetch)
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as error:
        raise IrsFormError("pypdf is required to fill official form PDFs.") from error
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(str(path))
        available = reader.get_fields() or {}
    except Exception as error:
        raise IrsFormError(f"The official form PDF at {path} cannot be read: {error}") from None
    page_names = []
    for page in reader.pages:
        names = set()
        for annotation in page.get("/Annots") or []:
            widget = annotation.get_object()
            if widget.get("/Subtype") != "/Widget":
                continue
            parts = []
            node = widget
            while node is not None:
                title = node.get("/T")
                if title:
                    parts.append(str(title))
                parent = node.get("/Parent")
                node = parent.get_object() if parent is not None else None
            if parts:
                names.add(".".join(reversed(parts)))
        page_names.append(names)
    clean = {}
    short_by_page = {}
    for name, value in values.items():
        field = available.get(name)
        if field is None or field.get("/FT") not in ("/Tx", "/Btn", "/Ch"):
            raise IrsFormError(f"Field {name!r} is not on the supported {FORMS[key][2]}. "
                               "Nothing was filled.")
        if value is None or value == "":
            continue
        text = str(value)
        if field.get("/FT") == "/Btn":
            states = _field_states(field)
            if text not in states:
                raise IrsFormError(f"Value {text!r} is not allowed for checkbox {name!r} on "
                                   f"{FORMS[key][2]} (allowed: {', '.join(states)}).")
        pages = [index for index, names in enumerate(page_names) if name in names]
        if len(pages) != 1:
            raise IrsFormError(f"Field {name!r} could not be located on one page of "
                               f"{FORMS[key][2]}. Nothing was filled.")
        key_name = str(field.get("/T") or "")
        if not key_name:
            raise IrsFormError(f"Field {name!r} has no short name on {FORMS[key][2]}.")
        page_map = short_by_page.setdefault(pages[0], {})
        if key_name in page_map:
            raise IrsFormError(f"Field name {key_name!r} is not unique on a page of "
                               f"{FORMS[key][2]}; cannot fill it safely.")
        page_map[key_name] = text
        clean[name] = text
    target = Path(output)
    try:
        writer = PdfWriter(clone_from=str(path))
        writer.set_need_appearances_writer(True)
        for index, page_map in sorted(short_by_page.items()):
            writer.update_page_form_field_values(writer.pages[index], page_map,
                                                 auto_regenerate=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix="aera-form-", suffix=".pdf",
                                             dir=str(target.parent))
        os.close(handle)
        temp = Path(temp_name)
        try:
            with temp.open("wb") as stream:
                writer.write(stream)
            written = PdfReader(str(temp)).get_fields() or {}
            for name, text in clean.items():
                field = written.get(name) or {}
                got = str(field.get("/V")) if field.get("/V") is not None else ""
                if field.get("/FT") == "/Btn":
                    if got != text:
                        raise IrsFormError(f"Checkbox {name!r} did not keep its value in the "
                                           "filled PDF.")
                elif got.lstrip("/") != text:
                    raise IrsFormError(f"Field {name!r} did not keep its value in the filled PDF.")
            target.parent.mkdir(parents=True, exist_ok=True)
            temp.replace(target)
        finally:
            if temp.exists():
                temp.unlink()
    except IrsFormError:
        raise
    except OSError as error:
        raise IrsFormError(f"The filled PDF could not be written to {target}: {error}") from None
    return target
