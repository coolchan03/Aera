/* Financial reporting workspace (REDESIGN_SPEC section 17).
 *
 * A report sits on a clean surface with its configuration beside it: a
 * toolbar of the common controls (basis, dates, columns), a collapsible
 * customisation panel, and Run / Export / Print. The statement reads the
 * existing report endpoints (/api/reports/profit-loss, /balance-sheet) and
 * renders their rows as they come: indentation per depth, subtotal and
 * total rows, expand/collapse per account group, and drill-down from each
 * account to its transactions. Nothing here computes a financial figure
 * except column sums, which the server's own amounts feed. */
const ReportingWorkspace = {
    REPORTS: {
        'profit-loss': { label: () => Terms.text('Profit & Loss'), endpoint: '/reports/profit-loss', csv: '/reports/profit-loss/csv', xlsx: '/reports/profit-loss/xlsx', columns: true },
        'balance-sheet': { label: () => Terms.text('Balance Sheet'), endpoint: '/reports/balance-sheet', csv: '/reports/balance-sheet/csv', xlsx: '/reports/balance-sheet/xlsx', columns: false },
    },
    PL_SECTIONS: [
        ['income', 'Revenue'],
        ['cogs', 'Cost of Goods Sold'],
        ['expenses', 'Expenses'],
        ['other_income', () => Terms.text('Other Income')],
        ['other_expense', 'Other Expense'],
    ],
    BASES: [['', 'Company default'], ['accrual', 'Accrual'], ['cash', 'Cash']],
    COLUMN_CHOICES: [['', 'Total only'], ['month', 'By month'], ['quarter', 'By quarter'], ['year', 'By year']],
    state: null,
    data: null,
    error: '',
    collapsed: new Set(),
    sequence: 0,
    customizeOpen: false,

    // ---- state and requests (pure where it can be) -------------------------

    defaultState(query = {}) {
        const report = Object.prototype.hasOwnProperty.call(this.REPORTS, query.report) ? query.report : 'profit-loss';
        const year = todayISO().slice(0, 4);
        const basis = ['cash', 'accrual'].includes(query.basis) ? query.basis : '';
        const columns = report === 'profit-loss' && ['month', 'quarter', 'year'].includes(query.columns) ? query.columns : '';
        return {
            report,
            basis,
            start_date: query.start_date || `${year}-01-01`,
            end_date: query.end_date || todayISO(),
            as_of: query.as_of || todayISO(),
            columns,
            class_id: /^[1-9][0-9]{0,18}$/.test(String(query.class_id || '')) ? String(query.class_id) : '',
            compare: query.compare === 'prior_year' ? 'prior_year' : '',
            hide_zero: query.hide_zero === 'true' || query.hide_zero === true,
        };
    },

    // The endpoint's query string for the state. Balance Sheet takes an
    // as-of date and no period or column choice (the spec's columns apply
    // to the P&L).
    queryParams(state = this.state) {
        const q = new URLSearchParams();
        if (state.report === 'balance-sheet') {
            q.set('as_of_date', state.as_of);
        } else {
            q.set('start_date', state.start_date);
            q.set('end_date', state.end_date);
            if (state.columns) q.set('columns', state.columns);
            if (state.compare) q.set('compare', state.compare);
        }
        if (state.basis) q.set('basis', state.basis);
        if (state.class_id && state.report === 'profit-loss') q.set('class_id', state.class_id);
        if (state.hide_zero) q.set('hide_zero', 'true');
        return q;
    },

    exportHref(format, state = this.state) {
        const r = this.REPORTS[state.report];
        const path = format === 'xlsx' ? r.xlsx : r.csv;
        return `/api${path}?${this.queryParams(state).toString()}`;
    },

    // Rows of one section, with the headings' open/closed state applied.
    // A heading's children are the rows deeper than it; its total (the same
    // depth) and the next heading close the group, so a collapsed group keeps
    // its heading and total on screen.
    visibleRows(rows, sectionKey, collapsed = this.collapsed) {
        const out = [];
        let hideBelow = null;
        (rows || []).forEach((row, i) => {
            const depth = Number(row.depth || 0);
            if (hideBelow !== null) {
                if (depth > hideBelow) return;
                hideBelow = null;
            }
            const key = `${sectionKey}:${i}`;
            out.push({ row, key });
            if (row.kind === 'heading' && collapsed.has(key)) hideBelow = depth;
        });
        return out;
    },

    // Sections of the statement in print order: [{key, title, rows}].
    sectionsOf(data) {
        if (!data) return [];
        if (!data.groups) {
            return this.PL_SECTIONS.map(([key, title]) => ({ key, title: typeof title === 'function' ? title() : title, rows: (data.tree || {})[key] || [] }));
        }
        const sections = [];
        const groups = data.groups || {};
        for (const side of ['assets', 'liabilities']) {
            (groups[side] || []).forEach((g, i) => sections.push({ key: `${side}-${i}`, title: g.heading, rows: g.tree || [] }));
        }
        sections.push({ key: 'equity', title: Terms.text('Equity'), rows: (data.tree || {}).equity || [] });
        return sections;
    },

    // ---- formatting --------------------------------------------------------

    money(value) {
        if (value === null || value === undefined || value === '') return '';
        const n = Number(value);
        if (!Number.isFinite(n)) return '';
        const body = Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        return n < 0 && Math.abs(n) >= 0.005 ? `(${body})` : body;
    },

    // ---- rendering ---------------------------------------------------------

    drillHref(accountId, state = this.state) {
        const q = new URLSearchParams({ account_id: String(accountId), start_date: state.start_date, end_date: state.end_date });
        if (state.report === 'profit-loss' && state.class_id) q.set('class_id', state.class_id);
        if (state.basis) q.set('basis', state.basis);
        return `#/reports/account-transactions?${q.toString()}`;
    },

    rowHtml(item, sectionKey) {
        const { row, key } = item;
        const depth = Number(row.depth || 0);
        const label = escapeHtml(row.label || row.account_label || row.account_name || '');
        const indent = `padding-left:${(depth * 16) + 4}px`;
        const amount = this.money(row.amount);
        if (row.kind === 'heading') {
            const open = !this.collapsed.has(key);
            return `<tr class="rw-heading" data-group="${escapeHtml(key)}"><td style="${indent}"><button type="button" class="rw-toggle" data-action="toggle-group" data-group="${escapeHtml(key)}" aria-expanded="${open}">${open ? '&#9662;' : '&#9656;'}</button> ${label}</td><td class="num"></td></tr>`;
        }
        if (row.kind === 'total') {
            return `<tr class="rw-total"><td style="${indent}">${label}</td><td class="num">${amount}</td></tr>`;
        }
        const drill = row.account_id ? `<a href="${escapeHtml(this.drillHref(row.account_id))}">${label}</a>` : label;
        return `<tr class="rw-line"><td style="${indent}">${drill}</td><td class="num">${amount}</td></tr>`;
    },

    statementHtml(data, state = this.state) {
        const sections = this.sectionsOf(data);
        const body = sections.map(section => {
            const rows = this.visibleRows(section.rows, section.key).map(item => this.rowHtml(item, section.key)).join('');
            return `<tbody class="rw-section" data-section="${escapeHtml(section.key)}"><tr class="rw-section-title"><th scope="rowgroup" colspan="2">${escapeHtml(Terms.text(section.title))}</th></tr>${rows}</tbody>`;
        }).join('');
        const totals = state.report === 'profit-loss' ? this.plTotalsHtml(data) : this.bsTotalsHtml(data);
        const note = data.basis_note ? `<p class="rw-note">${escapeHtml(data.basis_note)}</p>` : '';
        return `${note}<table class="rw-statement"><thead><tr><th scope="col">Account</th><th scope="col" class="num">${escapeHtml(this.periodLabel(data, state))}</th></tr></thead>${body}<tbody class="rw-totals">${totals}</tbody></table>`;
    },

    periodLabel(data, state) {
        if (state.report === 'balance-sheet') return `As of ${data.as_of_date || state.as_of}`;
        return `${data.start_date || state.start_date} to ${data.end_date || state.end_date}`;
    },

    plTotalsHtml(data) {
        const line = (label, value, cls = 'rw-total') => `<tr class="${cls}"><td>${escapeHtml(label)}</td><td class="num">${this.money(value)}</td></tr>`;
        return [
            line('Gross profit', data.operating_gross_profit),
            line('Net operating income', data.net_operating_income),
            line('Net other income', data.net_other_income),
            line('Net income', Math.round(((data.net_operating_income || 0) + (data.net_other_income || 0)) * 100) / 100, 'rw-grand-total'),
        ].join('');
    },

    bsTotalsHtml(data) {
        const line = (label, value, cls = 'rw-total') => `<tr class="${cls}"><td>${escapeHtml(label)}</td><td class="num">${this.money(value)}</td></tr>`;
        return [
            line('Total assets', data.total_assets, 'rw-grand-total'),
            line('Total liabilities', data.total_liabilities),
            line('Total equity', data.total_equity),
            line('Total liabilities and equity', Math.round(((data.total_liabilities || 0) + (data.total_equity || 0)) * 100) / 100, 'rw-grand-total'),
        ].join('');
    },

    // One column per period, from the server's per-account amounts. Column
    // totals are sums of those amounts, so they tie to the account rows.
    columnGridHtml(data, state = this.state) {
        const columns = data.columns || [];
        const head = columns.map(c => `<th scope="col" class="num">${escapeHtml(c.label || c.key || '')}</th>`).join('');
        const cents = x => Math.round(x * 100) / 100;
        const sectionTotals = {};
        let body = '';
        for (const [key, titleValue] of this.PL_SECTIONS) {
            const title = typeof titleValue === 'function' ? titleValue() : titleValue;
            const accounts = (data.accounts || {})[key] || [];
            const sums = columns.map((_c, i) => cents(accounts.reduce((s, a) => s + Number((a.amounts || [])[i] || 0), 0)));
            sectionTotals[key] = sums;
            const rows = accounts.map(a => {
                const cells = columns.map((_c, i) => `<td class="num">${this.money((a.amounts || [])[i])}</td>`).join('');
                return `<tr class="rw-line"><td><a href="${escapeHtml(this.drillHref(a.account_id, state))}">${escapeHtml(a.account_label || a.account_name || '')}</a></td>${cells}<td class="num">${this.money(a.total)}</td></tr>`;
            }).join('');
            const total = sums.map(v => `<td class="num">${this.money(v)}</td>`).join('');
            const totalAll = cents(sums.reduce((s, v) => s + v, 0));
            body += `<tbody class="rw-section" data-section="${key}"><tr class="rw-section-title"><th scope="rowgroup" colspan="${columns.length + 2}">${escapeHtml(Terms.text(title))}</th></tr>${rows}<tr class="rw-total"><td>Total ${escapeHtml(Terms.text(title))}</td>${total}<td class="num">${this.money(totalAll)}</td></tr></tbody>`;
        }
        const operating = columns.map((_c, i) => cents(sectionTotals.income[i] - sectionTotals.cogs[i] - sectionTotals.expenses[i]));
        const net = columns.map((_c, i) => cents(operating[i] + sectionTotals.other_income[i] - sectionTotals.other_expense[i]));
        const netRow = `<tr class="rw-grand-total"><td>Net income</td>${net.map(v => `<td class="num">${this.money(v)}</td>`).join('')}<td class="num">${this.money(cents(net.reduce((s, v) => s + v, 0)))}</td></tr>`;
        return `<table class="rw-statement rw-grid"><thead><tr><th scope="col">Account</th>${head}<th scope="col" class="num">Total</th></tr></thead>${body}<tbody class="rw-totals">${netRow}</tbody></table>`;
    },

    controlsHtml(state = this.state) {
        const report = Object.entries(this.REPORTS).map(([k, r]) => `<option value="${k}"${k === state.report ? ' selected' : ''}>${escapeHtml(r.label())}</option>`).join('');
        const basis = this.BASES.map(([v, l]) => `<option value="${v}"${v === state.basis ? ' selected' : ''}>${escapeHtml(l)}</option>`).join('');
        const dates = state.report === 'balance-sheet'
            ? `<label>As of <input type="date" id="rw-as-of" value="${escapeHtml(state.as_of)}"></label>`
            : `<label>From <input type="date" id="rw-start" value="${escapeHtml(state.start_date)}"></label><label>To <input type="date" id="rw-end" value="${escapeHtml(state.end_date)}"></label>`;
        const columns = state.report === 'profit-loss'
            ? `<label>Columns <select id="rw-columns">${this.COLUMN_CHOICES.map(([v, l]) => `<option value="${v}"${v === state.columns ? ' selected' : ''}>${escapeHtml(l)}</option>`).join('')}</select></label>`
            : '';
        const custom = this.customizeOpen ? `<div class="rw-customize" id="rw-customize">
                <label>Accounting basis <select id="rw-basis">${basis}</select></label>
                ${state.report === 'profit-loss' ? `<label>${escapeHtml(Terms.text('Class ID'))} <input type="number" min="1" id="rw-class" value="${escapeHtml(state.class_id)}"></label>
                <label>Comparative <select id="rw-compare"><option value="">None</option><option value="prior_year"${state.compare === 'prior_year' ? ' selected' : ''}>Same period last year</option></select></label>` : ''}
                <label class="rw-check"><input type="checkbox" id="rw-hide-zero"${state.hide_zero ? ' checked' : ''}> Hide zero lines</label>
                <p class="rw-muted">${escapeHtml(Terms.text('Customer, vendor, project, location, department, formulas and notes are not yet part of this workspace.'))}</p>
            </div>` : '';
        return `<div class="rw-toolbar" role="toolbar" aria-label="Report settings">
            <label>Report <select id="rw-report">${report}</select></label>
            ${dates}${columns}
            <button type="button" class="btn btn-secondary" aria-expanded="${this.customizeOpen}" onclick="ReportingWorkspace.toggleCustomize()">Customize</button>
            <button type="button" class="btn btn-primary" onclick="ReportingWorkspace.run()">Run Report</button>
        </div>${custom}
        <div class="rw-actions">
            <a class="btn btn-secondary" href="${escapeHtml(this.exportHref('csv', state))}" target="_blank" rel="noopener">Export CSV</a>
            ${this.REPORTS[state.report].xlsx ? `<a class="btn btn-secondary" href="${escapeHtml(this.exportHref('xlsx', state))}" target="_blank" rel="noopener">Export Excel</a>` : ''}
            <button type="button" class="btn btn-secondary" onclick="window.print()">Print</button>
        </div>`;
    },

    paperHtml() {
        if (this.error) return `<div class="rw-error" role="alert">${escapeHtml(this.error)}</div>`;
        if (!this.data) return '<p class="rw-muted">Choose the settings above and run the report.</p>';
        const state = this.state;
        const heading = `<h3 class="rw-title">${escapeHtml(this.REPORTS[state.report].label())}</h3><p class="rw-muted">${escapeHtml(this.periodLabel(this.data, state))}</p>`;
        const body = state.report === 'profit-loss' && state.columns && this.data.columns
            ? this.columnGridHtml(this.data, state)
            : this.statementHtml(this.data, state);
        return `${heading}${body}`;
    },

    // ---- page and actions --------------------------------------------------

    render(query = {}) {
        this.state = this.defaultState(query);
        this.data = null;
        this.error = '';
        this.collapsed = new Set();
        const page = `<div class="page-header"><h2>Financial reports</h2><div class="btn-group"><a href="#/reports" class="btn btn-secondary">Report Center</a></div></div>
            <div class="rw-workspace" id="rw-workspace">
                <div id="rw-controls">${this.controlsHtml()}</div>
                <div class="rw-paper" id="rw-paper">${this.paperHtml()}</div>
            </div>`;
        setTimeout(() => { this.bindPaperActions(); this.run(); }, 0);
        return page;
    },

    bindPaperActions() {
        const paper = document.getElementById('rw-paper');
        if (!paper || paper.dataset.actionsBound) return;
        paper.dataset.actionsBound = 'true';
        paper.addEventListener('click', event => {
            const button = event.target.closest('[data-action="toggle-group"]');
            if (button && paper.contains(button)) this.toggleGroup(button.dataset.group);
        });
    },

    readControls() {
        const val = id => { const el = document.getElementById(id); return el ? el.value : undefined; };
        const s = { ...this.state };
        s.report = val('rw-report') || s.report;
        if (val('rw-start') !== undefined) s.start_date = val('rw-start');
        if (val('rw-end') !== undefined) s.end_date = val('rw-end');
        if (val('rw-as-of') !== undefined) s.as_of = val('rw-as-of');
        if (val('rw-columns') !== undefined) s.columns = val('rw-columns');
        if (val('rw-basis') !== undefined) s.basis = val('rw-basis');
        if (val('rw-class') !== undefined) s.class_id = val('rw-class');
        if (val('rw-compare') !== undefined) s.compare = val('rw-compare');
        const hz = document.getElementById('rw-hide-zero');
        if (hz) s.hide_zero = !!hz.checked;
        if (s.report !== this.state.report) { s.columns = ''; s.compare = ''; }
        return s;
    },

    toggleCustomize() {
        this.customizeOpen = !this.customizeOpen;
        this.state = this.readControls();
        this.refreshControls();
    },

    toggleGroup(key) {
        if (this.collapsed.has(key)) this.collapsed.delete(key);
        else this.collapsed.add(key);
        const paper = document.getElementById('rw-paper');
        if (paper && this.data) paper.innerHTML = this.paperHtml();
    },

    refreshControls() {
        const controls = document.getElementById('rw-controls');
        if (controls) controls.innerHTML = this.controlsHtml();
    },

    async run() {
        if (!this.state) return;
        this.state = this.readControls();
        const state = this.state;
        const sequence = ++this.sequence;
        const nav = App._navSeq;
        const company = Store.get('slowbooks_company') || null;
        this.error = '';
        this.collapsed = new Set();
        this.refreshControls();
        const paper = document.getElementById('rw-paper');
        if (paper) paper.innerHTML = '<p class="rw-muted">Running report…</p>';
        try {
            const data = await API.get(`${this.REPORTS[state.report].endpoint}?${this.queryParams(state).toString()}`);
            if (sequence !== this.sequence || App._overtaken(nav) || company !== (Store.get('slowbooks_company') || null)) return;
            this.data = data;
        } catch (e) {
            if (sequence !== this.sequence) return;
            this.data = null;
            this.error = (e && e.message) || 'The report could not be run.';
        }
        const target = document.getElementById('rw-paper');
        if (target) target.innerHTML = this.paperHtml();
    },
};
