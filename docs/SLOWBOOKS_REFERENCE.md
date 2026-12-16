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

The pinned v2.32.0 candidate's [LICENSE](https://github.com/VonHoltenCodes/SlowBooks-Pro-2026/blob/9b7ae33a87ba53f60f84426cc2724f3b99b56637/LICENSE)
is labeled "Source Available License, version 2.0". The user has confirmed
Aera is a no-fee product, not a paid product or paid hosted service. That
removes the license's paid-product restriction for the current distribution
plan: Aera may copy, modify and redistribute code from this revision if every
copy retains the license and copyright notice and the required
"SlowBooks Pro 2026 — originally created by Trent Von Holten" acknowledgment.
Any derivative must remain under Aera's own product name. The full license is
retained at `licenses/SlowBooks-Pro-2026-LICENSE.txt` and its required notice
is recorded in `THIRD_PARTY_NOTICES.md`.

For each adapted file, record its exact upstream path/revision, the adapted
behavior, and the applicable notice in the Aera source. Keep code reuse
selective: SlowBooks routes and services often depend on its SQLAlchemy ledger
and cannot bypass Aera's GnuCash posting boundary. Recheck the exact license
and distribution model if Aera later becomes fee-based or hosted for third
parties. This is a project constraint summary, not legal advice.

## How to use the reference

For each requested capability:

1. Record the observed user workflow and exact upstream revision/path.
2. Reuse and adapt portable code when it speeds implementation; retain the
   source attribution and license required for that file.
3. Adapt workflows to Aera-owned domain/service contracts, accounting
   invariants, authorization, provenance, error behavior, and unsupported
   cases. All ledger changes
   must continue through the configured native-engine publication boundary.
4. Add Aera tests for independent expected results, invalid inputs, retries,
   rollback, and audit evidence before presenting the feature as complete.
5. Revisit this review when upstream behavior or licensing changes. A feature
   comparison is not proof of financial correctness or legal clearance.

## Architecture decision

This checkout's architecture specifies GnuCash as its sole ledger engine.
The separate SlowBooks candidate is now an approved free-distribution source
for selective code reuse under its retained license and attribution. Its
separate SQLAlchemy ledger is not the Aera ledger; adapted posting code must
still use Aera's configured GnuCash boundary. The GnuCash native binding and
create/post/save/reopen acceptance gates are still open, so selective reuse
does not by itself establish ledger acceptance or product completion.
