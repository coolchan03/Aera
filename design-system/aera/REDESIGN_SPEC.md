AERA â€” COMPREHENSIVE USER INTERFACE REDESIGN AND REBRANDING

## 1. PRIMARY OBJECTIVE

The current application is still visually recognizable as SlowBooks Pro 2026.

I want the application to match the previously established Aera interface mockup and design direction.

This must be a comprehensive redesign of the actual production interface, not merely a replacement of the logo, application name and primary color.

Aera should look like a modern, independently designed professional accounting application.

It should combine:

- The functional depth of QuickBooks Desktop.
- The efficiency of professional accounting software.
- Modern, restrained visual design.
- A distinctive green-based visual identity.
- Customizable appearance inspired by Nintendo DS personalization.
- Fast, keyboard-friendly accounting workflows.
- Excellent usability on Windows laptops and desktop computers.

Do not sacrifice existing accounting functionality to achieve a more attractive interface.

Preserve the underlying SlowBooks accounting engine and functioning application services.

## 2. PROJECT ACCESS AND EXISTING DESIGN REFERENCES

Use direct filesystem access.

Main project:

P:\AI Projects\Aera

Development workspaces:

P:\AI Projects\Aera-workspaces

Toolchains:

P:\AI Projects\AeraToolchains

Keep all project-related development files within P:\AI Projects.

Inspect the newest integrated Aera application and existing design resources before making changes.

Specifically locate:

- design-system/aera/MASTER.md
- design-system/aera/README.md
- design-system/aera/aera-tokens.json
- design-system/aera/pages/desktop-workspace.md
- Existing Aera mockups and screenshots.
- Existing Aera logos and original brand assets.
- A3 productivity and interface development.
- Existing UI UX Pro Max resources.
- CLAUDE_PROGRESS.md
- CODEX_PROGRESS.md
- FEATURE_ACCEPTANCE.json

Use the previously established Aera mockup and approved design system as the primary visual authority.

The specific colors, sizes and layouts below are fallback implementation specifications where the existing design system does not already establish them.

Do not silently replace an established design decision with a conflicting new one.

## 3. CURRENT INTERFACE PROBLEMS

The supplied screenshots show several problems:

1. SlowBooks branding remains throughout the application.

2. The application uses an old-fashioned dark blue sidebar with numerous tightly spaced entries.

3. The top navigation bar duplicates functionality available through the sidebar.

4. Text and buttons appear unusually small.

5. The content area uses a large gray background without sufficient visual structure.

6. Customer, vendor and invoice pages have sparse layouts and tiny central empty-state buttons.

7. The dashboard consists of visually disconnected boxes with inconsistent spacing.

8. The initial setup screen resembles a narrow legacy web form.

9. The SlowBooks startup information dialog is large, visually dominant and obscures the actual application.

10. The application does not yet have the cohesive visual identity expected from Aera.

Correct these issues across the entire application.

Do not limit the redesign to the dashboard.

## 4. OVERALL DESIGN PHILOSOPHY

Aera should look professional, calm, polished and approachable.

It should not look like:

- A legacy accounting program from the early 2000s.
- A generic Bootstrap administration template.
- A colorful consumer banking application.
- An overly decorative financial technology website.
- A mobile interface stretched across a desktop.
- SlowBooks with green colors substituted for blue.

The application should prioritize the information an accountant actually needs.

Use subtle borders, clearly structured workspaces, restrained shadows, balanced spacing and consistent typography.

Avoid excessive gradients, glassmorphism, oversized cards, large decorative illustrations and unnecessary animations.

The interface should feel intentional rather than generated from a generic template.

## 5. AERA COLOR SYSTEM

Use a restrained, natural green palette by default.

Suggested fallback light-mode colors:

Primary forest green:
#286447

Primary hover:
#20533C

Primary pressed:
#19442F

Secondary green:
#408363

Soft mint selection:
#E8F3EB

Main application background:
#F5F7F5

Primary surface:
#FFFFFF

Secondary surface:
#F0F4F1

Sidebar background:
#EDF3EE

Sidebar active background:
#DCEDE0

Sidebar active text:
#245B3F

Primary text:
#203129

Secondary text:
#607068

Muted text:
#65736B

Borders:
#D8E1DA

Strong borders:
#C0CEC4

Input background:
#FFFFFF

Focus outline:
#408363

Success:
#287A4D

Warning:
#98630C

Error:
#B4232D

Information:
#345F91

Use green for branding, navigation selection, primary actions and appropriate success states.

Do not make every element green.

Most workspaces should be neutral white, warm gray or subtly green-tinted.

Financial reports must remain easy to read and professionally printable.

