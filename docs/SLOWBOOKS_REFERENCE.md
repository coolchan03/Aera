# SlowBooks Pro reference review

## Purpose

SlowBooks Pro 2026 is an explicit product and workflow reference for Aera. It
may inform feature discovery, acceptance criteria, and interoperability ideas.
It is not currently an Aera runtime dependency or accounting engine. Aera's
current technical plan keeps GnuCash as its ledger engine and implements
application workflows in Aera's Python service.

The [SlowBooks README](https://github.com/VonHoltenCodes/SlowBooks-Pro-2026)
describes the project as an independent, from-scratch implementation inspired
by QuickBooks 2003; it says no Intuit source or binaries were available,
decompiled, or used. It describes a Python/FastAPI, SQLAlchemy application
with PostgreSQL and SQLite storage and a vanilla HTML/CSS/JavaScript UI. These
statements are the upstream project's descriptions, not an Aera technical or
quality audit.

## License boundary

The current upstream [LICENSE](https://github.com/VonHoltenCodes/SlowBooks-Pro-2026/blob/main/LICENSE)
is labeled "Source Available License, version 2.0". It permits reading,
modifying, and redistributing the software subject to conditions, but
restricts selling or including the software or a derivative in a paid product
or service. It distinguishes independent tools that interoperate through
documented APIs or data formats from works that incorporate its code,
templates, or assets. Aera must not copy or adapt SlowBooks source, templates,
or assets into its deliverables without a separately reviewed rights basis.
This is a project constraint summary, not legal advice; recheck the exact
license attached to any specific revision before relying on it.

## How to use the reference

For each requested capability:

1. Record the observed user workflow and the relevant upstream revision or
   documentation URL. Do not copy implementation text or code.
2. Convert the workflow into Aera-owned requirements, including accounting
   invariants, authorization, provenance, error behavior, and unsupported
   cases.
3. Implement through Aera's own domain/service contracts. All ledger changes
   must continue through the configured native-engine publication boundary.
4. Add synthetic Aera tests for expected results, invalid inputs, retries,
   rollback, and audit evidence before presenting the feature as complete.
5. Revisit this review when upstream behavior or licensing changes. A feature
   comparison is not proof of financial correctness or legal clearance.

## Architecture decision status

The current Aera architecture specifies GnuCash as the sole ledger engine;
SlowBooks has not been adopted or integrated. A future proposal to replace or
supplement that engine requires a deliberate architecture review covering
native data ownership, migration, posting/read-back invariants, feature
coverage, test evidence, and distribution rights. Do not switch engines or
introduce a second posting path as part of ordinary feature work.
