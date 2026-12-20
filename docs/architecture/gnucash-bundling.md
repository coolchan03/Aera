# Bundling GnuCash with Aera

Status: lookup, manifest validation and packaging hooks built and tested on 2026-12-19. On
2026-12-20 the native gate workflow also builds a real GnuCash 5.17 runtime bundle for Linux
x64 and uploads it to GitHub Actions as artifact `gnucash-runtime-linux-x64`. The downloaded
bundle was used in this workspace: the app found it at `.runtime/gnucash-runtime`, created a real
GnuCash company, and the native tests passed against it. The Windows runtime and the frozen
exe with a bundled runtime are still open.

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

## Linux runtime bundle built by GitHub Actions

The `native-gate` workflow (`.github/workflows/native-gate.yml`) installs the pinned GnuCash
5.17 build with `ENABLE_BINRELOC=ON`, then runs `scripts/package-runtime.py`. The script makes a
`gnucash-runtime` folder from the install prefix (bin, lib, lib/gnucash, lib/python3.12/site-packages,
share), copies `/usr/bin/python3` to `bin/python3`, copies every non-core shared library that the
bundle needs into `lib`, and writes `runtime.json` like this:

```json
{
  "version": "5.17",
  "python": "bin/python3",
  "module_paths": ["lib/python3.12/site-packages"],
  "dll_paths": ["lib", "lib/gnucash"],
  "build_dir": "."
}
```

`build_dir` is `.`: the worker sets `GNC_UNINSTALLED=1` and `GNC_BUILDDIR` to the runtime folder,
so GnuCash loads `lib/gnucash` from the bundle instead of the install prefix compiled into the
libraries. `GnuCashEngine` sets `LD_LIBRARY_PATH` (or `DYLD_LIBRARY_PATH` on macOS) from
`dll_paths` when it is not on Windows. The probe in `package-runtime.py` imports `gnucash` in a
fresh environment and opens a real Session on `xml://...` with `SESSION_NEW_STORE`, so a missing
XML backend fails packaging. The workflow uploads the tar.gz as artifact
`gnucash-runtime-linux-x64` (about 40 MB, kept 90 days), then extracts it into a different folder
and runs `tests/test_native.py` against the extracted copy.

To use the bundle on Ubuntu 24.04 (Python 3.12 must be present on the system for the standard
library):

1. Download `gnucash-runtime-linux-x64.zip` from the workflow run and unzip it.
2. Extract `gnucash-runtime-linux-x64-5.17.tar.gz` into `.runtime` (or set
   `AERA_GNUCASH_BUNDLED_DIR` to the extracted `gnucash-runtime` folder).
3. Start Aera or the tests without `AERA_GNUCASH_PYTHON`; the normal lookup finds
   `.runtime/gnucash-runtime`. For tests that read `AERA_GNUCASH_PYTHON` directly, also set
   `AERA_GNUCASH_MODULE_PATH`, `AERA_GNUCASH_DLL_PATH` and `AERA_GNUCASH_BUILD_DIR` to the
   bundle paths (`runtime.json` lists them).

The tar.gz contains only the pinned GnuCash 5.17 engine and its shared-library dependencies.
Keep GnuCash's license (GPL-2.0-or-later) with any copy that is distributed.

## What is verified and what is not

Verified here (Linux, synthetic folders in temporary directories): lookup order, explicit
overrides, refusal of missing/damaged/wrong-version/escaping paths, `environment_for`, the
manifest helper script, the spec compiles with `py_compile`, and focused unit tests pass.

Verified on Linux x64 with the real GnuCash 5.17 bundle from GitHub: workflow run 50643667943
built, probed and uploaded the bundle and passed the full native gate plus the extracted-bundle
test. In this workspace the downloaded bundle was found at `.runtime/gnucash-runtime`, created a
real company (`CompanyService.create`, 45,056-byte native payload), and 116 tests (all
`tests/test_native*.py`, `tests/test_payroll_posting_native.py`, `tests/test_bundled_runtime.py`
and `tests/test_make_runtime_bundle.py`) passed against it. No extra user folders were written
inside the bundle during those runs.

Not verified: the Windows runtime and frozen exe starting with the bundled folder, Windows DLL
loading of a bundled runtime, macOS, non-Ubuntu Linux distributions, and an installed read-only
bundle (GnuCash may try to create `gnc_config_home` under `GNC_BUILDDIR` before falling back).
The app window does not yet catch a damaged bundled folder at startup:
`engine_from_environment` raises `BundledRuntimeError`, so the launcher
(`src/aera/ui/__main__.py`) or shell status text must show that reason (open integration item).
