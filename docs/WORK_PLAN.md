# Work plan: everything needed to finish

Sources: `docs/reference/Aera_Implementation_Manual.md` (§ numbers below), `docs/WHAT_IS_LEFT.md`, `MILESTONES.md`.
Status: `[x]` done with a test or check, `[ ]` not done yet, `[B]` blocked or unavailable (reason given, dealt
with at the end). Work proceeds top to bottom.

## A. Check what already exists against the manual's worked examples
- [x] A1 §6 journal fixture ($1,000 gross, $1,092.50 each side, 941 bucket $233)
- [x] A2 §9 loan: $60 interest, $480 principal; actual/365 $59.18
- [x] A3 §9 lease: opening 1,909.09, interest 190.91, closing 1,000.00
- [x] A4 §9 depreciation: 8,000 carrying value, 1,000 gain
- [x] A5 §9 cash and accrual sales across year end
- [x] A6 §8 sales tax: $14.85 split, half returns sum to $14.85
- [x] A7 §8 bank reconciliation: 1,280 cleared, -30 difference
- [x] A8 §8 overpayment leaves $25 unapplied; aging ignores later payments (fixed; credit notes have no date)
- [x] A9 §6 401(k)/Roth/cafeteria example: income wages 1,750, FICA wages 1,900, net 1,700

## B. Payroll core (§1)
- [x] B1 Filing statuses accepted and reach state tables
- [x] B2 Nevada 2026 base
- [x] B3 Explicit Arizona rule; unhandled state raises
- [x] B4 Recorded wage bases used by returns and Form 941
- [x] B5 Unemployment status per employee: taxable, explicit zero, exempt, reimbursing, missing; approval needs evidence
- [x] B6 Separately addressable state withholding and Medicare liability accounts (optional roles)
- [x] B7 Dated employer rate records; overlapping records stop approval: rates screen; overlapping records are refused
- [x] B8 Payroll before Aera: per-employee totals paid through a date, used by forms, state returns, wage bases and limits
- [x] B9 Void a pay run (desktop): latest first, reversing entry, filed returns left to the user
- [x] B10 401(k)/403(b)/SIMPLE deferral and catch-up limits (2026, IRS release read)

## C. State programs (§3, §4)
- [x] C1 Worker-paid disability, leave and unemployment deductions, with report
- [x] C2 Mississippi training; California ETT
- [x] C3 New York disability (DBL), worker share (state board page read)
- [x] C4 Hawaii TDI, worker share (2026 weekly maximum from the labor department notice, via search)
- [x] C5 Main rate of each program agreed with agency search results (2026-12-29); DC has a 0.72%/0.75% conflict; bases and thresholds not all re-read
- [x] C6 New Jersey employer disability and Rhode Island Job Development Fund, from the second employer rate

