"""Users, roles and permission checks saved in the company file (records group "users").

Roles are a caller-visible policy in this module:
- admin: everything, including user management and overrides.
- manager: day-to-day bookkeeping, accounts, records, reconciliation, payroll, export; no user management.
- user: view, post journals, edit saved records (assets, loans), export; no edits or deletes of postings.

Passwords are stored as PBKDF2-HMAC-SHA256 hashes with a random salt; plaintext passwords are never
saved. Every decision is made by `require_permission`; web and UI write paths call it before writing.
"""
import hashlib
import hmac
import os
from pathlib import Path
import re

from aera.company_records import load_state, update_group

ROLES = ("admin", "manager", "user")
ROLE_PERMISSIONS = {
    "admin": frozenset({"view", "post", "edit", "delete", "accounts", "records", "reconcile",
                        "payroll", "users", "export", "override", "backup", "ai"}),
    "manager": frozenset({"view", "post", "edit", "delete", "accounts", "records", "reconcile",
                          "payroll", "export", "backup", "ai"}),
    "user": frozenset({"view", "post", "records", "export", "ai"}),
}
ITERATIONS = 210_000
MIN_PASSWORD = 8
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


class SecurityError(ValueError):
    pass


class AccessDenied(PermissionError, ValueError):
    """Also a ValueError, so every screen that shows a refused action shows this one."""


def _users(store):
    raw = load_state(store).get("users") or {}
    if not isinstance(raw, dict):
        raise SecurityError("Saved users record is damaged.")
    return dict(raw)


def _normalise(username):
    if not isinstance(username, str):
        raise SecurityError("A username is required.")
    name = username.strip().lower()
    if not _USERNAME.fullmatch(name):
        raise SecurityError("Username must be 2 to 64 characters: letters, digits, dot, dash or underscore.")
    return name


def _hash(password, salt, iterations=ITERATIONS):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()


def _check_password(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise SecurityError(f"A password of at least {MIN_PASSWORD} characters is required.")


def list_users(store):
    """Saved users without password fields, sorted by username."""
    return [{key: value for key, value in record.items() if key in ("username", "role", "display_name", "active")}
            for _, record in sorted(_users(store).items())]


def user_count(store):
    return len(_users(store))


def create_user(store, username, password, role="user", display_name=""):
    """Add a new user. Refuses duplicate names and unknown roles."""
    name = _normalise(username)
    if role not in ROLES:
        raise SecurityError(f"Role must be one of {', '.join(ROLES)}.")
    _check_password(password)
    salt = os.urandom(16)
    record = {"username": name, "role": role, "display_name": str(display_name or name),
              "active": True, "salt": salt.hex(), "iterations": ITERATIONS,
              "password_hash": _hash(password, salt)}

    def mutate(current):
        users = dict(current) if isinstance(current, dict) else {}
        if name in users:
            raise SecurityError(f"User {name} already exists.")
        users[name] = record
        return users, record

    update_group(store, "users", dict, mutate)
    return {key: value for key, value in record.items() if key != "password_hash" and key != "salt"}


def set_role(store, username, role):
    name = _normalise(username)
    if role not in ROLES:
        raise SecurityError(f"Role must be one of {', '.join(ROLES)}.")

    def mutate(current):
        users = dict(current) if isinstance(current, dict) else {}
        if name not in users:
            raise SecurityError(f"User {name} does not exist.")
        if users[name]["role"] == "admin" and role != "admin":
            if sum(1 for u in users.values() if u["role"] == "admin" and u.get("active", True)) <= 1:
                raise SecurityError("At least one active admin must remain.")
        users[name] = dict(users[name], role=role)
        return users, users[name]

    return update_group(store, "users", dict, mutate)


def set_active(store, username, active):
    name = _normalise(username)
    if type(active) is not bool:
        raise SecurityError("Active flag must be true or false.")

    def mutate(current):
        users = dict(current) if isinstance(current, dict) else {}
        if name not in users:
            raise SecurityError(f"User {name} does not exist.")
        if not active and users[name]["role"] == "admin" and users[name].get("active", True):
            if sum(1 for u in users.values() if u["role"] == "admin" and u.get("active", True)) <= 1:
                raise SecurityError("At least one active admin must remain.")
        users[name] = dict(users[name], active=active)
        return users, users[name]

    return update_group(store, "users", dict, mutate)


def authenticate(store, username, password):
    """Return the public user record when username and password match an active user."""
    try:
        name = _normalise(username)
    except SecurityError:
        raise SecurityError("Wrong username or password.") from None
    record = _users(store).get(name)
    if record is None or not record.get("active", True) or not isinstance(password, str):
        raise SecurityError("Wrong username or password.")
    salt = bytes.fromhex(record["salt"])
    expected = record["password_hash"]
    actual = _hash(password, salt, record.get("iterations", ITERATIONS))
    if not hmac.compare_digest(expected, actual):
        raise SecurityError("Wrong username or password.")
    return {key: value for key, value in record.items() if key not in ("password_hash", "salt", "iterations")}


def permissions_for(role):
    if role not in ROLE_PERMISSIONS:
        raise SecurityError(f"Unknown role {role!r}.")
    return ROLE_PERMISSIONS[role]


def require_permission(role, action):
    """Raise AccessDenied unless the role may perform the action."""
    if role not in ROLE_PERMISSIONS:
        raise AccessDenied(f"Unknown role {role!r}.")
    if action not in ROLE_PERMISSIONS[role]:
        raise AccessDenied(f"Role {role!r} may not {action}.")
    return True


# --- signed-in user for this process (the desktop app; the web server keeps its own sessions) --------

_SESSIONS = {}  # resolved company path -> (username, role)


def sign_in(path, user):
    _SESSIONS[str(Path(path).resolve())] = (user["username"], user["role"])


def sign_out_all():
    _SESSIONS.clear()


def permit(path, action):
    """The signed-in username, or None when this company has no desktop sign-in. Raises AccessDenied
    when the signed-in role may not perform the action."""
    session = _SESSIONS.get(str(Path(path).resolve()))
    if session is None:
        return None
    require_permission(session[1], action)
    return session[0]