Do not color every income account green or every expense account red.

Use financial and status colors only where they convey meaningful information.

Verify contrast ratios and keyboard focus visibility.

Use WCAG AA contrast targets, including 4.5:1 for ordinary text and appropriate contrast for interactive boundaries.

## 6. DARK MODE

Implement a fully designed dark theme rather than simply inverting colors.

Suggested fallback colors:

Application background:
#151C18

Primary surface:
#1E2822

Secondary surface:
#25322A

Sidebar:
#19261E

Selected sidebar item:
#2B4333

Primary text:
#E8EFE9

Secondary text:
#A8BAAE

Borders:
#39483E

Primary accent:
#81C49A

Maintain readable accounting tables and clear differences between editable, selected, disabled and calculated cells.

Printed reports should use their own print appearance, not dark application colors.

Provide:

- Light.
- Dark.
- Follow system.

Persist the selected appearance.

## 7. CUSTOMIZABLE ACCENT COLORS

This is an important Aera feature.

Allow users to customize the application accent color in the spirit of Nintendo DS system personalization.

Offer presets such as:

- Forest green.
- Sage.
- Ocean blue.
- Slate.
- Lavender.
- Burgundy.
- Terracotta.
- Rose.
- Amber.
- Charcoal.

Also support custom accent colors if contrast can be maintained.

Changing the accent color should affect:

- Selected navigation.
- Primary buttons.
- Focus outlines.
- Active tabs.
- Selected controls.
- Appropriate chart accents.
- Selected table rows.
- Progress indicators.

Do not change the meaning of warning, error or success colors when the accent changes.

Allow global preferences and optional company-specific appearance preferences.

An accountant should be able to assign different colors to different companies to help prevent accidental work in the wrong company's books.

Provide an appearance preview before applying changes.

## 8. TYPOGRAPHY

Replace the inconsistent and tiny text shown in the screenshots.

Prefer a locally available, modern sans-serif typeface.

Suggested stack:

Inter, Segoe UI, system-ui, sans-serif

Do not require an internet connection to load fonts.

Use tabular numeric characters for financial amounts.

Suggested typography scale:

Application wordmark:
24-28px, semibold

Page title:
24px, semibold

Section title:
16-18px, semibold

Card heading:
14-15px, semibold

Normal interface text:
13-14px

Data table text:
12-14px depending on selected density

Supporting text:
12-13px

Status bar:
11-12px

Financial totals:
20-26px depending on context

Avoid making ordinary table and navigation text excessively small.

Use medium font weights for labels rather than making everything bold.

Use consistent line heights.

Allow the user to adjust interface text size.

Test Windows display scaling at 100%, 125% and 150%.

## 9. GLOBAL APPLICATION STRUCTURE

The application should have ONE unified primary navigation system.

This is a mandatory design requirement.

Remove the existing top menu that independently lists accounting destinations and duplicates the sidebar.

Retain only a narrow contextual workspace header where appropriate.

Proposed application structure:

+--------------------+---------------------------------------------+
| AERA               | Current workspace title      Search / User |
| Company selector   +---------------------------------------------+
|                    | Contextual page controls                    |
| Overview           +---------------------------------------------+
| Banking            |                                             |
| Transactions       |                                             |
| Sales              |                                             |
| Purchases          |              ACTIVE WORKSPACE               |
| Accounting         |                                             |
| Reports            |                                             |
| Payroll            |                                             |
| Taxes              |                                             |
|                    |                                             |
| Utilities          |                                             |
| Settings           |                                             |
+--------------------+---------------------------------------------+
| Company / Period / Accounting Basis / Save Status                |
+------------------------------------------------------------------+

The workspace header is not a second navigation bar.

It should display context and actions relevant to the current page.

Do not place another complete list of accounting modules across the top.

## 10. SIDEBAR DESIGN

Replace the current dark blue sidebar with a refined Aera navigation system.

Suggested expanded width:

216-240px

Suggested collapsed width:

60-64px

Use a clean light or subtly green-tinted surface in light mode.

Use a darker green-neutral surface in dark mode.

At the top, display:

- Original Aera wordmark.
- Small original application icon.
- Current company selector.

Do not display the SlowBooks logo.

Do not make the logo unnecessarily large.

Navigation entries should have:

- Consistent 18-20px outline icons.
- Readable text labels.
- Consistent alignment.
- Approximately 36-40px row heights.
- Subtle rounded selection backgrounds.
- Distinct active and hover states.
- Expandable subgroups.

The selected navigation item should be immediately recognizable through a soft green selection background, stronger text and, if suitable, a restrained accent indicator.

Avoid filling every selected item with saturated green.

