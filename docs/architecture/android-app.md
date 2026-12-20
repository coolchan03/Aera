# Aera Mobile (Android companion app)

Status: rebuilt on 2026-12-20 as a full companion app. Source lives in `android/`; the GitHub
Actions workflow `.github/workflows/android-build.yml` builds the debug APK. **The APK has not
been installed on a phone or emulator, and the screens have not been viewed on a device.** The
authoring environment has no Java or Android SDK, so the build ran only on GitHub Actions.

The earlier 0.1.0 APK was a single bare screen. The owner reported it looked ugly and was tiny
(the uploaded artifact is a compressed zip of the APK, so its byte count is much smaller than the
APK inside). Version 1.0.0 replaces it with six styled screens, charts, cards, icons and read-only
Aera data.

## Build

- Plain Android framework app, Java 17, no AndroidX and no third-party libraries.
- Gradle 8.7, Android Gradle Plugin 8.5.2, `compileSdk 34`, `minSdk 24`, target 34.
- Version 1.0.0, version code 2.
- Push to the working branch or run the `android-build` workflow by hand. Download the
  `aera-android` artifact from the run; it contains `app-debug.apk`.
- The same workflow also builds a separate GnuCash Pocket Android bundle from pinned upstream
  source (artifact `gnucash-pocket-android`). GnuCash has no Android ledger engine; see
  [android-gnucash.md](android-gnucash.md).
- The APK has no internet permission and no server.

## Design

Colors follow `design-system/aera/aera-tokens.json` through `res/values/colors.xml` and
`res/values-night/colors.xml`. The theme follows the system light/dark setting:
`android:Theme.Material.Light.NoActionBar` by day and `android:Theme.Material.NoActionBar` at
night (`values/themes.xml`, `values-night/themes.xml`).

- Light: background `#F5F7FB`, surface `#FFFFFF`, alternate surface `#EDF2F8`, text `#182235`,
  muted text `#526075`, border `#D7DEEA`, primary `#1D4ED8`, accent `#0F766E`.
- Dark: background `#0B1220`, surface `#121C2E`, alternate surface `#18263D`, text `#E8EEF7`,
  muted text `#AAB8CC`, border `#34445E`, primary `#8CB4FF`, accent `#5DD6C0`.
- Success, warning and danger pairs use the token background and text colors.
- Cards have a 12dp radius, 1dp border and 16dp padding. Controls use 8-10dp radii. Touch targets
  are at least 44-48dp. Money uses tabular numerals. Icons are vector drawables in `res/drawable/`
  and the app icon is a vector ledger-chart mark (`ic_launcher`).

## Screens

One `MainActivity` has a top app bar (company name, counts, revision or unsaved chip, overflow
menu: Open sync file, Export sync file, About) and a bottom navigation bar with icons and labels.

1. **Dashboard**: cash and bank, income, expenses and net income cards; an income vs expenses bar
   chart for the last 6 months with activity; recent 5 transactions; sync status card.
2. **Transactions**: search by description, account, date or amount; card rows with date,
   description, account names, split count and total; tap to edit, long press to delete; floating
   "+" button to add. The full-screen editor has a date picker, description, reference, split rows
   with account spinner, signed amount and memo, add/remove split, and a live balance line
   ("Balanced" or "Difference") in success or danger color.
3. **Accounts**: balances computed from all splits (debit positive, credit negative), grouped by
   type with subtotals and a summary card.
4. **Sales**: Invoices and Bills segments from the read-only pack sections with party, number,
   dates, status pill, total and balance, and empty states.
5. **Payroll**: read-only saved pay runs with period end, year, employee count, gross, net,
   employee taxes and employer taxes, plus a notice that payroll is read-only on the phone.
6. **Sync**: file and revision details, count of changes to send (added, edited, deleted), saved
   and exported times, Open and Export buttons, how two-way sync works, conflict rule and an
   offline note.

## Sync pack and persistence

Format `aera.mobile-sync/v1` is unchanged: accounts, transactions with signed two-place decimal
splits that sum to exactly 0.00, and `deleted_transactions`. The app keeps unknown top-level keys
unchanged by editing the parsed `JSONObject`.

The desktop now also writes optional read-only sections: `invoices` and `bills`
(`id, number, party_id, party_name, date, due_date, status, total, balance`) and `payroll`
(`id, period_end, year, employee_count, gross, net, employee_taxes, employer_taxes`). Aera Mobile
reads them when present and shows friendly empty states when they are missing or empty. It never
edits them.

On open, a sync file is validated with clear messages (format id, accounts and transactions lists,
ids, splits list). The open pack and its original transaction ids and baseline are saved to
`filesDir/current-pack.json` after every open, edit, delete or export, so the session survives an
app restart. On export the app sets `base_revision` to the revision it opened, sets `exported_at`
to the current UTC time, keeps `revision`, ensures `deleted_transactions` exists, and keeps the
read-only sections unchanged. Deleting a transaction that came from the opened file adds its id
to `deleted_transactions`; new phone transactions get ids `m-<uuid>`.

All conflict checks happen in Aera on the desktop. The phone never merges.

## Code

- `MainActivity.java`: layout, top bar, bottom navigation, six screens, open and export flows.
- `PackData.java`: pack model, validation, balances, monthly chart data, pending change counts,
  export copy and local session persistence.
- `TransactionEditor.java`: full-screen add/edit/delete dialog with live balance check.
- `ChartView.java`: grouped bar chart view.
- `Ui.java`: design token helpers (colors, rounded backgrounds, ripples, buttons, cards, pills).
- `res/`: colors and themes (day and night), strings, vector icons and launcher icon.

## Limits and not verified

- Not compiled or tested in the authoring environment; only Java syntax was checked locally with
  a parser. GitHub Actions compiles the APK.
- Not installed or opened on a phone or emulator; visual layout, dark mode, chart and editor were
  not viewed on a device.
- No sync round trip with the desktop was run on a device or with native GnuCash.
- The app is a companion, not a full ledger: no invoices, bills, payroll edits, reports beyond the
  dashboard, attachments, bank feeds, e-filing or tax calculation.
- The open file and edits stay in internal storage; the user moves the exported JSON file between
  the phone and the computer. No encryption or password is added.
