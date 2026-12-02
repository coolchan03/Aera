/** Native statement and budget analysis. Every result is tied to its company and filters. */
const FinancialAnalysisPage = {
    sequence: 0,
    result: null,
    company() { return Store.get('slowbooks_company') || null; },
    current(ctx, form) {
        return ctx.sequence === this.sequence && ctx.company === this.company() &&
            !App._overtaken(ctx.nav) && document.getElementById('fa-analysis-form') === form;
    },
    render(query = {}) {
        this.sequence++;
        this.result = null;
        const today = todayISO(), thisYear = Number(today.slice(0, 4));
        const kind = ['common-size-pl','common-size-bs','budget-outlook'].includes(query.report) ? query.report : 'common-size-pl';
        const parsedYear = Number(query.year), year = Number.isInteger(parsedYear) && parsedYear >= 1900 && parsedYear <= 2199 ? parsedYear : thisYear;
        const cutoff = year < thisYear ? 12 : year > thisYear ? 0 : Number(today.slice(5,7))-1;
        const budget = kind === 'budget-outlook', balance = kind === 'common-size-bs';
        const selected = (v) => v === kind ? ' selected' : '';
        const months = ['No actual months','January','February','March','April','May','June','July','August','September','October','November','December'];
        return `<div class="page-header"><h2>Financial analysis</h2><div class="btn-group"><a href="#/reports" class="btn btn-secondary">Reports</a><a href="#/budgets" class="btn btn-secondary">Edit budgets</a></div></div>
            <p>Common-size statements and a budget-based annual profit outlook use the existing accounting records. They do not post transactions.</p>
            <div class="card"><form id="fa-analysis-form" onsubmit="FinancialAnalysisPage.run(event)" oninput="FinancialAnalysisPage.filtersChanged(event)" onchange="FinancialAnalysisPage.filtersChanged(event)">
            <div class="form-grid"><div class="form-group"><label for="fa-analysis-kind">Report</label><select id="fa-analysis-kind" name="kind"><option value="common-size-pl"${selected('common-size-pl')}>Common-size Profit &amp; Loss</option><option value="common-size-bs"${selected('common-size-bs')}>Common-size Balance Sheet</option><option value="budget-outlook"${selected('budget-outlook')}>Budget vs Actual and Year Outlook</option></select></div>
            <div class="form-group"><label for="fa-analysis-basis">Accounting basis</label><select id="fa-analysis-basis" name="basis"><option value="">Company default</option><option value="accrual">Accrual</option><option value="cash">Cash</option></select></div>
            <div id="fa-analysis-years-field" class="form-group" ${budget?'hidden':''}><label for="fa-analysis-years">Calendar comparison years (optional)</label><input id="fa-analysis-years" name="years" maxlength="96" placeholder="2022, 2024, 2025" ${budget?'disabled':''}><small>Up to 12 distinct years in the order entered. Leave blank for explicit dates.</small></div>
            <div id="fa-analysis-start-field" class="form-group" ${budget||balance?'hidden':''}><label for="fa-analysis-start">Start date</label><input id="fa-analysis-start" name="start_date" type="date" value="${thisYear}-01-01" min="1900-01-01" max="2199-12-31" ${budget||balance?'disabled':'required'}></div>
            <div id="fa-analysis-end-field" class="form-group" ${budget||balance?'hidden':''}><label for="fa-analysis-end">End date</label><input id="fa-analysis-end" name="end_date" type="date" value="${today}" min="1900-01-01" max="2199-12-31" ${budget||balance?'disabled':'required'}></div>
            <div id="fa-analysis-asof-field" class="form-group" ${!balance?'hidden':''}><label for="fa-analysis-asof">As-of date</label><input id="fa-analysis-asof" name="as_of_date" type="date" value="${today}" min="1900-01-01" max="2199-12-31" ${!balance?'disabled':'required'}></div>
            <div id="fa-analysis-year-field" class="form-group" ${!budget?'hidden':''}><label for="fa-analysis-year">Budget year</label><input id="fa-analysis-year" name="year" type="number" min="1900" max="2199" step="1" value="${year}" ${!budget?'disabled':'required'}></div>
            <div id="fa-analysis-cutoff-field" class="form-group" ${!budget?'hidden':''}><label for="fa-analysis-cutoff">Use actuals through</label><select id="fa-analysis-cutoff" name="through_month" ${!budget?'disabled':''}>${months.map((m,i)=>`<option value="${i}"${i===cutoff?' selected':''}>${m}</option>`).join('')}</select><small>Select the last completed month you intend to include.</small></div>
            <div id="fa-analysis-view-field" class="form-group" ${!budget?'hidden':''}><label for="fa-analysis-view">Budget view</label><select id="fa-analysis-view" name="view" ${!budget?'disabled':''}><option value="summary">YTD and annual outlook</option><option value="quarterly">Quarterly comparisons and outlook</option><option value="monthly">All twelve months</option></select></div>
            <div id="fa-analysis-adjust-field" class="form-group" ${balance?'hidden':''}><label><input type="checkbox" name="exclude_adjusting" ${balance?'disabled':''}> Exclude adjusting entries</label></div></div>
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
        const kind = get('kind').value, budget = kind === 'budget-outlook', bs = kind === 'common-size-bs';
        if (event?.type === 'change' && event.target?.name === 'year') {
            const today = todayISO(), y=Number(get('year').value), current=Number(today.slice(0,4));
            get('through_month').value=String(y<current?12:y>current?0:Number(today.slice(5,7))-1);
        }
        const years = !budget && get('years').value.trim();
        for (const [key, name, show, required] of [
            ['years','years',!budget,false],['start','start_date',!budget&&!bs&&!years,true],
            ['end','end_date',!budget&&!bs&&!years,true],['asof','as_of_date',bs&&!years,true],
            ['year','year',budget,true],['cutoff','through_month',budget,false],['view','view',budget,false],
            ['adjust','exclude_adjusting',!bs,false]]) {
            const field = get(name), box=document.getElementById(`fa-analysis-${key}-field`);
            if (box) box.hidden=!show;
            if (field) {field.disabled=!show;field.required=!!(show&&required);}
        }
    },
    filters(form) {
        const get=name=>form.elements.namedItem(name), kind=get('kind').value;
        if(!['common-size-pl','common-size-bs','budget-outlook'].includes(kind))throw new Error('Choose a report.');
        const qs=new URLSearchParams();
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
    figure(value, kind) {
        if(value==null)return '<span aria-label="Unavailable">—</span>';
        // Never convert exact server decimal strings to binary JS Number.
        const text=String(value);
        if(kind==='percent')return escapeHtml(text)+'%';
        if(kind==='count')return escapeHtml(text);
        const match=/^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(text);
        if(!match)return escapeHtml(text);
        return `${match[1]}$${match[2].replace(/\B(?=(\d{3})+(?!\d))/g,',')}.${(match[3]||'').padEnd(2,'0')}`;
    },
    table(report) {
        const header=report.columns.map(c=>`<th scope="col" class="amount">${escapeHtml(c.label)}</th>`).join('');
        const body=report.rows.map(r=>{
            const summary=['heading','subtotal','grand-total'].includes(r.kind);
            const label=[r.account_number,r.label].filter(Boolean).join(' — ');
            return `<tr${summary?' style="font-weight:600"':''}><th scope="row">${escapeHtml(label)}</th>${r.cells.map((v,i)=>`<td class="amount">${r.kind==='heading'?'':this.figure(v,report.columns[i].kind)}</td>`).join('')}</tr>`;
        }).join('');
        const ratioNotes=(report.ratios||[]).flatMap(r=>r.values.map((v,i)=>`${report.periods[i].label}: ${r.label}: ${v==null?'Unavailable':v+(r.kind==='percent'?'%':'x')}`));
        return `<div class="page-header"><h3>${escapeHtml(report.title)}</h3><div class="btn-group">${[['print','Print'],['pdf','Save PDF'],['csv','Save CSV'],['xlsx','Save Excel']].map(([ext,label])=>`<button type="button" class="btn btn-sm btn-secondary" onclick="FinancialAnalysisPage.export('${ext}')">${label}</button>`).join('')}</div></div><p>${escapeHtml(report.period)}</p>
            <div class="table-container table-container--frozen" tabindex="0" role="region" aria-label="Financial analysis report"><table class="table--frozen"><thead><tr><th scope="col">Account</th>${header}</tr></thead><tbody>${body}</tbody></table></div>
            <div class="card"><h3>Report assumptions</h3>${[...report.notes,...ratioNotes].map(n=>`<p>${escapeHtml(n)}</p>`).join('')}<p>Blank figures are unavailable or not applicable. Exports rerun the report using the selected filters and current books.</p></div>`;
    },
    export(extension) {
        if(!['print','pdf','csv','xlsx'].includes(extension))return;
        const result=this.result;
        if(!result||!this.current(result.ctx,result.form))return;
        window.open(`/api/reports/analysis/${result.kind}/${extension}?${result.qs}`,'_blank');
    },
};
