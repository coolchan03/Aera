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

import binascii
import base64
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

from aera.plain_errors import plain
from aera import __version__, icons
from aera import encryption, security, web_screens
from aera.company import CompanyService, list_companies, company_path
from aera.models import PostingCommand, SplitInput
from aera.postings import read_postings, record_posting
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


# The page itself is kept on the device so it opens without a connection. Only "/" is kept; nothing under /api/ is
# ever stored, and with a connection the page always comes fresh from the server.
SERVICE_WORKER_JS = """const PAGE='aera-page-v2';
self.addEventListener('install',e=>{e.waitUntil(caches.open(PAGE).then(c=>c.add('/')).then(()=>self.skipWaiting()));});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(n=>n!==PAGE).map(n=>caches.delete(n)))).then(()=>self.clients.claim()));});
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
 if(e.request.method!=='GET'||u.origin!==location.origin||u.pathname!=='/'){return;}
 e.respondWith(fetch(e.request).then(r=>{if(r.ok){const copy=r.clone();caches.open(PAGE).then(c=>c.put('/',copy));}return r;})
  .catch(()=>caches.match('/')));});
"""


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
/* Tokens: design-system/aera/aera-tokens.json. tests/test_web_design.py keeps them equal. */
:root{color-scheme:light;--background:#F5F7FB;--surface:#FFFFFF;--surface-alt:#EDF2F8;--text:#182235;--muted-text:#526075;--border:#D7DEEA;--control-border:#7A879B;--primary:#1D4ED8;--on-primary:#FFFFFF;--accent:#0F766E;--on-accent:#FFFFFF;--focus:#1D4ED8;--selected-bg:#E8F0FF;--selected-text:#123EAA;--success-bg:#ECFDF3;--success-text:#146C43;--warning-bg:#FFF6E8;--warning-text:#8A4B00;--danger-bg:#FFF0EE;--danger-text:#B42318;}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--background:#0B1220;--surface:#121C2E;--surface-alt:#18263D;--text:#E8EEF7;--muted-text:#AAB8CC;--border:#34445E;--control-border:#607595;--primary:#8CB4FF;--on-primary:#101828;--accent:#5DD6C0;--on-accent:#062721;--focus:#8CB4FF;--selected-bg:#213D66;--selected-text:#EDF4FF;--success-bg:#102F23;--success-text:#77D6A3;--warning-bg:#33260E;--warning-text:#F0C070;--danger-bg:#391B1B;--danger-text:#FFAAA0;}}
:root[data-theme="dark"]{color-scheme:dark;--background:#0B1220;--surface:#121C2E;--surface-alt:#18263D;--text:#E8EEF7;--muted-text:#AAB8CC;--border:#34445E;--control-border:#607595;--primary:#8CB4FF;--on-primary:#101828;--accent:#5DD6C0;--on-accent:#062721;--focus:#8CB4FF;--selected-bg:#213D66;--selected-text:#EDF4FF;--success-bg:#102F23;--success-text:#77D6A3;--warning-bg:#33260E;--warning-text:#F0C070;--danger-bg:#391B1B;--danger-text:#FFAAA0;}
*{box-sizing:border-box}
body{font-family:"Segoe UI",Arial,sans-serif;font-size:16px;line-height:1.5;margin:0;color:var(--text);background:var(--background)}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px}
.skip{position:absolute;left:-9999px}.skip:focus{left:8px;top:8px;z-index:30;background:var(--surface);color:var(--text);padding:12px}
header{position:sticky;top:0;z-index:10;min-height:60px;padding:8px 16px;padding-top:max(8px,env(safe-area-inset-top));background:var(--surface);border-bottom:1px solid var(--border);display:flex;gap:12px;align-items:center}
h1{font-size:20px;margin:0}h2{font-size:20px;line-height:1.3;margin:0 0 8px}h3{font-size:16px;margin:0 0 8px}
#who{flex:1;max-width:none;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
button,summary,input,select,textarea{font:inherit}
button{padding:8px 16px;min-height:44px;border:1px solid var(--control-border);border-radius:4px;background:var(--surface);color:var(--text);cursor:pointer;transition:background-color .12s}
button:hover{background:var(--surface-alt)}button:active{background:var(--selected-bg)}
button.primary{background:var(--primary);color:var(--on-primary);border-color:var(--primary)}button.primary:hover{opacity:.92}
button.danger{color:var(--danger-text);border-color:var(--danger-text)}button.primary.danger{background:var(--surface);color:var(--danger-text);border-color:var(--danger-text)}
button[aria-disabled="true"]{opacity:.55;cursor:progress}
#shell{display:flex;align-items:flex-start}
nav{width:256px;flex:0 0 256px;position:sticky;top:60px;height:calc(100vh - 60px);overflow-y:auto;padding:12px 8px;background:var(--surface);border-right:1px solid var(--border)}
nav summary{padding:8px 12px;min-height:44px;display:flex;align-items:center;justify-content:space-between;font-size:14px;font-weight:600;color:var(--muted-text);cursor:pointer;list-style:none;border-radius:4px}
nav summary::-webkit-details-marker{display:none}nav summary svg{transition:transform .15s}nav details[open] summary svg{transform:rotate(90deg)}
nav button{display:block;width:100%;text-align:left;border-color:transparent;background:transparent;padding:8px 12px 8px 16px}
nav button[aria-current="page"]{background:var(--selected-bg);color:var(--selected-text);font-weight:600;border-left:3px solid var(--primary)}
#scrim{position:fixed;inset:0;background:rgba(11,18,32,.6);z-index:11;border:0;border-radius:0}
main{flex:1;min-width:0;padding:24px;max-width:1280px;margin:0 auto;scroll-margin-top:60px}main:focus{outline:none}
.panel{background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:16px;margin-bottom:16px}
.actions{display:flex;gap:8px;flex-wrap:wrap}td.actions-cell{white-space:nowrap}
input,select,textarea{padding:8px 12px;min-height:44px;border:1px solid var(--control-border);border-radius:4px;background:var(--surface);color:var(--text);width:100%}
input[type=radio],input[type=checkbox]{width:20px;height:20px;min-height:0;vertical-align:middle}
label{display:block;font-size:14px;color:var(--muted-text);margin-top:8px;margin-bottom:4px}td label{margin:0;min-height:44px;display:flex;align-items:center;gap:8px}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:end}.row>div{flex:1 1 180px;min-width:0}
.scroll{overflow-x:auto;position:relative}.scroll input:not([type=radio]){min-width:120px}
table{border-collapse:collapse;width:100%;margin-top:8px;font-size:14px;line-height:20px;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid var(--border);padding:6px 12px;text-align:left}thead th,tr:first-child th{color:var(--muted-text);font-weight:600;white-space:nowrap}
tbody tr:hover td{background:var(--surface-alt)}.num{text-align:right;white-space:nowrap}td button{padding:4px 12px}
.note{color:var(--muted-text);font-size:14px;max-width:75ch}.error{color:var(--danger-text)}.error:empty{display:none}
.stats{margin-bottom:12px;display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}.stat{border:1px solid var(--border);border-radius:6px;padding:12px 16px}.stat b{display:block;font-size:24px;font-variant-numeric:tabular-nums}
.data{white-space:pre-wrap;overflow-wrap:anywhere}.data:empty{display:none}
.lead{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}.lead h2,.lead p{margin:0}.lead h2+p{margin-top:4px}
.home{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:16px}@media (max-width:1100px){.home{grid-template-columns:minmax(0,1fr)}}
.flow{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.bulk{margin:12px 0}.bulk>div{max-width:320px}.pick{width:20px;height:20px}.flow button{flex:1 1 140px}
.tile{display:flex;flex-direction:column;align-items:center;gap:4px;padding:12px 8px}.tile svg{width:32px;height:32px;color:var(--primary)}
#menubar{display:flex;flex-wrap:wrap;gap:2px;padding:0 16px;background:var(--surface);border-bottom:1px solid var(--border)}#menubar details{position:relative}#menubar summary{list-style:none;cursor:pointer;padding:10px 12px;font-size:14px}#menubar summary::-webkit-details-marker{display:none}#menubar details[open] summary{background:var(--surface-alt)}#menubar details>div{position:absolute;left:0;top:100%;z-index:20;min-width:270px;background:var(--surface);border:1px solid var(--border);border-radius:6px;box-shadow:0 6px 18px rgba(0,0,0,.18);padding:4px;display:flex;flex-direction:column;max-height:calc(100vh - 128px);overflow-y:auto}#menubar details>div button{border:0;text-align:left;flex:none}
#windows{display:flex;gap:4px;overflow-x:auto;padding:6px 16px 0;border-bottom:1px solid var(--border)}.win{display:flex;flex:0 0 auto;border:1px solid var(--border);border-bottom:0;border-radius:6px 6px 0 0;background:var(--surface)}.win.on{box-shadow:inset 0 3px 0 var(--primary)}.win button{border:0;background:transparent;font-size:14px;min-height:40px}.win.on button:first-child{font-weight:600}
@media (max-width:600px){#menubar{display:none}header{gap:8px;flex-wrap:wrap}header button{font-size:14px;padding-left:8px;padding-right:8px}.stats{grid-template-columns:1fr 1fr!important}}
#toolbar{display:flex;gap:4px;overflow-x:auto;padding:4px 16px;background:var(--surface);border-bottom:1px solid var(--border)}#toolbar button{flex:0 0 auto;border-color:transparent;font-size:14px;min-height:56px}#toolbar svg{width:24px;height:24px}
button[aria-pressed=true]{background:var(--selected-bg);color:var(--selected-text);border-color:var(--primary)}
.warning{background:var(--warning-bg);color:var(--warning-text);padding:8px 12px;border-radius:4px}
button.link{border:0;background:none;padding:4px 0;color:var(--primary);text-decoration:underline;text-align:left}
#toast{position:fixed;left:16px;right:16px;bottom:max(16px,env(safe-area-inset-bottom));z-index:20;max-width:560px;margin:0 auto;padding:12px 16px;border-radius:6px;border:1px solid var(--danger-text);background:var(--danger-bg);color:var(--danger-text);display:flex;gap:12px;align-items:center;justify-content:space-between}
dialog{border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--text);padding:24px;width:min(480px,calc(100vw - 32px))}dialog::backdrop{background:rgba(11,18,32,.6)}dialog .note{white-space:pre-line}
#login{width:min(440px,calc(100vw - 32px));margin:32px auto}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.hidden,[hidden]{display:none!important}
#menu{display:none}
@media (max-width:860px){#menu{display:inline-flex;align-items:center;gap:8px}main{padding:12px}
nav{position:fixed;left:0;top:0;bottom:0;height:auto;width:min(300px,85vw);z-index:12;visibility:hidden;transform:translateX(-100%);transition:transform .2s,visibility .2s}nav.open{visibility:visible;transform:none}}
@media (min-width:861px){#scrim{display:none!important}}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
</style></head><body>
<a class="skip" href="#main" onclick="$('main').focus();return false">Skip to content</a>
<header><button id="menu" class="hidden" aria-controls="nav" aria-expanded="false" onclick="toggleNav()"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>Menu</button><h1>Aera</h1><div id="who" class="note"></div><button id="newwin" class="hidden" onclick="newWindow()">Open in new window</button><button id="signout" class="hidden" onclick="signOut()">Sign out</button></header>
<form id="login" class="panel" onsubmit="login();return false">
 <h2>Sign in</h2>
 <label for="dir">Company folder on the server</label><input id="dir" value=".">
 <p><button type="button" onclick="loadCompanies()">Load companies</button></p>
 <label for="company">Company</label><select id="company"></select>
 <label for="username">Username</label><input id="username" autocomplete="username" autocapitalize="none">
 <label for="password">Password</label><input id="password" type="password" autocomplete="current-password">
 <p id="loginmsg" class="error" role="alert"></p>
 <p id="offline-start" hidden><button type="button" onclick="startOffline()">Write entries to send later</button></p>
 <p class="actions"><button type="submit" class="primary">Sign in</button> <button type="button" onclick="setup()">Create first admin</button></p>
 <details><summary>New company</summary><p class="note">Needs the accounting engine on the server.</p>
 <label for="new-name">Company name</label><input id="new-name">
 <label for="new-pass">Company password (optional)</label><input id="new-pass" type="password" autocomplete="new-password">
 <p class="actions"><button type="button" onclick="createCompanyNew()">Create company</button> <button type="button" onclick="createDemo()">Create demo company</button></p>
 <p id="newmsg" class="note" role="status"></p></details>
</form>
<div id="menubar" class="hidden" role="navigation" aria-label="Menu bar"></div><div id="toolbar" class="hidden" role="navigation" aria-label="Everyday tasks"></div><div id="windows" class="hidden" role="navigation" aria-label="Open windows"></div><div id="shell" class="hidden"><button id="scrim" hidden aria-label="Close menu" onclick="toggleNav(false)"></button><nav id="nav" aria-label="Main"></nav><main id="main" tabindex="-1"></main></div>
<div id="toast" role="alert" hidden></div>
<dialog id="ask" aria-labelledby="ask-title"></dialog>
<script>
let state={token:null,path:null,user:null,companies:[],panel:'dashboard'};
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(method,url,body){
 const pressed=method==='POST'&&document.activeElement&&document.activeElement.tagName==='BUTTON'?document.activeElement:null;
 if(method==='POST'){writing++;}
 if(pressed){pressed.setAttribute('aria-disabled','true');}
 try{const d=await send(method,url,body);if(method==='POST'&&state.token&&!/login|setup|logout|advice|preview|choices|ask|companies/.test(url))tell('changed');return d;}
 finally{if(method==='POST'){writing--;}if(pressed){pressed.removeAttribute('aria-disabled');}}
}
async function send(method,url,body){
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
 }catch(e){
  const saved=savedOffline();
  if(e instanceof TypeError&&saved){msg('There is no connection to the computer running Aera. You can still write journal entries for '+saved.company+' and send them when you are back.');$('offline-start').hidden=false;}
  else{msg(e.message);}
 }
}
/* Opening without a connection: the page comes from this device's copy, and journal entries wait here. */
function keepOffline(choices){state.offlineAccounts={path:state.path,choices:choices};try{localStorage.setItem('aera-offline',JSON.stringify({path:state.path,company:state.company||'',choices:choices}));}catch(e){}}
function savedOffline(){try{const s=JSON.parse(localStorage.getItem('aera-offline')||'null');return s&&s.path&&Array.isArray(s.choices)?s:null;}catch(e){return null;}}
function startOffline(){const saved=savedOffline();if(!saved){return;}
 state.offlineAccounts={path:saved.path,choices:saved.choices};state.path=saved.path;state.company=saved.company;
 signedIn(true);$('who').textContent=saved.company+' \u00b7 not connected';show('journal');}
if('serviceWorker' in navigator&&window.isSecureContext){navigator.serviceWorker.register('/sw.js').catch(()=>{});}
async function login(){
 try{
  msg('');
  const d=await api('POST','/api/login',{path:$('company').value,username:$('username').value,password:$('password').value});
  state.token=d.token;state.path=d.path;state.user=d.user;state.encrypted=!!d.encrypted;
  const company=$('company').selectedOptions[0];state.company=company?company.textContent:'';
  $('password').value='';await openCompany();if(d.notice)toast(d.notice);
 }catch(e){msg(e.message);}
}
async function setup(){
 try{
  msg('');
  const d=await api('POST','/api/setup',{path:$('company').value,username:$('username').value,password:$('password').value});
  msg('Admin created. Sign in now.');
 }catch(e){msg(e.message);}
}
function signedIn(yes){$('login').classList.toggle('hidden',yes);for(const id of ['shell','menu','signout','newwin']){$(id).classList.toggle('hidden',!yes||(id==='newwin'&&!!window.AeraAndroid));}}
function logout(){try{if(!queued().length){localStorage.removeItem('aera-offline');}}catch(e){}const was=state.token;state.token=null;state.user=null;signedIn(false);toggleNav(false);$('toolbar').className='hidden';$('menubar').className='hidden';$('windows').className='hidden';if(typeof OPEN!=='undefined'){OPEN.length=0;for(const k in DRAFTS)delete DRAFTS[k];}$('main').innerHTML='';$('who').textContent='';if(was){msg('Signed out. Sign in to continue.');$('username').focus();}}
async function signOut(){try{await api('POST','/api/logout',{});}catch(e){}logout();tell('signout');}
/* Several windows at once: a new window takes over this sign-in, and windows tell each other about changes. */
const others=window.BroadcastChannel?new BroadcastChannel('aera'):null;
function tell(what){if(others)others.postMessage({what,path:state.path});}
if(others)others.onmessage=e=>{
 if(!state.token)return; /* only pages of this server can post here */
 if(e.data.what==='signout'){logout();return;}
 if(e.data.path!==state.path)return;
 if(['home','dashboard'].includes(state.panel))show(state.panel);else toast('The books changed in another window. Open this screen again to see it.');
};
window.aeraSession=()=>state.token?{token:state.token,path:state.path,user:state.user,company:state.company}:null;
function newWindow(){const w=window.open(location.pathname+'#'+encodeURIComponent(state.panel),'_blank','popup,width=1100,height=800');if(!w)toast('The browser blocked the new window. Allow pop-ups for this address.');}
async function openCompany(){
 signedIn(true);$('who').textContent=state.company+' \u00b7 '+state.user.username+' ('+state.user.role+') \u00b7 '+(state.encrypted?'Encrypted file':'Plaintext file');
 await loadScreens();renderNav();renderToolbar();
 const wanted=decodeURIComponent(location.hash.slice(1));show(PANELS.some(x=>x[0]===wanted)?wanted:'home');
}
const PANELS=[['home','Home'],['dashboard','Dashboard'],['accounts','Chart of accounts'],['register','Register'],['journal','Journal'],['banking','Banking'],['parties','Customers and vendors'],['documents','Invoices and bills'],['reports','Reports'],['payroll','Payroll'],['budgets','Budgets'],['taxes','Taxes'],['attachments','Attachments'],['assets','Assets'],['loans','Loans'],['backups','Backups'],['ai','AI assistant'],['benchmarks','Benchmarks'],['company','Company'],['users','Users']];
function resetAccent(){for(const k of ['--primary','--on-primary']){document.documentElement.style.removeProperty(k);}try{localStorage.removeItem('aera-accent');}catch(e){}show('company');}
function hq(s){return esc(JSON.stringify(String(s??'')));}
function setTheme(v){if(v==='system'){document.documentElement.removeAttribute('data-theme');}else{document.documentElement.setAttribute('data-theme',v);}try{localStorage.setItem('aera-theme',v);}catch(e){}}
function setAccent(v){const c=[1,3,5].map(i=>parseInt(v.slice(i,i+2),16)/255).map(x=>x<=.03928?x/12.92:Math.pow((x+.055)/1.055,2.4));
 const lum=.2126*c[0]+.7152*c[1]+.0722*c[2];const root=document.documentElement.style;root.setProperty('--primary',v);root.setProperty('--on-primary',lum>.179?'#101828':'#FFFFFF');try{localStorage.setItem('aera-accent',v);}catch(e){}}
(function(){try{setTheme(localStorage.getItem('aera-theme')||'system');const ac=localStorage.getItem('aera-accent');if(ac){setAccent(ac);}}catch(e){}})();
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
  row.forEach((v,ci)=>{const opts=t.editable&&t.choices&&t.choices[ci];const at=' aria-label="'+esc(t.columns[ci])+', row '+(ri+1)+'" data-t="'+ti+'" data-r="'+ri+'" data-c="'+ci+'"';
   h+=opts?'<td><select'+at+(t.name==='settings'?' onchange="keepInputs();refreshChoices()"':'')+'>'+(opts.includes(v)?'':'<option selected>'+esc(v)+'</option>')+(v===''?'':'<option></option>')+opts.map(o=>'<option'+(o===v?' selected':'')+'>'+esc(o)+'</option>').join('')+'</select></td>':t.editable?'<td><input'+at+' value="'+esc(v)+'"></td>':'<td>'+esc(v)+'</td>';});
  const picks=screenData.actions.filter(a=>a.pick===t.name);
  h+='<td>'+(t.editable?'<button onclick="removeRow('+ti+','+ri+')">Remove</button>':picks.length?'<label><input type="radio" name="pick-'+esc(t.name)+'" value="'+ri+'"> Select</label>':'')+'</td></tr>';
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
 h+='</div><p class="actions">';
 for(const a of d.actions){h+='<button'+(a===d.actions[0]?' class="primary"':'')+' onclick="screenAction('+hq(a.name)+')">'+esc(a.label)+'</button> ';}
 h+='</p><p id="s-msg" class="note" role="status">'+esc(state.message||'')+'</p></div>';
 d.tables.forEach((t,i)=>{h+=screenTable(t,i);});
 if(state.results){h+=screenTable(Object.assign({},state.results,{editable:false,name:'results'}),-1);}
if(state.screenKey==='taxora'){h+='<div class="panel"><h2>Adjustments from Taxora</h2><p class="note">Posts entries your tax preparer proposed for the books. You see them before anything is posted.</p><div class="row"><div><label for="tx-file">Adjustments file</label><input id="tx-file" type="file" accept=".json"></div></div><p><button onclick="importTaxora()">Review and post</button></p><p id="tx-msg" class="error" role="status"></p></div>';}
 $('main').innerHTML=h;
}
function keepInputs(){
 for(const f of screenData.fields){const el=$('f-'+f.name);if(el){state.values[f.name]=el.value;}}
 for(const el of document.querySelectorAll('[data-t]')){screenData.tables[+el.dataset.t].rows[+el.dataset.r][+el.dataset.c]=el.value;}
}
async function refreshChoices(){
 const tables={};for(const t of screenData.tables){if(t.editable){tables[t.name]=t.rows;}}
 try{const d=await api('POST','/api/screen/choices',{path:state.path,key:state.screenKey,tables});
  for(const t of screenData.tables){t.choices=d[t.name]||{};}drawScreen();}catch(e){$('s-msg').textContent=e.message;}
}
function addRow(ti){keepInputs();const t=screenData.tables[ti];t.rows.push(t.columns.map(()=>''));drawScreen();}
function removeRow(ti,ri){keepInputs();screenData.tables[ti].rows.splice(ri,1);drawScreen();}
function screenCache(){try{return JSON.parse(localStorage.getItem('aera-screen-cache')||'{}');}catch(e){return {};}}
function cacheScreen(key,data){try{const c=screenCache();
 // Only the form itself is kept on the device: no table rows and no filled-in values, which can hold pay,
 // tax and bank details. Pick lists stay so the form can be filled in.
 const bare=Object.assign({},data,{tables:(data.tables||[]).map(t=>Object.assign({},t,{rows:[]})),
  fields:(data.fields||[]).map(f=>Object.assign({},f,{value:''}))});
 c[state.path+'|'+key]={at:Date.now(),data:bare};
 const keys=Object.keys(c).sort((a,b)=>c[b].at-c[a].at);for(const k of keys.slice(40)){delete c[k];}
 localStorage.setItem('aera-screen-cache',JSON.stringify(c));}catch(e){}}
