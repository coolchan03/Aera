# Windows build runbook (Aera desktop, v1 prep)

## Verified on Windows (2026-12-21)

The GitHub workflows ran on `windows-latest` (GitHub Actions, image win25-vs2026). Build output stays in workflow artifacts, never in git.

| Step | Workflow | Run | Result |
|---|---|---|---|
| GnuCash 5.17 + Python bindings, MSYS2 UCRT64 engine | `.github/workflows/windows-gnucash-engine.yml` | 50820961354 | exit 0, 6/6 stages; artifact `gnucash-engine-5.17-windows` (95 MB); probe: version 5.17, revision 0e30267, XML round trip OK |
| Default suite, PyInstaller exe, engine bundled at `dist/Aera/engine` | `.github/workflows/windows-bundled-build.yml` | 50824727852 | exit 0, 5/5 stages; default suite 1343 passed, 69 skipped, 350 subtests passed; artifact `aera-windows-bundled` (159 MB); bundled probe OK |
| Native gate (all native tests, `AERA_RUN_NATIVE=1`) | `.github/workflows/windows-native-gate.yml` | 50825728248 | exit 0; 1412 passed, 0 skipped, 362 subtests passed |
| Packaged exe self-check (`Aera.exe --native-selfcheck`, all `AERA_GNUCASH_*` removed) | `.github/workflows/windows-exe-selfcheck.yml` | 50830024824 | exit 0, 2/2 stages; default suite 1346 passed, 69 skipped; self-check 9/9 checks (create, post, save, reopen); artifact `windows-exe-selfcheck-result` |

Evidence files: `evidence/windows-gnucash-build.json`, `evidence/windows-bundled-build.json`, `evidence/windows-native-gate.json`, `evidence/windows-exe-selfcheck.json`.

Still not checked: the desktop window on a real display (UI tests run offscreen), the PowerShell scripts in sections 2–3 (the CI workflows use bash and Python directly), the installer, code signing and the release build. Sections 3–5 below keep the original pre-Windows risk notes; items 1–8 of section 5 are now resolved on the GitHub runner except licence notice delivery (item 11).

## 1. Prerequisites

| Item | Requirement | Status |
|---|---|---|
| Python | 3.13 on Windows, installed with the `py` launcher. The build script checks `py -3.13` and the venv version. | Not verified on Windows |
| PySide6 | `PySide6==6.12.1` from `requirements-ui.txt`. Windows wheel availability for this version not checked. | Unknown |
| pytest | `pytest==9.1.1` from `packaging/requirements-test.txt`. | Verified on Linux only |
| GnuCash native | GnuCash 5.17 built for Windows (MSYS2 UCRT64, library-only, Python bindings, SQL backend). See `docs/GNUCASH_BASELINE.md`. | Not built. Not verified. |
| Native paths | Set these only for native work. `AERA_GNUCASH_PYTHON`: the UCRT64 Python that imports `gnucash`. `AERA_GNUCASH_MODULE_PATH`: the folder(s) holding the bindings. `AERA_GNUCASH_DLL_PATH`: the DLL folder(s), added with `os.add_dll_directory` in `src/aera/_gnucash_worker.py`. `AERA_GNUCASH_BUILD_DIR`: the build folder. Names are read in `src/aera/engine.py`. | Values unknown |
| Native gate | `scripts/test-foundation.ps1 -Native`, which sets `AERA_RUN_NATIVE=1` and requires `AERA_GNUCASH_PYTHON`. It runs `unittest`, not pytest. | Never run on Windows |
| Packaging | Only needed for step 4. PyInstaller 6.22.3 (`packaging/requirements-build.txt`), a Windows wheel exists on PyPI. | Build not run |
| Paths | The repo path contains spaces, and `docs/GNUCASH_BASELINE.md` notes an exFAT P: volume. Both are open risks for the native build. | Unknown |

## 2. Commands

Run from the repository root in PowerShell.

Step A, default build and test (no native GnuCash):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1
```

Add `-Recreate` to rebuild `.venv` from scratch. The script stops at the first failing step and exits 1.

Step B, PyInstaller package (after step A passes):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1 -Package
```

