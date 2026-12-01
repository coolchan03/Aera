// Exercise actual report view parameter restoration and grid/export wiring.
const fs = require('fs'), vm = require('vm');
const calls = { requests: [], hints: [] };
const by = process.argv[3] || 'year';
const column = { key: '2024-01-01_2024-12-31', name: '2024', start_date: '2024-01-01', end_date: '2024-12-31' };
const ctx = {
    console, URLSearchParams, setTimeout, clearTimeout,
    window: {}, document: { addEventListener() {} },
    location: { hash: '#/reports/profit-loss' }, history: { replaceState() {} },
    App: { settings: {} }, $: () => null, T: s => s,
    Terms: { text: s => s, isNonprofit: () => false, isConstruction: () => false },
    escapeHtml: s => String(s ?? ''), hint: (text, label) => { calls.hints.push({text, label}); return ''; },
    API: { get: async url => { calls.requests.push(url); return { start_date: '2024-01-01', end_date: '2024-12-31', basis: 'cash', columns: [column], accounts: {}, tree: {} }; } },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8') + '\nthis.ReportsPage = ReportsPage;', ctx);
const report = ctx.ReportsPage;
report.defaultPeriod = () => 'this_year';
report.openPeriodModal = async (_title, _period, _render, _dates, _asOf, options) => { calls.options = options; };
report._cmpSync = () => {};
report._exportButtons = (_view, qs) => { calls.exportQuery = qs; return ''; };
report._pivotGrid = spec => { calls.grid = { title: spec.title, noun: spec.noun, columns: spec.columns, drill: spec.drill({ account_id: 42, account_name: 'Service income' }, column) }; return '<table></table>'; };
(async () => {
    await report.profitLoss({ columns: by, basis: 'cash' });
    calls.html = await report._plByPeriod({ start: '2024-01-01', end: '2024-12-31' }, { columns: by, basis: 'cash' });
    console.log(JSON.stringify(calls));
})();
