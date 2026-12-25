"""Aera inside a web browser (GitHub Pages): the web app's own request handler, called directly, with no server.

Company files live in a private in-page workspace: nothing is sent anywhere. Opening, creating or uploading
a company never deletes another company's work file. A failed upload leaves the open company untouched.
The books are written by aera.xml_engine, because GnuCash itself cannot run in a browser.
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

from aera import encryption, security, web
from aera.storage import CompanyStore
from aera.ui import sample_company, services
from aera.xml_engine import XmlEngine

USER = "You"
_NON_MUTATING = re.compile(r"login|logout|preview|advice|ask|calculate|companies")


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
        if session is not None and session.get("local"):
            # An open file without users needs no sign-in. Once the file has any user account, the
            # local owner token stops working and the person must sign in with a real account.
            if security.user_count(CompanyStore(session["path"])) > 0:
                raise web.ApiError(401, "This company now has user accounts. Sign in to continue.")
            return dict(session)
        return super()._session(params)

    def _post_api(self, route, session, body):
        # A local file can get its first user through the Users panel before sign-in exists. That first
        # account must be an admin; otherwise adding a limited user first would remove the local token
        # and leave nobody able to administer the company file.
        if route == "/api/users" and session.get("local"):
            if security.user_count(CompanyStore(session["path"])) == 0 and body.get("role", "user") != "admin":
                raise web.ApiError(400, "The first user of this company must be an admin. Nothing was saved.")
        return super()._post_api(route, session, body)


class Browser:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.server = _Server(self.folder)
        self.path = None
        self._dirty = set()

    def request(self, method, url, headers_json, body):
        handler = _Handler(self.server, method, url, json.loads(headers_json), body)
        (handler.do_POST if method == "POST" else handler.do_GET)()
        if (method == "POST" and handler.status < 300 and self.path is not None
                and not _NON_MUTATING.search(url)):
            self._dirty.add(str(self.path))
        return json.dumps({"status": handler.status, "body": handler.wfile.getvalue().decode("utf-8", "replace")})

    def _target(self, name):
        """A new, non-colliding file path. Never removes or overwrites an existing company file."""
        stem = re.sub(r"[^\w .()-]", "", str(name)).strip(" .") or "Company"
        stem = stem[:60].rstrip(" .") or "Company"
        candidate = self.folder / f"{stem}.aera"
        number = 2
        while candidate.exists():
            candidate = self.folder / f"{stem} ({number}).aera"
            number += 1
        return candidate

    def _inspect(self, path):
        """Read and validate a company file with the browser engine. Raises before anything is published."""
        snapshot = CompanyStore(path).read()
        self.server.engine.inspect(snapshot.native_payload, snapshot.metadata)
        return snapshot

    def _opened(self):
        """What the page needs to show a file: a ready session, or a sign-in when the file has users."""
        snapshot = self._inspect(self.path)
        name = snapshot.metadata.get("name", self.path.stem)
        out = {"path": str(self.path), "name": name, "file": self.path.name,
               "dirty": str(self.path) in self._dirty, "sign_in": security.user_count(CompanyStore(self.path)) > 0,
               "encrypted": encryption.is_encrypted(self.path)}
        self.server.sessions.clear()
        if not out["sign_in"]:
            token = secrets.token_urlsafe(32)
            self.server.sessions[token] = {"path": str(self.path), "username": USER, "role": "admin", "local": True}
            out.update(token=token, user={"username": USER, "role": "admin"})
        return json.dumps(out)

    def status(self):
        """The open company and whether it has changes that have not been downloaded."""
        if self.path is None or not self.path.is_file():
            raise ValueError("No company file is open.")
        snapshot = CompanyStore(self.path).read()
        return json.dumps({"path": str(self.path), "name": snapshot.metadata.get("name", self.path.stem),
                           "file": self.path.name, "dirty": str(self.path) in self._dirty})

    def new(self, name):
        name = str(name).strip()
        if not name:
            raise ValueError("Give the company a name.")
        target = self._target(name)
        try:
            services.create_company_file(self.server.engine, target, name)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        self.path = target
        self._dirty.discard(str(target))
        return self._opened()

    def example(self):
        target = self._target("Aera example company")
        try:
            sample_company.create(target, self.server.engine)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        self.path = target
        self._dirty.discard(str(target))
        return self._opened()

    def upload(self, name, data):
        """Open a copy of an uploaded company file. The current file stays intact if the upload is refused."""
        raw = bytes(data.to_py() if hasattr(data, "to_py") else data)
        incoming = self.folder / f".incoming-{secrets.token_hex(8)}.aera"
        incoming.write_bytes(raw)
        try:
            self._inspect(incoming)
        except Exception as error:
            incoming.unlink(missing_ok=True)
            raise ValueError(f"This file cannot be opened: {error}") from None
        target = self._target(Path(str(name)).stem)
        os.replace(incoming, target)
        self.path = target
        self._dirty.discard(str(target))
        return self._opened()

    def snapshot(self):
        """The current company file bytes, without changing the unsaved-changes flag (used for autosave)."""
        if self.path is None or not self.path.is_file():
            raise ValueError("No company file is open.")
        return self.path.read_bytes()

    def download(self):
        data = self.snapshot()
        self._dirty.discard(str(self.path))
        return data
