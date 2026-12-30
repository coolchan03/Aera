Aera 1.0.0-pre12 (pre-release). Test builds: Windows is not code-signed.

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

**New since 1.0.0-pre11**
- Printed invoice or bill (in Reports), ready to save as PDF.
- Fixed: sales receipts did not charge sales tax. Check any receipt recorded in pre11 with a tax rate.
- Fixed: general ledger shows descriptions; trial balance has debit and credit columns; accounts sorted.
- Fixed: four desktop buttons that failed when clicked; duplicate customer names; unclear messages.
