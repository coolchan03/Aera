"""Aera inside a web browser (GitHub Pages): the web app's own request handler, called directly, with no server.

Company files live in a private in-page workspace: nothing is sent anywhere. Opening, creating or uploading
a company never deletes another company's work file. A failed upload leaves the open company untouched.
The books are written by aera.xml_engine, because GnuCash itself cannot run in a browser.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path


def _install_pbkdf2_fallback():
    """Pyodide's hashlib has no pbkdf2_hmac. Provide the same function so encrypted company files work here."""
    if hasattr(hashlib, "pbkdf2_hmac"):
        return

    def pbkdf2_hmac(hash_name, password, salt, iterations, dklen=None):
        name = str(hash_name).lower().replace("-", "")
        if name != "sha256":
            raise ValueError(f"Unsupported PBKDF2 hash {hash_name!r} in the browser edition.")
        try:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            size = dklen if dklen is not None else hashlib.sha256().digest_size
            return PBKDF2HMAC(algorithm=hashes.SHA256(), length=size, salt=bytes(salt),
                              iterations=int(iterations)).derive(bytes(password))
        except Exception:
            pass
        # Last-resort standard PBKDF2-HMAC-SHA256 (RFC 8018), still deterministic and correct.
        password, salt = bytes(password), bytes(salt)
        size = dklen if dklen is not None else hashlib.sha256().digest_size
        blocks = (size + 31) // 32
        out = bytearray()
        for index in range(1, blocks + 1):
            u = hmac.new(password, salt + index.to_bytes(4, "big"), hashlib.sha256).digest()
            result = bytearray(u)
            for _ in range(1, int(iterations)):
                u = hmac.new(password, u, hashlib.sha256).digest()
                for offset in range(32):
                    result[offset] ^= u[offset]
            out.extend(result)
        return bytes(out[:size])

    hashlib.pbkdf2_hmac = pbkdf2_hmac


_install_pbkdf2_fallback()

from aera import encryption, security, web
from aera.storage import CompanyStore
from aera.ui import sample_company, services
from aera.xml_engine import XmlEngine

USER = "You"
_NON_MUTATING = re.compile(r"login|logout|preview|advice|ask|calculate|companies")
ARCHIVED_BANK_MESSAGE = ("SimpleFIN live bank feeds are archived and are not available in the browser edition. "
                         "Import a bank statement file instead.")
AI_BROWSER_MESSAGE = ("AI help needs the desktop or server edition, or a reachable model server. "
                      "The browser edition keeps every accounting screen and works without AI.")
OCR_BROWSER_MESSAGE = ("Reading receipt pictures and scanned statement pages needs Tesseract on the desktop "
                       "or server edition. PDF files with their own text layer can still be read here.")
