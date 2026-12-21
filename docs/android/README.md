# Aera Android client

Aera's ledger is the GnuCash engine and the `.aera` company file. The Android client is a thin
client over the Aera web service (`src/aera/web.py`), which owns the company file and checks every
user's role and permission.

## Status

- Written: Gradle + Kotlin + Jetpack Compose client under `android/`.
  - Sign in with username and password (or create the first admin) against a company on the server.
  - Tabs: Dashboard, Accounts, Journal (list and post a balanced entry), Reports, Assets (list/add),
    Loans (list/add), Taxora export, Users (list/add).
  - No server address, password or token is saved on the device.
- NOT built or run: this development environment has no Android SDK or Gradle. The APK has not
  been compiled or tested on a device. Treat it as source only until a build passes.

## Build (on a machine with Android SDK 34 and JDK 17)

    cd android
    gradle :app:assembleDebug

## Server

Run the web service (read/write endpoints and role checks live there):

    python -m aera.web --port 8000

Then enter `http://10.0.2.2:8000` (emulator host loopback) or the server's LAN address.

## Limits

- One writer: the web service is the single process that writes a company file. The Android client
  never opens the `.aera` file directly.
- Plain HTTP for local development; put the service behind HTTPS before use over a network.
- The web service must have the native GnuCash engine configured for journal and account writes;
  reads work without it.
