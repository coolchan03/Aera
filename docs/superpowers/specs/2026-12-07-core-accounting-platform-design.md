# Core Accounting Platform Design

## Intent

Implement the requested non-UI Aera product surface in testable vertical slices before beginning desktop UI work. All financial mutations continue through the existing validation, native-engine, storage, audit, period-lock, and idempotency boundary.

## Goals

- Complete durable company controls: encryption, backups, restore, recovery, permissions, and migration handling.
- Add operational accounting modules: imports, matching, AR/AP, accountant controls, loans, assets, mileage, payroll, and sales tax.
- Add reconciled reports and export formats.
- Implement versioned Aera–Taxora transfer and approved-adjustment round trips.
- Preserve provenance, source hashes, audit history, and deterministic replay for every financial result.

## Non-goals

- Desktop, web, Android, or visual UI work until the non-UI slices are implemented and reviewed.
- Silent balancing, an alternate ledger, unsupported jurisdictional claims, or fabricated tax rules.

## Constraints

- GnuCash remains the sole authoritative posted ledger.
- New financial mutations must use the common posting boundary.
- Synthetic fixtures only; no client data or credentials.
- Existing native-runtime gates remain explicit; controlled doubles do not count as native acceptance.
- Company-file encryption is opt-in during setup, while staging, attachments, backups, and recovery files follow the selected security policy.

## Approaches

1. Add each feature directly to the existing service and SQLite envelope. This is fastest and preserves current behavior, but risks a large coupled service.
2. Add focused domain modules with explicit records and adapters, then connect them to the existing service boundary. This adds small interfaces but keeps calculations, provenance, and tests isolated.
3. Introduce a new event-sourced ledger. Rejected because it conflicts with the requirement that GnuCash remain authoritative.

The implementation uses approach 2. Work proceeds in dependency order: shared records/provenance, controls/security, imports and operational modules, reports, Taxora, then a whole-branch cleanup and review.

## Acceptance

Every slice must have failing tests observed before implementation, passing focused and full-suite verification, updated progress evidence, and a pushed commit. No slice is called production-complete while its native acceptance gate remains synthetic or unavailable.
