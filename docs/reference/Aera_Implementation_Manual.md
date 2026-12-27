# Aera | Implementation manual for the pre8 gaps

**December 26, 2026 · US payroll year 2026 · [reviewed source](https://github.com/coolchan03/Aera/tree/36dc0a1ac9056518b654cb0f334398c632a74678)**

Use this manual to implement and test the gaps in the [feature registry](https://github.com/coolchan03/Aera/blob/36dc0a1ac9056518b654cb0f334398c632a74678/docs/feature-registry.json). The numbered sections distinguish working calculation examples from design decisions and unresolved agency questions. Dollar examples assume covered US employees and standard contributory employers unless stated. Verify employer notices and effective editions before live use. Rates are percentage points, so 1.0 means 1%. The companion code accepts decimal strings.

**Deliverables.** Aera_UI_53.csv is a review sheet for 50 states, DC, Puerto Rico and the US Virgin Islands. Its rate ranges and new-employer column are a snapshot of Aera, including disputed entries. A dash means no single starting rate. It is unsafe to import these columns as employer elections. Aera_Payroll_Reference.py is standalone, uses fictional inputs and contains ten test methods. Run with Python 3.10 or later. It does not write to company files. Exact line mappings below are limited to the named forms. Unverified state returns, local taxes and private specifications remain open.

## 1. What to change first

| Location under src/aera | Present behavior | Change and proof |
|---|---|---|
| state_unemployment.py → info, contribution | One annual table. NV includes the next year's base. Generic 0–20% validation. | Resolve program, employer class, date and rate notice. Correct NV. Test different rate segments sharing one annual cap. |
| payroll_v1.py → employee_result | Missing SUTA rate yields zero with suta_figured false. FICA wages approximate UI with a CA adjustment. | Permit a marked estimate. For approval distinguish explicit zero, exempt, reimbursing, missing and ordinary taxable. Demand evidence for each. Derive wages separately by program. |
| payroll_v1.py → journal_for_run | Federal and state income tax share one withholding amount. | Generate separately addressable agency balances. A migrated company can retain a single control account if detail reconciles exactly. Never split old totals from guessed ratios. |
| tax_forms.py → _lines | Reconstructs multiple caps from one previous FICA wage accumulator. | Load opening balances by tax, then consume saved tax bases. Keep recomputation as a comparison. Verify employees imported midyear. |
| tax_forms.py → form_941, _w2, form_w2 | Third-month paid count fallback. One final state label for year totals. | Store actual service periods, work allocations and resident withholding. Group W-2 state and local rows separately. |
| state_returns.py → build_return | TX/MS only. Rebuilds from FICA wages, file history and default base. No activity aborts. | Read identical approved wage events and opening balances as payroll. Add a reviewed zero-return path. Retain refusals on missing history. |
| state_withholding.py → withholding | 39 listed jurisdictions. Final else performs AZ computation. | Replace else with explicit AZ and fail on any unhandled code. Add tests asserting every supported state resolves a rule. |
| payroll_posting.py and direct_deposit.py | Approval, ledger posting and file creation are separate operations. | Persist distinct IDs for obligation, ledger post, payment instruction and settlement. Prevent duplicate cash credits on bank import. |

### Data to save

Create effective-dated records. Money fields use integer cents or Decimal, dates use the local payroll calendar. Preserve incoming precision for rates. Never use a float for a check amount.

- **EmployerProgram** holds company ID, legal employer ID, agency, account, state/local code, program, employer type, coverage start/end, notice reference, employer and worker rates, rate unit, cap, cap reset date, cap type, special employer class, deposit schedule and explicit component-included flags.
- **WorkerElection** holds stable worker ID, resident and service locations, service allocation, form year, signed date, start/end, filing status, allowances by line, voluntary extras, exemption evidence, reciprocity certificate and applicable local codes. Keep identification numbers in protected storage. Use masked values in logs.
- **PayEvent** holds employer, worker, check ID, period start/end, pay date, service dates, time zone, earning/deduction type, hours, gross, check status, prior event if corrected, currency and allocation IDs. Split work across locations before applying the appropriate jurisdiction rule.
- **TaxDetail** holds event ID, program, rule revision, source, subject wages, exclusions, prior subject wages, remaining limit, taxable wages, excess wages, worker amount, employer amount, unrounded computation, rounding rule, liability account, due bucket and return field. Store one detail per applicable component.
- **OpeningBalance** holds cutoff, imported subject and taxable wages, excess, amounts previously withheld, accrued, deposited and previously filed. Distinguish confirmed zero from missing. Prevent an opening balance and imported checks from covering the same dates.
- **ReturnSnapshot** holds employer, period, edition, original/amendment number, included events, line totals, deposits applied, export fingerprint, submission, acceptance, rejection, payment and settlement references. Preserve every submitted version.

A rate is selected by exactly one active record. If two cover the same date, show both notices and stop approval for that portion. An employer rate change ordinarily changes the multiplier while the annual base continues. Do not reset caps at a branch transfer, job change, rehire, quarter end or software conversion. Route legal-employer changes and successor wage credits to an explicit determination.

### One contribution from paycheck to payment

For one employer, employee, program and year, let P be prior eligible wages, W current eligible wages, B the annual wage limit and r the rate in percent.

1. Remaining = max(0, B − P). Taxable = min(W, remaining). Excess = W − taxable. For an uncapped program use W. A direct contribution ceiling instead limits the remaining dollars of contribution.
2. Employer expense = round(taxable × employer rate / 100). Worker deduction = round(worker taxable × worker rate / 100). Apply the agency rounding point separately. A total premium split between parties must equal both shares combined.
3. Accrue employer tax separately from deductions. Net = cash earnings + cash reimbursements − employee taxes − employee deductions − amounts already received. Exclude noncash benefits from cash paid even when taxable.
4. At quarter end sum employee detail. Compare the agency extension to check-level totals. Two $0.49 bases at 1% each round to zero, but $0.98 × 1% rounds to $0.01. Record a separately approved rounding adjustment if the return requires aggregation.
5. Amount still payable = current assessed liability + applicable prior balance + assessed interest and penalties − applicable credits − settled payments. A negative amount becomes a credit or refund review. Keep tax returns and cash settlement separate.
6. For a void or backdated edit, reconstruct the affected sequence sorted by date and stable event order. Reverse original details and post deltas for affected later checks. A voided $600 at the cap can make $600 of a later check taxable. Flag already-filed periods for amendment. Never discard a posted event.

**Batch test.** Import $8,800 of TX prior covered wages. A $600 check at an illustrative 2.7% produces $200 taxable, $400 excess and $5.40 expense. If the quarterly screen shows $16.20 it lost the opening wages. If employee take-home fell $5.40, it charged employer UI to the worker.

## 2. Delaware, fully worked for the ordinary case

### Liability and rate

For the ordinary commercial test, evaluate the current and preceding calendar years separately. Flag liability if any quarter reaches $1,500 of wages or at least one worker performed services during part of a day in each of 20 distinct weeks in either year. The same person need not work every week. Keep domestic, agricultural, government, nonprofit, successor and voluntary elections separate. Determine effective coverage from registration and review earlier payroll when a threshold is crossed. [Delaware fiscal guide](https://financefiles.delaware.gov/Fiscal_Notebook/2025/2025_Fiscal_Notebook_Section_7.pdf) · [Employer handbook](https://laborfiles.delaware.gov/main/dui/handbook/UI%20Employer%20Handbook.pdf).

[Delaware's 2026 merit table](https://labor.delaware.gov/divisions/unemployment-insurance/employer-services/) lists a $14,500 annual employee base, 1.0% new and new-construction rates, 0.3%–5.4% ordinary range and 6.3% delinquent rate. Aera records 0.4% as the low. Preserve the assessment notice as controlling input. The [department FAQ](https://labor.delaware.gov/divisions/unemployment-insurance/employer-faqs/) explains the separately displayed 0.2% component. Do not add it again if included. At 1% the regular maximum per covered worker is $145. Ten workers each above the cap generate $1,450. One worker earning $145,000 generates $145. A companywide wage pool gives the wrong answer.

### UC-8 and UC-8A

[2026 state form](https://laborfiles.delaware.gov/main/dui/forms/2026_UC8_8A.pdf) · [Reporting deadlines](https://laborfiles.delaware.gov/main/dui/handbook/UI%20Employer%20Handbook.pdf). Start with employee detail. Include identifiers only in the protected filing workflow. Require the wage schedule total to equal UC-8A line 33 and UC-8 line 2. Include continuation sheets once.

| Worker | Prior wages | Current wages | Excess this quarter | Taxable | UI at 1% |
|---|---:|---:|---:|---:|---:|
| A | 14,200 | 800 | 500 | 300 | 3 |
| B | 0 | 1,000 | 0 | 1,000 | 10 |
| C | 14,500 | 500 | 500 | 0 | 0 |
| Total | | 2,300 | 1,000 | 1,300 | 13 |

| UC-8 line | Implementation | Example |
|---|---|---:|
| 1 | Distinct covered workers who worked or received pay for the payroll period including each month's 12th. Three separate counts. | Need pay periods |
| 2 | UC-8A total covered pay | 2,300 |
| 3 | Sum of current excess by worker | 1,000 |
| 4 | 2 − 3 | 1,300 |
| 5 | 4 × assigned decimal rate | 13 |
| 6 | Agency-approved credit only | 3 |
| 7 | 5 − 6 | 10 |
| 8, 9 | Interest and penalty from verified calculation or notice | 0, 0 |
| 10 | 7 + 8 + 9 | 10 |

Use nominal April 30, July 31, October 31 and January 31 deadlines. Confirm holiday, weekend, electronic cutoff and portal rules for the particular year. If registered with no covered wages, support the zero report. The $3 example credit must have its own ledger origin. Apply an existing prepaid credit with debit UI payable $3 and credit UI prepaid $3. Pay the balance with debit UI payable $10 and credit bank $10.

### Delaware Paid Leave

Use the program's qualifying Delaware count and approved plan. [Coverage](https://labor.delaware.gov/delaware-paid-leave/) · [Funding](https://laborfiles.delaware.gov/main/pfl/Employer_and_TPAs_Guide_to_DPL.pdf). Count separately from UI and return headcounts. Confirm work location, exclusions, approved private plans, voluntary enrollment and the applicable employer determination before using this table.

| Ordinary public-plan case | Total rate | On $1,000 eligible wages | Maximum employee share |
|---|---:|---:|---:|
| Under 10 | Check voluntary plan | No automatic deduction | Check plan |
| 10–24, parental only | 0.32% | $3.20 | $1.60 |
| 25 or more, all coverages | 0.80% | $8.00 | $4.00 |

For all coverages the components are parental 0.32%, medical 0.40% and family/qualifying exigency 0.08%. Use applicable in-state FICA wages and program ceiling. A 25-worker employer paying each $1,000 within the base accrues $200 total leave premiums, up to $100 withheld from employees. If all are also below the UI cap at 1%, separately accrue $250 employer UI. The two obligations total $450. With maximum sharing the employer bears $350 and workers bear $100, before income tax and other programs. Use the [LaborFirst reporting guide](https://laborfiles.delaware.gov/main/dlf/Employer_LaborFirst_User_Guide.pdf) for hours and wage reporting. [LaborFirst deadlines](https://labor.delaware.gov/laborfirst/hours-wage-reporting-knowledge-base/) specify reports and payment 30 days after quarter end. Q2 ends June 30, making the nominal leave deadline July 30, distinct from the July 31 UI deadline.

### Delaware income withholding remittance

[2026 lookback](https://revenue.delaware.gov/business-tax-forms/lookback-period/) · [Return frequency and periods](https://revenue.delaware.gov/employers-guide-withholding-regulations-employers-duties/). Use tax reported July 1, 2024 through June 30, 2025. No prior record defaults monthly until reassessment. Missing data in a converted file is not evidence of no history.

| Reported amount | Frequency | Nominal deadline |
|---|---|---|
| ≤ $6,020 | Quarterly | Last day of following month |
| $6,020.01–$33,460 | Monthly | Following month on the 15th |
| ≥ $33,460.01 | Eighth-monthly | Three days excluding weekends and state holidays after each segment |

Segment ends are days 3, 7, 11, 15, 19, 22, 25 and month end. Use current portal identifiers. The legacy [table page](https://revenue.delaware.gov/employers-guide-withholding-tables/) is archived. Aera annualizes, subtracts $6,500 joint or $3,250 otherwise, brackets the balance, subtracts $110 per exemption, floors at zero, divides by periods and adds extra withholding. Keep the $1,000 single weekly one-exemption result of $42.48 as a code regression pending current agency confirmation.

## 3. Mississippi and Texas

### Mississippi employer liability

[MDES requirements](https://www.mdes.ms.gov/employers/unemployment-tax/reporting-and-filing/liability-requirements/) describe three routes. Ask about acquisition and voluntary coverage before applying the employment test. For ordinary businesses use $1,500 in a quarter or a worker in 20 different weeks of the calendar year. Domestic coverage uses $1,000 quarterly. Agriculture uses $20,000 quarterly or at least ten workers in each of 20 distinct weeks. A qualifying 501(c)(3) uses four workers in each of 20 weeks. Government coverage starts with wages. Store whether benefits are reimbursed or contributions are owed. A reimbursing employer still needs wage reporting.

[MDES rates](https://mdes.ms.gov/employer-faqs/) describe 1.0% first year of liability, 1.1% second, 1.2% third and following until eligible for experience rating. Resolve the liability year from the agency. Pay rates can differ once rated. Keep workforce training separate. Example at the $14,000 annual base, ordinary full-year per-worker UI before training is $140, $154 or $168 at those three rates. Never infer the training percentage from the UI rate.

**[UI-2 and UI-3](https://mdes.ms.gov/media/10376/ui_2_3_r_and_instructions.pdf).** Use UI-3 worker SSN, name and total quarter wages in items 1–3. Do not place unmasked identifiers on ordinary preview screens. UI-2 item 4 needs three counts from payroll periods including the 12th. Item 5 sums UI-3 wages. Item 6 sums the excess portion of each employee's current wages. Item 7 = 5 − 6. Item 8 = 7 × employer UI rate. Item 9 = 7 × training rate. Item 10 = 8 + 9. Keep late charges separate from ordinary accruals. The recovered form is historical, so check the active portal revision and any later additional assessments before export.

With prior $13,800 and current $600, lines 5–10 are $600, $400, $200, $2, $0.40, $2.40 at 1% and a fictional 0.2% training rate. The pay run must accrue both components. [Deadline](https://mdes.mississippi.gov/employers/unemployment-tax/reporting-and-filing/quarterly-report-and-tax-due-dates/) is normally the last day of the following month with weekend adjustment. [Bulk filing](https://www.mdes.ms.gov/employers/unemployment-tax/reporting-and-filing/bulk-filing/) requires registration and separate specifications for tax and wage data. Keep the New ICESA and MMREF writers separate.

**[Mississippi income tax](https://www.dor.ms.gov/sites/default/files/business/Computer%20Payroll%20Flowchart%20-%20updated%208-13-25.pdf).** Read signed 89-350 status, exemption dollars and extra withholding. For regular periods, annual wages = current subject pay × frequency. Subtract certificate exemptions and $2,300 single, $3,400 head of family or $4,600 married standard deduction. Ordinary annual tax = 4% × max(0, remainder − $10,000). Divide by periods and add agreed extra. Example single, $1,000 weekly, $6,000 assumed certificate exemptions, no extra. Annual wages $52,000, remainder $43,700, annual tax $1,348 and withholding $25.92. Use the agency's daily conversion for miscellaneous periods. This income withholding belongs to DOR, separate from MDES.

### Texas

Use [TWC wage guidance](https://apps.twc.texas.gov/UBS/benefitsEstimator.do), [computation worksheet](https://apps.twc.texas.gov/UITAXSERV/tiles/common/help/computationWorksheetTaxInterestPenalty.jsp) and [TxUS file layouts](https://www.twc.texas.gov/sites/default/files/ui/docs/txus-wage-report-and-and-payment-file-specifications-twc.pdf). The ordinary UI cap is $9,000 per covered employee annually. Store the complete assigned TWC rate and its components. If a complete rate is supplied, avoid adding component rates again. Texas state wage income withholding is zero for Texas-only work. A worker with obligations in another jurisdiction needs separate review.

- Item 4 is the applicable rate. Item 7 identifies report period. Item 13 sums covered gross wages from employee detail. Item 14 sums taxable wages after each worker's own annual limit. Item 15 = item 14 × item 4 expressed as a fraction. Keep employee listing, credits, penalty and interest separate. Verify the active electronic format independently of paper labels.
- Worker A had $8,900 and earns $1,000. B had $0 and earns $3,000. C had $9,500 and earns $2,000. Item 13 = $6,000. Taxable wages $100 + $3,000 + $0 = $3,100. At an illustrative 2.7%, item 15 = $83.70. Employee UI deduction is zero.
- Check account number as text including leading zeroes. Confirm the active upload layout, reporting agent, quarter and file version. Validate rejected rows before resending. Reconcile portal receipt to the submission and separately match cleared payment. Keep paper-only forms behind the applicable waiver process.

## 4. Other programs the one-rate model misses

Examples below apply to ordinary covered wages, within all relevant caps unless a boundary is given. A $1,000 example is one worker's eligible pay. Resolve coverage, size determination, exclusions, private equivalents and effective dates before selecting any row. Each source link identifies the basis for the row. Treat a missing required program as an unresolved obligation.

| Jurisdiction | Rule and implementation example |
|---|---|
| [Nevada](https://detr.nv.gov/Page/UI_Tax) | Use $43,700 for 2026 and reserve $45,400 for 2027. Prior $43,500 + $2,000 gives $200 taxable in 2026. At a fictional 2%, liability is $4. The existing $45,400 value gives $38. Identify affected prior checks and compare filed returns before adjusting. |
| [Alaska](https://www.labor.alaska.gov/estax/2026-experience-rates.html) | 2026 worker UI 0.50% up to $54,200. Deduct $5 on $1,000, maximum $271 at the annual rate. Accrue employer share separately. |
| [Pennsylvania](https://www.pa.gov/agencies/dli/resources/for-employers-and-educators/how-to-file/uc-tax/employee-withholding) | Worker UC 0.07% on total covered gross. Continue after the ordinary employer $10,000 limit. At $12,000 prior plus $1,000 current, worker deduction $0.70, employer taxable increment zero. Keep local earned income and services taxes separate. |
| [New Jersey](https://nj.gov/labor/ea/employer-services/rate-info/index.shtml) | For ordinary 2026 workers compute UI 0.3825% and workforce 0.0425% on the first $44,800. Worker disability 0.19% and family leave 0.23% use $171,100. At $2,000 below both caps the raw components are $7.65, $0.85, $3.80 and $4.60, total $16.90. Employer disability has a different base. Store employer rates by fiscal effective date. Test July changes without resetting annual wages. |
| [California](https://edd.ca.gov/en/Payroll_Taxes/Rates_and_Withholding) | UI and applicable ETT use $7,000 annual limits. ETT 0.1% when applicable. SDI employee withholding 1.3% without the UI limit. At $6,800 prior plus $1,000, ETT $0.20 and SDI $13. Compute employer UI on $200. Track federal credit reduction separately. |
| [Rhode Island](https://dlt.ri.gov/press-releases/2026-tax-rates-unemployment-insurance-and-temporary-disability-insurance?language=en) | 2026 ordinary UI $30,800, highest group $32,300. Employee TDI 1.1% up to $100,000. At $1,000, $11 TDI within cap. [TX-17](https://dlt.ri.gov/sites/g/files/xkgbur571/files/2026-02/TX-17%202026.pdf) item 1 monthly counts, 2 total wages must tie to 18, 3 taxable employment security wages, 4 assigned rate, 5 calculated tax. Keep job development and TDI lines separate. Check any JDF inclusion before extending. |
| [Connecticut](https://www.ctpaidleave.org/how-ct-paid-leave-works) | Worker paid leave 0.5% of eligible wages, $5 per $1,000, remitted quarterly. Use the program's wage ceiling and exemptions. |
| [DC](https://dcpaidfamilyleave.dc.gov/program-updates/) | Employer paid leave 0.75% on covered wages, $7.50 on $1,000. Use the agency's quarterly calendar. This does not solve DC income withholding. |
| [Massachusetts](https://www.mass.gov/info-details/pfml-registration-contributions-and-payments) | Standard 25+ covered individuals, total 0.88% made of medical 0.70% and family 0.18%. At maximum ordinary worker share, $4.60 worker and $4.20 employer per $1,000. Smaller covered employers generally remit 0.46%. Use eligible covered individuals and verify private-plan approvals. |
| [Maine](https://www1.maine.gov/paidleave/docs/2026/employers/WhatEmployersNeedtoKnowPremiumsandCountingEmployees.pdf) | Look at paid Maine workers in each week of the 12 months before September 30. At least 15 workers in 20 or more weeks gives 1% with up to 0.5% worker share. Smaller employers generally remit 0.5%. Test the 19th vs 20th qualifying week. |
| [Minnesota](https://mn.gov/deed/assets/paid-leave-small-employer-premium-rate-designation-acc_tcm1045-716947.pdf) | Standard 0.88%, approved small rate 0.66%, maximum worker rate 0.44%. On $1,000 at maximum sharing, employer $4.40 standard or $2.20 small. Require the wage and size qualification or the designation before applying the reduction. |
| [Oregon](https://paidleave.oregon.gov/resources/common-questions.html/) | 1% on eligible wages up to $184,500. Employee 60% of premium. Standard 25+ employer 40%. On $1,000, $6 and $4. Check small-employer rules, grants and equivalent plans. |
| [Washington](https://paidleave.wa.gov/employer-%20roles-responsibilities/) | 1.13% on eligible gross excluding tips up to $184,500. Employee share up to 71.43%, standard 50+ employer balance 28.57%. $1,000 → $11.30 total, $8.07 and $3.23. [WA Cares](https://wacaresfund.wa.gov/how-it-works) separately calculates 0.58%, $5.80 per $1,000 for a nonexempt worker. Maintain exemption effective dates. |
| [New York](https://www.wcb.ny.gov/content/main/forms/PFLDocs/pfl-pay-deduction-notice-2026.pdf) | Paid family leave 0.432%, maximum 2026 deduction $411.91. At $410 already deducted and current $1,000, withhold only $1.91. [NYS-45](https://www.tax.ny.gov/pdf/current_forms/wt/nys45i.pdf) line 1 includes remuneration over the limit. Compute line 2 excess per worker. Maintain separate state and local withholding. |

### Completing the other UI returns

Use Aera_UI_53.csv to open each reporting reference. The reporting column can be a handbook, rule, portal or filing guide. A search match for a base is a research lead, not certification of the year, exclusions or formula. The July DOL summary cited in code was unavailable on direct retrieval. The New Mexico and Ohio base columns need additional source confirmation. Do not derive state rules from a bill, vendor newsletter or UI benefits chart.

For every jurisdiction construct one versioned mapping with these fields and acceptance checks.

1. Store calendar quarter, employer account, agent ID, amendment flag and filing channel. Record whether an active account must file with zero wages. Block exports lacking the exact revision.
2. Map each required detail field to its official position or column, data type, decimal scale, blank vs zero convention, padding, validation and original source page. In addition to identity and amounts, support hours, weeks, worksite, occupation, unit and monthly count flags where required. Avoid inventing values from pay frequency.
3. Compute covered gross, current excess, current taxable, contribution by segment, separate special funds, worker amounts, credits, payments and gross-to-net difference. Round only where the jurisdiction instructs. Avoid a generic form line number across states.
4. Require worker detail totals to equal account totals and reconcile to the liability ledger. If integrated withholding and unemployment use the same upload, preserve their separate accounting and settlement identities.
5. Reject ambiguous rate periods, stale base, missed successor history and pasting a combined rate into an additional assessment field. Test a zero report, midyear conversion, crossing cap, two jobs for one worker, negative correction, check reversal, amended quarter and rejected upload. The CSV test uses prior B−200, pay $600 and a **fictional** 2% across all rows to isolate cap arithmetic.

## 5. Income withholding changes

**[New Mexico FYI-104](https://klvg4oyd4j.execute-api.us-west-2.amazonaws.com/prod/PublicFiles/34821a9573ca43e7b06dfad20f5183fd/99f34f8c-568d-42ab-8569-659e31586239/FYI-104%202026.pdf).** The PDF metadata is stale. Check the cover for January 1, 2026. The Python companion includes the first four frequency tables and all three statuses. Select 1 weekly, 2 biweekly, 3 semimonthly, 4 monthly. Select a single, b married, c head of household according to the withholding election. Resolve the table before calculation. A row applies for wages strictly above the lower bound and at or below the upper bound. Zero upper bound marks the final open interval. Compute fixed dollars + (wages − lower bound) × percent / 100. Add extra withholding. Married weekly $1,000 uses $12.77 + ($1,000 − $790) × 4.3% = $21.80. Add $20 to reach $41.80. Test every limit at minus one cent, exact and plus one cent. Review remaining frequencies against the PDF before enabling them. Separate wage withholding return TRD-41414 from quarterly TRD-41431 reporting, normally due on the 25th of the following month.

**[Massachusetts Circular M](https://www.mass.gov/doc/massachusetts-circular-m-income-tax-withholding-tables-at-50-effective-january-1-2026/download), pages 12–13.** Read M-4, the current eligible retirement/FICA deductions, amount already deducted toward the annual $2,000 limit, filing situation, payroll frequency and any extra. Avoid counting salary deferrals as a substitute for the listed deductions. Deduct min(current qualifying amount, max(0, 2000 − prior used)). For regular pay use the following table. The low-pay exception applies when exemptions ≥ 1 and pay is strictly below the cutoff. The greater-than-one formula uses the full number n.

| Frequency | Cutoff | One | More than one | Head credit | Blind credit |
|---|---:|---:|---:|---:|---:|
| Weekly | 154 | 85 | 19n + 66 | 2.31 | 2.12 |
| Biweekly | 308 | 169 | 38n + 131 | 4.62 | 4.23 |
| Semimonthly | 333 | 183 | 42n + 141 | 5.00 | 4.58 |
| Monthly | 667 | 367 | 83n + 284 | 10.00 | 9.17 |

Annualize the nonnegative residual after deductions and exemption factor using the actual period count, including a 27-pay biweekly year when applicable. Annual tax = 5% × annual residual + 4% × max(0, residual − 1,107,750). Divide by periods. Apply eligible credits and floor at zero. Handle voluntary additions per certificate. With weekly $1,000, one exemption, $1,990 prior used and $76.50 eligible, subtract $10 and $85. Withholding $45.25. Separate supplemental wages from ordinary pay and use the guide's cumulative threshold method. Do not apply a flat 9% to a bonus crossing the boundary.

**[Indiana notice](https://www.in.gov/dA/92797e5a5f/dn01.pdf).** Add a separate first-time dependent count. Use Table A for personal, B separately for WH-4 lines 6 and 7, C for adopted. Weekly counts 5, 3, 1, 2 produce deductions $96.15, $86.54, $28.85, $115.38. On $800.30, taxable $473.38. State at 2.95% rounds to $13.96, example county at 1% to $4.73. Grouping the B entries produces $18.70 instead of $18.69. Store work and residence county as required at the applicable determination date. Use the correct county schedule by period.

**[Utah prior edition](https://files.tax.utah.gov/tax/forms/pubs/pub-14.pdf) and [revised edition](https://tax.utah.gov/forms-pubs/pub-14/).** Retain distinct dated schedules. Aera refuses earlier 2026 dates. The earlier schedule uses 4.5%. The June 2026 revision uses 4.45%. Store the effective-period test specified in each edition, including period start where required. Revised weekly single $400 → gross tax $18, allowance $9, phaseout round(($400 − $180) × 1.3%) = $3, remaining allowance $6, withheld $12. Each frequency has its own factors.

**Other open cases.** [NC bulletin](https://www.ncdor.gov/documents/bulletins/2025-personal-taxes-bulletin/open) confirms 4.09% withholding. Test $450 weekly single with two allowances against the $4 example in the prior research. Keep GA before May 11 on hold until the payroll-specific transition guidance is archived. An annual rate alone does not establish the earlier withholding schedule. [DC OTR](https://otr.cfo.dc.gov/page/withholding-tax-forms) needs authoritative 2026 wage guidance including D-4, D-4A, nonresident and allowance handling. Never substitute the annual individual return brackets. For CA, NJ and PA, preserve the current employer HSA refusal until state treatment of employee salary reductions, employer contributions and each wage base is separately verified. For locality coverage, require effective-dated residence and work geocodes, reciprocity evidence, assigned collector and credit method. A ZIP code alone is insufficient.

## 6. Federal payroll and journal implementation

[Publication 15](https://www.irs.gov/publications/p15) · [Publication 15-T](https://www.irs.gov/pub/irs-prior/p15t--2026.pdf) · [FICA](https://www.irs.gov/taxtopics/tc751) · [Benefits](https://www.irs.gov/publications/p15b) · [Retirement notices](https://www.irs.gov/irb/2025-49_IRB).

1. Classify regular hours, premiums, cash tips already received, employer-distributed tips, compulsory service charges, bonuses, reimbursements, imputed income and third-party sick pay separately. For a simple covered worker at $20 with 40 regular hours and 5 qualifying time-and-a-half hours, gross = $950. The qualifying overtime premium is $50, not the $150 gross overtime. Require the actual statutory regular rate and qualification for blended rates, bonuses and state-only overtime.
2. For the modern W-4 automated percentage method, annualize eligible wages by payroll frequency, add Step 4(a), subtract Step 4(b) and the applicable Worksheet 1A adjustment when Step 2 is unchecked. Floor at zero. Choose the correct year, status and Step 2 schedule. At the selected bracket compute fixed amount + excess × rate. Divide by frequency, subtract Step 3 / frequency, floor at zero and add Step 4(c) once. Retain pre-2020 certificate handling separately. Do not silently create a signed certificate. Distinguish missing certificate defaults, exempt claims and unsupported cases.
3. For eligible traditional 401(k) salary deferral reduce federal income wages, retain ordinary SS/Medicare wages. Roth salary deferral normally leaves all three. Qualified cafeteria deductions require an explicit taxability matrix. Example $2,000 gross, $100 qualifying medical cafeteria deduction, $150 traditional deferral and $50 Roth yields federal income wages $1,750 and ordinary FICA wages $1,900. Net before taxes $1,700. Employer match increases benefits expense, leaving take-home unchanged.
4. Standard 2026 elective deferral limit for ordinary 401(k)/403(b) plans is $24,500. Where permitted, catch-up generally $8,000 age 50+, with $11,250 in place of that amount for ages 60–63. Check preceding-year sponsor wages over $150,000 for the 2026 Roth catch-up requirement and plan exceptions. Keep SIMPLE, specialized 403(b) and other plans separate. Track outside contributions when applicable. Stop before excess, show the remaining limit and obtain the applicable election.
5. For eligible full-year HSAs use $4,400 self-only or $8,750 family plus eligible $1,000 catch-up. Aggregate employer funding, payroll funding and declared outside amounts once. Handle partial-year eligibility and Medicare enrollment separately. A worker with $4,250 already used and proposed $200 has $150 remaining before any eligible catch-up. Preserve the difference for review.
6. Employee and employer Social Security each equal 6.2% of the eligible increment up to $184,500. Employee and employer Medicare each equal 1.45% without that ceiling. Employee-only Additional Medicare = 0.9% × (max(0, prior + current − 200000) − max(0, prior − 200000)). At $199,800 Medicare wages before a $1,000 check, additional withholding $7.20. The employer does not match this amount.
7. Standard FUTA gross rate 6% on the first $7,000 of eligible wages. With full timely credit the ordinary net is 0.6%. Maintain separate FUTA YTD. Handle late, excluded and credit-reduction cases in section 7. This tax never reduces employee net.

### Journal and settlement test

Assume $1,000 gross wages, $80 federal and $30 state income withholding as test inputs, no benefits, full bases available, ordinary 1% employer UI and full FUTA credit. No additional programs in this fixture.

| Account | Debit | Credit |
|---|---:|---:|
| Wages | 1,000.00 | |
| Employer payroll taxes | 92.50 | |
| Net payroll clearing | | 813.50 |
| Federal income payable | | 80.00 |
| State income payable | | 30.00 |
| SS payable, both shares | | 124.00 |
| Medicare payable, both shares | | 29.00 |
| FUTA payable | | 6.00 |
| State UI payable | | 10.00 |
| Total | 1,092.50 | 1,092.50 |

The federal 941 bucket is $233. The state income agency gets $30, the UI agency $10 and FUTA accrues $6 on its own schedule. When net pay clears, debit clearing and credit bank $813.50. For a payroll check already posted directly to bank, match the statement line instead. A tax deposit debits the relevant payable and credits bank, with no repeat expense. If the ACH fails, retain the worker liability and reverse the settlement as appropriate. Handle extra agency fees as separate expenses.

### Deposit scheduler

For ordinary 941 employers use the four-quarter lookback July 2024–June 2025 for 2026. Up to $50,000 is generally monthly, above that semiweekly. Treat prior 944 reporters, new employers and small balance exceptions according to Publication 15. Monthly deposits normally fall on the next month's 15th. Wednesday–Friday semiweekly paydays deposit the following Wednesday. Saturday–Tuesday paydays deposit the following Friday. Apply the three-business-day holiday rule. At $100,000 accumulated within the applicable deposit period trigger next-business-day payment and evaluate the schedule change for the rest of this year and following year. Split deposit periods crossing return quarters where required. Use liability dates, not debit posting dates.

For FUTA carry forward an undeposited balance of $500 or less. Once above $500 deposit by the last day of the following month after the quarter. Apply the fourth-quarter payment option and credit reduction at year end. Example $420 Q1 plus $100 Q2 makes $520 due in the Q2 deposit cycle. [940 instructions](https://www.irs.gov/instructions/i940).

## 7. Federal forms and electronic submission

### [941](https://www.irs.gov/pub/irs-pdf/f941.pdf) and [instructions](https://www.irs.gov/instructions/i941)

| Field | Data and calculation |
|---|---|
| 1 | Count employees under the form rules for the pay period including March, June, September or December 12. Handle excluded categories. A third-month paycheck alone is insufficient. |
| 2, 3 | Federal income wages including reportable tips and compensation, then actual federal tax withheld. Exclude state withholding. |
| 4 | Apply the form's exemption indicator only when its conditions are met. |
| 5a, 5b | SS taxable wages and tips respectively. Share one per-worker cap. Multiply each column 1 by 0.124 for column 2. Avoid double counting tips. |
| 5c, 5d | Medicare wages/tips × 0.029, then additional Medicare wages × 0.009. |
| 5e, 5f | Sum the four tax columns. Add applicable IRS notice-based unreported tip tax separately. |
| 6 | 3 + 5e + 5f. |
| 7, 8, 9 | Signed documented adjustments for fractions of cents, sick pay and tips/group-term life. Reject a balancing plug. |
| 10–12 | 10 = 6 + 7 + 8 + 9. Line 11 is eligible payroll research credit from the applicable Form 8974 calculation. 12 = 10 − 11. |
| 13–15 | Reconcile deposits and applied overpayments. 14 = max(12 − 13, 0). 15a = max(13 − 12, 0). Record refund or application election and required instructions. |
| 16 and Schedule B | Use liability, not deposit dates. Reconcile to line 12. Use the proper monthly schedule, eligible exception or Schedule B. |

For the $1,000 journal with no tips or other adjustments, line 5e $153, line 6 $233, line 12 $233. With $200 deposited, line 14 $33. With $250 deposited, line 15a $17. A correction must retain the original and generate a [941-X](https://www.irs.gov/instructions/i941x) review for its original quarter.

### [944](https://www.irs.gov/instructions/i944) and [940](https://www.irs.gov/pub/irs-prior/f940--2026.pdf)

- Use 944 only for an employer authorized for annual reporting. Prevent concurrent ordinary 941 and 944 filings. 944 lines 1 and 2 are income wages and withholding. Lines 4a–4d parallel 941 lines 5a–5d. 4e sums their tax amounts. 5 = 2 + 4e. 6 contains documented signed adjustments. 7 = 5 + 6. 8 is the allowed credit. 9 = 7 − 8. Compare deposits on 10 to 9 for balance 11 or overpayment 12a. Maintain the annual liability schedule.
- 940 identify all applicable UI states and Schedule A needs. Line 3 total employee payments, 4 exempt by documented type, 5 excess over each worker's FUTA base after exclusions, 6 = 4 + 5, 7 = 3 − 6 and 8 = 7 × 0.006. Treat exemptions by earning code rather than subtracting all pre-tax payroll deductions.
- All FUTA-taxable wages excluded from state UI requires the line 9 test at 5.4% of line 7. Partial state exclusion or late payment uses the official line 10 worksheet. Do not assume maximum credit. For an unimplemented exception, show the exact missing facts and stop finalization. Line 11 uses Schedule A. [2026 instructions](https://www.irs.gov/pub/irs-prior/i940--2026.pdf) identify California at 1.5%. With $7,000 fully subject to both and full otherwise allowable credit, $42 normal + $105 adjustment = $147. Aera already has the CA constant. Verify its posting to year-end liability without duplicating it.
- Line 12 = 8 + 9 + 10 + 11 where applicable. Compare 13 deposits to 12, produce 14 or 15a, reconcile quarterly liability detail and assign the annual credit reduction to Q4. Preserve supporting state payment dates and amounts.

### W-2, W-3, W-4, W-9 and contractor reporting

[2026 W-2/W-3 instructions](https://www.irs.gov/instructions/iw2w3). Federal boxes 1/2 are income wages and withholding, 3/4 taxable SS wages excluding SS tips and employee SS withheld, 5/6 Medicare wages and employee Medicare including additional tax, 7 SS tips, 8 applicable allocated tips. Check 3 + 7 against the employee limit. Record dependent care and other applicable fields separately. Code 12 by plan, including D for traditional 401(k), AA for Roth 401(k), E for 403(b), BB for Roth 403(b), W for reportable HSA contributions. Include TP for cash tips reported to the employer and TT for qualified overtime. Preserve Treasury tipped occupation codes in 14b. Do not subtract TP or TT from gross just because an individual deduction may be available.

Use 13 for applicable checkboxes and 15–17 per state with account ID, wages and withholding. Use 18–20 for locality. State rows can overlap where two states tax the same wages. Do not force their sum to equal federal box 1. W-3 aggregates the appropriate W-2 fields and counts, with an exception report against all 941s or the 944. Multi-state worker example, $10,000 TX then $5,000 MS. Never label all $15,000 as MS solely because that is the final address. Apply actual reportability rules.

Save W-4, state certificates and vendor W-9 revisions with signature date and original protected file. Changes affect future calculations under their effective rules. A W-9 classification alone cannot determine every payment category. Store legal name, disregarded-entity owner where applicable, TIN type, certification, entity classification, exemption flags, payment method and annual adjustments. Do not expose full TINs in routine reports.

[2026 1099-NEC](https://www.irs.gov/pub/irs-prior/f1099nec--2026.pdf) · [Instructions](https://www.irs.gov/instructions/i1099mec) · [Reporting thresholds](https://www.irs.gov/businesses/small-businesses-self-employed/am-i-required-to-file-a-form-1099-or-other-information-return) · [Backup withholding](https://www.irs.gov/businesses/small-businesses-self-employed/backup-withholding) · [1096](https://www.irs.gov/pub/irs-prior/f1096--2026.pdf).

1. Aggregate qualifying business-service payments by payer and tax recipient, using actual payment date. Apply corporate exceptions and special categories including attorneys. Separate card and qualifying third-party network payments to avoid duplicating 1099-K amounts. Keep reimbursement, rent, goods and services classifications. Route other reportable categories to their proper return.
2. Ordinary 2026 NEC threshold $2,000. Test $1,999.99, $2,000 and $2,000.01. Backup withholding can require filing below threshold. When the applicable backup conditions apply, calculate 24%, remit through the nonpayroll process and reconcile Form 945 separately. Example $1,000 gross service fee subject to backup gives $760 payable to vendor and $240 payable to IRS.
3. Replace the amount-only PDF interface with a typed record. Box 1a total reportable compensation, 1b reportable cash tips included in 1a, 1c applicable occupation codes, 1d qualifying overtime included in 1a. Avoid duplicate totals and review classification if a purported contractor receives statutory overtime. Box 2 direct-sales indicator where applicable, 3 excess golden parachute amount, 4 federal withheld and 5–7 state detail. Do not classify a payment as a tip or statutory premium solely from its memo.
4. For paper 1096 group each return type separately. Box 3 counts returns, 4 totals federal withheld and 5 for NEC uses boxes 1a and 3. Preserve original and corrected batches separately. Respect scannable-paper restrictions. A downloaded recipient copy is not a filing copy.

### Electronic submission

| Stream | Implementation and release evidence |
|---|---|
| [SSA EFW2](https://www.ssa.gov/employer/efw/26efw2.pdf) | Generate records in the published order, including submitter, employer, employee, required supplemental/state records, totals and final. Validate exact positions, lengths, money encoding and counts. Run [AccuWage](https://www.ssa.gov/employer/accuwage/index.html). Implement EFW2C separately. |
| [IRIS](https://www.irs.gov/e-file-providers/iris-schemas-and-business-rules) | Obtain the appropriate tax-year schemas, credentials and [test scenarios](https://www.irs.gov/e-file-providers/iris-assurance-testing-system-ats). Track submission, record IDs, accepted records and rejects. Retain correction references. |
| [Employment MeF](https://www.irs.gov/e-file-providers/tax-year-2026-94x-mef-ats-information) | Map supported return lines to the precise tax-period schema and business rules. Require transmitter and signature authorization. Test accepted, rejected, corrected and duplicate scenarios before production. |
| State portals | Use exact accepted file format, account and reporting year. Provide local validation plus manual export where direct transmission is unavailable. Keep submission status unknown after a timeout until reconciled. |

A generated PDF, validated file, transmitted return, agency acceptance and cleared tax payment are five distinct events. A reminder can create a draft. It must never imply that an agency received money.

## 8. Customer, vendor, inventory and bank workflows

These are engineering acceptance cases. Reuse functioning paths before adding screens. Each posting below must create balanced splits through the existing GnuCash-backed service. Keep a business document linked to the native transaction GUID and stable split IDs. Never maintain a separate balance used only for dashboard totals.

### One company test from purchase through refund

Use USD, accrual, no sales tax for the first test, no beginning stock. Use a separate fixture for mixed costs.

| Action | Debit | Credit | Required result |
|---|---|---|---|
| Order ten units at $6 | None | None | Open commitment $60 |
| Receive and bill together | Inventory 60 | AP 60 | 10 units, one payable |
| Invoice four at $10 | AR 40 and COGS 24 | Sales 40 and inventory 24 | 6 units worth 36 |
| Receive $15 | Bank or undeposited funds 15 | AR 15 | Invoice open 25 |
| Customer returns one resalable item | Returns 10 and inventory 6 | AR 10 and COGS 6 | 7 units worth 42, AR 15, net sales 30, net COGS 18 |
| Pay vendor $20 | AP 20 | Bank 20 | AP 40 |
| Collect final $15 | Bank 15 | AR 15 | AR zero |

With receipts deposited, bank rises $10. Assets $52 = AP $40 + earnings $12. If received before billing, debit inventory and credit received-not-billed, then clear that accrual to AP upon billing. Do not receive stock again. A vendor return removes the linked quantity at its applicable valuation and reduces AP or creates a vendor credit. Require document linkage and a separate treatment of cost differences for consumed units.

**The missing linked credit flow.** Load the original document inside the posting transaction. Compute remaining quantity per line as posted minus previous unvoided returns. Lock or version-check the document and item. Allocate original net price, discounts, tax and original cost layer proportionally, assigning residual cents on the final return. Preserve source dimensions. If the original invoice is paid, create customer credit or a refund payable. A cash refund later debits that liability and credits bank. A price allowance has no quantity movement. Damaged stock goes to review and an explicit write-down. Refuse a second return exceeding the original quantity. Reject a movement-only void of a document line.

Use one operation ID for ledger, inventory movement and document application. If the storage layers cannot share an atomic transaction, persist a recoverable intent before the native write. On reopening, locate the GUID or operation ID, complete missing records once, or quarantine the inconsistent action for review. Test a crash before posting, after native posting, after movement creation and before saving the response. Two retries must leave one posting.

**Document lifecycle.** Estimate → acceptance → invoice and purchase order → partial receipt → partial bill must preserve quantities still open, original reference, taxes, attachments and project. Mark a document closed only when fulfillment and settlement rules allow. Prevent automatic allocation to another customer's invoice. Overpayment $125 against $100 produces $25 unapplied credit. Aging as of an earlier date excludes later applications. Recurring scheduling uses template ID plus due occurrence as a unique key. A retry must not issue another bill.

### Sales and use tax

Store legal entity, registration, situs facts, transaction date, taxability code, exemption certificate and expiry, applicable rate version, local components, discount/freight treatment, rounding unit, return period and liability account. Determine the taxable portion before multiplying. Suppress tax only for documented reasons. Distinguish seller-collected tax, marketplace collection and purchaser use-tax accrual.

- [Texas sourcing](https://comptroller.texas.gov/taxes/sales/faq/local.php). Apply 6.25% state and properly sourced local components up to a combined 2% local rate. Determine sales vs use tax and location under the applicable rule. With a verified 2% local rate, $200 taxable after a $20 eligible discount gives $180 × 8.25% = $14.85, state $11.25 and local $3.60. Invoice total $194.85. Debit AR $194.85, credit sales $180 and tax payable $14.85. A half return must allocate the original odd cent so both halves sum to $14.85. Check [due dates](https://comptroller.texas.gov/taxes/file-pay/due-dates.php).
- [Mississippi categories](https://www.dor.ms.gov/business/sales-use-tax/sales-tax-rates). For the standard example $100 ordinary taxable retail at 7% and $40 qualifying groceries at 5% gives $9 state tax before any special levies. Check prepared-food classification, industry and locality. [Reporting](https://www.dor.ms.gov/business/sales-use-tax/reporting-requirements) generally uses the 20th after the reporting period. Do not apply the grocery rate to an entire mixed receipt.
- Return worksheet totals by jurisdiction should show gross, exemptions by reason, taxable sales, tax collected, tax due, approved discounts or credits, marketplace amounts and use tax. Show differences to the ledger before filing. A payment debits payable and credits bank. Preserve prior returns when an invoice is later changed.

### Bank feeds, statements and reconciliation

1. Keep immutable original file hash, account, provider transaction ID, page, source coordinates, original text, date, amount and currency. Store review edits separately with before/after, user, time and reason. Reject in-place edits of matched or posted lines. Correct posted errors through an explicit unmatch or reversal.
2. Parse signed amounts and debit/credit conventions per account. Check opening + signed activity = closing. For OCR preserve the page preview and highlight the amount. Flag unreadable signs, similar digits, missing pages and inconsistent balances. A $1,000 opening, $400 deposits and $175 payments must end at $1,225. If OCR reads $775, show the $600 difference before posting.
3. Prefer provider IDs scoped by account. A date/amount/payee fingerprint is a candidate only. Two identical purchases can be legitimate. Preserve pending-to-final changes, split matches, transfers and one-to-many deposits. Match $97 deposited to $100 customer receipts less $3 merchant fees by debiting bank $97 and fees $3 and crediting undeposited funds $100. Sales remain unchanged.
4. [SimpleFIN](https://www.simplefin.org/protocol.html). Keep credentials per company in an OS credential store, restrict connect/read/revoke in the service layer and redact URLs. Advance per-account sync position only after saved results. Keep partial provider errors visible. Reimport the same interval twice, revoke access, reconnect and prove no duplicate posting. Do not send real credentials in logs or fixtures.
5. Reconcile bank assets using signed bank movements. Cleared ending = previous reconciled ending + selected signed activity. Difference = statement ending − cleared ending. Prior $1,000, cleared deposits $450 and cleared checks $170 give $1,280. At statement $1,250 the difference is −$30. Selecting a missing $30 payment reaches zero. Save the exact split set, statement, ending date, user and report. If a prior statement changes, flag affected later periods. Do not create an unexplained balancing entry.
6. A direct-deposit file is an instruction. Validate bank-configured company ID, origin, destination, effective banking day, routing check digits, credit totals, optional offsets, controls and file padding. The existing PPD generator needs bank-specific acceptance. A rejected file stays unpaid. Reissues reference the original trace. Keep checks, ACH and positive-pay exports separate. Reserve check numbers transactionally, log reprints and test an alignment sheet on actual stock.

## 9. Loans, assets, reporting and ledger integrity

**Loans.** Store contractual opening principal, accrued interest, day-count convention, compounding and payment timing, rate changes, escrow, late charges, order of application and balloon terms. Use the agreement. Example monthly nominal 6% on $12,000 over one regular month gives $60 interest. From $550 paid including $10 fee, principal is $480. Debit interest $60, fees $10 and loan liability $480. Credit bank $550. Ending principal $11,520. For simple actual/365 at 30 days, $12,000 × 0.06 × 30 / 365 = $59.18, so principal differs. Show the selected formula and compare against lender statement. Retain high precision until currency posting. Stop overpayments, support principal-only and settlement quotes, and preserve approval identity. Optional two-person approval should enforce distinct users only when selected.

**Leases and property.** Preserve classification inputs, term, renewal assumptions, payment schedule, discount rate, incentives, commencement and subsequent modifications. Show the present value of each cash flow with timing. For an ordinary end-of-period example with two $1,100 annual payments at 10%, opening liability $1,909.09, first interest $190.91, principal $909.09, closing $1,000. Do not assume liability reduction equals book expense. Tie each schedule to its ledger accounts. A modification creates a dated schedule revision without altering historical posted payments. Review classification and accounting policy before generating entries.

**Depreciation.** Keep book and tax schedules keyed by asset and year. Cost $12,000, residual $2,000, five-year straight-line book life gives $2,000 annually before partial-period conventions. After two full years carrying amount is $8,000. A $9,000 sale gives $1,000 book gain. Debit cash $9,000 and accumulated depreciation $4,000, credit asset $12,000 and gain $1,000. Tax method, recovery period, convention, elections, prior allowances, business-use changes and disposal must come from the applicable year rules. Never paste a tax deduction into the book ledger automatically. Export cost, prior/current book and tax amounts, IDs and reconciliation differences to Taxora.

**Reports.** Store report definition, columns, dimensions, basis, as-of timezone, date intervals, currency, filters, comparison periods, rounding and footnotes. Filter at split level. Joining two tags must not duplicate a split. For an ordinary $1,000 service invoice December 20 with $300 received December 28 and $700 January 8, accrual sales are $1,000 in December. A simple receipts-basis report shows $300 then $700. At December end AR is $700 on accrual. Trace partial applications, credits, prepayments, sales tax and write-offs separately. Do not derive cash basis solely by filtering paid invoices. Preserve the original accrual ledger.

- Balance sheet must balance before rounding. Opening retained earnings plus current earnings and authorized equity activity must explain ending equity. AR/AP aging ties to control accounts. Inventory valuation ties to ledger. Cash flow explains change in cash. Report drill-down should return exact saved split IDs, not a new broader search. Unassigned dimensions get a visible bucket.
- Customer, vendor, class, job, fund, project and location reports should allow current/prior periods, year-by-year columns, subtotals, zero suppression, saved layouts and consistent PDF/CSV output. Test 12 months crossing a fiscal year, a leap day, negative prior balance and zero denominator. Show undefined change percentage on a zero denominator.
- Close according to entity and account mapping. Do not automatically transfer all partner or owner contributions and distributions to corporate retained earnings. Preserve partner capital separately. Save a closing preview, balanced entry or report-only close policy, lock date and authorized reopening record. Verify no double closing when GnuCash already carries income into equity.
- Taxora exchange should version entity, fiscal year, account ID, book basis, dimensions, mapping and source transaction. Import into a review copy. Reject changed entity/year or stale versions. Rerunning an unchanged export should produce zero additional adjustments. Test a genuine Taxora response before declaring interoperability.
- For currencies record original amount, functional amount, quote direction, rate source/date and realized/unrealized difference. Keep unsupported browser XML files read-only or refuse them before writing. Test native save/reopen on disposable copies, comparing GUIDs, commodities, splits, balances and attachments.

## 10. Product completion gates

| Area | Required implementation and evidence |
|---|---|
| Windows | Run .github/workflows/windows-native-gate.yml with the matching 5.17 GnuCash artifact and AERA_RUN_NATIVE=1. The prior engine run ID is 50820961354, expiry January 20, 2027. Replace the fixed dependency with a verified build input. Require the native tests to run. Package OCR dependencies and install on a clean machine. Open, post, reconcile, print, back up, restore, upgrade and uninstall with a disposable company. |
| Desktop workflow | Make search, save, next row, split, attach, history and undo discoverable. Preserve tab order, window geometry, grid widths and filters. Flag unsaved edits on navigation. Test keyboard-only, 125–200% display scaling, high contrast and screen-reader names. Prevent double posting from fast Enter or two windows. |
| Browser | Test signed-out access, owner setup, role changes, dirty switching, invalid upload, same-name collisions, recovery after forced close, download and reopening. Treat IndexedDB as recovery. Confirm unsupported native constructs survive untouched. |
| Web/Android | Route through the same accounting methods as desktop. Retry writes with operation IDs, reject stale versions, isolate companies and scope cached pages by signed-in identity. Queue only supported offline operations. Test reconnect, conflicting edits, sign-out cache cleanup, background/rotation, keyboard, phone/tablet layouts, back navigation and file handling on a real device. |
| Security and backup | Check permission at the service action for posting, reconciliation, rates, credentials, user management, backups and exports. Keep owner-selected encryption and disclose coverage of temporary files, backups and exports. Protect TINs independently. Save a complete versioned snapshot to a chosen folder, verify reopening, then rotate. Restore to a new name first. Test wrong password, full disk, interrupted write and missing attachment. Obtain outside review separately. |
| Optional AI | Keep normal accounting operable with AI off. Require explicit company scope and preview any data leaving the machine. Allow structured suggestions only. Validate accounts, dates, permissions, balanced totals and duplicate checks through the normal posting path. Test unavailable model, malformed output, cancellation and instructions hidden inside an imported document. |
| Release | Check resolved Python, native and Android dependencies and licenses. Sign Windows and Android using protected release identities. Verify signatures, manifests, versions and checksums. Preserve logs and rollback installer. Debug APK and Pages success are insufficient evidence for Windows. |

### Suggested work order

1. Freeze sample inputs and expected balances. Run the native ledger test immediately. In parallel prepare effective-dated rules, wage allocations and opening balances without changing posted records.
2. Implement NV and IN corrections, accrued liability detail, TX/MS reconciliation and Delaware. Feed the exact same details to pay stubs, GL, deposits, forms and amendments. Add NM and MA. Preserve explicit refusals elsewhere.
3. Implement linked stock returns and the bank reconciliation fixture. Run report and Taxora comparisons on the same company. Resolve any difference at the originating split.
4. Add the remaining state mappings by verified form revision. Complete the owner-specific bank and filing tests in authorized environments. Finish real-device, restoration and independent review before signed distribution.

### Open evidence and limits

This is an implementation specification with selected calculation code. The 53-row register is not 53 completed filing adapters. Exact liability tests, private plans, local rates, industry exceptions, forms and rules for every jurisdiction still require review. In particular, verify DC income withholding, archived DE withholding, early GA dates, Ohio and New Mexico UI bases, employer HSA exceptions, remaining paid-leave and disability programs, zero-report rules and special federal adjustments. The full 2027 rule set belongs in separate dated records. Never roll 2026 forward automatically.

The review used source files and public references, not live payroll, employer notices or a complete installed application. The reference tests exercise arithmetic and error handling. They cannot establish legality for a specific employer, acceptance by an agency or bank, or end-to-end production readiness.

