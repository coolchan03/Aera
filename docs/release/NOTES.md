Aera 1.0.0-pre56 (pre-release). Test builds: Windows is not code-signed.

**Downloads**
- `aera-android-release-signed.apk` if present (keeps your data when you update), otherwise
  `aera-android-debug.apk`: Aera running on the phone itself. No server or address is needed.
- `Aera-setup-*.exe` (installer) or `aera-windows-bundled-*.zip`: Windows desktop, with the GnuCash engine.
- `aera-web.zip`: the web edition, the same files published to GitHub Pages.

**Android: read before installing or updating**
- The company is stored inside the app. Use **Save a copy** often; removing the app erases its data.
- The debug APK has a temporary signature. Android will not install another build over it, so save a copy,
  uninstall, install the new one and open your saved file.
- The Android and web editions support USD books with ordinary accounts and transactions. Scanned-PDF reading,
  the AI assistant and the saved-statement-page viewer are desktop only.

**New since 1.0.0-pre54**
- IMPORTANT: every pay run made in Aera for a 2027 pay date was figured with 2026 tax tables. Check for 2027
  pay runs, void any that were approved, and make them again in this version. Drafts figured that way can no
  longer be approved.
- Fixed: reconciling a statement after its date ignored transactions changed or deleted since that date.
- Locking a period now records the signed-in user in the Audit Trail.
- Corrected two messages that said a period could not be reopened and that stock returns did not exist.
