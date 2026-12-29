Aera 1.0.0-pre9 (pre-release). Test builds: nothing is code-signed yet.

**Downloads**
- `aera-android-debug.apk`: Aera running on the phone itself. No server or address is needed.
- `Aera-setup-*.exe` (installer) or `aera-windows-bundled-*.zip`: Windows desktop, with the GnuCash engine.
- `aera-web.zip`: the web edition, the same files published to GitHub Pages.

**Android: read before installing or updating**
- The company is stored inside the app. Use **Save a copy** often; removing the app erases its data.
- This APK has a temporary signature. Android will refuse to install a later build over it, so save a copy,
  uninstall, install the new one and open your saved file.
- The Android and web editions support USD books with ordinary accounts and transactions. Scanned-PDF reading,
  the AI assistant and the saved-statement-page viewer are desktop only.

**New since 1.0.0-pre8**
- Payroll for 2026 and 2027, state programs, tax forms and reports (2027 state rules are not published everywhere:
  see docs/WORK_PLAN.md).
- Customer and vendor returns, bank exclude and multi-select, Excel/CSV import preview, multi-state employees.
- Fixed: the web edition refused a company file after GnuCash had saved it.
