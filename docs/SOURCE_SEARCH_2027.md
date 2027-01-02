# 2027 payroll sources: what was searched and what is missing

Searched 2027-01-01. Tier 1 is the state's own page, tier 2 another government source, tier 3 anyone else. A figure
found only at tier 3 is not in the code. For every state below, Aera refuses 2027 withholding unless the employee's
"Use 2026 state rules" is yes, and asks the employer for the wage base on the state's notice.

## Income tax withholding not available
Searches: each agency's site for its 2027 table, guide or formula (tier 1); the USDA National Finance Center bulletins
and state law sites (tier 2); the EY list of 2027 withholding rates as of December 17, 2026, which says which states
still had an update pending (tier 3,
https://taxnews.ey.com/news/2026-2741-2027-state-supplemental-flat-tax-and-highest-income-tax-withholding-rates-preliminary-as-of-december-17-2026).

| State | What was found | What would unblock it |
|---|---|---|
| AL | Booklet of January 2026 only; EY: update pending | The 2027 booklet |
| AR | 2027 tables and instructions (top rate 3.7%), https://www.dfa.arkansas.gov/wp-content/uploads/WithholdingTaxTables_forEmployers2027.pdf. They send higher wages to a formula that was not found | The 2027 formula (the 2026 one is `whformula_2026.pdf`) |
| GA | Guide of September 2026 only; EY: update pending, yearly cuts under HB 463 | The 2027 employer's guide |
| HI | Tables for years after 2025; EY: pending, new top bracket in 2027 | Booklet A for 2027 |
| LA | R-1306 (1/26), no end date, but EY: pending | R-1306 for 2027 |
| MD | 2026 guide only; EY: pending | The 2027 guide |
| ME | The 2027 tables exist at https://www.maine.gov/revenue/sites/maine.gov.revenue/files/inline-files/27_wh_tab_instr.pdf but could not be opened from here (two tries) | A copy of that PDF |
| ND | 2026 booklet only; EY: pending | The 2027 booklet |
| NM | EY says revised for 2027; the state page that opened has no tables and no FYI-104 for 2027 was found | FYI-104 for 2027 |

Searched again later on 2027-01-01 (state sites for AR, GA, MD, ME, ND, NM and VT, then general searches for all ten).
Nothing could be added:
- AR: the formula files that open are for 2026 (`Withholding-Tax-Formula.pdf`) and October 2022 (`whformula.pdf`).
- GA, MD, ND and NM: no 2027 document in the search results of the state's own site.
- ME and VT: the state pages still could not be opened from here. A vendor page quotes Maine's 2027 brackets
  (https://www.halfpricesoft.com/2027/taxrate-maine-2027/). They are UNVERIFIED and are not in the code.
- AL, HI and LA: nothing from the state in the general searches.

Vermont was added on 2027-01-02 from its "Percentage Method Withholding Tables (for wages paid in 2027)",
https://tax.vermont.gov/sites/tax/files/documents/TaxTables-2027.pdf. Maine's 2027 tables still could not be opened.

## Unemployment wage bases left to the employer's notice
| State | What was found |
|---|---|
| CO | Agency page could not be opened; $32,100 quoted elsewhere |
| KS | Agency page shows 2026; $15,700 quoted elsewhere |
| RI | Two bases, $32,000 and $33,500 for highest-rate employers, so the notice decides (https://dlt.ri.gov/press-releases/2027-tax-rates-unemployment-insurance-and-temporary-disability-insurance) |
| UT | Agency page shows 2026; $52,700 quoted elsewhere |
| VT | Agency release could not be opened; $16,100 quoted elsewhere |

The quoted figures come from https://github.com/TheAxiomFoundation/rulespec-us/issues/3972 and
https://github.com/PolicyEngine/policyengine-us/issues/11995. They are UNVERIFIED and are not in the code. States in
neither list were not searched one by one.

## Official documents that disagree with themselves
- **Mississippi.** House Bill 1 of 2025, the department's general information page and its payroll flowchart of
  November 17, 2026 say 3.75% for 2027. The monthly table it posted for 2027 works out to 4%. Aera follows the law and
  the flowchart. Ask the department before the first 2027 payroll if the table is used anywhere.
  https://www.dor.ms.gov/business/withholding-tax,
  https://billstatus.ls.state.ms.us/documents/2025/pdf/HB/0001-0099/HB0001SG.pdf
- **Montana.** The guide prints the biweekly joint amount as 2,352 in the table and 235 in its example; 235 is what the
  arithmetic gives. One example still shows the 2026 answer ($33; the formula gives $32).
- **Massachusetts.** Figures are from the draft Circular M of December 11, 2026.

The sources for every state that is in the code are next to the figures in `src/aera/state_withholding.py` and
`src/aera/state_unemployment.py`. Pages were read as text, some of them from a stored copy, not as the original PDF.
