"""Web register columns can be moved and keep their widths on the device (the desktop already could)."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aera.web import INDEX_HTML

NODE = shutil.which("node")


def pick(script, name):
    start = re.search(r"^(?:async )?function " + name + r"\(", script, re.M).start()
    depth, i = 0, script.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(script[i], 0)
        if depth == 0:
            return script[start:i + 1]
        i += 1


@unittest.skipUnless(NODE, "node is needed to run the page's JavaScript")
class RegisterColumnTests(unittest.TestCase):
    def test_columns_move_and_the_standard_order_comes_back(self):
        script = "\n".join(re.findall(r"<script>(.*?)</script>", INDEX_HTML, re.S))
        consts = "\n".join(line for line in script.splitlines()
                           if line.startswith(("const REGISTER_COLUMNS=", "const REGISTER_HIDEABLE=")))
        harness = """
const mem={};global.localStorage={getItem:k=>k in mem?mem[k]:null,setItem:(k,v)=>mem[k]=String(v),removeItem:k=>delete mem[k]};
const els={};global.$=id=>els[id]||(els[id]={innerHTML:''});
function esc(s){return String(s);} function hq(s){return JSON.stringify(String(s));}
""" + consts + "\n" + "\n".join(pick(script, n) for n in (
            "registerOrder", "registerWidths", "hiddenColumns", "registerColumnChoices", "moveColumn", "resetColumns",
            "refreshRegisterChoices")) + """
moveColumn('Balance',-1);moveColumn('Date',-1);
console.log(registerOrder().join(','));
console.log($('rg-cols').innerHTML.includes('Move Balance left'));
mem['aera.registerOrder']=JSON.stringify(['Date','Bogus']);
console.log(registerOrder().join(','));
moveColumn('Description',1);resetColumns();
console.log(registerOrder().join(','), mem['aera.registerOrder']===undefined);
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.splitlines(), [
            "Date,Description,Transfer,Deposit,Balance,Withdrawal", "true",
            "Date,Description,Transfer,Deposit,Withdrawal,Balance",
            "Date,Description,Transfer,Deposit,Withdrawal,Balance true"])


    def test_recent_screens_are_kept_newest_first_without_repeats(self):
        script = "\n".join(re.findall(r"<script>(.*?)</script>", INDEX_HTML, re.S))
        harness = """
const mem={};global.localStorage={getItem:k=>k in mem?mem[k]:null,setItem:(k,v)=>mem[k]=String(v),removeItem:k=>delete mem[k]};
""" + pick(script, "recentPanels") + "\n" + pick(script, "rememberPanel") + """
for(const k of ['home','register','s:checks','home','reports','a','b','c','d','e'])rememberPanel(k);
console.log(recentPanels().join(','));
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "e,d,c,b,a,reports,home,s:checks")
        self.assertIn("e.altKey&&!e.ctrlKey", INDEX_HTML)  # Alt+D switches the theme


if __name__ == "__main__":
    unittest.main()
