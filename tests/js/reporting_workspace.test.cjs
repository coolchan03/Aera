const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = name => fs.readFileSync(path.join(__dirname, '../../app/static/js', name), 'utf8');
const esc = v => String(v ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');

const plData = {
    start_date: '2025-01-01', end_date: '2025-12-31', basis: 'accrual', basis_note: '',
    tree: {
        income: [
            {kind: 'heading', depth: 0, label: 'Sales <Retail>', account_id: null},
            {kind: 'account', depth: 1, label: 'Online', account_id: 7, amount: 1200.5},
            {kind: 'total', depth: 0, label: 'Total Sales <Retail>', amount: 1200.5},
        ],
        cogs: [], expenses: [
            {kind: 'account', depth: 0, label: 'Rent', account_id: 9, amount: -300},
        ], other_income: [], other_expense: [],
    },
    columns: null,
    operating_gross_profit: 1200.5, net_operating_income: 900.5, net_other_income: -0.001,
    total_operating_income: 1200.5, total_cogs: 0, total_operating_expenses: 300,
};
const columnData = {
    start_date: '2025-01-01', end_date: '2025-06-30',
    columns: [{key: '2025-01', label: 'Jan 2025'}, {key: '2025-02', label: 'Feb 2025'}],
    accounts: {
        income: [{account_id: 7, account_label: '4000 Sales', amounts: [100.1, 50.2], total: 150.3}],
        cogs: [], expenses: [{account_id: 9, account_label: '6000 Rent', amounts: [30, 30], total: 60}],
        other_income: [], other_expense: [],
    },
};
const bsData = {
    as_of_date: '2025-12-31',
    groups: {
        assets: [{heading: 'Current Assets', tree: [
            {kind: 'heading', depth: 0, label: 'Bank', account_id: null},
            {kind: 'account', depth: 1, label: 'Checking', account_id: 3, amount: 5000},
            {kind: 'total', depth: 0, label: 'Total Bank', amount: 5000},
        ]}],
        liabilities: [],
    },
    tree: {equity: [{kind: 'account', depth: 0, label: 'Capital', account_id: 11, amount: 5000}]},
    total_assets: 5000, total_liabilities: 0, total_equity: 5000,
};

function harness({reply} = {}) {
    const requests = [];
    const nodes = {};
    const node = id => nodes[id] || (nodes[id] = {id, value: '', checked: false, innerHTML: ''});
    let company = 'one', nav = 1;
    const ctx = {
        console, URLSearchParams,
        todayISO: () => '2026-12-09',
        escapeHtml: esc,
        Terms: {text: value => value},
        Store: {get: () => company},
        App: {get _navSeq() { return nav; }, _overtaken: n => n !== nav},
        API: {get: async p => { requests.push(p); return reply ? reply(p) : plData; }},
        document: {getElementById: id => nodes[id] || null},
        window: {print() {}},
        setTimeout: () => 0,
    };
    vm.createContext(ctx);
    vm.runInContext(read('reporting_workspace.js') + '\nthis.rw = ReportingWorkspace;', ctx);
    return {rw: ctx.rw, requests, node, nodes, setCompany: c => company = c, setNav: n => nav = n};
}

test('P&L query carries the period, basis, columns and class; Balance Sheet takes an as-of date', () => {
    const {rw} = harness();
    const pl = rw.queryParams({report: 'profit-loss', start_date: '2025-01-01', end_date: '2025-06-30', as_of: '', basis: 'cash', columns: 'month', compare: 'prior_year', class_id: '4', hide_zero: true});
    assert.equal(pl.get('start_date'), '2025-01-01');
    assert.equal(pl.get('end_date'), '2025-06-30');
    assert.equal(pl.get('basis'), 'cash');
    assert.equal(pl.get('columns'), 'month');
    assert.equal(pl.get('compare'), 'prior_year');
    assert.equal(pl.get('class_id'), '4');
    assert.equal(pl.get('hide_zero'), 'true');
    const bs = rw.queryParams({report: 'balance-sheet', as_of: '2025-12-31', basis: '', columns: 'month', class_id: '4', start_date: '2025-01-01', end_date: '2025-12-31'});
    assert.equal(bs.get('as_of_date'), '2025-12-31');
    assert.equal(bs.has('start_date'), false);
    assert.equal(bs.has('columns'), false);
    assert.equal(bs.has('class_id'), false);
});

test('defaults: unknown report falls back to P&L, bad class id is dropped, year starts Jan 1', () => {
    const {rw} = harness();
    const s = rw.defaultState({report: 'nope', class_id: 'abc', columns: 'month', basis: 'weird'});
    assert.equal(s.report, 'profit-loss');
    assert.equal(s.class_id, '');
    assert.equal(s.columns, 'month');
    assert.equal(s.basis, '');
    assert.equal(s.start_date, '2026-01-01');
    assert.equal(s.end_date, '2026-12-09');
    const bs = rw.defaultState({report: 'balance-sheet', columns: 'year'});
    assert.equal(bs.columns, '');
});

test('export links use the report endpoints, not the screen', () => {
    const {rw} = harness();
    rw.state = rw.defaultState({report: 'profit-loss', start_date: '2025-01-01', end_date: '2025-12-31'});
    assert.match(rw.exportHref('csv'), /^\/api\/reports\/profit-loss\/csv\?/);
    assert.match(rw.exportHref('xlsx'), /^\/api\/reports\/profit-loss\/xlsx\?/);
    rw.state = rw.defaultState({report: 'balance-sheet', as_of: '2025-12-31'});
    assert.match(rw.exportHref('csv'), /^\/api\/reports\/balance-sheet\/csv\?as_of_date=2025-12-31/);
});

test('collapsing a heading hides its deeper rows and keeps its total on screen', () => {
    const {rw} = harness();
    const rows = plData.tree.income;
    const open = rw.visibleRows(rows, 'income', new Set());
    assert.equal(open.length, 3);
    const closed = rw.visibleRows(rows, 'income', new Set(['income:0']));
    // compare as JSON: arrays built inside the vm context are another realm's
    assert.equal(JSON.stringify(closed.map(i => i.row.kind)), JSON.stringify(['heading', 'total']));
});

test('money: thousands separators, negatives in parentheses, blanks for missing values', () => {
    const {rw} = harness();
    assert.equal(rw.money(1200.5), '1,200.50');
    assert.equal(rw.money(-300), '(300.00)');
    assert.equal(rw.money(-0.001), '0.00');
    assert.equal(rw.money(null), '');
    assert.equal(rw.money('x'), '');
});

test('statement: P&L sections in print order, indentation, drill links, totals and escaping', () => {
    const {rw} = harness();
    rw.state = rw.defaultState({report: 'profit-loss', start_date: '2025-01-01', end_date: '2025-12-31', class_id: '4'});
    const html = rw.statementHtml(plData, rw.state);
    assert.ok(html.indexOf('Revenue') < html.indexOf('Expenses'));
    assert.ok(html.indexOf('Expenses') < html.indexOf('Other Income'));
    assert.match(html, /padding-left:20px/);
    assert.match(html, /href="#\/reports\/account-transactions\?account_id=7&amp;start_date=2025-01-01&amp;end_date=2025-12-31&amp;class_id=4"/);
    assert.match(html, /<tr class="rw-total"><td style="padding-left:4px">Total Sales &lt;Retail&gt;<\/td><td class="num">1,200.50<\/td><\/tr>/);
    assert.match(html, /Sales &lt;Retail&gt;/);
    assert.doesNotMatch(html, /<Retail>/);
    assert.match(html, /<td class="num">\(300.00\)<\/td>/);
    assert.match(html, /Net income<\/td><td class="num">900.50<\/td>/);
});

test('statement: balance sheet groups and totals, with equity', () => {
    const {rw} = harness();
    rw.state = rw.defaultState({report: 'balance-sheet', as_of: '2025-12-31'});
    const html = rw.statementHtml(bsData, rw.state);
    assert.match(html, /Current Assets/);
    assert.match(html, /Checking/);
    assert.match(html, /Total assets<\/td><td class="num">5,000.00/);
    assert.match(html, /Total liabilities and equity<\/td><td class="num">5,000.00/);
});

test('columns: each account sums to its total, section totals and net income tie across periods', () => {
    const {rw} = harness();
    rw.state = rw.defaultState({report: 'profit-loss', start_date: '2025-01-01', end_date: '2025-06-30', columns: 'month'});
    const html = rw.columnGridHtml(columnData, rw.state);
    assert.match(html, /<th scope="col" class="num">Jan 2025<\/th><th scope="col" class="num">Feb 2025<\/th><th scope="col" class="num">Total<\/th>/);
    assert.match(html, /<td class="num">100.10<\/td><td class="num">50.20<\/td><td class="num">150.30<\/td>/);
    // Net income per column: income 150.30 less rent 60 in total; Jan 100.10-30, Feb 50.20-30
    assert.match(html, /Net income<\/td><td class="num">70.10<\/td><td class="num">20.20<\/td><td class="num">90.30<\/td>/);
});

test('run loads the endpoint for the current settings and shows the statement', async () => {
    const {rw, requests, nodes} = harness();
    nodes['rw-paper'] = {innerHTML: ''};
    nodes['rw-controls'] = {innerHTML: ''};
    rw.state = rw.defaultState({report: 'profit-loss', start_date: '2025-01-01', end_date: '2025-12-31'});
    await rw.run();
    assert.equal(requests.length, 1);
    assert.match(requests[0], /^\/reports\/profit-loss\?start_date=2025-01-01&end_date=2025-12-31/);
    assert.match(nodes['rw-paper'].innerHTML, /Profit &amp; Loss|Profit & Loss|Revenue/);
});

test('run shows the server message when the report fails', async () => {
    const {rw, nodes} = harness({reply: async () => { throw new Error('Choose a valid period.'); }});
    nodes['rw-paper'] = {innerHTML: ''};
    nodes['rw-controls'] = {innerHTML: ''};
    rw.state = rw.defaultState({report: 'profit-loss'});
    await rw.run();
    assert.match(nodes['rw-paper'].innerHTML, /role="alert">Choose a valid period\./);
});

test('a slow response for an earlier run does not overwrite a newer one', async () => {
    let resolveFirst;
    let calls = 0;
    const first = {...plData, start_date: 'FIRST'};
    const second = {...plData, start_date: 'SECOND'};
    const {rw, nodes} = harness({reply: () => { calls++; return calls === 1 ? new Promise(r => { resolveFirst = () => r(first); }) : Promise.resolve(second); }});
    nodes['rw-paper'] = {innerHTML: ''};
    nodes['rw-controls'] = {innerHTML: ''};
    rw.state = rw.defaultState({report: 'profit-loss'});
    const a = rw.run();
    const b = rw.run();
    await b;
    resolveFirst();
    await a;
    assert.equal(rw.data.start_date, 'SECOND');
});

test('toggleGroup flips the group and redraws the statement', () => {
    const {rw, nodes} = harness();
    nodes['rw-paper'] = {innerHTML: ''};
    rw.state = rw.defaultState({report: 'profit-loss'});
    rw.data = plData;
    rw.toggleGroup('income:0');
    assert.ok(rw.collapsed.has('income:0'));
    assert.doesNotMatch(nodes['rw-paper'].innerHTML, /Online/);
    rw.toggleGroup('income:0');
    assert.match(nodes['rw-paper'].innerHTML, /Online/);
});
