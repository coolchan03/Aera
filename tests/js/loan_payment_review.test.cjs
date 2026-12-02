const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const script = name => fs.readFileSync(path.join(__dirname, '../../app/static/js', name), 'utf8');
const banking = script('banking.js');
const hints = script('hint.js');
const accounts = {
    principal_accounts: [{ id: 9, name: 'Term loan & line', account_number: '2200' }],
    expense_accounts: [
        { id: 10, name: 'Interest', account_number: '6500' },
        { id: 12, name: 'Fees', account_number: '6510' },
    ],
    escrow_accounts: [{ id: 11, name: 'Escrow', account_number: null }],
};
const payment = {
    account_id: 1,
    statement_date: '2026-09-15',
    payment_amount: '600.00',
    principal_account_id: 9,
    interest_account_id: 10,
    interest_amount: '60.00',
    fee_account_id: null,
    fee_amount: '0.00',
    escrow_account_id: 11,
    escrow_amount: '40.00',
    class_id: 4,
    job_id: 5,
    vendor_id: null,
    payee: null,
    memo: 'Loan invoice',
};
const preview = {
    statement_id: 7, account_id: 1, account_name: 'Operating checking',
    statement_date: '2026-09-15', payment_amount: '600.00', principal_amount: '500.00',
    interest_amount: '60.00', fee_amount: '0.00', escrow_amount: '40.00',
    allocations: [
        { component: 'principal', label: 'Principal', account_id: 9, account_name: 'Term loan & line', amount: '500.00' },
        { component: 'interest', label: 'Interest', account_id: 10, account_name: 'Interest', amount: '60.00' },
        { component: 'escrow', label: 'Escrow', account_id: 11, account_name: 'Escrow', amount: '40.00' },
    ],
};
const endpoint = '/banking/transactions/7/loan-payment';
const tick = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
    return { promise, resolve, reject };
}

