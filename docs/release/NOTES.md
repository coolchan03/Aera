Aera 1.0.0-pre71 (pre-release). Test builds: Windows is not code-signed.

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

**New since 1.0.0-pre70**
- Job, project, class, department, location and fund can be set on single income or expense lines of an entry, so
  one purchase can be split between two jobs. A company file that uses this cannot be opened by an older version
  of Aera, which refuses it and changes nothing.
- "Total and percent" columns on Profit and Loss and Balance Sheet.
- Desktop reports: calculated columns such as the change between two periods, saved in report templates.
- Web and Android register: the Transfer and Balance columns can be hidden.
