# Android build and emulator smoke, 2026-12-25

Version: Aera Android `0.4.0`, `versionCode` 4 (app version `1.0.0-pre7`).

Status: a **debug** APK was built from the final tree and run on a local Android emulator. The
smoke was rerun after the server path-redaction fix and the home screen no longer shows the server
absolute path. It is not a release-signed artifact and it was not tested on a real device.

## Artifact

- Path: `.runtime/artifacts/aera-android-debug.apk` (not committed; rebuild with Gradle)
- Size: 8,103,445 bytes
- SHA-256: `1c4c2428070c501faed9276909d1e8fcc2cfa6cb43c7e51983418c6cfe4b02e1`
- Signature: Gradle debug key only. Do not distribute as a release.

## Toolchain

- JDK: Temurin `17.0.21.1+2` (2026-11-17)
- Gradle: 8.7
- Android SDK: command-line tools 12.0 (`commandlinetools-linux-11076708`), `platforms;android-34`,
  `build-tools;34.0.0`, `platform-tools` 37.0.3, emulator 37.3.10.0,
  `system-images;android-34;google_apis;x86_64`
- Emulator: Android 14 (API 34), x86_64, 1080x2400, hardware acceleration through `/dev/kvm`,
  launched with 4 cores and 4096 MB under `swiftshader_indirect`

These tools were installed under `.runtime/android-tools` for the check and deleted afterwards
(about 8.6 GB). The full toolchain is not kept in the workspace.

## Commands and results (final tree, 2026-12-25)

- Build: `gradle :app:assembleDebug --no-daemon` -> `BUILD SUCCESSFUL in 3m 23s`, 35 tasks executed.
  Log: `.runtime/android-smoke/gradle-build.log`.
- Server: `scripts/android_smoke_server.py` started the final `src/aera/web.py` on
  `127.0.0.1:8000` with a fresh synthetic company and the test admin `tester`.
- Smoke: `scripts/android_smoke.py` with emulator data cleared first (`adb shell pm clear com.aera.app`),
  window/transition/animator scales set to 0. Result:
  `PASSED: address, sign-in, home, menu, journal and Back all work in the app`
  (`Performing Streamed Install` / `Success`; address screen, sign-in as `tester`, home, Menu ->
  Transactions -> Journal, Back).
  Log: `.runtime/android-smoke/smoke.log`.
- Home screen check: `3-home.png` shows the company header and the notice
  "Backed up the company before first use in this version." It does **not** show `/workspace/...`
  or any server folder path. (The earlier 17:19 UTC screenshot did show the path and was replaced.)
- Screenshots (not committed): `.runtime/android-smoke/screens/1-address.png`,
  `2-sign-in.png`, `3-home.png`, `4-journal.png`.
- Harness note: with 2 emulator cores the first attempts hit emulator/app "isn't responding"
  dialogs and a stale saved address; a fresh boot with 4 cores, 4096 MB, disabled animations and
  cleared app data passed without changing any check. `scripts/android_smoke.py` is unchanged from
  the earlier run (it already dismisses the emulator Wait dialog and types in 4-character chunks).

## Limits

- Emulator smoke covers the address, sign-in, home, menu, journal and Back path only; it does not
  click through every web screen.
- Real Android device checks (keyboard, screen size, WebView version, Play install) were not done.
- No release-signed APK exists; `docs/release/SIGNING.md` lists the missing owner keystore secrets.
- The app is a WebView client for the same web interface. New web screens are reachable from it,
  but their layout on a physical phone was not checked.
