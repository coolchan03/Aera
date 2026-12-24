"""Aera inside a web browser (GitHub Pages): the web app's own request handler, called directly, with no server.

Files live only in the page's memory: nothing is sent anywhere, and the person downloads the company file when
done. The books are written by aera.xml_engine, because GnuCash itself cannot run in a browser.
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import threading
from email.message import Message
from pathlib import Path

from aera import security, web
from aera.storage import CompanyStore
from aera.ui import sample_company, services
from aera.xml_engine import XmlEngine

USER = "You"


def _link(source, target):
    """The browser's file system has no hard links. Aera uses one to create a file only if it is new."""
    if os.path.exists(target):
        raise FileExistsError(target)
    shutil.copyfile(source, target)


if not hasattr(os, "link"):
    os.link = _link


class _Server:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.allowed_hosts = {"localhost"}
        self.engine = XmlEngine()
        self.engine_error = ""
        self.sessions, self.failures, self.bank_previews = {}, {}, {}
        self.sessions_lock = threading.Lock()


class _Handler(web.AeraWebHandler):
    """One request, answered into memory."""

    def __init__(self, server, method, url, headers, body):  # deliberately not calling the socket set-up
        self.server, self.command, self.path = server, method, url
        self.headers = Message()
        for key, value in {"Host": "localhost", **headers}.items():
            self.headers[key] = value
        data = (body or "").encode("utf-8")
        self.headers["Content-Length"] = str(len(data))
        self.rfile, self.wfile = io.BytesIO(data), io.BytesIO()
        self.client_address = ("127.0.0.1", 0)
        self.status = 500

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, keyword, value):
        pass

    def end_headers(self):
        pass

    def _session(self, params):
        session = self.server.sessions.get(self._token(params))
        if session is not None and session.get("local"):  # an open file without users: no sign-in to check
            return dict(session)
        return super()._session(params)


class Browser:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.server = _Server(self.folder)
        self.path = None

    def request(self, method, url, headers_json, body):
        handler = _Handler(self.server, method, url, json.loads(headers_json), body)
        (handler.do_POST if method == "POST" else handler.do_GET)()
        return json.dumps({"status": handler.status, "body": handler.wfile.getvalue().decode("utf-8", "replace")})

    def _target(self, name):
        stem = re.sub(r"[^\w .()-]", "", str(name)).strip(" .") or "Company"
        for old in self.folder.glob("*.aera"):
            old.unlink()
        return self.folder / f"{stem[:60]}.aera"

    def _opened(self):
        """What the page needs to show a file: a ready session, or a sign-in when the file has users."""
        store = CompanyStore(self.path)
        snapshot = store.read()
        self.server.engine.inspect(snapshot.native_payload, snapshot.metadata)  # refuse a file we cannot read
        name = snapshot.metadata.get("name", self.path.stem)
        out = {"path": str(self.path), "name": name, "file": self.path.name,
               "sign_in": security.user_count(store) > 0}
        self.server.sessions.clear()
        if not out["sign_in"]:
            token = secrets.token_urlsafe(32)
            self.server.sessions[token] = {"path": str(self.path), "username": USER, "role": "admin", "local": True}
            out.update(token=token, user={"username": USER, "role": "admin"})
        return json.dumps(out)

    def new(self, name):
        name = str(name).strip()
        if not name:
            raise ValueError("Give the company a name.")
        self.path = self._target(name)
        services.create_company_file(self.server.engine, self.path, name)
        return self._opened()

    def example(self):
        self.path = self._target("Aera example company")
        sample_company.create(self.path, self.server.engine)
        return self._opened()

    def upload(self, name, data):
        previous = self.path
        self.path = self._target(Path(str(name)).stem)
        self.path.write_bytes(bytes(data.to_py() if hasattr(data, "to_py") else data))
        try:
            return self._opened()
        except Exception as error:
            self.path.unlink(missing_ok=True)
            self.path = previous
            raise ValueError(f"This file cannot be opened: {error}") from None

    def download(self):
        if self.path is None or not self.path.is_file():
            raise ValueError("No company file is open.")
        return self.path.read_bytes()
