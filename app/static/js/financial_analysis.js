/** Native statement, budget and liquidity analysis. Every result is tied to its company and filters. */
const FinancialAnalysisPage = {
    sequence: 0,
    result: null,
    company() { return Store.get('slowbooks_company') || null; },
    current(ctx, form) {
        return ctx.sequence === this.sequence && ctx.company === this.company() &&
            !App._overtaken(ctx.nav) && document.getElementById('fa-analysis-form') === form;
    },
    async renderSaved(id) {
        const nav=App._navSeq, company=this.company(), sequence=++this.sequence;
        this.result=null;
        if(!/^[1-9][0-9]{0,18}$/.test(String(id)))throw new Error('Choose a valid saved report.');
        const saved=await API.get(`/saved-reports/${id}`);
        if(App._overtaken(nav)||company!==this.company()||sequence!==this.sequence)return '';
        if(saved.report_type!=='financial_analysis'||!saved.parameters?.filters)throw new Error('This saved report is not a financial analysis.');
        return this.render({report:saved.parameters.kind,year:saved.parameters.filters.year},saved.parameters.filters,saved.name);
    },
    render(query = {}, filters = {}, savedName = '') {
        if(query.saved_id!==undefined)return this.renderSaved(query.saved_id);
        this.sequence++;
        this.result = null;
        const today = todayISO(), thisYear = Number(today.slice(0, 4));
        const kind = ['common-size-pl','common-size-bs','budget-outlook','cash-forecast'].includes(query.report) ? query.report : 'common-size-pl';
        const parsedYear = Number(query.year), year = Number.isInteger(parsedYear) && parsedYear >= 1900 && parsedYear <= 2199 ? parsedYear : thisYear;
        const defaultCutoff = year < thisYear ? 12 : year > thisYear ? 0 : Number(today.slice(5,7))-1;
        const cutoff = filters.through_month===undefined ? defaultCutoff : Number(filters.through_month);
        const value=(key,fallback='')=>escapeHtml(String(filters[key]??fallback));
        const select=(key,choice,fallback='')=>String(filters[key]??fallback)===choice?' selected':'';
        const hasYears=!!filters.years;
        const dated=filters.dated_flows?JSON.parse(filters.dated_flows):[];
        const budget = kind === 'budget-outlook', balance = kind === 'common-size-bs', forecast = kind === 'cash-forecast';
        const selected = (v) => v === kind ? ' selected' : '';
        const months = ['No actual months','January','February','March','April','May','June','July','August','September','October','November','December'];
        return `<div class="page-header"><h2>Financial analysis</h2><div class="btn-group"><a href="#/reports" class="btn btn-secondary">Reports</a><a href="#/budgets" class="btn btn-secondary">Edit budgets</a></div></div>
            <p>Common-size statements, budget-based profit outlooks and weekly cash scenarios use existing accounting records. They do not post transactions.</p>
            ${savedName?`<p>Loaded saved filters: <strong>${escapeHtml(savedName)}</strong>. Run the report to recalculate using current books.</p>`:''}
            <div class="card"><form id="fa-analysis-form" onsubmit="FinancialAnalysisPage.run(event)" oninput="FinancialAnalysisPage.filtersChanged(event)" onchange="FinancialAnalysisPage.filtersChanged(event)">
            <div class="form-grid"><div class="form-group"><label for="fa-analysis-kind">Report</label><select id="fa-analysis-kind" name="kind"><option value="common-size-pl"${selected('common-size-pl')}>Common-size Profit &amp; Loss</option><option value="common-size-bs"${selected('common-size-bs')}>${Terms.text('Common-size Balance Sheet')}</option><option value="budget-outlook"${selected('budget-outlook')}>Budget vs Actual and Year Outlook</option><option value="cash-forecast"${selected('cash-forecast')}>Cash flow forecast (weekly)</option></select></div>
            <div id="fa-analysis-basis-field" class="form-group" ${forecast?'hidden':''}><label for="fa-analysis-basis">Accounting basis</label><select id="fa-analysis-basis" name="basis" ${forecast?'disabled':''}><option value=""${select('basis','')}>Company default</option><option value="accrual"${select('basis','accrual')}>Accrual</option><option value="cash"${select('basis','cash')}>Cash</option></select></div>
            <div id="fa-analysis-years-field" class="form-group" ${budget||forecast?'hidden':''}><label for="fa-analysis-years">Calendar comparison years (optional)</label><input id="fa-analysis-years" name="years" value="${value('years')}" maxlength="96" placeholder="2022, 2024, 2025" ${budget||forecast?'disabled':''}><small>Up to 12 distinct years in the order entered. Leave blank for explicit dates.</small></div>
            <div id="fa-analysis-start-field" class="form-group" ${budget||balance||forecast||hasYears?'hidden':''}><label for="fa-analysis-start">Start date</label><input id="fa-analysis-start" name="start_date" type="date" value="${value('start_date',thisYear+'-01-01')}" min="1900-01-01" max="2199-12-31" ${budget||balance||forecast||hasYears?'disabled':'required'}></div>
            <div id="fa-analysis-end-field" class="form-group" ${budget||balance||forecast||hasYears?'hidden':''}><label for="fa-analysis-end">End date</label><input id="fa-analysis-end" name="end_date" type="date" value="${value('end_date',today)}" min="1900-01-01" max="2199-12-31" ${budget||balance||forecast||hasYears?'disabled':'required'}></div>
            <div id="fa-analysis-asof-field" class="form-group" ${!(forecast||(balance&&!hasYears))?'hidden':''}><label for="fa-analysis-asof">As-of date</label><input id="fa-analysis-asof" name="as_of_date" type="date" value="${value('as_of_date',today)}" min="1900-01-01" max="2199-12-31" ${!(forecast||(balance&&!hasYears))?'disabled':'required'}></div>
            <div id="fa-analysis-year-field" class="form-group" ${!budget?'hidden':''}><label for="fa-analysis-year">Budget year</label><input id="fa-analysis-year" name="year" type="number" min="1900" max="2199" step="1" value="${year}" ${!budget?'disabled':'required'}></div>
            <div id="fa-analysis-cutoff-field" class="form-group" ${!budget?'hidden':''}><label for="fa-analysis-cutoff">Use actuals through</label><select id="fa-analysis-cutoff" name="through_month" ${!budget?'disabled':''}>${months.map((m,i)=>`<option value="${i}"${i===cutoff?' selected':''}>${m}</option>`).join('')}</select><small>Select the last completed month you intend to include.</small></div>
            <div id="fa-analysis-view-field" class="form-group" ${!budget?'hidden':''}><label for="fa-analysis-view">Budget view</label><select id="fa-analysis-view" name="view" ${!budget?'disabled':''}><option value="summary"${select('view','summary','summary')}>YTD and annual outlook</option><option value="quarterly"${select('view','quarterly')}>Quarterly comparisons and outlook</option><option value="monthly"${select('view','monthly')}>All twelve months</option></select></div>
            <div id="fa-analysis-adjust-field" class="form-group" ${balance||forecast?'hidden':''}><label><input type="checkbox" name="exclude_adjusting" ${filters.exclude_adjusting==='true'?'checked':''} ${balance||forecast?'disabled':''}> Exclude adjusting entries</label></div>
            <div id="fa-analysis-weeks-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-weeks">Forecast weeks</label><input id="fa-analysis-weeks" name="weeks" type="number" value="${value('weeks','13')}" min="1" max="26" step="1" ${forecast?'required':'disabled'}></div>
            <div id="fa-analysis-receipt-delay-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-receipt-delay">Collection delay (days after due)</label><input id="fa-analysis-receipt-delay" name="receipt_delay" type="number" value="${value('receipt_delay','0')}" min="0" max="90" step="1" ${forecast?'required':'disabled'}></div>
            <div id="fa-analysis-payment-delay-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-payment-delay">Payment delay (days after due)</label><input id="fa-analysis-payment-delay" name="payment_delay" type="number" value="${value('payment_delay','0')}" min="0" max="90" step="1" ${forecast?'required':'disabled'}></div>
            <div id="fa-analysis-other-receipts-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-other-receipts">Additional weekly cash receipts</label><input id="fa-analysis-other-receipts" name="other_receipts" inputmode="decimal" maxlength="16" value="${value('other_receipts','0.00')}" ${forecast?'required':'disabled'}><small>Only cash not already modeled in open invoices or journals.</small></div>
            <div id="fa-analysis-other-payments-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-other-payments">Additional weekly cash payments</label><input id="fa-analysis-other-payments" name="other_payments" inputmode="decimal" maxlength="16" value="${value('other_payments','0.00')}" ${forecast?'required':'disabled'}><small>Include expected payroll, debt service, taxes and other unmodeled payments; do not duplicate bills.</small></div>
            <div id="fa-analysis-cash-floor-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-cash-floor">Minimum desired bank cash</label><input id="fa-analysis-cash-floor" name="cash_floor" inputmode="decimal" maxlength="16" value="${value('cash_floor','0.00')}" ${forecast?'required':'disabled'}></div>
            <div id="fa-analysis-forecast-view-field" class="form-group" ${!forecast?'hidden':''}><label for="fa-analysis-forecast-view">Cash forecast detail</label><select id="fa-analysis-forecast-view" name="forecast_view" ${forecast?'':'disabled'}><option value="summary"${select('view','summary','summary')}>Summary</option><option value="detail"${select('view','detail')}>${Terms.text('Customer and vendor breakdown')}</option></select><small>Opening balances are actual accrual-ledger bank amounts. All forecast activity is a scenario, not a posting.</small></div></div>
            <fieldset id="fa-analysis-dated-field" ${forecast?'':'hidden disabled'}><legend>Additional dated cash movements (optional)</legend>
            <p>Add one-time receipts or payments on their expected dates, separate from open documents and weekly assumptions. Maximum 16. No postings are created.</p>
            <div id="fa-analysis-dated-items">${forecast?dated.map(item=>this.datedFlowHtml(item)).join(''):''}</div><button type="button" class="btn btn-sm btn-secondary" onclick="FinancialAnalysisPage.addDatedFlow()">Add dated movement</button></fieldset>
            <div class="form-actions"><button type="submit" class="btn btn-primary">Run report</button></div><p id="fa-analysis-error" role="alert"></p></form></div>
            <section id="fa-analysis-result" aria-live="polite"></section>`;
    },
    invalidate() {
        this.sequence++;
        this.result = null;
        const target=document.getElementById('fa-analysis-result');
        if (target) target.innerHTML='';
        const error=document.getElementById('fa-analysis-error');
        if (error) error.textContent='';
    },
    filtersChanged(event) {
        this.invalidate();
        const form=document.getElementById('fa-analysis-form');
        if (!form) return;
        const get = name => form.elements.namedItem(name);
        const kind = get('kind').value, budget = kind === 'budget-outlook', bs = kind === 'common-size-bs', forecast = kind === 'cash-forecast';
        if (event?.type === 'change' && event.target?.name === 'year') {
            const today = todayISO(), y=Number(get('year').value), current=Number(today.slice(0,4));
            get('through_month').value=String(y<current?12:y>current?0:Number(today.slice(5,7))-1);
        }
        const years = !budget && !forecast && get('years').value.trim();
        const dated=document.getElementById('fa-analysis-dated-field');
        if(dated){dated.hidden=!forecast;dated.disabled=!forecast;}
        for (const [key, name, show, required] of [
            ['basis','basis',!forecast,false],['years','years',!budget&&!forecast,false],['start','start_date',!budget&&!bs&&!forecast&&!years,true],
            ['end','end_date',!budget&&!bs&&!forecast&&!years,true],['asof','as_of_date',forecast||(bs&&!years),true],
            ['year','year',budget,true],['cutoff','through_month',budget,false],['view','view',budget,false],
            ['adjust','exclude_adjusting',!bs&&!forecast,false],
            ['weeks','weeks',forecast,true],['receipt-delay','receipt_delay',forecast,true],['payment-delay','payment_delay',forecast,true],
            ['other-receipts','other_receipts',forecast,true],['other-payments','other_payments',forecast,true],['cash-floor','cash_floor',forecast,true],
            ['forecast-view','forecast_view',forecast,false]]) {
            const field = get(name), box=document.getElementById(`fa-analysis-${key}-field`);
            if (box) box.hidden=!show;
            if (field) {field.disabled=!show;field.required=!!(show&&required);}
        }
    },
    datedFlowHtml(item=['','payment','other','']) {
        const [day,direction,category,amount]=item;
        const sel=(actual,expected)=>actual===expected?' selected':'';
        return `<div class="form-grid" data-cash-flow><div class="form-group"><label>Expected date<input data-flow-date type="date" required value="${escapeHtml(day)}"></label></div>
            <div class="form-group"><label>Direction<select data-flow-direction><option value="payment"${sel(direction,'payment')}>Payment</option><option value="receipt"${sel(direction,'receipt')}>Receipt</option></select></label></div>
            <div class="form-group"><label>Category<select data-flow-category>${[['operations','Operations'],['payroll','Payroll'],['tax','Taxes'],['debt-service','Debt service'],['capital','Capital expenditure'],['owner','Owner / equity'],['other','Other']].map(([key,label])=>`<option value="${key}"${sel(category,key)}>${label}</option>`).join('')}</select></label></div>
            <div class="form-group"><label>Amount<input data-flow-amount inputmode="decimal" maxlength="16" required placeholder="0.00" value="${escapeHtml(amount)}"></label></div>
            <div class="form-group"><button type="button" class="btn btn-sm btn-secondary" onclick="FinancialAnalysisPage.removeDatedFlow(this)">Remove movement</button></div></div>`;
    },
    addDatedFlow() {
        const list=document.getElementById('fa-analysis-dated-items');
        if(!list)return;
        if(list.querySelectorAll('[data-cash-flow]').length>=16){toast('Use at most 16 dated cash movements.', 'error');return;}
        list.insertAdjacentHTML('beforeend',this.datedFlowHtml());
        this.invalidate();
        list.lastElementChild.querySelector('[data-flow-date]').focus();
    },
    removeDatedFlow(button) {
        button.closest('[data-cash-flow]')?.remove();
        this.invalidate();
    },
    readDatedFlows(form, cutoff, weeks) {
        const items=Array.from(form.querySelectorAll('[data-cash-flow]'));
        if(items.length>16)throw new Error('Use at most 16 dated cash movements.');
        const cutoffMs=Date.parse(cutoff+'T00:00:00Z'), endMs=cutoffMs+weeks*7*86400000;
        const seen=new Set();
        return items.map(item=>{
            const get=key=>item.querySelector(`[data-flow-${key}]`).value;
            const day=get('date'), direction=get('direction'), category=get('category'), amount=get('amount');
            const ms=Date.parse(day+'T00:00:00Z');
            if(!/^\d{4}-\d{2}-\d{2}$/.test(day)||!Number.isFinite(ms)||new Date(ms).toISOString().slice(0,10)!==day||ms<=cutoffMs||ms>endMs)throw new Error('Each dated movement must fall after the cutoff and within the forecast horizon.');
            if(!['receipt','payment'].includes(direction)||!['operations','payroll','tax','debt-service','capital','owner','other'].includes(category))throw new Error('Choose a direction and category for every dated movement.');
            if(!/^[0-9]{1,13}(?:\.[0-9]{1,2})?$/.test(amount)||/^0+(?:\.0+)?$/.test(amount))throw new Error('Dated cash movements require positive exact cent amounts.');
            const [whole,fraction='']=amount.split('.');
            const canonical=whole.replace(/^0+(?=\d)/,'')+'.'+fraction.padEnd(2,'0');
            const entry=[day,direction,category,canonical], key=JSON.stringify(entry);
            if(seen.has(key))throw new Error('Duplicate dated movement; combine identical entries into one amount.');
            seen.add(key);return entry;
        });
    },
    filters(form) {
        const get=name=>form.elements.namedItem(name), kind=get('kind').value;
        if(!['common-size-pl','common-size-bs','budget-outlook','cash-forecast'].includes(kind))throw new Error('Choose a report.');
        const qs=new URLSearchParams();
        if(kind==='cash-forecast') {
            const cutoff=get('as_of_date').value;
            if(!cutoff||cutoff>todayISO())throw new Error('Choose a forecast cutoff on or before today.');
            qs.set('as_of_date',cutoff);qs.set('basis','accrual');
            for(const [name,min,max] of [['weeks',1,26],['receipt_delay',0,90],['payment_delay',0,90]]) {
                const value=get(name).value;
                if(!/^\d{1,2}$/.test(value)||+value<min||+value>max)throw new Error('Use 1–26 weeks and settlement delays of 0–90 days.');
                qs.set(name,value);
            }
            for(const name of ['other_receipts','other_payments','cash_floor']) {
                const value=get(name).value;
                if(!/^[0-9]{1,13}(?:\.[0-9]{1,2})?$/.test(value))throw new Error('Cash assumptions must be nonnegative amounts to the cent.');
                qs.set(name,value);
            }
            qs.set('view',get('forecast_view').value);
            const flows=this.readDatedFlows(form,cutoff,Number(qs.get('weeks')));
            if(flows.length)qs.set('dated_flows',JSON.stringify(flows));
            return {kind,qs};
        }
        const basis=get('basis').value;
        if(basis) qs.set('basis',basis);
        if(kind==='budget-outlook') {
            const y=get('year').value, m=get('through_month').value;
            if(!/^\d{4}$/.test(y)||+y<1900||+y>2199||!/^\d{1,2}$/.test(m)||+m>12)throw new Error('Choose a supported budget year and actual-through month.');
            qs.set('year',y);qs.set('through_month',m);qs.set('view',get('view').value);
        } else {
            const years=get('years').value.trim();
            if(years) {
                const parts=years.split(',').map(y=>y.trim());
                if(parts.length>12 || parts.some(y=>!/^\d{4}$/.test(y)||+y<1900||+y>2199)||new Set(parts).size!==parts.length)throw new Error('Enter up to 12 distinct supported calendar years.');
                qs.set('years',parts.join(','));
            } else if(kind==='common-size-bs') {
                if(!get('as_of_date').value)throw new Error('Select an as-of date.');
                qs.set('as_of_date',get('as_of_date').value);
            } else {
                const start=get('start_date').value,end=get('end_date').value;
                if(!start||!end||start>end)throw new Error('Select a valid date range.');
                qs.set('start_date',start);qs.set('end_date',end);
            }
        }
        if(kind!=='common-size-bs'&&get('exclude_adjusting').checked)qs.set('exclude_adjusting','true');
        return {kind,qs};
    },
    async run(event) {
        event.preventDefault();
        const form=event.target;
        this.invalidate();
        const ctx={sequence:this.sequence,company:this.company(),nav:App._navSeq};
        const error=document.getElementById('fa-analysis-error'), target=document.getElementById('fa-analysis-result');
        try {
            const {kind,qs}=this.filters(form);
            if(target)target.textContent='Loading report…';
            const report=await API.get(`/reports/analysis/${kind}?${qs}`);
            if(!this.current(ctx,form))return;
            // Fix the resolved basis for exports even if the company default changes.
            qs.set('basis',report.basis);
            this.result={ctx,form,kind,qs:qs.toString()};
            target.innerHTML=this.table(report);
        } catch(err) {
            if(!this.current(ctx,form))return;
            if(target)target.textContent='';
            if(error)error.textContent=err.message || 'The report could not be generated.';
        }
    },
    figure(value, kind, currency = 'USD') {
        if(value==null)return '<span aria-label="Unavailable">—</span>';
        // Never convert exact server decimal strings to binary JS Number.
        const text=String(value);
        if(kind==='percent')return escapeHtml(text)+'%';
        if(kind==='count')return escapeHtml(text);
        const match=/^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(text);
        if(!match)return escapeHtml(text);
        return `${match[1]}${currency==='USD'?'$':escapeHtml(currency)+' '}${match[2].replace(/\B(?=(\d{3})+(?!\d))/g,',')}.${(match[3]||'').padEnd(2,'0')}`;
    },
    table(report) {
        const header=report.columns.map(c=>`<th scope="col" class="amount">${escapeHtml(c.label)}</th>`).join('');
        const body=report.rows.map(r=>{
            const summary=['heading','subtotal','grand-total'].includes(r.kind);
            const label=[r.account_number,r.label].filter(Boolean).join(' — ');
            return `<tr${summary?' style="font-weight:600"':''}><th scope="row">${escapeHtml(label)}</th>${r.cells.map((v,i)=>`<td class="amount">${r.kind==='heading'?'':this.figure(v,report.columns[i].kind,report.currency||'USD')}</td>`).join('')}</tr>`;
        }).join('');
        const forecast = report.kind==='cash-forecast';
        const highlights = forecast ? `<div class="card"><h3>Liquidity summary</h3>${report.reconciled?`<p>Opening cash: ${this.figure(report.opening_cash,'money',report.currency)} · Final projected cash: ${this.figure(report.ending_cash,'money',report.currency)} · Lowest projected week-end cash: ${this.figure(report.minimum_week_end_cash,'money',report.currency)}</p><p>${report.first_shortfall_week==null?'No modeled week-end shortfall.':`First modeled shortfall: week ${escapeHtml(report.first_shortfall_week)}.`}</p>`:'<p role="alert">Review required: control balances do not reconcile. Ending cash projections are withheld.</p>'}<p>Scenario only. Opening bank balances have not necessarily been reconciled to bank statements.</p></div>` : '';
        const evidence = forecast ? this.forecastEvidence(report) : '';
        const ratioNotes=(report.ratios||[]).flatMap(r=>r.values.map((v,i)=>`${report.periods[i].label}: ${r.label}: ${v==null?'Unavailable':v+(r.kind==='percent'?'%':'x')}`));
        return `<div class="page-header"><h3>${escapeHtml(report.title)}</h3><div class="btn-group">${[['print','Print'],['pdf','Save PDF'],['csv','Save CSV'],['xlsx','Save Excel']].map(([ext,label])=>`<button type="button" class="btn btn-sm btn-secondary" onclick="FinancialAnalysisPage.export('${ext}')">${label}</button>`).join('')}<button type="button" class="btn btn-sm btn-secondary" onclick="FinancialAnalysisPage.saveCurrent()">Save report filters</button></div></div><p>${escapeHtml(report.period)}</p>${highlights}
            <div class="table-container table-container--frozen" tabindex="0" role="region" aria-label="Financial analysis report"><table class="table--frozen"><thead><tr><th scope="col">${forecast?'Cash flow item':'Account'}</th>${header}</tr></thead><tbody>${body}</tbody></table></div>${evidence}
            <div class="card"><h3>Report assumptions</h3>${[...report.notes,...ratioNotes].map(n=>`<p>${escapeHtml(n)}</p>`).join('')}<p>Blank figures are unavailable or not applicable. Exports rerun the report using the selected filters and current books.</p></div>`;
    },
    forecastEvidence(report) {
        const amount=v=>this.figure(v,'money',report.currency);
        const group=(label,items)=>`<details class="card"><summary>${label} source evidence (${items.length})</summary><div class="table-container"><table><thead><tr><th scope="col">Source</th><th scope="col">Billing contact</th><th scope="col">Contact ID</th><th scope="col">Due</th><th scope="col">Modeled date</th><th scope="col">Gross</th><th scope="col">Credit offset</th><th scope="col">Modeled</th><th scope="col">Week</th></tr></thead><tbody>${items.map(i=>`<tr><td>${escapeHtml(i.source_kind+' '+i.reference)}</td><td>${escapeHtml(i.party_name)}</td><td>${escapeHtml(i.party_id)}</td><td>${escapeHtml(i.due_date)}</td><td>${escapeHtml(i.scheduled_date)}</td><td>${amount(i.gross)}</td><td>${amount(i.credit_offset)}</td><td>${amount(i.modeled_amount)}</td><td>${i.week==null?'Beyond horizon':escapeHtml(i.week)}</td></tr>`).join('')}</tbody></table></div></details>`;
        const bank=`<details class="card"><summary>Opening bank ledger evidence</summary><div class="table-container"><table><thead><tr><th scope="col">Account number</th><th scope="col">Account</th><th scope="col">Balance</th></tr></thead><tbody>${(report.opening_accounts||[]).map(a=>`<tr><td>${escapeHtml(a.account_number)}</td><td>${escapeHtml(a.name)}</td><td>${amount(a.amount)}</td></tr>`).join('')}</tbody></table></div></details>`;
        return bank+(report.source_items?group(Terms.text('Receivable'),report.source_items.receivables)+group('Payable',report.source_items.payables):'');
    },
    async saveCurrent() {
        const result=this.result;
        if(!result||!this.current(result.ctx,result.form)||this.saving)return;
        const name=prompt('Name for these saved report filters:');
        if(!name||!name.trim()||!this.current(result.ctx,result.form))return;
        if(name.trim().length>200){toast('Report name is limited to 200 characters.','error');return;}
        this.saving=true;
        try {
            await API.post('/saved-reports',{name:name.trim(),report_type:'financial_analysis',
                parameters:{kind:result.kind,filters:Object.fromEntries(new URLSearchParams(result.qs))}});
            if(this.current(result.ctx,result.form))toast('Saved report filters. Open them from Saved Reports in the Report Center.');
        } catch(err){if(this.current(result.ctx,result.form))toast(err.message||'Save failed','error');}
        finally{this.saving=false;}
    },
    export(extension) {
        if(!['print','pdf','csv','xlsx'].includes(extension))return;
        const result=this.result;
        if(!result||!this.current(result.ctx,result.form))return;
        window.open(`/api/reports/analysis/${result.kind}/${extension}?${result.qs}`,'_blank');
    },
};
