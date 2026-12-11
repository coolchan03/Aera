"""DRAFT (M20.01 - M20.04): the Taxora round-trip packet.

A packet is a header (company_id, packet_version, period_start, period_end, basis, currency)
plus a payload. Its source_hash is the SHA-256 of the canonical JSON of header and payload,
so any change to either changes the hash.

M20.01 validation: exact ids, version, period, basis, currency and the committed source hash.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal

HEADER_KEYS = ("company_id", "packet_version", "period_start", "period_end", "basis", "currency")


def _canon(obj) -> str:
    def default(o):
        if isinstance(o, Decimal):
            return str(o)
        if isinstance(o, date):
            return o.isoformat()
        raise TypeError(type(o))
    return json.dumps(obj, sort_keys=True, default=default, separators=(",", ":"))


def source_hash(header: dict, payload: dict) -> str:
    return hashlib.sha256(_canon({"header": {k: header[k] for k in HEADER_KEYS}, "payload": payload}).encode("utf-8")).hexdigest()


def build(header: dict, payload: dict) -> dict:
    missing = [k for k in HEADER_KEYS if k not in header]
    if missing:
        raise ValueError("Header is missing: " + ", ".join(missing))
    return {"header": {k: header[k] for k in HEADER_KEYS}, "payload": payload,
            "source_hash": source_hash(header, payload)}


def validate_ids(packet: dict, expected: dict) -> list[str]:
    """expected: {company_id, packet_version, period_start, period_end, basis, currency, source_hash}.
    Every value must match exactly (strings compared as written, no case or whitespace folding)."""
    problems = []
    h = packet.get("header", {})
    for k in HEADER_KEYS:
        if k in expected and str(h.get(k)) != str(expected[k]):
            problems.append(f"{k} is {h.get(k)!r}, expected {expected[k]!r}")
    if "source_hash" in expected:
        recomputed = source_hash(h, packet.get("payload", {}))
        if recomputed != packet.get("source_hash") or packet.get("source_hash") != expected["source_hash"]:
            problems.append("source hash does not match the committed hash")
    return problems
