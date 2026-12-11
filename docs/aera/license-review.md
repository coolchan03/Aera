# Upstream license review for the startup and About redesign

Reviewed for Phase 4 (redesign spec sections 22 and 23). Read against `LICENSE`, SlowBooks Pro 2026 Source Available License, version 2.0.

## What the license requires

- Section 3(d): the copyright notice, the license, and the attribution in Section 4 must not be removed or altered.
- Section 3(e): the names "SlowBooks" and "SlowBooks Pro" must not be used to endorse or ship a derivative work; forks must be renamed. Truthful statements that a program is derived from, or connects to, SlowBooks Pro are permitted.
- Section 4(b): the license and copyright notice must be included with every copy.
- Section 4(c): this acknowledgment must be retained in the documentation or an About screen:

  "SlowBooks Pro 2026 — originally created by Trent Von Holten"

## What this means for the redesign

- The main application may be branded Aera. Renaming is required by Section 3(e) for a derivative work.
- The acknowledgment, the copyright line (`Copyright (c) 2026 Trent Von Holten`), and a pointer to `LICENSE` must appear in an About window or in documentation shipped with the build.
- The legacy `#splash` dialog currently carries the "Before you start" terms and the "not affiliated" notice. Its removal is allowed only if the replacement keeps: the acknowledgment line, the license pointer, the copyright line, and the terms/no-warranty summary.
- Note: the app UI does not currently show the acknowledgment line; it appears only in docs under `docs/aera/`. Section 4(c) allows documentation, so this is compliant, but an About window should show it too.

## Status

- Review done. No notice text has been changed by this review.
- The replacement startup dialog, About window, and company wizard are not built yet.
