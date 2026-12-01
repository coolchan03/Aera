// Actual report module at browser boundaries; not a DOM/visual acceptance test.
const assert = require('node:assert/strict'), fs = require('fs'), vm = require('vm');
const calls = { opened: [], saved: [], routes: [], messages: [] };
const note = "1. Debt\nLender's & <script>notes</script>";
const saved = { id: 7, name: 'Disclosures', report_type: 'financial_statements', parameters: { period: 'custom', start_date: '2024-01-01', end_date: '2024-12-31', basis: 'cash', notes: note } };
const nodes = new Map();
function element(id) { if (!nodes.has(id)) nodes.set(id, { disabled: false, textContent: '' }); return nodes.get(id); }
const escapeHtml = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const ctx = {
    console, URLSearchParams, setTimeout, clearTimeout, Number,
    window: { open: (url) => calls.opened.push(url) },
    document: { addEventListener() {}, getElementById: element },
    location: { hash: '#/reports/financial-statements' }, history: { replaceState() {} },
    App: { settings: {}, _navSeq: 1, navigate: async url => calls.routes.push(url) },
    $: selector => element(selector.replace('#', '')), T: s => s,
    Terms: { text: s => s, isNonprofit: () => false, isConstruction: () => false },
    escapeHtml, hint: () => '', toast: (...args) => calls.messages.push(args), prompt: () => 'New disclosures',
    API: {
        get: async url => url === '/saved-reports' ? [saved] : saved,
        post: async (url, body) => { calls.saved.push({ method: 'POST', url, body }); return { ...body, id: 8 }; },
        put: async (url, body) => { calls.saved.push({ method: 'PUT', url, body }); return { ...saved, ...body }; },
    },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8') + '\nthis.ReportsPage = ReportsPage;', ctx);
const report = ctx.ReportsPage;
report.defaultPeriod = () => 'this_year';
let render;
report.openPeriodModal = async (_title, _period, load, _dates, _asOf, options) => {
    calls.options = options;
    render = () => load('custom', { start: '2024-01-01', end: '2024-12-31' }, options.params);
    report._live = { view: 'financial-statements', params: options.params, render };
    calls.html = await render();
};
report.refresh = async () => { calls.html = await render(); };
report._liveShown = () => true;
(async () => {
    await report.financialStatementsPdf({ template_id: '7' });
    assert.equal(calls.options.params.basis, 'cash');
    assert.equal(calls.options.params.template_id, 7);
    assert.ok(!Object.hasOwn(calls.options.params, 'notes'));
    assert.ok(!Object.hasOwn(calls.options.prefill, 'notes'));
    assert.equal(calls.opened.length, 0, 'editing must not automatically open a PDF');
    assert.ok(calls.html.includes('for="statement-notes"'));
    assert.ok(calls.html.includes(escapeHtml(note)));
    assert.ok(!calls.html.includes('<script>notes</script>'));
    report.openStatementPack('pdf');
    assert.equal(calls.opened.length, 1);
    const firstUrl = new URLSearchParams(calls.opened[0].split('?')[1]);
    assert.equal(firstUrl.get('template_id'), '7');
    assert.equal(firstUrl.get('basis'), 'cash');
    assert.ok(!firstUrl.has('notes'));
    report.statementNotesChanged('Edited policy');
    report.openStatementPack('print');
    assert.equal(calls.opened.length, 1, 'unsaved notes must not silently export stale text');
    await report.refresh();
    assert.ok(calls.html.includes('Edited policy'), 'date/basis rerenders retain draft text');
    await report.saveStatementTemplate(false);
    assert.equal(calls.saved[0].method, 'PUT');
    assert.equal(calls.saved[0].url, '/saved-reports/7');
    assert.equal(calls.saved[0].body.parameters.notes, 'Edited policy');
    assert.equal(calls.saved[0].body.parameters.basis, 'cash');
    report.openStatementPack('print');
    assert.equal(calls.opened.length, 2);
    assert.ok(calls.opened[1].startsWith('/api/reports/financial-statements/print?'));
    await report.saveStatementTemplate(true);
    assert.equal(calls.saved[1].method, 'POST');
    assert.equal(calls.saved[1].body.report_type, 'financial_statements');
    await report.openSaved(7);
    assert.ok(calls.routes.at(-1).includes('template_id=7'));
    assert.ok(!calls.routes.at(-1).includes('notes='));
    assert.ok(!calls.routes.at(-1).includes('Lender'));
    console.log(JSON.stringify({ assertions: 'passed', ...calls }));
})().catch(error => { console.error(error); process.exitCode = 1; });
