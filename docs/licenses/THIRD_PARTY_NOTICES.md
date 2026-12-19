# Third-party notices for Aera

Last updated: 2026-12-18. This file lists the third-party software Aera uses and the license each
component carries. It is a notice file, not legal advice. The distribution license for the combined
Aera application is still an owner decision (M23).

## The ledger engine (required at run time for real companies)

- **GnuCash 5.17** (pinned commit `0e302675fff4bf6dccf62ba876c7d306b7152d0e`, source in
  `third_party/gnucash`). License: GNU General Public License, version 2 or later (see
  `third_party/gnucash/LICENSE`). Aera talks to GnuCash through its Python bindings in a separate
  process and keeps GnuCash as the only accounting engine. GnuCash is not bundled in the Windows
  preview build and must be installed or bundled before real companies can be created or opened on
  Windows.
- **GnuCash dependencies.** A full GnuCash build also uses GLib, GTK, Guile, libxml2, libxslt,
  AqBanking, SQLite and other libraries. Their notices come with the GnuCash build that is installed
  or bundled. They are not copied into this repository.

## Desktop user interface

- **PySide6 6.12.1** (Qt for Python) and **shiboken6 6.12.1**. License: LGPL-3.0-only, GPL-2.0-only
  or GPL-3.0-only (tri-licensed; Aera uses the LGPL option). PySide6 stays dynamically linked. Keep
  the LGPL notice and allow the user to replace the PySide6 libraries when distributing the app.
- **Qt 6** runtime libraries inside the PySide6 wheel. License: LGPL-3.0 (Qt open-source use).

## Reports, imports and helpers

- **openpyxl 3.1.5** with **et_xmlfile 2.0.0**. License: MIT (openpyxl); et_xmlfile is MIT as well.
  Used to read .xlsx bank imports and to write .xlsx report exports.
- **pypdf 6.17.0**. License: BSD-3-Clause. Used to read text-layer PDF bank statements. pypdf
  includes no cryptography dependency for the features Aera uses.
- **reportlab 5.0.1**. License: BSD-3-Clause. Used to write PDF reports and packages.
- **Pillow 13.0.0** (required by reportlab). License: MIT-CMU (HPND). Used only through reportlab.

## Development and test tools (not part of the distributed application)

- **pytest 9.2.0** (pinned 9.1.1 in packaging/requirements-test.txt) and related plugins **pluggy**,
  **iniconfig**, **packaging**: MIT.
- **pytest-qt 4.5.0**: MIT.
- **PyInstaller 6.22.3** (Windows build only, pinned in packaging/requirements-build.txt). License:
  GPL-2.0-or-later with the PyInstaller bootloader exception that permits building and distributing
  bundled applications under other licenses.

## Project documents and reference material

- **UI UX Pro Max skill** (`.agents/skills/ui-ux-pro-max/`): license notice kept in
  `.agents/skills/ui-ux-pro-max/LICENSE`. Used as a design reference and generator; its generated
  `design-system/aera/MASTER.md` is kept as provenance.
- Reference repositories recorded in `docs/UPSTREAM_REVIEW.md` are read-only references. Their
  licenses are recorded under `evidence/upstream/licenses/`. They are not merged into Aera.

## What this audit does not decide

- The license under which Aera itself is distributed (owner decision).
- Whether GnuCash is bundled inside the Aera Windows package or installed separately. Bundling
  GnuCash with the app makes the distributed package carry GPL obligations for GnuCash and its
  dependencies; this must be settled with the owner decision.
- Commercial license terms for Qt, if any are needed.
