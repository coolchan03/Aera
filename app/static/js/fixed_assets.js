/**
 * Fixed Assets — register, depreciation runs, disposal, CSV import.
 * Designed from the joelmacklow fork's fixed-assets slice.
 */
const FixedAssetsPage = {
    async render() {
        const assets = await API.get('/fixed-assets');
        return renderListPage({
            title: 'Fixed Assets',
            headerHtml: `<div class="btn-group">
                    <button class="btn btn-primary" onclick="FixedAssetsPage.showAssetForm()">+ Register Asset</button>
                    <button class="btn btn-secondary" onclick="FixedAssetsPage.showTypeForm()">+ Asset Type</button>
                    <button class="btn btn-secondary" onclick="FixedAssetsPage.showDepreciationForm()">Run Depreciation</button>
                    <button class="btn btn-secondary" onclick="FixedAssetsPage.showBookReconciliation()">Reconcile Register</button>
                    <button class="btn btn-secondary" onclick="FixedAssetsPage.showImportForm()">Import CSV</button>
                </div>`,
            empty: `<p>No fixed assets registered yet.</p>
                <button class="btn btn-primary" onclick="FixedAssetsPage.showAssetForm()" style="margin-top:10px;">+ Register your first asset</button>`,
            columns: [
                { label: 'Asset #', key: 'asset_number' },
                { label: 'Name', key: 'name' },
                { label: 'Type', key: 'asset_type_name' },
                { label: 'Purchased', key: 'purchase_date' },
                { label: 'In service', key: 'placed_in_service_date' },
                { label: 'Status', key: 'status' },
                { label: 'Cost', cls: 'amount', key: 'purchase_price' },
                { label: 'Accum. Depr.', cls: 'amount', key: 'accumulated_depreciation' },
                { label: 'Book Value / At Sale', cls: 'amount', key: 'book_value' },
                'Actions',
            ],
            sort: { id: 'fixed-assets', column: 'asset_number', direction: 'asc' },
            items: assets,
            row: a => `<tr data-status="${a.status}">
                    <td><strong>${escapeHtml(a.asset_number)}</strong></td>
                    <td>${escapeHtml(a.name)}</td>
                    <td>${escapeHtml(a.asset_type_name || '')}${a.book_depreciable === false ? '<div>Nondepreciable (book)</div>' : ''}</td>
                    <td>${formatDate(a.purchase_date)}</td>
                    <td>${formatDate(a.placed_in_service_date)}</td>
                    <td>${escapeHtml(a.status)}</td>
                    <td class="amount">${formatCurrency(a.purchase_price)}</td>
                    <td class="amount">${formatCurrency(a.accumulated_depreciation)}</td>
                    <td class="amount">${formatCurrency(a.book_value)}</td>
                    <td class="actions">
                        <button type="button" class="btn btn-sm btn-secondary" onclick="FixedAssetsPage.showBookHistory(${a.id})">Book history…</button>
                        <button type="button" class="btn btn-sm btn-secondary" onclick="FixedAssetEvidence.show(${a.id})">Tax evidence…</button>
                        ${a.status === 'registered' && !a.posted ? `<button class="btn btn-sm btn-secondary" title="This asset's purchase has no posting of its own" onclick="FixedAssetsPage.showPostPurchaseForm(${a.id})">Post purchase…</button>` : ''}
                        ${a.status === 'registered' ? `<button class="btn btn-sm btn-danger" onclick="FixedAssetsPage.showDisposeForm(${a.id})">Dispose</button>` : ''}
                    </td>
                </tr>`,
        });
    },

    async showTypeForm() {
        const accounts = await API.get('/accounts');
        const opts = kind => accounts
            .filter(a => kind ? a.account_type === kind : true)
            .map(a => `<option value="${a.id}">${accountLabel(a, null, ' ')}</option>`)
            .join('');
        openModal('New Asset Type', `
            <form onsubmit="FixedAssetsPage.saveType(event)">
                <div class="form-grid">
                    <div class="form-group"><label>Name *</label>
                        <input name="name" required placeholder="e.g. Computer Equipment"></div>
                    <div class="form-group full-width"><label><input type="checkbox" name="nondepreciable" onchange="FixedAssetsPage.typeClassificationChanged(this.form)"> Nondepreciable for book purposes (for example, land)</label><small>This does not classify the asset for federal or state tax.</small></div>
                    <div class="form-group"><label>Book Depreciation Method</label>
                        <select name="depreciation_method" onchange="FixedAssetsPage.methodChanged(this)">
                            <option value="straight_line" selected>Straight line</option>
                            <option value="declining_balance">Declining balance</option>
                        </select></div>
                    <div class="form-group"><label id="fa-life-label">Effective Life (years)</label>
                        <input name="effective_life_years" type="number" step="0.5" value="5"></div>
                    <div class="form-group"><label>Annual Rate (e.g. 0.20)</label>
                        <input name="annual_rate" type="number" step="0.0001"></div>
                    <div class="form-group"><label>Fixed Asset Account</label>
                        <select name="asset_account_id"><option value="">--</option>${opts('asset')}</select></div>
                    <div class="form-group"><label>Accumulated Depreciation Account</label>
                        <select name="accumulated_depreciation_account_id"><option value="">--</option>${opts('asset')}</select></div>
                    <div class="form-group"><label>Depreciation Expense Account</label>
                        <select name="depreciation_expense_account_id"><option value="">--</option>${opts('expense')}</select></div>
                </div>
                <div class="form-actions">
                    <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
                    <button type="submit" class="btn btn-primary">Create Type</button>
                </div>
            </form>`);
    },

    methodChanged() { /* labels stay visible; both inputs accepted */ },

    typeClassificationChanged(form) {
        const off = form.nondepreciable.checked;
        for (const name of ['depreciation_method','effective_life_years','annual_rate','accumulated_depreciation_account_id','depreciation_expense_account_id']) {
            form.elements.namedItem(name).disabled = off;
        }
    },

    async saveType(e) {
        e.preventDefault();
        const form = e.target;
        const num = v => v || null;
        const depreciable = !form.nondepreciable.checked;
        const intOrNull = v => v ? parseInt(v) : null;
        try {
            await API.post('/fixed-assets/types', {
                name: form.name.value,
                book_depreciable: depreciable,
                depreciation_method: depreciable ? form.depreciation_method.value : 'straight_line',
                effective_life_years: depreciable ? num(form.effective_life_years.value) : null,
                annual_rate: depreciable ? num(form.annual_rate.value) : null,
                asset_account_id: intOrNull(form.asset_account_id.value),
                accumulated_depreciation_account_id: depreciable ? intOrNull(form.accumulated_depreciation_account_id.value) : null,
                depreciation_expense_account_id: depreciable ? intOrNull(form.depreciation_expense_account_id.value) : null,
            });
            toast('Asset type created');
            closeModal();
        } catch (err) { toast(err.message, 'error'); }
    },

    // How the purchase reaches the books. Registering used to post nothing,
    // while depreciation credited accumulated depreciation, so net equipment
    // went negative (exploratory 2.17.3, W-M19). The form asks now.
    async _acquisitionFields(includeInBooks) {
        const [banks, bills, expenses] = await Promise.all([
            API.get('/accounts?bank=1&active_only=true'),
            API.get('/bills'),
            API.get('/expenses'),
        ]);
        const bankOpts = banks.map(a => `<option value="${a.id}">${accountLabel(a)}</option>`).join('');
        const docs = bills.filter(b => b.status !== 'void' && b.status !== 'draft').slice(0, 100)
            .map(b => `<option value="bill:${b.id}">Bill ${escapeHtml(b.bill_number)} · ${escapeHtml(b.vendor_name || '')} · ${formatDate(b.date)} · ${formatCurrency(b.total)}</option>`)
            .concat(expenses.filter(x => x.status !== 'void').slice(0, 100)
                .map(x => `<option value="expense:${x.id}">Expense · ${escapeHtml(x.payee || '')} · ${formatDate(x.date)} · ${formatCurrency(x.amount)}${x.reference ? ' · ' + escapeHtml(x.reference) : ''}</option>`))
            .join('');
        return `
            <div class="form-group full-width"><label>How was it paid for? *</label>
                <select name="acq_method" onchange="FixedAssetsPage._acqChanged(this)">
                    <option value="paid_from">Paid from a bank or card account</option>
                    <option value="document">On a bill or expense already entered</option>
                    <option value="opening_balance">Owned before these books began</option>
                    ${includeInBooks ? '<option value="in_books">Already in the books (an opening balance or journal entry put it in the asset account)</option>' : ''}
                </select></div>
            <div class="form-group acq acq-paid_from"><label>Paid from *</label>
                <select name="acq_account_id">${bankOpts}</select></div>
            <div class="form-group acq acq-paid_from"><label>Check / ref #</label>
                <input name="acq_reference" maxlength="100"></div>
            <div class="form-group full-width acq acq-document hidden"><label>Bill or expense *</label>
                <select name="acq_document"><option value="">Choose…</option>${docs}</select>
                <div style="font-size:10px; color:var(--gray-500);">Its cost moves from the expense account the bill or expense used into the asset account.</div></div>
            <div class="form-group acq acq-opening_balance hidden"><label>The day your books began</label>
                <input name="acq_as_of" type="date"></div>
            <div class="form-group acq acq-opening_balance hidden"><label>Depreciation already taken by then</label>
                <input name="acq_taken" type="number" step="0.01" min="0" value="0"></div>
            <div class="form-group full-width acq acq-opening_balance hidden" style="font-size:10px; color:var(--gray-500);">
                Posts the cost to the asset account against Opening Balance Equity (3900), less what was already depreciated.</div>
            <div class="form-group full-width acq acq-in_books hidden" style="font-size:10px; color:var(--gray-500);">
                Nothing is posted. The asset account must already hold the cost of every asset registered to it.</div>`;
    },

    _acqChanged(sel) {
        const form = sel.form;
        form.querySelectorAll('.acq').forEach(el => el.classList.toggle('hidden', !el.classList.contains(`acq-${sel.value}`)));
    },

    _acquisitionFromForm(form) {
        const method = form.acq_method.value;
        if (method === 'paid_from') {
            return { method, account_id: parseInt(form.acq_account_id.value, 10) || null, reference: form.acq_reference.value || null };
        }
        if (method === 'document') {
            const [kind, id] = (form.acq_document.value || ':').split(':');
            if (!kind) return null;
            return kind === 'bill' ? { method: 'bill', bill_id: parseInt(id, 10) } : { method: 'expense', expense_id: parseInt(id, 10) };
        }
        if (method === 'opening_balance') {
            return { method, as_of: form.acq_as_of.value || null, accumulated_depreciation: form.acq_taken.value || '0' };
        }
        return { method };
    },

    async showAssetForm() {
        const types = await API.get('/fixed-assets/types');
        if (!types.length) { toast('Create an asset type first', 'error'); return; }
        const typeOpts = types.map(t => `<option value="${t.id}">${escapeHtml(t.name)}</option>`).join('');
        const acquisition = await FixedAssetsPage._acquisitionFields(true);
        openModal('Register Fixed Asset', `
            <form onsubmit="FixedAssetsPage.saveAsset(event)">
                <div class="form-grid">
                    <div class="form-group"><label>Name *</label>
                        <input name="name" required></div>
                    <div class="form-group"><label>Asset Type *</label>
                        <select name="asset_type_id" required>${typeOpts}</select></div>
                    <div class="form-group"><label for="fa-purchased">Purchase Date *</label>
                        <input id="fa-purchased" name="purchase_date" type="date" required value="${todayISO()}"
                            oninput="this.form.placed_in_service_date.min = this.value"></div>
                    <div class="form-group"><label for="fa-in-service">Placed in Service</label>
                        <input id="fa-in-service" name="placed_in_service_date" type="date" min="${todayISO()}"
                            aria-describedby="fa-service-help">
                        <small id="fa-service-help">Leave blank to use the purchase date.</small></div>
                    <div class="form-group"><label>Purchase Price *</label>
                        <input name="purchase_price" type="number" step="0.01" min="0.01" required></div>
                    <div class="form-group"><label>Salvage Value ${hint('No more than the purchase price.', 'Salvage Value')}</label>
                        <input name="salvage_value" type="number" step="0.01" min="0" value="0"></div>
                    ${acquisition}
                    <div class="form-group full-width"><label>Description</label>
                        <textarea name="description"></textarea></div>
                </div>
                <div class="form-actions">
                    <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
                    <button type="submit" class="btn btn-primary">Register Asset</button>
                </div>
            </form>`);
    },

    async saveAsset(e) {
        e.preventDefault();
        const form = e.target;
        const price = parseFloat(form.purchase_price.value);
        const salvage = parseFloat(form.salvage_value.value) || 0;
        if (salvage > price) { toast(`Salvage value can't be more than the purchase price (${formatCurrency(price)}).`, 'error'); return; }
        const acquisition = FixedAssetsPage._acquisitionFromForm(form);
        if (!acquisition) { toast('Choose the bill or expense the asset was bought on.', 'error'); return; }
        try {
            await API.post('/fixed-assets', {
                name: form.name.value,
                asset_type_id: parseInt(form.asset_type_id.value),
                purchase_date: form.purchase_date.value,
                placed_in_service_date: form.placed_in_service_date.value || form.purchase_date.value,
                purchase_price: form.purchase_price.value,
                salvage_value: form.salvage_value.value || '0',
                description: form.description.value || null,
                acquisition,
            });
            toastPosted(acquisition.method === 'in_books' ? 'Asset registered' : 'Asset registered and its purchase posted');
            closeModal();
            App.navigate('#/fixed-assets');
        } catch (err) { toast(err.message, 'error'); }
    },

    async showPostPurchaseForm(assetId) {
        const acquisition = await FixedAssetsPage._acquisitionFields(false);
        openModal('Post the purchase', `
            <form onsubmit="FixedAssetsPage.postPurchase(event, ${assetId})">
                <p style="font-size:11px; margin-bottom:8px;">
                    This asset's purchase has no posting of its own. Post it only if it isn't in the books yet —
                    if an opening balance or a journal entry already put it in the asset account, leave it.
                </p>
                <div class="form-grid">${acquisition}</div>
                <div class="form-actions">
                    <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
                    <button type="submit" class="btn btn-primary">Post Purchase</button>
                </div>
            </form>`);
    },

    async postPurchase(e, assetId) {
        e.preventDefault();
        const acquisition = FixedAssetsPage._acquisitionFromForm(e.target);
        if (!acquisition) { toast('Choose the bill or expense the asset was bought on.', 'error'); return; }
        try {
            await API.post(`/fixed-assets/${assetId}/post-purchase`, acquisition);
            toastPosted('Purchase posted');
            closeModal();
            App.navigate('#/fixed-assets');
        } catch (err) { toast(err.message, 'error'); }
    },

    reviewState: null,
    reviewCompany() { return Store.get('slowbooks_company') || null; },
    reviewCurrent(s) {
        return !!s && this.reviewState === s && !s.closed && !App._overtaken(s.nav) &&
            this.reviewCompany() === s.company && s.root?.isConnected &&
            !document.getElementById('modal-overlay').classList.contains('hidden');
    },
    reviewText(v) { return escapeHtml(v == null ? 'Not available' : String(v)); },
    reviewMoney(v) { return v == null ? 'Not available' : String(v).startsWith('-') ? '-$' + this.reviewText(String(v).slice(1)) : '$' + this.reviewText(v); },
    startReview(title, kind, assetId=null) {
        const s = {kind, assetId, nav: App._navSeq, company: this.reviewCompany(), closed: false,
            busy: false, request: 0, preview: null, payload: null};
        this.reviewState = s;
        openModal(title, '<div id="fa-book-review"><p role="status">Loading…</p></div>',
            {wide: true, onClose: () => { s.closed = true; }});
        s.root = document.getElementById('fa-book-review');
        return s;
    },
    syncReview(s) {
        if (typeof App.lockForms === 'function') App.lockForms(s.root);
        if (typeof App.hideWriteControls === 'function') App.hideWriteControls(s.root);
    },
    reviewForm(s, fields, explanation) {
        if (!this.reviewCurrent(s)) return;
        s.root.innerHTML = `<p>${explanation}</p><form id="fa-book-review-form" onsubmit="FixedAssetsPage.postReviewed(event)"
            oninput="FixedAssetsPage.invalidateReview()" onchange="FixedAssetsPage.invalidateReview()">
            <fieldset id="fa-review-fields" class="form-grid" style="border:0;padding:0;margin:0">${fields}</fieldset>
            <div class="form-actions"><button type="button" class="btn btn-primary" data-write id="fa-review-preview" onclick="FixedAssetsPage.previewReview()">Preview book amounts</button>
                <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
                <button type="submit" class="btn ${s.kind === 'dispose' ? 'btn-danger' : 'btn-primary'}" data-write data-destructive id="fa-review-post" disabled>${s.kind === 'dispose' ? 'Post disposal' : 'Post depreciation'}</button></div>
            <p id="fa-review-message" role="alert"></p><section id="fa-review-result" aria-live="polite"><p>Preview and review amounts before posting.</p></section></form>`;
        s.form = document.getElementById('fa-book-review-form');
        this.syncReview(s);
    },
    showDepreciationForm() {
        const s = this.startReview('Review and Run Book Depreciation', 'depreciation');
        this.reviewForm(s, `<div class="form-group"><label for="fa-run-date">Depreciate through *</label>
                    <input id="fa-run-date" name="run_date" type="date" required value="${todayISO()}"></div>`,
            'Previews the existing full-month book calculation from the service date or last cutoff. Posting writes one balanced journal per eligible asset. Federal and state tax depreciation are not calculated or posted.');
    },
    async showDisposeForm(assetId) {
        const s = this.startReview('Review and Dispose Asset', 'dispose', assetId);
        try {
            const [accounts, a] = await Promise.all([API.get('/accounts?account_type=asset&active_only=true'),
                API.get(`/fixed-assets/${assetId}`)]);
            if (!this.reviewCurrent(s)) return;
            const opts = accounts.filter(x => x.is_active !== false).map(x => `<option value="${x.id}">${accountLabel(x, null, ' ')}</option>`).join('');
            this.reviewForm(s, `<div class="form-group"><label for="fa-sale-date">Disposal date *</label>
                    <input id="fa-sale-date" name="disposal_date" type="date" min="${this.reviewText(a.purchase_date)}" required value="${todayISO()}"></div>
                <div class="form-group"><label for="fa-sale-proceeds">Proceeds</label><input id="fa-sale-proceeds" name="proceeds" type="text" inputmode="decimal" pattern="[0-9]{1,13}(\\.[0-9]{1,2})?" maxlength="16" value="0" required></div>
                <div class="form-group full-width"><label for="fa-sale-deposit">Deposit proceeds to (required if proceeds are positive)</label>
                    <select id="fa-sale-deposit" name="deposit_account_id"><option value="">No deposit / choose account</option>${opts}</select></div>
                <div class="form-group full-width"><label><input type="checkbox" name="catch_up_depreciation" ${a.book_depreciable === false ? 'disabled' : 'checked'}> Include any final book depreciation due through disposal</label></div>`,
                'Review the carrying value, proceeds and book gain or loss. A final depreciation journal, if selected, posts atomically with the disposal. A zero-proceeds retirement needs no deposit account. Tax workpapers remain separate.');
        } catch (err) {
            if (this.reviewCurrent(s)) s.root.innerHTML = `<p role="alert">${this.reviewText(err.message)}</p>`;
        }
    },
    reviewPayload(s) {
        const f = s.form;
        if (s.kind === 'depreciation') return {run_date: f.run_date.value};
        return {disposal_date: f.disposal_date.value, proceeds: f.proceeds.value,
            deposit_account_id: f.deposit_account_id.value ? Number(f.deposit_account_id.value) : null,
            catch_up_depreciation: !!f.catch_up_depreciation.checked};
    },
    reviewPath(s) { return s.kind === 'depreciation' ? '/fixed-assets/run-depreciation' : `/fixed-assets/${s.assetId}/dispose`; },
    invalidateReview() {
        const s = this.reviewState;
        if (!this.reviewCurrent(s) || s.busy) return;
        s.request++; s.preview = null; s.payload = null;
        document.getElementById('fa-review-post').disabled = true;
        document.getElementById('fa-review-preview').disabled = false;
        document.getElementById('fa-review-result').innerHTML = '<p>Inputs changed. Preview again.</p>';
        document.getElementById('fa-review-message').textContent = '';
    },
    async previewReview() {
        const s = this.reviewState;
        if (!this.reviewCurrent(s) || s.busy || App.isLocked() || !s.form.reportValidity()) return;
        const payload = this.reviewPayload(s), request = ++s.request;
        s.preview = null; s.payload = null;
        const btn = document.getElementById('fa-review-post'), preview = document.getElementById('fa-review-preview');
        btn.disabled = true; preview.disabled = true;
        document.getElementById('fa-review-message').textContent = '';
        document.getElementById('fa-review-result').innerHTML = '<p role="status">Calculating book amounts…</p>';
        try {
            const r = await API.post(this.reviewPath(s)+'/preview', payload);
            if (!this.reviewCurrent(s) || request !== s.request || JSON.stringify(payload) !== JSON.stringify(this.reviewPayload(s))) return;
            s.preview = r; s.payload = payload;
            document.getElementById('fa-review-result').innerHTML = this.renderPreview(s, r);
            btn.disabled = s.kind === 'depreciation' && (r.posting_count === 0 || r.blocked_count > 0);
        } catch (err) {
            if (this.reviewCurrent(s) && request === s.request) {
                document.getElementById('fa-review-result').innerHTML = '';
                document.getElementById('fa-review-message').textContent = err.message;
            }
        } finally {
            if (this.reviewCurrent(s) && request === s.request) preview.disabled = false;
        }
    },
    renderPreview(s, r) {
        const text = v => this.reviewText(v), money = v => this.reviewMoney(v);
        if (s.kind === 'depreciation') {
            const reasons = {ready:'Ready', nondepreciable:'Nondepreciable', salvage_reached:'Salvage reached', no_full_month_or_zero_charge:'No full month / zero charge', history_review_required:'Book history needs review'};
            return `<h3>Book depreciation — ${text(r.run_date)}</h3><p>${r.posting_count} posting(s), ${r.skipped_count} skipped; proposed total ${money(r.total_depreciation)}.</p>
                ${r.blocked_count ? `<p role="alert">${r.blocked_count} asset(s) require journal review. Posting is blocked until they are corrected.</p>` : ''}
                <p>Confirm the registered acquisition cost and the chosen account mappings before posting. This calculation does not certify their general ledger balances.</p>
                <div class="table-container"><table aria-label="Proposed book depreciation"><thead><tr><th scope="col">Asset</th><th scope="col">Status</th><th scope="col">Carrying value before</th><th scope="col">Depreciation</th><th scope="col">Carrying value after</th></tr></thead><tbody>
                ${r.assets.map(a=>`<tr><td>${text(a.asset_number)} — ${text(a.name)}</td><td>${text(reasons[a.reason] || a.reason)}${a.warnings?.length ? `<details><summary>Review evidence</summary><ul>${a.warnings.map(w=>`<li>${text(w)}</li>`).join('')}</ul></details>` : ''}</td><td class="amount">${money(a.carrying_value_before)}</td><td class="amount">${money(a.proposed_depreciation)}</td><td class="amount">${money(a.carrying_value_after)}</td></tr>`).join('') || '<tr><td colspan="5">No registered assets.</td></tr>'}</tbody></table></div>`;
        }
        return `<h3>Proposed disposal — ${text(r.asset_number)} ${text(r.name)}</h3>
            <div class="table-container"><table aria-label="Proposed book disposal"><tbody>
                ${[['Cost',r.cost],['Accumulated before sale',r.accumulated],['Depreciation due',r.depreciation_due],['Final depreciation to post',r.proposed_depreciation],['Accumulated at sale',r.accumulated_at_disposal],['Carrying value at sale',r.carrying_value_at_disposal],['Proceeds',r.proceeds],['Book gain / (loss)',r.gain_loss]].map(([l,v])=>`<tr><th scope="row">${l}</th><td class="amount">${money(v)}</td></tr>`).join('')}
            </tbody></table></div>${r.gain_loss_account_will_be_created ? '<p>The native gain/loss account will be created on posting.</p>' : ''}
            ${r.warnings.length ? `<div role="status"><strong>Review before posting:</strong><ul>${r.warnings.map(w=>`<li>${text(w)}</li>`).join('')}</ul></div>` : ''}`;
    },
    async postReviewed(e) {
        e.preventDefault();
        const s = this.reviewState;
        if (!this.reviewCurrent(s) || s.busy || App.isLocked() || !s.preview ||
            JSON.stringify(s.payload) !== JSON.stringify(this.reviewPayload(s)) ||
            (s.kind === 'depreciation' && (s.preview.blocked_count || !s.preview.posting_count))) return;
        s.busy = true;
        const fields = document.getElementById('fa-review-fields'), btn = document.getElementById('fa-review-post'), preview = document.getElementById('fa-review-preview');
        fields.disabled = true; btn.disabled = true; preview.disabled = true;
        try {
            const r = await API.post(this.reviewPath(s), {...s.payload, expected_preview_token: s.preview.preview_token});
            if (!this.reviewCurrent(s)) return;
            if (s.kind === 'depreciation') toastPosted(`Depreciation posted for ${r.posted} assets (${formatCurrency(r.total)}); ${r.skipped} skipped`);
            else toastPosted(`Asset disposed; book gain / (loss) ${formatCurrency(r.gain_loss)}`);
            closeModal(); App.navigate('#/fixed-assets');
        } catch (err) {
            if (this.reviewCurrent(s)) {
                s.preview = null; s.payload = null;
                document.getElementById('fa-review-result').innerHTML = '<p>Review again before retrying.</p>';
                document.getElementById('fa-review-message').textContent = err.message;
            }
        } finally {
            s.busy = false;
            if (this.reviewCurrent(s)) {fields.disabled = false; preview.disabled = false;}
        }
    },
    async showBookHistory(assetId) {
        const s = this.startReview('Book Asset History', 'history', assetId);
        try {
            const r = await API.get(`/fixed-assets/${assetId}/book-history`);
            if (!this.reviewCurrent(s)) return;
            s.history = r; s.root.innerHTML = this.renderBookHistory(r);
        } catch (err) {if (this.reviewCurrent(s)) s.root.innerHTML = `<p role="alert">${this.reviewText(err.message)}</p>`;}
    },
    renderBookHistory(r) {
        const text = v => this.reviewText(v), money = v => this.reviewMoney(v);
        return `<h3>${text(r.asset_number)} — ${text(r.name)}</h3><p>${r.book_depreciable ? 'Depreciable for books' : 'Nondepreciable for books'} · ${text(r.status)} · Acquired ${text(r.purchase_date)} · In service ${text(r.placed_in_service_date)}</p>
            <p>Current register cost ${money(r.cost)} · Accumulated depreciation ${money(r.accumulated)} · Carrying value ${money(r.carrying_value_before_disposal_or_current)}${r.status === 'disposed' ? ' at disposal; no longer in active register' : ''}.</p>
            <p>Linked opening depreciation ${money(r.linked_opening_depreciation)}; linked posted depreciation ${money(r.linked_posted_depreciation)}; unexplained difference ${money(r.unexplained_accumulated_difference)}.</p>
            ${r.warnings.length ? `<div role="status"><strong>Review required:</strong><ul>${r.warnings.map(w=>`<li>${text(w)}</li>`).join('')}</ul></div>` : '<p>Linked register journals agree. This is not a reconciliation of all general ledger accounts.</p>'}
            <h3>Annual book journal evidence</h3><div class="table-container"><table aria-label="Annual depreciation evidence"><thead><tr><th scope="col">Year</th><th scope="col">Opening depreciation recorded</th><th scope="col">Posted depreciation</th></tr></thead><tbody>
            ${r.annual.map(y=>`<tr><td>${text(y.year)}</td><td class="amount">${money(y.opening_depreciation)}</td><td class="amount">${money(y.posted_depreciation)}</td></tr>`).join('') || '<tr><td colspan="3">No linked depreciation journals.</td></tr>'}</tbody></table></div>
            <h3>Source journals</h3><div class="table-container"><table aria-label="Asset journal history"><thead><tr><th scope="col">Date</th><th scope="col">Source</th><th scope="col">Description</th><th scope="col">Status</th><th scope="col">Depreciation</th></tr></thead><tbody>
            ${r.journals.map(j=>`<tr><td>${text(j.date)}</td><td><a href="#/journal/${Number(j.transaction_id)}">${text(j.kind)} #${text(j.transaction_id)}</a></td><td>${text(j.description)}</td><td>${text(j.status)}</td><td class="amount">${money(j.book_depreciation)}</td></tr>`).join('') || '<tr><td colspan="5">No linked journals.</td></tr>'}</tbody></table></div>
            ${r.disposal ? `<h3>Verified disposal journal #${text(r.disposal.transaction_id)}</h3><p>Proceeds ${money(r.disposal.proceeds)} · Carrying value ${money(r.disposal.carrying_value)} · Gain / (loss) ${money(r.disposal.gain_loss)}</p>` : ''}
            <p>Historical amounts are linked journal evidence, not reconstructed monthly estimates or tax depreciation.</p><div class="form-actions">${r.status === 'registered' ? `<button type="button" class="btn btn-secondary" onclick="FixedAssetsPage.showBookProjection(${Number(r.asset_id)})">Forecast book depreciation</button>` : ''}<button type="button" class="btn btn-secondary" onclick="FixedAssetsPage.exportBookHistory()">Export history JSON</button><button type="button" class="btn btn-secondary" onclick="closeModal()">Close</button></div>`;
    },
    showBookProjection(assetId) {
        const s = this.startReview('Forecast Book Depreciation', 'projection', assetId);
        s.root.innerHTML = `<p>Forward estimate only, from the current register with unchanged book terms. Run dates and cadence affect the native calculation. Nothing is posted, and tax depreciation is excluded.</p>
            <form id="fa-projection-form" onsubmit="FixedAssetsPage.loadBookProjection(event)" oninput="FixedAssetsPage.clearBookProjection()" onchange="FixedAssetsPage.clearBookProjection()"><div class="form-grid">
                <div class="form-group"><label for="fa-projection-first">First forecast run *</label><input id="fa-projection-first" type="date" name="first_run_date" value="${todayISO()}" required></div>
                <div class="form-group"><label for="fa-projection-frequency">Run cadence</label><select id="fa-projection-frequency" name="frequency"><option value="monthly">Monthly</option><option value="quarterly">Quarterly</option><option value="annual">Annual</option></select></div>
                <div class="form-group"><label for="fa-projection-periods">Number of runs</label><input id="fa-projection-periods" type="number" name="periods" min="1" max="120" step="1" value="12" required></div></div>
                <div class="form-actions"><button class="btn btn-primary" type="submit">Calculate forecast</button><button type="button" class="btn btn-secondary" onclick="FixedAssetsPage.showBookHistory(${Number(assetId)})">Back to book history</button><button id="fa-projection-export" type="button" class="btn btn-secondary" onclick="FixedAssetsPage.exportBookHistory()" disabled>Export forecast JSON</button></div></form>
                <section id="fa-projection-result" aria-live="polite"></section>`;
    },
    clearBookProjection() {
        const s = this.reviewState;
        if (!this.reviewCurrent(s) || s.kind !== 'projection') return;
        s.request++; s.history = null;
        document.getElementById('fa-projection-export').disabled = true;
        document.getElementById('fa-projection-result').innerHTML = '<p>Inputs changed. Calculate again.</p>';
    },
    async loadBookProjection(e) {
        e.preventDefault();
        const s = this.reviewState;
        if (!this.reviewCurrent(s) || s.kind !== 'projection' || !e.target.reportValidity()) return;
        const params = () => new URLSearchParams({first_run_date:e.target.first_run_date.value, frequency:e.target.frequency.value, periods:e.target.periods.value}).toString();
        const query = params(), request = ++s.request;
        const result = document.getElementById('fa-projection-result'), exportBtn = document.getElementById('fa-projection-export');
        s.history = null; exportBtn.disabled = true; result.innerHTML = '<p role="status">Calculating…</p>';
        try {
            const r = await API.get(`/fixed-assets/${s.assetId}/book-projection?${query}`);
            if (!this.reviewCurrent(s) || request !== s.request || query !== params()) return;
            s.history = r; result.innerHTML = this.renderBookProjection(r); exportBtn.disabled = false;
        } catch (err) {
            if (this.reviewCurrent(s) && request === s.request) result.innerHTML = `<p role="alert">${this.reviewText(err.message)}</p>`;
        }
    },
    renderBookProjection(r) {
        const text = v => this.reviewText(v), money = v => this.reviewMoney(v);
        return `<h3>${text(r.asset_number)} — ${text(r.name)}</h3><p>${text(r.convention)}</p><p>Opening book value ${money(r.opening_book_value)} · Projected depreciation ${money(r.projected_depreciation)} · Ending book value ${money(r.closing_book_value)}</p>
            ${r.warnings.length ? `<div role="status"><ul>${r.warnings.map(w=>`<li>${text(w)}</li>`).join('')}</ul></div>` : ''}
            <h3>Annual forecast totals</h3><div class="table-container"><table aria-label="Annual book forecast"><thead><tr><th scope="col">Year</th><th scope="col">Projected book depreciation</th></tr></thead><tbody>${r.annual.map(y=>`<tr><td>${text(y.year)}</td><td class="amount">${money(y.projected_depreciation)}</td></tr>`).join('')}</tbody></table></div>
            <h3>Projected runs</h3><div class="table-container"><table aria-label="Book forecast runs"><thead><tr><th scope="col">Run date</th><th scope="col">Opening book value</th><th scope="col">Depreciation</th><th scope="col">Accumulated depreciation</th><th scope="col">Closing book value</th></tr></thead><tbody>${r.runs.map(y=>`<tr><td>${text(y.run_date)}</td><td class="amount">${money(y.opening_book_value)}</td><td class="amount">${money(y.projected_depreciation)}</td><td class="amount">${money(y.accumulated_depreciation)}</td><td class="amount">${money(y.closing_book_value)}</td></tr>`).join('')}</tbody></table></div>`;
    },
    async showBookReconciliation() {
        const s = this.startReview('Fixed Asset Register to Ledger', 'reconciliation');
        try {
            const r = await API.get('/fixed-assets/reports/book-reconciliation');
            if (!this.reviewCurrent(s)) return;
            s.history = r; s.root.innerHTML = this.renderBookReconciliation(r);
        } catch (err) { if (this.reviewCurrent(s)) s.root.innerHTML = `<p role="alert">${this.reviewText(err.message)}</p>`; }
    },
    renderBookReconciliation(r) {
        const text = v => this.reviewText(v), money = v => this.reviewMoney(v);
        return `<p>${text(r.note)}</p><h3>Active register</h3><p>${text(r.active_asset_count)} assets · Cost ${money(r.register_cost)} · Accumulated depreciation ${money(r.register_accumulated_depreciation)} · Net book value ${money(r.register_book_value)}</p>
            <p><strong>${r.status === 'mapped_balances_match' ? 'Mapped balances agree' : 'Review differences or missing mappings'}</strong>. Amounts use debit-positive signs; contra-asset credit balances are negative.</p>
            <div class="table-container"><table aria-label="Register to general ledger"><thead><tr><th scope="col">Mapped account</th><th scope="col">Register expected</th><th scope="col">Ledger balance</th><th scope="col">Ledger less register</th><th scope="col">Review</th></tr></thead><tbody>
            ${r.accounts.map(a=>`<tr><td>${text(a.account_number || '')} ${text(a.account_name)}<details><summary>Asset type mappings</summary><ul>${a.types.map(t=>`<li>${text(t.asset_type)} (${text(t.role)}) ${money(t.expected_debit_balance)}</li>`).join('')}</ul></details></td><td class="amount">${money(a.expected_debit_balance)}</td><td class="amount">${money(a.ledger_debit_balance)}</td><td class="amount">${money(a.ledger_less_register)}</td><td>${text(a.status.replaceAll('_',' '))}${a.warnings.map(w=>`<p>${text(w)}</p>`).join('')}</td></tr>`).join('') || '<tr><td colspan="5">No mapped asset accounts.</td></tr>'}</tbody></table></div>
            ${r.unmapped.length ? `<h3>Unmapped register amounts</h3><ul>${r.unmapped.map(t=>`<li>${text(t.asset_type)} — ${text(t.role)}: ${money(t.expected_debit_balance)} (${text(t.asset_count)} assets)</li>`).join('')}</ul>` : ''}
            <div class="form-actions"><button type="button" class="btn btn-secondary" onclick="FixedAssetsPage.exportBookHistory()">Export reconciliation JSON</button><button type="button" class="btn btn-secondary" onclick="closeModal()">Close</button></div>`;
    },
    exportBookHistory() {
        const s = this.reviewState;
        if (!this.reviewCurrent(s) || !s.history) return;
        const blob = new Blob([JSON.stringify(s.history,null,2)+'\n'],{type:'application/json'});
        const href=URL.createObjectURL(blob), a=document.createElement('a');
        a.href=href; a.download=s.kind === 'reconciliation' ? 'fixed-asset-register-reconciliation.json' : `fixed-asset-${s.assetId}-book-${s.kind === 'projection' ? 'forecast' : 'history'}.json`; a.click();
        setTimeout(()=>URL.revokeObjectURL(href),1000);
    },

    showImportForm() {
        openModal('Import Assets from CSV', `
            <form onsubmit="FixedAssetsPage.importCsv(event)">
                <div class="form-group">
                    <label for="fa-import-file">CSV file</label>
                    <small>Required columns are name, asset_type, purchase_date and purchase_price. Optional columns are placed_in_service_date, salvage_value and description.</small>
                    <input type="file" id="fa-import-file" accept=".csv" required>
                </div>
                <div class="form-actions">
                    <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
                    <button type="submit" class="btn btn-primary">Import</button>
                </div>
            </form>`);
    },

    async importCsv(e) {
        e.preventDefault();
        const file = $('#fa-import-file').files[0];
        if (!file) return;
        const formData = new FormData();
        formData.append('file', file);
        try {
            const resp = await fetch('/api/fixed-assets/import-csv', { method: 'POST', body: formData });
            if (!resp.ok) throw new Error(await API.responseError(resp, 'Import failed'));
            const data = await resp.json();
            const errs = data.errors.length ? ` (${data.errors.length} rows failed)` : '';
            toast(`Imported ${data.imported} assets${errs}`);
            if (data.errors.length) console.warn('Asset import errors:', data.errors);
            closeModal();
            App.navigate('#/fixed-assets');
        } catch (err) { toast(err.message, 'error'); }
    },
};
