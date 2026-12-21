# Aera v1 pre-release 2 (Windows-verified)

Suggested tag: `v1.0.0-pre2` at the commit this file is merged into. Mark as pre-release.

This release adds the verified Windows build: the GnuCash 5.17 engine, the bundled `Aera.exe`, the native gate on Windows and the packaged exe self-check.

## New in this release
- GnuCash 5.17 with Python bindings builds under MSYS2 UCRT64 on a GitHub Windows runner and is uploaded as a workflow artifact (`gnucash-engine-5.17-windows`, 95 MB).
- The PyInstaller onedir build puts the engine next to the exe at `dist\Aera\engine`. The frozen app finds it with no environment setup. `AERA_GNUCASH_PYTHON` still selects another interpreter when set. The native worker code ships in `_internal\aera-worker`.
- The native gate can run on Windows through `.github/workflows/windows-native-gate.yml`.
- `Aera.exe --native-selfcheck <result.json> [work_folder]` runs a packaged self-check before Qt loads: create a synthetic company, post a balanced USD transaction, save, reopen with a fresh engine and store, and read back the saved posting and native balance.

## Verified (GitHub Actions, windows-latest, image win25-vs2026, 2026-12-21)
| Check | Run | Result |
|---|---|---|
| GnuCash 5.17 engine build | 50820961354 | exit 0, 6/6 stages; probe: version 5.17, revision 0e30267, XML book round trip OK |
| Bundled exe build and default suite | 50824727852 | exit 0, 5/5 stages; 1343 passed, 69 skipped, 350 subtests passed; bundled probe OK |
| Native gate on Windows | 50825728248 | exit 0; 1412 passed, 0 failed, 0 skipped, 362 subtests passed |
| Packaged exe self-check | 50830024824 | exit 0, 2/2 stages; default suite 1346 passed, 69 skipped, 350 subtests; self-check 9/9 checks with all `AERA_GNUCASH_*` variables removed |

Evidence files: `evidence/windows-gnucash-build.json`, `evidence/windows-bundled-build.json`, `evidence/windows-native-gate.json`, `evidence/windows-exe-selfcheck.json`.

Previous Linux evidence: default suite 1334 passed, 62 skipped; native gate 1396 passed, 0 skipped.

## Where to get the Windows build
The bundled exe is the `aera-windows-bundled` artifact of the `windows-bundled-build` workflow run 50824727852 (GitHub Actions, kept 30 days). No binary asset is attached to this release; the source is attached by GitHub.

## Not verified or not available
- The desktop window on a real display. UI tests run offscreen.
- The Windows installer, code signing and a release build.
- Live SimpleFIN (fixture-tested only), real SMTP mail, attachments saved in the company file, asset and loan screens.
- Chart-of-accounts moves, placeholders, deletion and chart import; company file migration; the 2026 federal tax table reading; the license decision.

## Parked and deferred
- Pay runs for Alaska, New Hampshire, Tennessee, Washington and Wyoming refuse until a source is confirmed. Florida, Nevada, South Dakota and Texas are confirmed.
- Owner or role checks for overriding linked-document changes.
- Taxora, AI, online and multi-user features.

## Later versions
See `docs/architecture/future-work.md` and `docs/ROADMAP.md`.
