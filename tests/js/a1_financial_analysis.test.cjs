const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = name => fs.readFileSync(path.join(__dirname, '../../app/static/js', name), 'utf8');
const clean = x => JSON.parse(JSON.stringify(x));
const esc = v => String(v ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
const node = (value='') => ({value, checked:false, disabled:false, hidden:false, required:false,
    innerHTML:'', textContent:'', isConnected:true, dataset:{}, focused:false, focus(){this.focused=true;}});
const form = fields => ({isConnected:true, elements:{namedItem:name=>fields[name]}});
const event = target => ({target, preventDefault(){}});
const data = {kind:'common-size-pl',title:'Common size <Sales>',basis:'cash',period:'2024 | cash basis',
    columns:[{label:'2024 Amount',kind:'money'},{label:'2024 %',kind:'percent'}],
    rows:[{account_number:'001',label:'<script>unsafe</script>',kind:'account',cells:['81000000000000.09','100.00']},
          {account_number:'',label:'Net income',kind:'grand-total',cells:[null,null]}],
    notes:['<Review assumptions>'],ratios:[]};
function harness(){
    let company='one', nav=1, reply=async()=>data, modalClose=null, confirmed=true;
    const map={}; const requests=[], downloads=[], toasts=[], routes=[];
    let inputs=[], datedFlows=[];
    const fields = Object.fromEntries(Object.entries({kind:'common-size-pl',basis:'',years:'',start_date:'2024-01-01',end_date:'2024-12-31',as_of_date:'2024-12-31',year:'2024',through_month:'2',view:'summary',exclude_adjusting:'',weeks:'13',receipt_delay:'0',payment_delay:'0',other_receipts:'0.00',other_payments:'0.00',cash_floor:'0.00',forecast_view:'summary'}).map(([k,v])=>[k,node(v)]));
    const reportForm=form(fields);reportForm.querySelectorAll=()=>datedFlows.map(flow=>({querySelector:key=>({value:flow[key.slice(11,-1)]})}));map['fa-analysis-form']=reportForm;
    for(const key of ['result','error','years-field','start-field','end-field','asof-field','year-field','cutoff-field','view-field','adjust-field','basis-field','weeks-field','receipt-delay-field','payment-delay-field','other-receipts-field','other-payments-field','cash-floor-field','forecast-view-field','dated-field'])map[`fa-analysis-${key}`]=node();
    const seedFields=Object.fromEntries(Object.entries({source:'budget',source_year:'2023',adjust_percent:'0.00',basis:'',exclude_adjusting:''}).map(([k,v])=>[k,node(v)]));
    const seedForm=form(seedFields);map['budget-seed-form']=seedForm;
    for(const key of ['basis-field','adjusting-field','error','result','preview-btn','apply-btn'])map[`budget-seed-${key}`]=node();
    const ctx={console,URLSearchParams,todayISO:()=> '2026-12-02',escapeHtml:esc,Store:{get:()=>company},
        Terms:{text:s=>s,isNonprofit:()=>false,isConstruction:()=>false},
        App:{get _navSeq(){return nav;},_overtaken:n=>n!==nav,_accountTree:()=>({path:a=>a.name}),navigate:p=>routes.push(p)},
        document:{getElementById:id=>map[id]||null},window:{open:(p,target)=>downloads.push({p,target})},
        API:{get:async p=>{requests.push({m:'GET',p});return reply('GET',p);},post:async(p,b)=>{requests.push({m:'POST',p,b:clean(b)});return reply('POST',p,b);}},
        $$:()=>inputs,toast:(...args)=>toasts.push(args),accountLabel:(a,name)=>`${a.account_number} ${name}`,
        confirm:()=>confirmed,prompt:()=>'2024 forecast scenario',openModal:(_title,_html,o)=>{seedForm.isConnected=true;modalClose=o.onClose;},
        closeModal:()=>{seedForm.isConnected=false;modalClose?.();}};
    vm.createContext(ctx);vm.runInContext(read('financial_analysis.js')+'\nthis.analysis=FinancialAnalysisPage;\n'+read('budgets.js')+'\nthis.budgets=BudgetsPage;',ctx);
    const b=ctx.budgets;b._year=2024;b._gridContext={year:2024,company,nav};
    return {a:ctx.analysis,b,fields,form:reportForm,seedFields,seedForm,map,requests,downloads,toasts,routes,
        reply:fn=>reply=fn,switch:()=>company='two',navigate:()=>nav++,setInputs:val=>inputs=val,setDatedFlows:val=>datedFlows=val,cancel:()=>confirmed=false};
}
test('report selects completed-month cutoff and requested budget year',()=>{
    const h=harness();
    const current=h.a.render({report:'budget-outlook',year:'2026'});
    assert.match(current,/value="11" selected>November/);
    assert.match(current,/value="quarterly"/);
    assert.match(h.a.render({report:'budget-outlook',year:'2024'}),/value="12" selected>December/);
    assert.match(h.a.render({report:'budget-outlook',year:'2027'}),/value="0" selected>No actual months/);
});
test('nonconsecutive year selection omits explicit dates and respects ordering',()=>{
    const h=harness();h.fields.years.value='2025, 2022, 2024';h.fields.exclude_adjusting.checked=true;
    const f=h.a.filters(h.form);assert.equal(f.qs.get('years'),'2025,2022,2024');
    assert.equal(f.qs.has('start_date'),false);assert.equal(f.qs.get('exclude_adjusting'),'true');
    h.a.filtersChanged({type:'input',target:h.fields.years});assert.equal(h.fields.start_date.disabled,true);assert.equal(h.fields.start_date.required,false);
    h.fields.years.value='';h.a.filtersChanged({type:'input',target:h.fields.years});assert.equal(h.fields.start_date.required,true);
    assert.equal(h.a.filters(h.form).qs.get('start_date'),'2024-01-01');
});
test('invalid duplicate years and reversed dates fail before transport',async()=>{
    const h=harness();h.fields.years.value='2024,2024';await h.a.run(event(h.form));assert.equal(h.requests.length,0);assert.match(h.map['fa-analysis-error'].textContent,/distinct/);
    h.fields.years.value='';h.fields.end_date.value='2023-12-31';await h.a.run(event(h.form));assert.equal(h.requests.length,0);assert.match(h.map['fa-analysis-error'].textContent,/valid date range/);
});
test('balance sheet disables adjusting exclusion and sends as-of date only',()=>{
    const h=harness();h.fields.kind.value='common-size-bs';h.fields.exclude_adjusting.checked=true;h.a.filtersChanged({type:'change',target:h.fields.kind});
    const f=h.a.filters(h.form);assert.equal(f.qs.get('as_of_date'),'2024-12-31');assert.equal(f.qs.has('exclude_adjusting'),false);assert.equal(h.fields.exclude_adjusting.disabled,true);
});
test('report values remain exact and user text escaped; every export uses resolved basis',async()=>{
    const h=harness();h.fields.years.value='2024,2022';await h.a.run(event(h.form));
    const html=h.map['fa-analysis-result'].innerHTML;assert.match(html,/\$81,000,000,000,000\.09/);assert.match(html,/100\.00%/);assert.match(html,/&lt;script&gt;unsafe&lt;\/script&gt;/);assert.doesNotMatch(html,/<script>/);assert.match(html,/aria-label="Unavailable"/);
    for(const kind of ['print','pdf','csv','xlsx'])h.a.export(kind);
    assert.equal(h.downloads.length,4);for(const d of h.downloads){const u=new URL(d.p,'https://example.invalid');assert.equal(u.searchParams.get('years'),'2024,2022');assert.equal(u.searchParams.get('basis'),'cash');}
    h.a.invalidate();h.a.export('csv');assert.equal(h.downloads.length,4);
});
for(const action of ['company','navigation','filters'])test(`late analysis results discarded after ${action} changes`,async()=>{
    const h=harness();let release;h.reply(()=>new Promise(resolve=>{release=resolve;}));const pending=h.a.run(event(h.form));
    if(action==='company')h.switch();if(action==='navigation')h.navigate();if(action==='filters')h.a.filtersChanged({type:'input',target:h.fields.years});
    release(data);await pending;assert.equal(h.a.result,null);assert.doesNotMatch(h.map['fa-analysis-result'].innerHTML,/Net income/);h.a.export('pdf');assert.equal(h.downloads.length,0);
});
test('budget grid renders explicit zero as zero, missing as blank, escapes account names',async()=>{
    const h=harness();h.reply(async(_m,p)=>p==='/accounts'?[{id:1,account_number:'001',name:'Sales <unsafe>',account_type:'income'}]:[{account_id:1,month:1,amount:0}]);
    const html=await h.b.render();assert.match(html,/data-acct="1" data-month="1"\s+value="0" data-budget-original="0"/);
    assert.match(html,/data-acct="1" data-month="2"\s+value="" data-budget-original=""/);assert.match(html,/Sales &lt;unsafe&gt;/);assert.match(html,/Populate Missing Budgets/);
});
const input=(v,m,original='')=>({...node(v),dataset:{acct:'1',month:String(m),budgetOriginal:original}});
test('budget save sends exact decimal text including zero, skips blanks and rejects entire invalid batch',async()=>{
    const h=harness(), cells=[input('0.00',1),input('',2),input('9999999999999.99',3)];h.setInputs(cells);h.reply(async()=>({saved:2}));await h.b.saveAll();
    assert.deepEqual(h.requests[0].b.map(x=>[x.month,x.amount]),[[1,'0.00'],[3,'9999999999999.99']]);assert.equal(cells[0].dataset.budgetOriginal,'0.00');
    cells.push(input('1.001',4));await h.b.saveAll();assert.equal(h.requests.length,1);assert.equal(cells[3].focused,true);
});
test('budget save cannot send a stale grid to a different company',async()=>{
    const h=harness();h.setInputs([input('100',1)]);h.switch();await h.b.saveAll();assert.equal(h.requests.length,0);
});
const preview={insert_count:1,existing_count:1,basis:'cash',warnings:['<Review>'],review_token:'a'.repeat(64),rows:[{account_number:'001',account_name:'Sales <unsafe>',month:1,source_amount:'100.01',proposed_amount:'110.01',existing_amount:null,action:'insert'}]};
test('seed review refuses unsaved grid; preview escapes rows and apply sends exact reviewed request',async()=>{
    const h=harness();h.setInputs([input('10',1,'0')]);h.b.openSeed();assert.equal(h.b._seed,null);assert.match(h.toasts[0][0],/Save or revert/);
    h.setInputs([input('0',1,'0')]);h.b.openSeed();h.seedFields.source.value='actual';h.seedFields.basis.value='cash';h.seedFields.adjust_percent.value='10.25';
    h.reply(async(_m,p)=>p.endsWith('/preview')?preview:{inserted:1,preserved:1});await h.b.previewSeed(event(h.seedForm));
    assert.equal(h.requests[0].b.adjust_percent,'10.25');assert.equal(h.requests[0].b.basis,'cash');assert.match(h.map['budget-seed-result'].innerHTML,/Sales &lt;unsafe&gt;/);assert.equal(h.map['budget-seed-apply-btn'].disabled,false);
    await h.b.applySeed();assert.equal(h.requests[1].p,'/budgets/seed/apply');assert.deepEqual(h.requests[1].b,{...h.requests[0].b,review_token:preview.review_token});assert.deepEqual(h.routes,['#/budgets']);
});
test('changed seed filters clear reviewed payload and block application',async()=>{
    const h=harness();h.b.openSeed();h.reply(async()=>preview);await h.b.previewSeed(event(h.seedForm));h.seedFields.source_year.value='2022';h.b.seedChanged();await h.b.applySeed();assert.equal(h.requests.length,1);assert.equal(h.map['budget-seed-apply-btn'].disabled,true);
});
for(const action of ['company','navigation','input'])test(`seed preview ignored after ${action} change`,async()=>{
    const h=harness();h.b.openSeed();let release;h.reply(()=>new Promise(resolve=>{release=resolve;}));const pending=h.b.previewSeed(event(h.seedForm));
    if(action==='company')h.switch();if(action==='navigation')h.navigate();if(action==='input')h.b.seedChanged();
    release(preview);await pending;await h.b.applySeed();assert.equal(h.requests.length,1);assert.equal(h.b._seed.preview,null);
});
test('server stale-seed rejection clears reviewed token and requires another preview',async()=>{
    const h=harness();h.b.openSeed();h.reply(async(_m,p)=>{if(p.endsWith('/preview'))return preview;throw Error('The budget preview changed');});await h.b.previewSeed(event(h.seedForm));await h.b.applySeed();assert.equal(h.b._seed.preview,null);assert.match(h.map['budget-seed-error'].textContent,/preview changed/);await h.b.applySeed();assert.equal(h.requests.length,2);
});

test('budget save cannot be submitted twice while pending; newly edited cells remain dirty',async()=>{
    const h=harness(), cell=input('12.34',1);h.setInputs([cell]);let release;
    h.reply(()=>new Promise(resolve=>{release=resolve;}));const pending=h.b.saveAll();
    await h.b.saveAll();assert.equal(h.requests.length,1);
    cell.value='20.00';release({saved:1});await pending;
    assert.equal(cell.dataset.budgetOriginal,'12.34');assert.equal(cell.value,'20.00');h.b.openSeed();assert.equal(h.b._seed,null);
});

function setupForecast(h) {
    h.fields.kind.value='cash-forecast';h.fields.as_of_date.value='2024-01-31';h.fields.weeks.value='2';
    h.fields.basis.value='cash';h.fields.years.value='2024,2022';h.fields.exclude_adjusting.checked=true;
    h.a.filtersChanged({type:'change',target:h.fields.kind});
}
const cashData={kind:'cash-forecast',title:'Cash flow forecast',basis:'accrual',currency:'EUR',period:'2024-01-31 cutoff',
    reconciled:true,opening_cash:'81000000000000.09',ending_cash:'81000000000000.09',minimum_week_end_cash:'12.34',first_shortfall_week:2,
    columns:[{label:'Week ending 2024-02-07',kind:'money'}],rows:[{account_number:'',label:'Projected ending bank cash',kind:'grand-total',cells:['81000000000000.09']}],
    notes:['<Review cash scenario>'],ratios:[],opening_accounts:[{account_number:'001',name:'Bank <reserve>',amount:'81000000000000.09'}],
    source_items:{receivables:[{source_kind:'invoice',reference:'<script>bad</script>',party_id:1,party_name:'Client <North>',due_date:'2024-02-01',scheduled_date:'2024-02-01',gross:'20.00',credit_offset:'0.00',modeled_amount:'20.00',week:1}],payables:[]}};

test('cash forecast isolates accrual cutoff and decimal assumptions from statement filters',()=>{
    const h=harness();setupForecast(h);
    assert.equal(h.fields.basis.disabled,true);assert.equal(h.fields.exclude_adjusting.disabled,true);assert.equal(h.fields.as_of_date.required,true);assert.equal(h.fields.weeks.required,true);
    assert.equal(h.map['fa-analysis-dated-field'].disabled,false);
    h.fields.other_receipts.value='9999999999999.99';h.fields.receipt_delay.value='7';
    h.setDatedFlows([{date:'2024-02-01',direction:'receipt',category:'operations',amount:'00050.1'},{date:'2024-02-14',direction:'payment',category:'tax',amount:'12'}]);
    const f=h.a.filters(h.form);assert.equal(f.kind,'cash-forecast');assert.equal(f.qs.get('basis'),'accrual');assert.equal(f.qs.get('other_receipts'),'9999999999999.99');
    assert.deepEqual(JSON.parse(f.qs.get('dated_flows')),[['2024-02-01','receipt','operations','50.10'],['2024-02-14','payment','tax','12.00']]);
    for(const name of ['years','year','through_month','start_date','end_date','exclude_adjusting'])assert.equal(f.qs.has(name),false);
    h.fields.kind.value='common-size-pl';h.a.filtersChanged({type:'change',target:h.fields.kind});assert.equal(h.map['fa-analysis-dated-field'].disabled,true);assert.equal(h.a.filters(h.form).qs.has('dated_flows'),false);
});

test('invalid dated flows and weekly amounts fail before transport',async()=>{
    const h=harness();setupForecast(h);
    for(const day of ['2024-01-31','2024-02-15','2024-02-30']){
        h.setDatedFlows([{date:day,direction:'payment',category:'tax',amount:'10'}]);await h.a.run(event(h.form));assert.equal(h.requests.length,0);assert.match(h.map['fa-analysis-error'].textContent,/within the forecast horizon/);
    }
    h.setDatedFlows([{date:'2024-02-01',direction:'payment',category:'tax',amount:'1'},{date:'2024-02-01',direction:'payment',category:'tax',amount:'01.00'}]);await h.a.run(event(h.form));assert.equal(h.requests.length,0);assert.match(h.map['fa-analysis-error'].textContent,/Duplicate/);
    h.setDatedFlows([{date:'2024-02-01',direction:'payment',category:'tax',amount:'1.001'}]);await h.a.run(event(h.form));assert.equal(h.requests.length,0);assert.match(h.map['fa-analysis-error'].textContent,/positive exact/);
    h.setDatedFlows([]);h.fields.other_payments.value='1e3';await h.a.run(event(h.form));assert.equal(h.requests.length,0);assert.match(h.map['fa-analysis-error'].textContent,/nonnegative/);
});

test('forecast uses exact home currency and safe evidence text, exports the same dated assumptions',async()=>{
    const h=harness();setupForecast(h);h.fields.forecast_view.value='detail';h.setDatedFlows([{date:'2024-02-01',direction:'payment',category:'tax',amount:'12.34'}]);h.reply(async()=>cashData);await h.a.run(event(h.form));
    const html=h.map['fa-analysis-result'].innerHTML;assert.match(html,/EUR 81,000,000,000,000\.09/);assert.match(html,/week 2/);assert.match(html,/Bank &lt;reserve&gt;/);assert.match(html,/Client &lt;North&gt;/);assert.match(html,/&lt;script&gt;bad&lt;\/script&gt;/);assert.doesNotMatch(html,/<script>/);
    for(const ext of ['csv','xlsx','pdf','print'])h.a.export(ext);assert.equal(h.downloads.length,4);
    for(const d of h.downloads){const qs=new URL(d.p,'https://example.invalid').searchParams;assert.equal(qs.get('basis'),'accrual');assert.equal(qs.get('view'),'detail');assert.deepEqual(JSON.parse(qs.get('dated_flows')),[['2024-02-01','payment','tax','12.34']]);}
});

test('unreconciled forecast explicitly withholds net projections',async()=>{
    const h=harness();setupForecast(h);h.reply(async()=>({...cashData,reconciled:false,ending_cash:null,minimum_week_end_cash:null,rows:[{...cashData.rows[0],cells:[null]}]}));await h.a.run(event(h.form));
    const html=h.map['fa-analysis-result'].innerHTML;assert.match(html,/Ending cash projections are withheld/);assert.match(html,/aria-label="Unavailable"/);assert.doesNotMatch(html,/Final projected cash/);
});

test('successful analysis saves only exact filters, not results',async()=>{
    const h=harness();setupForecast(h);h.setDatedFlows([{date:'2024-02-01',direction:'payment',category:'tax',amount:'12.34'}]);h.reply(async(_m,p)=>p==='/saved-reports'?{id:1}:cashData);await h.a.run(event(h.form));await h.a.saveCurrent();
    const save=h.requests[1];assert.equal(save.p,'/saved-reports');assert.equal(save.b.report_type,'financial_analysis');assert.equal(save.b.parameters.kind,'cash-forecast');assert.deepEqual(Object.keys(save.b.parameters).sort(),['filters','kind']);assert.equal(save.b.parameters.filters.basis,'accrual');assert.deepEqual(JSON.parse(save.b.parameters.filters.dated_flows),[['2024-02-01','payment','tax','12.34']]);
    h.switch();await h.a.saveCurrent();assert.equal(h.requests.length,2);
});

test('saved forecast reopens exact inputs and escapes stored names',async()=>{
    const h=harness();h.reply(async()=>({name:'<script>unsafe</script>',report_type:'financial_analysis',parameters:{kind:'cash-forecast',filters:{as_of_date:'2024-01-31',weeks:'2',basis:'accrual',view:'detail',other_payments:'15.02',dated_flows:JSON.stringify([['2024-02-03','payment','tax','12.34']])}}}));
    const html=await h.a.render({saved_id:'42'});assert.equal(h.requests[0].p,'/saved-reports/42');assert.match(html,/value="cash-forecast" selected/);assert.match(html,/name="as_of_date" type="date" value="2024-01-31"/);assert.match(html,/name="weeks" type="number" value="2"/);assert.match(html,/name="other_payments"[^>]+value="15.02"/);assert.match(html,/data-flow-date type="date" required value="2024-02-03"/);assert.match(html,/data-flow-amount[^>]+value="12.34"/);assert.match(html,/value="tax" selected/);assert.match(html,/&lt;script&gt;unsafe&lt;\/script&gt;/);assert.doesNotMatch(html,/<script>/);
});

test('late saved-filter response cannot enter another company',async()=>{
    const h=harness();let release;h.reply(()=>new Promise(resolve=>{release=resolve;}));const pending=h.a.render({saved_id:'42'});h.switch();release({report_type:'financial_analysis',name:'Confidential forecast',parameters:{kind:'cash-forecast',filters:{}}});assert.equal(await pending,'');
});

test('saved common-size years hide conflicting explicit date controls',()=>{
    const h=harness();const html=h.a.render({report:'common-size-bs'},{basis:'cash',years:'2024,2022'},'Saved');assert.match(html,/name="years" value="2024,2022"/);assert.match(html,/id="fa-analysis-asof-field" class="form-group" hidden/);assert.match(html,/value="cash" selected/);
});
