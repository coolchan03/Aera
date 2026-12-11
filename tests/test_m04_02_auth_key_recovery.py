"""M04.02: company authentication, wrong key, tampering, key rotation, recovery.

Synthetic company file, real SQLCipher. Expected values are literal in this
file, not read back from the code under test:

- a wrong key or no key is refused and leaves the file bytes unchanged;
- one flipped byte inside an encrypted page is detected (no silent wrong rows);
- rekeying to a new key makes the old key fail and the new key read the rows;
- an administrator password unlocks only its own wrapping; a wrong password
  and a stale wrapping after rotation are refused;
- a recovery key opens the file, typed variants of it open the same file,
  and a wrong recovery key is refused.
"""

import sqlite3

import pytest

from app.services import company_file
from app.services import company_keyring as ring_mod

KEY = bytes(range(32))
NEW_KEY = bytes(range(64, 96))
WRONG = bytes(range(32, 64))
ROWS = [11, 22, 33]


def _make_company(path, key):
    conn = company_file.connect_raw(path, key)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(r,) for r in ROWS])
    conn.commit()
    conn.close()


def _rows(path, key):
    conn = company_file.connect_raw(path, key)
    try:
        return [r[0] for r in conn.execute("SELECT x FROM t ORDER BY x")]
    finally:
        conn.close()


def test_wrong_and_missing_keys_are_refused_and_change_nothing(tmp_path):
    path = tmp_path / "books.db"
    _make_company(path, KEY)
    before = path.read_bytes()

    with pytest.raises(company_file.CompanyFileLocked) as wrong:
        company_file.verify_key(path, WRONG)
    with pytest.raises(company_file.CompanyFileLocked):
        company_file.connect_raw(path, None)

    assert str(wrong.value) == company_file.WRONG_KEY_MESSAGE
    assert path.read_bytes() == before
    assert _rows(path, KEY) == ROWS


def test_a_flipped_byte_in_an_encrypted_page_is_detected(tmp_path):
    path = tmp_path / "books.db"
    _make_company(path, KEY)
    data = bytearray(path.read_bytes())
    page = 4096
    # Flip one byte well inside the second page, where the table's rows are.
    offset = page + 200
    assert offset < len(data)
    data[offset] ^= 0x01
    path.write_bytes(bytes(data))

    # SQLCipher reports the failed page HMAC as its own DatabaseError class.
    with pytest.raises(Exception) as exc:
        _rows(path, KEY)
    assert "malformed" in str(exc.value)


def test_rekeying_moves_the_file_to_the_new_key_only(tmp_path):
    path = tmp_path / "books.db"
    _make_company(path, KEY)

    with pytest.raises(company_file.CompanyFileLocked):
        company_file.rekey(path, WRONG, NEW_KEY)
    assert _rows(path, KEY) == ROWS  # refused rekey changed nothing

    company_file.rekey(path, KEY, NEW_KEY)

    assert _rows(path, NEW_KEY) == ROWS
    with pytest.raises(company_file.CompanyFileLocked):
        company_file.connect_raw(path, KEY)


def test_admin_password_unlocks_only_its_own_wrapping(tmp_path):
    path = tmp_path / "books.db"
    _make_company(path, KEY)
    ring = ring_mod.new_ring(KEY, company_name="Synthetic Co")
    ring = ring_mod.set_admin(ring, "Admin", "correct horse 9", KEY)
    ring_mod.save(path, ring)

    assert ring_mod.unlock_with_password(path, "admin", "correct horse 9") == KEY
    with pytest.raises(ring_mod.Locked) as bad:
        ring_mod.unlock_with_password(path, "admin", "wrong password")
    assert str(bad.value) == ring_mod.WRONG_PASSWORD_MESSAGE
    with pytest.raises(ring_mod.Locked) as nobody:
        ring_mod.unlock_with_password(path, "someone", "correct horse 9")
    # same sentence for an unknown name and a wrong password
    assert str(nobody.value) == ring_mod.WRONG_PASSWORD_MESSAGE


def test_a_stale_admin_wrapping_is_refused_after_rotation(tmp_path):
    path = tmp_path / "books.db"
    _make_company(path, KEY)
    ring = ring_mod.set_admin(
        ring_mod.new_ring(KEY, company_name="Synthetic Co"), "admin", "pw-one-2", KEY
    )
    ring_mod.save(path, ring)

    company_file.rekey(path, KEY, NEW_KEY)
    # the ring still wraps KEY under its old key_id: it must not unlock
    with pytest.raises(ring_mod.Locked):
        ring_mod.unlock_with_password(path, "admin", "pw-one-2")


def test_a_recovery_key_opens_the_file_and_typed_variants_match(tmp_path):
    recovery = "ABCD-EFGH-IJKL-MNOP-QRST-UVWX-YZ23-4567"
    canonical = ring_mod.key_from_recovery(recovery)
    # case, spaces and dashes do not matter
    assert ring_mod.key_from_recovery(recovery.lower()) == canonical
    assert ring_mod.key_from_recovery(recovery.replace("-", " ")) == canonical
    # the lookalikes: a typed 0, 1, 8 reads as O, I, B
    letters = "OIBA-EFGH-IJKL-MNOP-QRST-UVWX-YZ23-4567"
    typed = letters.replace("O", "0").replace("I", "1").replace("B", "8")
    assert ring_mod.normalize_recovery_key("ab-cd 0 1 8") == "ABCDOIB"
    assert ring_mod.key_from_recovery(typed) == ring_mod.key_from_recovery(letters)

    path = tmp_path / "books.db"
    _make_company(path, canonical)
    assert ring_mod.unlock_with_recovery(path, recovery.lower()) == canonical
    assert _rows(path, canonical) == ROWS


def test_a_wrong_recovery_key_is_refused_and_the_file_is_untouched(tmp_path):
    path = tmp_path / "books.db"
    real = ring_mod.key_from_recovery("ABCD-EFGH-IJKL-MNOP-QRST-UVWX-YZ23-4567")
    _make_company(path, real)
    before = path.read_bytes()

    with pytest.raises(ring_mod.Locked) as exc:
        ring_mod.unlock_with_recovery(path, "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    assert str(exc.value) == ring_mod.WRONG_RECOVERY_MESSAGE
    with pytest.raises(ring_mod.Locked):
        ring_mod.unlock_with_recovery(path, "not a key")
    assert path.read_bytes() == before
