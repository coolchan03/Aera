"""DRAFT M18.03 / M18.04: attachments, hashes, roles, links after backup, restore and export.

Hashes are computed from known bytes; the expected digest of b"abc" is the published SHA-256 test vector.
"""

import pytest

from app.services.drafts import attachments as AT

ABC_SHA = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"  # SHA-256 of b"abc"


def test_several_images_hash_stably_and_the_known_vector_matches():
    s = AT.AttachmentStore()
    l1 = s.attach("accountant", "bill-7", "receipt.png", b"abc")
    l2 = s.attach("accountant", "bill-7", "check.png", b"xyz")
    assert l1["sha256"] == ABC_SHA
    assert l2["sha256"] != l1["sha256"]
    assert s.verify() == {"ok": True, "problems": []}


def test_a_changed_or_missing_attachment_is_reported():
    s = AT.AttachmentStore()
    s.attach("accountant", "bill-7", "receipt.png", b"abc")
    s.items["A1"]["data"] = b"abd"                 # tampered bytes
    assert s.verify()["problems"][0]["problem"] == "changed"
    del s.items["A1"]
    assert s.verify()["problems"][0]["problem"] == "missing"


def test_viewers_cannot_attach_and_only_readers_read():
    s = AT.AttachmentStore()
    with pytest.raises(PermissionError):
        s.attach("viewer", "bill-7", "x.png", b"abc")
    link = s.attach("admin", "bill-7", "x.png", b"abc")
    assert s.read("accountant", link["attachment_id"]) == b"abc"
    with pytest.raises(PermissionError):
        s.read("guest", link["attachment_id"])


def test_links_survive_backup_restore_and_export_unchanged():
    s = AT.AttachmentStore()
    s.attach("accountant", "bill-7", "receipt.png", b"abc")
    s.attach("accountant", "check-9", "check.png", b"xyz")
    restored = AT.restore(AT.backup(s))
    assert restored.verify() == {"ok": True, "problems": []}
    assert restored.read("accountant", "A2") == b"xyz"
    manifest = AT.export_manifest(restored)
    assert manifest == [
        {"record_id": "bill-7", "name": "receipt.png", "sha256": ABC_SHA},
        {"record_id": "check-9", "name": "check.png", "sha256": s.links[1]["sha256"]},
    ]
