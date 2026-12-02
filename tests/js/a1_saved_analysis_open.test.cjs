const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../../app/static/js/reports.js'),'utf8');
const saved={id:42,name:'Cash scenario',report_type:'financial_analysis',parameters:{kind:'cash-forecast',filters:{as_of_date:'2024-01-31',other_payments:'500'}}};
function harness(){
    let company='first',nav=1,reply=async()=>[saved];const routes=[],requests=[],toasts=[];
    const ctx={console,URLSearchParams,escapeHtml:s=>String(s??'').replaceAll('<','&lt;').replaceAll('>','&gt;'),Store:{get:()=>company},T:s=>s,Terms:{text:s=>s},
        App:{get _navSeq(){return nav;},navigate:async url=>routes.push(url)},
        API:{get:async p=>{requests.push(p);return reply();}},toast:(...args)=>toasts.push(args)};
    vm.createContext(ctx);vm.runInContext(source+'\nthis.page=ReportsPage;',ctx);
    return {page:ctx.page,routes,requests,toasts,switch:()=>company='second',navigate:()=>nav++,reply:fn=>reply=fn};
}
test('saved analysis uses native report center and opens by ID, not financial assumptions in URL',async()=>{
    const h=harness();assert.equal(h.page._savedTitle(saved,{}),'Financial analysis — Cash flow forecast');assert.equal(h.page._savedAnalysisPeriod(saved.parameters),'As of 2024-01-31 · 13 weeks');assert.equal(h.page._savedAnalysisPeriod({kind:'common-size-bs',filters:{years:'<bad>'}}),'Years &lt;bad&gt;');
    await h.page.openSaved(42);assert.deepEqual(h.routes,['#/financial-analysis?saved_id=42']);assert.deepEqual(h.requests,['/saved-reports']);
});
test('late native saved-report response cannot open across companies',async()=>{
    const h=harness();let release;h.reply(()=>new Promise(resolve=>release=resolve));const pending=h.page.openSaved(42);h.switch();release([saved]);await pending;assert.deepEqual(h.routes,[]);
});
test('existing report links retain their address routing',async()=>{
    const h=harness();h.reply(async()=>[{id:1,report_type:'profit_loss',parameters:{start_date:'2024-01-01',end_date:'2024-12-31'}}]);await h.page.openSaved(1);assert.deepEqual(h.routes,['#/reports/profit-loss?start_date=2024-01-01&end_date=2024-12-31']);
});
