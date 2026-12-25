"""Users, roles and permission checks saved in the company file (records group "users").

Roles are a caller-visible policy in this module:
- admin: everything, including user management and overrides.
- manager: day-to-day bookkeeping, accounts, records, reconciliation, payroll, export; no user management.
- user: view, post journals, edit saved records (assets, loans), export; no edits or deletes of postings.

Passwords are stored as PBKDF2-HMAC-SHA256 hashes with a random salt; plaintext passwords are never
saved. Every decision is made by `require_permission`; web and UI write paths call it before writing.
"""
from contextlib import contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import re
import threading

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
    require_store(store, "users")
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
    require_store(store, "users")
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
    require_store(store, "users")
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


def current_user(path):
    """(username, role) for the signed-in desktop or MCP user of this company, or None."""
    return _SESSIONS.get(str(Path(path).resolve()))


# --- per-request role context (web server threads and the in-browser adapter) -----------------------

_REQUEST = threading.local()
_MISSING = object()


def _request_path(path):
    return str(Path(path).resolve())


@contextmanager
def request_scope(path, role, username=None):
    """Context manager marking this thread as serving an API request for one company path with a role.

    Web handlers wrap each authenticated request in request_scope so pure domain helpers below can
    enforce the caller's role when there is no desktop sign-in session. The previous scope is restored
    on exit, so nested calls and exceptions do not leak a role into later requests.
    """
    permissions_for(role)  # refuse an unknown role before any scope is entered
    key = _request_path(path)
    scopes = getattr(_REQUEST, "scopes", None)
    if scopes is None:
        scopes = {}
        _REQUEST.scopes = scopes
    previous = scopes.get(key, _MISSING)
    scopes[key] = (role, username)
    try:
        yield
    finally:
        if previous is _MISSING:
            scopes.pop(key, None)
        else:
            scopes[key] = previous


def current_request(path):
    """(username, role) of the API request scope for this company path, or None."""
    scopes = getattr(_REQUEST, "scopes", None)
    if not scopes:
        return None
    scope = scopes.get(_request_path(path))
    if scope is None:
        return None
    return (scope[1], scope[0])


def permit(path, action):
    """The signed-in or request username, or None in owner mode. Raises AccessDenied when the
    signed-in session or the active API request scope may not perform the action."""
    session = current_user(path)
    username = None
    if session is not None:
        require_permission(session[1], action)
        username = session[0]
    scope = current_request(path)
    if scope is not None:
        require_permission(scope[1], action)
        if username is None:
            username = scope[0]
    return username


def check_permission(path, action, *, role=None):
    """Raise AccessDenied when the signed-in session, the active API request scope, or the supplied
    API role may not do action.

    With none of these present, this is an owner-mode call (for example a local CLI or a test with no
    users); the service boundary still requires an explicit actor and explicit approval. When more than
    one is present, all must allow the action."""
    session = current_user(path)
    if session is not None:
        require_permission(session[1], action)
    scope = current_request(path)
    if scope is not None:
        require_permission(scope[1], action)
    if role is not None:
        require_permission(role, action)
    return True


def resolve_actor(path, action, actor=None, *, role=None):
    """The verified acting username for one service call, with its permission checked.

    A desktop/MCP session decides the actor and must allow the action. A request scope's username is
    used when there is no desktop session. Otherwise a web/API role must allow the action and the
    caller must name the actor. With none of these, actor is returned unchanged (owner mode, where the
    caller still needs explicit approval and an explicit actor at the boundary)."""
    check_permission(path, action, role=role)
    session = current_user(path)
    if session is not None:
        return session[0]
    scope = current_request(path)
    if scope is not None:
        if scope[0]:
            return scope[0]
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 200:
            raise AccessDenied("An explicit actor of at most 200 characters is required.")
        return actor.strip()
    if role is not None:
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 200:
            raise AccessDenied("An explicit actor of at most 200 characters is required.")
        return actor.strip()
    return actor


def effective_role(path, role=None):
    """Role to record with an audit event: the desktop/MCP session role, else the API request scope
    role, else the supplied API role, else None."""
    session = current_user(path)
    if session is not None:
        return session[1]
    scope = current_request(path)
    if scope is not None:
        return scope[1]
    return role


def _store_path(value):
    if isinstance(value, (str, Path)):
        return Path(value)
    candidate = getattr(value, "path", None)
    if candidate is None:
        raise SecurityError("A company store or path is required for a permission check.")
    return Path(candidate)


def require_store(value, action):
    """Permission check for a domain helper that takes a CompanyStore, a workspace or a path."""
    return permit(_store_path(value), action)