## D. State unemployment returns (§2, §3)
- [x] D1 Texas, Mississippi, Delaware worksheets; zero reports
- [x] D2 Quarterly wage detail report for every state (a source list, not the state's form)
- [x] D3 Delaware UC-8 lines 1-10 and the $14,500 base match the 2026 form (read 2026-12-27)
- [x] D4 Worker counts on the 12th from the pay period dates on pay runs (Delaware line 1, Form 941 line 1)
- [x] D5a Texas wage report upload file (TxUS employer CSV, from the official specification)
- [ ] D5b Mississippi and Delaware upload files; other states' returns and layouts

## E. State income withholding (§5)
- [x] E1 Massachusetts, New Mexico, Indiana line 7
- [x] E2 New Mexico, Massachusetts and Indiana checked; fixed New Mexico semimonthly single (10.18 to 18.10, also wrong in the reference file)
- [x] E3 District of Columbia: USDA National Finance Center formula (OTR's own pages refuse this environment)
- [x] E4 Georgia before May 11, 2026
- [x] E5 Utah before June 1, 2026
- [x] E6 Employer HSA: California (DE 231TP) and Pennsylvania (PIT-06-005, UC Law 4(x)(2)); New Jersey still refused, its treatment unconfirmed
- [x] E7 Bonus at the flat 22% federal rate (no-wage-tax states and Pennsylvania; other states: enter as regular pay)
- [x] E8 Delaware withholding filing frequency from the lookback total, with due dates
- [x] E9 Other local taxes: the employer gives the locality's name, rate and exempt amount (rates are not looked up; no local returns)

## F. Federal forms and filing (§7)
- [x] F1 Federal deposit due dates
- [x] F2 Form 941 line 1: enter the count on the 12th under filed-941 details (pay periods are not recorded)
- [x] F3 Form 941 Schedule B figures (the Schedule B PDF is not filled)
- [x] F4 Form 940 lines 9 and 10 (excluded or late state wages): line 9 figured; a partial exclusion (line 10) stops the form
- [x] F5 W-2 box 12 TT (overtime premium) and box 14 (state program deductions)
- [x] F5b W-2 local boxes 18-20 from pay-run local taxes (Indiana and Maryland county tax stays in box 17)
- [x] F5d W-2 boxes 7, 14b and 12 TP, W-3 box 7, Forms 941 and 944 tip lines, from tips entered on pay runs (tip credit against minimum wage is not figured; W-2c does not cover box 7)
- [x] F5c Fixed: hourly overtime started at 40 hours even on biweekly, semimonthly and monthly pay
- [x] F6 W-3 check against the 941s: differences shown with the W-3
- [x] F7a 1099-NEC boxes 1b-1d, 3, 4-7 from typed amounts
- [x] F7b 1099-NEC box 2 checkbox
- [x] F7c 24% backup withholding on bill payments (desktop), posted to a liability account; Form 945 figures and 1099-NEC box 4 (no Form 945 PDF)
- [B] F8 SSA EFW2 file: SSA's EFW2 specification refuses this environment (403)
- [B] F9 IRS IRIS (1099) and MeF (94x) XML: IRS XML schemas need an e-Services account
- [B] F10 Sending a return and recording acceptance: needs transmitter codes and agency accounts

## G. Business workflows (§8)
- [x] G1a Customer returns restore stock at original cost (desktop)
- [x] G1b Returns to vendors: stock leaves at current cost, price difference to cost of goods sold
- [x] G1c Returns on the web screens, which the Android app shows
- [x] G2 Partial invoicing and billing of estimates and purchase orders by amount; the rest stays open (not by item quantity)
- [x] G3 Crash-safe posting: retries leave one posting: existing retry tests pass with a controlled engine
- [x] G4 Bank matching: look-alike lines report; deposit net of merchant fee (desktop); pending items are not imported until final
- [x] G5 Statement import checks opening and closing balances when given (desktop, web)
- [x] G6 Direct deposit file validation: existing tests pass; bank acceptance is I9
- [x] G7 Sales tax source figures by quarter, account and rate (not a jurisdiction form)

## H. Accounting depth (§9)
- [x] H1a Loan payoff quote (order of application already existed: interest, fees, escrow, principal)
- [x] H1b Optional two-person approval
- [x] H2 Closing preview and period lock (desktop and web)
- [x] H3 Taxora re-export makes no second adjustment: existing import is idempotent by command id
- [x] H4a Exchange gain or loss worksheet in the home currency (nothing posted)
- [ ] H4b Multi-currency books: foreign-currency accounts, invoices and postings (needs the native engine to verify)

## I. Release and product gates (§10, MILESTONES)
- [x] I1 Windows native GnuCash gate: run by the Windows workflow with GnuCash 5.17, recorded in `docs/AUDIT.md`
- [B] I2 Desktop keyboard, scaling and screen reader checks: needs a person at a real desktop with a screen reader
- [x] I3 Browser edition click-through in Chromium: all 50 screens opened and reports run in Chromium; posting not clicked through
- [B] I4 Android build and device test: no Android device here; CI builds the APK
- [x] I5 Encryption, backup and restore tests: existing backup and restore tests pass; encryption stays optional
- [x] I6 Licence and SBOM tests pass: pass with packaging/requirements-ocr.txt installed
- [B] I7 Signed installers: needs a code-signing certificate and release keystore
- [B] I8 Outside security review: needs an outside reviewer
- [x] I9a Taxora reads the export: tests run Taxora's own import code when its source is present (`AERA_TAXORA_PATH`)
- [B] I9b Live SimpleFIN and bank NACHA acceptance: needs a SimpleFIN token and a bank test channel

## Due before the first 2027 payroll

- [x] 2027 federal withholding, Social Security base, HSA and retirement limits, federal holidays.
- [x] 2027 withholding from 2027 documents: AZ, CA, CO, CT, IA, IL, IN, MN, MO, NC, NE, NY, OR, RI, SC, KY, MI,
  MS, MT, VA, and MA (from a draft). Same rules as 2026: DE, ID, KS, NJ, OH, OK, PA, UT, WI, WV.
- [ ] No 2027 rules for AL, AR, GA, HI, LA, MD, ME, ND, NM, VT: refused unless "Use 2026 state rules" is yes on the
  employee. What was searched: `docs/SOURCE_SEARCH_2027.md`.
- [ ] MA: compare with the final Circular M when published.
- [x] DC withholding, on the USDA National Finance Center formula (TAXES-22-28); compare with the District's own tables.
- [x] 2027 disability and paid leave program rates (sources in aera/state_programs.py).
- [x] 2027 unemployment wage bases for 23 states with a source each; elsewhere the employer enters the one on the notice.
- [x] 2027 Texas, Mississippi and Delaware returns, on the 2026 lines and marked so.
- [B] 2027 tax forms: the IRS 2027 editions are not final; add them when published.
- [x] Employer tip credit worksheet (Form 8846, food and beverage).
