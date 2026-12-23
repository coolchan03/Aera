# PyInstaller spec for the Aera desktop UI, Windows build only (onedir).
#
# Build from the repository root, inside the build venv:
#   pyinstaller --noconfirm --distpath dist --workpath .runtime\pyinstaller packaging\aera-windows.spec
#
# Entry point: src/aera/ui/__main__.py, which creates the QApplication and shows aera.ui.shell.MainWindow.
# GnuCash engine: the packaged engine directory sits next to the exe at dist/Aera/engine (copied there
# by scripts/windows-bundle-verify.py after PyInstaller; layout: bin/python.exe, lib/pythonX.Y/site-packages
# and the runtime DLLs). At run time aera.engine.bundled_engine finds it without any environment setup;
# AERA_GNUCASH_PYTHON still selects another interpreter when set.
# The native worker runs as a separate interpreter process, not inside the frozen exe. Its source file and
# the top-level aera modules it imports are copied as plain .py data into _internal/aera-worker/aera so
# the bundled interpreter can run it without reading the PyInstaller archive.
# PySide6 (LGPL v3) is collected by PyInstaller's own hooks and stays dynamically linked.
import os
import shutil
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))
SRC = os.path.join(ROOT, "src")
AERA = os.path.join(SRC, "aera")
WORKER_DATAS = [
    (os.path.join(AERA, name), os.path.join("aera-worker", "aera"))
    for name in sorted(os.listdir(AERA))
    if name.endswith(".py") and os.path.isfile(os.path.join(AERA, name))
]

# Third-party licence texts and notices (PySide6 is LGPL v3). Collection fails the build if one is missing.
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import collect_licenses

NOTICES = os.path.join(ROOT, ".runtime", "licenses")
shutil.rmtree(NOTICES, ignore_errors=True)
collect_licenses.collect(NOTICES)

a = Analysis(
    [os.path.join(ROOT, "src", "aera", "ui", "__main__.py")],
    pathex=[SRC],
    binaries=[],
    datas=WORKER_DATAS + [(os.path.join(AERA, "ui", "assets"), "aera-ui-assets"), (NOTICES, "licenses"),
                          (os.path.join(AERA, "tax_form_pdfs"), os.path.join("aera", "tax_form_pdfs"))],
    hiddenimports=["aera.ui.selfcheck"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Aera",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Aera",
)
