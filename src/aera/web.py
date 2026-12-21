"""Web client for Aera (standard library only).

Serves a single-page UI and a JSON API over the same `.aera` company files the desktop app uses.
Reading needs a signed-in user. Writing needs the matching role permission (aera.security) and the
native GnuCash engine; without an engine the write endpoints refuse and change nothing.

Run:  python -m aera.web --port 8000 [--dir <company folder>]
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import threading
from urllib.parse import urlparse, parse_qs

from aera import encryption, security
from aera.company import CompanyService, list_companies, company_path
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyLocked, CompanyStore
from aera.ui import services
from aera.ui.services import Workspace, read_dashboard, read_accounts, run_report, list_assets, list_loans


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

    def __init__(self, address, handler, *, engine=None, engine_error=""):
        super().__init__(address, handler)
        self.engine = engine
        self.engine_error = engine_error
        self.sessions = {}
        self.sessions_lock = threading.Lock()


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
@media (prefers-color-scheme:dark){:root{--bg:#0B1220;--surface:#121C2E;--alt:#18263D;--text:#E8EEF7;--muted:#AAB8CC;--border:#34445E;--primary:#8CB4FF;--on:#101828;--danger:#FFAAA0}}
*{box-sizing:border-box}body{font-family:"Segoe UI",Arial,sans-serif;font-size:16px;margin:0;color:var(--text);background:var(--bg)}
header{padding:12px 16px;background:var(--surface);border-bottom:1px solid var(--border);display:flex;gap:12px;align-items:center;flex-wrap:wrap}
h1{font-size:20px;margin:0}nav{display:flex;gap:4px;flex-wrap:wrap;padding:8px 16px;background:var(--surface);border-bottom:1px solid var(--border)}
button{padding:8px 12px;min-height:44px;border:1px solid var(--border);border-radius:4px;background:var(--surface);color:var(--text);cursor:pointer}
button.primary{background:var(--primary);color:var(--on);border-color:var(--primary)}nav button{border-color:transparent;background:transparent}nav button.active{border-bottom:2px solid var(--primary);font-weight:600}
main{padding:16px;max-width:1200px;margin:0 auto}.panel{background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:16px;margin-bottom:12px}
input,select{padding:8px;min-height:44px;border:1px solid var(--border);border-radius:4px;background:var(--surface);color:var(--text);width:100%}
label{display:block;font-size:14px;color:var(--muted);margin-top:8px}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:end}.row>div{flex:1 1 160px}
table{border-collapse:collapse;width:100%;margin-top:8px;font-size:14px;font-variant-numeric:tabular-nums}th,td{border-bottom:1px solid var(--border);padding:6px 8px;text-align:left}
.note{color:var(--muted);font-size:14px}.error{color:var(--danger)}pre{white-space:pre-wrap;overflow-wrap:anywhere}
.hidden{display:none}
</style></head><body>
<header><h1>Aera Web</h1><div id="who" class="note"></div></header>
<div id="login" class="panel" style="max-width:420px;margin:24px auto">
 <h2>Sign in</h2>
 <p class="note">Company folder: <input id="dir" value="."></p>
 <p><button onclick="loadCompanies()">Load companies</button></p>
 <label>Company</label><select id="company"></select>
 <label>Username</label><input id="username" autocomplete="username">
 <label>Password</label><input id="password" type="password" autocomplete="current-password">
 <p><button class="primary" onclick="login()">Sign in</button> <button onclick="setup()">Create first admin</button></p>
 <p id="loginmsg" class="error"></p>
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
  renderNav();show('dashboard');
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
const PANELS=[['dashboard','Dashboard'],['accounts','Accounts'],['journal','Journal'],['reports','Reports'],['assets','Assets'],['loans','Loans'],['taxora','Taxora'],['users','Users']];
function renderNav(){
 const nav=$('nav');nav.innerHTML='';
 for(const [key,label] of PANELS){const b=document.createElement('button');b.textContent=label;b.onclick=()=>show(key);b.id='nav-'+key;nav.appendChild(b);}
}
async function show(panel){
 state.panel=panel;
 for(const [key] of PANELS){const b=$('nav-'+key);if(b)b.className=key===panel?'active':'';}
 const p=encodeURIComponent(state.path);
 const main=$('main');
 main.innerHTML='<div class="panel">Loading...</div>';
 try{
  if(panel==='dashboard'){
   const d=await api('GET','/api/dashboard?path='+p);
   main.innerHTML='<div class="panel"><h2>Dashboard</h2><pre>'+esc(JSON.stringify(d,null,2))+'</pre></div>';
  }else if(panel==='accounts'){
   const [a,c]=await Promise.all([api('GET','/api/accounts?path='+p),api('GET','/api/company?path='+p)]);
   let html='<div class="panel"><h2>Chart of accounts</h2><table><tr><th>Id</th><th>Name</th><th>Type</th></tr>';
   for(const [id,name] of Object.entries(a.names||{})){html+='<tr><td>'+esc(id)+'</td><td>'+esc(name)+'</td><td>'+esc((a.types||{})[id]||'')+'</td></tr>';}
   html+='</table><p class="note">Revision '+esc(c.generation)+'</p></div>';
   main.innerHTML=html;
  }else if(panel==='journal'){
   const accts=await api('GET','/api/accounts?path='+p);
   const postings=await api('GET','/api/postings?path='+p);
   let opts='';for(const [id,name] of Object.entries(accts.names||{})){opts+='<option value="'+esc(id)+'">'+esc(name)+'</option>';}
   let rows='';for(const x of (postings.postings||[])){rows+='<tr><td>'+esc(x.posted_on)+'</td><td>'+esc(x.description)+'</td><td>'+esc(JSON.stringify(x.splits))+'</td><td>'+esc(x.native_transaction_id||'')+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>New journal entry</h2>'+
    '<div class="row"><div><label>Date</label><input id="j-date" type="date"></div><div><label>Description</label><input id="j-desc"></div></div>'+
    '<div class="row"><div><label>Debit account</label><select id="j-debit">'+opts+'</select></div><div><label>Debit amount</label><input id="j-damount" inputmode="decimal" placeholder="125.25"></div>'+
    '<div><label>Credit account</label><select id="j-credit">'+opts+'</select></div><div><label>Credit amount</label><input id="j-camount" inputmode="decimal" placeholder="125.25"></div></div>'+
    '<p><button class="primary" onclick="postJournal()">Post entry</button></p><p id="jmsg" class="error"></p></div>'+
    '<div class="panel"><h2>Saved postings</h2><table><tr><th>Date</th><th>Description</th><th>Splits</th><th>Native transaction</th></tr>'+rows+'</table></div>';
  }else if(panel==='reports'){
   main.innerHTML='<div class="panel"><h2>Reports</h2><div class="row"><div><label>Report</label><select id="r-kind"><option value="profit_and_loss">Profit and loss</option><option value="balance_sheet">Balance sheet</option><option value="trial_balance">Trial balance</option><option value="general_ledger">General ledger</option><option value="cash_flow">Cash flow</option></select></div><div><label>Start</label><input id="r-start" type="date" value="2026-01-01"></div><div><label>End</label><input id="r-end" type="date" value="2026-12-31"></div></div><p><button class="primary" onclick="runReport()">Run report</button></p><pre id="r-out"></pre></div>';
  }else if(panel==='assets'){
   const d=await api('GET','/api/assets?path='+p);
   let rows='';for(const a of d){rows+='<tr><td>'+esc(a.asset_id)+'</td><td>'+esc(a.description)+'</td><td>'+esc(a.acquisition_date)+'</td><td>'+esc(a.cost)+'</td><td><button onclick="deleteAsset(\\''+esc(a.asset_id)+'\\')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Fixed assets</h2><table><tr><th>Id</th><th>Description</th><th>Acquired</th><th>Cost</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add asset</h2><div class="row"><div><label>Asset id</label><input id="a-id"></div><div><label>Description</label><input id="a-desc"></div><div><label>Acquired (YYYY-MM-DD)</label><input id="a-acq"></div><div><label>In service</label><input id="a-srv"></div></div>'+
    '<div class="row"><div><label>Cost</label><input id="a-cost" inputmode="decimal"></div><div><label>Business use %</label><input id="a-use" value="100" inputmode="decimal"></div><div><label>Depreciable reason</label><input id="a-reason" placeholder="Equipment over one year"></div></div>'+
    '<p><button class="primary" onclick="saveAsset()">Save asset</button></p><p id="amsg" class="error"></p></div>';
  }else if(panel==='loans'){
   const d=await api('GET','/api/loans?path='+p);
   let rows='';for(const l of d){rows+='<tr><td>'+esc(l.loan_id)+'</td><td>'+esc(l.name)+'</td><td>'+esc(l.principal)+'</td><td>'+esc(l.annual_rate)+'</td><td>'+esc(l.periods)+'</td><td><button onclick="deleteLoan(\\''+esc(l.loan_id)+'\\')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Loans</h2><table><tr><th>Id</th><th>Name</th><th>Principal</th><th>Annual rate</th><th>Periods</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add loan</h2><div class="row"><div><label>Loan id</label><input id="l-id"></div><div><label>Name</label><input id="l-name"></div><div><label>Principal</label><input id="l-principal" inputmode="decimal"></div><div><label>Annual rate (0.05 = 5%)</label><input id="l-rate" inputmode="decimal"></div><div><label>Periods</label><input id="l-periods" inputmode="numeric"></div></div>'+
    '<p><button class="primary" onclick="saveLoan()">Save loan</button></p><p id="lmsg" class="error"></p></div>';
  }else if(panel==='taxora'){
   const d=await api('GET','/api/taxora?path='+p);
   main.innerHTML='<div class="panel"><h2>Taxora export</h2><p class="note">Trial balance, profit and loss, balance sheet, assets and depreciation schedule.</p><pre>'+esc(JSON.stringify(d,null,2))+'</pre></div>';
  }else if(panel==='users'){
   const d=await api('GET','/api/users?path='+p);
   let rows='';for(const u of d){rows+='<tr><td>'+esc(u.username)+'</td><td>'+esc(u.role)+'</td><td>'+esc(u.active?'yes':'no')+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Users</h2><table><tr><th>Username</th><th>Role</th><th>Active</th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add user</h2><div class="row"><div><label>Username</label><input id="u-name"></div><div><label>Password (8+ characters)</label><input id="u-pass" type="password"></div><div><label>Role</label><select id="u-role"><option value="user">user</option><option value="manager">manager</option><option value="admin">admin</option></select></div></div><p><button class="primary" onclick="addUser()">Add user</button></p><p id="umsg" class="error"></p></div>';
  }
 }catch(e){main.innerHTML='<div class="panel"><p class="error">'+esc(e.message)+'</p></div>';}
}
async function postJournal(){
 try{
  const dateVal=$('j-date').value, desc=$('j-desc').value, debit=$('j-debit').value, credit=$('j-credit').value;
  const damt=$('j-damount').value, camt=$('j-camount').value;
  await api('POST','/api/postings',{path:state.path,posted_on:dateVal,description:desc,splits:[{account_id:debit,value:damt},{account_id:credit,value:'-'+camt}]});
  show('journal');
 }catch(e){$('jmsg').textContent=e.message;}
}
async function runReport(){
 try{
  const d=await api('GET','/api/reports?path='+encodeURIComponent(state.path)+'&kind='+$('r-kind').value+'&start='+$('r-start').value+'&end='+$('r-end').value);
  $('r-out').textContent=JSON.stringify(d,null,2);
 }catch(e){$('r-out').textContent=e.message;}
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
loadCompanies();
</script></body></html>"""


