# Bundling GnuCash with Aera

Status: lookup, manifest validation and packaging hooks built and tested on 2026-12-19 with
synthetic runtime folders only. **No real GnuCash 5.17 runtime has been bundled or run**, and the
Windows exe has not been built with one. No native library is loaded by this slice.

Owner decision: the needed GnuCash runtime should be bundled inside the app; when GnuCash is not
needed the app is its own standalone program. Aera keeps one rule: GnuCash is the only ledger
engine. Without a runtime the app still starts and works for the labelled demo company, and real
companies report that no native engine is configured.

## Runtime folder and `runtime.json`

A bundled runtime is a folder named `gnucash-runtime` with a manifest named `runtime.json`:

```json
{
  "version": "5.17",
  "python": "python/python.exe",
  "module_paths": ["modules/gnucash"],
  "dll_paths": ["bin"],
  "build_dir": ""
}
```

- `version` must equal the pinned engine version (`aera.engine.SUPPORTED_VERSION`, 5.17).
- `python` is the interpreter that can import `gnucash` (for example the UCRT64 Python on
  Windows, or the Python built with the bindings on Linux).
- `module_paths` and `dll_paths` are folders or files with the GnuCash Python bindings and
  shared libraries. `build_dir` is optional and used only for an uninstalled source-tree build
  (`GNC_UNINSTALLED` / `GNC_BUILDDIR`).
- Every path is **relative to the runtime folder**. Absolute paths and paths that leave the
  folder are refused, so the folder can be copied next to the app or into an installer.
- Unknown keys, missing paths, a wrong version and bad JSON are refused with
  `BundledRuntimeError`. A folder that exists but is damaged is reported, not silently skipped.

## Lookup order (`aera.bundled_runtime.find_runtime`)

1. Environment `AERA_GNUCASH_BUNDLED_DIR`, an explicit choice by the operator. A bad folder raises.
2. `gnucash-runtime` next to the executable (`sys.executable` in development, the folder of
   `Aera.exe` in a frozen build).
3. `gnucash-runtime` inside the PyInstaller folder (`sys._MEIPASS`) when frozen.
4. `.runtime/gnucash-runtime` under the project root (development convenience; `.runtime` is
   ignored by Git).

Explicit `AERA_GNUCASH_PYTHON` still wins over any bundled folder and keeps the old behaviour
of pointing at an interpreter directly. `src/aera/ui/services.py` `engine_from_environment` passes
the bundle's python, module paths, DLL paths and optional build folder to `GnuCashEngine`.
Without an explicit interpreter or a bundle it returns `None`.

## Preparing a runtime folder

```bash
python scripts/make_runtime_bundle.py --runtime-dir /path/to/gnucash-runtime \
    --python python/python.exe \
    --module-path modules/gnucash \
    --dll-path bin
```

The script does not download or copy GnuCash. Put the runtime files in the folder first, run the
script to write `runtime.json`, and it then checks the folder with `find_runtime`. It refuses to
replace an existing manifest without `--force`, and it removes a manifest it just wrote if the
folder would not validate.

## Packaging the Windows desktop app

`packaging/aera-windows.spec` keeps today's default: without `AERA_BUNDLE_GNUCASH_DIR`, GnuCash is
not bundled. To include a runtime in `dist\Aera`:

1. Assemble the runtime folder (above) from a Windows GnuCash 5.17 build.
2. Set `AERA_BUNDLE_GNUCASH_DIR` to that folder for the PyInstaller run, for example
   `$env:AERA_BUNDLE_GNUCASH_DIR = 'P:\path\to\gnucash-runtime'` in PowerShell.
3. Run PyInstaller as usual. The spec refuses to run when the folder has no `runtime.json`; when
   it is valid, it copies every file into `dist\Aera\gnucash-runtime`, where the frozen app finds
   it at step 2 of the lookup order. DLLs travel as data files; the worker adds the DLL folders
   with `os.add_dll_directory` on Windows.

## What is verified and what is not

Verified here (Linux, synthetic folders in temporary directories): lookup order, explicit
overrides, refusal of missing/damaged/wrong-version/escaping paths, `environment_for`, the
manifest helper script, the spec compiles with `py_compile`, and focused unit tests pass.

Not verified: a real GnuCash 5.17 build assembled into this layout, the frozen exe starting with
the bundled folder, Windows DLL loading of a bundled runtime, and the native engine actually
creating or opening a book through a bundle. The app window does not yet catch a damaged bundled
folder at startup: `engine_from_environment` raises `BundledRuntimeError`, so the launcher
(`src/aera/ui/__main__.py`) or shell status text must show that reason (open integration item).
