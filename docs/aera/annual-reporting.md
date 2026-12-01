# Aera annual Profit & Loss columns

Base: SlowBooks Pro 2026 v2.32.0, 9b7ae33a87ba53f60f84426cc2724f3b99b56637.

Choose **Year** in the existing Profit & Loss Columns selector and choose the date range. `GET /api/reports/profit-loss?start_date=2022-01-01&end_date=2025-12-31&columns=year` returns four calendar-year columns and the whole-range total. The existing cash/accrual choice, account hierarchy, adjusting-entry filter and saved report parameters remain in effect. PDF, print and wide/long CSV use annual labels and the same existing report services.

Years are January–December even when the company's fiscal year begins in another month. Partial first/last years show their exact covered dates. Each amount drills into that column's dates. The existing 60-column cap remains. Prior-year comparison cannot be combined with a period grid. No migration or dependency change is required.

The independent regression case contains a $600 invoice dated 2022-12-31 and a $1,000 unpaid invoice dated 2023-12-31. Three payments of $200, $125 and $275 settle the first invoice in 2023, 2024 and 2025. Expected annual accrual income is [600,1000,0,0], total $1,600; cash income is [0,200,125,275], total $600. Tests verify source-document IDs and leap-date inclusivity, saved replay, exports, fiscal settings and maximum dates.

Verification evidence is delivered separately with the patch. New API tests initially failed because upstream refused `year`; the UI regression initially failed because saved annual columns were discarded. The subsequent focused run passed 72 tests including the unchanged month/quarter and cash-basis suites. This is not a claim that all Aera reporting requirements are complete.

Remaining work: noncontiguous/custom column definitions, annual balance-sheet columns, formulas, benchmark integration, XLSX export and reusable financial disclosures. The pre-existing single-account drill does not forward the adjusting-entry filter to account_register; filtered drill parity remains a separate gate. Browser visual and Windows desktop verification require an available browser/runtime.

SlowBooks Pro 2026 — originally created by Trent Von Holten. See the unchanged LICENSE for governing terms.
