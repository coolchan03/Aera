/** Reviewed tax workpaper evidence attached to the existing fixed asset
 * register. No rate tables, tax return calculations, or journal postings. */
const FixedAssetEvidence = {
    state: null,
    company() { return Store.get('slowbooks_company') || null; },
    current(s) {
        return !!s && this.state === s && !s.closed && !App._overtaken(s.seq)
            && this.company() === s.company && s.root?.isConnected
            && !document.getElementById('modal-overlay').classList.contains('hidden');
    },
    url(s, path = '') { return `/fixed-assets/${s.assetId}${path}`; },
    text(value) { return escapeHtml(value == null ? 'Not recorded' : String(value)); },
    money(value) { return value == null ? 'Not recorded' : '$' + this.text(value); },
    sync(s) {
        if (typeof App.lockForms === 'function') App.lockForms(s.root);
        if (typeof App.hideWriteControls === 'function') App.hideWriteControls(s.root);
    },
    focus(s) {
        s.root.querySelector('input:not(:disabled), select:not(:disabled), button:not(:disabled)')?.focus();
    },
    async show(assetId) {
        const s = { assetId, seq: App._navSeq, company: this.company(), closed: false, busy: false };
        this.state = s;
        openModal('Fixed asset tax evidence', '<div id="fa-evidence"><p role="status">Loading reviewed evidence…</p></div>',
            { wide: true, onClose: () => { s.closed = true; } });
        s.root = document.getElementById('fa-evidence');
        await this.refresh(s);
    },
    async refresh(s) {
        try {
            const report = await API.get(this.url(s, '/tax-evidence'));
            if (!this.current(s)) return;
            s.report = report;
            this.render(s);
        } catch (err) {
            if (this.current(s)) {
                s.root.innerHTML = '<p role="alert">' + this.text(err.message) + '</p><button type="button" class="btn btn-secondary" onclick="closeModal()">Close</button>';
                this.focus(s);
            }
        }
    },
    render(s) {
        if (!this.current(s)) return;
        const r = s.report, b = r.book, editable = !App.isLocked();
        const rows = r.tax_records.map((t, i) => `<tr>
            <td>${this.text(t.jurisdiction)} / ${t.year}</td><td>${this.text(t.classification)}</td>
            <td class="amount">${this.text(t.business_use_percent)}%</td><td class="amount">${this.money(t.opening_basis)}</td>
            <td class="amount">${this.money(t.basis_before_depreciation)}</td><td class="amount">${this.money(t.depreciation)}</td>
            <td class="amount">${this.money(t.remaining_basis)}${t.basis_timing === 'before_disposal' ? '<div>Before disposal</div>' : ''}</td>
            <td>${t.asset_source_status === 'changed' ? 'Asset details changed — review required. ' : ''}${t.continuity === 'mismatch' ? 'Prior basis does not match. ' : t.continuity === 'gap' ? 'Missing intervening year. ' : ''}Revision ${t.revision}</td>
            <td>${editable ? `<button type="button" class="btn btn-sm btn-secondary" data-write onclick="FixedAssetEvidence.taxForm(${i})">Revise</button> <button type="button" class="btn btn-sm btn-secondary" data-write onclick="FixedAssetEvidence.withdrawForm(${i})">Withdraw</button>` : ''}
                <button type="button" class="btn btn-sm btn-secondary" onclick="FixedAssetEvidence.history(${i})">History</button></td></tr>`).join('');
        const group = links => links.map(l => `<li>${this.text(l.component.asset_number)} — ${this.text(l.component.name)} · ${this.money(l.component.purchase_price)} (${this.text(l.component.status)})
            ${l.source_status === 'changed' ? '<strong>Source details changed.</strong>' : ''}
            <div>${this.text(l.note)}</div>${l.active ? editable ? `<button type="button" class="btn btn-sm btn-secondary" data-write onclick="FixedAssetEvidence.retireForm(${l.id})">Retire link</button>` : '' : `<div>Retired: ${this.text(l.retirement_reason)}</div>`}</li>`).join('');
        s.root.innerHTML = `<h3>${this.text(b.asset_number)} — ${this.text(b.name)}</h3>
            <p>Purchased ${this.text(b.purchase_date)} · In service ${this.text(b.placed_in_service_date)} · ${this.text(b.status)}</p>
            <div class="table-container"><table aria-label="Book register values"><thead><tr><th scope="col">Book cost</th><th scope="col">Book accumulated depreciation</th><th scope="col">Book value</th></tr></thead>
            <tbody><tr><td>${this.money(b.purchase_price)}</td><td>${this.money(b.accumulated_depreciation)}</td><td>${this.money(b.book_value)}</td></tr></tbody></table></div>
            <p style="margin-top:12px"><strong>Tax workpapers (nonposting)</strong> — Enter reviewed tax-basis amounts, already reflecting the applicable business-use and tax treatment. Nothing is multiplied by business use or posted to the financial books. Federal and state records are separate.</p>
            <div class="form-actions" style="justify-content:flex-start; margin:8px 0">
                ${editable ? '<button type="button" class="btn btn-primary" data-write onclick="FixedAssetEvidence.taxForm()">+ Tax record</button>' : ''}
                <button type="button" class="btn btn-secondary" onclick="FixedAssetEvidence.exportEvidence()">Export current evidence JSON</button>
            </div>
            <div class="table-container"><table aria-label="Tax basis records"><thead><tr><th scope="col">Jurisdiction / year</th><th scope="col">Tax class</th><th scope="col" class="amount">Business use</th><th scope="col" class="amount">Opening basis</th><th scope="col" class="amount">Before depreciation</th><th scope="col" class="amount">Tax depreciation</th><th scope="col" class="amount">Remaining basis</th><th scope="col">Review</th><th scope="col">Actions</th></tr></thead><tbody>
            ${rows || '<tr><td colspan="9">No tax workpaper records. Missing evidence is not zero.</td></tr>'}</tbody></table></div>
            ${r.withdrawn_records.length ? `<details><summary>Withdrawn tax records (${r.withdrawn_records.length})</summary><ul>${r.withdrawn_records.map((t,i)=>`<li>${this.text(t.jurisdiction)} / ${t.year} — ${this.text(t.correction_reason)} · Revision ${t.revision} <button type="button" class="btn btn-sm btn-secondary" onclick="FixedAssetEvidence.history(${i},0,true)">History</button>${editable ? ` <button type="button" class="btn btn-sm btn-secondary" data-write onclick="FixedAssetEvidence.taxForm(${i},true)">Replace withdrawn record</button>` : ''}</li>`).join('')}</ul></details>` : ''}
            <h3 style="margin-top:16px">Capital improvement components</h3>
            <p>Link separately registered improvement assets. Each retains its own cost, service date, book depreciation and tax records; a link never adds cost again or combines disposal entries.</p>
            ${r.parent_component ? `<p>Parent: ${this.text(r.parent_component.parent.asset_number)} — ${this.text(r.parent_component.parent.name)}${r.parent_component.source_status === 'changed' ? ' (source details changed)' : ''}</p>` : ''}
            ${editable && b.status === 'registered' && !r.parent_component ? '<button type="button" class="btn btn-secondary" data-write onclick="FixedAssetEvidence.componentForm()">+ Link registered component</button>' : ''}
            <ul aria-label="Active components">${group(r.components) || '<li>No active components.</li>'}</ul>
            ${r.retired_components.length ? `<details><summary>Retired component links (${r.retired_components.length})</summary><ul>${group(r.retired_components)}</ul></details>` : ''}
            ${r.retired_parent_components.length ? `<details><summary>Retired parent links (${r.retired_parent_components.length})</summary><ul>${r.retired_parent_components.map(l=>`<li>${this.text(l.parent.asset_number)} — ${this.text(l.parent.name)}: ${this.text(l.retirement_reason)}</li>`).join('')}</ul></details>` : ''}
            <p role="alert" id="fa-error"></p><div class="form-actions"><button type="button" class="btn btn-secondary" onclick="closeModal()">Close</button></div>`;
        this.sync(s); this.focus(s);
    },
    field(name,label,value,attrs='') {
        return `<div class="form-group"><label for="fa-${name}">${this.text(label)}</label><input id="fa-${name}" name="${name}" value="${this.text(value ?? '')}" ${attrs}></div>`;
    },
    textarea(name,label,value,required=false) {
        return `<div class="form-group full-width"><label for="fa-${name}">${this.text(label)}</label><textarea id="fa-${name}" name="${name}" rows="2" maxlength="2000"${required ? ' required' : ''}>${this.text(value ?? '')}</textarea></div>`;
    },
    amountField(name,label,value) {
        return this.field(name,label,value,'type="text" inputmode="decimal" maxlength="16" pattern="[0-9]{1,13}(\\.[0-9]{1,2})?" required');
    },
    form(s,title,fields,submit,handler) {
        if (!this.current(s) || App.isLocked() || s.busy) return;
        s.root.innerHTML = `<h3>${this.text(title)}</h3><form id="fa-evidence-form"><div class="form-grid">${fields}</div>
            <p role="alert" id="fa-error"></p><div class="form-actions"><button type="button" class="btn btn-secondary" onclick="FixedAssetEvidence.back()">Cancel</button><button type="submit" class="btn btn-primary" data-write>${this.text(submit)}</button></div></form>`;
        this.sync(s); this.focus(s);
        const form=s.root.querySelector('form');
        form.addEventListener('submit', async e => {
            e.preventDefault();
            if (App.isLocked() || !this.current(s) || s.busy || !form.isConnected) return;
            const data=Object.fromEntries(new FormData(form));
            const enabled=[...form.elements].filter(el=>!el.disabled);
            s.busy=true; enabled.forEach(el=>{el.disabled=true;});
            form.querySelector('#fa-error').textContent='';
            try {
                await handler(data);
                if (this.current(s)) { toast('Evidence saved. No journal was posted.'); await this.refresh(s); }
            } catch(err) {
                if (this.current(s) && form.isConnected) form.querySelector('#fa-error').textContent=err.message || 'Unable to save evidence.';
            } finally { s.busy=false; enabled.forEach(el=>{el.disabled=false;}); }
        });
    },
    back() { const s=this.state; if (s && !s.busy) this.render(s); },
    taxForm(index=null,withdrawn=false) {
        const s=this.state;
        if (!this.current(s) || App.isLocked()) return;
        const r=index==null ? null : (withdrawn ? s.report.withdrawn_records : s.report.tax_records)[index];
        if (index!=null && !r) return;
        const year=r?.year || Math.max(+s.report.book.purchase_date.slice(0,4),Math.min(+todayISO().slice(0,4),s.report.book.disposal_date ? +s.report.book.disposal_date.slice(0,4) : 2199));
        const states=['US-FED', ...'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(' ').map(x=>'US-'+x)];
        const choices=states.map(x=>`<option value="${x}"${x===(r?.jurisdiction || 'US-FED') ? ' selected' : ''}>${x==='US-FED' ? 'Federal (US-FED)' : x}</option>`).join('');
        const fields=(r ? `<p class="full-width">${this.text(r.jurisdiction)} / ${r.year} — revise record ${r.revision}. Previous revisions are retained.</p>` :
            this.field('year','Calendar tax year',year,'type="number" min="1900" max="2199" step="1" required')+`<div class="form-group"><label for="fa-jurisdiction">Jurisdiction</label><select id="fa-jurisdiction" name="jurisdiction">${choices}</select></div>`)
            + `<div class="form-group"><label for="fa-classification">Tax classification</label><select id="fa-classification" name="classification" required><option value=""${r ? '' : ' selected'}>Choose reviewed class</option><option value="depreciable"${r?.classification==='depreciable' ? ' selected' : ''}>Depreciable</option><option value="nondepreciable"${r?.classification==='nondepreciable' ? ' selected' : ''}>Nondepreciable</option></select></div>`
            + this.field('business_use_percent','Reviewed business use (%)',r?.business_use_percent,'type="text" inputmode="decimal" maxlength="6" pattern="[0-9]{1,3}(\\.[0-9]{1,2})?" required')
            + this.textarea('classification_reason','Classification and business-use support',r?.classification_reason,true)
            + '<p class="full-width">Enter amounts from reviewed tax workpapers, not book values. Use explicit zero where applicable. In a disposal year, record remaining basis immediately before disposal, not sale proceeds.</p>'
            + this.amountField('opening_basis','Opening adjusted tax basis',r?.opening_basis)
            + this.amountField('basis_increases','Basis increases (excluding opening)',r?.basis_increases)
            + this.amountField('basis_decreases','Basis decreases other than depreciation',r?.basis_decreases)
            + this.amountField('depreciation','Tax depreciation / expensing entered',r?.depreciation)
            + this.textarea('adjustment_explanation','Basis adjustment explanation (required for changes)',r?.adjustment_explanation)
            + this.textarea('source_reference','Reviewed workpaper / supporting record reference',r?.source_reference,true)
            + this.textarea('correction_reason',r ? 'Reason for correction' : 'Reason for initial record',null,true);
        this.form(s,r ? 'Revise tax workpaper evidence' : 'Record tax workpaper evidence',fields,'Save evidence',async data=>{
            const y=r?.year || data.year, j=r?.jurisdiction || data.jurisdiction;
            delete data.year; delete data.jurisdiction;
            await API.put(this.url(s,`/tax-evidence/${y}/${encodeURIComponent(j)}`),{...data,expected_revision:r?.revision||0,expected_asset_source:s.report.book_source_token});
        });
    },
    withdrawForm(index) {
        const s=this.state, r=s?.report?.tax_records[index];
        if(!this.current(s)||!r) return;
        this.form(s,'Withdraw incorrect tax record',`<p class="full-width">Withdraw ${this.text(r.jurisdiction)} / ${r.year}. Prior amounts remain in the revision history, but this record will no longer be included among current tax evidence.</p>`+this.textarea('reason','Reason for withdrawal',null,true),'Withdraw record',async data=>{
            await API.post(this.url(s,`/tax-evidence/${r.year}/${encodeURIComponent(r.jurisdiction)}/withdraw`),{reason:data.reason,expected_revision:r.revision,expected_asset_source:s.report.book_source_token});
        });
    },
    async history(index,offset=0,withdrawn=false) {
        const s=this.state, r=(withdrawn ? s?.report?.withdrawn_records : s?.report?.tax_records)?.[index];
        if (!this.current(s) || !r || s.busy) return;
        s.busy=true;
        try {
            const rows=await API.get(this.url(s,`/tax-evidence/${r.year}/${encodeURIComponent(r.jurisdiction)}/history?offset=${offset}&limit=100`));
            if (!this.current(s)) return;
            s.root.innerHTML=`<h3>${this.text(r.jurisdiction)} / ${r.year} — revision history</h3>
                ${rows.map(row=>`<details><summary>Revision ${row.revision} · ${this.text(row.created_at)} · Remaining basis ${this.money(row.remaining_basis)}</summary><dl>
                ${Object.entries(row).filter(([k])=>!['asset_snapshot'].includes(k)).map(([k,v])=>`<dt>${this.text(k.replaceAll('_',' '))}</dt><dd>${this.text(v)}</dd>`).join('')}
                </dl><pre style="white-space:pre-wrap">${this.text(JSON.stringify(row.asset_snapshot,null,2))}</pre></details>`).join('') || '<p>No more revisions.</p>'}
                <div class="form-actions">${offset ? `<button type="button" class="btn btn-secondary" onclick="FixedAssetEvidence.history(${index},${offset-100},${withdrawn})">Previous</button>` : ''}${rows.length===100 ? `<button type="button" class="btn btn-secondary" onclick="FixedAssetEvidence.history(${index},${offset+100},${withdrawn})">Next</button>` : ''}<button type="button" class="btn btn-secondary" onclick="FixedAssetEvidence.back()">Back to evidence</button></div>`;
            this.sync(s);this.focus(s);
        } catch(err) { if(this.current(s)) toast(err.message,'error'); }
        finally { s.busy=false; }
    },
    async componentForm() {
        const s=this.state;
        if(!this.current(s)||App.isLocked()||s.busy) return;
        s.busy=true;
        let all;
        try { all=await API.get('/fixed-assets?include_disposed=false'); }
        catch(err) { if(this.current(s)) toast(err.message,'error'); return; }
        finally { s.busy=false; }
        if(!this.current(s)||App.isLocked()) return;
        const existing=new Set(s.report.components.map(l=>l.component.id));
        const opts=all.filter(a=>a.id!==s.assetId && a.purchase_date>=s.report.book.purchase_date && !existing.has(a.id))
            .map(a=>`<option value="${a.id}">${this.text(a.asset_number)} — ${this.text(a.name)}</option>`).join('');
        this.form(s,'Link a separately registered capital improvement',`<p class="full-width">Register the improvement through the normal Fixed Assets workflow first. This link groups records for review; it does not post or transfer the component's basis.</p><div class="form-group full-width"><label for="fa-component">Improvement asset</label><select id="fa-component" name="component_asset_id" required><option value="">Choose an asset</option>${opts}</select></div>`+this.textarea('note','Improvement description / support',null,true),'Link component',async data=>{
            await API.post(this.url(s,'/components'),{component_asset_id:Number(data.component_asset_id),note:data.note});
        });
    },
    retireForm(id) {
        const s=this.state;
        if(!this.current(s)||!s.report.components.some(l=>l.id===id)) return;
        this.form(s,'Retire component link',`<p class="full-width">This removes the grouping only. It does not dispose of the improvement, change its cost, or delete the link history.</p>`+this.textarea('reason','Reason for retiring link',null,true),'Retire link',async data=>{
            await API.post(this.url(s,`/components/${id}/retire`),data);
        });
    },
    async exportEvidence() {
        const s=this.state;
        if(!this.current(s)||s.busy) return;
        s.busy=true;
        try {
            const fresh=await API.get(this.url(s,'/tax-evidence'));
            if(!this.current(s)) return;
            const blob=new Blob([JSON.stringify(fresh,null,2)+'\n'],{type:'application/json'});
            const href=URL.createObjectURL(blob), a=document.createElement('a');
            a.href=href; a.download=`fixed-asset-${s.assetId}-evidence.json`; a.click();
            setTimeout(()=>URL.revokeObjectURL(href),1000);
        } catch(err) { if(this.current(s)) toast(err.message,'error'); }
        finally { s.busy=false; }
    }
};
