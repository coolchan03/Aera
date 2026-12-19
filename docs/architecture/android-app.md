# Aera Mobile (Android companion app)

Status: source and build workflow written on 2026-12-19. **Compiled by GitHub Actions only.** The
authoring environment has no Java or Android SDK, so the first compile ran on GitHub Actions:
run 50544651711 of `.github/workflows/android-build.yml` succeeded and uploaded the artifact
`aera-android` (contains `app-debug.apk`). The APK has **not** been installed on a phone or
emulator and no sync round trip on a device has been done yet.

## What the app does

Aera Mobile is a small companion app for the Aera desktop two-way sync. It uses only the Android
framework (Java, no AndroidX, no third-party libraries). It does not post to a ledger, does not
calculate tax and does not talk to a server. It has no internet permission.

- Open a sync pack JSON file exported by Aera (storage access framework).
- Show the company name, accounts and transactions from that file.
- Add a transaction offline. The user picks an account, a signed amount (debit positive, credit
  negative) and a memo for each split. At least two splits are required and the amounts must add
  up to 0.00.
- Edit or delete a transaction. Deleting a transaction that came from the desktop adds its id to
  `deleted_transactions`.
- Export the pack as a new JSON file. The user copies it back to the computer and imports it in
  Aera.

It is not a full accounting app: no reports, invoices, payroll, attachments or bank feeds. It does
not invent accounts; splits must use account ids that came in the pack.

## Sync pack format (`aera.mobile-sync/v1`)

```json
{
  "format": "aera.mobile-sync/v1",
  "company": {"name": "...", "currency": "USD"},
  "revision": "...",
  "base_revision": "...",
  "exported_at": "2026-12-19T21:00:00Z",
  "accounts": [{"id": "...", "name": "...", "type": "ASSET", "parent_id": "", "placeholder": false}],
  "transactions": [{"id": "...", "date": "YYYY-MM-DD", "number": "", "description": "...",
                    "splits": [{"account_id": "...", "amount": "-12.34", "memo": ""}]}],
  "deleted_transactions": ["id"]
}
```

- Amounts are signed decimal strings in ledger sign (debit positive, credit negative). Splits of
  one transaction must sum to exactly 0.00. Text is UTF-8.
- A desktop export has an empty `base_revision` and a `revision` token. On export from the phone,
  `base_revision` is set to the revision of the pack that was opened and `revision` is kept.
- New phone transactions get ids of the form `m-<uuid>`. Deleted transactions list only ids that
  came from the opened pack.

## Two-way sync and conflicts

The desktop keeps the base snapshot for the last exported revision. On import it compares the
base, the current desktop books and the returned pack. A transaction changed on both sides in
different ways is a conflict, and the desktop refuses the whole import and names the ids. The
phone never merges; it only sends its edits.

## Build

1. Push to `main`, to `freebuff/d57045b37d855896eb476b0b`, or run the `android-build` workflow by
   hand (Actions -> android-build -> Run workflow).
2. Download the `aera-android` artifact from the run. It contains `app-debug.apk`.
3. Install the APK on an Android 7.0 (API 24) or newer device. The debug APK is not signed for
   Play Store distribution.

The build uses Java 17, Gradle 8.7 and Android Gradle Plugin 8.5.2, with `compileSdk 34`.

## Limits and risks

- The code has not been compiled. The first GitHub run may find Java or Gradle errors that must
  be fixed before the APK is usable.
- The open file is kept in memory only. Rotation is handled by `configChanges`, but Android may
  still restart the activity; reopen the file in that case.
- The app has not been tried on a phone or emulator.
