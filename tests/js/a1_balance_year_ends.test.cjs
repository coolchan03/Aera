const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const calls = {};
const data = {basis:'cash',period_description:'As of 2024 and 2022 (not additive)',
    columns:[{as_of_date:'2024-12-31'},{as_of_date:'2022-12-31'}],
    rows:[{label:'Cash <unsafe>',depth:1,kind:'account',account_id:42,amounts:[90,40]},
          {label:'Total Assets',depth:0,kind:'subtotal',account_id:null,amounts:[90,40]}],
    basis_notes:['2022-12-31: Review <A/R>']};
const escapeHtml = s => String(s ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
const ctx = {console,URLSearchParams,setTimeout,clearTimeout,window:{},document:{addEventListener(){}},
    App:{settings:{}},$:()=>null,T:s=>s,escapeHtml,formatCurrency:String,
    Terms:{text:s=>s,isNonprofit:()=>false,isConstruction:()=>false},
    API:{get:async url=>{calls.request=url;return data;}}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname,'..','..','app','static','js','reports.js'), 'utf8')+'\nthis.page=ReportsPage;',ctx);
const page=ctx.page;
page.defaultPeriod=()=> 'this_year';
page.openPeriodModal=async (_t,_p,_cb,_l,_asOf,o)=>{calls.options=o};
page._exportButtons = ((old)=> (path,qs)=>{calls.export=qs;return old(path,qs)})(page._exportButtons);
(async()=>{
    await page.balanceSheet({years:'2024,2022',compare:'prior_year',basis:'cash'});
    assert.equal(calls.options.params.years,'2024,2022');
    assert.equal(calls.options.params.compare,undefined);
    const html=await page._balanceYearEnds('2026-12-31',{years:'2024,2022',basis:'cash'});
    assert.match(calls.request,/years=2024%2C2022/);assert.match(calls.request,/basis=cash/);
    assert.equal(page._viewReturn['balance-sheet'].years,'2024,2022');
    assert.match(html,/2024-12-31/);assert.match(html,/2022-12-31/);
    assert.match(html,/Cash &lt;unsafe&gt;/);assert.match(html,/Review &lt;A\/R&gt;/);
    assert.match(html,/balance-sheet\/xlsx/);assert.match(html,/openDrillDown/);
    assert.doesNotMatch(html,/<unsafe>/);
    assert.match(calls.export,/years=2024%2C2022/);
    console.log('Balance year-end toolbar and grid contract passed');
})().catch(e=>{console.error(e);process.exitCode=1});
