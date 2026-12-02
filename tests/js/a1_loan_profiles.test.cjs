const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../app/static/js/loan_planning.js'), 'utf8');
const clean = x => JSON.parse(JSON.stringify(x));
const terms = {
    balance_date:'2024-01-31', beginning_balance:'1200.00', apr_percent:'12', method:'compound',
    payment_frequency:'monthly', compounding_frequency:'monthly', installments:3, regular_payment:'400.00',
    fee_per_payment:'0.00', escrow_per_payment:'0.00', payoff_at_maturity:true, rate_changes:[], additional_principal:[]
};
const data = {name:'=Equipment <Loan>', lender:'Lender & Co.', original_principal:'2000.00', commencement_date:'2023-01-01', principal_account_id:8, dedicated_account_confirmed:true, notes:'<review>', terms};
const profile = {id:4, revision:1, current_revision:1, active:true, ...data, data, account_snapshot:{name:'Loan liability'}, reason:'Initial saved forecast', balance_date:terms.balance_date, beginning_balance:terms.beginning_balance};
const empty = {items:[],next_offset:null};
const check = {id:9, profile_revision:1, statement_date:'2024-01-31', reference:'<Statement>', observed:{lender_principal:'1200.00',ledger_principal:'1200.00',difference_ledger_minus_lender:'0.00',status:'matches',ledger_line_count:1}};
const schedule = {profile_id:4,profile_name:data.name,profile_revision:1,forecast_matches_saved:false,assumption:'Forecast',regular_payment:'400.00',ending_balance:'0.00',current_principal_through:'2025-01-31',current_principal_forecast:'1200.00',later_scheduled_principal:'0.00',unclassified_residual:'0.00',totals:{interest:'24.32',principal:'1200.00',fee:'0.00',escrow:'0.00',cash_outflow:'1224.32'},warnings:[],balance_date:'2024-01-31',rows:[]};
function harness(){
    let company='one', nav=1, locked=false, seq=0;
    const node = () => ({disabled:false,hidden:false,value:'',innerHTML:'',textContent:'',querySelectorAll:()=>[]});
    const fields={};
    for(const [k,v] of Object.entries({...terms,rate_changes:'',additional_principal:'',profile_name:data.name,lender:data.lender,original_principal:data.original_principal,commencement_date:data.commencement_date,principal_account_id:'8',dedicated_account_confirmed:true,profile_notes:data.notes,revision_reason:''})){
        fields[k]={...node(),type:typeof v==='boolean'?'checkbox':'text',checked:v===true,value:String(v)};
    }
    const button=node(), form={fields,elements:{namedItem:k=>fields[k]},reportValidity:()=>true,querySelector:()=>button,querySelectorAll:()=>[button,...Object.values(fields)],reset(){}};
    const map=Object.fromEntries(['lp-profile-toolbar','lp-history','lp-check-history','lp-results','lp-error','lp-profile-status','lp-profile-select','lp-more-profiles','lp-save-profile','lp-save-copy','lp-archive-profile','lp-save-check','lp-check-result','page-content'].map(k=>[k,node()]));
    map['loan-plan-form']=form;map['lp-principal-account']=fields.principal_account_id;
    const requests=[];
    let reply=async (method,p,b)=>{
        if(p.endsWith('/principal-accounts'))return [{id:8,name:'Loan liability',claimed_by:null}];
        if(p.includes('/schedule?'))return schedule;
        if(p.endsWith('/revisions'))return {items:[profile],next_offset:null};
        if(method==='GET'&&p.endsWith('/statement-checks'))return empty;
        if(method==='POST'&&p.endsWith('/statement-checks'))return check;
        if(p.endsWith('/archive'))return {...profile,revision:2,active:false};
        if(method==='PUT')return {...profile,revision:2,current_revision:2};
        return profile;
    };
    const call=(method,p,b)=>{requests.push({method,p,b:clean(b??null)});return reply(method,p,b);};
    const context={console,todayISO:()=> '2024-01-31',escapeHtml:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),Store:{get:()=>company},App:{get _navSeq(){return nav;},_overtaken:n=>n!==nav,isLocked:()=>locked},crypto:{randomUUID:()=>`key-${++seq}`},document:{getElementById:id=>map[id]||null},FormData:class{constructor(f){this.f=f.fields;}get(k){const x=this.f[k];return !x||x.disabled||x.type==='checkbox'&&!x.checked?null:x.value;}has(k){return this.get(k)!==null;}},API:{get:p=>call('GET',p),post:(p,b)=>call('POST',p,b),put:(p,b)=>call('PUT',p,b)}};
    vm.createContext(context);vm.runInContext(source+'\nthis.page=LoanPlanningPage;',context);
    const page=context.page;page.render({accounts:[{id:8,name:'Loan liability'}]});
    return {page,form,fields,map,requests,reply:fn=>{reply=fn;},load:()=>page.applyLoaded(page.profileContext(),profile,{items:[profile],next_offset:null},empty),lock:()=>locked=true,switch:()=>company='two',navigate:()=>nav++,statementEvent:()=>({preventDefault(){},currentTarget:{fields:Object.fromEntries(Object.entries({statement_date:'2024-01-31',lender_principal:'1200.00',statement_reference:'<Statement>',statement_note:'Note'}).map(([k,value])=>[k,{value}]))}})};
}
test('save captures exact inputs before disabling form, retries same UUID after lost response',async()=>{
    const h=harness();let reject;h.reply(()=>new Promise((_,r)=>reject=r));
    const pending=h.page.saveProfile();assert.equal(h.fields.beginning_balance.disabled,true);
    assert.equal(h.requests[0].b.terms.beginning_balance,'1200.00');assert.equal(h.requests[0].b.principal_account_id,8);assert.equal(h.requests[0].b.dedicated_account_confirmed,true);
    reject(Error('Response lost'));await pending;assert.equal(h.fields.beginning_balance.disabled,false);assert.match(h.map['lp-profile-status'].textContent,/Response lost/);
    const key=h.requests[0].b.record_id;h.reply(async (m,p)=>m==='POST'?profile:p.endsWith('/principal-accounts')?[]:empty);
    await h.page.saveProfile();assert.equal(h.requests[1].b.record_id,key);assert.equal(h.page.saved.loaded.id,4);assert.equal(h.page.saved.createKey,null);assert.equal(h.page.saved.dirty,false);
});
test('new revision requires reason and expected revision; archive preserves history',async()=>{
    const h=harness();h.load();await h.page.saveProfile();assert.equal(h.requests.length,0);
    h.fields.revision_reason.value='Revised';await h.page.saveProfile();assert.equal(h.requests[0].method,'PUT');assert.equal(h.requests[0].b.revision,1);assert.equal(h.requests[0].b.reason,'Revised');
    h.fields.revision_reason.value='Closed';await h.page.archiveProfile();const last=h.requests.at(-1);assert.match(last.p,/archive$/);assert.equal(last.b.revision,2);assert.equal(h.page.saved.loaded.active,false);
});
test('changing account clears confirmation and disables statement check until saved',async()=>{
    const h=harness();h.load();h.page.accountChanged();assert.equal(h.fields.dedicated_account_confirmed.checked,false);assert.equal(h.page.saved.dirty,true);assert.equal(h.map['lp-save-check'].disabled,true);await h.page.saveStatement(h.statementEvent());assert.equal(h.requests.length,0);
});
test('statement comparison preserves exact amount, revision, and escapes reference',async()=>{
    const h=harness();h.load();await h.page.saveStatement(h.statementEvent());assert.equal(h.requests[0].b.lender_principal,'1200.00');assert.equal(h.requests[0].b.revision,1);assert.match(h.map['lp-check-result'].innerHTML,/&lt;Statement&gt;/);assert.match(h.map['lp-check-result'].innerHTML,/Historical observation retained/);assert.equal(h.page.saved.checks.items.length,1);
});
test('read only role can regenerate saved forecast but cannot mutate records',async()=>{
    const h=harness();h.load();h.lock();await h.page.saveProfile();await h.page.archiveProfile();await h.page.saveStatement(h.statementEvent());assert.equal(h.requests.length,0);await h.page.regenerate(1);assert.equal(h.requests[0].method,'GET');assert.match(h.map['lp-results'].innerHTML,/Calculation differs/);assert.match(h.map['lp-results'].innerHTML,/&lt;Loan&gt;/);assert.match(h.page.csv(schedule),/"'=Equipment <Loan>"/);
});
for(const [label,act] of [['company switch',h=>h.switch()],['navigation',h=>h.navigate()]])test('late save response ignored after '+label,async()=>{
    const h=harness();let resolve;h.reply(()=>new Promise(r=>resolve=r));const pending=h.page.saveProfile();act(h);resolve(profile);await pending;assert.equal(h.page.saved.loaded,null);assert.equal(h.requests.length,1);
});
