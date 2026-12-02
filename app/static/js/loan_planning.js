/** Nonposting loan planning. The bank payment review remains the posting path. */
const LoanPlanningPage = {
    result: null,
    requestSeq: 0,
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
    render() {
        this.requestSeq++; this.result = null;
        const cash = 'inputmode="decimal" maxlength="16" pattern="[0-9]{1,13}(\\.[0-9]{1,2})?"';
        const frequencies = [['weekly','Weekly'],['biweekly','Every two weeks'],['monthly','Monthly'],['quarterly','Quarterly'],['annual','Annual']];
        return `<div class="page-header"><h2>Loan schedules</h2><a href="#/banking" class="btn btn-secondary">Bank payment review</a></div>
          <p>Estimate future payments from a verified opening balance. This does not record a loan, adjust the ledger, or certify a lender balance.</p>
          <div class="card"><form id="loan-plan-form" onsubmit="LoanPlanningPage.preview(event)" oninput="LoanPlanningPage.invalidate()" onchange="LoanPlanningPage.invalidate()">
          <div class="form-grid">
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
          </div><div class="form-actions"><button type="submit" class="btn btn-primary" data-write>Preview schedule</button></div>
          <p id="lp-error" role="alert"></p></form></div><section id="lp-results" aria-live="polite"></section>`;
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
    invalidate() {
        this.requestSeq++; this.result = null;
        const el = document.getElementById('lp-results');
        if (el) el.textContent = '';
        const err = document.getElementById('lp-error'); if (err) err.textContent = '';
        const form = document.getElementById('loan-plan-form');
        if (form) { const submit=form.querySelector('button[type="submit"]'); if(submit) submit.disabled=false; }
    },
    async preview(event) {
        event.preventDefault(); const form = event.currentTarget;
        if (App.isLocked()) return;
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
        return `<div class="card" style="margin-top:12px"><div class="page-header"><h3>Forecast only</h3><button type="button" class="btn btn-secondary" onclick="LoanPlanningPage.exportSchedule()">Export CSV</button></div>
            <p>${e(r.assumption)}</p><p>Regular debt service: <strong>${e(r.regular_payment)}</strong>${r.payment_computed?' (calculated)':''} · Remaining principal: <strong>${e(r.ending_balance)}</strong></p>
            <p>Principal scheduled through ${e(r.current_principal_through)}: <strong>${e(r.current_principal_forecast)}</strong> · Later scheduled principal: ${e(r.later_scheduled_principal)} · Unclassified residual: ${e(r.unclassified_residual)}</p>
            <p>Total interest: <strong>${e(r.totals.interest)}</strong> · Principal: ${e(r.totals.principal)} · Fees: ${e(r.totals.fee)} · Escrow: ${e(r.totals.escrow)} · Total cash outflow: ${e(r.totals.cash_outflow)}</p>
            ${r.warnings.map(w=>`<p>${e(w)}</p>`).join('')}
            <div class="table-container table-container--scroll" role="region" aria-label="Loan schedule" tabindex="0"><table><thead><tr><th scope="col">#</th>${columns.map(([key,label])=>`<th scope="col"${key==='due_date'?'':' class="amount"'}>${label}</th>`).join('')}</tr></thead><tbody>${r.rows.map(row=>`<tr><th scope="row">${e(String(row.period))}</th>${columns.map(([key])=>`<td${key==='due_date'?'':' class="amount"'}>${e(row[key])}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div>`;
    },
    csv(r) {
        // The report has no user-entered text cells. Still quote all values
        // and guard spreadsheet formulas to keep this export safe if extended.
        const quote = value=>{let t=String(value??''); if(/^[=+@\t\r]/.test(t)||(/^-/.test(t)&&!/^-[0-9]+(\.[0-9]+)?$/.test(t))) t="'"+t;return '"'+t.replaceAll('"','""')+'"';};
        const keys=['period','due_date','days','apr_percent','opening_balance','scheduled_principal','additional_principal','balloon_principal','principal','interest','fee','escrow','cash_outflow','closing_balance'];
        const header=[['Report','Loan forecast — not posted'],['Assumption',r.assumption],['Opening balance date',r.balance_date],['Regular debt service',r.regular_payment],['Ending balance',r.ending_balance],['Unclassified residual',r.unclassified_residual],['Warning',r.warnings.join(' ')],[],keys];
        return '\ufeff'+[...header,...r.rows.map(row=>keys.map(k=>row[k]))].map(row=>row.map(quote).join(',')).join('\r\n')+'\r\n';
    },
    async exportSchedule() {
        const saved=this.result; if(!saved||!this.current(saved.ctx,saved.form))return;
        try {
            const blob=new Blob([this.csv(saved.result)],{type:'text/csv;charset=utf-8'});
            const filename=`loan-forecast-${saved.result.balance_date}.csv`;
            if(window.SlowbooksDesktop?.saveFile && await window.SlowbooksDesktop.saveFile(blob,filename))return;
            if(!this.current(saved.ctx,saved.form))return;
            const url=URL.createObjectURL(blob), link=document.createElement('a');link.href=url;link.download=filename;document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
        } catch(err) {if(this.current(saved.ctx,saved.form))toast(err.message,'error');}
    },
};
