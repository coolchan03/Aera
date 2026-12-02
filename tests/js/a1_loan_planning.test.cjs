const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname,'../../app/static/js/loan_planning.js'),'utf8');
function harness(){
    let company='one', nav=1;
    const button={disabled:false}, form={querySelector:()=>button}, result={innerHTML:'',textContent:''}, error={textContent:''};
    const map={'loan-plan-form':form,'lp-results':result,'lp-error':error};
    let reply;
    const requests=[];
    const fields={balance_date:'2024-01-31',beginning_balance:'100.00',apr_percent:'12',method:'compound',payment_frequency:'monthly',compounding_frequency:'monthly',installments:'3',regular_payment:'34.00',fee_per_payment:'0',escrow_per_payment:'0',rate_changes:'2: 10',additional_principal:'1: 1.25'};
    const context={console,todayISO:()=> '2024-01-31',escapeHtml:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),Store:{get:()=>company},App:{get _navSeq(){return nav;},_overtaken:n=>n!==nav,isLocked:()=>false},document:{getElementById:id=>map[id]||null},FormData:class{get(k){return fields[k]??null;}has(k){return Object.hasOwn(fields,k);}},API:{post:(p,b)=>{requests.push({p,b});return new Promise(resolve=>reply=resolve);}}};
    vm.createContext(context);vm.runInContext(source+'\nthis.page=LoanPlanningPage;',context);
    const page=context.page;
    const payload={assumption:'Estimate <not posted>',regular_payment:'34.00',ending_balance:'0.00',current_principal_through:'2025-01-31',current_principal_forecast:'100.00',later_scheduled_principal:'0.00',unclassified_residual:'0.00',totals:{interest:'2.00',principal:'100.00',fee:'0.00',escrow:'0.00',cash_outflow:'102.00'},warnings:['Verify lender evidence'],balance_date:'2024-01-31',rows:[{period:1,due_date:'2024-02-29',days:29,apr_percent:'12',opening_balance:'100.00',scheduled_principal:'33.00',additional_principal:'0.00',balloon_principal:'0.00',principal:'33.00',interest:'1.00',fee:'0.00',escrow:'0.00',cash_outflow:'34.00',closing_balance:'67.00'}]};
    return {page,fields,form,result,error,requests,button,resolve:()=>reply(payload),payload,company:()=>company='two',navigate:()=>nav++,event:{preventDefault(){},currentTarget:form}};
}
const clean = obj=>JSON.parse(JSON.stringify(obj));
test('native form and explicit decimal-string schedule payload',()=>{
    const h=harness(), html=h.page.render();
    assert.match(html,/Loan schedules/); assert.match(html,/not record a loan/); assert.match(html,/Rate changes/);
    const p=clean(h.page.payload(h.form));
    assert.equal(p.beginning_balance,'100.00');assert.equal(p.installments,3);
    assert.deepEqual(p.rate_changes,[{period:2,apr_percent:'10'}]);
    assert.deepEqual(p.additional_principal,[{period:1,amount:'1.25'}]);
    assert.equal(p.payoff_at_maturity,false);
});
test('invalid line is refused before the API call', async()=>{
    const h=harness();h.fields.rate_changes='bad line';await h.page.preview(h.event);
    assert.equal(h.requests.length,0);assert.match(h.error.textContent,/installment: value/);
});
test('real preview result is escaped and export retains allocations',async()=>{
    const h=harness();const pending=h.page.preview(h.event);assert.equal(h.requests[0].p,'/loan-planning/preview');
    assert.equal(h.button.disabled,true);h.resolve();await pending;
    assert.match(h.result.innerHTML,/Estimate &lt;not posted&gt;/);assert.match(h.result.innerHTML,/33.00/);assert.equal(h.button.disabled,false);
    const csv=h.page.csv(h.payload);assert.match(csv,/Loan forecast — not posted/);assert.match(csv,/"balloon_principal"/);assert.match(csv,/"33.00"/);
});
for(const [label,action] of [['changed terms',h=>h.page.invalidate()],['company switch',h=>h.company()],['navigation',h=>h.navigate()]]){
    test('late results ignored after '+label,async()=>{
        const h=harness();const pending=h.page.preview(h.event);action(h);h.resolve();await pending;
        assert.equal(h.result.innerHTML,'');assert.equal(h.page.result,null);
    });
}
