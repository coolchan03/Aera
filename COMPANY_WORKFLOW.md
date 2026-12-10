# Company workflow foundation

This implementation provides a command-line workflow for **synthetic, plaintext development companies**. The native GnuCash build and the guarded native integration test are separate acceptance gates. Passing validator, envelope, or workflow tests does not establish native posting correctness.

## Available behavior

- Review business, HOA, nonprofit, and governmental starter charts.
- Create an empty USD company with a unique permanent UUID, fiscal start month, and native accounts. The charts do not create balances, transactions, reserve funding, donor restrictions, or compliance rules.
- Refuse an existing destination, a wrong extension, Windows reserved names, invalid filename characters, or trailing spaces/dots. Creation never silently changes the filename.
- List company manifests, open an existing manifest, and inspect native accounts when the supported engine is available.
- Validate and explicitly approve ordinary same-currency journals through one service.
- Autosave incomplete JSON drafts without affecting the native payload; reject stale draft edits.
- Find saved drafts after restart, reopen incomplete content, and resume with revision checks.
- Post an exact reviewed draft revision and consume it in the same envelope transaction as the snapshot, audit event, and receipt.
- Close periods through an inclusive date. Successful command retries return their original receipt after generation advances or the period closes.

Company rename, migrations, a desktop interface, multiuser authorization, automated backups, and encryption remain later gates. An actor string and an approval flag identify an approved command; they do not implement authenticated roles.

## Runtime

Use the pinned GnuCash **5.17** build from commit **0e302675fff4bf6dccf62ba876c7d306b7152d0e**, with Python bindings enabled. The parent service can run in ordinary Python 3.11+, but native workers must use the interpreter compatible with the compiled bindings:

    D:\AI Projects\Aera\.runtime\toolchains\msys64\ucrt64\bin\python.exe

Set these environment variables before invoking the launcher:

    $env:AERA_GNUCASH_PYTHON = 'D:\AI Projects\Aera\.runtime\toolchains\msys64\ucrt64\bin\python.exe'
    $env:AERA_GNUCASH_MODULE_PATH = '<D: directory containing the installed gnucash package>'
    $env:AERA_GNUCASH_DLL_PATH = 'D:\AI Projects\Aera\.runtime\toolchains\gnucash-5.17\bin'

Module and DLL path lists use the Windows semicolon separator. Explicit --gnucash-python, --module-path, --dll-path, and --stage-root arguments are also available before the subcommand. Configure the actual installed paths; this workflow does not install or download a runtime.

The adapter checks the reported 5.17 version and a clean 5.17 release tag or matching pinned commit prefix. GnuCash obtains the revision using git describe; the release tag is a valid native revision string. Full source and binary provenance remains the baseline build gate.

Missing interpreter, missing bindings, an unsupported version, or a different/dirty revision fails closed. No fake production ledger or handwritten native XML is generated.

## Commands

From this worktree:

    .\scripts\aera.ps1 templates
    .\scripts\aera.ps1 create 'D:\AI Projects\Aera\synthetic\Example.aera' --name 'Synthetic Example' --template business
    .\scripts\aera.ps1 list 'D:\AI Projects\Aera\synthetic'
    .\scripts\aera.ps1 info 'D:\AI Projects\Aera\synthetic\Example.aera'
    .\scripts\aera.ps1 info 'D:\AI Projects\Aera\synthetic\Example.aera' --native

Create the destination directory explicitly before company creation. Native inspection returns account GUIDs, names, codes, types, and exact native balances as numerator/denominator pairs.

Posting JSON uses decimal strings and existing native account GUIDs:

    {
      "command_id": "a08b773c-4ae3-4b75-9f18-2088cb198d2d",
      "company_id": "<UUID from the company manifest>",
      "posted_on": "2026-11-30",
      "currency": "USD",
      "description": "Synthetic receipt",
      "splits": [
        {"account_id": "<native bank GUID>", "value": "125.25", "memo": ""},
        {"account_id": "<native income GUID>", "value": "-125.25", "memo": ""}
      ]
    }

Persist the JSON under D: and validate before approving:

    .\scripts\aera.ps1 validate 'D:\AI Projects\Aera\synthetic\Example.aera' 'D:\AI Projects\Aera\synthetic\posting.json'
    .\scripts\aera.ps1 post 'D:\AI Projects\Aera\synthetic\Example.aera' 'D:\AI Projects\Aera\synthetic\posting.json' --expected-generation 0 --actor synthetic-reviewer --approve

Reuse the same command ID and exact request when retrying. Reusing an ID for changed content conflicts. A stale new command must be reloaded and reviewed against the current generation.

