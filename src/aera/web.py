"""Web client for Aera (standard library only).

Serves a single-page UI and a JSON API over the same `.aera` company files the desktop app uses.
Reading needs a signed-in user. Writing needs the matching role permission (aera.security) and the
native GnuCash engine; without an engine the write endpoints refuse and change nothing.

Boundaries: client paths are confined to the company folder (--dir); POST bodies must be declared
application/json, and Host must be localhost, an IP address or an --allow-host name, so another web
page cannot drive the server; first-admin setup, company creation and the demo are accepted only
from this computer. Five wrong passwords lock a name for 15 minutes. Listening beyond this computer
needs --cert and --key (TLS), unless --allow-plain-http is given.

Run:  python -m aera.web --port 8000 [--dir <company folder>]
"""
from __future__ import annotations

import argparse
from datetime import date
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import ssl
import threading
import time
from urllib.parse import urlparse, parse_qs

from aera import encryption, security, web_screens
from aera.company import CompanyService, list_companies, company_path
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyLocked, CompanyStore
from aera.ui import services
from aera.ui.services import Workspace, read_dashboard, read_accounts, run_report, list_assets, list_loans


LOCKOUT_ATTEMPTS = 5
LOCKOUT_SECONDS = 15 * 60


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _json(handler, status, payload):
    body = json.dumps(payload, default=str).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


class AeraWebServer(ThreadingHTTPServer):
    """Threading server holding sessions and an optional native engine (single owning service)."""

    daemon_threads = True

    def __init__(self, address, handler, *, engine=None, engine_error="", root=None, allowed_hosts=()):
        super().__init__(address, handler)
        self.root = None if root is None else Path(root).resolve()
        self.allowed_hosts = {"localhost", *(name.lower() for name in allowed_hosts)}
        self.engine = engine
        self.engine_error = engine_error
        self.sessions = {}
        self.sessions_lock = threading.Lock()
        self.bank_previews = {}
        self.failures = {}  # (client address, company, name) -> (count, time of last failure)


def _workspace(path, engine=None):
    p = Path(path)
    if not p.is_file() or p.suffix.lower() != ".aera":
        raise ApiError(404, "company file not found")
    snapshot = CompanyStore(p).read()
    service = CompanyService(engine) if engine is not None else None
    return Workspace(path=p, name=snapshot.metadata.get("name", p.stem), demo=False, service=service)


def _asset_payload(asset):
    from aera.assets import asset_to_dict
    return asset_to_dict(asset)


def _loan_payload(loan):
    return loan.to_dict() if hasattr(loan, "to_dict") else dict(loan)


