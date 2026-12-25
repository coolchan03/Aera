"""Machine-local SimpleFIN credential lifecycle: claim, store, status, re-link and revoke.

The access URL holds long-lived HTTP Basic credentials for the user's bank data. It is never written
to the company file. It is stored here in a small JSON file that only the owner can read or write
(mode 0600 on POSIX, inside a directory created with mode 0700). AERA_SIMPLEFIN_ACCESS_URL overrides
the saved credential for one process; AERA_SIMPLEFIN_STORE overrides the file location.

The file is not encrypted at rest: its protection is the operating system's file permissions. Keep
it out of backups and shares. This module never prints or returns the access URL except through
Credential.reveal() to the HTTP adapter.
"""
import hashlib
import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

from aera.feeds import Credential
from aera.simplefin import (SimpleFinAdapter, access_url_host, redaction_values, sanitize_text,
                            validate_access_url)

ENV_ACCESS_URL = "AERA_SIMPLEFIN_ACCESS_URL"
ENV_STORE = "AERA_SIMPLEFIN_STORE"
ENV_SETUP_TOKEN = "AERA_SIMPLEFIN_SETUP_TOKEN"
STORE_VERSION = 1


class SimpleFinStoreError(ValueError):
    """The machine-local SimpleFIN credential file cannot be used safely. Re-link the connection."""


