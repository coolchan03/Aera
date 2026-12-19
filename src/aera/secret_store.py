"""Protected local storage for one bank-feed access secret (for example the SimpleFIN access URL).

On Windows the secret is encrypted with the user-scoped Data Protection API (DPAPI) before it is
written, so the file does not contain the plain text and another Windows user cannot decrypt it.
On other platforms saving is refused; use the AERA_SIMPLEFIN_ACCESS_URL environment variable there.
The secret is never written to a company file, a log or an error message.
"""
import ctypes
import os
import re
from pathlib import Path

SECRET_NAME = "simplefin"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")


class SecretStoreError(ValueError):
    pass


def supported():
    """True when this platform has a protected local store (Windows DPAPI)."""
    return os.name == "nt"


def _check_name(name):
    if not isinstance(name, str) or not _NAME.match(name):
        raise SecretStoreError("secret name must be lowercase letters, digits or dashes")
    return name


def _dpapi(data, *, unprotect):
    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buffer = ctypes.create_string_buffer(data, len(data))
    source = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    target = DataBlob()
    call = crypt32.CryptUnprotectData if unprotect else crypt32.CryptProtectData
    ok = call(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target))
    if not ok:
        raise SecretStoreError("Windows could not unprotect the saved secret." if unprotect
                               else "Windows could not protect the secret before saving.")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(target.pbData)


def _default_protect(data):
    if os.name != "nt":
        raise SecretStoreError("Protected secret storage is available on Windows only. "
                               "Use the AERA_SIMPLEFIN_ACCESS_URL environment variable on this computer.")
    return _dpapi(data, unprotect=False)


def _default_unprotect(data):
    if os.name != "nt":
        raise SecretStoreError("Protected secret storage is available on Windows only.")
    return _dpapi(data, unprotect=True)


def secret_path(folder, name=SECRET_NAME):
    return Path(folder) / f"{_check_name(name)}.secret"


def save_secret(folder, name, value, *, protect=None):
    """Protect and save a non-empty secret under the user config folder. Returns the file path."""
    _check_name(name)
    if not isinstance(value, str) or not value.strip():
        raise SecretStoreError("a non-empty secret is required")
    encoded = value.encode("utf-8")
    protected = (protect or _default_protect)(encoded)
    if not isinstance(protected, (bytes, bytearray)) or not protected:
        raise SecretStoreError("secret protection returned no bytes")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.secret"
    staged = folder / f".{name}.{os.getpid()}.secret.tmp"
    try:
        fd = os.open(staged, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        try:
            os.write(fd, bytes(protected))
        finally:
            os.close(fd)
        os.replace(staged, target)
    finally:
        if staged.exists():
            staged.unlink()
    return target


def load_secret(folder, name=SECRET_NAME, *, unprotect=None):
    """Return the saved secret text, or None when no secret is stored. Damage raises SecretStoreError."""
    _check_name(name)
    path = Path(folder) / f"{name}.secret"
    if not path.is_file():
        return None
    try:
        protected = path.read_bytes()
    except OSError as error:
        raise SecretStoreError(f"saved secret file is unreadable: {type(error).__name__}") from None
    try:
        plain = (unprotect or _default_unprotect)(protected)
        return bytes(plain).decode("utf-8")
    except (UnicodeDecodeError, SecretStoreError, OSError, ValueError):
        raise SecretStoreError("saved secret could not be read; remove it and enter the access URL again.") from None


def clear_secret(folder, name=SECRET_NAME):
    """Remove a saved secret. Returns True when a file was removed."""
    path = Path(folder) / f"{name}.secret"
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as error:
        raise SecretStoreError(f"saved secret could not be removed: {type(error).__name__}") from None
