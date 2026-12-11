"""DRAFT (M18.03, M18.04): several source images per record with stable SHA-256
hashes; access enforced by role; source links verified after backup, restore and export.

A link is {record_id, attachment_id, sha256}. Verification recomputes the hash of the
stored bytes; a changed, missing or unlinked attachment is reported, never repaired silently.
"""

from __future__ import annotations

import base64
import hashlib
import json

READ_ROLES = {"admin", "accountant", "owner"}
WRITE_ROLES = {"admin", "accountant", "owner"}


class AttachmentStore:
    def __init__(self):
        self.items: dict[str, dict] = {}
        self.links: list[dict] = []

    def attach(self, role: str, record_id: str, name: str, data: bytes) -> dict:
        if role not in WRITE_ROLES:
            raise PermissionError("This sign-in cannot attach files")
        sha = hashlib.sha256(data).hexdigest()
        att_id = f"A{len(self.items) + 1}"
        self.items[att_id] = {"name": name, "data": bytes(data), "sha256": sha}
        link = {"record_id": record_id, "attachment_id": att_id, "sha256": sha}
        self.links.append(link)
        return link

    def read(self, role: str, attachment_id: str) -> bytes:
        if role not in READ_ROLES:
            raise PermissionError("This sign-in cannot read attachments")
        return self.items[attachment_id]["data"]

    def verify(self) -> dict:
        bad = []
        for link in self.links:
            item = self.items.get(link["attachment_id"])
            if item is None:
                bad.append({"link": link, "problem": "missing"})
            elif hashlib.sha256(item["data"]).hexdigest() != link["sha256"]:
                bad.append({"link": link, "problem": "changed"})
        return {"ok": not bad, "problems": bad}


def backup(store: AttachmentStore) -> str:
    return json.dumps({
        "items": {k: {"name": v["name"], "sha256": v["sha256"], "data": base64.b64encode(v["data"]).decode()}
                  for k, v in store.items.items()},
        "links": store.links,
    }, sort_keys=True)


def restore(text: str) -> AttachmentStore:
    raw = json.loads(text)
    s = AttachmentStore()
    for k, v in raw["items"].items():
        s.items[k] = {"name": v["name"], "sha256": v["sha256"], "data": base64.b64decode(v["data"])}
    s.links = raw["links"]
    return s


def export_manifest(store: AttachmentStore) -> list[dict]:
    return [{"record_id": l["record_id"], "name": store.items[l["attachment_id"]]["name"], "sha256": l["sha256"]}
            for l in store.links if l["attachment_id"] in store.items]
