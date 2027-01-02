"""Forms filled in without a connection wait on the device, and a form sent twice is done once."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aera.web import INDEX_HTML
from tests import test_web_page_script as page
from tests.test_web_register_columns import pick

NODE = shutil.which("node")


class SentTwiceTests(unittest.TestCase):
    start, call, login = (page.ListAndBankingRouteTests.start, page.ListAndBankingRouteTests.call,
                          page.ListAndBankingRouteTests.login)
    setUp, get, post = page.ListAndBankingRouteTests.setUp, page.ListAndBankingRouteTests.get, page.ListAndBankingRouteTests.post

    def test_a_repeated_request_id_does_nothing_the_second_time(self):
        table = next(t for t in self.get("/api/screen", "&key=newpayrun")["tables"] if t["name"] == "pay")
        ask = {"key": "newpayrun", "values": {"run_id": "OFF-1", "date": "2026-12-18"},
               "tables": {"pay": table["rows"]}, "request_id": "phone-1"}
        self.post("/api/screen", action="create", **ask)
        again = self.post("/api/screen", action="create", **ask)
        self.assertTrue(again["duplicate"])
        self.assertEqual(sum(r["run_id"] == "OFF-1" for r in self.get("/api/payroll/runs")), 1)
        self.post("/api/screen", expect=400, action="create", **dict(ask, request_id="phone-2"))


@unittest.skipUnless(NODE, "node is needed to run the page's JavaScript")
class OfflineFormTests(unittest.TestCase):
    def test_a_form_opens_from_the_device_and_its_save_waits_then_is_sent(self):
        script = "\n".join(re.findall(r"<script>(.*?)</script>", INDEX_HTML, re.S))
        harness = """
const mem={};global.localStorage={getItem:k=>k in mem?mem[k]:null,setItem:(k,v)=>mem[k]=String(v),removeItem:k=>delete mem[k]};
const els={};global.$=id=>els[id]||(els[id]={textContent:'',innerHTML:''});
global.crypto=require('crypto').webcrypto;
let online=true;const sent=[];let toasted='';
async function api(method,url,body){if(!online){throw new TypeError('offline');}
 if(method==='GET'){return {title:'Enter bills',actions:[{name:'save',label:'Save bill',permission:'bills'}],tables:[{name:'t',rows:[['secret-row']]}],fields:[{name:'f',value:'123-45-6789'}]};}
 sent.push(body);return {message:'ok'};}
const state={path:'A.aera',values:{},screenKey:null};let screenData=null;
function drawScreen(){} function keepInputs(){} async function ask(){return true;} function toast(t){toasted=t;}
async function show(){} async function refreshChoices(){}
""" + "\n".join(pick(script, n) for n in ("newId", "queued", "saveQueue", "screenCache", "cacheScreen", "openScreen",
                                          "screenAction", "sendQueued")) + """
(async()=>{
 await openScreen('enterbills');
 console.log(/secret-row|123-45-6789/.test(localStorage.getItem('aera-screen-cache')));
 online=false; state.screenKey=null;
 await openScreen('enterbills');
 console.log(state.message.startsWith('No connection'));
 await screenAction('save');
 console.log(queued().length, queued()[0].kind, $('s-msg').textContent.includes('saved on this device'));
 await sendQueued(); console.log(queued().length, toasted);
 online=true; await sendQueued();
 console.log(queued().length, sent.length, sent[0].key, 'kind' in sent[0], !!sent[0].request_id);
})().catch(e=>{console.error(e);process.exit(1);});
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.splitlines(), ["false", "true", "1 screen true", "1 Not sent. There is still no connection.",
                                                   "0 1 enterbills false true"])


if __name__ == "__main__":
    unittest.main()
