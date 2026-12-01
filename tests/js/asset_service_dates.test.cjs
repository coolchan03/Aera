const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

test('register form labels both dates and submits the selected service date', async () => {
    let html;
    const requests = [];
    const context = {
        API: {
            get: async url => url === '/fixed-assets/types' ? [{id: 1, name: 'Equipment'}] : [],
            post: async (url, data) => requests.push({url, data}),
        },
        openModal: (title, body) => { html = body; }, closeModal() {}, toastPosted() {}, App: {navigate() {}},
        escapeHtml: String, todayISO: () => '2026-01-15', hint: () => '',
    };
    const page = vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../app/static/js/fixed_assets.js'), 'utf8') + '\nFixedAssetsPage', context);
    await page.showAssetForm();
    for (const field of ['purchase_date', 'placed_in_service_date']) {
        const input = [...html.matchAll(/<input\b[^>]+>/g)].map(m => m[0]).find(tag => tag.includes('name="' + field + '"'));
        assert.ok(input, field);
        assert.match(input, /type="date"/);
        const [, id] = input.match(/\bid="([^"]+)"/) || [];
        assert.ok(id && html.includes('for="' + id + '"'), 'visible label for ' + field);
    }
    const values = {name: 'Cutter', asset_type_id:'1', purchase_date:'2026-01-15', placed_in_service_date:'2026-04-20',
        purchase_price:'12000', salvage_value:'2400', description:'', acq_method:'in_books'};
    const form = Object.fromEntries(Object.entries(values).map(([key,value]) => [key, {value}]));
    await page.saveAsset({preventDefault(){}, target: form});
    assert.equal(requests[0].data.purchase_date, '2026-01-15');
    assert.equal(requests[0].data.placed_in_service_date, '2026-04-20');
    form.placed_in_service_date.value = '';
    await page.saveAsset({preventDefault(){}, target: form});
    assert.ok(!requests[1].data.placed_in_service_date || requests[1].data.placed_in_service_date === '2026-01-15');
});
