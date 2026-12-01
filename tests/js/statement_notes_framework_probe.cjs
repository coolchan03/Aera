// Run from the candidate root. Uses its DOM test double, real report-center rendering,
// period dialog, address handling, saved-report opening, note editor and save handlers.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const read = f => fs.readFileSync(f, 'utf8');
const dom = read('tests/js/admin_controls_probe.js').split('// ---- what a page offers')[0];
const { newWindow, El } = new Function('require', dom + '\nreturn {newWindow, El}') (require);
const w = newWindow('admin');
const c = w.ctx, A = c.App, D = c.document;
const nodes = new Map();
Object.defineProperty(El.prototype, 'isConnected', {get(){return D.body.contains(this);}});
El.prototype.addEventListener = function(k, cb){if(!nodes.has(this)) nodes.set(this,{}); nodes.get(this)[k]=cb;};
D.body.insertAdjacentHTML('beforeend','<div id="modal-overlay" class="hidden"><div id="modal"><div id="modal-title"></div></div></div>');
D.contains = n=>D.body.contains(n);
Object.assign(c, {URLSearchParams, navigator: {userAgent:'Node',platform:'Linux'}, hint:()=>'', prompt:()=> 'New review pack'});
for(const n of ['utils','reports']) vm.runInContext(read('app/static/js/'+n+'.js')+(n==='reports'?'\nthis.R=ReportsPage;':''),c);
const R=c.R, $=s=>D.querySelector(s);
const loc=c.location;
const notices=[]; c.toast=(m)=>notices.push(m);
A.settings={}; A.addressShown=()=>{}; A.renderOpenTabs=()=>{}; A.syncBack=()=>{};
A.dialogAddressed=()=>{}; A._dialogUnder='#/reports';
const backing=[]; let firstDate, savedList;
c.API.get=async path=>path==='/saved-reports'?(savedList?await savedList:backing):path==='/reports/first-date'?(await firstDate):path.startsWith('/saved-reports/')?backing.find(x=>x.id===Number(path.split('/').pop())):null;
c.API.post=async (path,b)=>{const record={...b,id:1};backing.push(record);return record;};
c.API.put=async (path,b)=>Object.assign(backing[0],b);
c.window.open=()=>{};const pause=()=>new Promise(r=>setTimeout(r,15));
function deferred(){let done;const p=new Promise(r=>{done=r});return {p,done};}
function call(el, attr='onclick'){return vm.runInContext('(function(){'+el.getAttribute(attr)+'}).call(target)',Object.assign(c,{target:el}));}
(async()=>{
 loc.hash='#/reports'; w.page.innerHTML=await R.render();
 if(process.argv[2]==='list-open'||process.argv[2]==='list-newer'){
  const wait=deferred(); savedList=wait.p;const routes=[];
  A.navigate=async path=>{A._navSeq++;loc.hash=path;routes.push(path);};
  const click=R.openSaved(1);
  if(process.argv[2]==='list-newer'){
   savedList=Promise.resolve([{id:2,report_type:'financial_statements',parameters:{}}]);
   await R.openSaved(2);
  }else await A.navigate('#/customers');
  wait.done([{id:1,report_type:'financial_statements',parameters:{}}]);await click;
  assert.equal(loc.hash,process.argv[2]==='list-newer'?'#/reports/financial-statements?template_id=2':'#/customers', 'overtaken Saved Reports list request changed the newer navigation');return;
 }
 loc.hash='#/reports/financial-statements';
 await R.openView('financial-statements',{period:'custom',start_date:'2025-01-01',end_date:'2025-12-31'});
 assert.equal(R._live.view,'financial-statements');assert.ok($('#statement-notes'));
 if(process.argv[2]==='readonly'){
  A.role='readonly'; A.readOnlyPass(w.modal);
  assert.ok(w.modal.querySelector('button[data-write]').classList.contains('hidden'),'template save hidden in readonly');
  assert.ok($('#statement-notes').disabled||$('#statement-notes').hasAttribute('readonly'),'readonly user can edit notes, disabling export with no save available');
  let opened=0;c.window.open=()=>{opened++;};R.openStatementPack('pdf');R.openStatementPack('print');
  assert.equal(opened,2,'readonly users retain both report exports');return;
 }
 const note=$('#statement-notes');note.value='Draft disclosure';call(note,'oninput');
 R.setParam('basis','cash');await pause();
 assert.equal(R._statementPack.notes,'Draft disclosure');assert.ok($('#statement-pack-pdf').disabled);
 if(process.argv[2]==='late-date'||process.argv[2]==='late-date-navigation'){
  const wait=deferred();firstDate=wait.p;
  $('#report-period-select').value='all_dates';
  const refresh=R.refresh();
  c.closeModal();
  assert.equal(loc.hash,'#/reports');
  if(process.argv[2]==='late-date-navigation'){A._navSeq++;loc.hash='#/customers';}
  wait.done({first_date:'2020-01-01'});await refresh;
  assert.equal(loc.hash,process.argv[2]==='late-date'?'#/reports':'#/customers','All dates request restored an obsolete pack address');return;
 }
 if(process.argv[2]==='pending-save-close'){
  const wait=deferred();c.API.post=async (path,b)=>{await wait.p;const record={...b,id:1};backing.push(record);return record;};
  const saving=R.saveStatementTemplate(true);c.closeModal();wait.done();await saving;
  assert.equal(loc.hash,'#/reports');assert.ok($('#modal-overlay').classList.contains('hidden'));
  assert.ok(w.page.querySelector('.saved-report-row'),'save completed after Close must update its own Report Center list');return;
 }
 await R.saveStatementTemplate(true);await pause();assert.equal(backing[0].parameters.notes,'Draft disclosure');
 assert.match(loc.hash,/template_id=1/);assert.ok(!$('#statement-pack-pdf').disabled);
 c.closeModal();await pause();assert.equal(loc.hash,'#/reports');
 assert.ok(w.page.querySelector('.saved-report-row'), 'newly saved template is absent after closing the pack');
 if(process.argv[2]==='refresh-list-newer'){
  const wait=deferred();savedList=wait.p;const old=R.refreshSavedSection();
  savedList=Promise.resolve([{...backing[0],name:'Newest template'}]);await R.refreshSavedSection();
  wait.done([{...backing[0],name:'Obsolete template'}]);await old;
  assert.ok(w.page.textContent.includes('Newest template'));assert.ok(!w.page.textContent.includes('Obsolete template'));
 }else if(process.argv[2]==='refresh-list-navigation'){
  const wait=deferred();savedList=wait.p;const old=R.refreshSavedSection();
  A._navSeq++;loc.hash='#/customers';w.page.innerHTML='<p>Customer center</p>';
  wait.done(backing);await old;assert.equal(w.page.textContent,'Customer center');
 }else if(process.argv[2]==='updated-dates'){
  loc.hash='#/reports/financial-statements';A._dialogUnder='#/reports';
  await R.openView('financial-statements',{template_id:1});
  $('#report-period-select').value='custom';$('#report-custom-start').value='2024-01-01';$('#report-custom-end').value='2024-12-31';await R.refresh();
  R.statementNotesChanged('Updated disclosure');await R.saveStatementTemplate(false);c.closeModal();
  assert.ok(w.page.textContent.includes('2024-01-01'));assert.ok(!w.page.textContent.includes('2025-01-01'));
  assert.equal(backing[0].parameters.notes,'Updated disclosure');
 }
})().catch(err=>{console.error(err.stack);process.exitCode=1;});
