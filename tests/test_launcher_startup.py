"""The desktop launcher starts the server and the server answers (checklist 1.12).

Runs the launcher the way a headless user would (--no-window), against a
temporary data folder and .env, so no real company file is touched. It
must print the address, and that address must answer /health with 200.
"""

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "desktop_launcher.py"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.timeout(600)
def test_the_launcher_starts_the_server_and_it_answers_health(tmp_path):
    port = _free_port()
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    env = dict(os.environ)
    env["SLOWBOOKS_DATA_DIR"] = str(tmp_path / "data")
    env["SLOWBOOKS_ENV_FILE"] = str(env_file)
    env["PYTHONUNBUFFERED"] = "1"  # piped stdout is block-buffered; announce line must reach the reader

    proc = subprocess.Popen(
        [sys.executable, str(LAUNCHER), "--no-window", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 540  # a fresh data folder runs every migration; alone that took ~195 s, so 200 s was too tight under load
        announced = False
        lines = []
        import threading

        def _read():
            for line in proc.stdout:
                lines.append(line)

        threading.Thread(target=_read, daemon=True).start()
        while time.time() < deadline:
            if any("is running at" in ln for ln in lines):
                announced = True
                break
            if proc.poll() is not None:
                break
            time.sleep(1)
        assert announced, "launcher did not announce the server:\n" + "".join(lines)

        status = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url + "/health", timeout=5) as r:
                    status = r.status
                    break
            except OSError:
                time.sleep(1)
        assert status == 200, f"/health did not answer 200 (got {status})"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