Drafts accept incomplete form JSON; a posted draft must contain a complete posting command:

    .\scripts\aera.ps1 draft-save 'D:\AI Projects\Aera\synthetic\Example.aera' receipt-draft 'D:\AI Projects\Aera\synthetic\posting.json' --expected-revision 0
    .\scripts\aera.ps1 draft-show 'D:\AI Projects\Aera\synthetic\Example.aera' receipt-draft
    .\scripts\aera.ps1 post 'D:\AI Projects\Aera\synthetic\Example.aera' 'D:\AI Projects\Aera\synthetic\posting.json' --expected-generation 0 --actor synthetic-reviewer --approve --draft-id receipt-draft --draft-revision 1
    .\scripts\aera.ps1 close-period 'D:\AI Projects\Aera\synthetic\Example.aera' 2026-11-30 --expected-generation 1 --actor synthetic-reviewer --approve

The next draft save supplies its current revision. After posting consumes a draft, use a new draft ID for a new form; consumed IDs are retired. Period closing advances the company generation without altering native bytes. Reopening a period requires a future controlled workflow.

## Find and resume saved drafts

Use the draft list after restarting to find work without remembering its ID:

    .\scripts\aera.ps1 draft-list 'D:\AI Projects\Aera\synthetic\Example.aera'
    .\scripts\aera.ps1 draft-list 'D:\AI Projects\Aera\synthetic\Example.aera' --limit 50 --offset 50
    .\scripts\aera.ps1 draft-show 'D:\AI Projects\Aera\synthetic\Example.aera' '<draft_id from draft-list>'

Replace the placeholder with an ID returned by draft-list. The list is empty
when no saved drafts remain, including after all drafts have been posted.

The list returns a JSON array containing only each draft's ID, current revision,
and last-updated timestamp. Payloads are retrieved separately with draft-show.
The newest saved drafts appear first; equal timestamps are ordered by draft ID.
The default page holds at most 100 drafts. --limit accepts integers from 1 to
1000, and --offset accepts nonnegative signed 64-bit integers. An empty company
or a page beyond the last draft returns [].

Each page reflects the data at the time of that query. Concurrent autosaves can
change the ordering between pages. Open the selected draft with draft-show,
continue editing its incomplete JSON, and supply that returned revision to the
next draft-save. A concurrent edit is rejected by the existing revision check;
reload and review before retrying. Drafts already consumed by posting are
excluded and their IDs remain retired.

Listing and reopening saved drafts work without GnuCash. Listing leaves the
native payload, company generation, drafts, command receipts and audit history
unchanged. These are logical state guarantees; SQLite may still use its normal
recovery files. The command adds restart discovery, not a desktop autosave
interface or proof of recovery from a power loss.

## Native and envelope boundaries

Each native operation runs in a fresh subprocess with a disposable staging directory. TEMP/TMP, native configuration/data directories, and XDG directories are redirected under that staging root; bytecode and user-site loading are disabled, and GSettings uses its memory backend. The interpreter and explicitly supplied DLL paths are placed first in PATH. HOME is not repurposed.

The worker loads and saves the real native XML backend. Native URI paths preserve spaces because the upstream parser does not percent-decode them. A native root account description binds the generated payload to the envelope company UUID.

The worker refuses native trading books and lot-linked transactions. Its environment removes GNC_AUTO_SCRUB_LOTS so host settings cannot activate unsupported lot scrubbing. The worker reuses the central command validator to reject a forged or noncanonical validated-data object before mutation. Before commit, it reads every proposed split back and checks exact amounts, values, accounts, memos, date, currency, split GUID set, and balance. After commit, it checks those fields again, compares the complete account catalogue, checks that precisely one transaction was added, and proves existing transaction snapshots stayed unchanged. It enumerates native transaction objects independently of account split lists to detect orphan relationships. Native account balances come from the engine.

Native sessions explicitly end and destroy in finally blocks. A failed mutation discards the entire staged book. Process exit closes GnuCash's global transaction-log handles; the parent then deletes the staging directory. The native save is not treated as Aera's atomic publication boundary.

For both creation and posting, the parent adapter then opens the exact saved candidate bytes in a second isolated native inspect worker. It compares the complete supported logical snapshot: book and account identities/settings, root, transactions, splits, reconciliation dates, read-only/closing flags, exact balances, and runtime metadata. Exact rationals may reduce without changing value; any other difference fails closed. The adapter returns the reopened book/details. Only after both workers succeed does the service call CompanyStore.publish (or create the envelope). The envelope rechecks generation, period lock, receipt, and optional draft revision while atomically publishing the opaque payload, audit event, and receipt.

## Verification and remaining gates

Run the full available Python suite:

    .\scripts\test-foundation.ps1

Run the actual native integration separately once the pinned build and paths exist:

    .\scripts\test-foundation.ps1 -Native

A native skip is **unverified**, not a passing native test. The native fixture creates a real book, posts an exact receipt, exits and reopens through new workers, checks GUIDs/dates/values/amounts/balances, retries idempotently, rejects an invalid journal, and checks staging cleanup.

Native dates use SetDate(day, month, year) and the upstream binding test's conversion of the returned local datetime to UTC before extracting its date. Unsupported platform conversions fail closed. Extreme historical/future dates and timezone portability still require dedicated native fixtures before report/date portability claims. No cash-basis reporting, multicurrency, business-subledger posting, asset lots, payroll, or tax calculations are implemented here.

