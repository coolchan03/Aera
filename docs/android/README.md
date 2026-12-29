# Aera Android client

## Full app / full edition (2026-12-23; verified wiring 2026-12-28)

The full edition is the default launcher (`FullAppActivity`). It opens Aera's web interface inside the app, so it has every screen the web version has, including the 2026-12-28 parity screens (checks/positive pay, vehicles, statement corrections, Taxora return import and the expanded AI/MCP proposals). Start the server on your computer (`python -m aera.web --dir <company folder> --cert ... --key ... --host 0.0.0.0`), enter its `https://` address in the app and sign in. It does not work without the server. A self-signed certificate is refused by Android; use one the device trusts. The earlier native screens remain under "Classic screens". Exports are saved to Downloads.

The WebView keeps the capabilities the full web screens depend on: file chooser uploads, exports saved to Downloads through the `AeraAndroid` bridge, device font scaling, light/dark theme, state restore, back navigation confirmation, an offline journal queue and same-origin navigation (links away from the server open in the browser without the bridge). Release signing is wired in `.github/workflows/release.yml` with the four Android keystore secrets; a debug-signed APK is not a release identity. Static capability checks live in `tests/test_android_full_edition.py`; they do not replace an emulator or device run.

Aera's ledger is the GnuCash engine and the `.aera` company file. The Android client is a thin
client over the Aera web service (`src/aera/web.py`), which owns the company file and checks every
user's role and permission.

## Status

- Written: Gradle + Kotlin + Jetpack Compose client under `android/`.
  - Sign in with username and password (or create the first admin) against a company on the server.
  - Screens/tabs: Dashboard (summary, tasks, reconciliation), Accounts (list, add, edit, delete,
    import chart CSV), Register (rows and running balance with date/search filters), Journal (list,
    post a balanced entry, edit description/date and delete a saved posting with a reason),
    Banking (statement import with CSV columns, SimpleFIN sync, categorise, match, post, reconcile
    preview and confirm), Parties (list, add, edit, history), Documents (list, create invoice/bill,
    record/post payment, record/post deposit, preview/correct deposit to gross), Reports (run any
    report and export csv/html/xlsx/pdf to app storage), Payroll (runs, approve, post, roles,
    create accounts), Budgets (list, create with rows, variance), Taxes (employer payroll tax
    estimate), Attachments (list/add), Assets (list/add/edit/delete), Loans (list/add/edit/delete),
    Backups (schedule, run now, list, restore to a new file), AI (ask, categorise lines; proposals
    only), Benchmarks (list/add/delete), Taxora export, Company (details, change company password),
    Users (list, add, set role and active state). The sign-in screen can also create company files
    (native engine required on the server) and load a demo company.
  - No server address, password or token is saved on the device.
- Built by GitHub Actions: `.github/workflows/android-apk.yml` builds the debug APK on
  `ubuntu-latest` with JDK 17, Gradle 8.7 and Android SDK platform 34, runs the emulator smoke, and
  uploads the artifacts `aera-android-debug-apk` and `android-smoke-screenshots`.
- Built and smoke-run locally on Linux on 2026-12-25 for version 0.4.0 (debug APK, API 34 emulator):
  see `evidence/android-0.4.0-2026-12-25.md`. Version 0.5.0 (`versionCode` 5) is the version for the
  next GitHub Actions build.

## Build locally (on a machine with Android SDK 34 and JDK 17)

    cd android
    gradle :app:assembleDebug

The APK is written to `android/app/build/outputs/apk/debug/app-debug.apk`.

## Server

Run the web service (read/write endpoints and role checks live there):

    python -m aera.web --port 8000

Then enter `http://10.0.2.2:8000` (emulator host loopback) or the server's LAN address.
`--dir` names the folder holding company files; paths outside it are refused. A LAN device needs
`--host` with `--cert` and `--key` (or `--allow-plain-http`); connect by IP address, or add
`--allow-host <name>`. Creating the first admin, creating a
company and loading the demo work only from the computer running the server.

## Limits

- One writer: the web service is the single process that writes a company file. The Android client
  never opens the `.aera` file directly.
- The service speaks TLS with `--cert`/`--key`; a certificate the device does not trust is refused by the app.
- The web service must have the native GnuCash engine configured for journal, account, document
  post, payroll post, bank line post and reconcile writes; reads work without it.
- The debug APK is for testing only. It is not signed for release distribution.
