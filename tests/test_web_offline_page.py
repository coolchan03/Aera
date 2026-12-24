"""The web page opens without a connection from the device's copy, and journal entries can still be written."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.request import urlopen

from aera.web import INDEX_HTML, SERVICE_WORKER_JS
from tests import test_web

NODE = shutil.which("node")


def run_node(script):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "t.js"
        path.write_text(script, encoding="utf-8")
        return subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8")


class ServiceWorkerTests(unittest.TestCase):
    start = test_web.WebApiTests.start

    def setUp(self):
        from aera.ui.demo import DemoEngine
        self.start(DemoEngine())

    def test_the_server_gives_the_worker_script_and_it_keeps_only_the_page(self):
        with urlopen(self.base + "/sw.js") as response:
            self.assertEqual(response.headers["Content-Type"], "text/javascript; charset=utf-8")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.read().decode(), SERVICE_WORKER_JS)
        self.assertIn("u.pathname!=='/'", SERVICE_WORKER_JS)  # never /api/
        self.assertIn("navigator.serviceWorker.register('/sw.js')", INDEX_HTML)

    @unittest.skipUnless(NODE, "node is needed to check the worker's JavaScript")
    def test_the_worker_caches_the_page_and_answers_from_it_without_a_connection(self):
        harness = """
const handlers={};const store=new Map();
global.self={addEventListener:(n,f)=>handlers[n]=f,skipWaiting:()=>{},clients:{claim:()=>{}}};
global.location={origin:'http://h'};
global.caches={open:async()=>({add:async u=>store.set(u,'PAGE'),put:async(u,r)=>store.set(u,r.body)}),
  keys:async()=>[],delete:async()=>true,match:async u=>store.has(u)?{body:store.get(u)}:undefined};
let online=true;global.fetch=async r=>{if(!online)throw new TypeError('offline');return {ok:true,body:'FRESH',clone(){return this;}};};
""" + SERVICE_WORKER_JS + """
(async()=>{
 let waited;handlers.install({waitUntil:p=>waited=p});await waited;
 const answer=async url=>{let got=null;handlers.fetch({request:{method:'GET',url},respondWith:p=>got=p});return got?(await got).body:'NOT HANDLED';};
 console.log(await answer('http://h/'));
 online=false;
 console.log(await answer('http://h/'));
 console.log(await answer('http://h/api/postings'));
})();
"""
        out = run_node(harness)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["FRESH", "FRESH", "NOT", "HANDLED"])

    @unittest.skipUnless(NODE, "node is needed to check the page's JavaScript")
    def test_the_sign_in_page_offers_offline_entries_for_the_last_company(self):
        script = "\n".join(re.findall(r"<script>(.*?)</script>", INDEX_HTML, re.S))

        def pick(name):
            """One whole function from the page script, by matching its braces."""
            start = re.search(r"^(?:async )?function " + name + r"\(", script, re.M).start()
            depth, i = 0, script.index("{", start)
            while True:
                depth += {"{": 1, "}": -1}.get(script[i], 0)
                if depth == 0:
                    return script[start:i + 1]
                i += 1
        harness = """
const mem={};global.localStorage={getItem:k=>k in mem?mem[k]:null,setItem:(k,v)=>mem[k]=String(v),removeItem:k=>delete mem[k]};
const els={};global.$=id=>els[id]||(els[id]={hidden:true,textContent:'',value:'.',classList:{toggle(){}},focus(){}});
const state={path:'/books/A.aera',company:'Synthetic A',token:'t',user:{}};const shown=[];
function msg(t){$('loginmsg').textContent=t;} function signedIn(){} function toggleNav(){} function show(p){shown.push(p);}
function queued(){return JSON.parse(localStorage.getItem('aera-queue')||'[]');}
async function api(){throw new TypeError('Failed to fetch');}
""" + "\n".join(pick(n) for n in ("keepOffline", "savedOffline", "startOffline", "loadCompanies", "logout")) + """
(async()=>{
 keepOffline([['acct-1','Cash'],['acct-2','Rent']]);
 state.path=null;state.offlineAccounts=null;
 await loadCompanies();
 console.log($('offline-start').hidden, $('loginmsg').textContent.includes('Synthetic A'));
 startOffline();
 console.log(state.path, state.offlineAccounts.choices.length, shown.join(), $('who').textContent);
 logout();
 console.log(localStorage.getItem('aera-offline'));
})();
"""
        out = run_node(harness)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.splitlines(), ["false true", "/books/A.aera 2 journal Synthetic A · not connected",
                                                   "null"])


if __name__ == "__main__":
    unittest.main()