async function openScreen(key){
 let offline=false;
 try{screenData=await api('GET','/api/screen?path='+encodeURIComponent(state.path)+'&key='+encodeURIComponent(key));cacheScreen(key,screenData);}
 catch(e){const kept=screenCache()[state.path+'|'+key];if(!(e instanceof TypeError)||!kept){throw e;}screenData=kept.data;offline=true;}
 if(state.screenKey!==key){state.values={};state.message='';state.results=null;state.screenKey=key;}
 if(offline){state.message='No connection to your computer. This form is the copy kept on this device; what you save waits here until you send it.';}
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
 if(spec.engine||spec.permission==='post'||spec.permission==='delete'){if(!await ask(spec.label+'?',state.company+': this changes the books.',[],spec.label,/void|reverse/i.test(spec.label))){return;}}
 const tables={};for(const t of screenData.tables){if(t.editable){tables[t.name]=t.rows;}}
 try{
  const request={path:state.path,key:state.screenKey,action:name,values,tables,request_id:newId()};
  let out;
  try{out=await api('POST','/api/screen',request);}
  catch(e){
   if(!(e instanceof TypeError)){throw e;}
   if(name==='calculate'||name==='preview'||/pdf|print|export|save file/i.test(spec.label)){throw new Error('This needs a connection to your computer.');}
   saveQueue(queued().concat([Object.assign({kind:'screen',title:screenData.title,label:spec.label,saved_at:new Date().toISOString()},request)]));
   $('s-msg').textContent='No connection. '+spec.label+' is saved on this device; use Send waiting entries when you are back.';
   return;
  }
  state.message=out.message||'';state.results=out.results||null;
  if(out.values){Object.assign(state.values,out.values);}
  if(out.file){saveFile(out.file.filename,out.file.content_b64);}
  if(out.tables){for(const t of screenData.tables){if(out.tables[t.name]){t.rows=out.tables[t.name];}}if(screenData.tables.some(t=>t.choices)){await refreshChoices();}else{drawScreen();}return;}
  if(name==='calculate'||name==='preview'){drawScreen();return;}
  await openScreen(state.screenKey);
 }catch(e){$('s-msg').textContent=e.message;}
}
function saveFile(name,b64){
 if(window.AeraAndroid){window.AeraAndroid.save(name,b64);return;}
 const bin=atob(b64);const bytes=new Uint8Array(bin.length);for(let i=0;i<bin.length;i++){bytes[i]=bin.charCodeAt(i);}
 const url=URL.createObjectURL(new Blob([bytes]));const a=document.createElement('a');a.href=url;a.download=name;a.click();URL.revokeObjectURL(url);
}
const NAV_GROUPS=[['Overview',['home','dashboard']],['Transactions',['register','journal','accounts','s:entrytags','s:checks','s:statementreconcile','s:checklayout','attachments','s:mileage']],['Import inbox',['banking','s:rules','s:bankimports']],['Customers and vendors',['parties','documents','s:itemized','s:salesreceipt','s:cancelreceipt','s:financecharge','s:products','s:pricelevels','s:creditlimits','s:discount','s:search','s:businessinfo','s:openingbalances','s:receivepayments','s:copydoc','s:memorized','s:paybills','s:partycredits','s:deposits','s:paysalestax','s:writeoff','s:orders','s:credits','s:postingaccounts']],['Payroll',['s:employees','s:employerrates','s:openingpayroll','s:dewithholding','s:newpayrun','payroll','s:directdeposit','s:payrollactions','s:taxforms','s:statereturns','taxes']],['Reports',['reports','s:reportdesign','s:reportcopies','budgets','s:forecasts','benchmarks']],['Accountant tools',['assets','loans','s:loantools','s:payoffquote','s:leases','s:taxdepreciation','s:assettools','s:bookdepreciation','s:assetdisposal','s:loanrates','s:inventory','s:accruals','s:jobs','s:funds','s:group','s:close','s:periodlock','s:exchange','s:loanapproval','s:workpapers','s:owners','s:taxora']],['Settings',['company','users','backups','ai']]];
const TOOLBAR=/*TOOLBAR*/[];
const ICONS=/*ICONS*/{};
const CHEVRON='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
function renderToolbar(){
 const bar=$('toolbar');bar.innerHTML='';
 for(const [label,key,art] of TOOLBAR){if(!$('nav-'+key))continue;const b=document.createElement('button');b.className='tile';b.innerHTML=art+'<span>'+label+'</span>';b.onclick=()=>show(key);bar.appendChild(b);}
 bar.classList.remove('hidden');drawMenus();
}
function renderNav(){
 const nav=$('nav');nav.innerHTML='';const labels=new Map(PANELS);const placed=new Set(NAV_GROUPS.flatMap(g=>g[1]));
 const groups=NAV_GROUPS.concat([['More',PANELS.map(x=>x[0]).filter(k=>!placed.has(k))]]);
 for(const [title,keys] of groups){
  const usable=keys.filter(k=>labels.has(k)&&(!k.startsWith('s:')||(state.screens&&state.screens.has(k))));
  if(!usable.length)continue;
  const box=document.createElement('details');box.innerHTML='<summary><span>'+esc(title)+'</span>'+CHEVRON+'</summary>';
  for(const key of usable){const b=document.createElement('button');b.textContent=labels.get(key);b.id='nav-'+key;b.onclick=()=>{toggleNav(false);show(key);};box.appendChild(b);}
  nav.appendChild(box);
 }
}
function toggleNav(open){
 const nav=$('nav');const on=open===undefined?!nav.classList.contains('open'):open;const was=nav.classList.contains('open');
 nav.classList.toggle('open',on);$('scrim').hidden=!on;$('menu').setAttribute('aria-expanded',String(on));
 if(on){const first=nav.querySelector('[aria-current]')||nav.querySelector('summary');if(first)first.focus();}else if(was){$('menu').focus();}
}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('nav').classList.contains('open'))toggleNav(false);});
window.addEventListener('hashchange',()=>{const key=decodeURIComponent(location.hash.slice(1))||'home';if(state.token&&key!==state.panel&&$('nav-'+key))show(key);});
function toast(text){const el=$('toast');el.innerHTML='<span>'+esc(text)+'</span><button onclick="$(&quot;toast&quot;).hidden=true">Dismiss</button>';el.hidden=false;}
/* Ask for a confirmation or a few values. Resolves to an object of values, or null when cancelled. */
function ask(title,text,fields,label,danger){
 const box=$('ask');
 let h='<form method="dialog"><h2 id="ask-title">'+esc(title)+'</h2><p class="note">'+esc(text||'')+'</p>';
 for(const f of fields||[]){
  const id='ask-'+f.name;
  if(f.type==='checkbox'){h+='<label for="'+id+'"><input type="checkbox" id="'+id+'"'+(f.value?' checked':'')+'> '+esc(f.label)+'</label>';continue;}
  h+='<label for="'+id+'">'+esc(f.label)+'</label>';
  h+=f.options?'<select id="'+id+'">'+f.options.map(o=>{const [v,l]=Array.isArray(o)?o:[o,o];return '<option value="'+esc(v)+'"'+(v===f.value?' selected':'')+'>'+esc(l)+'</option>';}).join('')+'</select>':'<input id="'+id+'" type="'+(f.type||'text')+'" value="'+esc(f.value||'')+'"'+(f.optional?'':' required')+'>';
 }
 h+='<p class="actions"><button type="submit" value="ok" class="'+(danger?'danger':'primary')+'">'+esc(label||'Continue')+'</button><button type="button" id="ask-cancel">Cancel</button></p></form>';
 box.innerHTML=h;const back=document.activeElement;
 return new Promise(done=>{
  box.returnValue='';$('ask-cancel').onclick=()=>box.close('');
  box.onclose=()=>{let out=null;if(box.returnValue==='ok'){out={};for(const f of fields||[]){const el=$('ask-'+f.name);out[f.name]=f.type==='checkbox'?el.checked:el.value;}}if(back&&back.isConnected)back.focus();done(out);};
  box.showModal();
 });
}
/* Show returned data as labelled tables instead of raw JSON. */
function words(key){const s=String(key).replace(/_/g,' ');return s.charAt(0).toUpperCase()+s.slice(1);}
function pretty(v){
 if(v===null||v===undefined||v==='')return '<span class="note">None</span>';
 if(typeof v==='boolean')return v?'Yes':'No';
 if(typeof v!=='object')return esc(v);
 if(Array.isArray(v)){
  if(!v.length)return '<span class="note">None</span>';
  if(v.every(x=>x&&typeof x==='object'&&!Array.isArray(x))){
   const cols=[...new Set(v.flatMap(x=>Object.keys(x)))];
   return '<table><tr>'+cols.map(c=>'<th>'+esc(words(c))+'</th>').join('')+'</tr>'+v.map(x=>'<tr>'+cols.map(c=>'<td>'+pretty(x[c])+'</td>').join('')+'</tr>').join('')+'</table>';
  }
  if(v.every(Array.isArray))return '<table>'+v.map(x=>'<tr>'+x.map(c=>'<td>'+pretty(c)+'</td>').join('')+'</tr>').join('')+'</table>';
  return '<ul>'+v.map(x=>'<li>'+pretty(x)+'</li>').join('')+'</ul>';
 }
 const keys=Object.keys(v);if(!keys.length)return '<span class="note">None</span>';
 return '<table>'+keys.map(k=>'<tr><th scope="row">'+esc(words(k))+'</th><td>'+pretty(v[k])+'</td></tr>').join('')+'</table>';
}
/* Every screen passes through here: labels tied to inputs, tables that scroll inside their panel, right-aligned money. */
let labelNo=0;
function enhance(root){
 for(const l of root.querySelectorAll('label:not([for])')){const el=l.nextElementSibling;if(el&&el.matches('input,select,textarea')){if(!el.id)el.id='in-'+(++labelNo);l.htmlFor=el.id;}}
 for(const el of root.querySelectorAll('.error:not([role])'))el.setAttribute('role','alert');
 for(const b of root.querySelectorAll('button'))if(/^(Delete|Remove|Void|Reverse(?! signs)|Deactivate|Discard)/.test(b.textContent))b.classList.add('danger');
 for(const table of root.querySelectorAll('table:not([data-ready])')){
  table.dataset.ready='1';
  const rows=[...table.rows];const head=rows[0];const cols=head&&[...head.cells].every(c=>c.tagName==='TH');
  for(const c of table.querySelectorAll('td'))if(/^\\d{4}-\\d\\d-\\d\\d$/.test(c.textContent))c.style.whiteSpace='nowrap';
  if(cols){for(const c of head.cells){c.scope='col';if(!c.textContent.trim())c.innerHTML='<span class="sr">Actions</span>';}
   if(rows.length===1){const r=table.insertRow();const c=r.insertCell();c.colSpan=head.cells.length;c.className='note';c.textContent='Nothing here yet.';}
   for(let i=0;i<head.cells.length;i++){
    const cells=rows.slice(1).map(r=>r.cells[i]).filter(c=>c&&c.textContent.trim()&&!c.querySelector('input,button,table'));
    if(cells.length&&cells.every(c=>/^[(]?-?[$]?[0-9][0-9,]*([.][0-9]+)?%?[)]?$/.test(c.textContent.trim()))){head.cells[i].classList.add('num');for(const c of cells)c.classList.add('num');}
   }}
  if(!table.parentElement.closest('table')&&!table.parentElement.classList.contains('scroll')){const w=document.createElement('div');w.className='scroll';table.replaceWith(w);w.appendChild(table);}
  const box=table.parentElement;if(box.classList.contains('scroll')){const h=table.closest('.panel');const title=h&&h.querySelector('h2,h3');box.tabIndex=0;box.setAttribute('role','region');box.setAttribute('aria-label',title?title.textContent:'Table');}
 }
}
new MutationObserver(()=>enhance($('main'))).observe($('main'),{childList:true,subtree:true});
/* One write at a time: a second press while the first is still running does nothing. */
let writing=0;
document.addEventListener('click',e=>{if(writing&&e.target.closest('main button')){e.preventDefault();e.stopImmediatePropagation();}},true);
/* Open windows, as in a desktop program: each stays listed until closed, and keeps what was typed in it. */
const OPEN=[],DRAFTS={};
const panelName=key=>new Map(PANELS).get(key)||key;
function fields(){return [...$('main').querySelectorAll('input[id],select[id],textarea[id]')].filter(f=>f.type!=='file'&&f.type!=='password');}
function keepTyped(key){const kept={};for(const f of fields()){const changed=f.type==='checkbox'?f.checked!==f.defaultChecked:f.tagName==='SELECT'?![...f.options].some(o=>o.defaultSelected&&o.selected)&&f.selectedIndex>0:f.value!==f.defaultValue;if(changed)kept[f.id]=f.type==='checkbox'?f.checked:f.value;}DRAFTS[key]=kept;}
function putBack(key){const kept=DRAFTS[key]||{};delete DRAFTS[key];for(const f of fields()){if(!(f.id in kept))continue;if(f.type==='checkbox')f.checked=kept[f.id];else if(f.tagName!=='SELECT'||[...f.options].some(o=>o.value===kept[f.id]))f.value=kept[f.id];}}
function drawWindows(){
 const bar=$('windows');bar.textContent='';bar.className=OPEN.length?'':'hidden';
 for(const key of OPEN){const tab=document.createElement('span');tab.className='win'+(key===state.panel?' on':'');
  const go=document.createElement('button');go.textContent=panelName(key);if(key===state.panel)go.setAttribute('aria-current','true');go.onclick=()=>show(key);tab.appendChild(go);
  if(OPEN.length>1){const x=document.createElement('button');x.textContent='\\u00d7';x.setAttribute('aria-label','Close '+panelName(key));x.onclick=()=>closeWindow(key);tab.appendChild(x);}
  bar.appendChild(tab);}
}
function closeWindow(key){const i=OPEN.indexOf(key);if(i<0||OPEN.length<2)return;OPEN.splice(i,1);delete DRAFTS[key];if(key===state.panel){state.panel=null;show(OPEN[Math.max(0,i-1)]);}else{drawWindows();}}
const MENUS=[['Lists',['accounts','parties','s:products','s:pricelevels','s:creditlimits','s:employees','s:memorized','s:rules']],['Company',['home','dashboard','company','s:businessinfo','s:openingbalances','users','backups','attachments','budgets','s:funds','s:group','s:mileage','ai']],['Customers',['parties','documents','s:itemized','s:orders','s:salesreceipt','s:receivepayments','s:deposits','s:partycredits','s:credits','s:financecharge','s:discount','s:writeoff','s:cancelreceipt','s:copydoc','s:paysalestax']],['Vendors',['parties','documents','s:itemized','s:orders','s:paybills','s:checks','s:partycredits','s:credits','s:discount','s:inventory']],['Payroll',['s:employees','s:newpayrun','payroll','s:payrollactions','s:directdeposit','s:employerrates','s:openingpayroll','s:dewithholding','taxes','s:statereturns','s:taxforms']],['Banking',['banking','register','journal','s:checks','s:deposits','s:statementreconcile','s:rules','s:bankimports']],['Reports',['reports','s:reportdesign','s:reportcopies','dashboard','budgets','s:forecasts','benchmarks']],['Accountant',['assets','loans','s:loantools','s:leases','s:taxdepreciation','s:assettools','s:bookdepreciation','s:assetdisposal','s:loanrates','s:payoffquote','s:loanapproval','s:accruals','s:jobs','s:exchange','s:close','s:periodlock','s:workpapers','s:owners','s:postingaccounts','s:entrytags','s:checklayout','s:search','s:taxora']]];
function drawMenus(){
 const bar=$('menubar');bar.textContent='';bar.className='';
 for(const [title,keys] of MENUS){const usable=keys.filter(k=>$('nav-'+k));if(!usable.length)continue;
  const menu=document.createElement('details');menu.name='menubar';const head=document.createElement('summary');head.textContent=title;menu.appendChild(head);const list=document.createElement('div');
  for(const key of usable){const b=document.createElement('button');b.textContent=panelName(key);b.onclick=()=>{menu.open=false;show(key);};list.appendChild(b);}
  menu.appendChild(list);menu.addEventListener('keydown',e=>{if(e.key==='Escape'){menu.open=false;head.focus();}});bar.appendChild(menu);}
 const recent=recentPanels().filter(k=>k!==state.panel&&(k.startsWith('s:')?$('nav-'+k):PANELS.some(x=>x[0]===k)));
 if(recent.length){const menu=document.createElement('details');menu.name='menubar';menu.id='recent-menu';const head=document.createElement('summary');head.textContent='Recent';menu.appendChild(head);const list=document.createElement('div');
  for(const key of recent){const b=document.createElement('button');b.textContent=panelName(key);b.onclick=()=>{menu.open=false;show(key);};list.appendChild(b);}
  menu.appendChild(list);menu.addEventListener('keydown',e=>{if(e.key==='Escape'){menu.open=false;head.focus();}});bar.appendChild(menu);}
}
/* The last screens opened, newest first, kept on this device (like a Recent list). */
function recentPanels(){try{const v=JSON.parse(localStorage.getItem('aera-recent')||'[]');return Array.isArray(v)?v.filter(x=>typeof x==='string').slice(0,8):[];}catch(e){return [];}}
function rememberPanel(key){try{localStorage.setItem('aera-recent',JSON.stringify([key,...recentPanels().filter(k=>k!==key)].slice(0,8)));}catch(e){}}
/* Alt+D switches between the light and dark themes. */
document.addEventListener('keydown',e=>{if(e.altKey&&!e.ctrlKey&&!e.metaKey&&(e.key==='d'||e.key==='D')){e.preventDefault();const dark=document.documentElement.getAttribute('data-theme')==='dark'||(!document.documentElement.getAttribute('data-theme')&&window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches);setTheme(dark?'light':'dark');toast(dark?'Light theme':'Dark theme');}});
document.addEventListener('click',e=>{for(const m of document.querySelectorAll('#menubar details[open]')){if(!m.contains(e.target))m.open=false;}});
/* Thousands separators for a plain number held as text; anything else is shown unchanged. */
const num=v=>/^-?\\d+(\\.\\d+)?$/.test(String(v??''))?String(v).replace(/^(-?)(\\d+)/,(m,s,d)=>s+d.replace(/\\B(?=(\\d{3})+$)/g,',')):String(v??'');
async function show(panel){
 const switching=state.panel!==panel;if(switching&&OPEN.includes(state.panel))keepTyped(state.panel);
 if(switching&&state.token){rememberPanel(panel);if(!$('menubar').classList.contains('hidden'))drawMenus();}
 state.panel=panel;if(!OPEN.includes(panel)){OPEN.push(panel);if(OPEN.length>8)delete DRAFTS[OPEN.shift()];}drawWindows();
 for(const [key] of PANELS){const b=$('nav-'+key);if(!b)continue;if(key===panel){b.setAttribute('aria-current','page');b.parentElement.open=true;}else{b.removeAttribute('aria-current');}}
 if(decodeURIComponent(location.hash.slice(1))!==panel){location.hash=encodeURIComponent(panel);}
 document.title=(new Map(PANELS).get(panel)||'Aera')+' - Aera';$('toast').hidden=true;
 const p=encodeURIComponent(state.path);
 const main=$('main');
 main.innerHTML='<div class="panel" role="status">Loading...</div>';main.focus({preventScroll:true});window.scrollTo(0,0);
 try{
  if(panel.startsWith('s:')){
   await openScreen(panel.slice(2));
   if(panel==='s:businessinfo'){main.insertAdjacentHTML('beforeend','<div class="panel"><h2>Logo on invoices and statements (PNG or JPEG)</h2><div class="row"><div><label>Logo file</label><input id="lg-file" type="file" accept="image/png,image/jpeg"></div></div><p><button onclick="saveLogo(false)">Save logo</button> <button onclick="saveLogo(true)">Remove logo</button></p><p id="lg-msg" class="error"></p></div>');}
  }else if(panel==='dashboard'){
   const [d,t,r]=await Promise.all([api('GET','/api/dashboard?path='+p),api('GET','/api/tasks?path='+p),api('GET','/api/reconciliation?path='+p)]);
   const money=v=>v===null||v===undefined?'-':esc(v);
   let recent='';for(const x of (d.recent||[])){recent+='<tr><td>'+esc(x.posted_on)+'</td><td>'+esc(x.description)+'</td><td>'+esc(x.command_id)+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Dashboard</h2><p class="note">As of '+esc(d.as_of||'-')+'</p><div class="stats"><div class="stat">Income<b>'+money(d.income)+'</b></div><div class="stat">Expenses<b>'+money(d.expenses)+'</b></div><div class="stat">Net income<b>'+money(d.net_income)+'</b></div></div></div>'+
    '<div class="panel"><h2>Recent transactions</h2><table><tr><th>Date</th><th>Description</th><th>Id</th></tr>'+recent+'</table></div>'+
    '<div class="panel"><h2>Tasks</h2>'+pretty(t)+'</div><div class="panel"><h2>Reconciliation</h2>'+pretty(r)+'</div>';
  }else if(panel==='home'){
   const h=await api('GET','/api/home?path='+p);const n=h.to_review;
   const s=h.snapshot;let html='<div class="stats">'+[['Cash and bank',s.cash],['Owed to you',s.receivable],['Overdue over 30 days',s.overdue],['You owe',s.payable]].map(c=>'<div class="stat">'+c[0]+'<b>'+esc(c[1])+'</b></div>').join('')+'</div><div class="panel lead"><div><h2>Bank transactions</h2><p>'+(n===null?'No bank transactions have been imported yet.':n?n+(n===1?' transaction':' transactions')+' to review. Choose a category and add '+(n===1?'it':'them')+' to the books.':'Every bank transaction is in the books.')+'</p></div><button class="primary" onclick="show(&quot;banking&quot;)">'+(n===null?'Import transactions':'Review bank transactions')+'</button></div><div class="home"><div>';
   for(const [title,steps] of WORKFLOW){const usable=steps.filter(s=>$('nav-'+s[1]));if(!usable.length)continue;html+='<section class="panel"><h2>'+esc(title)+'</h2><div class="flow">'+usable.map(s=>'<button class="tile" onclick="show('+hq(s[1])+')">'+(ICONS[s[0]]||'')+'<span>'+esc(s[0])+'</span></button>').join(title==='Company'?'':'<span aria-hidden="true">'+CHEVRON+'</span>')+'</div></section>';}
   html+='</div><div><section class="panel"><h2>Account balances</h2><table><tr><th>Account</th><th>Balance</th></tr>'+h.balances.map(b=>'<tr><td><button class="link" onclick="openRegister('+hq(b.id)+')">'+esc(b.name)+'</button></td><td>'+esc(num(b.balance))+'</td></tr>').join('')+'</table></section><section class="panel"><h2>Reminders</h2>'+(h.reminders.length?'<ul>'+h.reminders.map(r=>'<li>'+esc(r)+'</li>').join('')+'</ul>':'<p class="note">Nothing needs attention.</p>')+'</section></div></div>';
   const waiting=queued().filter(x=>x.path===state.path).length;
   if(waiting){html='<div class="panel lead"><div><h2>Entries waiting on this device</h2><p>'+waiting+(waiting===1?' entry was':' entries were')+' made without a connection and '+(waiting===1?'is':'are')+' not in the books yet.</p></div><button onclick="sendQueued()">Send waiting entries</button></div>'+html;}
   main.innerHTML=html;
   api('GET','/api/accounts?path='+p).then(a=>{keepOffline(a.choices);}).catch(()=>{});
  }else if(panel==='accounts'){
   const a=await api('GET','/api/accounts?path='+p);state.accounts=a;
   const closed=a.inactive||{};const every=!!state.showInactive;const groups=new Set(a.groups.map(g=>g.id));
   let html='<div class="panel"><div class="lead"><h2>Chart of accounts</h2><button class="primary" onclick="newAccount().then(id=>{if(id)show(&quot;accounts&quot;);})">New account</button></div><p><label><input type="checkbox" '+(every?'checked ':'')+'onchange="state.showInactive=this.checked;show(&quot;accounts&quot;)"> Show inactive accounts ('+Object.keys(closed).length+')</label></p><p id="acmsg" class="error"></p><table><tr><th>Name</th><th>Type</th><th>Status</th><th></th></tr>';
   const rows=Object.entries(a.names||{}).filter(([id])=>every||!(id in closed)).sort((x,y)=>(a.types[x[0]]+x[1]).localeCompare(a.types[y[0]]+y[1]));
   for(const [id,name] of rows){const off=id in closed;const group=groups.has(id);html+='<tr><td>'+(group?'<b>'+esc(name)+'</b>':'<button class="link" onclick="openRegister('+hq(id)+')">'+esc(name)+'</button>')+'</td><td>'+esc(a.types[id]||'')+'</td><td>'+(off?'Inactive'+(closed[id]?' as of '+esc(closed[id]):''):group?'Group':'Active')+'</td><td class="actions-cell"><button onclick="editAccount('+hq(id)+')">Edit</button> '+(group?'':'<button onclick="mergeAccount('+hq(id)+')">Merge</button> <button onclick="toggleAccount('+hq(id)+','+(off?'true':'false')+')">'+(off?'Make active':'Make inactive')+'</button> ')+'<button onclick="deleteAccount('+hq(id)+')">Delete</button></td></tr>';}
   html+='</table></div><div class="panel"><h2>Import chart of accounts (CSV: name, type, code, parent code, placeholder)</h2><div class="row"><div><label>Chart CSV file</label><input id="ac-file" type="file"></div></div><p><button onclick="importChart()">Import chart</button></p><p id="acimsg" class="error"></p></div>';
   main.innerHTML=html;
  }else if(panel==='register'){
   const accts=await api('GET','/api/accounts?path='+p);
   let opts='';for(const [id,name] of Object.entries(accts.names||{})){opts+='<option value="'+esc(id)+'">'+esc(name)+'</option>';}
   if(!opts){opts='<option value="">(no accounts)</option>';}
   main.innerHTML='<div class="panel"><h2>Register</h2><div class="row"><div><label>Account</label><select id="rg-acct">'+opts+'</select></div><div><label>From</label><input id="rg-start" type="date"></div><div><label>To</label><input id="rg-end" type="date"></div><div><label>Search</label><input id="rg-text"></div></div><p id="rg-cols">'+registerColumnChoices()+'</p><p><button class="primary" onclick="loadRegister()">Show register</button></p><div id="rg-out"></div></div>';
  }else if(panel==='journal'){
   const shown=state.journalRows||200;let accts,postings,offline='';
   try{accts=await api('GET','/api/accounts?path='+p);keepOffline(accts.choices);postings=await api('GET','/api/postings?path='+p+'&limit='+shown);}
   catch(e){if(!(e instanceof TypeError)||!state.offlineAccounts||state.offlineAccounts.path!==state.path)throw e;
    accts=state.offlineAccounts;postings={postings:[],total:0};offline='<p class="note" role="status">No connection to your computer. New entries are kept on this device until you send them.</p>';}
   let opts='';for(const c of accts.choices){opts+='<option value="'+esc(c.id)+'">'+esc(c.name)+'</option>';}opts+=NEW_ACCOUNT;
   let rows='';for(const x of (postings.postings||[])){rows+='<tr><td>'+esc(x.posted_on)+'</td><td>'+esc(x.description)+'</td><td>'+esc((x.splits||[]).map(s=>Array.isArray(s)?s[0]+' '+s[1]:(s.account_id+' '+s.value)).join(', '))+'</td><td>'+esc(x.native_transaction_id||'')+'</td><td><button onclick="editPosting('+hq(x.command_id)+','+hq(x.description)+','+hq(x.posted_on)+')">Edit</button> <button onclick="deletePosting('+hq(x.command_id)+','+hq(x.native_transaction_id||'')+','+hq(x.description)+','+hq(x.posted_on)+')">Delete</button> <button onclick="voidEntry('+hq(x.command_id)+','+hq(x.description)+',()=>show(&quot;journal&quot;))">Void</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>New journal entry</h2>'+offline+
    '<div class="row"><div><label>Date</label><input id="j-date" type="date"></div><div><label>Description</label><input id="j-desc"></div></div>'+
    '<div class="row"><div><label>Debit account</label><select id="j-debit" onchange="maybeNew(this)">'+opts+'</select></div><div><label>Debit amount</label><input id="j-damount" inputmode="decimal" placeholder="125.25"></div>'+
    '<div><label>Credit account</label><select id="j-credit" onchange="maybeNew(this)">'+opts+'</select></div><div><label>Credit amount</label><input id="j-camount" inputmode="decimal" placeholder="125.25"></div></div>'+
    '<p><button class="primary" onclick="postJournal()">Post entry</button></p><p id="jmsg" class="error"></p>'+(queued().length?'<p class="note">'+queued().length+' entry(s) waiting on this device. <button onclick="sendQueued()">Send waiting entries</button> <button onclick="dropQueued()">Discard</button></p>':'')+'</div>'+
    '<div class="panel"><h2>Saved postings</h2><table><tr><th>Date</th><th>Description</th><th>Splits</th><th>Native transaction</th><th></th></tr>'+rows+'</table>'+(postings.total>shown?'<p class="note">Showing the latest '+shown+' of '+postings.total+' entries.</p><p><button onclick="state.journalRows='+(shown+200)+';show(&quot;journal&quot;)">Show 200 more</button></p>':'')+'</div>';
  }else if(panel==='reports'){
   const glAccts=await api('GET','/api/reports/accounts?path='+p);
   let tagReports='';for(const t of await api('GET','/api/reports/tag-kinds?path='+p)){tagReports+='<option value="'+esc(t.kind)+'">'+esc(t.name)+'</option>';}
   let glopts='<option value="">(choose for general ledger)</option>';for(const a of glAccts){glopts+='<option value="'+esc(a.account_id)+'">'+esc(a.name)+'</option>';}
   let exp='';for(const fmt of ['csv','html','xlsx','pdf']){exp+=' <button onclick="exportReport('+hq(fmt)+')">Export '+esc(fmt.toUpperCase())+'</button>';}
   main.innerHTML='<div class="panel"><h2>Reports</h2><div class="row"><div><label>Report</label><select id="r-kind"><option value="profit_and_loss">Profit and loss</option><option value="balance_sheet">Balance sheet</option><option value="trial_balance">Trial balance</option><option value="general_ledger">General ledger</option><option value="general_ledger_all">General ledger, all accounts</option><option value="audit_trail">Audit trail</option><option value="account_list">Account list</option><option value="customer_contacts">Customer contact list</option><option value="vendor_contacts">Vendor contact list</option><option value="cash_flow">Cash flow</option><option value="by_customer">Sales by customer</option><option value="by_vendor">Purchases by vendor</option><option value="sales_by_item">Sales by item</option><option value="purchases_by_item">Purchases by item</option><option value="sales_by_rep">Sales by sales rep</option><option value="vendors_1099">1099 vendors and W-9s</option><option value="positive_pay">Positive pay (issued checks)</option><option value="profit_and_loss_vs_last_year">Profit and Loss vs Year Before</option><option value="balance_sheet_vs_last_year">Balance Sheet vs Year Before</option><option value="cash_basis_profit_and_loss">Profit and Loss, Cash Basis</option><option value="ar_aging">Accounts Receivable Aging</option><option value="ap_aging">Accounts Payable Aging</option><option value="open_invoices">Open Invoices</option><option value="open_bills">Unpaid Bills</option><option value="customer_statements">Customer Statements</option><option value="customer_statement">Statement for One Customer</option><option value="printed_invoice">Printed Invoice or Bill</option><option value="packing_slip">Packing Slip</option><option value="printed_order">Printed Estimate or Purchase Order</option><option value="inventory_valuation">Inventory Valuation</option><option value="reconciliation_report">Bank Reconciliation</option><option value="journal">Journal</option><option value="unemployment">State unemployment by quarter</option><option value="federal_deposits">Federal payroll deposits</option><option value="tip_credit">Employer tip credit (Form 8846)</option><option value="form_figures">Payroll form figures (941, 940, W-2)</option><option value="state_programs">State payroll programs by quarter</option><option value="state_wage_detail">State wage detail by quarter</option><option value="bank_duplicates">Possible duplicate bank lines</option><option value="sales_tax_figures">Sales tax source figures</option><option value="backup_withholding">Backup withholding (Form 945)</option><option value="by_job">Profit and loss by job</option><option value="by_project">Profit and loss by project</option><option value="by_class">Profit and loss by class</option><option value="by_department">Profit and loss by department</option><option value="by_location">Profit and loss by location</option><option value="by_fund">Profit and loss by fund</option><option value="by_custom">Profit and loss by custom field</option>'+tagReports+'</select></div><div><label>Columns</label><select id="r-columns"><option value="total">Total only</option><option value="percent">Total and percent</option><option value="year">Years</option><option value="quarter">Quarters</option><option value="month">Months</option></select></div><div><label>Dates</label><select id="r-period" onchange="choosePeriod(this.value)"><option value="">Custom</option><option value="this_month">This month</option><option value="last_month">Last month</option><option value="this_quarter">This quarter</option><option value="last_quarter">Last quarter</option><option value="this_year_to_date">This year to date</option><option value="this_year">This year</option><option value="last_year">Last year</option></select></div><div><label>Start</label><input id="r-start" type="date" onchange="customDates()" value="'+new Date().getFullYear()+'-01-01"></div><div><label>End</label><input id="r-end" type="date" onchange="customDates()" value="'+new Date().toLocaleDateString('en-CA')+'"></div><div><label>Account, customer or invoice</label><select id="r-account">'+glopts+'</select></div></div><div class="row"><div><label>Label</label><input id="r-label"></div><div><label>Formula (rows by name; columns c1, c2, total)</label><input id="r-formula" placeholder="c2 - c1"></div></div><p><button onclick="addCalc('+hq('rows')+')">Add row</button> <button onclick="addCalc('+hq('columns')+')">Add column</button> <button onclick="removeCalc()">Remove added</button></p><div class="row"><div><label>Template name</label><input id="r-template"></div><div><label>Saved templates</label><select id="r-templates"></select></div></div><p><button onclick="saveTemplate()">Save template</button> <button onclick="useTemplate()">Use template</button></p><p><button class="primary" onclick="runReport()">Run report</button>'+exp+'</p><p id="r-msg" class="error"></p><div id="r-out"></div></div>';
   state.calc={rows:[],columns:[]};fillTemplates().catch(e=>{$('r-msg').textContent=e.message;});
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
   let rows='';for(const l of d){rows+='<tr><td>'+esc(l.loan_id)+'</td><td>'+esc(l.name)+'</td><td>'+esc(l.principal)+'</td><td>'+esc(l.annual_rate)+'</td><td>'+esc(l.periods)+'</td><td>'+esc((LOAN_EVERY.find(x=>x[0]===l.payments_per_year)||[])[1])+'</td><td><button onclick="loanSchedule('+hq(l.loan_id)+')">Schedule</button> <button onclick="editLoan('+hq(l.loan_id)+')">Edit</button> <button onclick="deleteLoan('+hq(l.loan_id)+')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Loans</h2><table><tr><th>Id</th><th>Name</th><th>Principal</th><th>Annual rate</th><th>Payments</th><th>Paid</th><th></th></tr>'+rows+'</table></div><div id="l-out"></div>'+
    '<div class="panel"><h2>Add or edit loan</h2><div class="row"><div><label>Loan id</label><input id="l-id"></div><div><label>Name</label><input id="l-name"></div><div><label>Principal</label><input id="l-principal" inputmode="decimal"></div><div><label>Annual rate (0.05 = 5%)</label><input id="l-rate" inputmode="decimal"></div><div><label>Number of payments</label><input id="l-periods" inputmode="numeric"></div><div><label>Paid</label><select id="l-every">'+LOAN_EVERY.map(x=>'<option value="'+x[0]+'">'+esc(x[1])+'</option>').join('')+'</select></div><div><label>First payment date</label><input id="l-first" type="date"></div></div>'+
    '<p><button class="primary" onclick="saveLoan()">Save loan</button></p><p id="lmsg" class="error"></p></div>';
  }else if(panel==='banking'){
   const [st,accts]=await Promise.all([api('GET','/api/banking?path='+p),api('GET','/api/accounts?path='+p)]);
   const book=st.book;const all=book?book.lines:[];const open=all.filter(l=>l.status==='unmatched'||l.status==='categorised');const view=state.bankView||'open';
   const excluded=all.filter(l=>l.status==='excluded');const done=all.filter(l=>l.status==='matched'||l.status==='posted');const shownLines=view==='open'?open:view==='done'?done:view==='excluded'?excluded:all;state.accounts=accts;
   const bankId=book&&book.bank_account_id||'';const cats=chosen=>'<option value="">Choose a category</option>'+accts.choices.filter(c=>c.id!==bankId).map(c=>'<option value="'+esc(c.id)+'"'+(c.id===chosen?' selected':'')+'>'+esc(c.name)+'</option>').join('')+NEW_ACCOUNT;
   let lines='';
   for(const l of shownLines){const waiting=open.includes(l);const out=String(l.amount).startsWith('-');
    const pick=(waiting||l.status==='excluded')?'<input type="checkbox" class="pick" value="'+esc(l.provider_id)+'" data-status="'+l.status+'" aria-label="Select '+esc(l.description)+' '+esc(l.date)+'">':'';
    lines+='<tr><td>'+pick+'</td><td>'+esc(l.date)+'</td><td>'+esc(l.description)+'</td><td>'+esc(num(out?String(l.amount).slice(1):''))+'</td><td>'+esc(num(out?'':l.amount))+'</td><td>'+(waiting?'<select aria-label="Category for '+esc(l.description)+' '+esc(l.date)+'" data-line="'+esc(l.provider_id)+'" data-last="'+esc(l.category_account_id||'')+'" onchange="maybeNew(this,v=>keepCategory(this,v))">'+cats(l.category_account_id)+'</select>':l.status==='excluded'?'Excluded':l.status==='matched'?'Matched':esc(accts.names[l.category_account_id]||'In the books'))+'</td><td class="actions-cell">'+(waiting?'<button class="primary" onclick="addLine(this)">Add</button> <button onclick="matchLine('+hq(l.provider_id)+')">Match</button>'+(out?'':' <button onclick="netLine('+hq(l.provider_id)+')">Net of fee</button>')+' <button onclick="exclude(['+hq(l.provider_id)+'],true)">Exclude</button>':l.status==='excluded'?'<button onclick="exclude(['+hq(l.provider_id)+'],false)">Restore</button>':l.status==='matched'?'<button onclick="unmatchLine('+hq(l.provider_id)+')">Unmatch</button>':'')+'</td></tr>';}
   const ready=open.filter(l=>l.status==='categorised').length;const banks=accts.choices.filter(c=>['BANK','CASH','CREDIT','ASSET'].includes(c.type));
   const bankOpts=banks.map(c=>'<option value="'+esc(c.id)+'"'+(c.id===bankId?' selected':'')+'>'+esc(c.name)+'</option>').join('')+NEW_ACCOUNT;
   const watch=st.watch&&(st.watch.problem||st.watch.reconciled_changes)?'<p class="warning">'+esc(st.watch.problem||st.watch.reconciled_changes+' reconciled transaction(s) changed since the last reconciliation.')+'</p>':'';
   const editOpts=open.map(l=>'<option value="'+esc(l.provider_id)+'" data-date="'+esc(l.date)+'" data-desc="'+esc(l.description)+'" data-amount="'+esc(l.amount)+'">'+esc(l.date+' '+l.description+' ('+l.amount+')')+'</option>').join('');
   main.innerHTML='<div class="panel"><div class="lead"><h2>Bank transactions'+(bankId?': '+esc(accts.names[bankId]||''):'')+'</h2><button onclick="$(&quot;bk-file&quot;).focus();$(&quot;bk-file&quot;).scrollIntoView({block:&quot;center&quot;})">Import a file</button></div>'+watch+
    '<div class="actions" role="group" aria-label="Which lines to show">'+[['open','To review ('+open.length+')'],['done','In the books ('+done.length+')'],['excluded','Excluded ('+excluded.length+')'],['all','All']].map(v=>'<button aria-pressed="'+(v[0]===view)+'" onclick="state.bankView='+hq(v[0])+';show(&quot;banking&quot;)">'+esc(v[1])+'</button>').join('')+'<button onclick="addAll()"'+(ready?'':' disabled')+'>Add all with a category ('+ready+')</button><button onclick="flipSigns()"'+(open.length?'':' disabled')+'>Reverse signs</button></div>'+
    '<div class="row bulk"><div><label for="bk-bulk">Category for selected</label><select id="bk-bulk" onchange="maybeNew(this)">'+cats('')+'</select></div><button onclick="bulkCategory()">Set category</button><button onclick="exclude(picked(),true)">Exclude selected</button><button onclick="exclude(picked(),false)">Restore selected</button></div><p id="bk-lmsg" class="error"></p><table><tr><th><input type="checkbox" aria-label="Select all" onchange="document.querySelectorAll(&quot;.pick&quot;).forEach(b=>b.checked=this.checked)"></th><th>Date</th><th>Description</th><th>Spent</th><th>Received</th><th>Category</th><th></th></tr>'+lines+'</table></div>'+
    '<div class="panel"><h2>Edit a bank line</h2><p class="note">Correct the date, description or amount of a line that is not in the books yet. Spent money is negative; received money is positive. Matched and posted lines cannot be edited here.</p>'+
    (open.length?'<div class="row"><div><label>Line to edit</label><select id="bk-edit-line" onchange="bankEditPick()">'+editOpts+'</select></div><div><label>Date (YYYY-MM-DD)</label><input id="bk-edit-date" type="date"></div><div><label>Description</label><input id="bk-edit-desc"></div><div><label>Amount</label><input id="bk-edit-amt" inputmode="decimal"></div></div><p><button onclick="bankEditSave()">Save line</button></p>':'<p class="note">There are no bank lines to edit.</p>')+
    '<p id="bk-edit-msg" class="error"></p></div>'+
    '<div class="panel"><h2>Live bank feed (SimpleFIN)</h2><p id="bk-sfin-status" class="note">Checking SimpleFIN connection...</p><p class="note">Link with a one-time setup token from SimpleFIN Bridge. The access URL is kept on this computer only, not in the company file. You can also set AERA_SIMPLEFIN_ACCESS_URL on the server. A typed access URL is used for one sync only and is not saved.</p><div class="row"><div><label>SimpleFIN setup token (one-time)</label><input id="bk-setup-token" type="password" autocomplete="off"></div><div><label>SimpleFIN access URL (optional, one sync)</label><input id="bk-url" type="password" autocomplete="off"></div><div><label>Bank or card account</label><select id="bk-sync-acct" onchange="maybeNew(this)">'+bankOpts+'</select></div><div><label>Since date</label><input id="bk-since" type="date"></div></div><p><button onclick="bankSimpleFinLink()">Link SimpleFIN</button> <button onclick="bankSync()">Sync SimpleFIN</button> <button onclick="bankSimpleFinRevoke()">Remove saved credential</button></p><p id="bk-smsg" class="error"></p></div>'+
    '<div class="panel"><h2>Import bank statement (Excel, CSV, OFX, QFX, QIF or PDF)</h2><div class="row"><div><label>Bank or card account</label><select id="bk-acct" onchange="maybeNew(this)">'+bankOpts+'</select></div><div><label>File</label><input id="bk-file" type="file"></div></div><p><button class="primary" onclick="importBank()">Import</button></p><p class="note">For Excel and CSV you choose the header row and columns and see a preview before anything is saved.</p><p id="bk-imsg" class="error"></p></div>'+
    '<div class="panel"><h2>Reconcile</h2>'+
    '<div class="row"><div><label>Statement date</label><input id="bk-date" type="date"></div><div><label>Beginning balance</label><input id="bk-begin" inputmode="decimal"></div><div><label>Ending balance</label><input id="bk-end" inputmode="decimal"></div></div>'+
    '<p><button onclick="bankPreview()">Preview reconciliation</button> <button onclick="voidCheck()">Void a check</button></p><div id="bk-preview" class="data"></div><p><button class="primary" onclick="bankConfirm()">Confirm reconciliation</button> <button onclick="bankUndo()">Undo last reconciliation</button></p><p id="bk-msg" class="error"></p></div>';
   state.bankToken=null;
   if(open.length)bankEditPick();
   bankSimpleFinStatus();
  }else if(panel==='payroll'){
   const [runs,roles]=await Promise.all([api('GET','/api/payroll/runs?path='+p),api('GET','/api/payroll/roles?path='+p)]);
   let rows='';for(const r of runs){rows+='<tr><td>'+esc(r.run_id)+'</td><td>'+esc(r.pay_date)+'</td><td>'+esc(r.preparer)+'</td><td>'+esc(r.status)+'</td><td>'+esc(r.approver)+'</td><td>'+esc(r.journal_status)+'</td><td><button onclick="payrollApprove('+hq(r.run_id)+')">Approve</button> <button onclick="payrollPost('+hq(r.run_id)+')">Post</button></td></tr>';}
   let rrows='';for(const x of roles){rrows+='<tr><td>'+esc(x.key)+'</td><td>'+esc(x.label)+'</td><td>'+esc((x.types||[]).join(', '))+'</td><td>'+esc(x.account_name||'')+'</td><td>'+esc(x.status)+'</td></tr>';}
   main.innerHTML='<div class="panel"><div class="lead"><h2>Pay runs</h2><button class="primary" onclick="show(&quot;s:newpayrun&quot;)">New pay run</button></div><table><tr><th>Run</th><th>Pay date</th><th>Preparer</th><th>Status</th><th>Approver</th><th>Journal</th><th></th></tr>'+rows+'</table><p class="note">A preparer cannot approve their own run. Posting needs the native engine and the payroll account roles.</p><p id="pr-msg" class="error"></p></div>'+
    '<div class="panel"><h2>Payroll accounts</h2><table><tr><th>Role</th><th>Label</th><th>Allowed types</th><th>Account</th><th>Status</th></tr>'+rrows+'</table><p><button onclick="payrollCreate()">Create missing accounts</button></p></div>';
  }else if(panel==='taxes'){
   main.innerHTML='<div class="panel"><h2>Employer payroll tax estimate</h2><p class="note">Estimate only, from the saved draft table for one year. Not for filing. Nothing is saved.</p><div class="row"><div><label>Year</label><input id="tx-year" value="'+Math.min(Math.max(new Date().getFullYear(),2026),2027)+'" inputmode="numeric"></div><div><label>Wages per employee (comma separated)</label><input id="tx-wages" placeholder="60000, 45000"></div></div><p><button class="primary" onclick="taxEstimate()">Estimate</button></p><div id="tx-out" class="data"></div></div>';
  }else if(panel==='parties'){
   const d=(await api('GET','/api/parties?path='+p)).filter(x=>state.showInactiveParties||!x.inactive);state.parties=d;
   let rows='';for(const x of d){rows+='<tr><td>'+esc(x.id)+'</td><td>'+esc(x.name)+(x.inactive?' (inactive)':'')+'</td><td>'+esc(x.kind)+'</td><td>'+esc(x.email||'')+'</td><td><button onclick="editParty('+hq(x.id)+')">Edit</button> <button onclick="partyHistory('+hq(x.id)+')">History</button> <button onclick="mergeParty('+hq(x.id)+')">Merge</button> <button onclick="toggleParty('+hq(x.id)+','+x.inactive+')">'+(x.inactive?'Make active':'Make inactive')+'</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Customers and vendors</h2><p><label><input type="checkbox" '+(state.showInactiveParties?'checked ':'')+'onchange="state.showInactiveParties=this.checked;show(&quot;parties&quot;)"> Show inactive</label></p><table><tr><th>Id</th><th>Name</th><th>Kind</th><th>Email</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add or edit party</h2><div class="row"><div><label>Party id (edit only)</label><input id="p-id"></div><div><label>Kind</label><select id="p-kind"><option value="customer">customer</option><option value="vendor">vendor</option></select></div><div><label>Name</label><input id="p-name"></div><div><label>Email</label><input id="p-email"></div><div><label>Phone</label><input id="p-phone"></div><div><label>Address</label><input id="p-address"></div><div><label>Ship to (if different)</label><input id="p-ship_to"></div><div><label>Default terms</label><input id="p-default_terms"></div><div><label>Price level</label><input id="p-price_level"></div><div><label>Sales rep</label><input id="p-sales_rep"></div><div><label>1099 vendor (yes or no)</label><input id="p-form_1099"></div><div><label>W-9 received on (YYYY-MM-DD)</label><input id="p-w9_received"></div></div><p><button class="primary" onclick="saveParty()">Save party</button></p><p id="pmsg" class="error"></p></div>'+'<div class="panel"><h2>Import customers, vendors, items or unpaid invoices (CSV, or a QuickBooks .iif file)</h2><div class="row"><div><label>List file</label><input id="p-file" type="file"></div></div><p><button onclick="importParties()">Import list</button></p><p id="pimsg" class="error"></p></div>'+'<div class="panel"><h2>Party history</h2><div id="p-hist" class="data"></div></div>';
  }else if(panel==='documents'){
   const d=await api('GET','/api/documents?path='+p);
   let rows='';for(const x of d){rows+='<tr><td>'+esc(x.id)+'</td><td>'+esc(x.kind)+(x.reference?' (no. '+esc(x.reference)+')':'')+'</td><td>'+esc(x.party_id)+'</td><td>'+esc(x.total)+'</td><td>'+esc(x.balance)+'</td><td>'+esc(x.posted_on)+'</td><td>'+esc(x.status)+'</td><td>'+esc(x.ledger)+'</td><td><button onclick="postDocument('+hq(x.id)+')">Post</button></td></tr>';}
   const parties=await api('GET','/api/parties?active=1&path='+p);
   let popts='';for(const x of parties){popts+='<option value="'+esc(x.id)+'">'+esc(x.name)+' ('+esc(x.kind)+')</option>';}
   main.innerHTML='<div class="panel"><h2>Invoices and bills</h2><table><tr><th>Id</th><th>Kind</th><th>Party</th><th>Total</th><th>Balance</th><th>Date</th><th>Status</th><th>Ledger</th><th></th></tr>'+rows+'</table><p id="doc-msg" class="error"></p></div>'+
    '<div class="panel"><h2>New document</h2><div class="row"><div><label>Kind</label><select id="doc-kind"><option value="AR">AR invoice</option><option value="AP">AP bill</option></select></div><div><label>Party</label><select id="doc-party">'+popts+'</select></div><div><label>Amount</label><input id="doc-amt" inputmode="decimal"></div><div><label>Date</label><input id="doc-date" type="date"></div><div><label>Bill number from the vendor (optional)</label><input id="doc-ref"></div></div><p><button class="primary" onclick="createDoc()">Save document</button></p></div>'+'<div class="panel"><h2>Payment, deposit and deposit correction</h2><div class="row"><div><label>Document id</label><input id="pm-doc"></div><div><label>Payment amount</label><input id="pm-amt" inputmode="decimal"></div><div><label>Payment id (to post)</label><input id="pm-id"></div><div><label>Date</label><input id="pm-date" type="date"></div></div><p><button onclick="recordPayment()">Record payment</button> <button onclick="postPayment()">Post payment</button></p><div class="row"><div><label>Returned line=quantity</label><input id="pm-ret" placeholder="1=2"></div><div><label>Liability account for tax withheld</label><input id="pm-bw"></div></div><p><button onclick="returnItems()">Return items (uses document id and date)</button> <button onclick="payBackup()">Pay bill with 24% backup withholding</button></p><div class="row"><div><label>Party id (deposit)</label><input id="dp-party"></div><div><label>Gross</label><input id="dp-gross" inputmode="decimal"></div><div><label>Merchant fee</label><input id="dp-fee" inputmode="decimal" value="0"></div><div><label>Date</label><input id="dp-date" type="date"></div><div><label>Deposit id</label><input id="dp-id"></div></div><p><button onclick="recordDeposit()">Record deposit</button> <button onclick="postDeposit()">Post deposit</button> <button onclick="previewCorrection()">Preview deposit correction</button> <button onclick="correctDeposit()">Correct deposit to gross</button></p><p class="note">Deposit correction needs a reason and the native engine; it reverses a needs-review net deposit and records it again on the gross basis.</p><p id="pm-msg" class="error"></p><div id="dp-plan" class="data"></div></div>';
  }else if(panel==='budgets'){
   const d=await api('GET','/api/budgets?path='+p);
   let rows='';for(const b of d){rows+='<tr><td>'+esc(b.name)+'</td><td>'+esc(b.version)+'</td><td>'+esc(b.created_by)+'</td><td>'+esc(b.reason)+'</td><td>'+esc(b.lines)+'</td><td><button onclick="showVariance('+hq(b.name)+','+hq(b.version)+')">Variance</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Budgets</h2><table><tr><th>Name</th><th>Version</th><th>By</th><th>Reason</th><th>Lines</th><th></th></tr>'+rows+'</table></div><div class="panel"><h2>Save budget</h2><div class="row"><div><label>Name</label><input id="bg-name"></div><div><label>Reason</label><input id="bg-reason"></div></div><div><label>Rows: one per line as account name, period (YYYY-MM), amount (income and expense as positive amounts)</label><textarea id="bg-rows" rows="3" style="width:100%"></textarea></div><p><button class="primary" onclick="saveBudget()">Save budget</button></p><div class="row"><div><label>Or start from the actuals of year</label><input id="bg-year" inputmode="numeric"></div><div><label>Change in percent</label><input id="bg-pct" inputmode="decimal" value="0"></div></div><p><button onclick="fillBudget()">Fill the rows above from actuals</button></p><p id="bg-msg" class="error"></p></div>'+'<div class="panel"><h2>Budget variance</h2><div id="bv-out" class="data"></div></div>';
  }else if(panel==='attachments'){
   const posts=await api('GET','/api/postings?path='+p);
   const atts=await api('GET','/api/attachments?path='+p);
   let rows='';for(const a of atts){rows+='<tr><td>'+esc(a.transaction_id)+'</td><td>'+esc(a.file_name)+'</td><td>'+esc(a.size)+'</td><td>'+esc(a.sha256.slice(0,12))+'</td><td><button onclick="downloadAttachment('+hq(a.attachment_id)+')">Save</button> <button onclick="deleteAttachment('+hq(a.attachment_id)+')">Delete</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Attachments</h2><table><tr><th>Transaction</th><th>File</th><th>Bytes</th><th>SHA-256</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Read a receipt</h2><p class="note">Text recognition proposes the vendor, date and total. Nothing is saved; check each field.</p><div class="row"><div><label for="rc-file">Picture or PDF</label><input id="rc-file" type="file" accept="image/*,.pdf"></div></div><p><button onclick="readReceipt()">Read</button></p><p id="rc-out" role="status"></p></div>'+
    '<div class="panel"><h2>Add attachment</h2><div class="row"><div><label>Transaction id</label><input id="at-tx"></div><div><label>File</label><input id="at-file" type="file"></div></div><p><button class="primary" onclick="addAttachment()">Upload</button></p><p id="atmsg" class="error"></p><p class="note">Saved postings: '+esc((posts.postings||[]).map(x=>x.command_id+' '+x.posted_on+' '+x.description).join(' | '))+'</p></div>';
  }else if(panel==='backups'){
   const sch=await api('GET','/api/backup/schedule?path='+p);
   main.innerHTML='<div class="panel"><h2>Backup schedule</h2><div class="row"><div><label>External folder</label><input id="b-folder" value="'+esc(sch.external_folder||'')+'"></div><div><label>Keep</label><input id="b-keep" value="'+esc(sch.keep||30)+'"></div><div><label>Interval days</label><input id="b-days" value="'+esc(sch.interval_days||7)+'"></div></div><p><button class="primary" onclick="saveSchedule()">Save schedule</button> <button onclick="runBackup(true)">Back up now</button> <button onclick="runBackup(false)">Run if due</button></p><p class="note">Last backup: '+esc(sch.last_backup||'never')+'</p><p id="bmsg" class="error"></p></div>'+'<div class="panel"><h2>Backup folders and restore</h2><div class="row"><div><label>Backups root folder</label><input id="br-root" value="'+esc(sch.external_folder||'')+'"></div><div><label>Restore to new company file (.aera)</label><input id="br-dest"></div><div><label>Backup folder to restore</label><input id="br-folder"></div></div><p><button onclick="listBackupRoot()">List backups</button> <button onclick="restoreBackup()">Restore to new file</button></p><p id="br-msg" class="error"></p><div id="br-out" class="data"></div></div>';
  }else if(panel==='ai'){
   const props=await api('GET','/api/ai/proposals?path='+p);const ais=await api('GET','/api/ai/settings?path='+p);
   let prows='';for(const x of props.slice().reverse()){prows+='<tr><td>'+esc(x.action)+'</td><td>'+pretty(x.params)+'</td><td>'+esc(x.reason)+'</td><td>'+esc(x.status+(x.result?': '+x.result:''))+'</td><td>'+(x.status==='pending'?'<button onclick="decideAi('+hq(x.id)+',true)">Approve</button> <button onclick="decideAi('+hq(x.id)+',false)">Reject</button>':'')+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Proposed actions</h2><p class="note">Nothing happens until you approve it.</p><table><tr><th>Action</th><th>Details</th><th>Why</th><th>Status</th><th></th></tr>'+prows+'</table></div>'+
   '<div class="panel"><h2>Model server</h2><p class="note">Admins choose it. With a server on another computer, account and customer names are sent to it. Empty uses the server setting.</p><div class="row"><div><label for="ai-url">Server address</label><input id="ai-url" value="'+esc(ais.url||'')+'" placeholder="http://127.0.0.1:11434"></div><div><label for="ai-model">Model</label><input id="ai-model" value="'+esc(ais.model||'')+'" placeholder="llama3.2"></div></div><p><button onclick="saveAiServer()">Save</button> <button onclick="checkAiServer()">Check server</button></p><p id="ai-smsg" role="status"></p></div>'+
   '<div class="panel"><h2>Bookkeeper assistant</h2><p class="note">Optional local AI (Ollama). Proposals only; nothing is posted.</p><p><label><input type="checkbox" id="ai-use"> Use the model server</label></p><div class="row"><div><label>Question</label><input id="ai-q"></div></div><p><button class="primary" onclick="askAi()">Ask</button></p><div id="ai-out" class="data"></div></div>'+
    '<div class="panel"><h2>Categorise bank lines</h2><div class="row"><div><label>One bank line per row: date, description, amount</label><textarea id="ai-lines" rows="4" placeholder="2026-03-04, Office Depot, -42.10"></textarea></div></div><p><button class="primary" onclick="categorizeAi()">Propose accounts</button></p><div id="ai-proposal" class="data"></div></div>';
  }else if(panel==='benchmarks'){
   const d=await api('GET','/api/benchmarks?path='+p);
   let rows='';for(const b of d){rows+='<tr><td>'+esc(b.metric)+'</td><td>'+esc(b.value)+'</td><td>'+esc(b.unit)+'</td><td>'+esc(b.source)+'</td><td>'+esc(b.as_of)+'</td><td>'+esc(b.limits)+'</td></tr>';}
   main.innerHTML='<div class="panel"><h2>Benchmarks (caller supplied)</h2><table><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Source</th><th>As of</th><th>Limits</th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add benchmark</h2><div class="row"><div><label>Metric</label><input id="bm-metric"></div><div><label>Value</label><input id="bm-value"></div><div><label>Unit</label><input id="bm-unit" value="USD"></div><div><label>Source</label><input id="bm-source"></div><div><label>As of</label><input id="bm-asof" placeholder="YYYY-MM-DD"></div><div><label>Limits</label><input id="bm-limits"></div></div><p><button class="primary" onclick="saveBenchmark()">Save benchmark</button></p><p id="bmmsg" class="error"></p></div>';
  }else if(panel==='company'){
   const c=await api('GET','/api/company?path='+p);
   const me=await api('GET','/api/me?path='+p);
   state.encrypted=!!c.encrypted;
   main.innerHTML='<div class="panel"><h2>Company</h2><table><tr><th>Name</th><td>'+esc((c.metadata||{}).name||'')+'</td></tr><tr><th>Company id</th><td>'+esc((c.metadata||{}).company_id||'')+'</td></tr><tr><th>Revision</th><td>'+esc(c.generation)+'</td></tr><tr><th>Closed through</th><td>'+esc(c.closed_through||'not closed')+'</td></tr><tr><th>Signed in as</th><td>'+esc(me.user.username+' ('+me.user.role+')')+'</td></tr><tr><th>File encryption</th><td>'+(c.encrypted?'On (company password set)':'Off: plaintext on disk')+'</td></tr><tr><th>Aera version</th><td>'+esc(c.version||'')+'</td></tr></table></div><div class="panel"><h2>Appearance</h2><div class="row"><div><label>Theme</label><select id="theme" onchange="setTheme(this.value)"><option value="system">Same as device</option><option value="light">Light</option><option value="dark">Dark</option></select></div><div><label>Accent colour</label><input id="accent" type="color" onchange="setAccent(this.value)"></div></div><p><button onclick="resetAccent()">Use the default accent</button></p></div><div class="panel"><h2>Company details</h2>'+pretty(c.metadata)+'</div>'+
    '<div class="panel"><h2>Change company password</h2><div class="row"><div><label>New company password (encrypted companies)</label><input id="cp-new" type="password"></div></div><p><button onclick="changeCompanyPassword()">Change password</button></p><p id="cpmsg" class="error"></p></div>';
   try{$('theme').value=localStorage.getItem('aera-theme')||'system';$('accent').value=localStorage.getItem('aera-accent')||'#1d4ed8';}catch(e){}
  }else if(panel==='users'){
   const d=await api('GET','/api/users?path='+p);
   let rows='';for(const u of d){rows+='<tr><td>'+esc(u.username)+'</td><td>'+esc(u.role)+'</td><td>'+esc(u.active?'yes':'no')+'</td><td><button onclick="setUserRole('+hq(u.username)+')">Set role</button> <button onclick="setUserActive('+hq(u.username)+','+(u.active?'false':'true')+')">'+(u.active?'Deactivate':'Activate')+'</button></td></tr>';}
   main.innerHTML='<div class="panel"><h2>Users</h2><table><tr><th>Username</th><th>Role</th><th>Active</th><th></th></tr>'+rows+'</table></div>'+
    '<div class="panel"><h2>Add user</h2><div class="row"><div><label>Username</label><input id="u-name"></div><div><label>Password (8+ characters)</label><input id="u-pass" type="password"></div><div><label>Role</label><select id="u-role"><option value="user">user</option><option value="manager">manager</option><option value="admin">admin</option></select></div></div><p><button class="primary" onclick="addUser()">Add user</button></p><p id="umsg" class="error"></p></div>'+
    '<div class="panel"><h2>Change company password</h2><div class="row"><div><label>New company password (encrypted companies)</label><input id="cp-new" type="password"></div></div><p><button onclick="changeCompanyPassword()">Change password</button></p><p id="cpmsg" class="error"></p></div>';
  }
  if(switching&&state.panel===panel)putBack(panel);
 }catch(e){main.innerHTML='<div class="panel"><h2>This screen could not be opened</h2><p class="error">'+(e instanceof TypeError?'There is no connection to the computer running Aera.':esc(e.message))+'</p><p><button onclick="show(state.panel)">Try again</button>'+(e instanceof TypeError&&state.offlineAccounts?' <button onclick="show(&quot;journal&quot;)">Write an entry to send later</button>':'')+'</p></div>';}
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
  if(e instanceof TypeError){saveQueue(queued().concat([entry]));await show('journal');$('jmsg').textContent='No connection. Saved on this device; use Send waiting entries when you are back.';}
  else{$('jmsg').textContent=e.message;}
 }
}
async function sendQueued(){
 const left=[];let problem='';const all=queued();
 for(let i=0;i<all.length;i++){const entry=all[i];
  if(entry.path!==state.path){left.push(entry);continue;}
  try{if(entry.kind==='screen'){const {kind,title,label,saved_at,...request}=entry;await api('POST','/api/screen',request);}else{await api('POST','/api/postings',entry);}}
  catch(e){left.push(entry);problem=(entry.kind==='screen'?entry.title+', '+entry.label:entry.posted_on+' '+entry.description)+': '+e.message;if(e instanceof TypeError){problem='There is still no connection.';left.push(...all.slice(i+1));break;}}
 }
 saveQueue(left);
 if(problem){toast('Not sent. '+problem);}
 show('journal');
}
async function dropQueued(){if(await ask('Discard waiting entries?','Every entry waiting on this device is removed. They were never posted.',[],'Discard',true)){saveQueue([]);show('journal');}}
function calcQuery(){const c=state.calc;return c&&(c.rows.length||c.columns.length)?'&calc='+encodeURIComponent(JSON.stringify(c)):'';}
async function addCalc(axis){
 const label=$('r-label').value.trim(),formula=$('r-formula').value.trim();
 if(!label||!formula){$('r-msg').textContent='A calculated row or column needs a label and a formula.';return;}
 state.calc=state.calc||{rows:[],columns:[]};
 if(state.calc.rows.concat(state.calc.columns).some(x=>x[0]===label)){$('r-msg').textContent='That label is already used.';return;}
 state.calc[axis].push([label,formula]);
 if(!await runReport()){const why=$('r-out').textContent;state.calc[axis].pop();await runReport();$('r-msg').textContent=why;}
}
async function removeCalc(){state.calc={rows:[],columns:[]};await runReport();}
async function fillTemplates(){
 state.templates=await api('GET','/api/reports/templates?path='+encodeURIComponent(state.path));
 $('r-templates').innerHTML=state.templates.map((t,i)=>'<option value="'+i+'">'+esc(t.name)+'</option>').join('');
}
async function saveTemplate(){
 try{await api('POST','/api/reports/templates',{path:state.path,name:$('r-template').value,kind:$('r-kind').value,columns:$('r-columns').value,calc:state.calc||{}});$('r-msg').textContent='';await fillTemplates();toast('Template saved.');}catch(e){$('r-msg').textContent=e.message;}
}
async function useTemplate(){
 const t=(state.templates||[])[$('r-templates').value];if(!t){$('r-msg').textContent='No saved template to use.';return;}
 $('r-kind').value=t.kind;$('r-columns').value=t.columns;$('r-template').value=t.name;state.calc={rows:t.calc.rows.slice(),columns:t.calc.columns.slice()};await runReport();
}
async function runReport(){
 $('r-msg').textContent='';
 try{
  let url='/api/reports?path='+encodeURIComponent(state.path)+'&columns='+$('r-columns').value+'&kind='+$('r-kind').value+'&start='+$('r-start').value+'&end='+$('r-end').value;
  if($('r-account').value){url+='&account='+encodeURIComponent($('r-account').value);}
  url+=calcQuery();
  const d=await api('GET',url);
  if(!d.rows||!d.rows.length){$('r-out').innerHTML='<p class="note">'+esc(d.reason||d.message||'No data.')+'</p>';return d.state!=='unavailable';}
  let html='<h3>'+esc(d.title)+'</h3><table>';for(let i=0;i<d.rows.length;i++){html+='<tr>';for(const cell of d.rows[i]){html+=(i===0?'<th>':'<td>')+esc(cell)+(i===0?'</th>':'</td>');}html+='</tr>';}
  $('r-out').innerHTML=html+'</table>';
  $('r-out').querySelectorAll('tr').forEach((tr,i)=>{const entry=i&&(d.entries||{})[(d.ids||[])[i]];if(!entry)return;const cell=tr.querySelectorAll('td')[1];const b=document.createElement('button');b.textContent=entry.description||'Entry';b.className='link';b.title='Show the whole entry';b.onclick=()=>ask(entry.posted_on+' '+entry.description,entry.lines.map(x=>x[0]+': '+x[1]).join('; '),[],'Close');cell.replaceChildren(b);});
  for(const cell of $('r-out').querySelectorAll('td')){const docs=(d.documents||{})[cell.textContent.trim()];if(docs){const b=document.createElement('button');b.textContent=cell.textContent;b.className='link';b.title=d.kind==='by_customer'?'Show the invoices':'Show the bills';b.onclick=()=>ask(cell.textContent.trim(),docs.map(x=>x.posted_on+' '+x.id+': total '+x.total+', credits '+x.credits+', paid '+x.paid+', open '+x.open).join('; '),[],'Close');cell.replaceChildren(b);}}
  const ledgers=new Map([...$('r-account').options].filter(o=>o.value&&!/^(cust|doc):/.test(o.value)).map(o=>[o.textContent.trim(),o.value]));
  for(const cell of $('r-out').querySelectorAll('td')){const id=ledgers.get(cell.textContent.trim());if(id){const b=document.createElement('button');b.textContent=cell.textContent;b.className='link';b.title='Open the ledger';b.onclick=()=>{$('r-kind').value='general_ledger';$('r-columns').value='total';$('r-account').value=id;runReport();};cell.replaceChildren(b);}}
  if(/^by_(job|project|class|department|location|fund|custom|tag[0-9]+)$/.test(d.kind)){const head=d.rows[0];
   $('r-out').querySelectorAll('tr').forEach((tr,i)=>{if(i===0)return;const r=d.rows[i];
    tr.querySelectorAll('td').forEach((td,c)=>{if(c<2||c>=head.length-1-((state.calc||{}).columns||[]).length||!r[c]||Number(String(r[c]).replace(/,/g,''))===0)return;
     const b=document.createElement('button');b.textContent=r[c];b.className='link';b.title='Show the entries';
     b.onclick=async()=>{try{const t=await api('GET','/api/reports/tag-entries?path='+encodeURIComponent(state.path)+'&kind='+d.kind+'&start='+$('r-start').value+'&end='+$('r-end').value+'&value='+encodeURIComponent(head[c])+'&account='+encodeURIComponent(r[1]));ask(head[c]+': '+r[1],(t.text||'No entries.').split(String.fromCharCode(10)).join('; '),[],'Close');}catch(e){toast(e.message);}};
     td.replaceChildren(b);});});}
 }catch(e){$('r-out').innerHTML='<p class="error">'+esc(e.message)+'</p>';return false;}
 return true;
}
async function deletePosting(commandId,nativeId,description,postedOn){
 const got=await ask('Delete this transaction?','The deletion and its reason stay in the history.',[{name:'reason',label:'Reason'},{name:'override',label:'Delete even if it is reconciled',type:'checkbox'}],'Delete',true); if(!got){return;}
 const reason=got.reason,override=got.override;
 try{await api('POST','/api/postings/delete',{path:state.path,command_id:commandId,transaction_id:nativeId,reason:reason,override_reconciled:override,was:{description,posted_on:postedOn}});show('journal');}catch(e){toast(e.message);}
}
async function createDoc(){
 try{
  await api('POST','/api/documents',{path:state.path,kind:$('doc-kind').value,party_id:$('doc-party').value,amount:$('doc-amt').value,posted_on:$('doc-date').value,reference:$('doc-ref').value});
  show('documents');
 }catch(e){$('doc-msg').textContent=e.message;}
}
async function postDocument(id){
 try{await api('POST','/api/documents/post',{path:state.path,action:'document',doc_id:id});show('documents');}catch(e){$('doc-msg').textContent=e.message;}
}
async function showVariance(name,version){
 try{
  const d=await api('GET','/api/budgets/variance?path='+encodeURIComponent(state.path)+'&name='+encodeURIComponent(name)+'&version='+encodeURIComponent(version));
  $('bv-out').innerHTML=pretty(d);
 }catch(e){$('bv-out').textContent=e.message;}
}
async function readReceipt(){
 try{
  const f=$('rc-file').files[0];if(!f){throw new Error('Choose a receipt first.');}
  const bytes=new Uint8Array(await f.arrayBuffer());let bin='';for(let i=0;i<bytes.length;i++){bin+=String.fromCharCode(bytes[i]);}
  const d=await api('POST','/api/ocr/receipt',{path:state.path,file_name:f.name,data_b64:btoa(bin)});
  $('rc-out').textContent='Vendor: '+(d.vendor||'not found')+'. Date: '+(d.date||'not found')+'. Total: '+(d.total||'not found')+'. How sure: '+Math.round(d.confidence*100)+'%. '+d.notes.join(' ');
 }catch(e){$('rc-out').textContent=e.message;}
}
async function downloadAttachment(id){
 try{
  const d=await api('GET','/api/attachments/content?path='+encodeURIComponent(state.path)+'&attachment_id='+encodeURIComponent(id));
  saveFile(d.record.file_name,d.data_b64);
 }catch(e){toast(e.message);}
}
function picked(){return [...document.querySelectorAll('.pick:checked')].map(b=>b.value);}
async function exclude(ids,out){
 const want=ids.filter(id=>{const b=[...document.querySelectorAll('.pick')].find(x=>x.value===id);return !b||(b.dataset.status==='excluded')!==out;});
 if(!want.length){$('bk-lmsg').textContent=out?'Tick the transactions to exclude first.':'Tick excluded transactions first (open the Excluded list).';return;}
 try{await api('POST','/api/banking/exclude',{path:state.path,provider_ids:want,excluded:out});await show('banking');toast((out?'Excluded ':'Restored ')+want.length+'.');}catch(e){$('bk-lmsg').textContent=e.message;}
}
async function bulkCategory(){
 const ids=picked(),account=$('bk-bulk').value;
 if(!ids.length||!account||account==='+new'){$('bk-lmsg').textContent='Tick transactions and choose a category first.';return;}
 try{for(const id of ids){const box=document.querySelector('select[data-line="'+CSS.escape(id)+'"]');if(box){await api('POST','/api/banking/categorise',{path:state.path,provider_id:id,account_id:account});}}await show('banking');toast('Category set. Use Add all with a category to enter them.');}catch(e){$('bk-lmsg').textContent=e.message;}
}
/* Any CSV or Excel layout: pick the header row and columns, look at the result, then import. */
async function chooseColumns(body,name){
 const file={path:state.path,filename:name,data_b64:body.data_b64};
 let look=await api('POST','/api/banking/table',file),headerRow=look.header_row,cols=look.columns,dayFirst=false;
 for(;;){
  const rowNames=look.rows.map((r,i)=>[String(i),'Row '+(i+1)+': '+r.filter(x=>x).slice(0,5).join(' | ').slice(0,60)]);
  const options=[['','(none)'],...look.rows[headerRow].map((h,i)=>[String(i),h||'Column '+(i+1)])];
  const value=k=>cols[k]===null||cols[k]===undefined?'':String(cols[k]);
  const got=await ask('Choose what to import','Pick the row with the column names, then the columns.',[{name:'header',label:'Header row',options:rowNames,value:String(headerRow)},{name:'date',label:'Date',options,value:value('date')},{name:'description',label:'Description',options,value:value('description')},{name:'amount',label:'Amount (one column)',options,value:value('amount')},{name:'spent',label:'Money out (if separate)',options,value:value('spent')},{name:'received',label:'Money in (if separate)',options,value:value('received')},{name:'day_first',label:'Dates are day/month/year',type:'checkbox',value:dayFirst}],'Preview');
  if(!got)return false;
  if(Number(got.header)!==headerRow){headerRow=Number(got.header);const h=look.rows[headerRow].map(x=>x.toLowerCase());const find=(...w)=>{const i=h.findIndex(x=>w.some(y=>x.includes(y)));return i<0?null:i;};cols={date:find('date','posted'),description:find('description','payee','memo','detail','name'),amount:find('amount'),spent:find('debit','withdrawal','spent'),received:find('credit','deposit','received')};continue;}
  cols={};for(const k of ['date','description','amount','spent','received']){cols[k]=got[k]===''?null:Number(got[k]);}dayFirst=!!got.day_first;
  let result;try{result=await api('POST','/api/banking/table',{...file,header_row:headerRow,columns:cols,day_first:dayFirst});}catch(e){await ask('That did not work',e.message,[],'Change the columns');continue;}
  const shown=result.lines.map(l=>l[0]+'   '+l[1]+'   '+l[2]).join('\\n');
  const skipped=result.skipped_count?'\\n\\n'+result.skipped_count+' row(s) will be skipped: '+result.skipped.map(x=>'row '+x[0]+' '+x[1]).slice(0,5).join('; '):'';
  if(!result.count){await ask('Nothing to import','No row had a date and an amount.'+skipped,[],'Change the columns');continue;}
  if(await ask(result.count+' transaction(s) ready',shown+(result.count>result.lines.length?'\\n...':'')+skipped,[],'Looks right')){
   body.data_b64=result.data_b64;body.filename=name.replace(/[.][^.]+$/,'')+'.csv';body.fmt='csv';body.mapping={name:'bank-file',fields:{date:'date',amount:'amount',payee:'payee'}};return true;}
  return false;
 }
}
async function importBank(){
 try{
  const f=$('bk-file').files[0]; if(!f){throw new Error('Choose a statement file first.');}
  const buf=await f.arrayBuffer(); let bin=''; const bytes=new Uint8Array(buf); for(let i=0;i<bytes.length;i++){bin+=String.fromCharCode(bytes[i]);}
  const body={path:state.path,bank_account_id:$('bk-acct').value,filename:f.name,data_b64:btoa(bin)};
  if(/[.](csv|txt|tsv|xlsx|xlsm)$/i.test(f.name)){
   if(!await chooseColumns(body,f.name))return;
  }
  if(/[.]pdf$/i.test(f.name)){const got=await ask('PDF statement','Aera reads each line that starts with a date and ends with an amount. Scanned pages are read with text recognition, so check every line.',[{name:'year',label:'Year of the statement',value:String(new Date().getFullYear())},{name:'opening',label:'Opening balance (optional check)',value:''},{name:'closing',label:'Closing balance (optional check)',value:''}],'Continue');if(!got)return;body.mapping={year:got.year,opening:got.opening,closing:got.closing};}
 const advice=await api('POST','/api/banking/advice',body);const warn=advice.reversed&&!advice.remembered;
  const got=await ask('Import '+f.name,warn?'Warning: this credit card file lists charges as positive amounts, so purchases would look like payments. Reversing the signs is recommended.':'Money in should be positive and money out negative.',[{name:'reverse',label:'Reverse all signs (positive becomes negative, negative becomes positive)',type:'checkbox',value:advice.remembered===null?advice.reversed:advice.remembered}],'Import');if(!got)return;
  const d=await api('POST','/api/banking/import',{...body,reverse:got.reverse});
  state.bankView='open';await show('banking');toast('Imported '+d.added+' new transaction(s); '+d.duplicates+' already known.');
 }catch(e){$('bk-imsg').textContent=e.message;}
}
async function keepCategory(box,id){
 if(!id)return;
 try{await api('POST','/api/banking/categorise',{path:state.path,provider_id:box.dataset.line,account_id:id});box.dataset.last=id;}catch(e){box.value=box.dataset.last||'';$('bk-lmsg').textContent=e.message;}
}
async function addLine(button){
 const box=button.closest('tr').querySelector('select');
 if(!box.value||box.value==='+new'){$('bk-lmsg').textContent='Choose a category for this transaction first.';box.focus();return;}
 try{await api('POST','/api/banking/add',{path:state.path,provider_id:box.dataset.line,account_id:box.value});await show('banking');toast('Added to the books.');}catch(e){$('bk-lmsg').textContent=e.message;}
}
async function addAll(){
 const rows=[...document.querySelectorAll('select[data-line]')].filter(b=>b.value&&b.value!=='+new').map(b=>[b.dataset.line,b.value]);
 if(!rows.length){$('bk-lmsg').textContent='Choose categories under To review first.';return;}
 if(!await ask('Add '+rows.length+' transaction(s) to the books?','Each one is added with the category shown.',[],'Add all'))return;
 let added=0;
 try{for(const [id,account] of rows){await api('POST','/api/banking/add',{path:state.path,provider_id:id,account_id:account});added++;}await show('banking');toast('Added '+added+' transaction(s).');}
 catch(e){await show('banking');$('bk-lmsg').textContent='Added '+added+'. Stopped: '+e.message;}
}
async function flipSigns(){
 if(!await ask('Reverse the signs?','Money in becomes money out, and the other way round, for every line still to review. Later imports into this account are reversed the same way.',[],'Reverse signs'))return;
 try{const d=await api('POST','/api/banking/reverse',{path:state.path});await show('banking');toast('Reversed '+d.reversed+' transaction(s).');}catch(e){$('bk-lmsg').textContent=e.message;}
}
async function netLine(id){
 try{
  const list=((state.accounts||{}).choices||[]).map(c=>[c.id,c.name]);
  const got=await ask('Deposit net of fee','The bank gets this line, the fee goes to the expense account and the clearing account is credited the full amount.',[{name:'gross',label:'Gross receipts in this deposit'},{name:'clearing',label:'Clearing account (undeposited funds)',options:list},{name:'fee',label:'Merchant fee expense',options:list}],'Post');if(!got)return;
  await api('POST','/api/banking/net-of-fee',{path:state.path,provider_id:id,gross:got.gross,clearing:got.clearing,fee:got.fee});show('banking');
 }catch(e){$('bk-lmsg').textContent=e.message;}
}
function customDates(){$('r-period').value='';}
async function choosePeriod(key){
 if(!key)return;
 try{const d=await api('GET','/api/reports/period?path='+encodeURIComponent(state.path)+'&key='+key);$('r-start').value=d.start;$('r-end').value=d.end;await runReport();}catch(e){$('r-msg').textContent=e.message;}
}
async function unmatchLine(id){
 try{await api('POST','/api/banking/unmatch',{path:state.path,provider_id:id});await show('banking');toast('Unmatched. The entry stays in the books.');}catch(e){$('bk-lmsg').textContent=e.message;}
}
async function matchLine(id){
 try{
  const p=encodeURIComponent(state.path);const [st,all]=await Promise.all([api('GET','/api/banking?path='+p),api('GET','/api/postings?path='+p)]);
  const line=st.book.lines.find(l=>l.provider_id===id);const used=new Set(st.book.lines.map(l=>l.command_id));
  const found=all.postings.filter(x=>x.posted_on===line.date&&!used.has(x.command_id)&&x.splits.some(s=>s[0]===st.book.bank_account_id&&Number(s[1])===Number(line.amount)));
  if(!found.length){$('bk-lmsg').textContent='Nothing in the books has the same date and amount for this account.';return;}
  const got=await ask('Match to an entry','No new entry is made.',[{name:'entry',label:'Entry already in the books',options:found.map(x=>[x.command_id,x.posted_on+' '+x.description])}],'Match');if(!got)return;
  await api('POST','/api/banking/match',{path:state.path,provider_id:id,command_id:got.entry});show('banking');
 }catch(e){$('bk-lmsg').textContent=e.message;}
}
async function bankUndo(){
 if(!await ask('Undo the last reconciliation?','Its transactions wait for a statement again. You can reconcile the statement afterwards.',[],'Undo reconciliation'))return;
 try{const d=await api('POST','/api/banking/reconcile-undo',{path:state.path});await show('banking');toast('Reconciliation of '+d.statement_date+' undone.');}catch(e){$('bk-msg').textContent=e.message;}
}
async function bankPreview(){
 try{
  const d=await api('POST','/api/banking/reconcile-preview',{path:state.path,statement_date:$('bk-date').value,beginning:$('bk-begin').value,ending:$('bk-end').value});
  state.bankToken=d.token; $('bk-preview').textContent=(d.review||[]).join('\\n');
 }catch(e){$('bk-preview').textContent=e.message;state.bankToken=null;}
}
async function bankConfirm(){
 if(!state.bankToken){$('bk-msg').textContent='Preview the reconciliation first.';return;}
 if(!await ask('Save this reconciliation?','It uses the adjusted beginning balance shown.',[],'Save reconciliation')){return;}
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
  $('tx-out').innerHTML=pretty(d);
 }catch(e){$('tx-out').textContent=e.message;}
}
async function setUserRole(username){
 const got=await ask('Change role','New role for '+username+'.',[{name:'role',label:'Role',options:['user','manager','admin']}],'Change role'); if(!got){return;}const role=got.role;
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
 if(!await ask('Delete this asset?','This cannot be undone.',[],'Delete',true)){return;}
 try{await api('POST','/api/assets/delete',{path:state.path,asset_id:id});show('assets');}catch(e){toast(e.message);}
}
async function saveLoan(){
 try{
  await api('POST','/api/loans',{path:state.path,loan_id:$('l-id').value,name:$('l-name').value,principal:$('l-principal').value,annual_rate:$('l-rate').value,periods:Number($('l-periods').value),payments_per_year:Number($('l-every').value),first_payment:$('l-first').value});
  show('loans');
 }catch(e){$('lmsg').textContent=e.message;}
}
const LOAN_EVERY=[[12, "Monthly"], [24, "Twice a month"], [26, "Every two weeks"], [52, "Weekly"], [6, "Every two months"], [4, "Quarterly"], [2, "Twice a year"], [1, "Yearly"]];
async function loanSchedule(id){
 try{
  const rows=await api('GET','/api/loans/schedule?path='+encodeURIComponent(state.path)+'&loan_id='+encodeURIComponent(id));const loan=state.loans.find(l=>l.loan_id===id);
  $('l-out').innerHTML='<div class="panel"><h2>'+esc(loan.name)+': payments</h2><table><tr><th>No.</th><th>Due</th><th>Payment</th><th>Interest</th><th>Principal</th><th>Balance</th><th></th></tr>'+rows.map(r=>'<tr><td>'+r.number+'</td><td>'+esc(r.due||'-')+'</td><td>'+esc(r.payment)+'</td><td>'+esc(r.interest)+'</td><td>'+esc(r.principal)+'</td><td>'+esc(r.balance)+'</td><td>'+(r.posted?'In the books':'<button onclick="payLoan('+hq(id)+','+r.number+','+hq(r.due)+')">Record payment</button>')+'</td></tr>').join('')+'</table></div>';
  $('l-out').scrollIntoView();
 }catch(e){toast(e.message);}
}
async function payLoan(id,number,due){
 try{
  const a=await loadAccounts();const of=(...k)=>a.choices.filter(c=>k.includes(c.type)).map(c=>[c.id,c.name]);const like=(list,word)=>(list.find(x=>x[1].toLowerCase().includes(word))||[''])[0];const pick=list=>[['','Choose an account']].concat(list);
  const owed=of('LIABILITY'),cost=of('EXPENSE'),from=of('BANK','CASH','CREDIT');
  const got=await ask('Record payment '+number,'The payment is split between the loan and its interest as the schedule shows.',[{name:'on',label:'Date paid',type:'date',value:due||new Date().toLocaleDateString('en-CA')},{name:'loan',label:'Loan account',options:pick(owed),value:like(owed,'loan')},{name:'interest',label:'Interest account',options:pick(cost),value:like(cost,'interest')},{name:'paid',label:'Paid from',options:pick(from),value:(a.choices.find(c=>c.type==='BANK')||{id:''}).id}],'Record payment');if(!got)return;
  await api('POST','/api/loans/payment',{path:state.path,loan_id:id,number:number,loan_account:got.loan,interest_account:got.interest,paid_from:got.paid,posted_on:got.on});await loanSchedule(id);toast('Payment recorded.');
 }catch(e){toast(e.message);}
}
async function deleteLoan(id){
 if(!await ask('Delete this loan?','This cannot be undone.',[],'Delete',true)){return;}
 try{await api('POST','/api/loans/delete',{path:state.path,loan_id:id});show('loans');}catch(e){toast(e.message);}
}
async function addUser(){
 try{
  await api('POST','/api/users',{path:state.path,username:$('u-name').value,password:$('u-pass').value,role:$('u-role').value});
  show('users');
 }catch(e){$('umsg').textContent=e.message;}
}
const PARTY_FIELDS=['name','email','phone','address','ship_to','default_terms','price_level','sales_rep','form_1099','w9_received'];
async function saveParty(){
 try{
  const body={path:state.path,party_id:$('p-id').value||undefined,was:state.partyWas&&state.partyWas.id===$('p-id').value?state.partyWas.was:undefined,kind:$('p-kind').value};
  for(const k of PARTY_FIELDS){body[k]=$('p-'+k).value;}
  await api('POST','/api/parties',body);
  show('parties');
 }catch(e){$('pmsg').textContent=e.message;}
}
async function editParty(id){
 const x=(state.parties||[]).find(y=>y.id===id);if(!x){return;}
 const was={};for(const k of PARTY_FIELDS){was[k]=x[k]||'';$('p-'+k).value=was[k];}
 state.partyWas={id,was};$('p-id').value=id;$('p-kind').value=x.kind;
}
async function partyHistory(id){
 try{const d=await api('GET','/api/parties/history?path='+encodeURIComponent(state.path)+'&party_id='+encodeURIComponent(id)); $('p-hist').innerHTML=pretty(d);}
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
const WORKFLOW=[['Vendors',[['Purchase orders','s:orders'],['Enter bills','documents'],['Pay bills','documents']]],['Customers',[['Estimates','s:orders'],['Create invoices','documents'],['Receive payments','documents']]],['Employees',[['Employees','s:employees'],['Pay employees','s:newpayrun'],['Payroll tax forms','s:taxforms']]],['Banking',[['Review bank lines','banking'],['Register','register'],['Write checks','s:checks']]],['Company',[['Chart of accounts','accounts'],['Reports','reports'],['Close checklist','s:close']]]];
const ACCOUNT_TYPES=[['EXPENSE','Expense'],['INCOME','Income'],['BANK','Bank'],['CREDIT','Credit card'],['CASH','Cash'],['ASSET','Other asset'],['RECEIVABLE','Accounts receivable'],['LIABILITY','Other liability'],['PAYABLE','Accounts payable'],['EQUITY','Equity']];
const NEW_ACCOUNT='<option value="+new">+ Add new account...</option>';
const SECTION={BANK:'ASSET',CASH:'ASSET',RECEIVABLE:'ASSET',CREDIT:'LIABILITY',PAYABLE:'LIABILITY'};
const FAMILIES=[['ASSET','BANK','CASH'],['LIABILITY','CREDIT'],['RECEIVABLE'],['PAYABLE'],['EQUITY'],['INCOME'],['EXPENSE']];
async function loadAccounts(){state.accounts=await api('GET','/api/accounts?path='+encodeURIComponent(state.path));return state.accounts;}
/* Name and type are enough; the group follows the type. Returns the new account id, or null. */
async function newAccount(kind){
 let values={name:'',type:kind||'EXPENSE',code:''},problem='';
 for(;;){
  const got=await ask('New account',problem||'It is placed in the matching group of your chart.',[{name:'name',label:'Name',value:values.name},{name:'type',label:'Type',options:ACCOUNT_TYPES,value:values.type},{name:'code',label:'Code (optional)',optional:true,value:values.code}],'Add account');
  if(!got)return null;values=got;
  try{
   const a=await loadAccounts();const section=SECTION[got.type]||got.type;const group=a.groups.find(g=>(SECTION[g.type]||g.type)===section)||a.groups[0];
   const d=await api('POST','/api/accounts',{path:state.path,action:'create',name:got.name,account_type:got.type,code:got.code,parent_id:group.id});
   await loadAccounts();return d.account_id;
  }catch(e){problem=e.message;}
 }
}
/* An account box whose last entry adds a new account without leaving the form. */
async function maybeNew(box,done){
 if(box.value!=='+new'){if(done)done(box.value);return;}
 box.value=box.dataset.last||'';const id=await newAccount();if(!id)return;
 for(const other of document.querySelectorAll('select')){const last=[...other.options].find(o=>o.value==='+new');if(last)last.before(new Option(state.accounts.names[id],id));}
 box.value=id;if(done)done(id);
}
async function openRegister(id){await show('register');$('rg-acct').value=id;loadRegister();}
async function editAccount(id){
 const a=state.accounts;const saved=((a.chart||{}).accounts||[]).find(x=>x.account_id===id)||{};
 const got=await ask('Edit account','',[{name:'name',label:'Name',value:a.names[id]},{name:'code',label:'Code (optional)',optional:true,value:saved.code},{name:'parent',label:'Group',options:a.groups.filter(g=>g.id!==id).map(g=>[g.id,g.name]),value:saved.parent_id}],'Save');if(!got)return;
 try{await api('POST','/api/accounts',{path:state.path,action:'edit',account_id:id,name:got.name,code:got.code,parent_id:got.parent});show('accounts');}catch(e){$('acmsg').textContent=e.message;}
}
async function mergeAccount(id){
 const a=state.accounts;const family=FAMILIES.find(f=>f.includes(a.types[id]))||[];const into=a.choices.filter(c=>c.id!==id&&family.includes(c.type)).map(c=>[c.id,c.name]);
 if(!into.length){$('acmsg').textContent='There is no other active account of this kind to merge into.';return;}
 const got=await ask('Merge '+a.names[id],'Every transaction, bank feed, rule and budget moves to the account you choose, and '+a.names[id]+' is removed. This cannot be undone.',[{name:'target',label:'Merge into',options:into}],'Merge accounts',true);if(!got)return;
 try{await api('POST','/api/accounts',{path:state.path,action:'merge',account_id:id,target_id:got.target});await show('accounts');toast('Accounts merged.');}catch(e){$('acmsg').textContent=e.message;}
}
async function toggleAccount(id,active){
 try{
  let close='';
  if(!active){
   const c=await api('GET','/api/accounts/closing?path='+encodeURIComponent(state.path)+'&account_id='+encodeURIComponent(id));
   const equity=(state.accounts.choices.find(x=>/equity/i.test(x.name))||{}).id||'';
   const got=await ask('Make '+state.accounts.names[id]+' inactive',c.needs_closing?'It still has a balance of '+c.balance+'. Aera can move it to another account on '+c.last+', the date of its last transaction.':'It stays in reports but is no longer offered when you enter transactions.',c.needs_closing?[{name:'close',label:'Move the balance to',options:[['','Leave the balance where it is']].concat(state.accounts.choices.filter(x=>x.id!==id).map(x=>[x.id,x.name])),value:equity}]:[],'Make inactive');
   if(!got)return;close=got.close||'';
  }
  await api('POST','/api/accounts',{path:state.path,action:active?'activate':'deactivate',account_id:id,close_to:close});show('accounts');
 }catch(e){$('acmsg').textContent=e.message;}
}
async function mergeParty(id){
 try{
  const all=await api('GET','/api/parties?path='+encodeURIComponent(state.path));const from=all.find(x=>x.id===id);const into=all.filter(x=>x.id!==id&&x.kind===from.kind&&!x.inactive).map(x=>[x.id,x.name]);
  if(!into.length){toast('There is no other active '+from.kind+' to merge into.');return;}
  const got=await ask('Merge '+from.name,'Every document, payment and deposit moves to the '+from.kind+' you choose, and '+from.name+' is removed. This cannot be undone.',[{name:'target',label:'Merge into',options:into}],'Merge',true);if(!got)return;
  await api('POST','/api/parties/merge',{path:state.path,party_id:id,target_id:got.target});await show('parties');toast('Merged.');
 }catch(e){toast(e.message);}
}
async function toggleParty(id,active){try{await api('POST','/api/parties/active',{path:state.path,party_id:id,active:active});show('parties');}catch(e){toast(e.message);}}
async function deleteAccount(id){
 if(!await ask('Delete this account?','Account '+id+'. An account with entries is refused.',[],'Delete',true)){return;}
 try{await api('POST','/api/accounts',{path:state.path,action:'delete',account_id:id}); show('accounts');}catch(e){$('acmsg').textContent=e.message;}
}
async function saveLogo(remove){
 try{
  let data='';
  if(!remove){const f=$('lg-file').files[0]; if(!f){throw new Error('Choose a picture first.');}
   const bytes=new Uint8Array(await f.arrayBuffer());let s='';for(const b of bytes){s+=String.fromCharCode(b);}data=btoa(s);}
  await api('POST','/api/logo',{path:state.path,content_b64:data});
  $('lg-msg').textContent='';toast(remove?'Logo removed.':'Logo saved.');
 }catch(e){$('lg-msg').textContent=e.message;}
}
async function importTaxora(){
 const say=t=>{$('tx-msg').textContent=t;};
 try{
  const f=$('tx-file').files[0];if(!f){throw new Error('Choose the file first.');}
  const body={path:state.path,content:await f.text()};
  const d=await api('POST','/api/taxora/preview',body);
  if(!await ask('Post these adjustments?',state.company+': '+d.text,[],'Post adjustments')){return;}
  const out=await api('POST','/api/taxora/import',{path:state.path,proposals:d.proposals,approved:true});
  say(out.results.length+' adjustment(s) are in the books.');
 }catch(e){say(e.message);}
}
async function importParties(){
 try{
  const f=$('p-file').files[0]; if(!f){throw new Error('Choose a CSV or IIF file first.');}
  const d=await api('POST','/api/parties/import',{path:state.path,text:await f.text()});
  await show('parties'); toast('Added '+d.added+', already there '+d.skipped+'.');
 }catch(e){$('pimsg').textContent=e.message;}
}
async function importChart(){
 try{
  const f=$('ac-file').files[0]; if(!f){throw new Error('Choose a chart CSV file first.');}
  const text=await f.text();
  const d=await api('POST','/api/accounts/import',{path:state.path,csv_text:text});
  $('acimsg').textContent='Imported '+d.imported+' account(s).'; show('accounts');
 }catch(e){$('acimsg').textContent=e.message;}
}
async function voidEntry(commandId,description,again){
 const got=await ask('Void '+description,'A reversing entry dated today is added. The original is kept.',[{name:'reason',label:'Reason'}],'Void',true);if(!got)return;
 try{await api('POST','/api/postings/void',{path:state.path,command_id:commandId,reason:got.reason});await again();toast('Voided.');}catch(e){toast(e.message);}
}
async function voidCheck(){
 try{const d=await api('GET','/api/checks?path='+encodeURIComponent(state.path));const open=d.checks.filter(c=>String(c[4]).toLowerCase()==='issued');
  if(!open.length){$('bk-msg').textContent='There are no outstanding checks to void.';return;}
  const got=await ask('Void a check','For a check that will never clear.',[{name:'number',label:'Check',options:open.map(c=>[String(c[0]),c[0]+'  '+c[1]+'  '+c[2]+'  '+c[3]])},{name:'reason',label:'Reason'}],'Void check',true);if(!got)return;
  await api('POST','/api/checks/void',{path:state.path,number:got.number,reason:got.reason});toast('Check '+got.number+' voided.');}catch(e){$('bk-msg').textContent=e.message;}
}
const REGISTER_HIDEABLE=['Transfer','Balance'];
function hiddenColumns(){try{const v=JSON.parse(localStorage.getItem('aera.registerHidden')||'[]');return Array.isArray(v)?v:[];}catch(e){return [];}}
const REGISTER_COLUMNS=['Date','Description','Transfer','Deposit','Withdrawal','Balance'];
function registerOrder(){try{const v=JSON.parse(localStorage.getItem('aera.registerOrder')||'[]');if(Array.isArray(v)&&v.length===REGISTER_COLUMNS.length&&REGISTER_COLUMNS.every(c=>v.includes(c)))return v;}catch(e){}return REGISTER_COLUMNS.slice();}
function registerWidths(){try{const v=JSON.parse(localStorage.getItem('aera.registerWidths')||'{}');return v&&typeof v==='object'?v:{};}catch(e){return {};}}
function registerColumnChoices(){const off=hiddenColumns(),order=registerOrder();return 'Columns: '+order.map((c,i)=>'<span style="display:inline-block;margin-right:14px">'+(REGISTER_HIDEABLE.includes(c)?'<label><input type="checkbox" '+(off.includes(c)?'':'checked')+' onchange="showColumn('+hq(c)+',this.checked)"> '+esc(c)+'</label>':esc(c))+' <button class="link" aria-label="Move '+esc(c)+' left"'+(i?'':' disabled')+' onclick="moveColumn('+hq(c)+',-1)">&lt;</button><button class="link" aria-label="Move '+esc(c)+' right"'+(i<order.length-1?'':' disabled')+' onclick="moveColumn('+hq(c)+',1)">&gt;</button></span>').join('')+' <button class="link" onclick="resetColumns()">Standard columns</button>';}
function moveColumn(name,step){const order=registerOrder(),i=order.indexOf(name),j=i+step;if(i<0||j<0||j>=order.length)return;[order[i],order[j]]=[order[j],order[i]];try{localStorage.setItem('aera.registerOrder',JSON.stringify(order));}catch(e){}refreshRegisterChoices();}
function resetColumns(){try{['aera.registerOrder','aera.registerWidths','aera.registerHidden'].forEach(k=>localStorage.removeItem(k));}catch(e){}refreshRegisterChoices();}
function refreshRegisterChoices(){const box=$('rg-cols');if(box)box.innerHTML=registerColumnChoices();if($('rg-out')&&$('rg-out').innerHTML)loadRegister();}
function showColumn(name,visible){const off=hiddenColumns().filter(c=>c!==name);if(!visible)off.push(name);try{localStorage.setItem('aera.registerHidden',JSON.stringify(off));}catch(e){}if($('rg-out').innerHTML)loadRegister();}
async function loadRegister(){
 try{
  const q='path='+encodeURIComponent(state.path)+'&account_id='+encodeURIComponent($('rg-acct').value)+'&start='+encodeURIComponent($('rg-start').value)+'&end='+encodeURIComponent($('rg-end').value)+'&text='+encodeURIComponent($('rg-text').value);
  const d=await api('GET','/api/register?'+q);
  const off=hiddenColumns(),cols=registerOrder().filter(c=>!off.includes(c)),widths=registerWidths();
  const value=(c,r)=>c==='Date'?esc(r.posted_on):c==='Description'?esc(r.description):c==='Transfer'?esc(r.transfer):c==='Deposit'?esc(num(r.deposit||'')):c==='Withdrawal'?esc(num(r.withdrawal||'')):esc(num(r.balance));
  let html='<p class="note">Brought forward: '+esc(d.brought_forward)+'</p><p class="note">Drag the edge of a heading to change its width.</p><table class="register"><tr>'+cols.map(c=>'<th data-col="'+esc(c)+'" style="resize:horizontal;overflow:hidden'+(widths[c]?';width:'+Number(widths[c])+'px':'')+'">'+esc(c)+'</th>').join('')+'<th></th></tr>';
  for(const r of d.rows){html+='<tr>'+cols.map(c=>'<td>'+value(c,r)+'</td>').join('')+'<td><button onclick="voidEntry('+hq(r.command_id)+','+hq(r.description)+',loadRegister)">Void</button></td></tr>';}
  $('rg-out').innerHTML=html+'</table>';
  if(window.ResizeObserver){const saving=new ResizeObserver(list=>{const w=registerWidths();for(const e of list){const c=e.target.dataset.col;if(c&&e.target.offsetWidth)w[c]=e.target.offsetWidth;}try{localStorage.setItem('aera.registerWidths',JSON.stringify(w));}catch(err){}});$('rg-out').querySelectorAll('th[data-col]').forEach(th=>saving.observe(th));}
 }catch(e){$('rg-out').innerHTML='<p class="error">'+esc(e.message)+'</p>';}
}
async function editPosting(commandId,description,postedOn){
 const got=await ask('Edit transaction','',[{name:'desc',label:'Description',value:description},{name:'day',label:'Date',type:'date',value:postedOn},{name:'reason',label:'Reason for this change'}],'Save change'); if(!got){return;}
 const desc=got.desc,day=got.day,reason=got.reason;
 try{await api('POST','/api/postings/edit',{path:state.path,command_id:commandId,description:desc,posted_on:day,reason:reason,was:{description,posted_on:postedOn}}); show('journal');}catch(e){toast(e.message);}
}
async function returnItems(){
 try{await api('POST','/api/documents/return',{path:state.path,doc_id:$('pm-doc').value,lines:$('pm-ret').value,posted_on:$('pm-date').value}); show('documents');}catch(e){$('pm-msg').textContent=e.message;}
}
async function payBackup(){
 try{await api('POST','/api/documents/backup-payment',{path:state.path,doc_id:$('pm-doc').value,amount:$('pm-amt').value,posted_on:$('pm-date').value,account:$('pm-bw').value}); show('documents');}catch(e){$('pm-msg').textContent=e.message;}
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
 try{const d=await api('POST','/api/documents/deposit-correction/preview',{path:state.path,deposit_id:$('dp-id').value}); $('dp-plan').innerHTML=pretty(d);}catch(e){$('dp-plan').textContent=e.message;}
}
async function correctDeposit(){
 const got=await ask('Correct this deposit?','It is reversed and recorded again on the gross basis.',[{name:'reason',label:'Reason'}],'Correct deposit'); if(!got){return;}
 const reason=got.reason;
 try{const d=await api('POST','/api/documents/deposit-correction',{path:state.path,deposit_id:$('dp-id').value,reason:reason}); $('dp-plan').innerHTML=pretty(d);}catch(e){$('dp-plan').textContent=e.message;}
}
async function fillBudget(){
 try{const d=await api('GET','/api/budgets/from-actuals?path='+encodeURIComponent(state.path)+'&year='+encodeURIComponent($('bg-year').value)+'&percent='+encodeURIComponent($('bg-pct').value));
  $('bg-rows').value=d.map(r=>r.join(', ')).join(String.fromCharCode(10));$('bg-msg').textContent='';}catch(e){$('bg-msg').textContent=e.message;}
}
async function saveBudget(){
 try{
  const rows=[];
  for(const line of $('bg-rows').value.split(String.fromCharCode(10))){
   if(!line.trim()){continue;}
   const parts=line.split(',').map(x=>x.trim());
   const amount=parts.length>2?parts.pop():'';const period=parts.length>1?parts.pop():'';
   rows.push({account:parts.join(', '),period:period,amount:amount});
  }
  await api('POST','/api/budgets',{path:state.path,name:$('bg-name').value,reason:$('bg-reason').value,rows:rows});
  show('budgets');
 }catch(e){$('bg-msg').textContent=e.message;}
}
async function listBackupRoot(){
 try{const d=await api('GET','/api/backups/list?path='+encodeURIComponent(state.path)+'&root='+encodeURIComponent($('br-root').value)); $('br-out').innerHTML=pretty(d);}catch(e){$('br-out').textContent=e.message;}
}
async function restoreBackup(){
 try{const d=await api('POST','/api/backup/restore',{path:state.path,folder:$('br-folder').value,destination:$('br-dest').value}); $('br-msg').textContent='Restored to '+(d.path||d.destination||'the new file');}catch(e){$('br-msg').textContent=e.message;}
}
function renderSimpleFin(d){
 const c=d.credential||{}; let t=c.connected?('Connected to '+(c.host||'SimpleFIN')+' using '+(c.source==='environment'?'the server environment variable':'the credential saved on this computer')+'.'):'No SimpleFIN credential is linked yet.';
 if(c.needs_relink){t+=' Needs re-link: '+(c.error||'the saved credential was rejected')+'.';}else if(c.error){t+=' '+c.error;}
 const l=d.last_sync; if(l){t+=' Last sync '+(l.ok?'succeeded':'failed')+' at '+(l.last_attempt_at||'unknown time')+(l.error?' ('+l.error+')':'')+'.';}
 const el=$('bk-sfin-status'); if(el){el.textContent=t;}
}
async function bankSimpleFinStatus(){
 try{const d=await api('GET','/api/banking/simplefin?path='+encodeURIComponent(state.path)); renderSimpleFin(d);}catch(e){const el=$('bk-sfin-status'); if(el){el.textContent=e.message;}}
}
async function bankSimpleFinLink(){
 try{const tok=$('bk-setup-token').value.trim(); if(!tok){throw new Error('Paste a SimpleFIN setup token first.');} const d=await api('POST','/api/banking/simplefin/connect',{path:state.path,setup_token:tok}); $('bk-setup-token').value=''; renderSimpleFin(d); $('bk-smsg').textContent='Linked. The access URL is saved on this computer, not in the company file.';}catch(e){$('bk-smsg').textContent=e.message;}
}
async function bankSimpleFinRevoke(){
 try{const d=await api('POST','/api/banking/simplefin/revoke',{path:state.path}); renderSimpleFin({credential:d.credential}); $('bk-smsg').textContent='Saved SimpleFIN credential removed.';}catch(e){$('bk-smsg').textContent=e.message;}
}
function bankEditPick(){
 const sel=$('bk-edit-line'); if(!sel)return; const o=sel.selectedOptions[0]; if(!o)return;
 $('bk-edit-date').value=o.dataset.date||''; $('bk-edit-desc').value=o.dataset.desc||''; $('bk-edit-amt').value=o.dataset.amount||'';
}
async function bankEditSave(){
 const sel=$('bk-edit-line'); const id=sel?sel.value:''; if(!id){$('bk-edit-msg').textContent='Select a line first.';return;}
 try{await api('POST','/api/banking/edit',{path:state.path,provider_id:id,date:$('bk-edit-date').value,description:$('bk-edit-desc').value,amount:$('bk-edit-amt').value});show('banking');}
 catch(e){$('bk-edit-msg').textContent=e.message;}
}
async function bankSync(){
 try{const d=await api('POST','/api/banking/sync',{path:state.path,access_url:$('bk-url').value,bank_account_id:$('bk-sync-acct').value,since:$('bk-since').value}); $('bk-smsg').innerHTML=pretty(d); show('banking');}catch(e){$('bk-smsg').textContent=e.message;}
}
async function exportReport(fmt){
 try{
  let url='/api/reports/export?path='+encodeURIComponent(state.path)+'&columns='+$('r-columns').value+'&kind='+$('r-kind').value+'&start='+$('r-start').value+'&end='+$('r-end').value+'&format='+fmt;
  if($('r-account').value){url+='&account='+encodeURIComponent($('r-account').value);}
  url+=calcQuery();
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
 $('l-id').value=l.loan_id; $('l-name').value=l.name||''; $('l-principal').value=l.principal||''; $('l-rate').value=l.annual_rate||''; $('l-periods').value=l.periods||''; $('l-every').value=l.payments_per_year; $('l-first').value=l.first_payment||''; $('l-name').focus();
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
 if(!await ask('Delete this attachment?','This cannot be undone.',[],'Delete',true)){return;}
 try{await api('POST','/api/attachments/delete',{path:state.path,attachment_id:id});show('attachments');}catch(e){toast(e.message);}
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
  $('bmsg').innerHTML=pretty(d);
 }catch(e){$('bmsg').textContent=e.message;}
}
async function saveAiServer(){try{await api('POST','/api/ai/settings',{path:state.path,url:$('ai-url').value,model:$('ai-model').value});$('ai-smsg').textContent='Saved.';}catch(e){$('ai-smsg').textContent=e.message;}}
async function checkAiServer(){try{const d=await api('POST','/api/ai/check',{path:state.path});$('ai-smsg').textContent=d.message;}catch(e){$('ai-smsg').textContent=e.message;}}
async function askAi(){
 try{
  const d=await api('POST','/api/ai/ask',{path:state.path,question:$('ai-q').value,use_llm:$('ai-use').checked});
  $('ai-out').innerHTML=pretty(d);
 }catch(e){$('ai-out').textContent=e.message;}
}
async function decideAi(id,approve){
 if(approve&&!await ask('Carry out this action?','It is done in your books as soon as you approve.',[],'Approve'))return;
 try{await api('POST','/api/ai/decide',{path:state.path,id:id,approve:approve});}catch(e){toast(e.message);}
 show('ai');
}
async function categorizeAi(){
 try{
  const lines=$('ai-lines').value.split(String.fromCharCode(10)).filter(x=>x.trim()).map(x=>{const f=x.split(',').map(y=>y.trim());if(f.length<3){throw new Error('Each row needs a date, description and amount: '+x);}return {date:f[0],description:f.slice(1,-1).join(', '),amount:f[f.length-1]};});
  const d=await api('POST','/api/ai/categorize',{path:state.path,lines:lines,use_llm:$('ai-use').checked});
  $('ai-proposal').innerHTML=pretty(d);
 }catch(e){$('ai-proposal').textContent=e.message;}
}
async function saveBenchmark(){
 try{
  await api('POST','/api/benchmarks',{path:state.path,metric:$('bm-metric').value,value:$('bm-value').value,unit:$('bm-unit').value,source:$('bm-source').value,as_of:$('bm-asof').value,limits:$('bm-limits').value});
  show('benchmarks');
 }catch(e){$('bmmsg').textContent=e.message;}
}
(function(){let s=null;try{s=window.opener&&window.opener.aeraSession&&window.opener.aeraSession();}catch(e){}if(s){Object.assign(state,s);openCompany();}else{loadCompanies();}})();
</script></body></html>"""
_STEP_ICONS = {"Purchase orders": "order", "Enter bills": "bill", "Pay bills": "pay", "Estimates": "order",
               "Create invoices": "invoice", "Receive payments": "receive", "Employees": "person",
               "Pay employees": "pay", "Payroll tax forms": "form", "Review bank lines": "bank",
               "Register": "register", "Write checks": "check", "Chart of accounts": "accounts",
               "Reports": "report", "Close checklist": "close"}
_WEB_KEYS = {"checks": "s:checks", "transactions": "register"}
INDEX_HTML = INDEX_HTML.replace("/*TOOLBAR*/[]", json.dumps(
    [[label, _WEB_KEYS.get(key, key), icons.svg(art)] for label, key, art in icons.TOOLBAR])).replace(
    "/*ICONS*/{}", json.dumps({label: icons.svg(art, size=32) for label, art in _STEP_ICONS.items()}))



def _screen_request_done(ws, request_id):
    """True when a screen action with this id was already done: a form sent from a phone that lost its
    connection may be sent again, and must not post twice."""
    from aera.company_records import load_state
    return request_id in (load_state(CompanyStore(ws.path)).get("screen_requests") or [])


def _remember_screen_request(ws, request_id):
    from aera.company_records import update_group

    def keep(done):
        done = [x for x in (done or []) if x != request_id][-499:] + [request_id]
        return done, None
    update_group(CompanyStore(ws.path), "screen_requests", list, keep)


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

    def _write_flags(self, session, body):
        """Validated override flags for a posting edit or delete. Any true override needs the override
        permission (admin only); a caller-supplied flag never bypasses the role check."""
        flags = {}
        for key in ("override_reconciled", "override_linked_documents"):
            value = body.get(key, False)
            if type(value) is not bool:
                raise ApiError(400, f"{key} must be true or false")
            flags[key] = value
        if flags["override_reconciled"] or flags["override_linked_documents"]:
            self._require(session, "override")
        return flags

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

    @staticmethod
    def _still(was, now, what):
        """Refuse a change made from an old copy. was: the values the person was looking at, or None if not sent."""
        if now is None:
            raise ApiError(409, f"Someone else removed this {what}. Nothing was changed.")
        if was and any(str(value) != str(now.get(key) or "") for key, value in was.items()):
            raise ApiError(409, f"This {what} was changed after you opened it. Nothing was saved; look at the "
                                "current version and try again.")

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
            if route == "/sw.js":
                return self._script(SERVICE_WORKER_JS)
            if route == "/api/companies":
                return _json(self, 200, list_companies(self._confine(params.get("dir", ["."])[0])))
            if route.startswith("/api/"):
                return self._get_api(route, params)
            _json(self, 404, {"error": "not found"})
        except ApiError as error:
            _json(self, error.status, {"error": error.message})
        except security.AccessDenied as error:
            _json(self, 403, {"error": str(error)})
        except Exception as error:
            _json(self, 400, {"error": plain(error)})

    def _get_api(self, route, params):
        session = self._session(params)
        self._require(session, "view")
        with security.request_scope(session["path"], session["role"], session["username"]):
            return self._get_api_scoped(route, params, session)

    def _get_api_scoped(self, route, params, session):
        path = params.get("path", [session["path"]])[0]
        ws = self._workspace_for(session, path)
        if route == "/api/me":
            return _json(self, 200, {"user": {"username": session["username"], "role": session["role"]},
                                     "permissions": sorted(security.permissions_for(session["role"])),
                                     "path": str(ws.path)})
        if route == "/api/company":
            snapshot = CompanyStore(ws.path).read()
            return _json(self, 200, {"metadata": snapshot.metadata, "generation": snapshot.generation,
                                     "closed_through": snapshot.closed_through.isoformat() if snapshot.closed_through else None,
                                     "encrypted": encryption.is_encrypted(ws.path), "version": __version__})
        if route == "/api/dashboard":
            return _json(self, 200, read_dashboard(ws))
        if route == "/api/accounts":
            from aera import list_status
            from aera.ui import entry_service
            data = read_accounts(ws)
            chart = data.get("chart") or {}
            return _json(self, 200, dict(
                data, inactive=list_status.inactive(CompanyStore(ws.path), "accounts"),
                choices=[{"id": a, "name": n, "type": k} for a, n, k in entry_service.accounts(ws)],
                groups=[{"id": chart.get("root_id", ""), "name": "(top level)", "type": ""}] + [
                    {"id": a["account_id"], "name": a["name"], "type": a["account_type"]}
                    for a in chart.get("accounts", ()) if a["placeholder"]]))
        if route == "/api/home":
            home = services.read_home(ws, date.today().isoformat())
            return _json(self, 200, dict(home, balances=[dict(b, balance=f"{b['balance']:.2f}") for b in home["balances"]],
                                               snapshot={k: f"{v:,.2f}" for k, v in home["snapshot"].items()}))
        if route == "/api/accounts/closing":
            found = services.account_closing(ws, params.get("account_id", [""])[0])
            return _json(self, 200, dict(found, balance=f"{found['balance']:.2f}"))
        if route == "/api/postings":
            postings = read_postings(CompanyStore(ws.path))
            total = len(postings)
            if "limit" in params:  # the newest entries by date, newest first
                limit = max(1, int(params["limit"][0]))
                postings = sorted(postings, key=lambda entry: entry["posted_on"], reverse=True)[:limit]
            return _json(self, 200, {"postings": postings, "total": total})
        if route == "/api/ai/settings":
            self._require(session, "ai")
            return _json(self, 200, services.ai_settings(ws))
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
        if route == "/api/loans/schedule":
            rows = services.loan_schedule(ws, params.get("loan_id", [""])[0])
            return _json(self, 200, [{k: str(v) if k in ("payment", "interest", "principal", "balance") else v
                                      for k, v in row.items()} for row in rows])
        if route == "/api/reports":
            kind = params.get("kind", ["profit_and_loss"])[0]
            start = params.get("start", ["2026-01-01"])[0]
            end = params.get("end", ["2026-12-31"])[0]
            account = params.get("account", [None])[0]
            result = services.calculated(
                run_report(ws, kind, start, end, account=account, columns=params.get("columns", ["total"])[0]),
                services.calculation(params.get("calc", [""])[0]))
            return _json(self, 200, {"kind": result.kind, "title": result.title, "state": result.state,
                                     "status": result.state, "reason": result.reason,
                                     "message": result.reason, "rows": result.rows,
                                     **({"entries": services.report_entries(ws, result.ids), "ids": list(result.ids)}
                                        if result.kind == "general_ledger" else {}),
                                     **({"documents": services.report_documents(ws, start, end, result.kind)}
                                        if result.kind in ("by_customer", "by_vendor") else {})})
        if route == "/api/reports/tag-entries":
            get = lambda key: params.get(key, [""])[0]
            return _json(self, 200, {"text": services.tag_entries_text(ws, get("start"), get("end"), get("kind"),
                                                                      get("value"), get("account"))})
        if route == "/api/reports/tag-kinds":
            return _json(self, 200, [{"kind": kind, "name": name} for kind, name in services.report_choices(ws)
                                     if kind.startswith(("by_tag", "design:"))])
        if route == "/api/reports/period":
            start, end = services.company_period_range(ws, params.get("key", [""])[0])
            return _json(self, 200, {"start": start, "end": end})
        if route == "/api/taxora":
            year = int(params.get("year", [str(date.today().year)])[0])
            basis = params.get("basis", ["accrual"])[0]
            payload = services.build_taxora_export(
                ws, year, basis, period_start=params.get("start", [None])[0],
                period_end=params.get("end", [None])[0])
            return _json(self, 200, payload)
        if route == "/api/attachments":
            transaction_id = params.get("transaction_id", [None])[0]
            return _json(self, 200, services.list_attachments(ws, transaction_id))
        if route == "/api/attachments/content":
            record, data = services.read_attachment(ws, params.get("attachment_id", [""])[0])
            return _json(self, 200, {"record": record, "data_b64": base64.b64encode(data).decode("ascii")})
        if route == "/api/parties":
            return _json(self, 200, services.list_parties(ws, active_only="active" in params))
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
            self._require(session, "payroll")
            return _json(self, 200, services.pay_runs_payload(ws))
        if route == "/api/payroll/roles":
            self._require(session, "payroll")
            return _json(self, 200, services.payroll_role_rows(ws))
        if route == "/api/taxes/estimate":
            year = int(params.get("year", [str(services.default_tax_year())])[0])
            wages = params.get("wages", [""])[0]
            return _json(self, 200, services.tax_estimate(year, wages))
        if route == "/api/banking":
            return _json(self, 200, services.banking_state(ws))
        if route == "/api/banking/simplefin":
            self._require(session, "records")
            return _json(self, 200, services.simplefin_status(ws))
        if route == "/api/budgets/from-actuals":
            return _json(self, 200, services.budget_rows_from_actuals(
                ws, params.get("year", [""])[0], params.get("percent", ["0"])[0]))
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
        if route == "/api/checks":
            from aera.ui import check_service
            return _json(self, 200, {"checks": [list(r) for r in check_service.rows(ws)]})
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
            self._require(session, "export")
            kind = params.get("kind", ["profit_and_loss"])[0]
            start = params.get("start", ["2026-01-01"])[0]
            end = params.get("end", ["2026-12-31"])[0]
            account = params.get("account", [None])[0] or None
            fmt = params.get("format", ["csv"])[0]
            if fmt not in ("csv", "html", "xlsx", "pdf"):
                raise ApiError(400, "format must be csv, html, xlsx or pdf")
            return _json(self, 200, services.report_export(ws, kind, start, end, account=account, fmt=fmt,
                                                          columns=params.get("columns", ["total"])[0],
                                                          calc=params.get("calc", [""])[0]))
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
        except security.AccessDenied as error:
            _json(self, 403, {"error": str(error)})
        except (ValueError, PermissionError, OSError) as error:
            _json(self, 400, {"error": plain(error)})
        except Exception as error:
            _json(self, 400, {"error": plain(error)})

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
        from aera.upgrade_copy import try_copy
        with self.server.sessions_lock:
            notice = self._public_notice(try_copy(path, Path(path).parent / "Aera backups"), path)
        return _json(self, 200, {"token": token, "path": str(Path(path)), "user": user, "notice": notice,
                                 "encrypted": encryption.is_encrypted(path),
                                 "permissions": sorted(security.permissions_for(user["role"]))})

    @staticmethod
    def _public_notice(text, path):
        """A login notice safe for remote clients: never include an absolute server folder path."""
        if not text:
            return ""
        if text.startswith("Backed up before first use in this version:"):
            return "Backed up the company before first use in this version."
        if text.startswith("Aera could not back up this company before opening it in this version:"):
            return "Aera could not back up this company before opening it in this version."
        parent = Path(path).resolve().parent
        for value in sorted({str(parent / "Aera backups"), str(parent), str(Path(path).resolve()), str(Path(path)),
                             str(Path(path).parent)}, key=len, reverse=True):
            if value and value not in ("/", "."):
                text = text.replace(value, "")
        return text.strip()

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
        request_id = str(body.get("request_id") or "").strip()[:64]
        if request_id and _screen_request_done(ws, request_id):
            return _json(self, 200, {"message": "This was already sent earlier, so nothing was done again.",
                                     "duplicate": True})
        try:
            out = web_screens.act(
                ws, body.get("key", ""), body.get("action", ""), body.get("values"), body.get("tables"),
                session["role"], session["username"], self._write_guard)
            if request_id and body.get("action") not in ("preview", "calculate"):
                _remember_screen_request(ws, request_id)
            return _json(self, 200, out)
        except KeyError:
            raise ApiError(404, "there is no such screen") from None
        except security.AccessDenied as error:
            raise ApiError(403, str(error)) from None

    def _post_api(self, route, session, body):
        with security.request_scope(session["path"], session["role"], session["username"]):
            return self._post_api_scoped(route, session, body)

    def _post_api_scoped(self, route, session, body):
        path = body.get("path", session["path"])
        ws = self._workspace_for(session, path)
        if route == "/api/screen":
            return self._screen_action(session, ws, body)
        if route == "/api/postings":
            self._require(session, "post")
            self._write_guard(ws)
            from aera.ui import entry_service
            entry_service.refuse_inactive(ws, [item.get("account_id") for item in body.get("splits", [])])
            command = PostingCommand(
                body.get("command_id") or str(__import__("uuid").uuid4()),
                CompanyStore(ws.path).read().metadata["company_id"],
                body.get("posted_on", ""), body.get("currency", "USD"), body.get("description", ""),
                tuple(SplitInput(item["account_id"], item["value"], item.get("memo", "")) for item in body.get("splits", [])))
            receipt = ws.service.post(ws.path, command, expected_generation=CompanyStore(ws.path).read().generation,
                                      actor=session["username"], approved=True, role=session["role"])
            record_posting(CompanyStore(ws.path), command, native_transaction_id=receipt.native_transaction_id)
            return _json(self, 201, {"receipt": receipt.__dict__ if hasattr(receipt, "__dict__") else receipt})
        if route == "/api/postings/edit" and body.get("splits") is None:
            self._require(session, "edit")
            self._write_guard(ws)
            self._write_flags(session, body)
            if body.get("was"):
                self._still(body["was"], next((p for p in read_postings(CompanyStore(ws.path))
                                               if p["command_id"] == body.get("command_id")), None), "entry")
            services.edit_posting_fields(ws, body.get("command_id", ""), body.get("description", ""),
                                         body.get("posted_on", ""), body.get("reason", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/postings/edit":
            self._require(session, "edit")
            self._write_guard(ws)
            flags = self._write_flags(session, body)
            splits = tuple(SplitInput(item["account_id"], item["value"], item.get("memo", ""))
                           for item in body.get("splits", []))
            receipt = ws.service.edit_transaction(
                ws.path, command_id=body.get("command_id") or str(__import__("uuid").uuid4()),
                transaction_id=body.get("transaction_id", ""), description=body.get("description", ""),
                posted_on=body.get("posted_on", ""), splits=splits, reason=body.get("reason", ""),
                expected_generation=CompanyStore(ws.path).read().generation, actor=session["username"],
                approved=True, override_reconciled=flags["override_reconciled"],
                override_linked_documents=flags["override_linked_documents"], role=session["role"])
            return _json(self, 200, {"ok": True, "receipt": receipt.__dict__})
        if route == "/api/postings/void":
            self._require(session, "delete")
            self._write_guard(ws)
            services.void_posting(ws, body.get("command_id", ""), date.today().isoformat(), body.get("reason", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/checks/void":
            self._require(session, "delete")
            self._write_guard(ws)
            from aera.ui import check_service
            check_service.void(ws, body.get("number", ""), body.get("reason", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/postings/delete":
            self._require(session, "delete")
            self._write_guard(ws)
            flags = self._write_flags(session, body)
            generation = CompanyStore(ws.path).read().generation
            command_id = body.get("command_id") or str(__import__("uuid").uuid4())
            entry = next((p for p in read_postings(CompanyStore(ws.path)) if p["command_id"] == command_id), None)
            if body.get("was"):
                self._still(body["was"], entry, "entry")
            if entry is not None:  # the entry's own ID was used when it was posted; a deletion needs its own
                command_id = str(__import__("uuid").uuid4())

            ws.service.delete_transaction(
                ws.path, command_id=command_id,
                transaction_id=body.get("transaction_id", ""), reason=body.get("reason", ""),
                expected_generation=generation, actor=session["username"],
                approved=True, override_reconciled=flags["override_reconciled"],
                override_linked_documents=flags["override_linked_documents"], role=session["role"])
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
            elif action == "merge":
                result = services.merge_accounts(ws, body.get("account_id", ""), body.get("target_id", ""))
            elif action in ("activate", "deactivate"):
                services.set_account_active(ws, body.get("account_id", ""), action == "activate",
                                            close_to=body.get("close_to") or None)
                result = body.get("account_id", "")
            else:
                raise ApiError(400, "action must be create, edit, delete, merge, activate or deactivate")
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
        if route == "/api/reports/templates":
            services.save_report_template(ws, body.get("name", ""), body.get("kind", ""), body.get("columns", "total"),
                                          json.dumps(body.get("calc") or {}))
            return _json(self, 200, {"ok": True})
        if route == "/api/entries/tags":
            self._require(session, "records")
            tags = services.set_entry_tags(ws, str(body.get("command_id", "")),
                                           **{word: body.get(word) for word, _name in services.tag_kinds(ws)
                                              if word in body})
            return _json(self, 200, {"tags": tags})
        if route == "/api/loans":
            self._require(session, "records")
            old = next((l for l in list_loans(ws) if l.loan_id == str(body.get("loan_id", "")).strip()), None)
            kept = {} if old is None else {k: v for k, v in old.to_dict().items()
                                           if k in ("payments_per_year", "first_payment", "rate_changes",
                                                    "day_basis", "start_date")}
            loan = _loan_from_body({**kept, **body})
            services.save_loan(ws, loan)
            return _json(self, 201, _loan_payload(loan))
        if route == "/api/loans/payment":
            self._require(session, "post")
            self._write_guard(ws)
            services.post_loan_payment(ws, body.get("loan_id", ""), body.get("number"),
                                       loan_account=body.get("loan_account", ""), paid_from=body.get("paid_from", ""),
                                       interest_account=body.get("interest_account", ""),
                                       posted_on=body.get("posted_on", ""))
            return _json(self, 200, {"ok": True})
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
            fields = body
            if body.get("party_id"):
                now = next((p for p in services.list_parties(ws) if p["id"] == body["party_id"]), None)
                self._still(body.get("was"), now, "contact")
                fields = {**now, **body}  # the page sends only some fields; keep the others
            party = services.save_party(ws, fields, body.get("party_id"))
            return _json(self, 201, party)
        if route == "/api/parties/merge":
            self._require(session, "records")
            services.merge_parties(ws, body.get("party_id", ""), body.get("target_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/logo":
            self._require(session, "accounts")
            try:
                data = base64.b64decode(str(body.get("content_b64") or ""), validate=True)
            except (binascii.Error, ValueError):
                raise ValueError("Choose a PNG or JPEG picture.") from None
            services.set_logo(ws, data)
            return _json(self, 200, {"ok": True})
        if route == "/api/parties/import":
            self._require(session, "records")
            added, skipped = services.import_parties(ws, str(body.get("text") or ""))
            return _json(self, 200, {"added": added, "skipped": skipped})
        if route == "/api/parties/active":
            self._require(session, "records")
            services.set_party_active(ws, body.get("party_id", ""), bool(body.get("active")))
            return _json(self, 200, {"ok": True})
        if route == "/api/documents":
            self._require(session, "records")
            doc = services.create_document(ws, body.get("kind", "AR"), body.get("party_id", ""),
                                           body.get("amount", ""), body.get("posted_on", ""),
                                           reference=body.get("reference", ""))
            return _json(self, 201, {"id": doc})
        if route == "/api/documents/payment":
            self._require(session, "records")
            payment = services.record_payment(ws, body.get("doc_id", ""), body.get("amount", ""),
                                              body.get("posted_on", ""))
            return _json(self, 201, {"payment_id": payment})
        if route == "/api/documents/return":
            self._require(session, "post")
            self._write_guard(ws)
            return _json(self, 201, {"return_id": services.return_items(
                ws, body.get("doc_id", ""), body.get("lines", ""), body.get("posted_on", ""))})
        if route == "/api/documents/backup-payment":
            self._require(session, "records")
            wanted = str(body.get("account", "")).strip()
            account = next((i for i, n in services.liability_accounts(ws) if wanted in (i, n)), "")
            net_id, held_id = services.pay_bill_with_backup_withholding(
                ws, body.get("doc_id", ""), body.get("amount", ""), body.get("posted_on", ""), account)
            return _json(self, 201, {"payment_id": net_id, "withheld_id": held_id})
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
                result = services.post_payment(ws, body.get("doc_id", ""), body.get("payment_id", ""),
                                               actor=session["username"])
            elif action == "deposit":
                result = services.post_deposit(ws, body.get("deposit_id", ""), actor=session["username"])
            else:
                result = services.post_document(ws, body.get("doc_id", ""), actor=session["username"])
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
                                             body.get("reason", ""), actor=session["username"])
            return _json(self, 200, saved)
        if route == "/api/banking/sync":
            # Blank uses this company's saved credential or the server environment variable (records);
            # a typed access URL makes the server call an arbitrary host, so it needs reconcile.
            raw_url = body.get("access_url") or ""
            if not isinstance(raw_url, str):
                raise ApiError(400, "access_url must be text")
            explicit = raw_url.strip()
            self._require(session, "reconcile" if explicit else "records")
            since = body.get("since") or (date.today().replace(month=1, day=1)).isoformat()
            counts = services.bank_sync_simplefin(ws, explicit or None, body.get("bank_account_id", ""), since,
                                                  granted_by=session["username"])
            return _json(self, 200, counts)
        if route == "/api/banking/simplefin/connect":
            self._require(session, "reconcile")
            setup_token = body.get("setup_token", "")
            access_url = body.get("access_url", "")
            if not isinstance(setup_token, str) or not isinstance(access_url, str):
                raise ApiError(400, "setup_token and access_url must be text")
            status = services.simplefin_connect(ws, setup_token=setup_token, access_url=access_url)
            return _json(self, 200, {"credential": status,
                                     "last_sync": services.simplefin_status(ws).get("last_sync")})
        if route == "/api/banking/simplefin/revoke":
            self._require(session, "reconcile")
            removed = services.simplefin_revoke(ws)
            return _json(self, 200, {"removed": removed,
                                     "credential": services.simplefin_status(ws)["credential"]})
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
        if route == "/api/ai/settings":
            self._require(session, "users")  # admins choose where company data may be sent
            return _json(self, 200, services.save_ai_settings(ws, body.get("url", ""), body.get("model", "")))
        if route == "/api/ai/check":
            self._require(session, "users")
            from aera.ai_service import model_server
            from aera.ollama_client import check_setup
            url, model = model_server(services.ai_settings(ws))
            if not url:
                return _json(self, 200, {"message": "No model server is set."})
            try:
                return _json(self, 200, {"message": check_setup(url, model)})
            except ValueError as error:
                return _json(self, 200, {"message": str(error)})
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
        if route == "/api/screen/choices":
            try:
                return _json(self, 200, web_screens.choices(ws, body.get("key", ""), body.get("tables"),
                                                            session["role"]))
            except KeyError:
                raise ApiError(404, "there is no such screen") from None
            except security.AccessDenied as error:
                raise ApiError(403, str(error)) from None
        if route == "/api/taxora/preview":
            self._require(session, "post")
            proposals, text = services.read_taxora_adjustments(ws, str(body.get("content", "")))
            return _json(self, 200, {"proposals": proposals, "text": text})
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
        if route == "/api/banking/reverse":
            self._require(session, "records")
            return _json(self, 200, {"reversed": services.reverse_bank_signs(ws)})
        if route == "/api/banking/add":
            self._require(session, "post")
            self._write_guard(ws)
            services.bank_categorise(ws, body.get("provider_id", ""), body.get("account_id", ""))
            services.bank_post(ws, body.get("provider_id", ""), actor=session["username"])
            return _json(self, 200, {"ok": True})
        if route in ("/api/banking/import", "/api/banking/advice"):
            self._require(session, "records")
            try:
                data = base64.b64decode(str(body.get("data_b64", "")).encode("ascii"), validate=True)
            except ValueError:
                raise ApiError(400, "data_b64 is not valid base64") from None
            reverse = body.get("reverse")
            if route.endswith("/advice"):
                return _json(self, 200, services.import_sign_advice(
                    ws, data, body.get("filename", ""), body.get("bank_account_id", ""),
                    fmt=body.get("fmt") or None, mapping=body.get("mapping") or None))
            counts = services.import_bank_file(ws, data, body.get("filename", ""),
                                               bank_account_id=body.get("bank_account_id", ""),
                                               fmt=body.get("fmt") or None, granted_by=session["username"],
                                               mapping=body.get("mapping") or None,
                                               reverse=None if reverse is None else bool(reverse))
            return _json(self, 200, counts)
        if route == "/api/ocr/receipt":
            self._require(session, "records")
            try:
                data = base64.b64decode(str(body.get("data_b64", "")).encode("ascii"), validate=True)
            except ValueError:
                raise ApiError(400, "data_b64 is not valid base64") from None
            return _json(self, 200, services.read_receipt(data, body.get("file_name", "")))
        if route == "/api/banking/exclude":
            self._require(session, "records")
            from aera import bank_review
            ids = [str(i) for i in body.get("provider_ids") or []]
            if not ids:
                raise ApiError(400, "Select at least one transaction.")
            return _json(self, 200, {"changed": bank_review.set_excluded(
                CompanyStore(ws.path), ids, bool(body.get("excluded", True)))})
        if route == "/api/banking/table":
            self._require(session, "records")
            from aera import import_table as table
            rows = table.read_grid(base64.b64decode(str(body.get("data_b64", ""))), body.get("filename", ""))
            if body.get("header_row") is None:
                header_row = table.guess_header_row(rows)
                return _json(self, 200, {"header_row": header_row, "rows": rows[:30], "total": len(rows),
                                         "columns": table.guess_columns(rows[header_row])})
            columns = {k: (None if v in ("", None) else int(v)) for k, v in (body.get("columns") or {}).items()}
            lines, skipped = table.convert(rows, int(body["header_row"]), columns, bool(body.get("day_first")))
            return _json(self, 200, {
                "count": len(lines), "skipped": skipped[:20], "skipped_count": len(skipped),
                "lines": [[d, format(a, "f"), text] for _n, d, a, text in lines[:25]],
                "data_b64": base64.b64encode(table.to_csv(lines)).decode("ascii")})
        if route == "/api/banking/categorise":
            self._require(session, "records")
            services.bank_categorise(ws, body.get("provider_id", ""), body.get("account_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/net-of-fee":
            self._require(session, "post")
            self._write_guard(ws)
            from aera import bank_review
            bank_review.post_net_of_fee(CompanyStore(ws.path), ws.service, body.get("provider_id", ""),
                                        gross=body.get("gross", ""), clearing_account=body.get("clearing", ""),
                                        fee_account=body.get("fee", ""), actor=session["username"])
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/reconcile-undo":
            self._require(session, "reconcile")
            self._write_guard(ws)
            day = services.bank_undo_reconciliation(ws, actor=session["username"])
            return _json(self, 200, {"statement_date": day})
        if route == "/api/banking/unmatch":
            self._require(session, "records")
            from aera import bank_review
            bank_review.unmatch(CompanyStore(ws.path), body.get("provider_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/match":
            self._require(session, "records")
            services.bank_match(ws, body.get("provider_id", ""), body.get("command_id", ""))
            return _json(self, 200, {"ok": True})
        if route == "/api/banking/edit":
            self._require(session, "records")
            from aera import bank_review
            line = bank_review.edit_line(CompanyStore(ws.path), body.get("provider_id", ""),
                                         date=body.get("date"), amount=body.get("amount"),
                                         description=body.get("description"))
            return _json(self, 200, line)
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

    def _script(self, text):
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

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
                      int(body.get("periods", 0)), int(body.get("payments_per_year") or 12),
                      str(body.get("first_payment") or "").strip(),
                      tuple((int(n), Decimal(str(rate)), str(source)) for n, rate, source in body.get("rate_changes") or ()),
                      int(body.get("day_basis") or 0), str(body.get("start_date") or "").strip())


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
