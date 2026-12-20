# Mobile sync (Aera desktop and Aera Mobile)

Status: desktop engine and page are built and tested on a controlled test double (not GnuCash).
The Android app and its GitHub Actions build live in `android/` and `.github/workflows/android-build.yml`.
Native GnuCash is not run by these tests, and no phone test has been done yet.

## Idea

Aera stays the only authoritative ledger. The phone and the desktop exchange one JSON file, a
**sync pack**. The phone can show accounts, and show, add, edit and delete transactions. Nothing
else (invoices, bills, payroll, reports) goes to the phone, and those records stay unchanged on
the desktop.

## Pack format (`aera.mobile-sync/v1`)

```json
{
  "format": "aera.mobile-sync/v1",
  "company": {"name": "Example Company", "currency": "USD"},
  "revision": "3f2c...",
  "base_revision": "",
  "exported_at": "2026-12-19T12:00:00+00:00",
  "accounts": [{"id": "...", "name": "Checking", "type": "BANK", "parent_id": "...", "placeholder": false}],
  "transactions": [{"id": "...", "date": "2026-03-02", "number": "", "description": "Sale",
                    "splits": [{"account_id": "...", "amount": "10.00", "memo": ""},
                               {"account_id": "...", "amount": "-10.00", "memo": ""}]}],
  "deleted_transactions": [],
  "invoices": [{"id": "INV-0001", "number": "INV-0001", "party_id": "...", "party_name": "Customer",
                "date": "2026-01-05", "due_date": "2026-02-04", "status": "open",
                "total": "500.00", "balance": "200.00"}],
  "bills": [{"id": "BILL-0001", "number": "BILL-0001", "party_id": "...", "party_name": "Vendor",
             "date": "2026-01-06", "due_date": "", "status": "open",
             "total": "400.00", "balance": "400.00"}],
  "payroll": [{"id": "RUN-1", "period_end": "2026-02-15", "year": 2026, "employee_count": 2,
               "gross": "4000.00", "net": "3200.00", "employee_taxes": "800.00",
               "employer_taxes": "350.00"}]
}
```

- Amounts are exact decimal strings with two places, in ledger sign (debit positive, credit
  negative). Each transaction's splits must add up to exactly `0.00`.
- A desktop export has `base_revision` set to `""`. The phone opens that file and saves a new file
  with `base_revision` set to the desktop file's `revision`. The phone keeps the transaction ids
  it received. A new phone transaction gets a new id (the Android app uses `m-` plus a UUID).
- A deleted transaction is removed from `transactions` and its id is added to
  `deleted_transactions`.
- `number` is informational. Desktop edit and post commands do not set a transaction number, so
  a number typed on the phone is not stored.
- `accounts` are read-only on the phone. Any change to them is refused at import.
- Read-only display sections (optional in older packs and older saved snapshots):
  - `invoices` and `bills`: from saved customer invoices (`AR`) and vendor bills (`AP`) with live
    balance; `date` and `due_date` are `YYYY-MM-DD` (`due_date` is `""` when none was set);
    `status` is the saved document status; all money is a two-decimal string.
  - `payroll`: one row per saved pay run: `period_end` is the run pay date (`YYYY-MM-DD`),
    `year` is the whole-number calendar year, `employee_count` is the count of distinct
    employees in the run, `gross` is the sum of gross pay, `net` the sum of net pay,
    `employee_taxes` the sum of federal income tax, state income tax, Social Security, Medicare
    and additional Medicare withheld, and `employer_taxes` the sum of employer Social Security,
    Medicare and FUTA. No values are calculated for the phone; they come from saved results.
  - Empty sections are `[]`. A pack without these keys is read as empty lists.
  - The desktop stores these sections in the base snapshot. At import, each section in the
    returned pack must equal the base snapshot: a changed value, or a missing section when the
    base has rows, refuses the whole import with `Read-only Aera data changed on the phone:
    <sections>. Nothing was changed.` They never change the ledger.
  - Saved snapshots from before this change have only `accounts` and `transactions`; they still
    load and import, with empty read-only lists.

## Two-way merge

At export the desktop stores the snapshot under the new `revision` in the company records group
`mobile_sync` (the last 5 revisions are kept). At import the desktop compares three states for
each transaction id:

| desktop since export | phone | result |
| --- | --- | --- |
| unchanged | unchanged | nothing |
| unchanged | added / edited / deleted | apply the phone change |
| changed | unchanged (same as the base) | keep the desktop change |
| changed | changed the same way | nothing (already applied) |
| changed | changed differently | **conflict: refuse the whole import, write nothing** |

A desktop transaction created after export is kept. A phone change that uses an account not in
the desktop company, or a phone delete of a transaction the phone never received, is a conflict.
Re-importing the same file after a successful import changes nothing: added phone ids are mapped
to their new desktop transaction ids in `mobile_sync.id_map`.

## Applying changes

- add: `CompanyService.post` through `aera.postings.post_and_record`.
- update: `CompanyService.edit_transaction` (description, date, splits and memos; the reason is
  "Changed on the mobile app" in the audit history).
- delete: `CompanyService.delete_transaction` (same reason in the audit history).

These are the same service calls the desktop register uses. Linked invoice/bill/payment postings,
reconciled splits and closed periods are still refused by those calls. Aera has no transaction
boundary across several service calls, so if the service refuses one change in a multi-change
import, earlier changes in that import can already be applied. The error says how many were
applied and asks for a new export. A refused import with conflicts writes nothing.

## Code

- `src/aera/mobile_sync.py`: pack validation, `build_snapshot`, `export_pack`, `merge` (pure
  three-way merge), `import_pack`, `sync_status`, `parse_pack`, `pack_to_json`, `mobile_sync.money`.
- `src/aera/ui/mobile_sync_page.py`: `MobileSyncPage` with Export and Import buttons, summary and
  transaction table.
- `tests/test_mobile_sync.py`, `tests/ui/test_mobile_sync_page.py`: pure and controlled-double
  tests (synthetic data).
- `android/`: Android app. `android/README.md` describes the build.

## Not verified here

- Native GnuCash run of export/import (no native runtime in this environment).
- The Android app compiles only on GitHub Actions; it was not built or run locally.
- No real phone test yet.
- Passwords and encryption are not added; the sync file is plain JSON.
