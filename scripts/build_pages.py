"""Build the GitHub Pages site: the web app, Aera's Python and its pure-Python libraries.

    python scripts/build_pages.py OUTPUT_FOLDER [--pyodide URL]

The Python runtime itself is loaded from jsDelivr unless --pyodide points somewhere else.
"""
import argparse
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
WHEELS = ("pypdf==6.17.0", "openpyxl==3.1.5", "et_xmlfile==2.0.0", "reportlab==5.0.1")
STYLE = """<style>#newwin,#signout{display:none!important}
header{flex-wrap:wrap}
#start{position:fixed;inset:0;z-index:40;background:var(--background);overflow:auto;display:grid;place-items:start center;padding:24px}
#start .panel{width:min(560px,100%)}#start fieldset{border:0;padding:0;margin:0}#start .row>div{flex:1}
.boot-chip{padding:6px 10px;border:1px solid var(--border);border-radius:4px;font-size:14px;color:var(--muted-text);white-space:nowrap}
.boot-chip[data-tone="warn"]{background:var(--warning-bg);color:var(--warning-text);border-color:var(--warning-text)}
.boot-chip[data-tone="ok"]{background:var(--success-bg);color:var(--success-text);border-color:var(--success-text)}
#boot-guard .actions{justify-content:flex-end}</style>"""


def page(pyodide=None):
    from aera.web import INDEX_HTML
    call = "const r=await fetch(url,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});"
    worker = "if('serviceWorker' in navigator&&window.isSecureContext){navigator.serviceWorker.register('/sw.js').catch(()=>{});}"
    for needed in (call, worker, "</head>"):
        if INDEX_HTML.count(needed) != 1:
            raise SystemExit("The web page changed; update scripts/build_pages.py: " + needed[:60])
    setting = f"<script>window.AERA_PYODIDE={pyodide!r};</script>" if pyodide else ""
    return (INDEX_HTML.replace(call, call.replace("await fetch(", "await browserFetch("))
            .replace(worker, "").replace("</head>", f'{STYLE}{setting}<script src="boot.js"></script></head>'))


def build(output, pyodide=None):
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(page(pyodide), encoding="utf-8")
    for name in ("boot.js", "worker.js"):
        (output / name).write_bytes((ROOT / "browser" / name).read_bytes())
    (output / ".nojekyll").write_text("")
    with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(output / "app.zip", "w", zipfile.ZIP_DEFLATED) as app:
        subprocess.run([sys.executable, "-m", "pip", "download", "-q", "--no-deps", "--only-binary=:all:",
                        "--platform", "any", "--python-version", "3.13", "-d", folder, *WHEELS], check=True)
        for wheel in Path(folder).glob("*.whl"):
            with zipfile.ZipFile(wheel) as source:
                for name in source.namelist():
                    app.writestr(name, source.read(name))
        for path in sorted((ROOT / "src" / "aera").rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                app.write(path, path.relative_to(ROOT / "src").as_posix())
        app.write(ROOT / "LICENSE", "aera/LICENSE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pyodide")
    args = parser.parse_args()
    build(args.output, args.pyodide)


if __name__ == "__main__":
    main()