def default_store_path(environ=None):
    """The machine-local credential file path. AERA_SIMPLEFIN_STORE overrides it."""
    env = os.environ if environ is None else environ
    override = (env.get(ENV_STORE) or "").strip()
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        root = env.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "Aera" / "simplefin.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Aera" / "simplefin.json"
    root = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(root) / "aera" / "simplefin.json"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SimpleFinCredentialStore:
    """One machine-local SimpleFIN credential file with owner-only permissions."""

    def __init__(self, path=None, *, environ=None, allow_local_http=False):
        self.environ = os.environ if environ is None else environ
        self.path = Path(path).expanduser() if path is not None else default_store_path(self.environ)
        self.allow_local_http = bool(allow_local_http)

    def _check_permissions(self):
        if os.name != "posix":
            return
        try:
            mode = stat.S_IMODE(os.stat(self.path).st_mode)
        except FileNotFoundError:
            return
        if mode & 0o077:
            raise SimpleFinStoreError(
                "The SimpleFIN credential file can be read by other users. Set its permissions to 600, "
                "or revoke it and link the bank again.")

    def _read_record(self):
        if not self.path.exists():
            return None
        self._check_permissions()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            raise SimpleFinStoreError("The saved SimpleFIN credential is damaged. Link the bank again.") from None
        if not isinstance(data, dict) or data.get("version") != STORE_VERSION \
                or data.get("provider") != "simplefin" or not isinstance(data.get("access_url"), str):
            raise SimpleFinStoreError("The saved SimpleFIN credential is damaged. Link the bank again.")
        return data

    def _write_record(self, record):
        directory = self.path.parent
        created = not directory.exists()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if created and os.name == "posix":
            os.chmod(directory, 0o700)
        temporary = directory / f".{self.path.name}.{os.getpid()}.tmp"
        payload = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            descriptor = os.open(temporary, flags, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name == "posix":
                os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
            if os.name == "posix":
                os.chmod(self.path, 0o600)
        except OSError as error:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise SimpleFinStoreError("The SimpleFIN credential could not be saved on this computer.") from error

    def load(self):
        """The saved Credential, or None. Raises SimpleFinStoreError for a damaged or unsafe file."""
        record = self._read_record()
        if record is None:
            return None
        try:
            access_url = validate_access_url(record["access_url"], self.allow_local_http)
        except Exception:
            raise SimpleFinStoreError("The saved SimpleFIN credential is not valid. Link the bank again.") from None
        return Credential("simplefin", access_url)

    def save(self, access_url):
        """Validate and save the access URL; returns public status (never the secret)."""
        value = validate_access_url(access_url, self.allow_local_http)
        record = {"version": STORE_VERSION, "provider": "simplefin", "access_url": value,
                  "saved_at": _now(), "needs_relink": False, "last_error": None}
        self._write_record(record)
        return self.status()

    def revoke(self):
        """Remove the saved credential. Returns True when a file was removed."""
        if not self.path.exists():
            return False
        try:
            with open(self.path, "r+b") as handle:
                handle.seek(0)
                handle.write(b"\0" * 32)
                handle.flush()
                os.fsync(handle.fileno())
            self.path.unlink()
        except FileNotFoundError:
            return False
        except OSError as error:
            raise SimpleFinStoreError("The SimpleFIN credential could not be revoked on this computer.") from error
        return True

    def mark_needs_relink(self, reason):
        """Remember that the provider rejected the credential. The secret stays in the file until re-linked."""
        record = self._read_record()
        if record is None:
            return
        record = dict(record, needs_relink=True,
                      last_error=sanitize_text(reason, *redaction_values(record["access_url"]), limit=300) or
                      "SimpleFIN rejected the saved credential. Link the bank again.")
        self._write_record(record)

    def mark_ok(self):
        """Clear a previous re-link warning after a successful sync."""
        record = self._read_record()
        if record is None or (not record.get("needs_relink") and not record.get("last_error")):
            return
        record = dict(record, needs_relink=False, last_error=None)
        self._write_record(record)

    def status(self):
        """Public state for a screen: connected, source, host and any re-link message. No secret."""
        base = {"connected": False, "source": None, "host": None, "needs_relink": False,
                "error": None, "stored_at": None, "path": str(self.path)}
        env_url = ((self.environ or {}).get(ENV_ACCESS_URL) or "").strip()
        if env_url:
            try:
                host = access_url_host(env_url, self.allow_local_http)
            except Exception:
                return {**base, "source": "environment",
                        "error": "The access URL in AERA_SIMPLEFIN_ACCESS_URL is not valid."}
            return {**base, "connected": True, "source": "environment", "host": host}
        try:
            record = self._read_record()
            if record is None:
                return base
            host = access_url_host(record["access_url"], self.allow_local_http)
        except SimpleFinStoreError as error:
            return {**base, "error": str(error)}
        except Exception:
            return {**base, "error": "The saved SimpleFIN credential is not valid. Link the bank again."}
        return {**base, "connected": True, "source": "store", "host": host,
                "needs_relink": bool(record.get("needs_relink")),
                "error": sanitize_text(record.get("last_error"), *redaction_values(record["access_url"]),
                                       limit=300) or None,
                "stored_at": record.get("saved_at")}


def company_store_path(company_path, environ=None):
    """The machine-local credential file for one company file. AERA_SIMPLEFIN_STORE overrides it.

    Without the override, each company file gets its own credential file (a hash of its resolved path
    is added to the store name), so one company's link cannot read or replace another company's link.
    """
    env = os.environ if environ is None else environ
    override = (env.get(ENV_STORE) or "").strip()
    if override:
        return Path(override).expanduser()
    base = default_store_path(env)
    digest = hashlib.sha256(str(Path(company_path).resolve()).encode("utf-8")).hexdigest()[:16]
    return base.parent / f"{base.stem}-{digest}{base.suffix}"


def for_company(company_path, *, environ=None, allow_local_http=False):
    """A credential store scoped to one company file."""
    return SimpleFinCredentialStore(path=company_store_path(company_path, environ), environ=environ,
                                    allow_local_http=allow_local_http)


def resolve_access_url(environ=None, store=None):
    """(access URL or None, source) where source is 'environment', 'store' or None.

    AERA_SIMPLEFIN_ACCESS_URL takes precedence over the saved credential.
    """
    env = os.environ if environ is None else environ
    env_url = ((env.get(ENV_ACCESS_URL) or "")).strip()
    if env_url:
        return env_url, "environment"
    store = store or SimpleFinCredentialStore(environ=env)
    credential = store.load()
    if credential is None:
        return None, None
    return credential.reveal(), "store"


def connect(store, setup_token, *, adapter=None):
    """Claim a setup token and save the returned access URL. Returns public status, not the secret."""
    adapter = adapter or SimpleFinAdapter(allow_local_http=store.allow_local_http)
    access_url = adapter.claim(setup_token)
    return store.save(access_url)


def link_access_url(store, access_url):
    """Save an already obtained access URL (for example one copied from SimpleFIN Bridge)."""
    return store.save(access_url)
