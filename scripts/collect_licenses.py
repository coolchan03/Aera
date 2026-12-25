"""Gather third-party licence texts to ship beside the packaged desktop app.

Called by packaging/aera-windows.spec. It fails closed: a bundled package that is not installed, or one
with neither a licence file nor a licence text kept in packaging/licenses, stops the build.
This is an inventory, not a compatibility conclusion.

Manual run:  python scripts/collect_licenses.py <output folder>
"""
import re
import shutil
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ("PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "openpyxl", "et_xmlfile",
           "pypdf", "reportlab", "pillow", "pypdfium2", "charset-normalizer",
           "cryptography", "cffi", "pycparser")
# Licence texts for wheels that declare a licence but carry no copy of it (Qt for Python, pypdfium2).
FALLBACK = {"LGPL-3.0-only": ("LGPL-3.0.txt", "GPL-3.0.txt"),
            "BSD-3-Clause, Apache-2.0": ("pypdfium2-BSD-3-Clause.txt", "PDFium-Apache-2.0.txt")}
_LICENCE_FILE = re.compile(r"(licen[cs]e|copying|notice)", re.IGNORECASE)


class LicenseError(RuntimeError):
    pass


def _declared(dist):
    text = dist.metadata.get("License-Expression") or dist.metadata.get("License") or "not declared"
    return text.splitlines()[0]


def _python_licence():
    base = Path(sys.base_prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for path in (base / "LICENSE.txt", base / "lib" / version / "LICENSE.txt"):
        if path.is_file():
            return path
    raise LicenseError("the Python licence text was not found in this interpreter")


def _package(name, out, static):
    try:
        dist = distribution(name)
    except PackageNotFoundError:
        raise LicenseError(f"{name} is bundled but not installed; its licence cannot be read") from None
    declared = _declared(dist)
    # A commercial licence reference is not the licence Aera uses, so it is neither shipped nor counted.
    files = [f for f in dist.files or () if _LICENCE_FILE.search(f.name) and f.suffix not in (".py", ".pyc")
             and "commercial" not in f.name.lower()]
    shipped = []
    for entry in files:
        source = Path(dist.locate_file(entry))
        if source.is_file():
            target = out / name / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            shipped.append(f"{name}/{source.name}")
    required = next((v for k, v in FALLBACK.items() if declared.startswith(k)), ())
    if not all((static / t).is_file() for t in required) or not (shipped or required):
        raise LicenseError(f"{name}: no licence text is available for {declared!r}")
    shipped += required
    return f"{name} {dist.version}\n  Declared licence: {declared}\n  Texts: {', '.join(sorted(set(shipped)))}"


def collect(out, static=ROOT / "packaging" / "licenses", packages=BUNDLED):
    """Write licence texts and THIRD_PARTY_NOTICES.txt into out."""
    out, static = Path(out), Path(static)
    out.mkdir(parents=True, exist_ok=True)
    entries = [_package(name, out, static) for name in packages]
    for text in sorted(static.glob("*.txt")):
        shutil.copyfile(text, out / text.name)
    shutil.copyfile(_python_licence(), out / "Python-LICENSE.txt")
    entries.append(f"Python {sys.version.split()[0]}\n  Texts: Python-LICENSE.txt")
    entries.append("GnuCash 5.17 (the engine folder next to the program)\n"
                   "  Licence: GNU GPL version 2 or later. Texts: GPL-2.0.txt, GPL-3.0.txt\n"
                   "  Source: https://github.com/Gnucash/gnucash commit "
                   "0e302675fff4bf6dccf62ba876c7d306b7152d0e")
    entries.append("Tesseract OCR 5.5.6 (the tesseract folder next to the program)\n"
                   "  Licence: Apache License 2.0. Texts: Tesseract-Apache-2.0.txt\n"
                   "  Source: https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.6")
    entries.append("PDFium (the PDF library inside pypdfium2)\n"
                   "  Licence: BSD-3-Clause and Apache License 2.0. Texts: PDFium-Apache-2.0.txt, "
                   "pypdfium2-BSD-3-Clause.txt\n  Source: https://pypdfium2.readthedocs.io/")
    head = ("Third-party software distributed with Aera\n\n"
            "PySide6 and Qt are used under the LGPL version 3 and are dynamically linked; you may replace\n"
            "those libraries with your own builds.\n\n"
            "Limits of this list: the libraries inside the GnuCash engine folder (from MSYS2), the\n"
            "components inside Qt and the PyInstaller bootloader are not inventoried here.\n"
            "No distribution licence has been chosen for Aera itself.\n")
    (out / "THIRD_PARTY_NOTICES.txt").write_text(head + "\n" + "\n\n".join(entries) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: collect_licenses.py <output folder>")
    collect(sys.argv[1])
