/** Nonposting mileage evidence, using the existing navigation, modal, API
 * wrapper, company selector, and themes. All calculations are server-side. */
const VehicleMileagePage = {
    base: '/vehicle-mileage',
    view: null,
    tripCategories: ['business', 'personal', 'commuting', 'other'],
    expenseCategories: ['fuel', 'maintenance', 'insurance', 'registration', 'interest', 'parking_tolls', 'lease', 'other'],
    label(value) {
        const text = String(value || '').replaceAll('_', ' ');
        return text.charAt(0).toUpperCase() + text.slice(1);
    },
    company() { return Store.get('slowbooks_company') || null; },
    context() { return { seq: App._navSeq, company: this.company(), view: this.view }; },
    current(ctx, form = null) {
        return !App._overtaken(ctx.seq) && this.company() === ctx.company
            && this.view === ctx.view && !ctx.closed
            && (!form || (document.getElementById('vm-form') === form
                && !document.getElementById('modal-overlay').classList.contains('hidden')));
    },
    url(vehicle, year) {
        return `#/vehicle-mileage?vehicle=${encodeURIComponent(vehicle || '')}&year=${encodeURIComponent(year)}`;
    },
    endpoint(vehicle, suffix) { return `${this.base}/vehicles/${vehicle}${suffix}`; },
    // UUIDs are permanent creation identities. Never use an insecure random
    // fallback or generate a different ID when the operator retries a form.
    uuid() {
        if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
        const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
        return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    },
    amount(value) { return value == null ? 'Not established' : escapeHtml(value); },
    percent(value) { return value == null ? 'Not established' : `${escapeHtml(value)}%`; },
    options(values, selected) {
        return values.map(value => `<option value="${escapeHtml(value)}"${value === selected ? ' selected' : ''}>${escapeHtml(this.label(value))}</option>`).join('');
    },
    async render(query = {}) {
        const seq = App._navSeq, company = this.company();
        const year = /^\d{4}$/.test(query.year || '') && +query.year >= 1900 && +query.year <= 2199
            ? +query.year : Number(todayISO().slice(0, 4));
        const vehicles = await API.get(`${this.base}/vehicles`);
        if (App._overtaken(seq) || this.company() !== company) return '';
        const selected = query.vehicle
            ? vehicles.find(v => String(v.id) === query.vehicle)
            : (vehicles.find(v => v.active) || vehicles[0]);
        const report = selected ? await API.get(this.endpoint(selected.id, `/annual/${year}`)) : null;
        if (App._overtaken(seq) || this.company() !== company) return '';
        this.view = { vehicles, selected, year, report, company, seq };
        const writable = !App.isLocked();
        const actions = writable ? '<button type="button" class="btn btn-primary" data-write onclick="VehicleMileagePage.vehicleForm()">+ New vehicle</button>' : '';
        const selector = `<form class="toolbar" data-readonly-ok onsubmit="VehicleMileagePage.filter(event)">
            <label for="vm-vehicle">Vehicle</label>
            <select id="vm-vehicle" name="vehicle"><option value="">Choose vehicle</option>${vehicles.map(v => `<option value="${v.id}"${v.id === selected?.id ? ' selected' : ''}>${escapeHtml(v.name)}${v.active ? '' : ' (archived)'}</option>`).join('')}</select>
            <label for="vm-year">Calendar year</label><input id="vm-year" name="year" type="number" min="1900" max="2199" step="1" value="${year}" required style="width:90px">
            <button class="btn btn-secondary" type="submit">View</button>
        </form>`;
        return `<div class="page-header"><h2>Vehicles &amp; Mileage</h2>${actions}</div>${selector}
            ${report ? this.reportHtml(report, writable) : '<div class="empty-state"><p>Select a vehicle or register one to begin keeping nonposting mileage evidence.</p></div>'}`;
    },
    filter(event) {
        event.preventDefault(); const f = new FormData(event.currentTarget);
        App.navigate(this.url(f.get('vehicle'), f.get('year')));
    },
    reportHtml(r, writable) {
        const active = writable && r.vehicle.active;
        const coverageMessage = {
            complete: 'Recorded trips cover the stated annual odometer range. This is a coverage check, not tax eligibility approval.',
            partial: 'Annual readings show unclassified distance. A complete business-use percentage is withheld until the gap is resolved.',
            unconfirmed: 'Enter the annual opening and closing odometer readings to check coverage.',
            invalid: 'The stored evidence is inconsistent. Review and correct it before using the totals.',
        }[r.coverage];
        return `<div class="card" style="margin-bottom:12px">
            <div class="page-header"><h3>${escapeHtml(r.vehicle.name)} — ${r.year}${r.vehicle.active ? '' : ' (archived)'}</h3>
              <div class="btn-group">${writable ? '<button class="btn btn-secondary" type="button" data-write onclick="VehicleMileagePage.vehicleForm(true)">Edit vehicle</button>' : ''}
                ${active ? '<button class="btn btn-secondary" type="button" data-write onclick="VehicleMileagePage.readingsForm()">Annual readings</button>' : ''}
                <button class="btn btn-secondary" type="button" data-readonly-ok onclick="VehicleMileagePage.exportEvidence()">Export JSON evidence</button></div></div>
            <p role="status"><strong>Coverage: ${escapeHtml(this.label(r.coverage))}.</strong> ${escapeHtml(coverageMessage)}</p>
            <div class="table-container"><table aria-label="Annual mileage totals"><thead><tr><th scope="col">Measure</th><th scope="col" class="amount">Miles / percentage</th></tr></thead><tbody>
              ${this.tripCategories.map(k => `<tr><td>${this.label(k)}</td><td class="amount">${this.amount(r.miles_by_category[k])}</td></tr>`).join('')}
              <tr><th scope="row">Logged miles</th><td class="amount">${this.amount(r.logged_miles)}</td></tr>
              <tr><th scope="row">Annual odometer distance</th><td class="amount">${this.amount(r.annual_miles)}</td></tr>
              <tr><th scope="row">Unclassified miles</th><td class="amount">${this.amount(r.unclassified_miles)}</td></tr>
              <tr><th scope="row">Business share of recorded miles</th><td class="amount">${this.percent(r.recorded_business_percent)}</td></tr>
              <tr><th scope="row">Business use (complete coverage only)</th><td class="amount">${this.percent(r.business_use_percent)}</td></tr>
            </tbody></table></div>
            <p style="margin-top:8px">${r.readings ? `Opening: ${this.amount(r.readings.opening_miles)} mi · Closing: ${this.amount(r.readings.closing_miles)} mi` : 'No annual odometer readings recorded.'}</p>
        </div>
        <div class="page-header"><h3>Trip log</h3>${active ? '<button class="btn btn-primary" type="button" data-write onclick="VehicleMileagePage.tripForm()">+ Record trip</button>' : ''}</div>
        <div class="table-container"><table aria-label="Mileage trips"><thead><tr><th scope="col">Date</th><th scope="col">Category</th><th scope="col">Purpose / route</th><th scope="col" class="amount">Start</th><th scope="col" class="amount">End</th><th scope="col" class="amount">Miles</th><th scope="col">Status / actions</th></tr></thead><tbody>
        ${r.trips.map(t => `<tr><td>${escapeHtml(t.trip_date)}</td><td>${escapeHtml(this.label(t.category))}</td><td>${escapeHtml(t.purpose)}${t.origin || t.destination ? `<div>${escapeHtml(t.origin)} → ${escapeHtml(t.destination)}</div>` : ''}</td><td class="amount">${this.amount(t.start_miles)}</td><td class="amount">${this.amount(t.end_miles)}</td><td class="amount">${this.amount(t.distance_miles)}</td><td>${t.voided ? `Voided: ${escapeHtml(t.void_reason)}` : active ? `<button type="button" class="btn btn-sm btn-secondary" data-write onclick="VehicleMileagePage.tripForm(${t.id})">Edit</button> <button type="button" class="btn btn-sm btn-secondary" data-write data-destructive onclick="VehicleMileagePage.voidForm(${t.id})">Void</button>` : 'Recorded'}</td></tr>`).join('') || '<tr><td colspan="7">No trips recorded for this year.</td></tr>'}
        </tbody></table></div>
        <div class="page-header" style="margin-top:16px"><h3>Linked actual expenses</h3>${active ? '<button class="btn btn-secondary" type="button" data-write onclick="VehicleMileagePage.expenseForm()">+ Link posted expense</button>' : ''}</div>
        <p>Reviewed direct expense splits only. Linked total: <strong>${escapeHtml(r.linked_expense_total)}</strong>. ${r.stale_expense_count ? `${r.stale_expense_count} changed or voided link(s) excluded.` : ''} These are accounting evidence, not a deduction calculation.</p>
        <div class="table-container"><table aria-label="Linked expenses"><thead><tr><th scope="col">Source date</th><th scope="col">Journal / split</th><th scope="col">Category</th><th scope="col" class="amount">Recorded amount</th><th scope="col">Status / actions</th></tr></thead><tbody>
        ${r.expenses.map(e => `<tr><td>${escapeHtml(e.source_date)}</td><td><a href="#/journal/${e.source_transaction_id}" onclick="return App.openOver(event,this.getAttribute('href'))">Journal ${e.source_transaction_id}</a> / ${e.source_line_id}</td><td>${escapeHtml(this.label(e.category))}</td><td class="amount">${escapeHtml(e.amount)}</td><td>${escapeHtml(this.label(e.status))}${active ? ` <button class="btn btn-sm btn-secondary" type="button" data-write onclick="VehicleMileagePage.unlinkForm(${e.id})">Unlink</button>` : ''}</td></tr>`).join('') || '<tr><td colspan="5">No active expense links.</td></tr>'}
        </tbody></table></div>
        ${r.revoked_expenses?.length ? `<details style="margin:8px 0"><summary>Retired links (${r.revoked_expenses.length})</summary><ul>${r.revoked_expenses.map(e => `<li>Journal ${e.source_transaction_id}, split ${e.source_line_id}: ${escapeHtml(e.amount)} — unlinked</li>`).join('')}</ul></details>` : ''}
        <p style="margin-top:12px"><strong>Tax method: not selected.</strong> Mileage and actual expense evidence are separate. No standard-mileage rate or actual-expense deduction is calculated or posted here.</p>`;
    },
    field(name, label, value = '', attrs = '') {
        return `<div class="form-group"><label for="vm-${name}">${escapeHtml(label)}</label><input id="vm-${name}" name="${name}" value="${escapeHtml(value)}" ${attrs}></div>`;
    },
    odo(name, label, value = '') {
        return this.field(name, label, value, 'type="text" inputmode="decimal" pattern="[0-9]{1,7}(\\.[0-9]{1,2})?" maxlength="10" required');
    },
    openForm(title, fields, submitLabel, handler, { wide = false } = {}) {
        const ctx = this.context();
        if (App.isLocked() || ctx.view?.company !== ctx.company || ctx.view?.seq !== ctx.seq) return;
        openModal(title, `<form id="vm-form"><div class="form-grid">${fields}</div>
            <div id="vm-error" role="alert" style="margin-top:8px"></div>
            <div class="form-actions"><button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button><button type="submit" class="btn btn-primary">${escapeHtml(submitLabel)}</button></div></form>`, { wide, onClose: () => { ctx.closed = true; } });
        const form = document.getElementById('vm-form');
        form.addEventListener('submit', async e => {
            e.preventDefault();
            if (!this.current(ctx, form) || App.isLocked()) { toast('The company or page changed. Reopen the form.', 'error'); return; }
            if (form.dataset.busy) return;
            const error = form.querySelector('#vm-error');
            const data = Object.fromEntries(new FormData(form));
            const enabled = [...form.elements].filter(el => !el.disabled);
            form.dataset.busy = '1';
            enabled.forEach(el => { el.disabled = true; });
            error.textContent = '';
            try {
                const hash = await handler(data, form, ctx);
                if (this.current(ctx, form)) { closeModal(); toast('Evidence saved. No journal was posted.'); App.navigate(hash || location.hash); }
            } catch (err) {
                if (this.current(ctx, form)) error.textContent = err.message || 'Could not save evidence.';
            } finally {
                delete form.dataset.busy;
                enabled.forEach(el => { el.disabled = false; });
            }
        });
        return { form, ctx };
    },
    vehicleForm(edit = false) {
        const v = edit ? this.view.selected : null, year = this.view.year;
        const recordId = edit ? null : this.uuid();
        this.openForm(edit ? 'Edit vehicle' : 'Register vehicle',
            this.field('name', 'Vehicle name', v?.name || '', 'required maxlength="200"')
            + this.field('description', 'Description / identifier', v?.description || '', 'maxlength="1000"')
            + (edit ? `<div class="form-group"><label for="vm-active">Status</label><select id="vm-active" name="active"><option value="true"${v.active ? ' selected' : ''}>Active</option><option value="false"${!v.active ? ' selected' : ''}>Archived (retain history)</option></select></div>` : ''), 'Save vehicle', async data => {
                const body = { name: data.name, description: data.description };
                const result = edit ? await API.put(this.endpoint(v.id, ''), { ...body, active: data.active === 'true', revision: v.revision })
                    : await API.post(`${this.base}/vehicles`, { ...body, record_id: recordId });
                return this.url(result.id, year);
            });
    },
    tripForm(id = null) {
        const { selected: v, report, year } = this.view;
        const t = id == null ? null : report.trips.find(row => row.id === id && !row.voided);
        if (!v.active || (id != null && !t)) return;
        const recordId = t ? null : this.uuid();
        const defaultDate = todayISO().startsWith(String(year)) ? todayISO() : `${year}-01-01`;
        const fields = this.field('trip_date', 'Trip date', t?.trip_date || defaultDate, 'type="date" required')
            + `<div class="form-group"><label for="vm-category">Category</label><select id="vm-category" name="category">${this.options(this.tripCategories, t?.category || 'business')}</select></div>`
            + this.odo('start_miles', 'Starting odometer (mi)', t?.start_miles || '')
            + this.odo('end_miles', 'Ending odometer (mi)', t?.end_miles || '')
            + this.field('origin', 'From', t?.origin || '', 'maxlength="200"')
            + this.field('destination', 'To', t?.destination || '', 'maxlength="200"')
            + `<div class="form-group full-width"><label for="vm-purpose">Purpose (required for business)</label><textarea id="vm-purpose" name="purpose" maxlength="1000">${escapeHtml(t?.purpose || '')}</textarea></div>`;
        this.openForm(t ? 'Edit mileage trip' : 'Record mileage trip', fields, 'Save trip', async data => {
            const body = { ...data };
            const result = t ? await API.put(this.endpoint(v.id, `/trips/${t.id}`), { ...body, revision: t.revision })
                : await API.post(this.endpoint(v.id, '/trips'), { ...body, record_id: recordId });
            return this.url(v.id, result.trip_date.slice(0,4));
        });
    },
    voidForm(id) {
        const { selected: v, report, year } = this.view;
        const t = report.trips.find(row => row.id === id && !row.voided);
        if (!v.active || !t) return;
        this.openForm('Void mileage trip', `<p class="full-width">The trip stays in history but is excluded from annual totals.</p>${this.field('reason','Reason for voiding','','required maxlength="1000"')}`, 'Void trip', async data => {
            await API.post(this.endpoint(v.id, `/trips/${id}/void`), { revision: t.revision, reason: data.reason });
            return this.url(v.id, year);
        });
    },
    readingsForm() {
        const { selected: v, report, year } = this.view, r = report.readings;
        if (!v.active) return;
        this.openForm(`Annual odometer readings — ${year}`, '<p class="full-width">Enter the actual calendar-year boundary readings. Gaps stay unclassified; do not estimate personal mileage from missing trips.</p>'
            + this.odo('opening_miles', 'Opening odometer (mi)', r?.opening_miles || '')
            + this.odo('closing_miles', 'Closing odometer (mi)', r?.closing_miles || ''), 'Save readings', async data => {
                await API.put(this.endpoint(v.id, `/readings/${year}`), { ...data, revision: r?.revision || 0 });
                return this.url(v.id, year);
            });
    },
    async expenseForm() {
        const { selected: v, year } = this.view;
        if (!v.active) return;
        const recordId = this.uuid();
        let choices = [], offset = 0, loadVersion = 0;
        const opened = this.openForm('Link existing expense', `<p class="full-width">Select a posted direct expense split. The link never posts a journal or claims a deduction.</p>
            <div class="form-group full-width"><label for="vm-line-id">Find exact split ID (optional)</label><div class="btn-group"><input id="vm-line-id" type="number" min="1" step="1"><button id="vm-find" type="button" class="btn btn-secondary">Find</button></div></div>
            <div class="form-group full-width"><label for="vm-source">Expense split</label><select id="vm-source" name="source" required><option value="">Choose an expense</option></select><div class="btn-group"><button type="button" class="btn btn-secondary btn-sm" id="vm-prev">Previous</button><button type="button" class="btn btn-secondary btn-sm" id="vm-next">Next</button></div></div>
            <div class="form-group"><label for="vm-exp-category">Expense category</label><select name="category" id="vm-exp-category">${this.options(this.expenseCategories,'fuel')}</select></div><p id="vm-candidate-detail" class="full-width" role="status"></p>`, 'Link expense', async data => {
                const choice = choices.find(c => String(c.source_line_id) === data.source);
                if (!choice) throw new Error('Select an eligible expense split.');
                await API.post(this.endpoint(v.id, '/expenses'), { record_id: recordId, source_line_id: choice.source_line_id, source_hash: choice.source_hash, category: data.category });
                return this.url(v.id, year);
            }, { wide: true });
        if (!opened) return;
        const { form, ctx } = opened;
        const pick = form.querySelector('#vm-source'), prev = form.querySelector('#vm-prev'), next = form.querySelector('#vm-next'), detail = form.querySelector('#vm-candidate-detail'), exact = form.querySelector('#vm-line-id');
        const submit = form.querySelector('button[type=submit]');
        const show = () => {
            const choice = choices.find(c => String(c.source_line_id) === pick.value);
            detail.textContent = choice ? `${choice.source_date} | ${choice.account_name} | ${choice.amount} | Journal ${choice.source_transaction_id}, split ${choice.source_line_id} | ${choice.description}` : 'Choose an expense from the list.';
            submit.disabled = !choice;
        };
        const load = async (page = 0, lineId = '') => {
            const version = ++loadVersion; choices = []; pick.replaceChildren(new Option('Loading…','')); submit.disabled = true; prev.disabled = true; next.disabled = true;
            try {
                const q = new URLSearchParams({ year: String(year), offset: String(page), limit: '100' });
                if (lineId) q.set('line_id', lineId);
                const items = await API.get(`${this.base}/expense-candidates?${q}`);
                if (!this.current(ctx,form) || version !== loadVersion) return;
                choices = items; offset = page;
                pick.replaceChildren(new Option(items.length ? 'Choose an expense' : 'No matching eligible expenses',''), ...items.map(c => new Option(`${c.source_date} | ${c.account_name} | ${c.amount} | #${c.source_line_id}`, String(c.source_line_id))));
                prev.disabled = !!lineId || offset === 0; next.disabled = !!lineId || items.length < 100; show();
            } catch (err) {
                if (this.current(ctx,form) && version === loadVersion) { detail.textContent = err.message; pick.replaceChildren(new Option('Could not load expenses','')); }
            }
        };
        pick.addEventListener('change',show);
        form.querySelector('#vm-find').addEventListener('click', () => { if (exact.reportValidity()) load(0,exact.value); });
        prev.addEventListener('click',()=>load(Math.max(0,offset-100)));
        next.addEventListener('click',()=>load(offset+100));
        await load();
    },
    unlinkForm(id) {
        const { selected: v, report, year } = this.view;
        const link = report.expenses.find(row => row.id === id);
        if (!v.active || !link) return;
        this.openForm('Unlink vehicle expense', `<p class="full-width">Remove the vehicle assignment to journal ${link.source_transaction_id}, split ${link.source_line_id}? The original accounting entry and retired evidence remain intact.</p>`, 'Unlink expense', async () => {
            await API.del(this.endpoint(v.id, `/expenses/${id}`));
            return this.url(v.id, year);
        });
    },
    async exportEvidence() {
        const ctx = this.context(), { selected: v, year } = ctx.view;
        if (!v || ctx.view.company !== ctx.company || ctx.view.seq !== ctx.seq) return;
        try {
            // Fresh report: never silently export an outdated screen's values.
            const r = await API.get(this.endpoint(v.id, `/annual/${year}`));
            if (!this.current(ctx)) return;
            const blob = new Blob([JSON.stringify(r,null,2)+'\n'],{type:'application/json'});
            const filename = `vehicle-${v.record_id}-${year}.json`;
            if (window.SlowbooksDesktop?.saveFile && await window.SlowbooksDesktop.saveFile(blob,filename)) return;
            if (!this.current(ctx)) return;
            const url = URL.createObjectURL(blob), a = document.createElement('a');
            a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
            setTimeout(() => URL.revokeObjectURL(url),1000);
        } catch(err) { if (this.current(ctx)) toast(err.message,'error'); }
    },
};