Professional release remains blocked by the milestone matrix, including unchanged upstream build/tests, real native integration, encryption covering staging/logs/backups, authenticated authorization, crash/power-loss tests, report provenance, and the desktop design system.

## Primary implementation references

- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/bindings/python/gnucash_core.py
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/bindings/python/function_class.py
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/Transaction.cpp
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/TransLog.cpp
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/backend/xml/gnc-xml-backend.cpp
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/util/gnc-vcs-info

## Native process environment

The native worker starts with an explicit environment. It inherits only the Windows loader roots, `SYSTEMROOT` and `WINDIR`. Its `PATH` is constructed from the selected interpreter directory, explicitly configured DLL directories, and the Windows system directories; the host service's `PATH` is not forwarded. Its `PYTHONPATH` contains only the explicitly configured GnuCash binding directories.

Temporary, GnuCash, XDG, and Windows profile directories point to the operation's staging directory. User Python packages and bytecode writes are disabled, GSettings uses memory, and automatic Guile compilation is disabled. The worker receives no inherited service credentials, unrelated configuration, `PYTHONHOME`, Guile path overrides, `GNC_UNINSTALLED`, or `HOME`. GnuCash derives its installed data/module roots from the pinned installation. Any missing prefix or schema dependency found by the real native integration test must be supplied through a verified packaging or explicit configuration change.

Two tests use a completely synthetic parent environment to check credential exclusion and the exact runtime-variable/path boundary. Their results verify process configuration, not GnuCash import or native accounting behavior.

Pinned source references for this boundary: [environment setup](https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/core-utils/gnc-environment.c), [installed-prefix fallback](https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/core-utils/binreloc.c), and [native engine backend initialization](https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/gnc-engine.cpp).

## Existing native account units

Inspection rejects accounts outside the initial USD/100 contract even when a foreign-currency exchange rate would make split amount and value numerically equal. Each account must use the CURRENCY namespace, the company's currency mnemonic and commodity fraction, and the matching effective account SCU. This includes the structural ROOT that Aera explicitly assigns its company currency; ROOT remains non-postable. The internal SCUi field is not used as the precision policy because it may be zero while the effective SCU is the commodity fraction. The [pinned account implementation](https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/Account.cpp) and [API declarations](https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/Account.h) define that distinction.

Three synthetic native API boundary tests cover foreign currency/namespace, mismatched commodity fraction/effective SCU, and preservation of valid structural ROOT behavior. These fixtures do not constitute a native save/reopen test.

## Transaction commodity identity

Existing transaction inspection and new-transaction read-back both require the complete transaction commodity contract: CURRENCY namespace, the declared currency mnemonic, and the declared commodity fraction. A matching mnemonic or numerically equal split amount/value does not establish that contract. Three synthetic native API tests cover mismatched namespace, mnemonic and fraction at both call sites, plus a valid control. They do not exercise native serialization. The [pinned transaction implementation](https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/Transaction.cpp) accepts a non-null commodity in SetCurrency, so the adapter checks its narrower supported units explicitly.


## Evidence for this scoped checkpoint

The six CompanyTests boundaries passed: four pure profile/template/path cases and two temporary directory/file guards for missing native runtime and overwrite prevention. The adapter test module ran thirteen tests: twelve controlled native API/protocol/environment tests passed, while the one real GnuCash round-trip test was explicitly skipped. The account commodity/SCU regression first produced four expected failure records across three tests against the prior worker. The transaction commodity regression then produced four expected failure records across three tests against the worker without the transaction guard. The CLI returned the four starter charts as valid JSON without balances.

The final transaction guard changed only the worker, its synthetic boundary tests, this document and the compact verification record. The affected adapter module was rerun after that guard; the company-boundary and CLI results were retained from the immediately preceding verified installation, with their implementation files unchanged.

The fourteen CompanyWorkflowTests cases and the real native GnuCash create/post/save/reopen test were not executed by this checkpoint. They remain required integration evidence. The compact evidence/company-foundation-verification.json records exact source hashes, test counts and CLI results; it contains no raw diagnostic stream. Root-owned storage.py is an exact, separately verified dependency and is excluded from this company change.


## Draft recovery verification (2026-12-01)

The project Python discovery suite completed 94 tests: 93 passed and 1 skipped, with no failures or errors. This includes all fourteen CompanyWorkflowTests that were unexecuted in the earlier checkpoint, plus eight draft-discovery tests and one real-disk fresh-process recovery test. See [the recovery verification record](evidence/draft-recovery-verification.json) for exact source hashes, scope and test groups.

The disk recovery fixture stores explicitly synthetic opaque bytes. A fresh CLI process discovers a saved draft without knowing its ID, another process opens its incomplete JSON, and continued editing uses the returned revision while stale edits conflict. The native payload, company generation and audit history stay unchanged. This verifies envelope restart behavior; real GnuCash creation/posting, the unchanged upstream build/tests and power-loss recovery remain separate unverified gates.