Do not show every available accounting submenu simultaneously.

Organize the navigation into understandable groups.

Suggested hierarchy:

OVERVIEW
- Dashboard
- Recent Activity

BANKING
- Bank Accounts
- Bank Transactions
- Import Transactions
- Reconciliation
- Bank Rules

SALES
- Customers
- Invoices
- Estimates
- Sales Receipts
- Receive Payments
- Credit Memos
- Collections

PURCHASES
- Vendors
- Bills
- Expenses
- Purchase Orders
- Vendor Credits
- Pay Bills

ACCOUNTING
- Chart of Accounts
- Account Registers
- Journal Entries
- Batch Entry
- Fixed Assets
- Loans
- Vehicles and Mileage
- Inventory
- Projects
- Period-End Closing

REPORTS
- Financial Statements
- Custom Reports
- Budgeting
- Forecasting
- Saved Reports

PAYROLL
- Employees
- Run Payroll
- Payroll History
- Payroll Liabilities
- Payroll Forms

TAXES
- Sales and Use Tax
- Unemployment Tax
- Tax Reporting
- Taxora Integration

UTILITIES
- Documents
- Import and Export
- Accountant Review
- AI Assistant

At the bottom:

- Settings
- Help
- About Aera

Preserve access to every existing SlowBooks feature, even if it is not explicitly listed in this example.

Generate the navigation from a central registry rather than creating several conflicting hard-coded menus.

Allow users to reorder permitted groups, pin frequently used destinations and collapse unused groups.

## 11. COMPANY SWITCHER

Place the company switcher near the top of the sidebar.

Display:

- Company name.
- Optional company initials or icon.
- Dropdown indicator.

When opened, provide:

- Search existing companies.
- Recently opened companies.
- Open company file.
- Create company.
- Manage companies.
- Close current company.

Show the active company prominently enough to prevent accidental bookkeeping in the wrong file.

When switching companies, ensure all accounting context, permissions, cached results and company-specific preferences switch correctly.

Do not visually indicate that a company switch has completed until the actual data context has changed.

## 12. WORKSPACE HEADER

Create a clean, approximately 56-64px contextual header.

Depending on the current page, it may include:

- Page title.
- Brief context or breadcrumb.
- Current reporting period.
- Global search.
- Relevant primary action.
- Account or profile menu.

Examples:

Customers:
Customers                     + New Customer

Invoices:
Invoices                       + Create Invoice

Profit & Loss:
Profit & Loss                  Run Report / Export

Bank Reconciliation:
Bank Reconciliation            Start Reconciliation

Fixed Assets:
Fixed Assets                   + Add Asset

The available actions must reflect existing permissions and actual application capabilities.

Do not duplicate sidebar links in this header.

Global search should be unobtrusive and keyboard accessible.

Implement Ctrl+K or another documented shortcut for command search.

## 13. DASHBOARD REDESIGN

The dashboard in the supplied screenshots consists of plain bordered boxes and a considerable amount of gray space.

Replace it with a cohesive professional financial overview.

Suggested layout:

Header:
Overview
Company name, current period and reporting basis

Quick actions:
New Transaction
Create Invoice
Enter Bill
Reconcile Account
Run Report

Primary financial summary:
Cash and Bank Balances
Accounts Receivable
Accounts Payable
Net Income

Main analytical workspace:
Revenue and Expenses trend
Cash Flow overview

Secondary financial workspace:
Receivables Aging
Payables Aging
Bank Account Balances

Operational workspace:
Recent Transactions
Outstanding Invoices
Upcoming Bills
Items Requiring Review

Use an organized responsive grid.

At full desktop width, display related panels beside one another.

At narrower widths, stack them logically.

Financial summary cards should be compact, with:

- A clear label.
- A prominent formatted amount.
- An optional meaningful comparison.
- An optional small trend indicator.
- Click-through to the underlying report.

Do not use large colorful decorative icons on every card.

Do not fabricate growth percentages or historical trends.

If the company contains no financial data, display genuine zero balances and informative empty states.

Do not draw artificial financial charts for an empty company.

Allow users to customize, reorder or hide dashboard panels.

## 14. CUSTOMER AND VENDOR PAGES

The current screenshots show tiny filter strips followed by largely empty gray pages.

Redesign these as professional management workspaces.

Suggested structure:

Customers
Manage customer information, balances and activity.

[Search customers] [Status] [Balance filter] [+ New Customer]

------------------------------------------------------------
Name | Company | Email | Balance | Overdue | Status | Actions
------------------------------------------------------------
Actual customer records
------------------------------------------------------------

Use a proper full-width table container.

Include where supported:

