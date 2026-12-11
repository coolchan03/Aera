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


def tie_out(atb: dict[str, Decimal], transactions: list[dict], mappings: dict[str, str], accounts: set[str]) -> dict:
    """M20.02: the adjusted trial balance, the transactions behind it, the account mappings
    and each split's source link must all tie.

    atb: {account_number: balance}. transactions: [{id, splits: [{account, amount, source_id}]}].
    mappings: {source_account: target_account}. accounts: every account that exists in the ledger.
    """
    problems = []
    sums: dict[str, Decimal] = {}
    for t in transactions:
        if not t.get("splits"):
            problems.append(f"transaction {t['id']} has no splits")
        net = Decimal("0")
        for s in t.get("splits", []):
            if not s.get("source_id"):
                problems.append(f"split in {t['id']} has no source link")
            sums[s["account"]] = sums.get(s["account"], Decimal("0")) + Decimal(s["amount"])
            net += Decimal(s["amount"])
        if net != 0:
            problems.append(f"transaction {t['id']} does not balance by {net}")
    for acct, bal in atb.items():
        if acct not in accounts:
            problems.append(f"ATB account {acct} is not in the ledger")
        if Decimal(bal) != sums.get(acct, Decimal("0")):
            problems.append(f"ATB {acct} is {bal} but its transactions sum to {sums.get(acct, Decimal('0'))}")
    for src, dst in mappings.items():
        if dst not in accounts:
            problems.append(f"mapping {src} points to missing account {dst}")
    return {"ok": not problems, "problems": problems}


SECTIONS = ("assets", "depreciation", "payroll", "ownership", "vehicles", "expenses", "evidence")


def transfer_check(payload: dict, authorized: set[str]) -> dict:
    """M20.03: every transferred section is present, counted, and evidence is authorized.
    payload: {section: {"count": n, "total": x, "items": [...]}}. Missing sections are named."""
    problems = []
    for s in SECTIONS:
        if s not in payload:
            problems.append(f"section {s} is missing")
            continue
        sec = payload[s]
        if len(sec.get("items", [])) != sec.get("count"):
            problems.append(f"section {s} count does not match its items")
    for item in payload.get("evidence", {}).get("items", []):
        if item.get("id") not in authorized:
            problems.append(f"evidence {item.get('id')} is not authorized for transfer")
    return {"ok": not problems, "problems": problems}


def screen_proposal(proposal: dict, ledger: dict) -> list[str]:
    """M20.04: refuse stale, mixed-company, unapproved and closed-period proposals.
    ledger: {company_id, latest_version, closed_through (date)}."""
    reasons = []
    if proposal["header"]["company_id"] != ledger["company_id"]:
        reasons.append("mixed company: proposal belongs to another company")
    if int(proposal["header"]["packet_version"]) < int(ledger["latest_version"]):
        reasons.append("stale: a newer packet version exists")
    if not proposal.get("approved"):
        reasons.append("unapproved proposal")
    if date.fromisoformat(proposal["header"]["period_end"]) <= ledger["closed_through"]:
        reasons.append("closed period: the period end is on or before the closed-through date")
    return reasons
