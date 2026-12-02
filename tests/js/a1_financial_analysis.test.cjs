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
    let inputs=[];
    const fields = Object.fromEntries(Object.entries({kind:'common-size-pl',basis:'',years:'',start_date:'2024-01-01',end_date:'2024-12-31',as_of_date:'2024-12-31',year:'2024',through_month:'2',view:'summary',exclude_adjusting:''}).map(([k,v])=>[k,node(v)]));
    const reportForm=form(fields);map['fa-analysis-form']=reportForm;
    for(const key of ['result','error','years-field','start-field','end-field','asof-field','year-field','cutoff-field','view-field','adjust-field'])map[`fa-analysis-${key}`]=node();
    const seedFields=Object.fromEntries(Object.entries({source:'budget',source_year:'2023',adjust_percent:'0.00',basis:'',exclude_adjusting:''}).map(([k,v])=>[k,node(v)]));
    const seedForm=form(seedFields);map['budget-seed-form']=seedForm;
    for(const key of ['basis-field','adjusting-field','error','result','preview-btn','apply-btn'])map[`budget-seed-${key}`]=node();
    const ctx={console,URLSearchParams,todayISO:()=> '2026-12-02',escapeHtml:esc,Store:{get:()=>company},
        App:{get _navSeq(){return nav;},_overtaken:n=>n!==nav,_accountTree:()=>({path:a=>a.name}),navigate:p=>routes.push(p)},
        document:{getElementById:id=>map[id]||null},window:{open:(p,target)=>downloads.push({p,target})},
        API:{get:async p=>{requests.push({m:'GET',p});return reply('GET',p);},post:async(p,b)=>{requests.push({m:'POST',p,b:clean(b)});return reply('POST',p,b);}},
        $$:()=>inputs,toast:(...args)=>toasts.push(args),accountLabel:(a,name)=>`${a.account_number} ${name}`,
        confirm:()=>confirmed,openModal:(_title,_html,o)=>{seedForm.isConnected=true;modalClose=o.onClose;},
        closeModal:()=>{seedForm.isConnected=false;modalClose?.();}};
    vm.createContext(ctx);vm.runInContext(read('financial_analysis.js')+'\nthis.analysis=FinancialAnalysisPage;\n'+read('budgets.js')+'\nthis.budgets=BudgetsPage;',ctx);
    const b=ctx.budgets;b._year=2024;b._gridContext={year:2024,company,nav};
    return {a:ctx.analysis,b,fields,form:reportForm,seedFields,seedForm,map,requests,downloads,toasts,routes,
        reply:fn=>reply=fn,switch:()=>company='two',navigate:()=>nav++,setInputs:val=>inputs=val,cancel:()=>confirmed=false};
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