- Search.
- Active/inactive filtering.
- Sorting.
- Customer or vendor balance.
- Contact information.
- Customizable columns.
- Row actions.
- Export.
- Pagination or efficient virtualization.

For an empty customer list, display a polished empty state inside the table surface:

No customers yet

Create a customer to begin tracking invoices and payments.

[+ Create Customer]   [Import Customers]

Only display Import Customers if it is a functioning supported workflow.

Apply corresponding treatment to vendors.

Vendor profiles should provide access to:

- Bills.
- Payments.
- Purchase orders.
- Contact details.
- W-9 information.
- 1099 eligibility.
- Notes.
- Attached documents.
- Account activity.

Customer profiles should provide invoices, estimates, payments, balances and relevant activity.

Avoid forcing the user through multiple unnecessary pages.

Use contextual tabs or a detail panel where appropriate.

## 15. INVOICE AND BILL MANAGEMENT

Replace the current sparse invoice screen with a structured financial table.

Suggested invoice columns:

- Invoice number.
- Customer.
- Invoice date.
- Due date.
- Status.
- Original amount.
- Outstanding amount.
- Actions.

Provide filters for:

- All.
- Draft.
- Open.
- Partially paid.
- Paid.
- Overdue.
- Voided.

Use small, subtle status indicators.

Do not make each row visually overwhelming.

The invoice editor should have a clear structure:

Customer and contact information.
Invoice and due dates.
Invoice number and terms.
Line-item table.
Subtotal, discounts and tax.
Total and outstanding balance.
Notes and attachments.

Keep financial totals consistently aligned.

Make line-item entry keyboard friendly.

Provide obvious distinctions between:

- Save draft.
- Approve or post.
- Print.
- Send.
- Record payment.

These actions must invoke the real existing accounting workflows.

Do not accidentally post draft invoices while redesigning the interface.

Apply a consistent approach to bills, expenses, estimates, purchase orders and credit memos.

## 16. TRANSACTION REGISTERS

This is one of the most important accounting interfaces.

Aera must offer compact, spreadsheet-like transaction registers.

Suggested columns:

Date
Reference
Payee
Description
Account
Customer
Vendor
Project
Location
Debit
Credit
Amount
Balance
Cleared status
Attachments

Not every column needs to be visible by default.

Allow:

- Showing and hiding columns.
- Reordering columns.
- Resizing columns.
- Sorting.
- Filtering.
- Saved column layouts.
- Per-register preferences.
- Keyboard navigation.
- Efficient batch entry.
- Transaction detail access.

Use sticky table headings.

Align text to the left and financial amounts to the right.

Use tabular numerals.

Avoid excessive cell padding.

Suggested row densities:

Compact:
28px

Standard:
34px

Comfortable:
42px

Provide user-selectable density.

Selected rows should have a subtle accent background and unmistakable focus indicator.

Use restrained alternating row shading only where helpful.

Do not make every transaction a large card.

Professional accountants need to see many transactions simultaneously.

Retain validation and clear indications of draft versus posted transactions.

## 17. FINANCIAL REPORTING WORKSPACE

Financial reporting should be one of Aera's strongest interfaces.

Provide a report workspace with contextual configuration controls.

Example:

Profit & Loss

[Cash / Accrual] [Date Range] [Columns] [Filters] [Customize]

[Run Report] [Save Template] [Export] [Print]

The report itself should appear on a clean white or neutral surface.

Use properly aligned financial statement columns.

Example:

Account                 2022       2023       2024       2025
----------------------------------------------------------------
Revenue
  Sales                 25,000     28,500     31,000     35,000
Total Revenue           25,000     28,500     31,000     35,000

Expenses
  Rent                   6,000      6,500      7,000      7,500
  Utilities              2,000      2,100      2,400      2,500
Total Expenses           8,000      8,600      9,400     10,000

Net Income              17,000     19,900     21,600     25,000

These amounts are illustrative only.

The actual interface must render genuine ledger values.

Use indentation for account hierarchies.

Use clear subtotal and total formatting.

Support expanding and collapsing account groups.

Allow drilldown into underlying transactions.

Provide a collapsible report-customization panel for:

- Date periods.
- Accounting basis.
- Selected accounts.
- Customer.
- Vendor.
- Project.
- Location.
- Department.
- Class.
- Columns.
- Formulas.
- Notes and footnotes.
- Comparative periods.

Avoid cluttering the main report with every possible setting.

Preserve all actual report functionality and financial accuracy.

Print and export layouts should be professional, independent of the current application theme.

## 18. FIXED ASSET AND DEPRECIATION INTERFACE

Create a professional fixed asset management workspace.

Suggested table:

