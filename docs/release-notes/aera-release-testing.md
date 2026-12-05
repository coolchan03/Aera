# Aera release testing: status and integration notes (draft)

Only facts from actual runs are recorded here. Items still running are marked pending.

## Test results

| Item | Result | Evidence |
|------|--------|----------|
| 1.4 Full suite | PARTIAL. Run once locally on the P: drive with `pytest -n 8`: 17 failed, 13,978 passed, 488 skipped, 39 min 44 s. | Log outside the repo. Failures: 15 migration/upgrade tests, `tests/test_wiring.py::test_no_orphan_backend_routes`, `tests/test_launcher_startup.py` (passes when run alone). Not yet triaged. |
| 1.11 PDF output (WeasyPrint) | BLOCKED on this machine. `weasyprint` 70.0 imports but cannot load `libgobject-2.0-0`; the GTK/Pango native stack is missing. | Import error from `weasyprint/text/ffi.py`. No PDF rendered. |
| 1.12 Windows launcher startup | Passed. `tests/test_launcher_startup.py` run alone: 1 passed in 195 s. Uses `PYTHONUNBUFFERED=1`, a temp data folder and a temp `.env`. | pytest output, exit 0. |

## Integration notes

- No code changes in this lane. The only edits are to `COMPLETION_CHECKLIST.md` and this document.
- The launcher test depends on the `is running at` announce line and on `/health` returning 200 on a free localhost port.
- Machines that run PDF output need the GTK runtime for WeasyPrint. Without it, PDF routes fail at import.

## Packaged build (14.2): what it needs

- `packaging/windows/SlowBooksPro.spec` (PyInstaller, one-folder). Needs CPython on Windows (not MSYS2), PyInstaller, and the WeasyPrint DLLs staged into `gtk-dlls/`.
- `packaging/windows/SlowBooksPro.iss` (Inno Setup). Needs Inno Setup, `slowbookspro.ico` written by the build, the `MicrosoftEdgeWebView2Setup.exe` redistributable, and `dist\SlowBooksPro\`.
- Optional OCR: `packaging/windows/requirements-ocr.txt` (WinRT on Windows 11).
- Not run. No installer was built in this session.