Output: `dist\Aera\Aera.exe`. The PyInstaller spec alone does not include GnuCash; the CI workflow copies the built engine to `dist\Aera\engine`, and the frozen app finds it there with no setup. With no `engine` folder and no `AERA_GNUCASH_PYTHON`, the native engine is reported unavailable.

Step C, native gate (only after GnuCash is built on Windows):

```powershell
$env:AERA_GNUCASH_PYTHON = 'P:\path\to\ucrt64\python.exe'
$env:AERA_GNUCASH_MODULE_PATH = 'P:\path\to\gnucash\bindings'
$env:AERA_GNUCASH_DLL_PATH = 'P:\path\to\gnucash\bin'
$env:AERA_GNUCASH_BUILD_DIR = 'P:\path\to\gnucash-build'
powershell -ExecutionPolicy Bypass -File scripts\test-foundation.ps1 -Native
```

The paths above are placeholders, not known locations.

## 3. What each step proves

- **Step A, Python check:** the launcher finds Python 3.13 and the venv uses it. Proves nothing about the app.
- **Step A, install:** `requirements-ui.txt` and the test pins install on Windows. Proves PySide6 has a usable Windows wheel for the interpreter. Does not prove the Qt runtime works on a display.
- **Step A, smoke import:** the UI modules import under Windows. Does not construct a window.
- **Step A, pytest:** the default suite passes on Windows with `QT_QPA_PLATFORM=offscreen`. Native tests are skipped, not passed. Path handling and file-locking behaviour on Windows are not covered by any Linux run.
- **Step B, PyInstaller:** the spec collects PySide6 and the `aera` package into `dist\Aera`. Does not prove the frozen app runs. Launch the exe and check the first window to prove that.
- **Step C, native gate:** would prove GnuCash 5.17 imports and round-trips a synthetic book on Windows. This has never run. Until it passes, native ledger work is not Windows-ready.

## 4. What was verified here (Linux, not Windows)

- Baseline before changes: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q` gave 1090 passed, 10 skipped, 301 subtests passed, exit 0. Skips are the native tests that need `AERA_RUN_NATIVE=1`.
- The PowerShell script and spec were read back for syntax. No PowerShell interpreter was run.
- The PyInstaller version and the pytest version were checked against the PyPI JSON API.

## 5. Unknowns

1. GnuCash 5.17 native configure, compile and install under MSYS2 UCRT64 on Windows, including the P: exFAT volume and the space in the path. Not attempted.
2. Whether the UCRT64 Python imports `gnucash` on Windows with the DLL directories set. Unknown.
3. Whether `gnucash_business` imports on Windows. Unknown.
4. Whether PySide6 6.12.1 installs and runs on the target Windows Python. Not checked.
5. Whether the default pytest suite passes on Windows. Not run. Windows path and locking behaviour is a risk.
6. Whether the native gate passes on Windows. Not run.
7. Whether a frozen (PyInstaller) build can run the native engine. The engine starts `AERA_GNUCASH_PYTHON` as an external interpreter, so the frozen exe cannot be that interpreter. The app is expected to run without native and report it unavailable; this has not been tested.
8. Whether PyInstaller 6.22.3 with the PySide6 hooks produces a working `Aera.exe`. Not built.
9. Installer, code signing and an update path are not in scope and are not built (`docs/architecture/v1-missing.md` lists them as missing).
10. The app is not pip-installable: there is no `pyproject.toml`. The build script uses `PYTHONPATH=src` instead of an install step.
11. LGPL: PySide6 must stay dynamically linked and its licence notice must ship with the package. The spec does not yet add a licence file to `dist\Aera`.
12. Python version: the repo has no `.python-version` or `pyproject.toml`. 3.13 is used because the existing tests and `.pyc` files are cpython-313.

## 6. Files added for this step

- `scripts/build-windows.ps1`
- `packaging/aera-windows.spec`
- `packaging/requirements-build.txt`
- `packaging/requirements-test.txt`
- `docs/architecture/windows-build.md` (this file)