Asset
Category
Acquisition Date
Placed in Service
Cost
Accumulated Depreciation
Book Value
Depreciation Method
Status

When opening an asset, provide clearly organized sections:

Asset Information
Book Depreciation
Federal Tax Depreciation
State Tax Depreciation
Depreciation Schedule
Improvements
Disposal
Documents
History

The depreciation policy selector must provide:

- Use applicable approved tax depreciation for books.
- Use custom book depreciation.
- Nondepreciable asset.

When custom book depreciation is selected, display relevant controls for:

- Straight-line.
- Declining balance.
- Double declining balance.
- Sum-of-the-years' digits.
- Units of production.
- Manual schedule.
- Useful life.
- Salvage value.
- Applicable rate.
- Depreciation start date.
- Posting frequency.

Only display additional fields relevant to the selected method.

Display the calculated depreciation schedule and projected book value.

Provide clear actions to preview, approve and post applicable depreciation.

Do not create a new depreciation calculation engine in the frontend.

Connect this interface to the verified Aera depreciation services.

Clearly distinguish book and tax depreciation.

## 19. MONTH-END AND YEAR-END CLOSING CENTER

Create a dedicated professional closing workspace.

The user should select a company and accounting period.

Display relevant closing activities:

- Bank reconciliations.
- Accounts receivable review.
- Accounts payable review.
- Adjusting journal entries.
- Prepaid expense schedules.
- Accrual schedules.
- Depreciation.
- Loan balance review.
- Temporary equity closing.
- Financial statement review.
- Period locking.

Each activity should show an accurate status derived from actual data or explicitly reviewed checklist items.

Use statuses such as:

Not Started
In Progress
Requires Review
Completed

Do not represent an unchecked financial requirement as completed.

The closing rules interface should allow users to select:

- Source accounts.
- Destination equity accounts.
- Closing frequency.
- Closing date.
- Exceptions.
- Approval requirements.

Include a journal preview showing before-and-after balances.

Support owner's draws, contributions, distributions and other appropriate temporary equity accounts.

Do not automatically move every equity account into retained earnings.

Preserve entity-specific accounting treatment.

Provide a closing history and reversal workflow.

## 20. BANKING AND RECONCILIATION

Redesign banking as a focused accounting workspace.

Provide:

- Account selection.
- Current ledger balance.
- Statement ending balance.
- Cleared balance.
- Reconciliation difference.
- Statement date.
- Transaction search.
- Deposits and payments.
- Cleared and uncleared filters.

The reconciliation table should be compact and easy to scan.

Keep the reconciliation difference prominent without overwhelming the screen.

Display zero difference using an appropriate success indication.

Provide historical reconciliation reports and controlled corrections.

For bank importing, create a three-stage workflow:

1. Select source.
2. Review and match.
3. Approve import.

Show duplicate warnings, unmatched transactions and suggested categories clearly.

The user must be able to distinguish suggested actions from actual approved postings.

## 21. SETTINGS INTERFACE

Replace scattered preferences with a coherent settings workspace.

Suggested sections:

General
Appearance
Company Preferences
Accounting
Banking
Payroll
Taxes
Documents
Backups
Security
AI and Integrations
Taxora
Keyboard Shortcuts
About

Appearance should include:

- System/light/dark theme.
- Accent color selection.
- Custom accent color.
- Interface font size.
- Table density.
- Sidebar expanded or collapsed.
- Navigation order.
- Company-specific appearance.
- Dashboard customization.
- Reset appearance preferences.

Provide a realistic appearance preview.

Save settings persistently.

Use accessible inputs and meaningful descriptions.

Do not require the user to edit configuration files to change ordinary appearance preferences.

## 22. COMPANY SELECTION AND INITIAL SETUP

The supplied screenshots show a narrow SlowBooks setup form against a dark background.

Replace it with an original Aera onboarding experience.

The initial launch should present:

Aera
Professional accounting, simplified.

[Open Existing Company]
[Create New Company]
[Import Existing Books]

Show recent companies if available.

Use a calm neutral background and a clearly structured centered workspace.

Creating a company should open a short wizard.

Step 1 â€” Company information

- Company name.
- Business email where necessary.
- Entity type.
- Optional business details.

Step 2 â€” Accounting setup

- Fiscal year-end.
- Account numbering preference.
- Currency.
- Default reporting basis.
- Starter chart of accounts.

Offer appropriate starter templates where supported:

- General business.
- Sole proprietorship.
- Partnership.
- Corporation.
- Nonprofit.
- HOA.
- Governmental organization.
- Custom.

Step 3 â€” Storage and security

