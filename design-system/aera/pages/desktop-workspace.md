# Aera desktop workspace - reviewed overrides

Status: design contract for implementation. This document does not assert that the application features are implemented.

Read this file with the generated ../MASTER.md. These overrides take precedence for every desktop application screen. The generated master is retained as evidence of the required UI UX Pro Max workflow.

## Reviewed generator result

The pinned generator matched Financial Dashboard and Minimalism & Swiss Style, with density 8 and variance 2. The original query was "accounting dashboard desktop"; the single narrower retry was "accounting dashboard". Both returned the same product/style match. Keep the restrained type hierarchy, low visual noise, compact spacing, visible focus, and light/dark support.

The Enterprise Gateway marketing sections and Contact Sales calls to action do not describe an accounting workspace; no verified native application navigation match was found. The navigation below comes from Aera's requirements. The returned dark palette is labeled "light" in the source result. The source anti-pattern discouraging a light default is also unsuitable for the requested theme choices. Use the explicit light/dark tokens in ../aera-tokens.json. The system-font choice below replaces suggested remote Google Fonts imports; no fonts were downloaded.

## One company workspace

Keep one persistent navigation shell and one active company context. Show the company name, current fiscal context, navigation, workspace title, and work status without introducing separate application shells for upstream components.

Use these primary destinations as capabilities become available: Overview, Transactions, Import inbox, Customers and vendors, Reports, Accountant tools, and Settings. Put future modules inside this hierarchy. Preserve the user's current filters, selected account, columns, and scroll position when moving between work views. Do not display controls as working features before their backend behavior exists.

Use a compact left navigation, a narrow workspace toolbar, and the main content area. Detail panels remain within the same shell. Company switching must clearly change the company context and resolve unsaved edits. Backend engine names and integration implementation details belong in diagnostics, not routine accounting workflows.

## Register and table rules

- Use a 32 px compact desktop row, 40 px comfortable row, and 48 px touch row. The user can select density. Maintain at least 44 px touch targets.
- Use a 16 px application body and 14 px data-cell text with a 20 px line height. Never shrink essential text below 12 px to fit.
- Use the platform system sans-serif font. On Windows prefer Segoe UI. Use tabular numerals for monetary values and dates where supported.
- Align money and quantities to the right, headers consistently with their column, and text to the left. Keep currency, accounting basis, and reporting period visible.
- Keep column headers visible when scrolling. Allow useful column resizing, reordering, pinning, and a keyboard-accessible column chooser.
- Keep complete values available to keyboard and assistive-technology users when visual truncation is necessary. Long references, account names, and dimensions must not cover amounts.
- Provide explicit selection state and a visible active cell. Do not make the whole table a sequence of hundreds of Tab stops; use the platform's accessible grid pattern and predictable editing navigation.
- Enter begins or confirms a cell edit only where the interaction is unambiguous. IME composition must never submit a transaction. Financial posting has a distinct, named action.
- Show split details, source links, reconciliation state, and validation problems without implying that an invalid or incomplete transaction was posted.

## Keyboard and accessibility

All operations need a visible label or an accessible name, visible focus, and a pointer-free path. Keep focus unobscured by sticky toolbars and dialogs. Modal dialogs trap focus only while open and return it to the triggering control when closed. Escape dismisses a reversible transient interaction; it must not silently discard a financial edit.

Allow zoom and text scaling to 200 percent. At narrow widths, retain the primary task and provide an operable column/overflow strategy. Do not use horizontal page scrolling for navigation; a wide financial table may have its own labeled scroll region. Respect reduced-motion preferences. Icons accompany meaningful labels or accessible names; emoji are not interface icons.

The token verification checks text pairs at 4.5:1 and required control/focus boundaries at 3:1. Those checks are palette evidence, not a claim that an unbuilt interface passes an accessibility audit. Recheck actual rendered states, keyboard behavior, screen-reader announcements, and zoom during implementation.

## Themes and visual states

Follow the operating-system theme initially and provide explicit Light, Dark, and System choices. Blue is the default accent; alternate accents are optional and must preserve contrast. State meaning must remain understandable without color. Use labels such as Draft, Ready for review, Posted, Needs attention, and Locked alongside color or icons.

Use solid surfaces, subtle separators, 4 px control radii, and 6 px panel radii. Do not add marketing hero sections, decorative gradients, glass effects, or animated background content. Use spacing steps 2, 4, 8, 12, 16, 24, and 32 px.

## Trust in financial work

Distinguish autosaved drafts from posted transactions. A saved draft is not evidence that a posting succeeded. Keep invalid inputs visible with a specific error, a path to the affected field, and a repair action. A failed validation must preserve the user's work.

Before a sensitive action, show the affected company, date/period, amounts, transaction count where applicable, and the consequence. Present a clear confirmation for the actual posting or external transmission. Do not invent success states, balancing entries, missing tax inputs, or reconciliation results.

Imports and OCR results enter a review workflow with their original source, mapping, duplicate status, and unresolved fields. AI suggestions remain reviewable proposals. Uncertainty must be stated plainly; confidence values must not be fabricated. Keep source evidence and the final accepted action distinguishable.

Financial reports must identify the company, period, basis, currency, filters, and data status. Charts supplement exact tables. Positive/negative meaning cannot depend on green/red alone. Monetary changes should update without distracting movement or implying unsupported live data.

## Implementation verification

Validate light and dark modes, compact and comfortable density, keyboard-only operation, 200 percent text scaling, long account names, split transactions, empty tables, errors, busy states, and rejected posting states with synthetic data. Check the installed skill's references/pro-rules.md before delivering an actual interface.
