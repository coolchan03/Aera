Aera 1.0.0-pre64 (pre-release). Test builds: Windows is not code-signed.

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

**New since 1.0.0-pre63**
- Fixed: an amount typed with a decimal comma, such as 12,50, was read as 1250 in the item list import, QIF
  files, opening payroll balances, statement balances and a few other places. It is now refused. Check item
  prices imported from a file that used decimal commas.
