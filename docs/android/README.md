# Aera Android client

Aera's ledger is the GnuCash engine and the `.aera` company file. The Android client is a thin
client over the Aera web service (`src/aera/web.py`), which owns the company file and checks every
user's role and permission.

## Status

- Written: Gradle + Kotlin + Jetpack Compose client under `android/`.
  - Sign in with username and password (or create the first admin) against a company on the server.
  - Tabs: Dashboard (summary, tasks, reconciliation), Accounts (list and add), Journal (list and
    post a balanced entry), Banking (statement import, categorise, post, reconcile preview/confirm),
    Parties (list/add), Documents (list/add), Reports, Payroll (runs list, approve, post, roles,
    create accounts), Budgets, Taxes (employer payroll tax estimate), Attachments (list/add),
    Assets (list/add), Loans (list/add), Backups (schedule, run now, list), AI (ask; proposals only),
    Benchmarks (list/add), Taxora export, Users (list/add).
  - No server address, password or token is saved on the device.
- Built by GitHub Actions: `.github/workflows/android-apk.yml` builds the debug APK on
  `ubuntu-latest` with JDK 17, Gradle 8.7 and Android SDK platform 34, and uploads the artifact
  `aera-android-debug-apk`. Open the workflow run and download the APK from Artifacts.
  This environment has no Android SDK or Gradle, so the local build was not run here.

## Build locally (on a machine with Android SDK 34 and JDK 17)

    cd android
    gradle :app:assembleDebug

The APK is written to `android/app/build/outputs/apk/debug/app-debug.apk`.

## Server

Run the web service (read/write endpoints and role checks live there):

    python -m aera.web --port 8000

Then enter `http://10.0.2.2:8000` (emulator host loopback) or the server's LAN address.

## Limits

- One writer: the web service is the single process that writes a company file. The Android client
  never opens the `.aera` file directly.
- Plain HTTP for local development; put the service behind HTTPS before use over a network.
- The web service must have the native GnuCash engine configured for journal, account, document
  post, payroll post, bank line post and reconcile writes; reads work without it.
- The debug APK is for testing only. It is not signed for release distribution.
