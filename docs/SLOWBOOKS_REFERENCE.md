# SlowBooks Pro reference review

## Purpose

SlowBooks Pro 2026 is an explicit product and workflow reference for Aera. It
is also present as a separate, pinned foundation candidate; it is more than a
documentation-only reference. The candidate has not been merged into this
checkout. This distinction matters: the current `D:\AI Projects\Aera` branch
still contains the GnuCash-based Python services, while the separate
`D:\AI Projects\Aera-workspaces\slowbooks-candidate` contains the SlowBooks
application and its branded desktop/web UI.

The project checkpoint records SlowBooks Pro 2026 v2.32.0 at commit
`9b7ae33a87ba53f60f84426cc2724f3b99b56637` and an eight-patch candidate. Its
recorded source-suite results are historical and include failures; they do
not establish that the candidate passed adoption acceptance. The current
engineering foundation decision is to continue with GnuCash as this checkout's
sole ledger engine and use SlowBooks for feature and workflow parity. The
separate candidate is not integrated. This follows the existing Aera adapter
and avoids incorporating source whose license terms restrict paid products;
whole-product distribution rights for GnuCash and other bundled components
remain a separate release gate.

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

## Architecture decision

This checkout's architecture specifies GnuCash as its sole ledger engine.
The separate SlowBooks candidate remains useful for feature discovery and
workflow comparison; its code, templates and assets are not integrated. The
GnuCash native binding and create/post/save/reopen acceptance gates are still
open, so this foundation choice does not mean the ledger integration or
product is complete.