INDEX_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Aera Web</title>
<style>
:root{--bg:#F5F7FB;--surface:#FFFFFF;--alt:#EDF2F8;--text:#182235;--muted:#526075;--border:#D7DEEA;--primary:#1D4ED8;--on:#FFFFFF;--danger:#B42318}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0B1220;--surface:#121C2E;--alt:#18263D;--text:#E8EEF7;--muted:#AAB8CC;--border:#34445E;--primary:#8CB4FF;--on:#101828;--danger:#FFAAA0}}
:root[data-theme="dark"]{--bg:#0B1220;--surface:#121C2E;--alt:#18263D;--text:#E8EEF7;--muted:#AAB8CC;--border:#34445E;--primary:#8CB4FF;--on:#101828;--danger:#FFAAA0}
*{box-sizing:border-box}body{font-family:"Segoe UI",Arial,sans-serif;font-size:16px;margin:0;color:var(--text);background:var(--bg)}
header{padding:12px 16px;background:var(--surface);border-bottom:1px solid var(--border);display:flex;gap:12px;align-items:center;flex-wrap:wrap}
h1{font-size:20px;margin:0}nav button{flex:0 0 auto}nav{display:flex;gap:4px;flex-wrap:wrap;padding:8px 16px;background:var(--surface);border-bottom:1px solid var(--border)}
button{padding:8px 12px;min-height:44px;border:1px solid var(--border);border-radius:4px;background:var(--surface);color:var(--text);cursor:pointer}
button.primary{background:var(--primary);color:var(--on);border-color:var(--primary)}nav button{border-color:transparent;background:transparent}nav button.active{border-bottom:2px solid var(--primary);font-weight:600}
main{padding:16px;max-width:1200px;margin:0 auto}.panel{background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:16px;margin-bottom:12px}
input,select{padding:8px;min-height:44px;border:1px solid var(--border);border-radius:4px;background:var(--surface);color:var(--text);width:100%}
label{display:block;font-size:14px;color:var(--muted);margin-top:8px}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:end}.row>div{flex:1 1 160px}
.scroll{overflow-x:auto}.scroll input{min-width:110px}table{border-collapse:collapse;width:100%;margin-top:8px;font-size:14px;font-variant-numeric:tabular-nums}th,td{border-bottom:1px solid var(--border);padding:6px 8px;text-align:left}
.note{color:var(--muted);font-size:14px}.error{color:var(--danger)}pre{white-space:pre-wrap;overflow-wrap:anywhere}
.hidden{display:none}
@media (max-width:700px){nav{flex-wrap:nowrap;overflow-x:auto;white-space:nowrap}header{gap:6px}main{padding:8px}}
</style></head><body>
<header><h1>Aera Web</h1><div id="who" class="note"></div><div class="note"><label style="display:inline">Theme <select id="theme" onchange="setTheme(this.value)" style="width:auto"><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label> <label style="display:inline">Accent <input id="accent" type="color" onchange="setAccent(this.value)" style="width:44px;padding:2px"></label></div></header>
<div id="login" class="panel" style="max-width:420px;margin:24px auto">
 <h2>Sign in</h2>
 <p class="note">Company folder: <input id="dir" value="."></p>
 <p><button onclick="loadCompanies()">Load companies</button></p>
 <label>Company</label><select id="company"></select>
 <label>Username</label><input id="username" autocomplete="username">
 <label>Password</label><input id="password" type="password" autocomplete="current-password">
 <p><button class="primary" onclick="login()">Sign in</button> <button onclick="setup()">Create first admin</button></p>
 <p id="loginmsg" class="error"></p>
 <hr><p class="note">New company (needs the server's native engine):</p>
 <label>Company name</label><input id="new-name">
 <label>Company password (optional)</label><input id="new-pass" type="password">
 <p><button onclick="createCompanyNew()">Create company</button> <button onclick="createDemo()">Load demo company</button></p>
 <p id="newmsg" class="note"></p>
</div>
<nav id="nav" class="hidden"></nav>
<main id="main"></main>
<script>
let state={token:null,path:null,user:null,companies:[],panel:'dashboard'};
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(method,url,body){
 const headers={'Content-Type':'application/json'};
 if(state.token){headers['Authorization']='Bearer '+state.token;}
 const r=await fetch(url,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});
 const text=await r.text();
 let data;try{data=text?JSON.parse(text):{};}catch(e){data={error:text};}
 if(!r.ok){
  if(r.status===401){logout();}
  throw new Error(data.error||('Request failed ('+r.status+')'));
 }
 return data;
}
function msg(text,cls){ const el=$('loginmsg'); if(el){el.textContent=text||'';} }
async function loadCompanies(){
 try{
  const dir=$('dir').value;
  state.companies=await api('GET','/api/companies?dir='+encodeURIComponent(dir));
  const sel=$('company');sel.innerHTML='';
  for(const c of state.companies){const o=document.createElement('option');o.value=c.path;o.textContent=(c.metadata&&c.metadata.name)||c.path;sel.appendChild(o);}
  if(state.companies.length){sel.value=state.companies[0].path;}
  msg(state.companies.length?'':'No company files found in that folder.');
 }catch(e){msg(e.message);}
}
async function login(){
 try{
  msg('');
  const d=await api('POST','/api/login',{path:$('company').value,username:$('username').value,password:$('password').value});
  state.token=d.token;state.path=d.path;state.user=d.user;
  $('login').classList.add('hidden');$('nav').classList.remove('hidden');
  $('who').textContent=state.user.username+' ('+state.user.role+')';
  await loadScreens();renderNav();show('dashboard');
 }catch(e){msg(e.message);}
}
async function setup(){
 try{
  msg('');
  const d=await api('POST','/api/setup',{path:$('company').value,username:$('username').value,password:$('password').value});
  msg('Admin created. Sign in now.');
 }catch(e){msg(e.message);}
}
function logout(){state.token=null;state.user=null;$('login').classList.remove('hidden');$('nav').classList.add('hidden');$('main').innerHTML='';$('who').textContent='';}
const PANELS=[['dashboard','Dashboard'],['accounts','Accounts'],['register','Register'],['journal','Journal'],['banking','Banking'],['parties','Parties'],['documents','Documents'],['reports','Reports'],['payroll','Payroll'],['budgets','Budgets'],['taxes','Taxes'],['attachments','Attachments'],['assets','Assets'],['loans','Loans'],['backups','Backups'],['ai','AI'],['benchmarks','Benchmarks'],['taxora','Taxora'],['company','Company'],['users','Users']];
function hq(s){return esc(JSON.stringify(String(s??'')));}
function setTheme(v){if(v==='system'){document.documentElement.removeAttribute('data-theme');}else{document.documentElement.setAttribute('data-theme',v);}try{localStorage.setItem('aera-theme',v);}catch(e){}}
function setAccent(v){document.documentElement.style.setProperty('--primary',v);try{localStorage.setItem('aera-accent',v);}catch(e){}}
(function(){try{const t=localStorage.getItem('aera-theme')||'system';const s=$('theme');if(s){s.value=t;}setTheme(t);const ac=localStorage.getItem('aera-accent');if(ac){const a=$('accent');if(a){a.value=ac;}setAccent(ac);}}catch(e){}})();
const SCREEN_KEYS=new Set();
let screenData=null;
async function loadScreens(){
 try{
  const list=await api('GET','/api/screens?path='+encodeURIComponent(state.path));
  for(const s of list){if(!SCREEN_KEYS.has(s.key)){PANELS.push(['s:'+s.key,s.title]);SCREEN_KEYS.add(s.key);}}
  state.screens=new Set(list.map(s=>'s:'+s.key));
 }catch(e){state.screens=new Set();}
}
function screenTable(t,ti){
 let h='<div class="panel"><h3>'+esc(t.title)+'</h3><div class="scroll"><table aria-label="'+esc(t.title)+'"><tr>';
 for(const c of t.columns){h+='<th>'+esc(c)+'</th>';}
 h+='<th></th></tr>';
 t.rows.forEach((row,ri)=>{
  h+='<tr>';
  row.forEach((v,ci)=>{h+=t.editable?'<td><input aria-label="'+esc(t.columns[ci])+'" data-t="'+ti+'" data-r="'+ri+'" data-c="'+ci+'" value="'+esc(v)+'"></td>':'<td>'+esc(v)+'</td>';});
  const picks=screenData.actions.filter(a=>a.pick===t.name);
  h+='<td>'+(t.editable?'<button onclick="removeRow('+ti+','+ri+')">Remove</button>':picks.length?'<label><input type="radio" style="width:auto;min-height:0" name="pick-'+esc(t.name)+'" value="'+ri+'"> Select</label>':'')+'</td></tr>';
 });
 h+='</table></div>'+(t.editable?'<p><button onclick="addRow('+ti+')">Add row</button></p>':'')+'</div>';
 return h;
}
function drawScreen(){
 const d=screenData;
 let h='<div class="panel"><h2>'+esc(d.title)+'</h2><p class="note">'+esc(d.hint)+'</p><div class="row">';
 for(const f of d.fields){
  const id='f-'+f.name;const v=state.values[f.name]??f.default;
  h+='<div><label for="'+id+'">'+esc(f.label)+'</label>';
  if(f.options){h+='<select id="'+id+'">';for(const o of f.options){h+='<option'+(String(v)===String(o)?' selected':'')+'>'+esc(o)+'</option>';}h+='</select>';}
  else{h+='<input id="'+id+'" value="'+esc(v)+'">';}
  h+='</div>';
 }
 h+='</div><p>';
 for(const a of d.actions){h+='<button onclick="screenAction('+hq(a.name)+')">'+esc(a.label)+'</button> ';}
 h+='</p><p id="s-msg" class="note" role="status">'+esc(state.message||'')+'</p></div>';
 d.tables.forEach((t,i)=>{h+=screenTable(t,i);});
 if(state.results){h+=screenTable(Object.assign({},state.results,{editable:false,name:'results'}),-1);}
 $('main').innerHTML=h;
}
function keepInputs(){
 for(const f of screenData.fields){const el=$('f-'+f.name);if(el){state.values[f.name]=el.value;}}
 for(const el of document.querySelectorAll('input[data-t]')){screenData.tables[+el.dataset.t].rows[+el.dataset.r][+el.dataset.c]=el.value;}
}
function addRow(ti){keepInputs();const t=screenData.tables[ti];t.rows.push(t.columns.map(()=>''));drawScreen();}
function removeRow(ti,ri){keepInputs();screenData.tables[ti].rows.splice(ri,1);drawScreen();}
async function openScreen(key){
 screenData=await api('GET','/api/screen?path='+encodeURIComponent(state.path)+'&key='+encodeURIComponent(key));
 if(state.screenKey!==key){state.values={};state.message='';state.results=null;state.screenKey=key;}
 drawScreen();
}
async function screenAction(name){
 keepInputs();
 const spec=screenData.actions.find(a=>a.name===name);
 const values=Object.assign({},state.values);
 if(spec.pick){
  const chosen=document.querySelector('input[name="pick-'+spec.pick+'"]:checked');
  if(!chosen){$('s-msg').textContent='Select a row first.';return;}
  values.row=screenData.tables.find(t=>t.name===spec.pick).rows[+chosen.value][0];
 }
 const tables={};for(const t of screenData.tables){if(t.editable){tables[t.name]=t.rows;}}
 try{
  const out=await api('POST','/api/screen',{path:state.path,key:state.screenKey,action:name,values,tables});
  state.message=out.message||'';state.results=out.results||null;
  if(out.file){saveFile(out.file.filename,out.file.content_b64);}
  if(out.tables){for(const t of screenData.tables){if(out.tables[t.name]){t.rows=out.tables[t.name];}}drawScreen();return;}
  if(name==='calculate'||name==='preview'){drawScreen();return;}
  await openScreen(state.screenKey);
 }catch(e){$('s-msg').textContent=e.message;}
}
function saveFile(name,b64){
 if(window.AeraAndroid){window.AeraAndroid.save(name,b64);return;}
 const bin=atob(b64);const bytes=new Uint8Array(bin.length);for(let i=0;i<bin.length;i++){bytes[i]=bin.charCodeAt(i);}
 const url=URL.createObjectURL(new Blob([bytes]));const a=document.createElement('a');a.href=url;a.download=name;a.click();URL.revokeObjectURL(url);
}
function renderNav(){
 const nav=$('nav');nav.innerHTML='';
 for(const [key,label] of PANELS){if(key.startsWith('s:')&&!(state.screens&&state.screens.has(key)))continue;const b=document.createElement('button');b.textContent=label;b.onclick=()=>show(key);b.id='nav-'+key;nav.appendChild(b);}
}
async function show(panel){
 state.panel=panel;
 for(const [key] of PANELS){const b=$('nav-'+key);if(b)b.className=key===panel?'active':'';}
 const p=encodeURIComponent(state.path);
 const main=$('main');
 main.innerHTML='<div class="panel">Loading...</div>';
 try{
  if(panel.startsWith('s:')){
   await openScreen(panel.slice(2));
  }else if(panel==='dashboard'){
   const [d,t,r]=await Promise.all([api('GET','/api/dashboard?path='+p),api('GET','/api/tasks?path='+p),api('GET','/api/reconciliation?path='+p)]);
   const money=v=>v===null||v===undefined?'-':esc(v);
   let recent='';for(const x of (d.recent||[])){recent+='<tr><td>'+esc(x.posted_on)+'</td><td>'+esc(x.description)+'</td><td>'+esc(x.command_id)+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Dashboard</h2><p class="note">As of '+esc(d.as_of||'-')+'</p><table><tr><th>Income</th><th>Expenses</th><th>Net income</th></tr><tr><td>'+money(d.income)+'</td><td>'+money(d.expenses)+'</td><td>'+money(d.net_income)+'</td></tr></table></div>'+
    '<div class="panel"><h2>Recent transactions</h2><table><tr><th>Date</th><th>Description</th><th>Id</th></tr>'+recent+'</table></div>'+
    '<div class="panel"><h2>Tasks and reconciliation</h2><pre>'+esc(JSON.stringify({tasks:t,reconciliation:r},null,2))+'</pre></div>';
  }else if(panel==='accounts'){
   const [a,c]=await Promise.all([api('GET','/api/accounts?path='+p),api('GET','/api/company?path='+p)]);
   let html='<div class="panel"><h2>Chart of accounts</h2><table><tr><th>Id</th><th>Name</th><th>Type</th><th></th></tr>';
   for(const [id,name] of Object.entries(a.names||{})){html+='<tr><td>'+esc(id)+'</td><td>'+esc(name)+'</td><td>'+esc((a.types||{})[id]||'')+'</td><td><button onclick="editAccount('+hq(id)+','+hq(name)+','+hq((a.types||{})[id]||'')+')">Edit</button> <button onclick="deleteAccount('+hq(id)+')">Delete</button></td></tr>';}
   html+='</table><p class="note">Revision '+esc(c.generation)+'</p></div>'+
    '<div class="panel"><h2>Add or edit account</h2><div class="row"><div><label>Account id (edit only)</label><input id="ac-id"></div><div><label>Name</label><input id="ac-name"></div><div><label>Type</label><select id="ac-type"><option>BANK</option><option>CASH</option><option>ASSET</option><option>LIABILITY</option><option>EQUITY</option><option>INCOME</option><option>EXPENSE</option></select></div><div><label>Code</label><input id="ac-code"></div><div><label>Parent account id</label><input id="ac-parent"></div><div><label>Description</label><input id="ac-desc"></div></div><p><button class="primary" onclick="saveAccount()">Save account</button> <button onclick="clearAccountId()">Clear id</button></p><p id="acmsg" class="error"></p></div>'+
    '<div class="panel"><h2>Import chart of accounts (CSV: name, type, code, parent code, placeholder)</h2><div class="row"><div><label>Chart CSV file</label><input id="ac-file" type="file"></div></div><p><button onclick="importChart()">Import chart</button></p><p id="acimsg" class="error"></p></div>';
   main.innerHTML=html;
  }else if(panel==='register'){
   const accts=await api('GET','/api/accounts?path='+p);
   let opts='';for(const [id,name] of Object.entries(accts.names||{})){opts+='<option value="'+esc(id)+'">'+esc(name)+'</option>';}
   if(!opts){opts='<option value="">(no accounts)</option>';}
   main.innerHTML='<div class="panel"><h2>Register</h2><div class="row"><div><label>Account</label><select id="rg-acct">'+opts+'</select></div><div><label>From</label><input id="rg-start" type="date"></div><div><label>To</label><input id="rg-end" type="date"></div><div><label>Search</label><input id="rg-text"></div></div><p><button class="primary" onclick="loadRegister()">Show register</button></p><div id="rg-out"></div></div>';
  }else if(panel==='journal'){
   const accts=await api('GET','/api/accounts?path='+p);
   const postings=await api('GET','/api/postings?path='+p);
   let opts='';for(const [id,name] of Object.entries(accts.names||{})){opts+='<option value="'+esc(id)+'">'+esc(name)+'</option>';}
   let rows='';for(const x of (postings.postings||[])){rows+='<tr><td>'+esc(x.posted_on)+'</td><td>'+esc(x.description)+'</td><td>'+esc((x.splits||[]).map(s=>Array.isArray(s)?s[0]+' '+s[1]:(s.account_id+' '+s.value)).join(', '))+'</td><td>'+esc(x.native_transaction_id||'')+'</td><td><button onclick="editPosting('+hq(x.command_id)+','+hq(x.description)+','+hq(x.posted_on)+')">Edit</button> <button onclick="deletePosting('+hq(x.command_id)+','+hq(x.native_transaction_id||'')+')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>New journal entry</h2>'+
    '<div class="row"><div><label>Date</label><input id="j-date" type="date"></div><div><label>Description</label><input id="j-desc"></div></div>'+
    '<div class="row"><div><label>Debit account</label><select id="j-debit">'+opts+'</select></div><div><label>Debit amount</label><input id="j-damount" inputmode="decimal" placeholder="125.25"></div>'+
    '<div><label>Credit account</label><select id="j-credit">'+opts+'</select></div><div><label>Credit amount</label><input id="j-camount" inputmode="decimal" placeholder="125.25"></div></div>'+
    '<p><button class="primary" onclick="postJournal()">Post entry</button></p><p id="jmsg" class="error"></p>'+(queued().length?'<p class="note">'+queued().length+' entry(s) waiting on this device. <button onclick="sendQueued()">Send waiting entries</button> <button onclick="dropQueued()">Discard</button></p>':'')+'</div>'+
    '<div class="panel"><h2>Saved postings</h2><table><tr><th>Date</th><th>Description</th><th>Splits</th><th>Native transaction</th><th></th></tr>'+rows+'</table></div>';
  }else if(panel==='reports'){
   const glAccts=await api('GET','/api/reports/accounts?path='+p);
   let glopts='<option value="">(choose for general ledger)</option>';for(const a of glAccts){glopts+='<option value="'+esc(a.account_id)+'">'+esc(a.name)+'</option>';}
   let exp='';for(const fmt of ['csv','html','xlsx','pdf']){exp+=' <button onclick="exportReport('+hq(fmt)+')">Export '+esc(fmt.toUpperCase())+'</button>';}
   main.innerHTML='<div class="panel"><h2>Reports</h2><div class="row"><div><label>Report</label><select id="r-kind"><option value="profit_and_loss">Profit and loss</option><option value="balance_sheet">Balance sheet</option><option value="trial_balance">Trial balance</option><option value="general_ledger">General ledger</option><option value="cash_flow">Cash flow</option></select></div><div><label>Start</label><input id="r-start" type="date" value="2026-01-01"></div><div><label>End</label><input id="r-end" type="date" value="2026-12-31"></div><div><label>Account (general ledger)</label><select id="r-account">'+glopts+'</select></div></div><p><button class="primary" onclick="runReport()">Run report</button>'+exp+'</p><p id="r-msg" class="error"></p><div id="r-out"></div></div>';
  }else if(panel==='assets'){
   const d=await api('GET','/api/assets?path='+p);
   state.assets=d;
   let rows='';for(const a of d){rows+='<tr><td>'+esc(a.asset_id)+'</td><td>'+esc(a.description)+'</td><td>'+esc(a.acquisition_date)+'</td><td>'+esc(a.cost)+'</td><td><button onclick="editAsset('+hq(a.asset_id)+')">Edit</button> <button onclick="deleteAsset('+hq(a.asset_id)+')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Fixed assets</h2><table><tr><th>Id</th><th>Description</th><th>Acquired</th><th>Cost</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add or edit asset</h2><div class="row"><div><label>Asset id</label><input id="a-id"></div><div><label>Description</label><input id="a-desc"></div><div><label>Acquired (YYYY-MM-DD)</label><input id="a-acq"></div><div><label>In service</label><input id="a-srv"></div></div>'+
    '<div class="row"><div><label>Cost</label><input id="a-cost" inputmode="decimal"></div><div><label>Business use %</label><input id="a-use" value="100" inputmode="decimal"></div><div><label>Depreciable reason</label><input id="a-reason" placeholder="Equipment over one year"></div></div>'+
    '<p><button class="primary" onclick="saveAsset()">Save asset</button></p><p id="amsg" class="error"></p></div>';
  }else if(panel==='loans'){
   const d=await api('GET','/api/loans?path='+p);
   state.loans=d;
   let rows='';for(const l of d){rows+='<tr><td>'+esc(l.loan_id)+'</td><td>'+esc(l.name)+'</td><td>'+esc(l.principal)+'</td><td>'+esc(l.annual_rate)+'</td><td>'+esc(l.periods)+'</td><td><button onclick="editLoan('+hq(l.loan_id)+')">Edit</button> <button onclick="deleteLoan('+hq(l.loan_id)+')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Loans</h2><table><tr><th>Id</th><th>Name</th><th>Principal</th><th>Annual rate</th><th>Periods</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add or edit loan</h2><div class="row"><div><label>Loan id</label><input id="l-id"></div><div><label>Name</label><input id="l-name"></div><div><label>Principal</label><input id="l-principal" inputmode="decimal"></div><div><label>Annual rate (0.05 = 5%)</label><input id="l-rate" inputmode="decimal"></div><div><label>Periods</label><input id="l-periods" inputmode="numeric"></div></div>'+
    '<p><button class="primary" onclick="saveLoan()">Save loan</button></p><p id="lmsg" class="error"></p></div>';
  }else if(panel==='taxora'){
   const d=await api('GET','/api/taxora?path='+p);
   main.innerHTML='<div class="panel"><h2>Taxora export</h2><p class="note">Trial balance, profit and loss, balance sheet, assets and depreciation schedule.</p><pre>'+esc(JSON.stringify(d,null,2))+'</pre></div>';
  }else if(panel==='banking'){
   const [st,accts]=await Promise.all([api('GET','/api/banking?path='+p),api('GET','/api/accounts?path='+p)]);
   const book=st.book; let lines='';
   if(book){for(const l of book.lines){lines+='<tr><td>'+esc(l.date)+'</td><td>'+esc(l.description)+'</td><td>'+esc(l.amount)+'</td><td>'+esc(l.status)+'</td><td>'+esc(l.category_account_id||l.command_id||'')+'</td><td><button onclick="bankCategorise('+hq(l.provider_id)+')">Categorise</button> <button onclick="bankMatch('+hq(l.provider_id)+')">Match</button> <button onclick="bankPost('+hq(l.provider_id)+')">Post</button></td></tr>';}}
   let opts='';for(const [id,name] of Object.entries(accts.names||{})){opts+='<option value="'+esc(id)+'">'+esc(name)+'</option>';}
   main.innerHTML='<div class="panel"><h2>Banking</h2><p class="note">'+esc(st.watch?JSON.stringify(st.watch):'No reconciliation warning.')+'</p>'+
    '<table><tr><th>Date</th><th>Description</th><th>Amount</th><th>Status</th><th>Account / entry</th><th></th></tr>'+lines+'</table></div>'+
    '<div class="panel"><h2>Live bank feed (SimpleFIN)</h2><p class="note">The access URL is used for this sync only and is not saved. Set AERA_SIMPLEFIN_ACCESS_URL on the server or type it here.</p><div class="row"><div><label>SimpleFIN access URL</label><input id="bk-url" type="password"></div><div><label>Bank account id</label><input id="bk-sync-acct" value="'+esc(book&&book.bank_account_id?book.bank_account_id:'')+'"></div><div><label>Since date</label><input id="bk-since" type="date"></div></div><p><button onclick="bankSync()">Sync SimpleFIN</button></p><p id="bk-smsg" class="error"></p></div>'+
    '<div class="panel"><h2>Import bank statement (OFX, QIF or CSV)</h2><div class="row"><div><label>Bank account id</label><input id="bk-acct" value="'+esc(book&&book.bank_account_id?book.bank_account_id:'')+'"></div><div><label>File</label><input id="bk-file" type="file"></div></div><p><button class="primary" onclick="importBank()">Import</button></p><p class="note">CSV needs a header row with date, description and amount columns. Refused rows write nothing.</p><p id="bk-imsg" class="error"></p></div>'+
    '<div class="panel"><h2>Categorise or reconcile</h2><div class="row"><div><label>Category account</label><select id="bk-cat">'+opts+'</select></div><div><label>Match entry id</label><input id="bk-match"></div></div>'+
    '<p class="note">Pick a line row first: use the row buttons to categorise with the selected account or post it.</p>'+
    '<div class="row"><div><label>Statement date</label><input id="bk-date" type="date"></div><div><label>Beginning balance</label><input id="bk-begin" inputmode="decimal"></div><div><label>Ending balance</label><input id="bk-end" inputmode="decimal"></div></div>'+
    '<p><button onclick="bankPreview()">Preview reconciliation</button></p><pre id="bk-preview"></pre><p><button class="primary" onclick="bankConfirm()">Confirm reconciliation</button></p><p id="bk-msg" class="error"></p></div>';
   state.bankToken=null;
  }else if(panel==='payroll'){
   const [runs,roles]=await Promise.all([api('GET','/api/payroll/runs?path='+p),api('GET','/api/payroll/roles?path='+p)]);
   let rows='';for(const r of runs){rows+='<tr><td>'+esc(r.run_id)+'</td><td>'+esc(r.pay_date)+'</td><td>'+esc(r.preparer)+'</td><td>'+esc(r.status)+'</td><td>'+esc(r.approver)+'</td><td>'+esc(r.journal_status)+'</td><td><button onclick="payrollApprove('+hq(r.run_id)+')">Approve</button> <button onclick="payrollPost('+hq(r.run_id)+')">Post</button></td></tr>';}
   let rrows='';for(const x of roles){rrows+='<tr><td>'+esc(x.key)+'</td><td>'+esc(x.label)+'</td><td>'+esc((x.types||[]).join(', '))+'</td><td>'+esc(x.account_name||'')+'</td><td>'+esc(x.status)+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Pay runs</h2><table><tr><th>Run</th><th>Pay date</th><th>Preparer</th><th>Status</th><th>Approver</th><th>Journal</th><th></th></tr>'+rows+'</table><p class="note">A preparer cannot approve their own run. Posting needs the native engine and the payroll account roles.</p><p id="pr-msg" class="error"></p></div>'+
    '<div class="panel"><h2>Payroll accounts</h2><table><tr><th>Role</th><th>Label</th><th>Allowed types</th><th>Account</th><th>Status</th></tr>'+rrows+'</table><p><button onclick="payrollCreate()">Create missing accounts</button></p></div>';
  }else if(panel==='taxes'){
   main.innerHTML='<div class="panel"><h2>Employer payroll tax estimate</h2><p class="note">Estimate only, from the saved draft table for one year. Not for filing. Nothing is saved.</p><div class="row"><div><label>Year</label><input id="tx-year" value="2026" inputmode="numeric"></div><div><label>Wages per employee (comma separated)</label><input id="tx-wages" placeholder="60000, 45000"></div></div><p><button class="primary" onclick="taxEstimate()">Estimate</button></p><pre id="tx-out"></pre></div>';
  }else if(panel==='parties'){
   const d=await api('GET','/api/parties?path='+p);
   let rows='';for(const x of d){rows+='<tr><td>'+esc(x.id)+'</td><td>'+esc(x.name)+'</td><td>'+esc(x.kind)+'</td><td>'+esc(x.email||'')+'</td><td><button onclick="editParty('+hq(x.id)+','+hq(x.kind)+','+hq(x.name)+','+hq(x.email||'')+')">Edit</button> <button onclick="partyHistory('+hq(x.id)+')">History</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Customers and vendors</h2><table><tr><th>Id</th><th>Name</th><th>Kind</th><th>Email</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add or edit party</h2><div class="row"><div><label>Party id (edit only)</label><input id="p-id"></div><div><label>Kind</label><select id="p-kind"><option value="customer">customer</option><option value="vendor">vendor</option></select></div><div><label>Name</label><input id="p-name"></div><div><label>Email</label><input id="p-email"></div></div><p><button class="primary" onclick="saveParty()">Save party</button></p><p id="pmsg" class="error"></p></div>'+'<div class="panel"><h2>Party history</h2><pre id="p-hist"></pre></div>';
  }else if(panel==='documents'){
   const d=await api('GET','/api/documents?path='+p);
   let rows='';for(const x of d){rows+='<tr><td>'+esc(x.id)+'</td><td>'+esc(x.kind)+'</td><td>'+esc(x.party_id)+'</td><td>'+esc(x.total)+'</td><td>'+esc(x.balance)+'</td><td>'+esc(x.posted_on)+'</td><td>'+esc(x.status)+'</td><td>'+esc(x.ledger)+'</td><td><button onclick="postDocument('+hq(x.id)+')">Post</button></td></tr>';}
   const parties=await api('GET','/api/parties?path='+p);
   let popts='';for(const x of parties){popts+='<option value="'+esc(x.id)+'">'+esc(x.name)+' ('+esc(x.kind)+')</option>';}
   main.innerHTML='<div class="panel"><h2>Invoices and bills</h2><table><tr><th>Id</th><th>Kind</th><th>Party</th><th>Total</th><th>Balance</th><th>Date</th><th>Status</th><th>Ledger</th><th></th></tr>'+rows+'</table><p id="doc-msg" class="error"></p></div>'+
    '<div class="panel"><h2>New document</h2><div class="row"><div><label>Kind</label><select id="doc-kind"><option value="AR">AR invoice</option><option value="AP">AP bill</option></select></div><div><label>Party</label><select id="doc-party">'+popts+'</select></div><div><label>Amount</label><input id="doc-amt" inputmode="decimal"></div><div><label>Date</label><input id="doc-date" type="date"></div></div><p><button class="primary" onclick="createDoc()">Save document</button></p></div>'+'<div class="panel"><h2>Payment, deposit and deposit correction</h2><div class="row"><div><label>Document id</label><input id="pm-doc"></div><div><label>Payment amount</label><input id="pm-amt" inputmode="decimal"></div><div><label>Payment id (to post)</label><input id="pm-id"></div><div><label>Date</label><input id="pm-date" type="date"></div></div><p><button onclick="recordPayment()">Record payment</button> <button onclick="postPayment()">Post payment</button></p><div class="row"><div><label>Party id (deposit)</label><input id="dp-party"></div><div><label>Gross</label><input id="dp-gross" inputmode="decimal"></div><div><label>Merchant fee</label><input id="dp-fee" inputmode="decimal" value="0"></div><div><label>Date</label><input id="dp-date" type="date"></div><div><label>Deposit id</label><input id="dp-id"></div></div><p><button onclick="recordDeposit()">Record deposit</button> <button onclick="postDeposit()">Post deposit</button> <button onclick="previewCorrection()">Preview deposit correction</button> <button onclick="correctDeposit()">Correct deposit to gross</button></p><p class="note">Deposit correction needs a reason and the native engine; it reverses a needs-review net deposit and records it again on the gross basis.</p><p id="pm-msg" class="error"></p><pre id="dp-plan"></pre></div>';
  }else if(panel==='budgets'){
   const d=await api('GET','/api/budgets?path='+p);
   let rows='';for(const b of d){rows+='<tr><td>'+esc(b.name)+'</td><td>'+esc(b.version)+'</td><td>'+esc(b.created_by)+'</td><td>'+esc(b.reason)+'</td><td>'+esc(b.lines)+'</td><td><button onclick="showVariance('+hq(b.name)+','+hq(b.version)+')">Variance</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Budgets</h2><table><tr><th>Name</th><th>Version</th><th>By</th><th>Reason</th><th>Lines</th><th></th></tr>'+rows+'</table></div><div class="panel"><h2>Save budget</h2><div class="row"><div><label>Name</label><input id="bg-name"></div><div><label>Reason</label><input id="bg-reason"></div></div><div><label>Rows: one per line as account_id, period (YYYY-MM), amount</label><textarea id="bg-rows" rows="3" style="width:100%"></textarea></div><p><button class="primary" onclick="saveBudget()">Save budget</button></p><p id="bg-msg" class="error"></p></div>'+'<div class="panel"><h2>Budget variance</h2><pre id="bv-out"></pre></div>';
  }else if(panel==='attachments'){
   const posts=await api('GET','/api/postings?path='+p);
   const atts=await api('GET','/api/attachments?path='+p);
   let rows='';for(const a of atts){rows+='<tr><td>'+esc(a.transaction_id)+'</td><td>'+esc(a.file_name)+'</td><td>'+esc(a.size)+'</td><td>'+esc(a.sha256.slice(0,12))+'</td><td><button onclick="downloadAttachment('+hq(a.attachment_id)+')">Save</button> <button onclick="deleteAttachment('+hq(a.attachment_id)+')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Attachments</h2><table><tr><th>Transaction</th><th>File</th><th>Bytes</th><th>SHA-256</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add attachment</h2><div class="row"><div><label>Transaction id</label><input id="at-tx"></div><div><label>File</label><input id="at-file" type="file"></div></div><p><button class="primary" onclick="addAttachment()">Upload</button></p><p id="atmsg" class="error"></p><p class="note">Saved postings: '+esc((posts.postings||[]).map(x=>x.command_id+' '+x.posted_on+' '+x.description).join(' | '))+'</p></div>';
  }else if(panel==='backups'){
   const sch=await api('GET','/api/backup/schedule?path='+p);
   main.innerHTML='<div class="panel"><h2>Backup schedule</h2><div class="row"><div><label>External folder</label><input id="b-folder" value="'+esc(sch.external_folder||'')+'"></div><div><label>Keep</label><input id="b-keep" value="'+esc(sch.keep||30)+'"></div><div><label>Interval days</label><input id="b-days" value="'+esc(sch.interval_days||7)+'"></div></div><p><button class="primary" onclick="saveSchedule()">Save schedule</button> <button onclick="runBackup(true)">Back up now</button> <button onclick="runBackup(false)">Run if due</button></p><p class="note">Last backup: '+esc(sch.last_backup||'never')+'</p><p id="bmsg" class="error"></p></div>'+'<div class="panel"><h2>Backup folders and restore</h2><div class="row"><div><label>Backups root folder</label><input id="br-root" value="'+esc(sch.external_folder||'')+'"></div><div><label>Restore to new company file (.aera)</label><input id="br-dest"></div><div><label>Backup folder to restore</label><input id="br-folder"></div></div><p><button onclick="listBackupRoot()">List backups</button> <button onclick="restoreBackup()">Restore to new file</button></p><p id="br-msg" class="error"></p><pre id="br-out"></pre></div>';
  }else if(panel==='ai'){
   const props=await api('GET','/api/ai/proposals?path='+p);
   let prows='';for(const x of props.slice().reverse()){prows+='<tr><td>'+esc(x.action)+'</td><td>'+esc(JSON.stringify(x.params))+'</td><td>'+esc(x.reason)+'</td><td>'+esc(x.status+(x.result?': '+x.result:''))+'</td><td>'+(x.status==='pending'?'<button onclick="decideAi('+hq(x.id)+',true)">Approve</button> <button onclick="decideAi('+hq(x.id)+',false)">Reject</button>':'')+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Proposed actions</h2><p class="note">Nothing happens until you approve it.</p><table><tr><th>Action</th><th>Details</th><th>Why</th><th>Status</th><th></th></tr>'+prows+'</table></div>'+
   '<div class="panel"><h2>Bookkeeper assistant</h2><p class="note">Optional local AI (Ollama). Proposals only; nothing is posted.</p><div class="row"><div><label>Question</label><input id="ai-q"></div></div><p><button class="primary" onclick="askAi()">Ask</button></p><pre id="ai-out"></pre></div>'+
    '<div class="panel"><h2>Categorise bank lines</h2><div class="row"><div><label>Lines (JSON list of date, description, amount)</label><input id="ai-lines" value="[]"></div></div><p><button class="primary" onclick="categorizeAi()">Propose accounts</button></p><pre id="ai-proposal"></pre></div>';
  }else if(panel==='benchmarks'){
   const d=await api('GET','/api/benchmarks?path='+p);
   let rows='';for(const b of d){rows+='<tr><td>'+esc(b.metric)+'</td><td>'+esc(b.value)+'</td><td>'+esc(b.unit)+'</td><td>'+esc(b.source)+'</td><td>'+esc(b.as_of)+'</td><td>'+esc(b.limits)+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Benchmarks (caller supplied)</h2><table><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Source</th><th>As of</th><th>Limits</th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add benchmark</h2><div class="row"><div><label>Metric</label><input id="bm-metric"></div><div><label>Value</label><input id="bm-value"></div><div><label>Unit</label><input id="bm-unit" value="USD"></div><div><label>Source</label><input id="bm-source"></div><div><label>As of</label><input id="bm-asof" placeholder="YYYY-MM-DD"></div><div><label>Limits</label><input id="bm-limits"></div></div><p><button class="primary" onclick="saveBenchmark()">Save benchmark</button></p><p id="bmmsg" class="error"></p></div>';
  }else if(panel==='company'){
   const c=await api('GET','/api/company?path='+p);
   const me=await api('GET','/api/me?path='+p);
   main.innerHTML='<div class="panel"><h2>Company</h2><table><tr><th>Name</th><td>'+esc((c.metadata||{}).name||'')+'</td></tr><tr><th>Company id</th><td>'+esc((c.metadata||{}).company_id||'')+'</td></tr><tr><th>Revision</th><td>'+esc(c.generation)+'</td></tr><tr><th>Closed through</th><td>'+esc(c.closed_through||'not closed')+'</td></tr><tr><th>Signed in as</th><td>'+esc(me.user.username+' ('+me.user.role+')')+'</td></tr></table><p class="note">Metadata</p><pre>'+esc(JSON.stringify(c.metadata,null,2))+'</pre></div>'+
    '<div class="panel"><h2>Change company password</h2><div class="row"><div><label>New company password (encrypted companies)</label><input id="cp-new" type="password"></div></div><p><button onclick="changeCompanyPassword()">Change password</button></p><p id="cpmsg" class="error"></p></div>';
  }else if(panel==='users'){
   const d=await api('GET','/api/users?path='+p);
   let rows='';for(const u of d){rows+='<tr><td>'+esc(u.username)+'</td><td>'+esc(u.role)+'</td><td>'+esc(u.active?'yes':'no')+'</td><td><button onclick="setUserRole('+hq(u.username)+')">Set role</button> <button onclick="setUserActive('+hq(u.username)+','+(u.active?'false':'true')+')">'+(u.active?'Deactivate':'Activate')+'</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Users</h2><table><tr><th>Username</th><th>Role</th><th>Active</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add user</h2><div class="row"><div><label>Username</label><input id="u-name"></div><div><label>Password (8+ characters)</label><input id="u-pass" type="password"></div><div><label>Role</label><select id="u-role"><option value="user">user</option><option value="manager">manager</option><option value="admin">admin</option></select></div></div><p><button class="primary" onclick="addUser()">Add user</button></p><p id="umsg" class="error"></p></div>'+
    '<div class="panel"><h2>Change company password</h2><div class="row"><div><label>New company password (encrypted companies)</label><input id="cp-new" type="password"></div></div><p><button onclick="changeCompanyPassword()">Change password</button></p><p id="cpmsg" class="error"></p></div>';
  }
 }catch(e){main.innerHTML='<div class="panel"><p class="error">'+esc(e.message)+'</p></div>';}
}
function newId(){const b=crypto.getRandomValues(new Uint8Array(16));b[6]=(b[6]&15)|64;b[8]=(b[8]&63)|128;const h=Array.from(b,x=>x.toString(16).padStart(2,'0')).join('');return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20);}
function queued(){try{return JSON.parse(localStorage.getItem('aera-queue')||'[]');}catch(e){return [];}}
function saveQueue(q){localStorage.setItem('aera-queue',JSON.stringify(q));}
async function postJournal(){
 const dateVal=$('j-date').value, desc=$('j-desc').value, debit=$('j-debit').value, credit=$('j-credit').value;
 const damt=$('j-damount').value, camt=$('j-camount').value;
 const entry={command_id:newId(),path:state.path,posted_on:dateVal,description:desc,splits:[{account_id:debit,value:damt},{account_id:credit,value:'-'+camt}]};
 try{await api('POST','/api/postings',entry);show('journal');}
 catch(e){
  if(e instanceof TypeError){saveQueue(queued().concat([entry]));$('jmsg').textContent='No connection. Saved on this device; use Send waiting entries when you are back.';}
  else{$('jmsg').textContent=e.message;}
 }
}
async function sendQueued(){
 const left=[];let problem='';
 for(const entry of queued()){
  if(entry.path!==state.path){left.push(entry);continue;}
  try{await api('POST','/api/postings',entry);}
  catch(e){left.push(entry);problem=entry.posted_on+' '+entry.description+': '+e.message;}
 }
 saveQueue(left);
 if(problem){alert('Not sent. '+problem);}
 show('journal');
}
function dropQueued(){if(confirm('Discard every entry waiting on this device?')){saveQueue([]);show('journal');}}
async function runReport(){
 try{
  let url='/api/reports?path='+encodeURIComponent(state.path)+'&kind='+$('r-kind').value+'&start='+$('r-start').value+'&end='+$('r-end').value;
  if($('r-account').value){url+='&account='+encodeURIComponent($('r-account').value);}
  const d=await api('GET',url);
  if(!d.rows||!d.rows.length){$('r-out').innerHTML='<p class="note">'+esc(d.reason||d.message||'No data.')+'</p>';return;}
  let html='<h3>'+esc(d.title)+'</h3><table>';for(let i=0;i<d.rows.length;i++){html+='<tr>';for(const cell of d.rows[i]){html+=(i===0?'<th>':'<td>')+esc(cell)+(i===0?'</th>':'</td>');}html+='</tr>';}
  $('r-out').innerHTML=html+'</table>';
 }catch(e){$('r-out').innerHTML='<p class="error">'+esc(e.message)+'</p>';}
}
async function deletePosting(commandId,nativeId){
 const reason=prompt('Reason for deleting this transaction:'); if(!reason){return;}
 const override=confirm('Override the reconciled check if this transaction is reconciled? Choose Cancel to refuse.');
 try{await api('POST','/api/postings/delete',{path:state.path,command_id:commandId,transaction_id:nativeId,reason:reason,override_reconciled:override});show('journal');}catch(e){alert(e.message);}
}
async function createAccount(){
 try{
  await api('POST','/api/accounts',{path:state.path,action:'create',name:$('ac-name').value,account_type:$('ac-type').value,code:$('ac-code').value,parent_id:$('ac-parent').value,description:$('ac-desc').value});
  show('accounts');
 }catch(e){$('acmsg').textContent=e.message;}
}
async function createDoc(){
 try{
  await api('POST','/api/documents',{path:state.path,kind:$('doc-kind').value,party_id:$('doc-party').value,amount:$('doc-amt').value,posted_on:$('doc-date').value});
  show('documents');
 }catch(e){$('doc-msg').textContent=e.message;}
}
async function postDocument(id){
 try{await api('POST','/api/documents/post',{path:state.path,action:'document',doc_id:id});show('documents');}catch(e){$('doc-msg').textContent=e.message;}
}
async function showVariance(name,version){
 try{
  const d=await api('GET','/api/budgets/variance?path='+encodeURIComponent(state.path)+'&name='+encodeURIComponent(name)+'&version='+encodeURIComponent(version));
  $('bv-out').textContent=JSON.stringify(d,null,2);
 }catch(e){$('bv-out').textContent=e.message;}
}
async function downloadAttachment(id){
 try{
  const d=await api('GET','/api/attachments/content?path='+encodeURIComponent(state.path)+'&attachment_id='+encodeURIComponent(id));
  saveFile(d.record.file_name,d.data_b64);
 }catch(e){alert(e.message);}
}
async function importBank(){
 try{
  const f=$('bk-file').files[0]; if(!f){throw new Error('Choose a statement file first.');}
  const buf=await f.arrayBuffer(); let bin=''; const bytes=new Uint8Array(buf); for(let i=0;i<bytes.length;i++){bin+=String.fromCharCode(bytes[i]);}
  await api('POST','/api/banking/import',{path:state.path,bank_account_id:$('bk-acct').value,filename:f.name,data_b64:btoa(bin)});
  show('banking');
 }catch(e){$('bk-imsg').textContent=e.message;}
}
async function bankCategorise(providerId){
 try{await api('POST','/api/banking/categorise',{path:state.path,provider_id:providerId,account_id:$('bk-cat').value});show('banking');}catch(e){alert(e.message);}
}
async function bankPost(providerId){
 try{await api('POST','/api/banking/post',{path:state.path,provider_id:providerId});show('banking');}catch(e){alert(e.message);}
}
async function bankPreview(){
 try{
  const d=await api('POST','/api/banking/reconcile-preview',{path:state.path,statement_date:$('bk-date').value,beginning:$('bk-begin').value,ending:$('bk-end').value});
  state.bankToken=d.token; $('bk-preview').textContent=(d.review||[]).join('\\n');
 }catch(e){$('bk-preview').textContent=e.message;state.bankToken=null;}
}
async function bankConfirm(){
 if(!state.bankToken){$('bk-msg').textContent='Preview the reconciliation first.';return;}
 if(!confirm('Save this reconciliation with the shown adjusted beginning balance?')){return;}
 try{await api('POST','/api/banking/reconcile',{path:state.path,token:state.bankToken});state.bankToken=null;show('banking');}catch(e){$('bk-msg').textContent=e.message;}
}
async function payrollApprove(runId){
 try{await api('POST','/api/payroll/approve',{path:state.path,run_id:runId});show('payroll');}catch(e){$('pr-msg').textContent=e.message;}
}
async function payrollPost(runId){
 try{await api('POST','/api/payroll/post',{path:state.path,run_id:runId});show('payroll');}catch(e){$('pr-msg').textContent=e.message;}
}
async function payrollCreate(){
 try{await api('POST','/api/payroll/accounts',{path:state.path,action:'create'});show('payroll');}catch(e){$('pr-msg').textContent=e.message;}
}
async function taxEstimate(){
 try{
  const d=await api('GET','/api/taxes/estimate?path='+encodeURIComponent(state.path)+'&year='+encodeURIComponent($('tx-year').value)+'&wages='+encodeURIComponent($('tx-wages').value));
  $('tx-out').textContent=JSON.stringify(d,null,2);
 }catch(e){$('tx-out').textContent=e.message;}
}
async function setUserRole(username){
 const role=prompt('New role for '+username+': user, manager or admin'); if(!role){return;}
 try{await api('POST','/api/users/role',{path:state.path,username:username,role:role});show('users');}catch(e){$('umsg').textContent=e.message;}
}
async function setUserActive(username,active){
 try{await api('POST','/api/users/active',{path:state.path,username:username,active:active});show('users');}catch(e){$('umsg').textContent=e.message;}
}
async function changeCompanyPassword(){
 try{await api('POST','/api/company/password',{path:state.path,new_password:$('cp-new').value});$('cpmsg').textContent='Company password changed.';}catch(e){$('cpmsg').textContent=e.message;}
}
async function saveAsset(){
 try{
  await api('POST','/api/assets',{path:state.path,asset_id:$('a-id').value,description:$('a-desc').value,acquisition_date:$('a-acq').value,placed_in_service:$('a-srv').value,cost:$('a-cost').value,depreciable:true,depreciable_reason:$('a-reason').value,business_use_pct:$('a-use').value});
  show('assets');
 }catch(e){$('amsg').textContent=e.message;}
}
async function deleteAsset(id){
 try{await api('POST','/api/assets/delete',{path:state.path,asset_id:id});show('assets');}catch(e){alert(e.message);}
}
async function saveLoan(){
 try{
  await api('POST','/api/loans',{path:state.path,loan_id:$('l-id').value,name:$('l-name').value,principal:$('l-principal').value,annual_rate:$('l-rate').value,periods:Number($('l-periods').value)});
  show('loans');
 }catch(e){$('lmsg').textContent=e.message;}
}
async function deleteLoan(id){
 try{await api('POST','/api/loans/delete',{path:state.path,loan_id:id});show('loans');}catch(e){alert(e.message);}
}
async function addUser(){
 try{
  await api('POST','/api/users',{path:state.path,username:$('u-name').value,password:$('u-pass').value,role:$('u-role').value});
  show('users');
 }catch(e){$('umsg').textContent=e.message;}
}
async function saveParty(){
 try{
  await api('POST','/api/parties',{path:state.path,party_id:$('p-id').value||undefined,kind:$('p-kind').value,name:$('p-name').value,email:$('p-email').value});
  show('parties');
 }catch(e){$('pmsg').textContent=e.message;}
}
async function editParty(id,kind,name,email){
 $('p-id').value=id; $('p-kind').value=kind; $('p-name').value=name; $('p-email').value=email;
}
async function partyHistory(id){
 try{const d=await api('GET','/api/parties/history?path='+encodeURIComponent(state.path)+'&party_id='+encodeURIComponent(id)); $('p-hist').textContent=JSON.stringify(d,null,2);}
 catch(e){$('p-hist').textContent=e.message;}
}
async function createCompanyNew(){
 try{const d=await api('POST','/api/companies/create',{dir:$('dir').value,name:$('new-name').value,password:$('new-pass').value}); $('newmsg').textContent='Created '+d.path; await loadCompanies();}
 catch(e){$('newmsg').textContent=e.message;}
}
async function createDemo(){
 try{const d=await api('POST','/api/demo',{dir:$('dir').value||'.runtime/web-demo'}); $('newmsg').textContent='Demo company: '+d.path; await loadCompanies();}
 catch(e){$('newmsg').textContent=e.message;}
}
async function saveAccount(){
 try{
  const id=$('ac-id').value.trim();
  const body={path:state.path,name:$('ac-name').value,code:$('ac-code').value,parent_id:$('ac-parent').value,description:$('ac-desc').value,account_type:$('ac-type').value};
  if(id){body.action='edit'; body.account_id=id;}else{body.action='create';}
  await api('POST','/api/accounts',body); show('accounts');
 }catch(e){$('acmsg').textContent=e.message;}
}
function clearAccountId(){$('ac-id').value='';}
function editAccount(id,name,kind){
 $('ac-id').value=id; $('ac-name').value=name; $('ac-type').value=kind; $('ac-code').value=''; $('ac-desc').value='';
}
async function deleteAccount(id){
 if(!confirm('Delete account '+id+'?')){return;}
 try{await api('POST','/api/accounts',{path:state.path,action:'delete',account_id:id}); show('accounts');}catch(e){$('acmsg').textContent=e.message;}
}
async function importChart(){
 try{
  const f=$('ac-file').files[0]; if(!f){throw new Error('Choose a chart CSV file first.');}
  const text=await f.text();
  const d=await api('POST','/api/accounts/import',{path:state.path,csv_text:text});
  $('acimsg').textContent='Imported '+d.imported+' account(s).'; show('accounts');
 }catch(e){$('acimsg').textContent=e.message;}
}
async function loadRegister(){
 try{
  const q='path='+encodeURIComponent(state.path)+'&account_id='+encodeURIComponent($('rg-acct').value)+'&start='+encodeURIComponent($('rg-start').value)+'&end='+encodeURIComponent($('rg-end').value)+'&text='+encodeURIComponent($('rg-text').value);
  const d=await api('GET','/api/register?'+q);
  let html='<p class="note">Brought forward: '+esc(d.brought_forward)+'</p><table><tr><th>Date</th><th>Description</th><th>Transfer</th><th>Deposit</th><th>Withdrawal</th><th>Balance</th></tr>';
  for(const r of d.rows){html+='<tr><td>'+esc(r.posted_on)+'</td><td>'+esc(r.description)+'</td><td>'+esc(r.transfer)+'</td><td>'+esc(r.deposit||'')+'</td><td>'+esc(r.withdrawal||'')+'</td><td>'+esc(r.balance)+'</td></tr>';}
  $('rg-out').innerHTML=html+'</table>';
 }catch(e){$('rg-out').innerHTML='<p class="error">'+esc(e.message)+'</p>';}
}
async function editPosting(commandId,description,postedOn){
 const desc=prompt('New description:',description); if(desc===null){return;}
 const day=prompt('New date (YYYY-MM-DD):',postedOn); if(day===null){return;}
 const reason=prompt('Reason for this change:'); if(!reason){return;}
 try{await api('POST','/api/postings/edit',{path:state.path,command_id:commandId,description:desc,posted_on:day,reason:reason}); show('journal');}catch(e){alert(e.message);}
}
async function recordPayment(){
 try{await api('POST','/api/documents/payment',{path:state.path,doc_id:$('pm-doc').value,amount:$('pm-amt').value,posted_on:$('pm-date').value}); show('documents');}catch(e){$('pm-msg').textContent=e.message;}
}
async function postPayment(){
 try{await api('POST','/api/documents/post',{path:state.path,action:'payment',doc_id:$('pm-doc').value,payment_id:$('pm-id').value}); show('documents');}catch(e){$('pm-msg').textContent=e.message;}
}
async function recordDeposit(){
 try{await api('POST','/api/documents/deposit',{path:state.path,party_id:$('dp-party').value,gross:$('dp-gross').value,merchant_fee:$('dp-fee').value,posted_on:$('dp-date').value}); show('documents');}catch(e){$('pm-msg').textContent=e.message;}
}
async function postDeposit(){
 try{await api('POST','/api/documents/post',{path:state.path,action:'deposit',deposit_id:$('dp-id').value}); show('documents');}catch(e){$('pm-msg').textContent=e.message;}
}
async function previewCorrection(){
 try{const d=await api('POST','/api/documents/deposit-correction/preview',{path:state.path,deposit_id:$('dp-id').value}); $('dp-plan').textContent=JSON.stringify(d,null,2);}catch(e){$('dp-plan').textContent=e.message;}
}
async function correctDeposit(){
 const reason=prompt('Reason for correcting this deposit to the gross basis:'); if(!reason){return;}
 if(!confirm('Reverse this needs-review deposit and record it again on the gross basis?')){return;}
 try{const d=await api('POST','/api/documents/deposit-correction',{path:state.path,deposit_id:$('dp-id').value,reason:reason}); $('dp-plan').textContent=JSON.stringify(d,null,2);}catch(e){$('dp-plan').textContent=e.message;}
}
async function saveBudget(){
 try{
  const rows=[];
  for(const line of $('bg-rows').value.split(String.fromCharCode(10))){
   if(!line.trim()){continue;}
   const parts=line.split(',').map(x=>x.trim());
   rows.push({account:parts[0]||'',period:parts[1]||'',amount:parts[2]||''});
  }
  await api('POST','/api/budgets',{path:state.path,name:$('bg-name').value,reason:$('bg-reason').value,rows:rows});
  show('budgets');
 }catch(e){$('bg-msg').textContent=e.message;}
}
async function listBackupRoot(){
 try{const d=await api('GET','/api/backups/list?path='+encodeURIComponent(state.path)+'&root='+encodeURIComponent($('br-root').value)); $('br-out').textContent=JSON.stringify(d,null,2);}catch(e){$('br-out').textContent=e.message;}
}
async function restoreBackup(){
 try{const d=await api('POST','/api/backup/restore',{path:state.path,folder:$('br-folder').value,destination:$('br-dest').value}); $('br-msg').textContent='Restored to '+JSON.stringify(d);}catch(e){$('br-msg').textContent=e.message;}
}
async function bankSync(){
 try{const d=await api('POST','/api/banking/sync',{path:state.path,access_url:$('bk-url').value,bank_account_id:$('bk-sync-acct').value,since:$('bk-since').value}); $('bk-smsg').textContent=JSON.stringify(d); show('banking');}catch(e){$('bk-smsg').textContent=e.message;}
}
async function bankMatch(providerId){
 try{await api('POST','/api/banking/match',{path:state.path,provider_id:providerId,command_id:$('bk-match').value}); show('banking');}catch(e){$('bk-msg').textContent=e.message;}
}
async function exportReport(fmt){
 try{
  let url='/api/reports/export?path='+encodeURIComponent(state.path)+'&kind='+$('r-kind').value+'&start='+$('r-start').value+'&end='+$('r-end').value+'&format='+fmt;
  if($('r-account').value){url+='&account='+encodeURIComponent($('r-account').value);}
  const d=await api('GET',url);
  saveFile(d.filename,d.content_b64);
 }catch(e){$('r-msg').textContent=e.message;}
}
function editAsset(id){
 const a=(state.assets||[]).find(x=>x.asset_id===id); if(!a){return;}
 $('a-id').value=a.asset_id; $('a-desc').value=a.description||''; $('a-acq').value=a.acquisition_date||''; $('a-srv').value=a.placed_in_service||''; $('a-cost').value=a.cost||''; $('a-use').value=a.business_use_pct||'100'; $('a-reason').value=a.depreciable_reason||'';
}
function editLoan(id){
 const l=(state.loans||[]).find(x=>x.loan_id===id); if(!l){return;}
 $('l-id').value=l.loan_id; $('l-name').value=l.name||''; $('l-principal').value=l.principal||''; $('l-rate').value=l.annual_rate||''; $('l-periods').value=l.periods||'';
}
async function addAttachment(){
 try{
  const f=$('at-file').files[0]; if(!f){throw new Error('Choose a file first.');}
  const buf=await f.arrayBuffer(); let bin=''; const bytes=new Uint8Array(buf);
  for(let i=0;i<bytes.length;i++){bin+=String.fromCharCode(bytes[i]);}
  await api('POST','/api/attachments',{path:state.path,transaction_id:$('at-tx').value,file_name:f.name,data_b64:btoa(bin)});
  show('attachments');
 }catch(e){$('atmsg').textContent=e.message;}
}
async function deleteAttachment(id){
 try{await api('POST','/api/attachments/delete',{path:state.path,attachment_id:id});show('attachments');}catch(e){alert(e.message);}
}
async function saveSchedule(){
 try{
  await api('POST','/api/backup/schedule',{path:state.path,external_folder:$('b-folder').value,keep:Number($('b-keep').value),interval_days:Number($('b-days').value)});
  show('backups');
 }catch(e){$('bmsg').textContent=e.message;}
}
async function runBackup(force){
 try{
  const d=await api('POST','/api/backup/run',{path:state.path,force:force});
  $('bmsg').textContent=JSON.stringify(d);
 }catch(e){$('bmsg').textContent=e.message;}
}
async function askAi(){
 try{
  const d=await api('POST','/api/ai/ask',{path:state.path,question:$('ai-q').value});
  $('ai-out').textContent=JSON.stringify(d,null,2);
 }catch(e){$('ai-out').textContent=e.message;}
}
async function decideAi(id,approve){
 if(approve&&!confirm('Carry out this action?'))return;
 try{await api('POST','/api/ai/decide',{path:state.path,id:id,approve:approve});}catch(e){alert(e.message);}
 show('ai');
}
async function categorizeAi(){
 try{
  const lines=JSON.parse($('ai-lines').value||'[]');
  const d=await api('POST','/api/ai/categorize',{path:state.path,lines:lines});
  $('ai-proposal').textContent=JSON.stringify(d,null,2);
 }catch(e){$('ai-proposal').textContent=e.message;}
}
async function saveBenchmark(){
 try{
  await api('POST','/api/benchmarks',{path:state.path,metric:$('bm-metric').value,value:$('bm-value').value,unit:$('bm-unit').value,source:$('bm-source').value,as_of:$('bm-asof').value,limits:$('bm-limits').value});
  show('benchmarks');
 }catch(e){$('bmmsg').textContent=e.message;}
}
loadCompanies();
</script></body></html>"""


class AeraWebHandler(BaseHTTPRequestHandler):
    server: AeraWebServer
    timeout = 60

    def log_message(self, *args):
        return

    def _body(self):
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "request body must be sent as application/json")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "Content-Length is not a number") from None
        if length < 0:
            raise ApiError(400, "Content-Length must not be negative")
        if length > 2_000_000:
            raise ApiError(413, "request body is too large")
        if length == 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            raise ApiError(400, "request body is not valid JSON") from None

    def _token(self, params):
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return header[7:].strip()
        return (params.get("token") or [""])[0]

    def _session(self, params):
        token = self._token(params)
        with self.server.sessions_lock:
            session = self.server.sessions.get(token)
        if session is None:
            raise ApiError(401, "sign in first")
        # Read the user again so deactivation and role changes apply to sessions already open.
        users = security.list_users(CompanyStore(session["path"]))
        current = next((u for u in users if u["username"] == session["username"]), None)
        if current is None or not current.get("active", True):
            raise ApiError(401, "this account is no longer active; sign in again")
        return dict(session, role=current["role"])

    def _check_host(self):
        value = (self.headers.get("Host") or "").strip().lower()
        name = value[1:].partition("]")[0] if value.startswith("[") else value.partition(":")[0]
        if name in self.server.allowed_hosts:
            return
        try:
            ipaddress.ip_address(name)
        except ValueError:
            raise ApiError(403, "this host name is not allowed; start the server with --allow-host") from None

    def _local_client(self):
        address = ipaddress.ip_address(self.client_address[0].partition("%")[0])
        return (getattr(address, "ipv4_mapped", None) or address).is_loopback

    def _confine(self, value):
        """A client-supplied path, refused when it falls outside the company folder."""
        root = self.server.root
        if root is not None and not Path(value).resolve().is_relative_to(root):
            raise ApiError(403, "that path is outside the server's company folder")
        return value

    def _require(self, session, permission):
        try:
            security.require_permission(session["role"], permission)
        except security.AccessDenied as error:
            raise ApiError(403, str(error)) from None

    def _company_path(self, value):
        self._confine(str(value))
        try:
            return company_path(value)
        except ValueError as error:
            raise ApiError(400, str(error)) from None

    def _workspace_for(self, session, path_value):
        path = self._company_path(path_value)
        if Path(path) != Path(session["path"]):
            raise ApiError(403, "this session is signed in to another company")
        try:
            return _workspace(path, self.server.engine)
        except CompanyLocked as error:
            raise ApiError(423, str(error)) from None
        except (OSError, ValueError) as error:
            raise ApiError(400, str(error)) from None

    def _write_guard(self, workspace):
        if workspace.service is None:
            reason = self.server.engine_error or "no native GnuCash engine is configured (AERA_GNUCASH_PYTHON)"
            raise ApiError(503, f"Writing needs the native engine: {reason}")

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path
        params = parse_qs(parsed.query)
        try:
            self._check_host()
            if route == "/":
                return self._html(INDEX_HTML)
            if route == "/api/companies":
                return _json(self, 200, list_companies(self._confine(params.get("dir", ["."])[0])))
            if route.startswith("/api/"):
                return self._get_api(route, params)
            _json(self, 404, {"error": "not found"})
        except ApiError as error:
            _json(self, error.status, {"error": error.message})
        except Exception as error:
            _json(self, 400, {"error": str(error)})

    def _get_api(self, route, params):
        session = self._session(params)
        self._require(session, "view")
        path = params.get("path", [session["path"]])[0]
        ws = self._workspace_for(session, path)
        if route == "/api/me":
            return _json(self, 200, {"user": {"username": session["username"], "role": session["role"]},
                                     "permissions": sorted(security.permissions_for(session["role"])),
                                     "path": str(ws.path)})
        if route == "/api/company":
            snapshot = CompanyStore(ws.path).read()
            return _json(self, 200, {"metadata": snapshot.metadata, "generation": snapshot.generation,
                                     "closed_through": snapshot.closed_through.isoformat() if snapshot.closed_through else None})
        if route == "/api/dashboard":
            return _json(self, 200, read_dashboard(ws))
        if route == "/api/accounts":
            return _json(self, 200, read_accounts(ws))
        if route == "/api/postings":
            postings = read_postings(CompanyStore(ws.path))
            return _json(self, 200, {"postings": postings})
        if route == "/api/ai/proposals":
            self._require(session, "ai")
            from aera.ui import ai_actions
            return _json(self, 200, ai_actions.proposals(ws))
        if route in ("/api/screens", "/api/screen"):
            return self._screens(route, params, session)
        if route == "/api/assets":
            return _json(self, 200, [_asset_payload(a) for a in list_assets(ws)])
        if route == "/api/loans":
            return _json(self, 200, [_loan_payload(l) for l in list_loans(ws)])
        if route == "/api/reports":
            kind = params.get("kind", ["profit_and_loss"])[0]
            start = params.get("start", ["2026-01-01"])[0]
            end = params.get("end", ["2026-12-31"])[0]
            account = params.get("account", [None])[0]
            result = run_report(ws, kind, start, end, account=account)
            return _json(self, 200, {"kind": result.kind, "title": result.title, "state": result.state,
                                     "status": result.state, "reason": result.reason,
                                     "message": result.reason, "rows": result.rows})
        if route == "/api/taxora":
            year = int(params.get("year", ["2026"])[0])
            basis = params.get("basis", ["accrual"])[0]
            payload = services.build_taxora_export(
                ws, year, basis, period_start=params.get("start", [f"{year}-01-01"])[0],
                period_end=params.get("end", [f"{year}-12-31"])[0])
            return _json(self, 200, payload)
        if route == "/api/attachments":
            transaction_id = params.get("transaction_id", [None])[0]
            return _json(self, 200, services.list_attachments(ws, transaction_id))
        if route == "/api/attachments/content":
            import base64
            record, data = services.read_attachment(ws, params.get("attachment_id", [""])[0])
            return _json(self, 200, {"record": record, "data_b64": base64.b64encode(data).decode("ascii")})
        if route == "/api/parties":
            return _json(self, 200, services.list_parties(ws))
        if route == "/api/documents":
            kind = params.get("kind", [None])[0]
            return _json(self, 200, services.list_documents(ws, kind))
        if route == "/api/budgets":
            book = services.budget_book(ws)
            return _json(self, 200, [{"name": v.name, "version": v.version, "created_by": v.created_by,
                                      "reason": v.reason, "lines": len(v.lines)} for v in book.versions])
        if route == "/api/backup/schedule":
            self._require(session, "backup")
            return _json(self, 200, services.read_backup_schedule(ws))
        if route == "/api/backups":
            self._require(session, "backup")
            root = params.get("root", [""])[0] or services.read_backup_schedule(ws).get("external_folder", "")
            return _json(self, 200, services.list_backups(root) if root else [])
        if route == "/api/benchmarks":
            from aera.benchmark_store import list_benchmarks as _list
            return _json(self, 200, [{"metric": r.metric, "value": str(r.value), "unit": r.unit, "source": r.source,
                                      "as_of": r.as_of, "limits": r.limits} for r in _list(CompanyStore(ws.path))])
        if route == "/api/tasks":
            as_of = params.get("as_of", [date.today().isoformat()])[0]
            return _json(self, 200, services.read_tasks(ws, as_of))
        if route == "/api/reconciliation":
            return _json(self, 200, services.read_reconciliation(ws))
        if route == "/api/payroll/runs":
            return _json(self, 200, services.pay_runs_payload(ws))
        if route == "/api/payroll/roles":
            return _json(self, 200, services.payroll_role_rows(ws))
        if route == "/api/taxes/estimate":
            year = int(params.get("year", ["2026"])[0])
            wages = params.get("wages", [""])[0]
            return _json(self, 200, services.tax_estimate(year, wages))
        if route == "/api/banking":
            return _json(self, 200, services.banking_state(ws))
        if route == "/api/budgets/variance":
            name = params.get("name", [""])[0]
            version = params.get("version", [None])[0]
            if version is not None:
                version = int(version)
            return _json(self, 200, services.budget_variance_payload(ws, name, version))
        if route == "/api/backups/list":
            self._require(session, "backup")
            root = params.get("root", [""])[0]
            if not root:
                raise ApiError(400, "root folder is required")
            return _json(self, 200, services.list_backups(root))
        if route == "/api/register":
            account_id = params.get("account_id", [""])[0]
            if not account_id:
                raise ApiError(400, "account_id is required")
            return _json(self, 200, services.register_rows(ws, account_id,
                                                           date_from=params.get("start", [""])[0],
                                                           date_to=params.get("end", [""])[0],
                                                           text=params.get("text", [""])[0]))
        if route == "/api/parties/history":
            return _json(self, 200, services.party_history(ws, params.get("party_id", [""])[0]))
        if route == "/api/reports/accounts":
            return _json(self, 200, [{"account_id": a, "name": n} for a, n in services.report_accounts(ws)])
        if route == "/api/reports/export":
            kind = params.get("kind", ["profit_and_loss"])[0]
            start = params.get("start", ["2026-01-01"])[0]
            end = params.get("end", ["2026-12-31"])[0]
            account = params.get("account", [None])[0] or None
            fmt = params.get("format", ["csv"])[0]
            if fmt not in ("csv", "html", "xlsx", "pdf"):
                raise ApiError(400, "format must be csv, html, xlsx or pdf")
            return _json(self, 200, services.report_export(ws, kind, start, end, account=account, fmt=fmt))
        if route == "/api/users":
            self._require(session, "users")
            return _json(self, 200, security.list_users(CompanyStore(ws.path)))
        _json(self, 404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        route = parsed.path
        params = parse_qs(parsed.query)
        try:
            self._check_host()
            body = self._body()
            if route in ("/api/setup", "/api/companies/create", "/api/demo") and not self._local_client():
                raise ApiError(403, "this action is only available on the computer running the server")
            if route == "/api/login":
                return self._login(body)
            if route == "/api/setup":
                return self._setup(body)
            if route == "/api/companies/create":
                return self._create_company(body)
            if route == "/api/demo":
                return self._create_demo(body)
            if route == "/api/logout":
                token = self._token(params)
                with self.server.sessions_lock:
                    self.server.sessions.pop(token, None)
                return _json(self, 200, {"ok": True})
            session = self._session(params)
            return self._post_api(route, session, body)
        except ApiError as error:
            _json(self, error.status, {"error": error.message})
        except (ValueError, PermissionError, OSError) as error:
            _json(self, 400, {"error": str(error)})
        except Exception as error:
            _json(self, 400, {"error": str(error)})

    def _unlock_if_needed(self, path, body):
        if encryption.is_encrypted(path) and encryption.key_for(path) is None:
            company_password = body.get("company_password") or body.get("password") or ""
            try:
                encryption.unlock_company(path, company_password)
            except encryption.EncryptionError as error:
                raise ApiError(401, str(error)) from None

    def _attempt_key(self, path, body):
        name = str(body.get("username", "")).strip().lower()
        return self.client_address[0], str(Path(path).resolve()), name

    def _check_lockout(self, key):
        """Count this attempt. Refuses once the limit of failures inside the window is reached."""
        with self.server.sessions_lock:
            count, last = self.server.failures.get(key, (0, 0.0))
            now = time.monotonic()
            if now - last > LOCKOUT_SECONDS:
                count = 0
            if count >= LOCKOUT_ATTEMPTS:
                raise ApiError(429, "too many wrong passwords; wait 15 minutes and try again")
            self.server.failures[key] = (count + 1, now)

    def _login(self, body):
        path = self._company_path(body.get("path", ""))
        if not Path(path).is_file():
            raise ApiError(404, "company file not found")
        attempt = self._attempt_key(path, body)
        self._check_lockout(attempt)
        self._unlock_if_needed(path, body)
        store = CompanyStore(path)
        if security.user_count(store) == 0:
            raise ApiError(409, "No users exist for this company. Create the first admin first.")
        try:
            user = security.authenticate(store, body.get("username", ""), body.get("password", ""))
        except security.SecurityError as error:
            raise ApiError(401, str(error)) from None
        with self.server.sessions_lock:
            self.server.failures.pop(attempt, None)
        token = secrets.token_urlsafe(32)
        with self.server.sessions_lock:
            self.server.sessions[token] = {"path": str(Path(path)), "username": user["username"], "role": user["role"]}
        return _json(self, 200, {"token": token, "path": str(Path(path)), "user": user,
                                 "permissions": sorted(security.permissions_for(user["role"]))})

    def _setup(self, body):
        path = self._company_path(body.get("path", ""))
        if not Path(path).is_file():
            raise ApiError(404, "company file not found")
        self._unlock_if_needed(path, body)
        store = CompanyStore(path)
        if security.user_count(store) != 0:
            raise ApiError(409, "This company already has users. Sign in instead.")
        try:
            user = security.create_user(store, body.get("username", ""), body.get("password", ""), role="admin")
        except security.SecurityError as error:
            raise ApiError(400, str(error)) from None
        return _json(self, 201, {"user": user})

    def _create_company(self, body):
        if self.server.engine is None:
            reason = self.server.engine_error or "no native GnuCash engine is configured"
            raise ApiError(503, f"Creating a company needs the native engine: {reason}")
        name = str(body.get("name", "")).strip()
        folder = str(body.get("dir", ".")).strip() or "."
        if not name or "/" in name or "\\" in name or name.startswith(".") or ".." in name:
            raise ApiError(400, "company name must be a plain name without path characters")
        target = Path(self._confine(folder)) / (name + ".aera")
        if target.exists():
            raise ApiError(400, f"{target.name} already exists; choose a new name.")
        path = services.create_company_file(self.server.engine, target, name, password=body.get("password") or None)
        return _json(self, 201, {"path": path})

    def _create_demo(self, body):
        folder = str(body.get("dir", ".runtime/web-demo")).strip() or ".runtime/web-demo"
        workspace = services.load_demo(self._confine(folder))
        return _json(self, 201, {"path": str(workspace.path)})

    def _screens(self, route, params, session):
        if route == "/api/screens":
            return _json(self, 200, web_screens.listing(session["role"]))
        ws = self._workspace_for(session, params.get("path", [session["path"]])[0])
        try:
            return _json(self, 200, web_screens.describe(ws, params.get("key", [""])[0], session["role"]))
        except KeyError:
            raise ApiError(404, "there is no such screen") from None
        except security.AccessDenied as error:
            raise ApiError(403, str(error)) from None

    def _screen_action(self, session, ws, body):
        try:
            return _json(self, 200, web_screens.act(
                ws, body.get("key", ""), body.get("action", ""), body.get("values"), body.get("tables"),
                session["role"], session["username"], self._write_guard))
        except KeyError:
            raise ApiError(404, "there is no such screen") from None
        except security.AccessDenied as error:
            raise ApiError(403, str(error)) from None

    def _post_api(self, route, session, body):
        path = body.get("path", session["path"])
        ws = self._workspace_for(session, path)
        if route == "/api/screen":
            return self._screen_action(session, ws, body)
        if route == "/api/postings":
            self._require(session, "post")
            self._write_guard(ws)
            command = PostingCommand(
                body.get("command_id") or str(__import__("uuid").uuid4()),
                CompanyStore(ws.path).read().metadata["company_id"],
                body.get("posted_on", ""), body.get("currency", "USD"), body.get("description", ""),
                tuple(SplitInput(item["account_id"], item["value"], item.get("memo", "")) for item in body.get("splits", [])))
            receipt = post_and_record(ws.service, ws.path, command, actor=session["username"])
            return _json(self, 201, {"receipt": receipt.__dict__ if hasattr(receipt, "__dict__") else receipt})
        if route == "/api/postings/edit" and body.get("splits") is None:
            self._require(session, "edit")
            self._write_guard(ws)
            services.edit_posting_fields(ws, body.get("command_id", ""), body.get("description", ""),
                                         body.get("posted_on", ""), body.get("reason", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/postings/edit":
            self._require(session, "edit")
            self._write_guard(ws)
            splits = tuple(SplitInput(item["account_id"], item["value"], item.get("memo", ""))
                           for item in body.get("splits", []))
            receipt = ws.service.edit_transaction(
                ws.path, command_id=body.get("command_id") or str(__import__("uuid").uuid4()),
                transaction_id=body.get("transaction_id", ""), description=body.get("description", ""),
                posted_on=body.get("posted_on", ""), splits=splits, reason=body.get("reason", ""),
                expected_generation=CompanyStore(ws.path).read().generation, actor=session["username"],
                approved=True, override_reconciled=bool(body.get("override_reconciled", False)),
                override_linked_documents=bool(body.get("override_linked_documents", False)))
            return _json(self, 200, {"ok": True, "receipt": receipt.__dict__})
        if route == "/api/postings/delete":
            self._require(session, "delete")
            self._write_guard(ws)
            ws.service.delete_transaction(
                ws.path, command_id=body.get("command_id") or str(__import__("uuid").uuid4()),
                transaction_id=body.get("transaction_id", ""), reason=body.get("reason", ""),
                expected_generation=CompanyStore(ws.path).read().generation, actor=session["username"],
                approved=True, override_reconciled=bool(body.get("override_reconciled", False)),
                override_linked_documents=bool(body.get("override_linked_documents", False)))
            return _json(self, 200, {"ok": True})
        if route == "/api/accounts/import":
            self._require(session, "accounts")
            self._write_guard(ws)
            rows = services.import_chart_csv(ws, body.get("csv_text", ""))
            return _json(self, 200, {"imported": len(rows)})
        if route == "/api/accounts":
            self._require(session, "accounts")
            self._write_guard(ws)
            action = body.get("action", "create")
            if action == "create":
                result = services.change_account(
                    ws, "create", name=body.get("name", ""), account_type=body.get("account_type", ""),
                    parent_id=body.get("parent_id", ""), code=body.get("code", ""),
                    description=body.get("description", ""), placeholder=bool(body.get("placeholder", False)))
            elif action == "edit":
                changes = {k: body[k] for k in ("name", "code", "description", "account_type", "parent_id", "placeholder")
                           if k in body}
                result = services.change_account(ws, "edit", account_id=body.get("account_id", ""), **changes)
            elif action == "delete":
                result = services.delete_account(ws, body.get("account_id", ""))
            else:
                raise ApiError(400, "action must be create, edit or delete")
            return _json(self, 200, {"account_id": getattr(result, "native_transaction_id", None) or result})
        if route == "/api/assets":
            self._require(session, "records")
            asset = _asset_from_body(body)
            services.save_asset(ws, asset)
            return _json(self, 201, _asset_payload(asset))
        if route == "/api/assets/delete":
            self._require(session, "records")
            services.delete_asset(ws, body.get("asset_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/loans":
            self._require(session, "records")
            loan = _loan_from_body(body)
            services.save_loan(ws, loan)
            return _json(self, 201, _loan_payload(loan))
        if route == "/api/loans/delete":
            self._require(session, "records")
            services.delete_loan(ws, body.get("loan_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/tax-mapping":
            self._require(session, "records")
            mapping = services.save_tax_mapping(ws, body.get("mapping", {}))
            return _json(self, 200, mapping)
        if route == "/api/parties":
            self._require(session, "records")
            party = services.save_party(ws, body, body.get("party_id"))
            return _json(self, 201, party)
        if route == "/api/documents":
            self._require(session, "records")
            doc = services.create_document(ws, body.get("kind", "AR"), body.get("party_id", ""),
                                           body.get("amount", ""), body.get("posted_on", ""))
            return _json(self, 201, {"id": doc})
        if route == "/api/documents/payment":
            self._require(session, "records")
            payment = services.record_payment(ws, body.get("doc_id", ""), body.get("amount", ""),
                                              body.get("posted_on", ""))
            return _json(self, 201, {"payment_id": payment})
        if route == "/api/documents/deposit":
            self._require(session, "records")
            deposit = services.record_deposit(ws, body.get("party_id", ""), body.get("gross", ""),
                                              body.get("merchant_fee", "0"), body.get("posted_on", ""))
            return _json(self, 201, deposit)
        if route == "/api/documents/post":
            self._require(session, "post")
            self._write_guard(ws)
            action = body.get("action", "document")
            if action == "payment":
                result = services.post_payment(ws, body.get("doc_id", ""), body.get("payment_id", ""))
            elif action == "deposit":
                result = services.post_deposit(ws, body.get("deposit_id", ""))
            else:
                result = services.post_document(ws, body.get("doc_id", ""))
            return _json(self, 200, {"ok": True, "native_transaction_id": getattr(result, "native_transaction_id", None)})
        if route == "/api/documents/deposit-correction/preview":
            self._require(session, "records")
            plan = services.preview_deposit_correction(ws, body.get("deposit_id", ""))
            return _json(self, 200, plan)
        if route == "/api/documents/deposit-correction":
            self._require(session, "post")
            self._write_guard(ws)
            saved = services.correct_deposit(ws, body.get("deposit_id", ""),
                                             body.get("command_id") or str(__import__("uuid").uuid4()),
                                             body.get("reason", ""))
            return _json(self, 200, saved)
        if route == "/api/banking/sync":
            self._require(session, "records")
            import os as _os
            access_url = body.get("access_url") or _os.environ.get("AERA_SIMPLEFIN_ACCESS_URL", "")
            since = body.get("since") or (date.today().replace(month=1, day=1)).isoformat()
            counts = services.bank_sync_simplefin(ws, access_url, body.get("bank_account_id", ""), since,
                                                  granted_by=session["username"])
            return _json(self, 200, counts)
        if route == "/api/backup/restore":
            self._require(session, "backup")
            folder = body.get("folder", "")
            destination = str(body.get("destination", "")).strip()
            if not destination.lower().endswith(".aera"):
                raise ApiError(400, "destination must be a new .aera file path")
            result = services.restore_backup_to(folder, destination)
            return _json(self, 201, result)
        if route == "/api/budgets":
            self._require(session, "records")
            rows = [(r.get("account", ""), r.get("period", ""), str(r.get("amount", "")))
                    for r in body.get("rows", [])]
            saved = services.save_budget_rows(ws, body.get("name", ""), rows, body.get("reason", ""))
            return _json(self, 201, {"name": saved.name, "version": saved.version, "lines": len(saved.lines)})
        if route == "/api/attachments":
            self._require(session, "records")
            import base64
            try:
                data = base64.b64decode(str(body.get("data_b64", "")).encode("ascii"), validate=True)
            except ValueError:
                raise ApiError(400, "data_b64 is not valid base64") from None
            record = services.add_attachment(ws, body.get("transaction_id", ""), body.get("file_name", ""),
                                             data, added_by=session["username"])
            return _json(self, 201, record)
        if route == "/api/attachments/delete":
            self._require(session, "records")
            services.delete_attachment(ws, body.get("attachment_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/backup/schedule":
            self._require(session, "backup")
            record = services.save_backup_schedule(ws, body.get("external_folder", ""),
                                                   keep=body.get("keep", 30), interval_days=body.get("interval_days", 7))
            return _json(self, 200, record)
        if route == "/api/backup/run":
            self._require(session, "backup")
            result = services.run_backup_schedule(ws, force=bool(body.get("force", False)))
            return _json(self, 200, result)
        if route == "/api/ai/categorize":
            self._require(session, "ai")
            proposal = services.ai_categorize(ws, body.get("lines", []), use_llm=bool(body.get("use_llm", False)))
            return _json(self, 200, proposal)
        if route == "/api/ai/decide":
            self._require(session, "ai")
            self._require(session, "records")
            from aera.ui import ai_actions
            if body.get("approve") is not True:
                return _json(self, 200, ai_actions.reject(ws, body.get("id", "")))
            row = next((r for r in ai_actions.proposals(ws) if r["id"] == body.get("id")), {})
            if row.get("action") == "record_transaction":
                self._require(session, "post")
                self._write_guard(ws)
            return _json(self, 200, ai_actions.approve(ws, body.get("id", "")))
        if route == "/api/ai/ask":
            self._require(session, "ai")
            answer = services.ai_ask(ws, body.get("question", ""), use_llm=bool(body.get("use_llm", False)))
            return _json(self, 200, answer)
        if route == "/api/benchmarks":
            self._require(session, "records")
            from decimal import Decimal
            from aera.benchmark_store import save_benchmark
            from aera.benchmarks import BenchmarkRecord
            record = BenchmarkRecord(str(body.get("metric", "")), Decimal(str(body.get("value", ""))),
                                     str(body.get("unit", "")), str(body.get("source", "")),
                                     str(body.get("as_of", "")), str(body.get("limits", "")))
            save_benchmark(CompanyStore(ws.path), record)
            return _json(self, 201, {"ok": True})
        if route == "/api/benchmarks/delete":
            self._require(session, "records")
            services.delete_benchmark(ws, body.get("metric", ""), body.get("as_of", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/taxora/import":
            self._require(session, "post")
            self._write_guard(ws)
            results = services.import_taxora_adjustments(ws, body.get("proposals", []), actor=session["username"],
                                                        approved=bool(body.get("approved", False)))
            return _json(self, 200, {"results": results})
        if route == "/api/company/password":
            self._require(session, "users")
            services.change_company_password(ws, body.get("new_password", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/payroll/approve":
            self._require(session, "payroll")
            run = services.approve_pay_run(ws, body.get("run_id", ""), session["username"])
            return _json(self, 200, {"run_id": run.run_id, "status": run.status, "approver": run.approver})
        if route == "/api/payroll/post":
            self._require(session, "payroll")
            self._require(session, "post")
            self._write_guard(ws)
            run = services.post_pay_run_to_ledger(ws, body.get("run_id", ""), session["username"])
            return _json(self, 200, {"run_id": run.run_id, "journal_status": run.journal_status,
                                     "native_transaction_id": run.native_transaction_id})
        if route == "/api/payroll/accounts":
            self._require(session, "payroll")
            action = body.get("action", "set")
            if action == "set":
                services.set_payroll_account(ws, body.get("key", ""), body.get("account_id", ""), body.get("reason", ""))
            elif action == "clear":
                services.clear_payroll_account(ws, body.get("key", ""), body.get("reason", ""))
            elif action == "create":
                self._write_guard(ws)
                created = services.create_payroll_accounts(ws, actor=session["username"])
                return _json(self, 201, {"created": [list(pair) for pair in created]})
            else:
                raise ApiError(400, "action must be set, clear or create")
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/import":
            self._require(session, "records")
            import base64
            try:
                data = base64.b64decode(str(body.get("data_b64", "")).encode("ascii"), validate=True)
            except ValueError:
                raise ApiError(400, "data_b64 is not valid base64") from None
            counts = services.import_bank_file(ws, data, body.get("filename", ""),
                                               bank_account_id=body.get("bank_account_id", ""),
                                               fmt=body.get("fmt") or None, granted_by=session["username"],
                                               mapping=body.get("mapping") or None)
            return _json(self, 200, counts)
        if route == "/api/banking/categorise":
            self._require(session, "records")
            services.bank_categorise(ws, body.get("provider_id", ""), body.get("account_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/match":
            self._require(session, "records")
            services.bank_match(ws, body.get("provider_id", ""), body.get("command_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/post":
            self._require(session, "post")
            self._write_guard(ws)
            receipt = services.bank_post(ws, body.get("provider_id", ""), actor=session["username"])
            return _json(self, 200, {"ok": True, "receipt": getattr(receipt, "native_transaction_id", None) or str(receipt)})
        if route == "/api/banking/reconcile-preview":
            self._require(session, "reconcile")
            import uuid as _uuid
            payload, preview = services.bank_reconcile_preview(ws, body.get("statement_date", ""),
                                                               body.get("beginning", ""), body.get("ending", ""))
            token = str(_uuid.uuid4())
            self.server.bank_previews[token] = {"session": session["username"], "path": str(ws.path),
                                                "preview": preview}
            return _json(self, 200, dict(payload, token=token))
        if route == "/api/banking/reconcile":
            self._require(session, "reconcile")
            self._write_guard(ws)
            token = body.get("token", "")
            saved = self.server.bank_previews.pop(token, None)
            if saved is None or saved["session"] != session["username"] or saved["path"] != str(ws.path):
                raise ApiError(400, "The reconciliation preview is missing or out of date. Preview again.")
            preview = saved["preview"]
            try:
                result = services.bank_reconcile(ws, preview.statement_date, str(preview.beginning),
                                                 str(preview.ending), confirmed=preview, actor=session["username"])
            except Exception:
                self.server.bank_previews[token] = saved
                raise
            return _json(self, 200, result)
        if route == "/api/backup/create":
            self._require(session, "backup")
            root = body.get("root", "")
            if not root:
                raise ApiError(400, "root folder is required")
            return _json(self, 201, services.create_backup(ws, root))
        if route == "/api/users":
            self._require(session, "users")
            try:
                user = security.create_user(CompanyStore(ws.path), body.get("username", ""),
                                            body.get("password", ""), role=body.get("role", "user"),
                                            display_name=body.get("display_name", ""))
            except security.SecurityError as error:
                raise ApiError(400, str(error)) from None
            return _json(self, 201, user)
        if route == "/api/users/role":
            self._require(session, "users")
            try:
                user = security.set_role(CompanyStore(ws.path), body.get("username", ""), body.get("role", ""))
            except security.SecurityError as error:
                raise ApiError(400, str(error)) from None
            return _json(self, 200, {"username": user["username"], "role": user["role"]})
        if route == "/api/users/active":
            self._require(session, "users")
            try:
                user = security.set_active(CompanyStore(ws.path), body.get("username", ""), body.get("active"))
            except security.SecurityError as error:
                raise ApiError(400, str(error)) from None
            return _json(self, 200, {"username": user["username"], "active": user["active"]})
        _json(self, 404, {"error": "not found"})

    def _html(self, text):
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _asset_from_body(body):
    from decimal import Decimal
    from aera.assets import Asset
    return Asset(
        asset_id=str(body.get("asset_id", "")).strip(), description=str(body.get("description", "")).strip(),
        acquisition_date=str(body.get("acquisition_date", "")).strip(),
        placed_in_service=str(body.get("placed_in_service", body.get("acquisition_date", ""))).strip(),
        cost=Decimal(str(body.get("cost", ""))), depreciable=bool(body.get("depreciable", True)),
        depreciable_reason=str(body.get("depreciable_reason", "")),
        business_use_pct=Decimal(str(body.get("business_use_pct", "100"))))


def _loan_from_body(body):
    from decimal import Decimal
    from aera.loans import LoanRecord
    return LoanRecord(str(body.get("loan_id", "")).strip(), str(body.get("name", "")).strip(),
                      Decimal(str(body.get("principal", ""))), Decimal(str(body.get("annual_rate", ""))),
                      int(body.get("periods", 0)))


def check_transport(host, certfile, allow_plain_http):
    """Refuse to send passwords over a network unencrypted unless the operator asks for it."""
    if certfile or allow_plain_http or host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise SystemExit("Listening beyond this computer needs TLS: give --cert and --key, "
                     "or --allow-plain-http to send passwords unencrypted.")


def make_server(host="127.0.0.1", port=8000, *, engine=None, engine_error="", root=None, allowed_hosts=(),
                certfile=None, keyfile=None):
    server = AeraWebServer((host, port), AeraWebHandler, engine=engine, engine_error=engine_error,
                           root=root, allowed_hosts=allowed_hosts)
    if certfile:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile, keyfile)
        # The handshake happens on the request thread, so a stalled client cannot block accepting.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server


def serve(host: str = "127.0.0.1", port: int = 8000, root=".", allowed_hosts=(), certfile=None,
          keyfile=None) -> None:
    engine, engine_error = None, ""
    try:
        engine = services.engine_from_environment(Path.cwd() / ".runtime" / "web-stage")
    except Exception as error:  # no engine: reads work, writes refuse with the reason
        engine_error = str(error)
    if engine is None and not engine_error:
        engine_error = "no native GnuCash engine is configured (AERA_GNUCASH_PYTHON or bundled engine)"
    httpd = make_server(host, port, engine=engine, engine_error=engine_error, root=root,
                        allowed_hosts=allowed_hosts, certfile=certfile, keyfile=keyfile)
    print(f"Aera web listening on {'https' if certfile else 'http'}://{host}:{port}")
    httpd.serve_forever()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Aera web client")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--dir", default=".", help="folder holding the company files (default: current)")
    parser.add_argument("--allow-host", action="append", default=[], help="extra host name clients may use")
    parser.add_argument("--cert", help="TLS certificate file (PEM)")
    parser.add_argument("--key", help="TLS private key file (PEM)")
    parser.add_argument("--allow-plain-http", action="store_true",
                        help="serve other computers without TLS (passwords travel unencrypted)")
    args = parser.parse_args(argv)
    check_transport(args.host, args.cert, args.allow_plain_http)
    serve(args.host, args.port, args.dir, tuple(args.allow_host), args.cert, args.key)


if __name__ == "__main__":
    main()
