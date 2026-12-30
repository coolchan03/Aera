Aera 1.0.0-pre24 (pre-release). Test builds: Windows is not code-signed.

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

**New since 1.0.0-pre23**
- Import items, and invoices and bills still unpaid at the switch, from CSV (items also from QuickBooks .iif).
- Price levels, sales reps with a Sales by Sales Rep report, and separate ship-to addresses.
- Your logo on printed invoices and statements.
- 1099 vendors and W-9 tracking, a positive pay check list, and .qbo bank files on desktop.
- Web and Android: the contact form now has every field.
- The AI screen no longer waits on a system proxy when no local model server is running.