SERVER_SIGN_IN_MESSAGE = ("Use the browser start screen to create or open a company file.")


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

    def _confine(self, value):
        """Resolve a browser-workspace path; relative paths are relative to the workspace, never the process."""
        candidate = Path(str(value))
        if not candidate.is_absolute():
            candidate = self.server.root / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.server.root):
            raise web.ApiError(403, "that path is outside the browser's company workspace")
        return str(resolved)

    def _default_backup_root(self):
        return str(self.server.root / "Aera backups")

    def _get_api_scoped(self, route, params, session):
        if route in ("/api/backups", "/api/backups/list"):
            params = dict(params)
            root = (params.get("root") or [""])[0]
            params["root"] = [self._confine(root) if root else self._default_backup_root()]
        if route == "/api/backup/schedule":
            self._require(session, "backup")
            ws = self._workspace_for(session, params.get("path", [session["path"]])[0])
            record = dict(services.read_backup_schedule(ws) or {})
            if not record.get("external_folder"):
                record.update(external_folder=self._default_backup_root(), keep=record.get("keep") or 30,
                              interval_days=record.get("interval_days") or 7)
            return web._json(self, 200, web._public_schedule(record, session["role"]))
        if route == "/api/banking/simplefin":
            return web._json(self, 200, {
                "credential": {"connected": False, "source": None, "host": "", "needs_relink": False,
                               "error": ARCHIVED_BANK_MESSAGE},
                "last_sync": None})
        if route == "/api/ai/provider":
            return web._json(self, 200, {
                "settings": {},
                "status": {"configured": True, "provider": "auto", "url": "", "model": "",
                           "api_key_set": False, "error": AI_BROWSER_MESSAGE},
                "credential": {"api_key_set": False, "host": ""}})
        return super()._get_api_scoped(route, params, session)

    def _create_company(self, body):
        raise web.ApiError(403, SERVER_SIGN_IN_MESSAGE)

    def _create_demo(self, body):
        raise web.ApiError(403, SERVER_SIGN_IN_MESSAGE)

    @staticmethod
    def _text_layer_only(data):
        """True when every PDF page has its own text layer (so no PDF renderer or OCR program is needed)."""
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted or not len(reader.pages):
                return False
            return all((page.extract_text() or "").strip() for page in reader.pages)
        except Exception:
            return False

    def _check_paths(self, body, keys):
        for key in keys:
            if key in body and body[key] not in (None, ""):
                if not isinstance(body[key], str):
                    raise web.ApiError(400, f"{key} must be text")
                body[key] = self._confine(body[key])

    def _post_api(self, route, session, body):
        # Server-only integrations explain themselves instead of trying to make a network call from the page.
        if route in ("/api/banking/sync", "/api/banking/simplefin/connect", "/api/banking/simplefin/revoke"):
            raise web.ApiError(503, ARCHIVED_BANK_MESSAGE)
        if route in ("/api/ai/ask", "/api/ai/categorize", "/api/ai/check", "/api/ai/provider", "/api/ai/key",
                     "/api/ai/settings"):
            raise web.ApiError(503, AI_BROWSER_MESSAGE)
        if route == "/api/ocr/receipt":
            raise web.ApiError(503, OCR_BROWSER_MESSAGE)
        if route == "/api/ocr/statement":
            try:
                raw = base64.b64decode(str(body.get("data_b64", "")).encode("ascii"), validate=True)
            except Exception:
                raw = b""
            if not self._text_layer_only(raw):
                raise web.ApiError(503, OCR_BROWSER_MESSAGE)
        if route == "/api/backup/schedule":
            return self._browser_save_schedule(session, body)
        if route == "/api/backup/run":
            return self._browser_run_backup(session, body)
        if route == "/api/backup/create" and not body.get("root"):
            body = dict(body, root=self._default_backup_root())
        self._check_paths(body, ("root", "folder", "destination", "external_folder"))
        # A local file can get its first user through the Users panel before sign-in exists. That first
        # account must be an admin; otherwise adding a limited user first would remove the local token
        # and leave nobody able to administer the company file.
        if route == "/api/users" and session.get("local"):
            if security.user_count(CompanyStore(session["path"])) == 0 and body.get("role", "user") != "admin":
                raise web.ApiError(400, "The first user of this company must be an admin. Nothing was saved.")
        return super()._post_api(route, session, body)

    # --- backups inside the browser workspace -------------------------------------------------
    def _browser_save_schedule(self, session, body):
        """A backup folder inside the browser workspace. The desktop rule (outside the company folder)
        cannot apply here because every file lives in one workspace folder."""
        self._require(session, "backup")
        ws = self._workspace_for(session, body.get("path", session["path"]))
        folder = self._confine(str(body.get("external_folder", "") or "").strip() or "Aera backups")
        keep, interval = body.get("keep", 30), body.get("interval_days", 7)
        if type(keep) is not int or not 1 <= keep <= 1000:
            raise web.ApiError(400, "keep must be an integer from 1 to 1000")
        if type(interval) is not int or not 1 <= interval <= 365:
            raise web.ApiError(400, "interval_days must be an integer from 1 to 365")
        Path(folder).mkdir(parents=True, exist_ok=True)
        with security.request_scope(session["path"], session["role"], session["username"]):
            from aera.backup_schedule import read_schedule
            from aera.company_records import update_group
            store = CompanyStore(ws.path)
            previous = read_schedule(store)
            record = {"external_folder": folder, "keep": keep, "interval_days": interval,
                      "last_backup": previous.get("last_backup")}
            update_group(store, "backup_schedule", lambda: {}, lambda _c: (record, record))
        return web._json(self, 200, web._public_schedule(record, session["role"]))

    def _browser_run_backup(self, session, body):
        self._require(session, "backup")
        ws = self._workspace_for(session, body.get("path", session["path"]))
        with security.request_scope(session["path"], session["role"], session["username"]):
            from aera.backup import backup_company, rotate_backups
            from aera.backup_schedule import is_due, read_schedule
            from aera.company_records import update_group
            store = CompanyStore(ws.path)
            schedule = dict(read_schedule(store) or {})
            # read_schedule returns every key, with None for a company that has never saved a schedule.
            schedule["external_folder"] = schedule.get("external_folder") or self._default_backup_root()
            schedule["keep"] = schedule.get("keep") or 30
            schedule["interval_days"] = schedule.get("interval_days") or 7
            folder = self._confine(schedule["external_folder"])
            Path(folder).mkdir(parents=True, exist_ok=True)
            moment = datetime.now(timezone.utc)
            if not body.get("force") and not is_due(schedule, moment):
                return web._json(self, 200, {"ran": False, "reason": "backup is not due yet",
                                             "last_backup": schedule.get("last_backup")})
            result = backup_company(ws.path, folder, now=moment)
            removed = rotate_backups(folder, int(schedule["keep"]))
            updated = dict(schedule, external_folder=folder, last_backup=moment.isoformat())
            update_group(store, "backup_schedule", lambda: {}, lambda _c: (updated, updated))
        return web._json(self, 200, {"ran": True, "backup": result, "removed": removed,
                                     "last_backup": updated["last_backup"]})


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

    def new(self, name, password=None):
        name = str(name).strip()
        if not name:
            raise ValueError("Give the company a name.")
        if password is not None and not isinstance(password, str):
            raise ValueError("The company password must be text.")
        target = self._target(name)
        try:
            services.create_company_file(self.server.engine, target, name, password=password or None)
        except Exception:
            encryption.forget_key(target)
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

    def _unlock(self, path, password):
        """Unlock an encrypted company at its final path; plain files and a supplied blank password are fine."""
        if not encryption.is_encrypted(path):
            return
        if not isinstance(password, str) or not password:
            raise ValueError("This company file is encrypted. Enter its company password to open it.")
        try:
            encryption.unlock_company(path, password)
        except encryption.EncryptionError as error:
            raise ValueError(str(error)) from None

    def upload(self, name, data, password=None):
        """Open a copy of an uploaded company file. The current file stays intact if the upload is refused."""
        raw = bytes(data.to_py() if hasattr(data, "to_py") else data)
        incoming = self.folder / f".incoming-{secrets.token_hex(8)}.aera"
        incoming.write_bytes(raw)
        target = None
        try:
            self._inspect_unlocked(incoming, password)
            target = self._target(Path(str(name)).stem)
            os.replace(incoming, target)
            key = encryption.key_for(incoming)
            encryption.forget_key(incoming)
            if key is not None:
                encryption.remember_key(target, key)
            # Inspect again at the final path so the remembered key and the published bytes are both proven.
            self._inspect(target)
        except Exception as error:
            encryption.forget_key(incoming)
            if target is not None:
                encryption.forget_key(target)
                target.unlink(missing_ok=True)
            incoming.unlink(missing_ok=True)
            raise ValueError(f"This file cannot be opened: {error}") from None
        self.path = target
        self._dirty.discard(str(target))
        return self._opened()

    def _inspect_unlocked(self, path, password):
        """Check a candidate upload, unlocking it first when it is encrypted."""
        self._unlock(path, password)
        self._inspect(path)

    def _name_of(self, path):
        """The saved company name from plaintext metadata, or the file stem if it cannot be read."""
        try:
            connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
            try:
                row = connection.execute("SELECT metadata FROM company_state WHERE singleton=1").fetchone()
            finally:
                connection.close()
            name = json.loads(row[0]).get("name") if row else None
            if isinstance(name, str) and name.strip():
                return name
        except (OSError, ValueError, sqlite3.Error):
            pass
        return Path(path).stem

    def files(self):
        """Companies kept in this page's work folder, so the person can switch without uploading again."""
        rows = []
        for path in self.folder.glob("*.aera"):
            if path.name.startswith(".") or not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            rows.append({"path": str(path), "file": path.name, "name": self._name_of(path),
                         "size": stat.st_size, "current": self.path is not None and Path(self.path) == path,
                         "encrypted": self._is_encrypted(path),
                         "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")})
        return json.dumps(sorted(rows, key=lambda row: row["file"].lower()))

    @staticmethod
    def _is_encrypted(path):
        try:
            return encryption.is_encrypted(path)
        except (OSError, ValueError, sqlite3.Error):
            return False

    def open_file(self, path, password=None):
        """Reopen a company already in this page's work folder. Files outside the folder are refused."""
        candidate = Path(str(path))
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            raise ValueError("That company file is not in this browser's work folder.") from None
        if not resolved.is_relative_to(self.folder) or resolved.suffix != ".aera" or not resolved.is_file():
            raise ValueError("That company file is not in this browser's work folder.")
        try:
            self._inspect_unlocked(resolved, password)
        except Exception as error:
            raise ValueError(f"This file cannot be opened: {error}") from None
        self.path = resolved
        self._dirty.discard(str(resolved))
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