function harness() {
    let company = 'company-a';
    let modal;
    let onClose;
    let keys = 0;
    const requests = [];
    const toasts = [];
    const removed = [];
    const pageFields = new Map();
    const scheduled = [];
    const document = {
        getElementById(id) { return modal?.fields.get(id) || pageFields.get(id) || null; },
        activeElement: null,
    };
    const createField = (id, attrs = {}) => ({
        id, value: attrs.value || '', disabled: 'disabled' in attrs, hidden: 'hidden' in attrs,
        textContent: '', innerHTML: '',
        focus() { document.activeElement = this; },
        querySelector(selector) { return this.fields.get(selector.slice(1)) || null; },
        setAttribute(key, value) { attrs[key] = value; },
        removeAttribute(key) { delete attrs[key]; },
    });
    const location = { hash: '#/banking/1' };
    const context = {
        window: { localStorage: { getItem: () => company } },
        document,
        location,
        setTimeout: callback => scheduled.push(callback),
        escapeHtml: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
        formatDate: value => value,
        formatCurrency: value => '$' + Number(value).toFixed(2),
        AccountQuickAdd: { picker: html => html, register() {} },
        T: s => s,
        focusFor: field => field.focus(),
        _byKeyboard: () => true,
        App: { parseHash: hash => ({ path: hash.slice(1) }), isLocked: () => false, requestKey: () => `key-${++keys}` },
        API: {
            request(method, route, body) {
                const response = deferred();
                requests.push({ method, route, body: JSON.parse(JSON.stringify(body)), response });
                return response.promise;
            },
            get(route) {
                const response = deferred();
                requests.push({ method: 'GET', route, response });
                return response.promise;
            },
            post(route, body, options, headers) {
                const response = deferred();
                requests.push({ method: 'POST', route, body: JSON.parse(JSON.stringify(body)), options, headers, response });
                return response.promise;
            },
        },
        openModal(title, html, opts) {
            onClose = opts?.onClose;
            const fields = new Map();
            for (const [, tag] of html.matchAll(/(<[a-z][^>]*>)/g)) {
                const id = tag.match(/\bid="([^"]+)"/)?.[1];
                if (!id) continue;
                const attrs = {};
                const value = tag.match(/\bvalue="([^"]*)"/)?.[1];
                if (value !== undefined) attrs.value = value;
                for (const name of ['disabled', 'hidden']) {
                    if (new RegExp(`\\s${name}(?=[\\s>])`).test(tag)) attrs[name] = true;
                }
                fields.set(id, createField(id, attrs));
            }
            const form = fields.get('loan-payment-form');
            if (form) form.fields = fields;
            fields.set('modal-overlay', { classList: { contains: () => false } });
            modal = { title, html, fields };
        },
        closeModal() { modal = null; onClose?.(); onClose = null; },
        toast: message => toasts.push(message),
    };
    vm.createContext(context);
    vm.runInContext(hints, context);
    vm.runInContext(banking + '\nthis.BankingPage = BankingPage;', context);
    const page = context.BankingPage;
    const line = { id: 7, bank_account_id: 3, date: '2026-09-15', amount: '-600.00', match_status: 'unmatched' };
    page._ctx = { accountId: 1, feedId: 3, kind: 'bank', accountName: 'Operating checking', company: 'company-a' };
    page._reviewLines = { 7: line };
    page._dropReviewRow = (...args) => removed.push(args);
    for (const [key, value] of Object.entries({ class: '4', job: '5', vendor: '', memo: ' Loan invoice ' })) {
        pageFields.set(`rv-${key}-7`, { value });
    }

    const field = name => document.getElementById(`loan-payment-${name}`);
    const set = (name, value) => {
        field(name).value = value;
        page.loanPaymentChanged(field('form'));
    };
    return {
        page, line, location, requests, toasts, removed, field, set, document, pageFields,
        get modal() { return modal; },
        switchCompany: () => { company = 'company-b'; },
        close: context.closeModal,
        open: () => page.showLoanPayment(7, 1),
        load() { requests.at(-1).response.resolve(accounts); return tick(); },
        preview() { return page.previewLoanPayment({ preventDefault() {}, currentTarget: field('form') }); },
        record() { return page.recordLoanPayment(field('form')); },
        savePicks() {
            const saving = page.setPicks(7);
            scheduled.shift()();
            return saving;
        },
        fill() {
            set('principal-account', '9');
            set('interest-amount', '60');
            set('interest-account', '10');
            set('escrow-amount', '40.0');
            set('escrow-account', '11');
        },
    };
}

async function ready() {
    const h = harness();
    h.open();
    await h.load();
    h.fill();
    return h;
}

async function approve(h) {
    const pending = h.preview();
    await tick();
    h.requests.at(-1).response.resolve(preview);
    await pending;
}

test('only an unmatched bank withdrawal exposes the loan action', () => {
    const h = harness();
    const deposits = { ...h.line, id: 8, amount: '600.00' };
    const zero = { ...h.line, id: 9, amount: '0.00' };
    const matched = { ...h.line, id: 10, match_status: 'added' };
    const lines = [h.line, deposits, zero, matched];
    const html = h.page._reviewPanel(lines, 3, 1, 'bank');
    assert.deepEqual([...html.matchAll(/showLoanPayment\((\d+), 1\)/g)].map(m => m[1]), ['7']);
    assert.doesNotMatch(h.page._reviewPanel(lines, 3, 1, 'credit_card'), /showLoanPayment/);
    h.page._ctx.kind = 'credit_card';
    h.open();
    assert.equal(h.requests.length, 0);
});

