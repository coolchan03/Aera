"""Durable local authentication and company-scoped role sessions."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3

from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .permissions import PermissionDenied, Role, UserPermissions


class AuthenticationError(PermissionError):
    """Authentication or session verification failed."""


@dataclass(frozen=True)
class AuthenticatedSession:
    token: str
    user_id: str
    permissions: UserPermissions
    expires_at: datetime


class AuthenticationStore:
    """Store password verifiers and hashed, expiring sessions in local SQLite."""

    _SCRYPT_N = 2 ** 15
    _SCRYPT_R = 8
    _SCRYPT_P = 1

    def __init__(self, path, *, session_lifetime_seconds=12 * 60 * 60,
                 idle_timeout_seconds=30 * 60):
        if type(session_lifetime_seconds) is not int or session_lifetime_seconds < 60:
            raise AuthenticationError("Session lifetime must be at least one minute.")
        if type(idle_timeout_seconds) is not int or idle_timeout_seconds < 60:
            raise AuthenticationError("Session idle timeout must be at least one minute.")
        self.path = Path(path).absolute()
        self.session_lifetime_seconds = session_lifetime_seconds
        self.idle_timeout_seconds = idle_timeout_seconds
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def _instant(value=None):
        value = value or datetime.now(timezone.utc)
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise AuthenticationError("Authentication timestamps must include a timezone.")
        return value.astimezone(timezone.utc)

    @classmethod
    def _password_digest(cls, password, salt):
        if not isinstance(password, str) or len(password) < 12 or not password.strip():
            raise AuthenticationError("Passwords must contain at least 12 non-whitespace characters.")
        return Scrypt(salt=salt, length=32, n=cls._SCRYPT_N,
                      r=cls._SCRYPT_R, p=cls._SCRYPT_P).derive(password.encode("utf-8"))

    @staticmethod
    def _user_key(user_id):
        if not isinstance(user_id, str) or not user_id.strip() or len(user_id.strip()) > 128:
            raise AuthenticationError("User ID must contain 1 to 128 characters.")
        return user_id.strip()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @staticmethod
    @contextmanager
    def _transaction(connection):
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    def _initialize(self):
        try:
            with closing(self._connect()) as connection:
                connection.executescript(
                    "CREATE TABLE IF NOT EXISTS auth_users ("
                    "user_id TEXT PRIMARY KEY, role TEXT NOT NULL, company_ids TEXT NOT NULL, "
                    "salt BLOB NOT NULL, password_digest BLOB NOT NULL, active INTEGER NOT NULL, "
                    "created_at TEXT NOT NULL, password_changed_at TEXT NOT NULL);"
                    "CREATE TABLE IF NOT EXISTS auth_sessions ("
                    "token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES auth_users(user_id), "
                    "created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, expires_at TEXT NOT NULL);"
                    "CREATE TABLE IF NOT EXISTS auth_events ("
                    "event_id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, "
                    "actor_id TEXT, subject_id TEXT, occurred_at TEXT NOT NULL);")
            if not self.path.exists():
                raise AuthenticationError("Authentication database was not created.")
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        except (OSError, sqlite3.Error) as error:
            raise AuthenticationError("Authentication storage could not be initialized.") from error

    def _insert_user(self, connection, user_id, password, role, company_ids, now):
        if not isinstance(role, Role):
            raise AuthenticationError("An explicit user role is required.")
        try:
            permissions = UserPermissions(user_id, role, company_ids)
        except (TypeError, ValueError) as error:
            raise AuthenticationError("User role or company scope is invalid.") from error
        salt = secrets.token_bytes(16)
        digest = self._password_digest(password, salt)
        try:
            connection.execute(
                "INSERT INTO auth_users(user_id,role,company_ids,salt,password_digest,active,"
                "created_at,password_changed_at) VALUES(?,?,?,?,?,1,?,?)",
                (permissions.user_id, permissions.role.value,
                 json.dumps(permissions.company_ids, separators=(",", ":")),
                 salt, digest, now.isoformat(), now.isoformat()))
        except sqlite3.IntegrityError as error:
            raise AuthenticationError("User ID already exists.") from error
        return permissions

    def bootstrap_admin(self, user_id, password, *, now=None):
        """Create the first local administrator exactly once."""
        timestamp = self._instant(now)
        try:
            with closing(self._connect()) as connection:
                with self._transaction(connection):
                    if connection.execute("SELECT 1 FROM auth_users LIMIT 1").fetchone():
                        raise AuthenticationError("Initial administrator has already been created.")
                    permissions = self._insert_user(connection, user_id, password, Role.ADMIN, (), timestamp)
                    connection.execute(
                        "INSERT INTO auth_events(action,actor_id,subject_id,occurred_at) "
                        "VALUES('admin.bootstrapped',?,?,?)",
                        (permissions.user_id, permissions.user_id, timestamp.isoformat()))
                    return permissions
        except AuthenticationError:
            raise
        except sqlite3.Error as error:
            raise AuthenticationError("Initial administrator could not be created.") from error

    def _permissions(self, row):
        try:
            role = Role(row["role"])
            company_ids = json.loads(row["company_ids"])
            return UserPermissions(row["user_id"], role, tuple(company_ids))
        except (ValueError, TypeError, KeyError) as error:
            raise AuthenticationError("Stored user authorization data is invalid.") from error

    def _issue_session(self, connection, row, now):
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        expires = now + timedelta(seconds=self.session_lifetime_seconds)
        connection.execute("INSERT INTO auth_sessions(token_hash,user_id,created_at,last_seen_at,expires_at) "
                           "VALUES(?,?,?,?,?)",
                           (token_hash, row["user_id"], now.isoformat(), now.isoformat(), expires.isoformat()))
        connection.execute("INSERT INTO auth_events(action,actor_id,subject_id,occurred_at) "
                           "VALUES('login',?,?,?)", (row["user_id"], row["user_id"], now.isoformat()))
        return AuthenticatedSession(token, row["user_id"], self._permissions(row), expires)

    def login(self, user_id, password, *, now=None):
        timestamp = self._instant(now)
        try:
            key = self._user_key(user_id)
            with closing(self._connect()) as connection:
                row = connection.execute("SELECT * FROM auth_users WHERE user_id=? AND active=1",
                                         (key,)).fetchone()
                if row is None:
                    # Use a per-process dummy salt path so absent IDs do not have a near-zero response.
                    self._password_digest(password, b"Aera-auth-dummy!!")
                    raise AuthenticationError("User ID or password is incorrect.")
                try:
                    observed = self._password_digest(password, row["salt"])
                except AuthenticationError:
                    # Perform the same key derivation for malformed/short password attempts.
                    self._password_digest("invalid synthetic password", row["salt"])
                    raise
                if not hmac.compare_digest(observed, row["password_digest"]):
                    raise AuthenticationError("User ID or password is incorrect.")
                with self._transaction(connection):
                    return self._issue_session(connection, row, timestamp)
        except AuthenticationError:
            raise
        except (OSError, sqlite3.Error) as error:
            raise AuthenticationError("Sign-in could not be completed.") from error

    def authenticate(self, token, *, now=None):
        timestamp = self._instant(now)
        if not isinstance(token, str) or len(token) < 32:
            raise AuthenticationError("Session is invalid or expired.")
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        try:
            with closing(self._connect()) as connection:
                invalid = False
                authenticated = None
                with self._transaction(connection):
                    row = connection.execute(
                        "SELECT s.*,u.user_id,u.role,u.company_ids,u.active FROM auth_sessions s "
                        "JOIN auth_users u ON u.user_id=s.user_id WHERE s.token_hash=?",
                        (token_hash,)).fetchone()
                    if row is None or not row["active"]:
                        raise AuthenticationError("Session is invalid or expired.")
                    last_seen = datetime.fromisoformat(row["last_seen_at"])
                    expires = datetime.fromisoformat(row["expires_at"])
                    if (timestamp < last_seen or timestamp >= expires or
                            timestamp - last_seen > timedelta(seconds=self.idle_timeout_seconds)):
                        connection.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))
                        invalid = True
                    else:
                        connection.execute("UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?",
                                           (timestamp.isoformat(), token_hash))
                        authenticated = AuthenticatedSession(
                            token, row["user_id"], self._permissions(row), expires)
                if invalid:
                    raise AuthenticationError("Session is invalid or expired.")
                return authenticated
        except AuthenticationError:
            raise
        except (OSError, sqlite3.Error, ValueError) as error:
            raise AuthenticationError("Session could not be verified.") from error

    def logout(self, token, *, now=None):
        if not isinstance(token, str) or len(token) < 32:
            return False
        timestamp = self._instant(now)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        try:
            with closing(self._connect()) as connection:
                with self._transaction(connection):
                    row = connection.execute("SELECT user_id FROM auth_sessions WHERE token_hash=?",
                                             (token_hash,)).fetchone()
                    connection.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))
                    if row is not None:
                        connection.execute("INSERT INTO auth_events(action,actor_id,subject_id,occurred_at) "
                                           "VALUES('logout',?,?,?)",
                                           (row["user_id"], row["user_id"], timestamp.isoformat()))
                    return row is not None
        except sqlite3.Error as error:
            raise AuthenticationError("Sign-out could not be completed.") from error

    def add_user(self, actor_token, user_id, password, role, company_ids=(), *, now=None):
        timestamp = self._instant(now)
        actor = self.authenticate(actor_token, now=timestamp)
        actor.permissions.authorize("manage_permissions")
        try:
            with closing(self._connect()) as connection:
                with self._transaction(connection):
                    row = connection.execute("SELECT * FROM auth_users WHERE user_id=?",
                                             (actor.user_id,)).fetchone()
                    if row is None or not row["active"]:
                        raise AuthenticationError("Administrator session was revoked.")
                    permissions = self._insert_user(connection, user_id, password, role,
                                                    company_ids, timestamp)
                    connection.execute("INSERT INTO auth_events(action,actor_id,subject_id,occurred_at) "
                                       "VALUES('user.added',?,?,?)",
                                       (actor.user_id, permissions.user_id, timestamp.isoformat()))
                    return permissions
        except (AuthenticationError, PermissionDenied):
            raise
        except sqlite3.Error as error:
            raise AuthenticationError("User account could not be created.") from error

    def rotate_password(self, token, current_password, new_password, *, now=None):
        timestamp = self._instant(now)
        session = self.authenticate(token, now=timestamp)
        try:
            with closing(self._connect()) as connection:
                with self._transaction(connection):
                    row = connection.execute("SELECT * FROM auth_users WHERE user_id=? AND active=1",
                                             (session.user_id,)).fetchone()
                    if row is None:
                        raise AuthenticationError("User account is inactive.")
                    observed = self._password_digest(current_password, row["salt"])
                    if not hmac.compare_digest(observed, row["password_digest"]):
                        raise AuthenticationError("Current password is incorrect.")
                    salt = secrets.token_bytes(16)
                    digest = self._password_digest(new_password, salt)
                    connection.execute("UPDATE auth_users SET salt=?,password_digest=?,password_changed_at=? "
                                       "WHERE user_id=?", (salt, digest, timestamp.isoformat(), session.user_id))
                    connection.execute("DELETE FROM auth_sessions WHERE user_id=?", (session.user_id,))
                    connection.execute("INSERT INTO auth_events(action,actor_id,subject_id,occurred_at) "
                                       "VALUES('password.rotated',?,?,?)",
                                       (session.user_id, session.user_id, timestamp.isoformat()))
        except AuthenticationError:
            raise
        except sqlite3.Error as error:
            raise AuthenticationError("Password could not be changed.") from error

    def reset_password(self, actor_token, user_id, new_password, *, now=None):
        timestamp = self._instant(now)
        actor = self.authenticate(actor_token, now=timestamp)
        actor.permissions.authorize("manage_permissions")
        key = self._user_key(user_id)
        salt = secrets.token_bytes(16)
        digest = self._password_digest(new_password, salt)
        try:
            with closing(self._connect()) as connection:
                with self._transaction(connection):
                    changed = connection.execute(
                        "UPDATE auth_users SET salt=?,password_digest=?,password_changed_at=? "
                        "WHERE user_id=? AND active=1", (salt, digest, timestamp.isoformat(), key)).rowcount
                    if changed != 1:
                        raise AuthenticationError("User account was not found or is inactive.")
                    connection.execute("DELETE FROM auth_sessions WHERE user_id=?", (key,))
                    connection.execute("INSERT INTO auth_events(action,actor_id,subject_id,occurred_at) "
                                       "VALUES('password.reset',?,?,?)",
                                       (actor.user_id, key, timestamp.isoformat()))
        except (AuthenticationError, PermissionDenied):
            raise
        except sqlite3.Error as error:
            raise AuthenticationError("Password reset could not be completed.") from error
