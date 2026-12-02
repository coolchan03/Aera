# A1 financial features — cycle 3
Parent: 1eb07dda1ad05fe09e706f2e691ba29a04255aeb (cycle 2); recovered SlowBooks + Aera base e54fd31044f106c6f4d38bb81ebf16ee567410c6; upstream 9b7ae33a87ba53f60f84426cc2724f3b99b56637.

## Implemented
- Integrated the latest hash-verified cycle-2 XLSX follow-up, including P&L workbook download, precision handling, CSV parity, stable selected-year filenames and export metadata.
- Added selected nonconsecutive calendar year-end Balance Sheet columns with independent as-of balances, computed equity line identity, per-date cash/accrual selection and basis notes.
- Reused the native _bs_period and existing _bs_layout/family_rows. No summation of stocks, no duplicate posting engine, no persistence changes or migration.
- Added existing report modal control, saved report parameters, individual account drill links and CSV/PDF/print/XLSX routes. PDF section grids paginate by the existing column cap. Excel works for single-date, prior-year and selected-date balance sheets.
- Retained four HTTP/database acceptance tests and six workbook regressions.

## Verified
On P: five new standalone balance comparison tests passed; exact extracted balance_sheet route with real family_rows and synthetic period callbacks passed for both bases; exact CSV and PDF-section contracts passed; Node selected-year balance UI contract passed. Cumulative previous P&L UI and new balance UI probes also passed. All candidate source edit anchors and Python AST/Node syntax checked. In the temporary environment: 12 workbook unit tests passed (six P&L regressions, six new Balance Sheet cases); tested workbook source SHA256 922c7cfe8d50afb6095008fed4c41c3122e31b2c21861081f28f98da80963103 matches P: candidate. These checks are not a real database or browser run.

## Remaining
Full HTTP/DB/PDF rendering/browser/desktop tests pending: existing test runtime lacks pytest, FastAPI, SQLAlchemy and openpyxl. No whole milestone marked accepted. No shared migration or central integration. Individual BS drill links use the native fiscal-year opening balance + movements, not a cross-date total. Loan, mileage and improvements recovery still outstanding. Other agents' workspaces untouched. No push or release.