test('preview waits for category saves and sends fixed statement values and review picks', async () => {
    const h = await ready();
    const { html } = h.modal;
    assert.match(html, /lender statement/i);
    assert.match(html, /interest.*servicing fees.*expenses/i);
    assert.match(html, /escrow.*asset/i);
    assert.match(html, /Operating checking/);
    assert.match(html, /2026-09-15/);
    assert.match(html, /\$600\.00/);
    for (const field of ['principal-account', 'interest-account', 'interest-amount', 'fee-account', 'fee-amount', 'escrow-account', 'escrow-amount']) {
        assert.match(html, new RegExp(`<label for="loan-payment-${field}"`));
    }
    assert.match(h.field('principal-account').innerHTML, /Term loan &amp; line/);
    assert.doesNotMatch(h.field('principal-account').innerHTML, /Interest|Fees|Escrow/);
    assert.equal(h.field('record').disabled, true);
    await h.record();
    assert.deepEqual(h.requests.map(r => r.route), ['/banking/loan-payment-accounts']);

    const categorySave = deferred();
    h.page._pendingCategories.add(categorySave.promise);
    const pending = h.preview();
    await tick();
    assert.equal(h.requests.length, 1);
    categorySave.resolve();
    await tick();
    const [request] = h.requests.slice(1);
    assert.equal(request.route, endpoint + '/preview');
    assert.deepEqual(request.body, payment);
    request.response.resolve(preview);
    await pending;
    assert.match(h.field('allocation').innerHTML, /Term loan &amp; line/);
    assert.match(h.field('allocation').innerHTML, /\$500\.00/);
    assert.equal(h.field('record').disabled, false);
    assert.equal(h.requests.length, 2);
});

test('edits invalidate both a displayed preview and an in-flight preview', async () => {
    const h = await ready();
    await approve(h);
    h.set('fee-amount', '1');
    assert.equal(h.field('record').disabled, true);
    assert.equal(h.field('allocation').innerHTML, '');
    await h.record();
    assert.equal(h.requests.length, 2);
    h.set('fee-account', '12');
    const pending = h.preview();
    await tick();
    h.set('fee-amount', '2');
    h.requests.at(-1).response.resolve(preview);
    await pending;
    assert.equal(h.field('record').disabled, true);
    assert.equal(h.field('allocation').innerHTML, '');
});

test('posting retries an approved body with its original key and guards concurrent clicks', async () => {
    const h = await ready();
    await approve(h);
    const pending = h.record();
    await h.record();
    await tick();
    const first = h.requests[2];
    assert.equal(h.requests.length, 3);
    assert.equal(first.route, endpoint);
    assert.deepEqual(first.body, payment);
    assert.equal(first.headers['Idempotency-Key'], 'key-1');
    first.response.reject(new Error('Connection lost'));
    await pending;
    assert.match(h.field('error').textContent, /Connection lost/);
    assert.equal(h.field('interest-amount').value, '60');
    assert.equal(h.field('record').disabled, false);
    const retry = h.record();
    await tick();
    const second = h.requests[3];
    assert.equal(second.headers['Idempotency-Key'], first.headers['Idempotency-Key']);
    assert.deepEqual(second.body, first.body);
    second.response.resolve({ id: 7, date: '2026-09-15', match_status: 'added', transaction_id: 18 });
    await retry;
    assert.equal(h.modal, null);
    assert.deepEqual(h.removed, [[7, 1]]);
    assert.match(h.toasts[0], /Loan payment recorded/);
});

test('a late preview cannot populate a replacement modal for the same statement', async () => {
    const h = await ready();
    const pending = h.preview();
    await tick();
    const old = h.requests.at(-1);
    h.close();
    h.open();
    await h.load();
    old.response.resolve(preview);
    await pending;
    assert.equal(h.field('allocation').innerHTML, '');
    assert.equal(h.field('record').disabled, true);
});

test('switching companies while saves are pending blocks a record request', async () => {
    const h = await ready();
    await approve(h);
    const categorySave = deferred();
    h.page._pendingCategories.add(categorySave.promise);
    const pending = h.record();
    h.switchCompany();
    categorySave.resolve();
    await pending;
    assert.equal(h.requests.length, 2);
});

test('an old company’s cached review row cannot open a loan dialog after switching', () => {
    const h = harness();
    h.switchCompany();
    h.open();
    assert.equal(h.requests.length, 0);
    assert.equal(h.modal, undefined);
});

