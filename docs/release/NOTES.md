Aera 1.0.0-pre68 (pre-release). Test builds: Windows is not code-signed.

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

**New since 1.0.0-pre67**
- Sales by customer, by item and by sales rep, and purchases by vendor and by item, now count a credit note or
  return in the period it is dated, as profit and loss does, not in the period of the original invoice.
- Fixed stock returns: when a bill's return and an invoice's return had the same return number, the inventory
  account could be credited with the wrong amount, or the return refused as "Inventory records are incomplete".
  If you have recorded returns, open Inventory and run Reconcile; "Does not tie out" means a past return needs
  a correcting entry.
