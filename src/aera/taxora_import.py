"""Taxora round trip: import approved adjustment proposals into the Aera ledger.

Input matches the Taxora adjustment proposal shape (schemas/taxora-adjustment-v1.schema.json):
financial-book proposals carry a balanced journal. A proposal is never posted on its own; the caller
must pass approved=True (the human approval), the source company and book hash must match, and every
journal goes through the common posting boundary (validate_posting + CompanyService.post).
Tax-only proposals have no ledger posting route and are refused.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from uuid import UUID

from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record

_GUID = re.compile(r"^[0-9a-f]{32}$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DECIMAL = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")


class TaxoraImportError(ValueError):
    pass


def book_sha256(postings, account_types):
    """Same canonical hash as taxora_export.build_export's source.book_payload_sha256."""
    canonical = json.dumps({"postings": postings, "account_types": account_types}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_text(value, name, limit=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise TaxoraImportError(f"{name} must be 1 to {limit} text characters.")
    return value.strip()


def _uuid(value, name):
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise TaxoraImportError(f"{name} must be a UUID.")
    UUID(value)
    return value


def validate_proposal(proposal, company_id=None):
    """Validate one proposal shape and return its posting command (no writes)."""
    if not isinstance(proposal, dict):
        raise TaxoraImportError("Each adjustment proposal must be an object.")
    required = {"proposal_id", "company_id", "source_package_id", "source_book_sha256", "scope",
                "tax_year", "reason", "journal", "source_company_generation"}
    missing = required - set(proposal)
    if missing:
        raise TaxoraImportError(f"Adjustment proposal is missing fields: {', '.join(sorted(missing))}.")
    _uuid(proposal["proposal_id"], "proposal_id")
    _uuid(proposal["company_id"], "company_id")
    _uuid(proposal["source_package_id"], "source_package_id")
    if not isinstance(proposal["source_book_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", proposal["source_book_sha256"]):
        raise TaxoraImportError("source_book_sha256 must be a 64-character lowercase SHA-256 hex string.")
    if company_id is not None and proposal["company_id"] != company_id:
        raise TaxoraImportError("Adjustment proposal belongs to another company.")
    if proposal["scope"] == "tax_only":
        raise TaxoraImportError("tax_only proposals cannot be posted to the ledger.")
    if proposal["scope"] != "financial_book":
        raise TaxoraImportError("scope must be financial_book or tax_only.")
    if type(proposal["tax_year"]) is not int or not 1900 <= proposal["tax_year"] <= 9999:
        raise TaxoraImportError("tax_year must be a four-digit year.")
    if type(proposal["source_company_generation"]) is not int or proposal["source_company_generation"] < 0:
        raise TaxoraImportError("source_company_generation must be a nonnegative integer.")
    _require_text(proposal["reason"], "reason", 500)
    journal = proposal["journal"]
    if not isinstance(journal, dict):
        raise TaxoraImportError("journal must be an object.")
    needed = {"command_id", "company_id", "posted_on", "currency", "description", "kind", "splits"}
    if not needed <= set(journal):
        raise TaxoraImportError("journal is missing required fields.")
    _uuid(journal["command_id"], "journal.command_id")
    _uuid(journal["company_id"], "journal.company_id")
    if journal["company_id"] != proposal["company_id"]:
        raise TaxoraImportError("journal company_id does not match the proposal.")
    if not isinstance(journal["posted_on"], str) or not _ISO_DATE.fullmatch(journal["posted_on"]):
        raise TaxoraImportError("journal.posted_on must be YYYY-MM-DD.")
    from datetime import date
    try:
        date.fromisoformat(journal["posted_on"])
    except ValueError:
        raise TaxoraImportError("journal.posted_on is not a real date.") from None
    if journal.get("currency") != "USD":
        raise TaxoraImportError("Only USD journals are supported.")
    if journal.get("kind") != "journal":
        raise TaxoraImportError("journal.kind must be journal.")
    _require_text(journal["description"], "journal.description", 1000)
    splits = journal.get("splits")
    if not isinstance(splits, list) or not 2 <= len(splits) <= 500:
        raise TaxoraImportError("journal needs 2 to 500 splits.")
    total = Decimal("0")
    out_splits = []
    for item in splits:
        if not isinstance(item, dict) or not {"account_id", "value", "memo"} <= set(item):
            raise TaxoraImportError("Each split needs account_id, value and memo.")
        if not isinstance(item["account_id"], str) or not _GUID.fullmatch(item["account_id"]):
            raise TaxoraImportError("split account_id must be a 32-character lowercase hex id.")
        if not isinstance(item["value"], str) or not _DECIMAL.fullmatch(item["value"]):
            raise TaxoraImportError("split value must be an exact decimal string.")
        if not isinstance(item["memo"], str):
            raise TaxoraImportError("split memo must be text.")
        try:
            total += Decimal(item["value"])
        except InvalidOperation:
            raise TaxoraImportError("split value is not a decimal.") from None
        out_splits.append(SplitInput(item["account_id"], item["value"], item["memo"]))
    if total != 0:
        raise TaxoraImportError(f"Journal does not balance: total is {total}. Nothing was posted.")
    command = PostingCommand(journal["command_id"], proposal["company_id"], journal["posted_on"],
                             "USD", journal["description"], tuple(out_splits), "journal")
    return command


def _check_books(store, commands, hash_books):
    """Refuse proposals made from other books. This batch's own entries do not count as a change, so a batch
    that stopped part way can be finished and a finished one can be sent again."""
    from aera.postings import read_postings
    postings = read_postings(store)
    batch = {command.command_id for _proposal, command in commands}
    posted = batch & {p["command_id"] for p in postings}
    before = hash_books([p for p in postings if p["command_id"] not in batch])
    for proposal, command in commands:
        if proposal["source_book_sha256"] != before and command.command_id not in posted:
            raise TaxoraImportError("Adjustment proposal was made from a different book revision; re-export first.")


def import_adjustments(service, path, proposals, *, actor, approved=False, hash_books=None):
    """Post approved financial-book adjustment proposals through the common posting boundary.

    Returns one result per proposal. Idempotent by journal command_id (a repeat returns the saved
    receipt). Nothing is posted unless approved is True. hash_books(postings) gives the book hash to compare
    with each proposal's. What was approved, by whom and why is kept in the company file (group
    "taxora_imports").
    """
    if approved is not True:
        raise TaxoraImportError("Posting adjustments requires explicit human approval.")
    if not isinstance(actor, str) or not actor.strip():
        raise TaxoraImportError("An explicit actor is required.")
    if not isinstance(proposals, list):
        raise TaxoraImportError("Proposals must be a list.")
    from aera import security
    from aera.company_records import load_state, update_group
    from aera.storage import CompanyStore
    actor = security.permit(path, "post") or actor  # whoever is signed in approved it
    store = CompanyStore(path)
    company_id = store.read().metadata["company_id"]
    commands = [(proposal, validate_proposal(proposal, company_id)) for proposal in proposals]
    used = {r["proposal_id"]: r["command_id"] for r in load_state(store).get("taxora_imports") or []}
    for proposal, command in commands:
        if used.setdefault(proposal["proposal_id"], command.command_id) != command.command_id:
            raise TaxoraImportError("That proposal number was already used for a different entry. Nothing was posted.")
    if hash_books is not None:
        _check_books(store, commands, hash_books)
    results = []
    for proposal, command in commands:
        receipt = post_and_record(service, path, command, actor=actor.strip())
        done = {"proposal_id": proposal["proposal_id"], "command_id": command.command_id,
                "native_transaction_id": receipt.native_transaction_id,
                "generation": receipt.generation, "imported_at": datetime.now(timezone.utc).isoformat()}
        results.append(done)
        record = {**done, "source_package_id": proposal["source_package_id"],
                  "source_book_sha256": proposal["source_book_sha256"], "tax_year": proposal["tax_year"],
                  "reason": proposal["reason"].strip(), "approved_by": actor.strip()}
        update_group(store, "taxora_imports", list, lambda rows, record=record: (
            rows if any(r["command_id"] == record["command_id"] for r in rows) else [*rows, record], None))
    return results
