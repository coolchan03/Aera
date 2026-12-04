/**
 * Budget vs Actual — spreadsheet-style budget entry with variance reporting
 * Phase 10: Quick Wins + Medium Effort Features
 */
const BudgetsPage = {
    _year: new Date().getFullYear(),
    _seed: null,
    _gridContext: null,
    _company() { return Store.get('slowbooks_company') || null; },
    _gridCurrent(ctx) {
        return !!ctx && ctx === this._gridContext && ctx.year === this._year &&
            ctx.company === this._company() && !App._overtaken(ctx.nav);
    },

    async render() {
        const year = BudgetsPage._year;
        const ctx = {year, company:this._company(), nav:App._navSeq};
        this._gridContext = ctx;
        const accounts = await API.get('/accounts');
        if (!this._gridCurrent(ctx)) return '';
        const budgetAccounts = accounts.filter(a => ['expense', 'income', 'cogs'].includes(a.account_type));
        const budgets = await API.get(`/budgets?year=${year}`);
        if (!this._gridCurrent(ctx)) return '';

        // Build lookup: account_id -> { month: amount }
        const budgetMap = {};
        for (const b of budgets) {
            if (!budgetMap[b.account_id]) budgetMap[b.account_id] = {};
            budgetMap[b.account_id][b.month] = b.amount;
        }

        const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

        // A sub-account by its path, "Payroll Expenses: Taxes", as the
        // reports name it: a QuickBooks import names it by its leaf (#813).
        const path = App._accountTree(accounts).path;
        let rows = '';
        for (const acct of budgetAccounts) {
            const words = accountLabel(acct, path(acct), ' ');
            rows += `<tr data-acct="${acct.id}">
                <td class="budget-acct" title="${escapeHtml(words)}">${escapeHtml(words)}</td>`;
            for (let m = 1; m <= 12; m++) {
                const val = budgetMap[acct.id]?.[m] ?? '';
                rows += `<td><input type="number" step="0.01" class="budget-cell" data-write data-acct="${acct.id}" data-month="${m}"
                    value="${escapeHtml(val)}" data-budget-original="${escapeHtml(val)}" style="width:70px; padding:2px 4px; font-size:11px; text-align:right;"></td>`;
            }
            rows += '</tr>';
        }

        return `
            <div class="page-header">
                <h2>Budget vs Actual</h2>
                <div class="btn-group">
                    <button class="btn btn-secondary" onclick="BudgetsPage.changeYear(-1)">&laquo; ${year-1}</button>
                    <span style="padding:6px 12px; font-weight:700;">${year}</span>
                    <button class="btn btn-secondary" onclick="BudgetsPage.changeYear(1)">${year+1} &raquo;</button>
                    <button type="button" class="btn btn-secondary" id="budgets-print-btn" onclick="BudgetsPage.print()"
                        title="Print the ${year} budgets: every account, all twelve months">Print</button>
                    <button class="btn btn-primary" data-write onclick="BudgetsPage.saveAll()">Save All</button>
                    <button type="button" class="btn btn-secondary" data-write onclick="BudgetsPage.openSeed()">Populate Missing Budgets</button>
                    <a class="btn btn-secondary" href="#/financial-analysis?report=budget-outlook&amp;year=${year}">Analyze Budget</a>
                    <button class="btn btn-secondary" title="Legacy accrual variance; use Analyze Budget for cash basis and favorable variance" onclick="BudgetsPage.showVariance()">View Variance</button>
                </div>
            </div>
            <p class="budget-hint" style="font-size:11px; color:var(--text-muted); margin-bottom:8px;">
                Enter monthly budget amounts for each account. An explicit zero is saved; blanks leave stored values unchanged. Use Analyze Budget for cash/accrual reporting, missing-cell checks, favorable variance and the year outlook. Legacy variance retains its original accrual display.
            </p>
            <div class="table-container table-container--frozen">
                <table class="table--frozen budget-grid">
                    <thead><tr>
                        <th scope="col">Account</th>
                        ${months.map(m => `<th scope="col" class="amount" style="min-width:80px;">${m}</th>`).join('')}
                    </tr></thead>
                    <tbody>${rows || '<tr><td colspan="13">No budgetable accounts found</td></tr>'}</tbody>
                </table>
            </div>`;
    },

    // Print (NEW-208): the desktop app has no print menu, so the sheet
    // opens as a page of its own that brings up the print dialog, as a
    // report's Print does (#683) -- the app's document window in the
    // desktop shell, a tab in a browser. Printing reads only: every role.
    printUrl(variance = false) {
        const year = encodeURIComponent(BudgetsPage._year);
        return variance ? `/api/budgets/variance/print?year=${year}` : `/api/budgets/print?year=${year}`;
    },

    print(variance = false) {
        window.open(BudgetsPage.printUrl(variance), '_blank');
    },

    _variancePrintButton() {
        return `<div style="text-align:right; margin-bottom:6px; margin-left:auto;">
            <button type="button" class="btn btn-sm btn-secondary" id="budget-variance-print-btn" onclick="BudgetsPage.print(true)"
                title="Print Budget vs Actual for ${BudgetsPage._year}">Print</button>
        </div>`;
    },

    changeYear(delta) {
        BudgetsPage._year += delta;
        App.navigate('#/budgets');
    },

    async saveAll() {
        const ctx = this._gridContext;
        if (!this._gridCurrent(ctx) || ctx.saving) return;
        const items = [], captured = [];
        for (const input of $$('.budget-cell')) {
            const val = input.value.trim();
            if (!val) continue;
            if (!/^-?\d{1,13}(?:\.\d{1,2})?$/.test(val)) {
                toast('Enter budget amounts to cents (up to 13 integer digits), or leave the cell blank.', 'error');
                input.focus();
                return;
            }
            items.push({account_id: Number(input.dataset.acct), year: ctx.year,
                month: Number(input.dataset.month), amount: val});
            captured.push([input,val]);
        }
        ctx.saving = true;
        try {
            const result = await API.post('/budgets/bulk', items);
            if (!this._gridCurrent(ctx)) return;
            for (const [input,value] of captured) input.dataset.budgetOriginal = value;
            toast(`Saved ${result.saved} budget entries`);
        } catch (err) { if(this._gridCurrent(ctx)) toast(err.message, 'error'); }
        finally { ctx.saving = false; }
    },

    _seedCurrent(s) {
        return !!s && this._seed === s && !s.closed && this._gridCurrent(s.grid) &&
            s.form?.isConnected && document.getElementById('budget-seed-form') === s.form;
    },
    openSeed() {
        const grid = this._gridContext;
        if (!this._gridCurrent(grid) || grid.saving) return;
        if ([...$$('.budget-cell')].some(input => input.value.trim() !== (input.dataset.budgetOriginal || '').trim())) {
            toast('Save or revert edits in the budget grid before populating missing cells.', 'error');
            return;
        }
        const s = {grid, closed:false, busy:false, revision:0, payload:null, preview:null};
        this._seed = s;
        openModal(`Populate missing budgets — ${grid.year}`, `<form id="budget-seed-form" onsubmit="BudgetsPage.previewSeed(event)" oninput="BudgetsPage.seedChanged()" onchange="BudgetsPage.seedChanged()">
            <p>Only missing ${grid.year} cells will be filled. Existing budgets (including zero) will not be overwritten. Review every proposed amount first.</p>
            <div class="form-grid">
                <div class="form-group"><label for="budget-seed-source">Source</label><select id="budget-seed-source" name="source"><option value="budget">Earlier budget</option><option value="actual">Completed year's posted actuals</option></select></div>
                <div class="form-group"><label for="budget-seed-year">Source calendar year</label><input id="budget-seed-year" name="source_year" type="number" min="1900" max="2199" step="1" required value="${grid.year > 1900 ? grid.year-1 : 1901}"></div>
                <div class="form-group"><label for="budget-seed-adjust">Adjustment (%)</label><input id="budget-seed-adjust" name="adjust_percent" type="number" min="-100" max="1000" step="0.01" required value="0"><small>Applied to each source cell, rounded to cents.</small></div>
                <div id="budget-seed-basis-field" class="form-group" hidden><label for="budget-seed-basis">Source accounting basis</label><select id="budget-seed-basis" name="basis" disabled><option value="">Company default</option><option value="accrual">Accrual</option><option value="cash">Cash</option></select></div>
                <div id="budget-seed-adjusting-field" class="form-group" hidden><label><input type="checkbox" name="exclude_adjusting" disabled> Exclude adjusting entries from actuals</label></div>
            </div><div class="form-actions"><button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button><button id="budget-seed-preview-btn" type="submit" class="btn btn-primary" data-write>Preview</button></div>
            <p id="budget-seed-error" role="alert"></p><div id="budget-seed-result" aria-live="polite"></div>
            <div class="form-actions"><button id="budget-seed-apply-btn" type="button" class="btn btn-primary" disabled data-write onclick="BudgetsPage.applySeed()">Apply reviewed missing cells</button></div></form>`,
            {wide:true,onClose:()=>{s.closed=true;}});
        s.form = document.getElementById('budget-seed-form');
    },
    seedChanged() {
        const s = this._seed;
        if (!this._seedCurrent(s)) return;
        s.revision++; s.preview=null; s.payload=null;
        const get=name=>s.form.elements.namedItem(name), actual=get('source').value==='actual';
        for(const [name,field] of [['basis','basis'],['exclude_adjusting','adjusting']]) {
            get(name).disabled=!actual;
            document.getElementById(`budget-seed-${field}-field`).hidden=!actual;
        }
        document.getElementById('budget-seed-result').innerHTML='';
        document.getElementById('budget-seed-error').textContent='';
        document.getElementById('budget-seed-apply-btn').disabled=true;
    },
    async previewSeed(event) {
        event.preventDefault();
        const s = this._seed;
        if (!this._seedCurrent(s) || s.busy) return;
        this.seedChanged();
        const revision = s.revision, get=name=>s.form.elements.namedItem(name);
        const error=document.getElementById('budget-seed-error'), target=document.getElementById('budget-seed-result');
        const payload={source:get('source').value,source_year:Number(get('source_year').value),target_year:s.grid.year,
            adjust_percent:get('adjust_percent').value.trim()};
        if (payload.source==='actual') {
            payload.basis=get('basis').value || null;
            payload.exclude_adjusting=get('exclude_adjusting').checked;
        }
        if (!/^\d{4}$/.test(get('source_year').value)||payload.source_year<1900||payload.source_year>2199||payload.source_year===payload.target_year||!/^[-]?\d{1,4}(?:\.\d{1,2})?$/.test(payload.adjust_percent)||+payload.adjust_percent < -100||+payload.adjust_percent > 1000) {
            error.textContent='Select a different supported year and an adjustment between -100 and 1000 percent, to two decimals.';return;
        }
        s.busy=true;
        const btn=document.getElementById('budget-seed-preview-btn');btn.disabled=true;
        try {
            target.textContent='Preparing preview…';
            const preview=await API.post('/budgets/seed/preview',payload);
            if(!this._seedCurrent(s)||revision!==s.revision)return;
            s.preview=preview; s.payload=payload;
            const money=v=>v==null?'—':escapeHtml(v);
            target.innerHTML=`<p><strong>${preview.insert_count} new cells; ${preview.existing_count} existing cells preserved.</strong>${preview.basis?' '+escapeHtml(preview.basis)+' basis.':''}</p>${preview.warnings.map(w=>`<p>${escapeHtml(w)}</p>`).join('')}
                <div class="table-container" style="max-height:360px;overflow:auto;" tabindex="0" role="region" aria-label="Budget seed preview"><table><thead><tr><th scope="col">Account</th><th scope="col">Month</th><th scope="col">Source</th><th scope="col">Proposed</th><th scope="col">Current</th><th scope="col">Action</th></tr></thead><tbody>${preview.rows.map(r=>`<tr><td>${escapeHtml([r.account_number,r.account_name].filter(Boolean).join(' — '))}</td><td>${r.month}</td><td class="amount">${money(r.source_amount)}</td><td class="amount">${money(r.proposed_amount)}</td><td class="amount">${money(r.existing_amount)}</td><td>${r.action==='insert'?'Insert':'Preserve'}</td></tr>`).join('')}</tbody></table></div>`;
            document.getElementById('budget-seed-apply-btn').disabled=preview.insert_count===0;
        }catch(err){if(this._seedCurrent(s)&&revision===s.revision){target.textContent='';error.textContent=err.message;}}
        finally{s.busy=false;if(this._seedCurrent(s))btn.disabled=false;}
    },
    async applySeed() {
        const s=this._seed;
        if(!this._seedCurrent(s)||s.busy||!s.preview?.insert_count||!s.payload)return;
        if(!confirm(`Insert ${s.preview.insert_count} reviewed missing budget cells? Existing cells will be preserved.`))return;
        if(!this._seedCurrent(s))return;
        const payload={...s.payload,review_token:s.preview.review_token};
        s.busy=true;
        document.getElementById('budget-seed-apply-btn').disabled=true;
        document.getElementById('budget-seed-preview-btn').disabled=true;
        try {
            const result=await API.post('/budgets/seed/apply',payload);
            if(!this._seedCurrent(s))return;
            toast(`Inserted ${result.inserted} budget cells; preserved ${result.preserved} existing cells`);
            closeModal();App.navigate('#/budgets');
        } catch(err) {
            if(this._seedCurrent(s)){
                this.seedChanged();
                document.getElementById('budget-seed-error').textContent=err.message;
            }
        } finally {s.busy=false;if(this._seedCurrent(s))document.getElementById('budget-seed-preview-btn').disabled=false;}
    },

    async showVariance(prefill) {
        const year = BudgetsPage._year;
        // the wide dialog (#797): in the 700px one only January to June
        // showed, at any window; twelve months and the Total fit the wide
        // one at a normal window, and scroll under the account column below
        await ReportsPage.openPeriodModal(`Budget vs Actual — ${year}`, 'this_year', async () => {
            const data = await API.get(`/budgets/variance?year=${year}`);
            if (data.accounts.length === 0) {
                return BudgetsPage._variancePrintButton() + '<div class="empty-state"><p>No budgets set for this year. Enter budgets first.</p></div>';
            }
            const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
            // the same frozen account column and month row as the budget grid
            let html = BudgetsPage._variancePrintButton() + '<div class="table-container table-container--frozen budget-variance"><div class="budget-variance__sheet">';
            for (const acct of data.accounts) {
                html += `<h3 class="budget-variance__acct">${accountLabel(acct, acct.account_path || acct.account_name, ' — ')}</h3>`;
                html += `<table class="table--frozen budget-variance__table"><thead><tr><th scope="col"></th>`;
                html += months.map(m => `<th scope="col" class="amount">${m}</th>`).join('');
                html += '<th scope="col" class="amount" style="font-weight:700;">Total</th></tr></thead><tbody>';
                html += '<tr><td>Budget</td>';
                html += acct.months.map(m => `<td class="amount">${formatCurrency(m.budget)}</td>`).join('');
                html += `<td class="amount" style="font-weight:700;">${formatCurrency(acct.total_budget)}</td></tr>`;
                html += '<tr><td>Actual</td>';
                html += acct.months.map(m => `<td class="amount">${formatCurrency(m.actual)}</td>`).join('');
                html += `<td class="amount" style="font-weight:700;">${formatCurrency(acct.total_actual)}</td></tr>`;
                html += '<tr style="font-weight:600;"><td>Variance</td>';
                html += acct.months.map(m => {
                    const color = m.variance >= 0 ? 'var(--success)' : 'var(--danger)';
                    return `<td class="amount" style="color:${color}">${formatCurrency(m.variance)}</td>`;
                }).join('');
                const totalColor = acct.total_variance >= 0 ? 'var(--success)' : 'var(--danger)';
                html += `<td class="amount" style="font-weight:700; color:${totalColor}">${formatCurrency(acct.total_variance)}</td></tr>`;
                html += '</tbody></table>';
            }
            html += '</div></div>';
            return html;
        }, "Dates", false, { view: 'budget-vs-actual', params: { year }, prefill, step: false, wide: true });
    },
};