test('a statement edited while category saves are pending cannot be previewed', async () => {
    const h = await ready();
    const categorySave = deferred();
    h.page._pendingCategories.add(categorySave.promise);
    const pending = h.preview();
    h.line.amount = '-601.00';
    categorySave.resolve();
    await pending;
    assert.equal(h.requests.length, 1);
    assert.equal(h.field('record').disabled, true);
});

test('a late record result cannot close a different modal or update its register', async () => {
    const h = await ready();
    await approve(h);
    const pending = h.record();
    await tick();
    const old = h.requests.at(-1);
    h.close();
    h.open();
    await h.load();
    old.response.resolve({ id: 7, date: '2026-09-15', match_status: 'added', transaction_id: 18 });
    await pending;
    assert.ok(h.modal);
    assert.deepEqual(h.removed, []);
    assert.deepEqual(h.toasts, []);
});

test('an invalid preview leaves the error and edited values available for correction', async () => {
    const h = await ready();
    h.set('interest-amount', '660');
    const pending = h.preview();
    await tick();
    h.requests.at(-1).response.reject(new Error('The allocations exceed the statement payment'));
    await pending;
    assert.match(h.field('error').textContent, /exceed the statement payment/);
    assert.equal(h.field('interest-amount').value, '660');
    assert.equal(h.field('record').disabled, true);
    assert.equal(h.document.activeElement, h.field('error'));
});

test('cleared class and memo remain cleared when the pending review save fails', async () => {
    const h = await ready();
    Object.assign(h.line, { pick_class_id: 4, pick_memo: 'Old memo' });
    h.pageFields.get('rv-class-7').value = '';
    h.pageFields.get('rv-memo-7').value = ' ';
    const saving = h.savePicks();
    const pending = h.preview();
    await tick();
    const patch = h.requests.at(-1);
    assert.equal(patch.method, 'PATCH');
    assert.equal(patch.body.class_id, null);
    assert.equal(patch.body.memo, null);
    patch.response.reject(new Error('Review save failed'));
    await saving;
    await tick();
    const allocation = h.requests.at(-1);
    assert.equal(allocation.route, endpoint + '/preview');
    assert.equal(allocation.body.class_id, null);
    assert.equal(allocation.body.memo, null);
    assert.equal(h.line.pick_class_id, 4);
    assert.equal(h.line.pick_memo, 'Old memo');
    allocation.response.resolve(preview);
    await pending;

    const record = h.record();
    await tick();
    const posting = h.requests.at(-1);
    assert.equal(posting.route, endpoint);
    assert.equal(posting.body.class_id, null);
    assert.equal(posting.body.memo, null);
    posting.response.resolve({ id: 7, date: '2026-09-15', match_status: 'added', transaction_id: 18 });
    await record;
});

test('changing a typed payee to a vendor clears the old payee in the approved request', async () => {
    const h = await ready();
    h.page._setVendors([{ id: 12, name: 'Known lender' }]);
    h.line.pick_payee = 'Typed lender';
    const name = { value: ' Typed lender ' };
    h.pageFields.set('rv-vendor-7', name);
    await approve(h);
    const typed = h.requests.at(-1).body;

    name.value = 'Known lender';
    await approve(h);
    const vendor = h.requests.at(-1).body;
    assert.equal(vendor.payee, null);
    assert.equal(vendor.vendor_id, 12);
    assert.equal(typed.payee, 'Typed lender');
    assert.equal(typed.vendor_id, null);
});

test('dimensions whose controls are absent can inherit the saved row choices', async () => {
    const h = await ready();
    Object.assign(h.line, { pick_job_id: 5, pick_customer_id: 6 });
    h.pageFields.delete('rv-job-7');
    await approve(h);
    const body = h.requests.at(-1).body;
    assert.equal(Object.hasOwn(body, 'job_id'), false);
    assert.equal(Object.hasOwn(body, 'customer_id'), false);
    assert.equal(body.class_id, 4);
});
