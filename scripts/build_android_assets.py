"""Put the browser edition and its Python runtime into the Android app, so the app runs on the phone by itself.

    python scripts/build_android_assets.py

Writes android/app/src/main/assets/site (not kept in Git). Run it before building the APK. Downloads the Pyodide
runtime from jsDelivr once; package files are checked against the SHA-256 in Pyodide's own lock file.
"""
import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_pages  # noqa: E402

PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.28.3/full/"
CORE = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
PACKAGES = ("sqlite3", "ssl", "pillow", "cryptography", "charset-normalizer")  # as browser/worker.js loads them
SITE = ROOT / "android" / "app" / "src" / "main" / "assets" / "site"


def fetch(name, folder, sha256=None):
    target = folder / name
    with urllib.request.urlopen(PYODIDE + name, timeout=300) as reply:
        data = reply.read()
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"{name}: the download does not match Pyodide's lock file")
    target.write_bytes(data)


def build(site=SITE):
    shutil.rmtree(site, ignore_errors=True)
    build_pages.build(site, "pyodide/")
    runtime = site / "pyodide"
    runtime.mkdir()
    for name in CORE:
        fetch(name, runtime)
    lock = json.loads((runtime / "pyodide-lock.json").read_text(encoding="utf-8"))["packages"]
    wanted, done = list(PACKAGES), set()
    while wanted:
        key = wanted.pop().lower().replace("_", "-")
        if key in done:
            continue
        done.add(key)
        fetch(lock[key]["file_name"], runtime, lock[key]["sha256"])
        wanted += lock[key]["depends"]
    (site / ".nojekyll").unlink(missing_ok=True)
    return site


if __name__ == "__main__":
    print(build())
