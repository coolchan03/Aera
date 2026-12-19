# UNVERIFIED: written without a Windows machine; must be run on Windows before use.
# PyInstaller spec for the Aera desktop UI, Windows build only (onedir).
#
# Build from the repository root, inside the build venv:
#   pyinstaller --noconfirm --distpath dist --workpath .runtime\pyinstaller packaging\aera-windows.spec
#
# Entry point: src/aera/ui/__main__.py, which creates the QApplication and shows aera.ui.shell.MainWindow.
# GnuCash is NOT bundled by default. The native engine is chosen at run time: AERA_GNUCASH_PYTHON
# wins, otherwise a validated folder named gnucash-runtime next to the exe is used (see
# src/aera/ui/services.py and src/aera/bundled_runtime.py). Without either, the frozen app runs
# without it and reports the native engine as unavailable.
# To bundle a GnuCash runtime, assemble a folder with scripts/make_runtime_bundle.py (it must
# contain runtime.json), then set AERA_BUNDLE_GNUCASH_DIR to that folder before running PyInstaller.
# Its files are copied into dist\Aera\gnucash-runtime. The UI reads no design-system or schema files
# at run time. PySide6 (LGPL v3) is collected by PyInstaller's own hooks and stays dynamically linked.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))

runtime_datas = []
BUNDLE_GNUCASH_DIR = os.environ.get("AERA_BUNDLE_GNUCASH_DIR", "")
if BUNDLE_GNUCASH_DIR:
    runtime_root = os.path.abspath(BUNDLE_GNUCASH_DIR)
    if not os.path.isfile(os.path.join(runtime_root, "runtime.json")):
        raise SystemExit(
            "AERA_BUNDLE_GNUCASH_DIR must point to a GnuCash runtime folder that contains runtime.json "
            "(build it with scripts/make_runtime_bundle.py first).")
    for current, _dirs, files in os.walk(runtime_root):
        for name in files:
            source = os.path.join(current, name)
            relative = os.path.relpath(source, runtime_root)
            runtime_datas.append((source, os.path.join("gnucash-runtime", os.path.dirname(relative))))

a = Analysis(
    [os.path.join(ROOT, "src", "aera", "ui", "__main__.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[],
    datas=[(os.path.join(ROOT, "docs", "licenses", "THIRD_PARTY_NOTICES.md"), "licenses"), *runtime_datas],
    hiddenimports=[],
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
