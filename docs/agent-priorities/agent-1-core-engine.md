# Agent 1 — core accounting engine

Planning basis: 8–12 weeks total, with parallel capacity and no prolonged
external-runtime blocker. Estimates are target week bands, not completion
claims. This checkout selects GnuCash 5.17 as its ledger engine; SlowBooks is a
feature/workflow reference. Whole-product distribution licensing and native
GnuCash acceptance remain open. 109 product checks are open.

## P0 — unblock the ledger and data safety

1. **Native GnuCash build, Guile runtime and binding acceptance** — **Weeks
   1–2; In progress.** Dependencies: verified 5.17 archive, provisioned UCRT64
   packages and isolated runner. Blocker: CMake cannot query Guile prefix;
   direct UCRT Guile exits 0xC0000409. Acceptance: unchanged configure/build,
   upstream checks, install and import from the pinned UCRT64 interpreter pass
   with evidence and no diagnostic warning suppressions.
2. **Aera native create/post/save/reopen** — **Weeks 2–3; Open.** Depends on
   P0.1 and the existing PostingCommand → validator → native worker boundary.
   Acceptance: real GnuCash creates a company, posts a balanced journal, saves
   and reopens identical supported logical state; invalid posts and interrupted
   publication preserve prior bytes, audit and receipt.
3. **Company storage integrity and recovery acceptance** — **Weeks 2–4; Open.**
   Depends on P0.2. Exercise encrypted company files, key rotation, backups,
   restore, generation checks, crash recovery and no-overwrite behavior using
   real persisted files. Acceptance: fault injection recovers one valid
   generation and an independently reopened native book with no plaintext
   staging/backup leak.

## P1 — broaden accounting correctness

1. **Expand posting beyond ordinary USD journals** — **Weeks 4–7; Open.**
   Depends on P0.2. Add the next scoped currency/business workflows with native
   fixtures. Acceptance: exact native amounts, commodity units, balances and
   reversals reconcile; unsupported cases fail explicitly.
2. **Native audit, period close and migration compatibility** — **Weeks 4–6;
   Open.** Depends on P0.2/P0.3. Acceptance: idempotent retries, closed-period
   protection, schema migrations and legacy recovery preserve provenance and
   do not silently change balances.

## P2 — release hardening

1. **Packaging, upgrades and performance limits** — **Weeks 8–12; Open.**
   Depends on P0/P1. Acceptance: supported Windows install/upgrade, signed
   component inventory, backup/restore and large synthetic-book evidence;
   GnuCash and bundled-component license review closed.

Keep PostingCommand, ValidatedPosting, BookView, NativeEngine, CompanyService
and CompanyStore contracts stable. Main agent owns integration and full
regression runs.
