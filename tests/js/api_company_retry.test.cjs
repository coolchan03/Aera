// A closing-date retry belongs to the company that received the first attempt.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

function environment(company) {
    const requests = [];
    let selected = company;
    let release;
    let entered;
    const promptEntered = new Promise(resolve => { entered = resolve; });
    const answer = new Promise(resolve => { release = resolve; });
    const context = {
        window: { localStorage: { getItem: () => selected } },
        URLSearchParams,
        fetch: async (url, opts) => {
            requests.push({ url, ...opts, headers: { ...opts.headers } });
            const first = requests.length === 1;
            return {
                ok: !first, status: first ? 403 : 200, statusText: first ? 'Forbidden' : 'OK',
                headers: { get: name => first && name === 'X-Closing-Date-Override' ? 'password' : null },
                json: async () => first ? { detail: 'This period is closed.' } : { id: 7 },
            };
        },
    };
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../../app/static/js/api.js'), 'utf8') + '\nthis.API = API;', context);
    context.API.changed = () => {};
    context.API.askClosingDatePassword = () => { entered(); return answer; };
    return { api: context.API, context, requests, promptEntered, release, select: value => { selected = value; } };
}

for (const [first, next] of [['company-a', 'company-b'], ['company-a', null], [null, 'company-b']]) {
    test(`company changed from ${first} to ${next}: no second request or password disclosure`, async () => {
        const e = environment(first);
        const pending = e.api.post('/banking/transactions/7/loan-payment', { payment_amount: '600.00' }, undefined, { 'Idempotency-Key': 'original-intent' });
        const rejected = assert.rejects(pending, /company.*changed/i);
        await e.promptEntered;
        e.select(next);
        e.release('synthetic-override-password');
        await rejected;
        assert.equal(e.requests.length, 1);
        assert.equal(e.requests[0].headers['X-Closing-Date-Password'], undefined);
        assert.equal(e.requests[0].headers['X-Company-Id'], first || undefined);
    });
}

for (const company of ['company-a', null]) {
    test(`unchanged company ${company}: retry preserves body and identity`, async () => {
        const e = environment(company);
        const pending = e.api.post('/banking/transactions/7/loan-payment', { payment_amount: '600.00' }, undefined, { 'Idempotency-Key': 'original-intent' });
        await e.promptEntered;
        e.release('synthetic override');
        const result = await pending;
        assert.equal(result.id, 7);
        assert.equal(e.requests.length, 2);
        assert.equal(e.requests[1].body, e.requests[0].body);
        assert.equal(e.requests[1].headers['X-Company-Id'], company || undefined);
        assert.equal(e.requests[1].headers['Idempotency-Key'], 'original-intent');
        assert.equal(e.requests[1].headers['X-Closing-Date-Password'], 'synthetic%20override');
    });
}

test('unavailable localStorage still supports an ordinary same-company retry', async () => {
    const e = environment(null);
    e.context.window.localStorage = null;
    const pending = e.api.post('/banking/transactions/7/loan-payment', { payment_amount: '600.00' });
    await e.promptEntered;
    e.release('synthetic');
    assert.equal((await pending).id, 7);
    assert.equal(e.requests.length, 2);
});
