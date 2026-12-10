"""Authenticated encrypted backup envelope for company bytes."""
import struct
import secrets
import os
from pathlib import Path
from time import time_ns
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


class BackupError(ValueError):
    pass


_MAGIC = b"AERA-BACKUP-1\0"
_FILE_MAGIC = b"AERA-COMPANY-1\0"
_SALT_SIZE = 16
_NONCE_SIZE = 12
_KEY_SIZE = 32
_N, _R, _P = 2 ** 15, 8, 1


def _validate_password(password):
    if not isinstance(password, str) or len(password) < 8 or not password.strip():
        raise BackupError("Backup passwords must contain at least 8 non-whitespace characters.")


def _key(password, salt):
    _validate_password(password)
    return Scrypt(salt=salt, length=_KEY_SIZE, n=_N, r=_R, p=_P).derive(password.encode("utf-8"))


def encrypt_backup(payload, password, context=b""):
    if not isinstance(payload, bytes) or not payload:
        raise BackupError("A nonempty company payload is required.")
    if not isinstance(context, bytes):
        raise BackupError("Backup context must be bytes.")
    if len(context) > 255:
        raise BackupError("Backup context is too large.")
    salt, nonce = secrets.token_bytes(_SALT_SIZE), secrets.token_bytes(_NONCE_SIZE)
    associated = _MAGIC + context
    ciphertext = AESGCM(_key(password, salt)).encrypt(nonce, payload, associated)
    return _MAGIC + struct.pack("!B", len(context)) + context + salt + nonce + ciphertext


def decrypt_backup(envelope, password, context=b""):
    if not isinstance(envelope, bytes) or not envelope.startswith(_MAGIC):
        raise BackupError("Backup envelope is invalid.")
    if not isinstance(context, bytes):
        raise BackupError("Backup context must be bytes.")
    if len(context) > 255:
        raise BackupError("Backup context is too large.")
    header = len(_MAGIC)
    if len(envelope) < header + 1:
        raise BackupError("Backup envelope is truncated.")
    context_size = envelope[header]
    start = header + 1
    end = start + context_size
    if len(envelope) < end + _SALT_SIZE + _NONCE_SIZE + 16:
        raise BackupError("Backup envelope is truncated.")
    stored_context = envelope[start:end]
    if stored_context != context:
        raise BackupError("Backup context does not match the company.")
    salt = envelope[end:end + _SALT_SIZE]
    nonce = envelope[end + _SALT_SIZE:end + _SALT_SIZE + _NONCE_SIZE]
    ciphertext = envelope[end + _SALT_SIZE + _NONCE_SIZE:]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, ciphertext, _MAGIC + context)
    except Exception as error:
        raise BackupError("Backup authentication failed.") from error


def backup_context(envelope):
    """Read the authenticated context label without attempting decryption."""
    if not isinstance(envelope, bytes) or not envelope.startswith(_MAGIC):
        raise BackupError("Backup envelope is invalid.")
    header = len(_MAGIC)
    if len(envelope) < header + 1:
        raise BackupError("Backup envelope is truncated.")
    size = envelope[header]
    end = header + 1 + size
    if len(envelope) < end + _SALT_SIZE + _NONCE_SIZE + 16:
        raise BackupError("Backup envelope is truncated.")
    return envelope[header + 1:end]


def rotate_backup_key(envelope, old_password, new_password, context=b""):
    """Authenticate an existing backup and re-encrypt it under a new password."""
    payload = decrypt_backup(envelope, old_password, context)
    return encrypt_backup(payload, new_password, context)


def encrypt_company_file(payload, password, context=b""):
    """Encrypt a company SQLite envelope with authenticated encryption."""
    if not isinstance(payload, bytes) or not payload:
        raise BackupError("A nonempty company payload is required.")
    if not isinstance(context, bytes) or len(context) > 255:
        raise BackupError("Company file context is invalid.")
    salt, nonce = secrets.token_bytes(_SALT_SIZE), secrets.token_bytes(_NONCE_SIZE)
    associated = _FILE_MAGIC + context
    ciphertext = AESGCM(_key(password, salt)).encrypt(nonce, payload, associated)
    return (_FILE_MAGIC + struct.pack("!B", len(context)) + context + salt + nonce + ciphertext)


def decrypt_company_file(envelope, password, context=b""):
    """Authenticate and decrypt a company SQLite envelope."""
    if not isinstance(envelope, bytes) or not envelope.startswith(_FILE_MAGIC):
        raise BackupError("Company file envelope is invalid.")
    if not isinstance(context, bytes) or len(context) > 255:
        raise BackupError("Company file context is invalid.")
    header = len(_FILE_MAGIC)
    if len(envelope) < header + 1:
        raise BackupError("Company file envelope is truncated.")
    context_size = envelope[header]
    start, end = header + 1, header + 1 + context_size
    if len(envelope) < end + _SALT_SIZE + _NONCE_SIZE + 16:
        raise BackupError("Company file envelope is truncated.")
    if envelope[start:end] != context:
        raise BackupError("Company file context does not match.")
    salt = envelope[end:end + _SALT_SIZE]
    nonce = envelope[end + _SALT_SIZE:end + _SALT_SIZE + _NONCE_SIZE]
    ciphertext = envelope[end + _SALT_SIZE + _NONCE_SIZE:]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, ciphertext, _FILE_MAGIC + context)
    except Exception as error:
        raise BackupError("Company file authentication failed.") from error


def _write_private(path, payload):
    """Write sensitive bytes with private permissions before they become visible."""
    if not isinstance(payload, bytes) or not payload:
        raise BackupError("A nonempty payload is required.")
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(payload)
            stream.flush()
        os.fsync(descriptor)
    except BaseException:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        raise
    finally:
        os.close(descriptor)


class BackupRotator:
    def __init__(self, directory, *, keep=5):
        self.directory = Path(directory).absolute()
        if type(keep) is not int or keep < 1:
            raise BackupError("Backup retention must be at least one.")
        self.keep = keep
        self.directory.mkdir(parents=True, exist_ok=True)

    def list(self):
        def created_ns(path):
            try:
                prefix, timestamp, suffix = path.name.split("-", 2)
                if prefix != "aera" or not suffix.endswith(".backup"):
                    raise ValueError
                return int(timestamp)
            except ValueError:
                # Legacy or externally named files have no embedded timestamp.
                return path.stat().st_mtime_ns

        return sorted(self.directory.glob("aera-*.backup"),
                      key=created_ns, reverse=True)

    def verify(self, password, context=b""):
        """Authenticate every retained backup and return newest-first paths."""
        paths = tuple(self.list())
        for path in paths:
            try:
                decrypt_backup(path.read_bytes(), password, context)
            except (OSError, BackupError) as error:
                raise BackupError(f"Backup verification failed for {path.name}.") from error
        return paths

    def restore_latest(self, password, context=b""):
        """Authenticate and return the newest retained company payload."""
        paths = self.verify(password, context)
        if not paths:
            raise BackupError("No retained backup is available for restore.")
        return decrypt_backup(paths[0].read_bytes(), password, context)

    def save(self, payload, password, context=b""):
        envelope = encrypt_backup(payload, password, context)
        target = self.directory / f"aera-{time_ns()}-{uuid4().hex}.backup"
        staged = self.directory / f".{target.name}.tmp"
        try:
            _write_private(staged, envelope)
            staged.replace(target)
            for old in self.list()[self.keep:]:
                old.unlink()
        finally:
            if staged.exists():
                staged.unlink()
        return target
