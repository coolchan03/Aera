// Regression probes execute the real report module with controlled UI/HTTP timing.
const assert = require('node:assert/strict'), fs = require('fs'), vm = require('vm');
const which = process.argv[3];
const calls = { opened: [], writes: [], refresh: 0, modals: 0, centers: 0 };
const saved = { id: 7, name: 'Disclosures', report_type: 'financial_statements', parameters: {
    period: 'this_year', start_date: '2024-01-01', end_date: '2024-12-31', basis: 'cash', notes: 'A',
} };
const nodes = new Map();
let visible = true;
const element = id => { if (!nodes.has(id)) nodes.set(id, { disabled: false, textContent: '', classList: { contains: () => !visible } }); return nodes.get(id); };
const escapeHtml = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const ctx = { console, URLSearchParams, setTimeout, clearTimeout,
    window: { open: url => calls.opened.push(url) }, document: { addEventListener() {}, getElementById: element },
    location: { hash: '#/reports/financial-statements' }, history: { replaceState() {} },
    App: { settings: {}, _navSeq: 1 }, $: s => element(s.replace('#', '')), T: s => s,
    Terms: { text: s => s, isNonprofit: () => false, isConstruction: () => false },
    escapeHtml, hint: () => '', toast() {}, prompt: () => 'Disclosures copy',
    API: { get: async () => saved,
        put: async (url, body) => { calls.writes.push(body); return { ...saved, ...body }; },
        post: async (url, body) => { calls.writes.push(body); return { ...body, id: 8 }; },
    },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8') + '\nthis.ReportsPage = ReportsPage;', ctx);
const report = ctx.ReportsPage;
report.defaultPeriod = () => 'this_year';
report._addressReportCenter = () => { calls.centers++; };
report._liveShown = () => visible;
report.openPeriodModal = async (_title, _period, load, _label, _asOf, options) => {
    calls.modals++; calls.options = options;
    const render = async () => { calls.html = await load('custom', { start: '2024-01-01', end: '2024-12-31' }, options.params); };
    report._live = { view: 'financial-statements', params: options.params, render };
    await render();
};
report.refresh = async () => { calls.refresh++; if (report._live.render) await report._live.render(); };
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
(async () => {
    if (which === 'address-reopen') {
        await report.financialStatementsPdf({ template_id: 7, start_date: '2022-01-01', end_date: '2023-12-31' });
        assert.equal(calls.options.prefill.start_date, '2022-01-01');
        assert.ok(!Object.hasOwn(calls.options.prefill, 'period'), 'addressed custom dates must not restore an old preset');
        assert.ok(!Object.hasOwn(calls.options.params, 'basis'), 'omitted basis in an addressed view means Company default');
    } else if (which === 'input-allowlist') {
        saved.parameters.as_of_date = '" data-inert-probe="1';
        saved.parameters.unrelated = 'template junk';
        await report.financialStatementsPdf({ template_id: 7, as_of_date: '" data-inert-probe="2', unrelated: 'URL junk' });
        for (const key of ['as_of_date', 'unrelated', 'notes']) assert.ok(!Object.hasOwn(calls.options.prefill, key), key);
        assert.deepEqual(Object.keys(calls.options.prefill).sort(), ['basis', 'end_date', 'period', 'start_date']);
    } else if (which.startsWith('stale-get')) {
        const old = deferred(); ctx.API.get = () => old.promise;
        const opening = report.openView('financial-statements', { template_id: 7 });
        ctx.App._navSeq++; visible = false;
        if (which === 'stale-get-error') old.reject(new Error('obsolete fetch failure'));
        else old.resolve(saved);
        await opening;
        assert.equal(calls.modals, 0, 'obsolete fetch must not open a report');
        assert.equal(calls.centers, 0, 'obsolete result must not reset the new address');
    } else if (which === 'newer-template-wins') {
        const old = deferred(); ctx.API.get = url => url.endsWith('/7') ? old.promise : Promise.resolve({ ...saved, id: 8 });
        const first = report.financialStatementsPdf({ template_id: 7 });
        await report.financialStatementsPdf({ template_id: 8 });
        old.resolve(saved); await first;
        assert.equal(report._statementPack.id, 8);
        assert.equal(calls.modals, 1);
    } else if (which === 'leading-newline') {
        saved.parameters.notes = '\n1. First paragraph\n\nSecond paragraph';
        await report.financialStatementsPdf({ template_id: 7 });
        console.log(JSON.stringify({ html: calls.html, expected: saved.parameters.notes }));
        return;
    } else {
        await report.financialStatementsPdf({ template_id: 7 });
        if (which === 'basis-clear') {
            delete calls.options.params.basis;
            await report.saveStatementTemplate(false);
            assert.ok(!Object.hasOwn(calls.writes[0].parameters, 'basis'));
        } else if (which === 'unicode-boundary') {
            report.statementNotesChanged('a'.repeat(7999) + '😀');
            await report.saveStatementTemplate(false);
            assert.equal(calls.writes.length, 1, '8000 Unicode code points must pass like the API');
        } else {
            const pending = deferred(); ctx.API.put = () => pending.promise;
            report.statementNotesChanged('B');
            const saving = report.saveStatementTemplate(false);
            const before = calls.refresh;
            if (which === 'save-blocks-export') {
                report.statementNotesChanged('A');
                report.openStatementPack('pdf');
                assert.equal(calls.opened.length, 0, 'export cannot race the pending save');
                assert.equal(element('statement-pack-pdf').disabled, true);
            } else if (which === 'save-after-close') {
                visible = false;
            } else if (which === 'save-after-navigation') {
                ctx.App._navSeq++; report._live = { view: 'profit-loss' };
            } else throw new Error('Unknown scenario: ' + which);
            pending.resolve({ ...saved, parameters: { ...saved.parameters, notes: 'B' } });
            await saving;
            if (which !== 'save-blocks-export') assert.equal(calls.refresh, before, 'save must not refresh a hidden or different report');
            else {
                assert.equal(report._statementPack.notes, 'A', 'text typed during save remains a draft');
                assert.equal(element('statement-pack-pdf').disabled, true);
            }
        }
    }
    console.log(JSON.stringify({ scenario: which, result: 'passed' }));
})().catch(error => { console.error(error); process.exitCode = 1; });
