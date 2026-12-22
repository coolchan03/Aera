"""Authenticated encryption for company files.

Construction: RFC 8439 ChaCha20-Poly1305 with a 256-bit key and 96-bit nonce. The company key is
derived from a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt. The nonce is random for
every encryption. Ciphertext layout: nonce (12) || ciphertext || tag (16).

Scope: the native ledger payload, the saved records document and draft payloads inside the
`.aera` file are encrypted when a company password is set. Metadata (company name, currency,
encryption parameters) stays readable so the file can be unlocked. Unlocked keys are kept in this
process only (see remember_key/key_for) and are never written to disk.
"""
import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import struct

try:  # the maintained library when installed; the code below reads and writes the same bytes
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
except ImportError:  # pragma: no cover - environments without the dependency
    ChaCha20Poly1305 = None

ALGORITHM = "chacha20-poly1305"
KDF = "pbkdf2-sha256"
DEFAULT_ITERATIONS = 210_000
MIN_PASSWORD = 8
NONCE_SIZE = 12
TAG_SIZE = 16


class EncryptionError(ValueError):
    """Wrong password, damaged ciphertext, or a file that cannot be unlocked."""


def _rotl(value, bits):
    return ((value << bits) & 0xFFFFFFFF) | (value >> (32 - bits))


def _quarter_round(state, a, b, c, d):
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl(state[b] ^ state[c], 7)


def _chacha20_block(key, counter, nonce):
    constants = struct.unpack("<4I", b"expand 32-byte k")
    state = (list(constants) + list(struct.unpack("<8I", key)) + [counter]
             + list(struct.unpack("<3I", nonce)))
    working = state[:]
    for _ in range(10):
        _quarter_round(working, 0, 4, 8, 12)
        _quarter_round(working, 1, 5, 9, 13)
        _quarter_round(working, 2, 6, 10, 14)
        _quarter_round(working, 3, 7, 11, 15)
        _quarter_round(working, 0, 5, 10, 15)
        _quarter_round(working, 1, 6, 11, 12)
        _quarter_round(working, 2, 7, 8, 13)
        _quarter_round(working, 3, 4, 9, 14)
    return struct.pack("<16I", *((working[i] + state[i]) & 0xFFFFFFFF for i in range(16)))


def _chacha20_xor(key, counter, nonce, data):
    out = bytearray()
    offset = 0
    while offset < len(data):
        stream = _chacha20_block(key, counter, nonce)
        counter = (counter + 1) & 0xFFFFFFFF
        chunk = data[offset:offset + 64]
        out.extend(a ^ b for a, b in zip(chunk, stream))
        offset += 64
    return bytes(out)


def _poly1305(message, key):
    r = int.from_bytes(key[:16], "little") & 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    s = int.from_bytes(key[16:32], "little")
    modulus = (1 << 130) - 5
    accumulator = 0
    for offset in range(0, len(message), 16):
        block = message[offset:offset + 16]
        number = int.from_bytes(block + b"\x01", "little")
        accumulator = ((accumulator + number) * r) % modulus
    return ((accumulator + s) & ((1 << 128) - 1)).to_bytes(16, "little")


def _pad16(data):
    return b"\x00" * ((16 - len(data) % 16) % 16)


def _tag(key, nonce, ciphertext, aad):
    one_time_key = _chacha20_block(key, 0, nonce)[:32]
    mac_data = (aad + _pad16(aad) + ciphertext + _pad16(ciphertext)
                + struct.pack("<QQ", len(aad), len(ciphertext)))
    return _poly1305(mac_data, one_time_key)


def _check_key(key):
    if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
        raise EncryptionError("Encryption key must be 32 bytes.")


def encrypt(plaintext, key, *, nonce=None, aad=b""):
    """Encrypt bytes with ChaCha20-Poly1305 and return nonce || ciphertext || tag."""
    _check_key(key)
    if not isinstance(plaintext, (bytes, bytearray)):
        raise EncryptionError("Plaintext must be bytes.")
    if nonce is None:
        nonce = os.urandom(NONCE_SIZE)
    if not isinstance(nonce, (bytes, bytearray)) or len(nonce) != NONCE_SIZE:
        raise EncryptionError("Nonce must be 12 bytes.")
    if ChaCha20Poly1305 is not None:
        return bytes(nonce) + ChaCha20Poly1305(bytes(key)).encrypt(bytes(nonce), bytes(plaintext), aad)
    ciphertext = _chacha20_xor(bytes(key), 1, bytes(nonce), bytes(plaintext))
    return bytes(nonce) + ciphertext + _tag(bytes(key), bytes(nonce), ciphertext, aad)