- Company file location.
- Applicable encryption preferences.
- Password requirements.
- Recovery information.
- Backup configuration.

Step 4 â€” Review and create

- Confirm selected settings.
- Explain applicable security information.
- Create company.
- Open company workspace.

Reuse the existing verified setup and authentication services.

Do not weaken required account security merely to simplify the wizard.

The user must not be forced to supply unnecessary online-account information for a local workflow unless it is actually required by the chosen application architecture.

Avoid a setup screen that exceeds the viewport without accessible scrolling.

Make Back, Continue and Create Company actions consistently available.

## 23. REMOVE LEGACY STARTUP PRESENTATION

The screenshots repeatedly show the large SlowBooks Pro 2026 Edition dialog.

Replace this presentation with an original Aera experience.

Do not display a large intrusive announcement whenever the user navigates between pages.

Use an appropriate combination of:

- First-launch information.
- Dismissible release notes.
- Small update notification.
- About Aera window.
- Dedicated release history page.

Preserve legally required licensing and attribution.

Required upstream attribution must remain available in an appropriate About, license or documentation location.

For example:

SlowBooks Pro 2026 â€” originally created by Trent Von Holten

Preserve all required copyright and license notices.

Do not imply that upstream software was originally authored by Aera.

However, the main application should be branded Aera rather than SlowBooks Pro.

Review the exact upstream license before modifying notices or startup presentation.

The About dialog should be compact, modern and scrollable.

Include:

- Aera logo.
- Aera version.
- Application description.
- Build information.
- License information.
- Third-party notices.
- Required upstream attribution.
- Release notes link.
- Close button.

Dismissed release notes should remain dismissed for that release.

Verify Escape-key dismissal where permitted, close controls, focus restoration and scroll behavior.

## 24. COMPLETE APPLICATION REBRANDING

Search the entire application for legacy user-facing branding.

Inspect:

- Desktop window titles.
- Startup screens.
- Setup screens.
- Login screens.
- Sidebar branding.
- About windows.
- Application icons.
- Installer icons.
- Executable descriptions.
- Start Menu entries.
- Taskbar icons.
- Desktop shortcuts.
- Error dialogs.
- Report templates.
- Notification messages.
- Documentation.
- Update screens.

Replace applicable user-facing SlowBooks branding with Aera.

Do not blindly perform a global text replacement.

Internal module names, database identifiers, compatibility settings and migration paths may need to remain unchanged for compatibility.

Required upstream notices must not be removed.

Do not redirect Aera users to upstream installers that would overwrite the Aera application.

Use Aera-specific versioning and update handling.

Preserve supported migration and recovery of existing company files.

## 25. BUTTONS AND CONTROLS

Define reusable component styles.

Primary buttons:

- Forest green background.
- White text with sufficient contrast.
- Approximately 34-36px height.
- 6-8px corner radius.
- Clear hover, pressed, disabled and focus states.

Secondary buttons:

- Neutral surface.
- Subtle border.
- Dark text.

Destructive buttons:

- Appropriate red treatment.
- Confirmation where required.

Text buttons:

- Minimal appearance.
- Used for secondary contextual actions.

Icon buttons:

- Consistent dimensions.
- Accessible labels.
- Tooltips.
- Visible keyboard focus.

Inputs:

- Consistent height.
- Subtle borders.
- Clear field labels.
- Appropriate validation messages.
- Visible focus outline.

Avoid mixing multiple unrelated button styles.

Avoid tiny blue buttons inherited from the original interface.

Use a clear visual distinction between ordinary Save operations and actions that affect financial records.

## 26. CARDS, PANELS AND SPACING

Use a consistent spacing system based on 4px increments.

Suggested spacing values:

4px
8px
12px
16px
20px
24px
32px

Suggested content padding:

20-24px on normal desktop screens.
12-16px in compact layouts.

Suggested panel radius:

8-12px.

Use subtle borders rather than heavy shadows.

A card is appropriate for a dashboard summary or grouped information.

A table is appropriate for accounting records.

Do not turn everything into cards.

Avoid excessive rounded corners and unnecessary containers inside containers.

Use available screen space efficiently.

## 27. MODALS AND DETAIL PANELS

Use modals for short focused tasks or necessary confirmation.

Use larger dedicated workspaces for complex accounting tasks.

Provide consistent modal behavior:

- Clear title.
- Relevant description.
- Appropriate width.
- Responsive height.
- Scrollable content when required.
- Visible primary and secondary actions.
- Close control.
- Keyboard focus management.
- Escape behavior where safe.
- Return focus to originating control.

Never allow a modal to extend beyond the usable viewport without a way to reach its controls.

Avoid nested modals wherever possible.