class AeraWebHandler(BaseHTTPRequestHandler):
    server: AeraWebServer

    def log_message(self, *args):
        return

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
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
        return session

    def _require(self, session, permission):
        try:
            security.require_permission(session["role"], permission)
        except security.AccessDenied as error:
            raise ApiError(403, str(error)) from None

    def _company_path(self, value):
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
            if route == "/":
                return self._html(INDEX_HTML)
            if route == "/api/companies":
                return _json(self, 200, list_companies(params.get("dir", ["."])[0]))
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
            return _json(self, 200, {"kind": result.kind, "title": result.title, "status": result.status,
                                     "message": result.message, "rows": result.rows})
        if route == "/api/taxora":
            year = int(params.get("year", ["2026"])[0])
            basis = params.get("basis", ["accrual"])[0]
            payload = services.build_taxora_export(
                ws, year, basis, period_start=params.get("start", [f"{year}-01-01"])[0],
                period_end=params.get("end", [f"{year}-12-31"])[0])
            return _json(self, 200, payload)
        if route == "/api/users":
            self._require(session, "users")
            return _json(self, 200, security.list_users(CompanyStore(ws.path)))
        _json(self, 404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        route = parsed.path
        params = parse_qs(parsed.query)
        try:
            body = self._body()
            if route == "/api/login":
                return self._login(body)
            if route == "/api/setup":
                return self._setup(body)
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

    def _login(self, body):
        path = self._company_path(body.get("path", ""))
        if not Path(path).is_file():
            raise ApiError(404, "company file not found")
        self._unlock_if_needed(path, body)
        store = CompanyStore(path)
        if security.user_count(store) == 0:
            raise ApiError(409, "No users exist for this company. Create the first admin first.")
        try:
            user = security.authenticate(store, body.get("username", ""), body.get("password", ""))
        except security.SecurityError as error:
            raise ApiError(401, str(error)) from None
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

    def _post_api(self, route, session, body):
        path = body.get("path", session["path"])
        ws = self._workspace_for(session, path)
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


def make_server(host="127.0.0.1", port=8000, *, engine=None, engine_error=""):
    return AeraWebServer((host, port), AeraWebHandler, engine=engine, engine_error=engine_error)


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    engine, engine_error = None, ""
    try:
        engine = services.engine_from_environment(Path.cwd() / ".runtime" / "web-stage")
    except Exception as error:  # no engine: reads work, writes refuse with the reason
        engine_error = str(error)
    if engine is None and not engine_error:
        engine_error = "no native GnuCash engine is configured (AERA_GNUCASH_PYTHON or bundled engine)"
    httpd = make_server(host, port, engine=engine, engine_error=engine_error)
    print(f"Aera web listening on http://{host}:{port}")
    httpd.serve_forever()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Aera web client")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    serve(args.host, args.port)


if __name__ == "__main__":
    main()