def decrypt(blob, key, *, aad=b""):
    _check_key(key)
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < NONCE_SIZE + TAG_SIZE:
        raise EncryptionError("Encrypted data is too short or damaged.")
    data = bytes(blob)
    if ChaCha20Poly1305 is not None:
        try:
            return ChaCha20Poly1305(bytes(key)).decrypt(data[:NONCE_SIZE], data[NONCE_SIZE:], aad)
        except InvalidTag:
            raise EncryptionError("Wrong password or damaged encrypted data.") from None
    nonce, ciphertext, tag = data[:NONCE_SIZE], data[NONCE_SIZE:-TAG_SIZE], data[-TAG_SIZE:]
    expected = _tag(bytes(key), nonce, ciphertext, aad)
    if not hmac.compare_digest(tag, expected):
        raise EncryptionError("Wrong password or damaged encrypted data.")
    return _chacha20_xor(bytes(key), 1, nonce, ciphertext)


def derive_key(password, salt, iterations=DEFAULT_ITERATIONS):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise EncryptionError(f"A company password of at least {MIN_PASSWORD} characters is required.")
    if not isinstance(salt, (bytes, bytearray)) or len(salt) < 16:
        raise EncryptionError("Salt must be at least 16 bytes.")
    if type(iterations) is not int or iterations < 1:
        raise EncryptionError("Iterations must be a positive integer.")
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes(salt), iterations, dklen=32)


def new_key(password, *, iterations=DEFAULT_ITERATIONS):
    """Return (key, header) with a fresh salt. The header is saved in company metadata."""
    salt = os.urandom(16)
    key = derive_key(password, salt, iterations)
    return key, {"algorithm": ALGORITHM, "kdf": KDF, "iterations": iterations, "salt": salt.hex()}


def key_from_header(password, header):
    if not isinstance(header, dict) or header.get("algorithm") != ALGORITHM or header.get("kdf") != KDF:
        raise EncryptionError("Unsupported company encryption header.")
    try:
        salt = bytes.fromhex(header["salt"])
    except (KeyError, TypeError, ValueError):
        raise EncryptionError("Company encryption salt is invalid.") from None
    return derive_key(password, salt, header.get("iterations", DEFAULT_ITERATIONS))


# --- process-local unlocked key registry (never written to disk) ------------------------------------

_UNLOCKED = {}


def _path_key(path):
    return str(Path(path).resolve())


def remember_key(path, key):
    _UNLOCKED[_path_key(path)] = bytes(key)


def key_for(path):
    return _UNLOCKED.get(_path_key(path))


def forget_key(path):
    _UNLOCKED.pop(_path_key(path), None)


def encrypt_text(text, key):
    return base64.b64encode(encrypt(text.encode("utf-8"), key)).decode("ascii")


def decrypt_text(text, key):
    try:
        raw = base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        raise EncryptionError("Encrypted text is damaged.") from None
    return decrypt(raw, key).decode("utf-8")


def unlock_company(path, password):
    """Read the encryption header from a company file, derive the key, verify it, and remember it
    for this process. Returns the key. Raises EncryptionError on a wrong password or bad file."""
    import sqlite3
    target = Path(path)
    if not target.is_file():
        raise EncryptionError("Company file not found.")
    connection = sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = connection.execute("SELECT metadata, native_payload FROM company_state WHERE singleton=1").fetchone()
    finally:
        connection.close()
    if row is None:
        raise EncryptionError("Company manifest is missing.")
    header = json.loads(row[0]).get("encryption")
    if not isinstance(header, dict):
        raise EncryptionError("This company file is not encrypted.")
    key = key_from_header(password, header)
    try:
        decrypt(bytes(row[1]), key)
    except EncryptionError:
        raise EncryptionError("Wrong company password, or the company file is damaged.") from None
    remember_key(target, key)
    return key


def is_encrypted(path):
    import sqlite3
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = connection.execute("SELECT metadata FROM company_state WHERE singleton=1").fetchone()
    finally:
        connection.close()
    if row is None:
        return False
    return isinstance(json.loads(row[0]).get("encryption"), dict)