Consider optional right-side detail panels for:

- Transaction details.
- Customer information.
- Vendor information.
- Document previews.
- Accountant review.
- AI assistance.
- Report customization.

The right panel must be collapsible.

Do not permanently consume screen space when it is not needed.

## 28. EMPTY STATES, LOADING AND ERRORS

Every significant list and workspace should provide a proper empty state.

Do not show a massive empty gray page with one tiny button in the center.

Empty states should explain:

- What the page contains.
- Why there is no data.
- What the user can do next.

Use small restrained icons when appropriate.

Loading states should preserve the expected layout.

Use subtle skeleton placeholders or status indicators.

Do not repeatedly flash the entire screen.

Error messages should explain the actual issue and available recovery actions.

For financial validation, identify the relevant account, field or transaction.

Do not rely on browser alert boxes as the primary error interface.

Display application notifications in a consistent toast or notification system.

Critical financial errors must remain visible until appropriately resolved.

## 29. STATUS BAR

Use a subtle status bar at the bottom of the application, where beneficial.

Suggested contents:

Current company
Active accounting period
Reporting basis where applicable
Save or draft status
Connection status where applicable
Application version

Examples:

Test Company | December 2026 | Accrual | All changes saved

Test Company | December 2026 | Draft saved

Do not display a false saved status.

Use actual application state.

Avoid placing decorative or unnecessary information in the status bar.

## 30. RESPONSIVE DESKTOP DESIGN

Aera is primarily professional desktop software.

Optimize for:

1366 x 768
1440 x 900
1920 x 1080
2560 x 1440

Also ensure reasonable behavior on smaller laptop windows.

At reduced widths:

- Collapse navigation when appropriate.
- Allow tables to scroll horizontally.
- Keep important actions reachable.
- Stack dashboard panels.
- Collapse optional detail panels.
- Prevent clipped dialogs.
- Preserve keyboard access.

At larger widths:

- Make productive use of available space.
- Allow more table columns.
- Display related financial information beside one another.
- Avoid stretching forms to unnecessarily wide dimensions.

Do not simply shrink the entire application to fit the screen.

The text in the supplied screenshots appears particularly small. Ensure that the application remains readable at actual Windows display scaling.

Test responsive behavior using actual application windows and browser viewport tests.

## 31. KEYBOARD ACCESSIBILITY

Professional accountants frequently work without a mouse.

Implement or preserve:

- Logical Tab order.
- Shift+Tab navigation.
- Enter to advance through appropriate fields.
- Escape to cancel appropriate dialogs.
- Arrow-key table navigation.
- Keyboard-friendly account selectors.
- Accessible autocomplete.
- Global search shortcut.
- Relevant documented application shortcuts.
- Visible focus outlines.

Provide a searchable keyboard-shortcut reference.

Do not introduce shortcuts that silently post transactions.

Respect Windows accessibility settings and reduced-motion preferences.

Support screen-reader labels for forms, buttons and status messages.

## 32. CENTRALIZED DESIGN SYSTEM

Do not fix individual pages using scattered inline styles.

Create or extend the existing centralized Aera design system.

Use semantic design tokens for:

- Backgrounds.
- Surfaces.
- Text.
- Borders.
- Accent colors.
- Semantic status colors.
- Typography.
- Spacing.
- Radius.
- Shadows.
- Table density.
- Navigation dimensions.
- Input heights.
- Focus outlines.

Prefer CSS custom properties where compatible with the existing frontend.

Example:

:root {
  --aera-accent: #286447;
  --aera-accent-hover: #20533C;
  --aera-accent-soft: #E8F3EB;
  --aera-background: #F5F7F5;
  --aera-surface: #FFFFFF;
  --aera-sidebar: #EDF3EE;
  --aera-text: #203129;
  --aera-text-secondary: #607068;
  --aera-border: #D8E1DA;
  --aera-radius: 8px;
  --aera-sidebar-width: 232px;
  --aera-header-height: 60px;
  --aera-table-row-height: 34px;
}

Adapt these names and values to the existing design system rather than introducing unnecessary duplicate tokens.

Implement reusable components and style classes for:

Application shell
Sidebar
Workspace header
Company switcher
Buttons
Inputs
Select controls
Tables
Tabs
Cards
Dialogs
Notifications
Status indicators
Empty states
Search controls
Filter bars
Financial totals
Report pages
Loading states

Ensure all pages consume the same design system.

## 33. IMPLEMENTATION STRATEGY

Do not rebuild the application frontend using an unrelated framework merely to modernize its appearance.

Inspect the existing frontend structure and improve it directly.

Preserve:

- Existing API contracts.
- Accounting business logic.
- Database behavior.
- Transaction validation.
- Financial calculations.
- Permissions.
- Authentication.
- Existing supported workflows.

Use the following implementation order:

Phase 1:
Recover existing Aera design-system files and approved mockups.

Phase 2:
Complete original Aera branding and centralized visual tokens.

Phase 3:
Redesign the application shell, sidebar, workspace header and company switcher.

Phase 4:
Redesign login, company selection, setup and startup dialogs.

Phase 5:
Redesign the dashboard and shared components.

Phase 6:
Redesign customer, vendor, invoice and bill workspaces.

Phase 7:
Redesign transaction registers, chart of accounts and journal entry interfaces.

Phase 8:
Redesign reports, fixed assets, loans, mileage and budgeting.

Phase 9:
Redesign banking, reconciliation, payroll and tax workspaces.

Phase 10:
Complete settings, appearance customization, accessibility and remaining pages.

Phase 11:
Verify all workflows and prepare the updated application build.

These phases are implementation priorities, not an instruction to stop after each phase.

Continue developing as long as the execution environment permits.

## 34. VISUAL VERIFICATION

After implementing substantial interface changes, launch the actual Aera application.

Use synthetic company data.

Capture new screenshots of:

1. Initial launch and company selection.
2. New company setup.
3. Dashboard.
4. Customer list.
5. Vendor list.
6. Invoice list.
7. Invoice editor.
8. Transaction register.
9. Chart of accounts.
10. Profit and loss statement.
11. Comparative financial statements.
12. Bank reconciliation.
13. Fixed asset manager.
14. Depreciation settings.
15. Closing center.
16. Payroll workspace.
17. Settings.
18. Dark mode.
19. Alternative accent colors.
20. About Aera.

Compare these screenshots against the original Aera design reference.

Check for:

- Remaining legacy SlowBooks styling.
- Inconsistent colors.
- Misaligned controls.
- Clipped content.
- Tiny text.
- Duplicate navigation.
- Excessive empty space.
- Poor contrast.
- Inconsistent spacing.
- Missing accounting features.
- Nonfunctional buttons.
- Incorrect financial display.

Do not consider the redesign complete merely because CSS files have changed.

The actual application must visibly reflect the new design.

## 35. FUNCTIONAL REGRESSION TESTING

Ensure the redesign has not broken:

- Company creation.
- Company switching.
- Customer creation.
- Vendor creation.
- Invoice creation.
- Bill creation.
- Journal entry validation.
- Transaction saving.
- Bank importing.
- Reconciliation.
- Financial reporting.
- Payroll.
- Fixed asset management.
- Depreciation.
- Period-end closing.
- Settings persistence.
- Dark mode.
- Backup and restore.
- Taxora interoperability.

Test empty and populated companies.

Test invalid financial inputs.

Test restricted user permissions.

Test actual create, save, close and reopen behavior.

Do not introduce placeholder buttons or pretend that partially implemented features are functional.

Clearly identify unsupported workflows until their production implementations are ready.

## 36. DEVELOPMENT EFFICIENCY

Work in substantial implementation cycles targeting approximately 30 minutes.

Spend most of the available execution budget making actual changes.

Do not spend an entire cycle discussing visual design.

Use existing Aera design assets and UI UX Pro Max resources.

Reuse existing working components.

Do not repeatedly generate new mockups instead of implementing the established design.

If one interface depends on an unfinished accounting service, improve another independent interface.

Coordinate with other development agents.

Do not overwrite their active workspaces.

Maintain:

AERA_UI_PROGRESS.md
AERA_UI_ACCEPTANCE.json

Record redesigned pages, changed source files, visual verification results, functional regression results and outstanding issues.

Commit verified changes to an appropriate development branch.

## 37. FINAL ACCEPTANCE REQUIREMENTS

The redesigned application must:

- Clearly identify itself as Aera.
- Closely follow the established Aera design reference.
- Have one unified primary navigation system.
- Use restrained professional green styling by default.
- Support light and dark modes.
- Support customizable accent colors.
- Provide readable typography.
- Offer configurable table density.
- Use compact professional accounting tables.
- Provide cohesive dashboards and workspaces.
- Replace the legacy startup presentation.
- Preserve required upstream attribution.
- Retain existing accounting functionality.
- Maintain financial accuracy.
- Provide responsive desktop layouts.
- Include functional, accessible controls.
- Remain usable without an internet connection for supported local workflows.

I do not want a superficially recolored version of SlowBooks.

I want Aera to have its own complete visual identity, while retaining and expanding the accounting functionality we have already developed.

Begin implementing the redesign immediately.
</pasted_content id="2710">
