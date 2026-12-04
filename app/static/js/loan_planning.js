/** Nonposting loan planning. The bank payment review remains the posting path. */
const LoanPlanningPage = {
    result: null,
    requestSeq: 0,
    saved: null,
    base: "/loan-planning",
    company() { return Store.get('slowbooks_company') || null; },
    current(ctx, form) {
        return !App._overtaken(ctx.nav) && this.company() === ctx.company &&
            this.requestSeq === ctx.request && document.getElementById('loan-plan-form') === form;
    },
    field(name, label, value, attrs = '') {
        return `<div class="form-group"><label for="lp-${name}">${escapeHtml(label)}</label><input id="lp-${name}" name="${name}" value="${escapeHtml(value)}" ${attrs}></div>`;
    },
    select(name, label, values, selected) {
        return `<div class="form-group"><label for="lp-${name}">${escapeHtml(label)}</label><select id="lp-${name}" name="${name}">${values.map(([v,l])=>`<option value="${v}"${v===selected?' selected':''}>${escapeHtml(l)}</option>`).join('')}</select></div>`;
    },
    async open() {
        const nav=App._navSeq, company=this.company();
        let profiles={items:[],next_offset:null}, accounts=[], error='';
        try {
            [profiles,accounts]=await Promise.all([
                API.get(this.base+'/profiles?include_archived=true'), API.get(this.base+'/principal-accounts')]);
        } catch(err) { error=err.message || 'Saved profiles could not be loaded.'; }
        if(App._overtaken(nav)||this.company()!==company)return '';
        return this.render({profiles,accounts,error});
    },
    render({profiles={items:[],next_offset:null}, accounts=[], error=''} = {}) {
        this.requestSeq++; this.result = null;
        this.saved={nav:App._navSeq,company:this.company(),profiles,accounts,loaded:null,dirty:false,busy:false,
            createKey:null,statementKey:null,revisions:{items:[],next_offset:null},checks:{items:[],next_offset:null}};
        const cash = 'inputmode="decimal" maxlength="16" pattern="[0-9]{1,13}(\\.[0-9]{1,2})?"';
        const frequencies = [['weekly','Weekly'],['biweekly','Every two weeks'],['monthly','Monthly'],['quarterly','Quarterly'],['annual','Annual']];
        return `<div class="page-header"><h2>Loan schedules</h2><a href="#/banking" class="btn btn-secondary">Bank payment review</a></div>
          <p>Estimate future payments from a verified opening balance. This does not record a loan, adjust the ledger, or certify a lender balance.</p>
          ${this.profileToolbar(error)}
          <div class="card"><form id="loan-plan-form" onsubmit="LoanPlanningPage.preview(event)" oninput="LoanPlanningPage.invalidate(true)" onchange="LoanPlanningPage.invalidate(true)">
          <h3>Loan profile</h3><p>Optional metadata for an unsaved preview. Enter a name to save the forecast and its terms.</p>
          <div class="form-grid">
            ${this.field('profile_name','Loan name','','maxlength="200"')}
            ${this.field('lender','Lender','','maxlength="200"')}
            ${this.field('original_principal','Original principal (optional)','',cash)}
            ${this.field('commencement_date','Loan commencement (optional)','','type="date" min="1900-01-01" max="2199-12-31"')}
            <div class="form-group"><label for="lp-principal-account">Dedicated liability account (optional)</label><select id="lp-principal-account" name="principal_account_id" onchange="LoanPlanningPage.accountChanged()">${this.accountOptions(null)}</select><small>Required for comparing a lender balance with the ledger. The account must represent only this loan.</small></div>
            <div class="form-group"><label><input type="checkbox" name="dedicated_account_confirmed"> I confirm this liability account is dedicated to this loan</label></div>
            <div class="form-group"><label for="lp-profile-notes">Planning notes</label><textarea id="lp-profile-notes" name="profile_notes" rows="2" maxlength="4000"></textarea></div>
            <div class="form-group"><label for="lp-revision-reason">Reason for revision or archive</label><input id="lp-revision-reason" name="revision_reason" maxlength="1000"><small>Required when updating or archiving a saved loan.</small></div>
          </div><h3>Forecast terms</h3><div class="form-grid">
            ${this.field('balance_date','Opening balance date',todayISO(),'type="date" required min="1900-01-01" max="2199-12-31"')}
            ${this.field('beginning_balance','Beginning principal balance','',cash+' required')}
            ${this.field('apr_percent','Annual interest rate (%)','', 'inputmode="decimal" maxlength="10" required pattern="[0-9]{1,3}(\\.[0-9]{1,6})?"')}
            ${this.select('method','Interest method',[['compound','Periodic compound'],['simple','Simple actual/365']],'compound')}
            ${this.select('payment_frequency','Payment frequency',frequencies,'monthly')}
            ${this.select('compounding_frequency','Compounding frequency',[['daily','Daily'],...frequencies],'monthly')}
            ${this.field('installments','Number of installments','60','type="number" min="1" max="600" step="1" required')}
            ${this.field('regular_payment','Regular principal + interest payment','',cash+' placeholder="Auto for constant compound rate"')}
            ${this.field('fee_per_payment','Fee per payment','0',cash)}
            ${this.field('escrow_per_payment','Escrow per payment','0',cash)}
            <div class="form-group"><label for="lp-rate-changes">Rate changes (optional)</label><textarea id="lp-rate-changes" name="rate_changes" rows="3" maxlength="12000" placeholder="13: 7.5&#10;25: 8"></textarea><small>One installment number: new annual rate (%) per line.</small></div>
            <div class="form-group"><label for="lp-extra-principal">Extra principal (optional)</label><textarea id="lp-extra-principal" name="additional_principal" rows="3" maxlength="12000" placeholder="12: 500"></textarea><small>One installment number: additional principal amount per line.</small></div>
            <div class="form-group"><label><input type="checkbox" name="payoff_at_maturity"> Pay off any remaining principal on the last installment (balloon)</label></div>
          </div><div class="form-actions"><button type="submit" class="btn btn-primary" data-write>Preview schedule</button>
          <button type="button" class="btn btn-secondary" id="lp-save-profile" data-write onclick="LoanPlanningPage.saveProfile()">Save new loan</button>
          <button type="button" class="btn btn-secondary" id="lp-save-copy" data-write hidden onclick="LoanPlanningPage.saveProfile(true)">Save as new loan</button>
          <button type="button" class="btn btn-secondary" id="lp-archive-profile" data-write hidden onclick="LoanPlanningPage.archiveProfile()">Archive saved loan</button></div>
          <p id="lp-error" role="alert"></p></form></div><section id="lp-results" aria-live="polite"></section>
          <section id="lp-history" aria-live="polite"></section><section id="lp-check-history" aria-live="polite"></section>`;
    },
    // Saved-profile controls share the same page and API transport. Never
    // apply a response to a different company, route, or replaced form.
    profileToolbar(error='') {
        return `<div class="card" id="lp-profile-toolbar"><div class="page-header"><h3>Saved loans</h3></div>
          <div class="toolbar"><label for="lp-profile-select">Loan</label><select id="lp-profile-select">${this.profileOptions()}</select>
          <button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.loadSelected()">Load selected loan</button>
          <button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.refreshProfiles()">Refresh loans and accounts</button>
          <button type="button" class="btn btn-secondary" id="lp-more-profiles" ${this.saved.profiles.next_offset==null?'hidden':''} onclick="LoanPlanningPage.refreshProfiles(true)">Load more loans</button>
          <button type="button" class="btn btn-secondary" data-write onclick="LoanPlanningPage.newBlank()">New blank loan</button></div>
          <p id="lp-profile-status" role="status">${error ? escapeHtml(error) : 'No saved loan loaded. Loading another loan replaces the draft.'}</p></div>`;
    },
    profileOptions(selected=null) {
        return '<option value="">Choose a saved loan</option>'+this.saved.profiles.items.map(p=>
            `<option value="${p.id}"${p.id===selected?' selected':''}>${escapeHtml(p.name)}${p.lender?' — '+escapeHtml(p.lender):''}${p.active?'':' (archived)'}</option>`).join('');
    },
    accountOptions(selected, snapshot=null) {
        const loaded=this.saved.loaded;
        let options='<option value="">Not linked</option>';
        if(selected!=null && !this.saved.accounts.some(a=>a.id===selected)) {
            options+=`<option value="${selected}" selected>${escapeHtml(snapshot?.name || 'Unavailable liability account')} (review required)</option>`;
        }
        return options+this.saved.accounts.map(a=>{
            const claimed=a.claimed_by!=null && a.claimed_by!==loaded?.id;
            const name=[a.account_number,a.name].filter(Boolean).join(' — ');
            return `<option value="${a.id}"${a.id===selected?' selected':''}>${escapeHtml(name)}${claimed?' (claimed by another loan)':''}</option>`;
        }).join('');
    },
    accountChanged() {
        const ctx=this.profileContext();
        if(!ctx)return;
        const field=ctx.form.elements.namedItem('dedicated_account_confirmed');
        if(field)field.checked=false;
        this.invalidate(true);
    },
    profileContext() {
        const view=this.saved, form=document.getElementById('loan-plan-form');
        if(!view||!form||App._overtaken(view.nav)||view.company!==this.company())return null;
        return {view,form};
    },
    profileCurrent(ctx) {
        return !!ctx && this.saved===ctx.view && !App._overtaken(ctx.view.nav) &&
            ctx.view.company===this.company() && document.getElementById('loan-plan-form')===ctx.form;
    },
    async profileAction(fn, writable=false) {
        const ctx=this.profileContext();
        if(!ctx||ctx.view.busy||(writable&&App.isLocked()))return;
        ctx.view.busy=true;
        // Prevent a late profile load or save from overwriting edits made
        // during the request. The ordinary preview has its own sequence.
        this.invalidate();
        const regions=['lp-profile-toolbar','loan-plan-form','lp-history','lp-check-history'];
        const controls=regions.flatMap(id=>Array.from(document.getElementById(id)?.querySelectorAll('button,input,select,textarea')||[])).filter(x=>!x.disabled);
        for(const control of controls)control.disabled=true;
        try { await fn(ctx); }
        catch(err) { if(this.profileCurrent(ctx))this.profileStatus(err.message || 'Loan request failed.'); }
        finally {
            ctx.view.busy=false;
            if(this.profileCurrent(ctx)) {
                for(const control of controls)control.disabled=false;
                this.updateButtons();
                if(App.isLocked()) {
                    App.hideWriteControls?.(document.getElementById('page-content'));
                    App.lockForms?.(document.getElementById('page-content'));
                }
            }
        }
    },
    profileStatus(message) {
        const target=document.getElementById('lp-profile-status'); if(target)target.textContent=message;
    },
    savedHeader(message=null) {
        const p=this.saved?.loaded;
        if(message!=null)this.profileStatus(message);
        else if(p)this.profileStatus(`${p.name} — saved revision ${p.revision}${p.active?'':' (archived)'}${this.saved.dirty?' · Unsaved changes; save before comparing a statement.':''}`);
        else this.profileStatus('New unsaved loan draft.');
        this.updateButtons();
    },
    updateButtons() {
        const v=this.saved; if(!v)return;
        const p=v.loaded, save=document.getElementById('lp-save-profile'), copy=document.getElementById('lp-save-copy'), archive=document.getElementById('lp-archive-profile');
        if(save) {save.textContent=p?(p.active?'Save new revision':'Reactivate as new revision'):'Save new loan';save.disabled=v.busy||App.isLocked();}
        if(copy) {copy.hidden=!p;copy.disabled=v.busy||App.isLocked();}
        if(archive) {archive.hidden=!p?.active;archive.disabled=v.busy||App.isLocked();}
        const check=document.getElementById('lp-save-check');
        if(check)check.disabled=v.busy||App.isLocked()||!p?.active||!p.principal_account_id||v.dirty;
    },
    refreshSelectors() {
        const select=document.getElementById('lp-profile-select');
        if(select) {
            const id=Number(select.value)||this.saved.loaded?.id||null;
            select.innerHTML=this.profileOptions(id);
        }
        const more=document.getElementById('lp-more-profiles');
        if(more)more.hidden=this.saved.profiles.next_offset==null;
        const account=document.getElementById('lp-principal-account');
        if(account) {
            const id=Number(account.value)||null;
            account.innerHTML=this.accountOptions(id,this.saved.loaded?.account_snapshot);
        }
    },
    async refreshProfiles(more=false) {
        return this.profileAction(async ctx=>{
            const offset=more?ctx.view.profiles.next_offset:0;
            if(offset==null)return;
            const [profiles,accounts]=await Promise.all([API.get(this.base+`/profiles?include_archived=true&offset=${offset}`),API.get(this.base+'/principal-accounts')]);
            if(!this.profileCurrent(ctx))return;
            if(more)profiles.items=[...ctx.view.profiles.items,...profiles.items.filter(p=>!ctx.view.profiles.items.some(old=>old.id===p.id))];
            if(ctx.view.loaded&&!profiles.items.some(p=>p.id===ctx.view.loaded.id))profiles.items.unshift(ctx.view.loaded);
            ctx.view.profiles=profiles;ctx.view.accounts=accounts;this.refreshSelectors();
            const listed=profiles.items.find(p=>p.id===ctx.view.loaded?.id);
            if(listed && listed.current_revision!==ctx.view.loaded.revision) {
                this.profileStatus('A newer revision exists. Load the saved loan again before saving or comparing a statement.');
            } else this.savedHeader();
        });
    },
    async loadSelected() {
        const id=Number(document.getElementById('lp-profile-select')?.value);
        if(!Number.isSafeInteger(id)||id<=0){this.profileStatus('Choose a saved loan first.');return;}
        return this.profileAction(async ctx=>{
            const [p,revisions,checks,accounts]=await Promise.all([API.get(this.base+`/profiles/${id}`),
                API.get(this.base+`/profiles/${id}/revisions`),API.get(this.base+`/profiles/${id}/statement-checks`),API.get(this.base+'/principal-accounts')]);
            if(!this.profileCurrent(ctx))return;
            ctx.view.accounts=accounts;this.applyLoaded(ctx,p,revisions,checks);
        });
    },
    setForm(form,data) {
        const values={profile_name:data.name,lender:data.lender,original_principal:data.original_principal,
            commencement_date:data.commencement_date,principal_account_id:data.principal_account_id,
            dedicated_account_confirmed:data.dedicated_account_confirmed,profile_notes:data.notes,revision_reason:'',...data.terms};
        values.rate_changes=data.terms.rate_changes.map(x=>`${x.period}: ${x.apr_percent}`).join('\n');
        values.additional_principal=data.terms.additional_principal.map(x=>`${x.period}: ${x.amount}`).join('\n');
        for(const [name,value] of Object.entries(values)) {
            const field=form.elements.namedItem(name); if(!field)continue;
            if(field.type==='checkbox')field.checked=!!value;
            else field.value=value==null?'':String(value);
        }
    },
    applyLoaded(ctx,p,revisions,checks) {
        if(!this.profileCurrent(ctx))return;
        const v=ctx.view;v.loaded=p;v.dirty=false;v.createKey=null;v.statementKey=null;
        v.revisions=revisions;v.checks=checks;
        // A just-created or just-revised item may not be in the current list.
        v.profiles.items=[p,...v.profiles.items.filter(old=>old.id!==p.id)];
        const account=document.getElementById('lp-principal-account');
        if(account)account.innerHTML=this.accountOptions(p.principal_account_id,p.account_snapshot);
        this.setForm(ctx.form,p.data);this.refreshSelectors();
        const select=document.getElementById('lp-profile-select');if(select)select.value=String(p.id);
        this.renderHistory();this.renderChecks();this.savedHeader();
    },
    newBlank() {
        const ctx=this.profileContext();if(!ctx||ctx.view.busy||App.isLocked())return;
        this.invalidate();ctx.form.reset();ctx.view.loaded=null;ctx.view.dirty=false;
        ctx.view.createKey=null;ctx.view.statementKey=null;ctx.view.revisions={items:[],next_offset:null};ctx.view.checks={items:[],next_offset:null};
        const account=document.getElementById('lp-principal-account');if(account)account.innerHTML=this.accountOptions(null);
        const select=document.getElementById('lp-profile-select');if(select)select.value='';
        this.renderHistory();this.renderChecks();this.savedHeader();
    },
    uuid() {
        if(typeof crypto.randomUUID==='function')return crypto.randomUUID();
        const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
        const hex=Array.from(bytes,x=>x.toString(16).padStart(2,'0')).join('');
        return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
    },
    profilePayload(form) {
        const f=new FormData(form),raw=k=>String(f.get(k)||'').trim();
        const id=raw('principal_account_id');
        if(!raw('profile_name'))throw new Error('Enter a loan name before saving.');
        return {name:raw('profile_name'),lender:raw('lender'),original_principal:raw('original_principal')||null,
            commencement_date:raw('commencement_date')||null,principal_account_id:id?Number(id):null,
            dedicated_account_confirmed:f.has('dedicated_account_confirmed'),notes:raw('profile_notes'),terms:this.payload(form)};
    },
    async saveProfile(asNew=false) {
        const context=this.profileContext();if(!context||context.view.busy||App.isLocked())return;
        if(!context.form.reportValidity())return;
        let data,reason;
        try {data=this.profilePayload(context.form);reason=String(new FormData(context.form).get('revision_reason')||'').trim();}
        catch(err){this.profileStatus(err.message);return;}
        const p=context.view.loaded, creating=asNew||!p;
        if(!creating&&!reason){this.profileStatus('Enter the reason for this revision.');return;}
        // Capture data before disabling the form (disabled inputs are not
        // submitted by FormData). Reuse the UUID until the save is confirmed.
        return this.profileAction(async ctx=>{
            let saved;
            if(creating) {
                ctx.view.createKey=ctx.view.createKey||this.uuid();
                saved=await API.post(this.base+'/profiles',{...data,record_id:ctx.view.createKey});
            } else saved=await API.put(this.base+`/profiles/${p.id}`,{...data,revision:p.revision,reason});
            if(!this.profileCurrent(ctx))return;
            const oldRevisions=creating?[]:ctx.view.revisions.items;
            this.applyLoaded(ctx,saved,{items:[saved,...oldRevisions.filter(r=>r.revision!==saved.revision)],next_offset:null},creating?{items:[],next_offset:null}:ctx.view.checks);
            try {
                const [revisions,checks,accounts]=await Promise.all([API.get(this.base+`/profiles/${saved.id}/revisions`),API.get(this.base+`/profiles/${saved.id}/statement-checks`),API.get(this.base+'/principal-accounts')]);
                if(!this.profileCurrent(ctx))return;
                ctx.view.accounts=accounts;ctx.view.revisions=revisions;ctx.view.checks=checks;this.refreshSelectors();this.renderHistory();this.renderChecks();
                this.savedHeader(`Saved ${saved.name}, revision ${saved.revision}. No ledger posting.`);
            } catch(err) {if(this.profileCurrent(ctx))this.profileStatus(`Saved revision ${saved.revision}. Refresh or reload the profile to update its history.`);}
        },true);
    },
    async archiveProfile() {
        const ctx=this.profileContext(), p=ctx?.view.loaded;
        if(!p?.active||ctx.view.busy||App.isLocked())return;
        const reason=String(new FormData(ctx.form).get('revision_reason')||'').trim();
        if(!reason){this.profileStatus('Enter a reason for archiving. Unsaved edits will not be retained.');return;}
        return this.profileAction(async c=>{
            const saved=await API.post(this.base+`/profiles/${p.id}/archive`,{revision:p.revision,reason});
            if(!this.profileCurrent(c))return;
            this.applyLoaded(c,saved,{items:[saved,...c.view.revisions.items],next_offset:c.view.revisions.next_offset},c.view.checks);
            this.savedHeader(`Archived ${saved.name}. Prior terms and checks are retained; no ledger posting.`);
        },true);
    },
    renderHistory() {
        const target=document.getElementById('lp-history'),v=this.saved,p=v?.loaded;
        if(!target)return;
        if(!p){target.textContent='';return;}
        const e=escapeHtml;
        target.innerHTML=`<div class="card" style="margin-top:12px"><div class="page-header"><h3>Saved forecast history</h3><button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.regenerate(${p.revision})">Regenerate saved schedule</button></div>
            <p>Revisions preserve the original terms; generating a forecast does not change the loan or ledger.</p>
            <div class="table-container"><table><thead><tr><th scope="col">Revision</th><th scope="col">Loan</th><th scope="col">Opening date</th><th scope="col" class="amount">Principal</th><th scope="col">Reason</th><th scope="col">Forecast</th></tr></thead><tbody>${v.revisions.items.map(r=>
                `<tr><td>${r.revision}${r.active?'':' (archived)'}</td><td>${e(r.name)}</td><td>${e(r.balance_date)}</td><td class="amount">${e(r.beginning_balance)}</td><td>${e(r.reason)}</td><td><button type="button" class="btn btn-sm btn-secondary" onclick="LoanPlanningPage.regenerate(${r.revision})">View revision</button> <button type="button" class="btn btn-sm btn-secondary" onclick="LoanPlanningPage.showRevision(${p.id},${r.revision})">Show terms</button></td></tr>`).join('')}</tbody></table></div><div id="lp-revision-detail" aria-live="polite"></div>
            ${v.revisions.next_offset==null?'':'<button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.moreHistory(\'revisions\')">Load more revisions</button>'}</div>`;
    },
    async showRevision(profileId, revision) {
        if(!Number.isSafeInteger(profileId)||!Number.isSafeInteger(revision)||revision<1)return;
        const r=await API.get(this.base+`/profiles/${profileId}/revisions/${revision}`);
        const target=document.getElementById('lp-revision-detail');
        if(!target)return;
        target.innerHTML=`<div class="card" style="margin-top:12px"><h4>Revision ${e(r.revision)} terms</h4><dl class="kv"><dt>Loan</dt><dd>${e(r.name)}</dd><dt>Opening date</dt><dd>${e(r.balance_date)}</dd><dt>Principal</dt><dd>${e(r.beginning_balance)}</dd><dt>Reason</dt><dd>${e(r.reason)}</dd></dl></div>`;
    },
    async regenerate(revision) {
        const p=this.saved?.loaded;if(!p||!Number.isSafeInteger(revision)||revision<1)return;
        return this.profileAction(async ctx=>{
            const result=await API.get(this.base+`/profiles/${p.id}/schedule?revision=${revision}`);
            if(!this.profileCurrent(ctx))return;
            const c={nav:ctx.view.nav,company:ctx.view.company,request:++this.requestSeq};
            this.result={ctx:c,form:ctx.form,result};
            document.getElementById('lp-results').innerHTML=this.resultHtml(result);
        });
    },
    async moreHistory(kind) {
        if(!['revisions','checks'].includes(kind))return;
        return this.profileAction(async ctx=>{
            const p=ctx.view.loaded,prev=ctx.view[kind];if(!p||prev.next_offset==null)return;
            const endpoint=kind==='checks'?'statement-checks':'revisions';
            const page=await API.get(this.base+`/profiles/${p.id}/${endpoint}?offset=${prev.next_offset}`);
            if(!this.profileCurrent(ctx))return;
            const key=kind==='checks'?'id':'revision';
            ctx.view[kind]={items:[...prev.items,...page.items.filter(x=>!prev.items.some(old=>old[key]===x[key]))],next_offset:page.next_offset};
            if(kind==='checks')this.renderChecks();else this.renderHistory();
        });
    },
    renderChecks() {
        const target=document.getElementById('lp-check-history'),v=this.saved,p=v?.loaded;
        if(!target)return;
        if(!p){target.textContent='';return;}
        const e=escapeHtml;
        const writable=!App.isLocked()&&p.active&&p.principal_account_id;
        const form=writable?`<form id="lp-statement-form" onsubmit="LoanPlanningPage.saveStatement(event)"><div class="form-grid">
            ${this.field('statement_date','Lender statement date',todayISO(),'type="date" min="1900-01-01" max="2199-12-31" required')}
            ${this.field('lender_principal','Principal shown by lender','','inputmode="decimal" maxlength="16" required pattern="[0-9]{1,13}(\\.[0-9]{1,2})?"')}
            ${this.field('statement_reference','Statement reference','','maxlength="250" required')}
            <div class="form-group"><label for="lp-statement-note">Comparison note</label><textarea id="lp-statement-note" name="statement_note" maxlength="4000" rows="2"></textarea></div></div>
            <div class="form-actions"><button id="lp-save-check" type="submit" class="btn btn-primary" data-write ${v.dirty?'disabled':''}>Compare and save check</button></div></form>`:'';
        target.innerHTML=`<div class="card" style="margin-top:12px"><h3>Lender statement balance checks</h3>
            <p>Compare the lender's stated principal with the dedicated account's dated accrual-ledger balance. A matching balance is not a full bank reconciliation, and no adjustment is posted. Uses saved revision ${p.revision}${p.account_snapshot?' — '+e(p.account_snapshot.name):' (no account linked)'}.</p>${form}
            <div id="lp-check-result" aria-live="polite"></div><div class="table-container"><table><thead><tr><th scope="col">Statement date</th><th scope="col">Reference</th><th scope="col" class="amount">Lender</th><th scope="col" class="amount">Ledger at check</th><th scope="col" class="amount">Difference</th><th scope="col">Status</th><th scope="col">Detail</th></tr></thead><tbody>${v.checks.items.map(c=>
                `<tr><td>${e(c.statement_date)}</td><td>${e(c.reference)}</td><td class="amount">${e(c.observed.lender_principal)}</td><td class="amount">${e(c.observed.ledger_principal)}</td><td class="amount">${e(c.observed.difference_ledger_minus_lender)}</td><td>${e(this.checkStatus(c.observed.status))}</td><td><button type="button" class="btn btn-sm btn-secondary" onclick="LoanPlanningPage.loadCheck(${c.id})">Review</button></td></tr>`).join('')||'<tr><td colspan="7">No saved statement checks.</td></tr>'}</tbody></table></div>
            ${v.checks.next_offset==null?'':'<button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.moreHistory(\'checks\')">Load more checks</button>'}</div>`;
    },
    checkStatus(status) {return {matches:'Balances match',difference:'Difference to investigate',no_ledger_activity:'No dated ledger activity'}[status]||'Review required';},
    checkHtml(c) {
        const e=escapeHtml;
        const value=(label,row)=>`<p><strong>${label}:</strong> Lender ${e(row.lender_principal)} · GL ${e(row.ledger_principal)} · GL minus lender ${e(row.difference_ledger_minus_lender)} · ${e(this.checkStatus(row.status))} (${row.ledger_line_count} ledger lines)</p>`;
        return `<div class="card" style="margin:8px 0"><h4>${e(c.statement_date)} — ${e(c.reference)}</h4><p>Saved profile revision ${c.profile_revision}. ${e(c.note||'')}</p>${value('Original observation',c.observed)}${c.live?value('Current GL reading',c.live)+`<p>${c.live.changed_since_check?'The dated ledger balance or line count changed since this check.':'No change in dated balance or line count detected.'}</p>`:c.live_unavailable_reason?`<p>${e(c.live_unavailable_reason)}</p>`:''}<p>Historical observation retained; no ledger posting.</p></div>`;
    },
    async saveStatement(event) {
        event.preventDefault();const ctx=this.profileContext(),p=ctx?.view.loaded;
        if(!ctx||!p?.active||!p.principal_account_id||ctx.view.dirty||ctx.view.busy||App.isLocked())return;
        const f=new FormData(event.currentTarget),raw=k=>String(f.get(k)||'').trim();
        const data={revision:p.revision,statement_date:raw('statement_date'),lender_principal:raw('lender_principal'),reference:raw('statement_reference'),note:raw('statement_note')};
        return this.profileAction(async c=>{
            c.view.statementKey=c.view.statementKey||this.uuid();
            const check=await API.post(this.base+`/profiles/${p.id}/statement-checks`,{...data,record_id:c.view.statementKey});
            if(!this.profileCurrent(c))return;
            c.view.statementKey=null;c.view.checks.items=[check,...c.view.checks.items.filter(x=>x.id!==check.id)];
            this.renderChecks();document.getElementById('lp-check-result').innerHTML=this.checkHtml(check);
            this.profileStatus('Statement comparison saved. No journal or balance adjustment was posted.');
        },true);
    },
    async loadCheck(id) {
        const p=this.saved?.loaded;if(!p||!Number.isSafeInteger(id)||id<1)return;
        return this.profileAction(async ctx=>{
            const check=await API.get(this.base+`/profiles/${p.id}/statement-checks/${id}`);
            if(this.profileCurrent(ctx))document.getElementById('lp-check-result').innerHTML=this.checkHtml(check);
        });
    },
    changes(value, key) {
        return String(value || '').split(/\r?\n/).filter(x=>x.trim()).map((line,i)=> {
            const m = line.match(/^\s*(\d{1,3})\s*:\s*(\d{1,13}(?:\.\d{1,6})?)\s*$/);
            if (!m) throw new Error(`Line ${i+1}: enter installment: value.`);
            return {period:Number(m[1]),[key]:m[2]};
        });
    },
    payload(form) {
        const f = new FormData(form), raw = name => String(f.get(name) || '').trim();
        return {balance_date:raw('balance_date'),beginning_balance:raw('beginning_balance'),apr_percent:raw('apr_percent'),
            method:raw('method'),payment_frequency:raw('payment_frequency'),compounding_frequency:raw('compounding_frequency'),
            installments:Number(raw('installments')),regular_payment:raw('regular_payment')||null,
            fee_per_payment:raw('fee_per_payment')||'0',escrow_per_payment:raw('escrow_per_payment')||'0',
            payoff_at_maturity:f.has('payoff_at_maturity'),rate_changes:this.changes(raw('rate_changes'),'apr_percent'),
            additional_principal:this.changes(raw('additional_principal'),'amount')};
    },
    invalidate(markDirty=false) {
        this.requestSeq++; this.result = null;
        if(markDirty && this.saved) {
            this.saved.dirty=true;
            this.savedHeader();
        }
        const el = document.getElementById('lp-results');
        if (el) el.textContent = '';
        const err = document.getElementById('lp-error'); if (err) err.textContent = '';
        const form = document.getElementById('loan-plan-form');
        if (form) { const submit=form.querySelector('button[type="submit"]'); if(submit) submit.disabled=false; }
    },
    async preview(event) {
        event.preventDefault(); const form = event.currentTarget;
        if (App.isLocked() || this.saved?.busy) return;
        this.invalidate();
        const ctx={nav:App._navSeq,company:this.company(),request:++this.requestSeq};
        const submit=form.querySelector('button[type="submit"]'), error=document.getElementById('lp-error');
        try {
            const terms=this.payload(form); submit.disabled=true;
            const result=await API.post('/loan-planning/preview', terms);
            if (!this.current(ctx,form)) return;
            this.result={ctx,form,terms,result};
            document.getElementById('lp-results').innerHTML=this.resultHtml(result);
        } catch(err) { if(this.current(ctx,form)) error.textContent=err.message; }
        finally { if(this.current(ctx,form)) submit.disabled=false; }
    },
    resultHtml(r) {
        const e=escapeHtml;
        const columns=[['due_date','Due date'],['apr_percent','APR %'],['opening_balance','Opening'],['scheduled_principal','Scheduled principal'],['additional_principal','Extra principal'],['balloon_principal','Balloon'],['interest','Interest'],['fee','Fees'],['escrow','Escrow'],['cash_outflow','Cash outflow'],['closing_balance','Closing']];
        return `<div class="card" style="margin-top:12px"><div class="page-header"><h3>Forecast only${r.profile_id ? ` — ${e(r.profile_name)} (revision ${e(String(r.profile_revision))})` : ''}</h3><button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.exportSchedule()">Export CSV</button></div>
            ${r.forecast_matches_saved===false?'<p role="alert"><strong>Calculation differs from the saved forecast fingerprint. Review the terms before using this schedule.</strong></p>':''}
            <p>${e(r.assumption)}</p><p>Regular debt service: <strong>${e(r.regular_payment)}</strong>${r.payment_computed?' (calculated)':''} · Remaining principal: <strong>${e(r.ending_balance)}</strong></p>
            <p>Principal scheduled through ${e(r.current_principal_through)}: <strong>${e(r.current_principal_forecast)}</strong> · Later scheduled principal: ${e(r.later_scheduled_principal)} · Unclassified residual: ${e(r.unclassified_residual)}</p>
            <p>Total interest: <strong>${e(r.totals.interest)}</strong> · Principal: ${e(r.totals.principal)} · Fees: ${e(r.totals.fee)} · Escrow: ${e(r.totals.escrow)} · Total cash outflow: ${e(r.totals.cash_outflow)}</p>
            ${r.warnings.map(w=>`<p>${e(w)}</p>`).join('')}
            <div class="table-container table-container--scroll" role="region" aria-label="Loan schedule" tabindex="0"><table><thead><tr><th scope="col">#</th>${columns.map(([key,label])=>`<th scope="col"${key==='due_date'?'':' class="amount"'}>${label}</th>`).join('')}</tr></thead><tbody>${r.rows.map(row=>`<tr><th scope="row">${e(String(row.period))}</th>${columns.map(([key])=>`<td${key==='due_date'?'':' class="amount"'}>${e(row[key])}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div>`;
    },
    csv(r) {
        // Saved loan names are user text: quote all cells and guard formulas.
        const quote = value=>{let t=String(value??''); if(/^[=+@\t\r]/.test(t)||(/^-/.test(t)&&!/^-[0-9]+(\.[0-9]+)?$/.test(t))) t="'"+t;return '"'+t.replaceAll('"','""')+'"';};
        const keys=['period','due_date','days','apr_percent','opening_balance','scheduled_principal','additional_principal','balloon_principal','principal','interest','fee','escrow','cash_outflow','closing_balance'];
        const header=[['Report','Loan forecast — not posted'],...(r.profile_id ? [['Loan profile',r.profile_name],['Revision',r.profile_revision],['Matches saved forecast fingerprint',r.forecast_matches_saved===false?'No':'Yes']] : []),['Assumption',r.assumption],['Opening balance date',r.balance_date],['Regular debt service',r.regular_payment],['Ending balance',r.ending_balance],['Unclassified residual',r.unclassified_residual],['Warning',r.warnings.join(' ')],[],keys];
        return '\ufeff'+[...header,...r.rows.map(row=>keys.map(k=>row[k]))].map(row=>row.map(quote).join(',')).join('\r\n')+'\r\n';
    },
    async exportSchedule() {
        const saved=this.result; if(!saved||!this.current(saved.ctx,saved.form))return;
        try {
            const blob=new Blob([this.csv(saved.result)],{type:'text/csv;charset=utf-8'});
            const filename=`loan-forecast-${saved.result.profile_id ? `profile-${saved.result.profile_id}-r${saved.result.profile_revision}-` : ''}${saved.result.balance_date}.csv`;
            if(window.SlowbooksDesktop?.saveFile && await window.SlowbooksDesktop.saveFile(blob,filename))return;
            if(!this.current(saved.ctx,saved.form))return;
            const url=URL.createObjectURL(blob), link=document.createElement('a');link.href=url;link.download=filename;document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
        } catch(err) {if(this.current(saved.ctx,saved.form))toast(err.message,'error');}
    },
};
