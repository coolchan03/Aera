"""Taxora round trip: validate returned packages and import approved adjustments.

The contract has three schemas under ``schemas/``:

* ``taxora-transfer-v1.schema.json``: Aera export package (``aera-taxora/1.0``).
* ``taxora-adjustment-v1.schema.json``: one returned proposal, either ``financial_book``
  (with a balanced journal) or ``tax_only`` (with an overlay, never a ledger posting).
* ``taxora-return-v1.schema.json``: sealed Taxora return package carrying both kinds.

Safety rules:

* A financial-book proposal is never posted on its own. The caller must pass
  ``approved=True``, the return package checksum must verify, and the source company,
  book hash and generation must match the current company (unless every financial
  adjustment is already posted, which makes a retry idempotent).
* Every financial posting goes through ``post_and_record`` / ``CompanyService.post``.
* ``tax_only`` overlays never touch the ledger. They are returned separately and saved
  in the company file's ``taxora_overlays`` records group (outside the financial book).
* The external Taxora application is not available in this repository; the synthetic
  return package tests cover this contract, not a live Taxora run.
"""
from __future__ import annotations

import hashlib
import math
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from aera import security, taxora_schema
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.taxora_export import (
    TaxoraExportError,
    _validate_adjusted_tb,
    book_sha256 as _canonical_book_sha256,
    payload_sha256,
    validate_export,
)

RETURN_SCHEMA_VERSION = "aera-taxora/1.0-return"
IMPORT_RESULT_SCHEMA_VERSION = "aera-taxora/1.0-import-result"

_GUID = taxora_schema.re.compile(r"^[0-9a-f]{32}$")
_UUID = taxora_schema.re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ISO_DATE = taxora_schema.re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DECIMAL = taxora_schema.re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")


class TaxoraImportError(ValueError):
    pass


def book_sha256(postings, account_types):
    """Same canonical hash as taxora_export.build_export's source.book_payload_sha256."""
    return _canonical_book_sha256(postings, account_types)


def _require_text(value, name, limit=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise TaxoraImportError(f"{name} must be 1 to {limit} text characters.")
    return value.strip()


def _uuid(value, name):
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise TaxoraImportError(f"{name} must be a UUID.")
    UUID(value)
    return value


def _schema(instance, schema_name, label):
    try:
        taxora_schema.check(instance, schema_name, label)
    except taxora_schema.TaxoraSchemaError as error:
        raise TaxoraImportError(str(error)) from None


def _check_exact_json(value, path="overlay"):
    """Overlays are tax-only data. Refuse binary floats/NaN so no value is silently rounded."""
    if isinstance(value, float):
        raise TaxoraImportError(f"{path} cannot contain a binary float; use an exact decimal string.")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TaxoraImportError(f"{path} keys must be text.")
            _check_exact_json(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_exact_json(item, f"{path}[{index}]")
    elif value is not None and not isinstance(value, (str, int, bool)):
        raise TaxoraImportError(f"{path} contains an unsupported value type {type(value).__name__}.")


def validate_proposal(proposal, company_id=None):
    """Validate one financial-book proposal and return its posting command (no writes)."""
    if not isinstance(proposal, dict):
        raise TaxoraImportError("Each adjustment proposal must be an object.")
    _schema(proposal, taxora_schema.ADJUSTMENT_SCHEMA, "adjustment proposal")
    _uuid(proposal["proposal_id"], "proposal_id")
    _uuid(proposal["company_id"], "company_id")
    _uuid(proposal["source_package_id"], "source_package_id")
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
    if "supporting_record_ids" in proposal and (
            not isinstance(proposal["supporting_record_ids"], list)
            or not all(isinstance(x, str) and x for x in proposal["supporting_record_ids"])):
        raise TaxoraImportError("supporting_record_ids must be a list of non-empty text ids.")
    for key in ("source_export_id",):
        if key in proposal:
            _require_text(proposal[key], key, 500)
    if "source_export_sha256" in proposal and not isinstance(proposal["source_export_sha256"], str):
        raise TaxoraImportError("source_export_sha256 must be a SHA-256 hex string.")
    journal = proposal["journal"]
    if journal["company_id"] != proposal["company_id"]:
        raise TaxoraImportError("journal company_id does not match the proposal.")
    if journal["kind"] != "journal":
        raise TaxoraImportError("journal.kind must be journal.")
    if journal["currency"] != "USD":
        raise TaxoraImportError("Only USD journals are supported.")
    total = Decimal("0")
    out_splits = []
    for item in journal["splits"]:
        if not _GUID.fullmatch(item["account_id"]):
            raise TaxoraImportError("split account_id must be a 32-character lowercase hex id.")
        if not _DECIMAL.fullmatch(item["value"]):
            raise TaxoraImportError("split value must be an exact decimal string.")
        if not isinstance(item["memo"], str):
            raise TaxoraImportError("split memo must be text.")
        total += Decimal(item["value"])
        out_splits.append(SplitInput(item["account_id"], item["value"], item["memo"]))
    if total != 0:
        raise TaxoraImportError(f"Journal does not balance: total is {total}. Nothing was posted.")
    command = PostingCommand(journal["command_id"], proposal["company_id"], journal["posted_on"],
                             "USD", journal["description"], tuple(out_splits), "journal")
    return command


def validate_tax_only_overlay(proposal, company_id=None, tax_year=None):
    """Validate a tax-only overlay. It carries no ledger journal and is never posted."""
    if not isinstance(proposal, dict):
        raise TaxoraImportError("Each tax-only overlay must be an object.")
    _schema(proposal, taxora_schema.ADJUSTMENT_SCHEMA, "tax-only overlay")
    _uuid(proposal["proposal_id"], "proposal_id")
    _uuid(proposal["company_id"], "company_id")
    _uuid(proposal["source_package_id"], "source_package_id")
    if company_id is not None and proposal["company_id"] != company_id:
        raise TaxoraImportError("Tax-only overlay belongs to another company.")
    if tax_year is not None and proposal["tax_year"] != tax_year:
        raise TaxoraImportError("Tax-only overlay belongs to another tax year.")
    if proposal["scope"] != "tax_only":
        raise TaxoraImportError("Only scope=tax_only proposals can be stored as tax-only overlays.")
    if "journal" in proposal:
        raise TaxoraImportError("A tax-only overlay cannot carry a ledger journal.")
    _require_text(proposal["reason"], "reason", 500)
    overlay = proposal.get("overlay")
    if not isinstance(overlay, dict) or not overlay:
        raise TaxoraImportError("A tax-only overlay needs a non-empty overlay object.")
    _check_exact_json(overlay)
    if "supporting_record_ids" in proposal and (
            not isinstance(proposal["supporting_record_ids"], list)
            or not all(isinstance(x, str) and x for x in proposal["supporting_record_ids"])):
        raise TaxoraImportError("supporting_record_ids must be a list of non-empty text ids.")
    if "source_export_id" in proposal:
        _require_text(proposal["source_export_id"], "source_export_id", 500)
    return dict(proposal)


def _make_proposal(export_payload, *, proposal_id, scope, reason, journal=None, overlay=None,
                   supporting_record_ids=None):
    validate_export(export_payload)
    _uuid(export_payload["export_id"], "export export_id")
    proposal = {
        "proposal_id": proposal_id or str(uuid4()),
        "company_id": export_payload["company_id"],
        "source_package_id": export_payload["export_id"],
        "source_book_sha256": export_payload["source"]["book_payload_sha256"],
        "source_export_id": export_payload["export_id"],
        "source_export_sha256": export_payload["export_sha256"],
        "scope": scope,
        "tax_year": export_payload["tax_year"],
        "reason": reason,
        "source_company_generation": export_payload["source"]["company_generation"],
    }
    if supporting_record_ids is not None:
        proposal["supporting_record_ids"] = list(supporting_record_ids)
    if scope == "financial_book":
        if journal is None:
            raise TaxoraImportError("A financial-book proposal needs a journal.")
        proposal["journal"] = journal
    elif scope == "tax_only":
        if overlay is None:
            raise TaxoraImportError("A tax-only proposal needs an overlay.")
        proposal["overlay"] = overlay
    else:
        raise TaxoraImportError("scope must be financial_book or tax_only.")
    return proposal


def make_adjustment(export_payload, *, scope="financial_book", proposal_id=None, reason,
                    journal=None, overlay=None, supporting_record_ids=None):
    """Build one proposal stamped with the export's company, year, hash and generation.

    Useful for tests and for an adapter that returns adjustments in Taxora's shape.  It does
    not approve or post anything.
    """
    proposal = _make_proposal(export_payload, proposal_id=proposal_id or str(uuid4()), scope=scope,
                              reason=reason, journal=journal, overlay=overlay,
                              supporting_record_ids=supporting_record_ids)
    if scope == "financial_book":
        validate_proposal(proposal, export_payload["company_id"])
    else:
        validate_tax_only_overlay(proposal, export_payload["company_id"], export_payload["tax_year"])
    return proposal


def journal_entry(export_payload, *, splits, posted_on, description, command_id=None):
    """Build a balanced journal dict for a financial-book adjustment on an export."""
    company_id = export_payload["company_id"]
    clean = []
    total = Decimal("0")
    for item in splits:
        if isinstance(item, dict):
            account_id, value, memo = item.get("account_id"), item.get("value"), item.get("memo", "")
        else:
            account_id, value = item[0], item[1]
            memo = item[2] if len(item) > 2 else ""
        if not isinstance(account_id, str) or not _GUID.fullmatch(account_id):
            raise TaxoraImportError("journal split account_id must be a 32-character lowercase hex id.")
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise TaxoraImportError("journal split value must be a decimal string.") from None
        if not amount.is_finite():
            raise TaxoraImportError("journal split value must be finite.")
        total += amount
        clean.append({"account_id": account_id, "value": format(amount, "f"), "memo": str(memo)})
    if len(clean) < 2 or total != 0:
        raise TaxoraImportError(f"Journal must have at least two splits and balance; total is {total}.")
    return {
        "command_id": command_id or str(uuid4()),
        "company_id": company_id,
        "posted_on": posted_on,
        "currency": "USD",
        "description": description,
        "kind": "journal",
        "splits": clean,
    }


def _package_sha256(package):
    core = {k: v for k, v in package.items() if k != "package_sha256"}
    return payload_sha256(core)


def build_return_package(export_payload, *, adjustments=(), tax_only_overlays=(),
                         adjusted_trial_balance=None, package_id=None, returned_by="Taxora",
                         generated_at=None):
    """Seal a synthetic or real Taxora return package for an export.

    The returned package is schema-valid and carries a checksum over all fields except
    ``package_sha256``.  A real Taxora integration must produce the same envelope.
    """
    validate_export(export_payload)
    _uuid(export_payload["export_id"], "export export_id")
    adjustments = list(adjustments)
    overlays = list(tax_only_overlays)
    for proposal in adjustments:
        validate_proposal(proposal, export_payload["company_id"])
    for proposal in overlays:
        validate_tax_only_overlay(proposal, export_payload["company_id"], export_payload["tax_year"])
    adj = None
    if adjusted_trial_balance is not None:
        if not isinstance(adjusted_trial_balance, dict):
            raise TaxoraImportError("adjusted_trial_balance must be an object.")
        adj = dict(adjusted_trial_balance)
        adj.setdefault("source_export_id", export_payload["export_id"])
        adj.setdefault("source_export_sha256", export_payload["export_sha256"])
        _validate_adjusted_tb(adj, None, None, export_payload["export_id"])
    if generated_at is not None:
        try:
            datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        except ValueError:
            raise TaxoraImportError("generated_at must be an ISO date-time.") from None
    else:
        generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    package = {
        "schema_version": RETURN_SCHEMA_VERSION,
        "package_id": package_id or str(uuid4()),
        "export_id": export_payload["export_id"],
        "source_export_sha256": export_payload["export_sha256"],
        "company_id": export_payload["company_id"],
        "tax_year": export_payload["tax_year"],
        "currency": export_payload["currency"],
        "accounting_basis": export_payload["accounting_basis"],
        "source_book_sha256": export_payload["source"]["book_payload_sha256"],
        "source_company_generation": export_payload["source"]["company_generation"],
        "returned_by": _require_text(returned_by, "returned_by", 200),
        "generated_at": generated_at,
        "adjustments": adjustments,
        "tax_only_overlays": overlays,
        "adjusted_trial_balance": adj,
    }
    package["package_sha256"] = _package_sha256(package)
    validate_return_package(package)
    return package


def _proposal_matches_package(proposal, package, kind):
    _uuid(proposal["proposal_id"], f"{kind} proposal_id")
    if proposal["company_id"] != package["company_id"]:
        raise TaxoraImportError(f"{kind} proposal belongs to another company.")
    if proposal["tax_year"] != package["tax_year"]:
        raise TaxoraImportError(f"{kind} proposal belongs to another tax year.")
    if proposal["source_package_id"] != package["export_id"]:
        raise TaxoraImportError(f"{kind} proposal does not reference this export package.")
    if proposal["source_book_sha256"] != package["source_book_sha256"]:
        raise TaxoraImportError(f"{kind} proposal source book hash does not match the return package.")
    if proposal["source_company_generation"] != package["source_company_generation"]:
        raise TaxoraImportError(f"{kind} proposal generation does not match the return package.")
    if "source_export_id" in proposal and proposal["source_export_id"] != package["export_id"]:
        raise TaxoraImportError(f"{kind} proposal source_export_id does not match the return package.")
    if "source_export_sha256" in proposal and proposal["source_export_sha256"] != package["source_export_sha256"]:
        raise TaxoraImportError(f"{kind} proposal source_export_sha256 does not match the return package.")


def validate_return_package(package, original_export=None):
    """Validate a sealed return package and its proposals; no writes.

    When ``original_export`` is supplied, the package must belong to that exact export
    (IDs, hashes, company, year, currency, basis and generation).  This detects a return
    meant for another export or a changed source package.
    """
    if not isinstance(package, dict):
        raise TaxoraImportError("The returned package must be an object.")
    _schema(package, taxora_schema.RETURN_SCHEMA, "return package")
    if package.get("package_sha256") != _package_sha256(package):
        raise TaxoraImportError("package_sha256 does not match the return package; it was changed or damaged.")
    _uuid(package["package_id"], "package_id")
    _uuid(package["export_id"], "export_id")
    if original_export is not None:
        try:
            validate_export(original_export)
        except TaxoraExportError as error:
            raise TaxoraImportError(f"The original export is invalid: {error}") from None
        expected = {
            "export_id": original_export["export_id"],
            "company_id": original_export["company_id"],
            "tax_year": original_export["tax_year"],
            "currency": original_export["currency"],
            "accounting_basis": original_export["accounting_basis"],
            "source_book_sha256": original_export["source"]["book_payload_sha256"],
            "source_company_generation": original_export["source"]["company_generation"],
            "source_export_sha256": original_export["export_sha256"],
        }
        for key, value in expected.items():
            if package[key] != value:
                raise TaxoraImportError(f"Return package {key} does not match the original export.")
    proposal_ids = set()
    command_ids = set()
    for proposal in package["adjustments"]:
        command = validate_proposal(proposal, package["company_id"])
        _proposal_matches_package(proposal, package, "financial_book")
        if proposal["proposal_id"] in proposal_ids:
            raise TaxoraImportError(f"duplicate proposal_id {proposal['proposal_id']!r}")
        proposal_ids.add(proposal["proposal_id"])
        if command.command_id in command_ids:
            raise TaxoraImportError(f"duplicate journal command_id {command.command_id!r}")
        command_ids.add(command.command_id)
    for proposal in package["tax_only_overlays"]:
        validate_tax_only_overlay(proposal, package["company_id"], package["tax_year"])
        _proposal_matches_package(proposal, package, "tax_only")
        if proposal["proposal_id"] in proposal_ids:
            raise TaxoraImportError(f"duplicate proposal_id {proposal['proposal_id']!r}")
        proposal_ids.add(proposal["proposal_id"])
    adj = package.get("adjusted_trial_balance")
    if adj is not None:
        _validate_adjusted_tb(adj, None, None, package["export_id"])
        if "source_export_sha256" in adj and adj["source_export_sha256"] != package["source_export_sha256"]:
            raise TaxoraImportError("adjusted_trial_balance source_export_sha256 does not match the return package.")
    return package


def _company_state(path):
    store = CompanyStore(path)
    snapshot = store.read()
    from aera.postings import read_postings
    postings = read_postings(store)
    account_types = {}
    text = store.load_records()
    if text is not None:
        from aera.records_store import decode_records
        records = decode_records(text)
        chart = records.get("chart") or {}
        account_types = {row["account_id"]: row["account_type"] for row in chart.get("accounts", [])
                         if row.get("account_type")}
    return store, snapshot, postings, account_types


TAX_ONLY_GROUP = "taxora_overlays"


def _read_tax_only(path, company_id):
    from aera.company_records import load_state
    rows = load_state(CompanyStore(path)).get(TAX_ONLY_GROUP, [])
    if not isinstance(rows, (list, tuple)):
        raise TaxoraImportError("The saved tax-only overlays are damaged; nothing was changed.")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("proposal_id"), str):
            raise TaxoraImportError("The saved tax-only overlays are damaged; nothing was changed.")
        if row.get("company_id") != company_id:
            raise TaxoraImportError("A saved tax-only overlay belongs to another company; nothing was changed.")
    return [dict(row) for row in rows]


def read_tax_only_overlays(path):
    """Read stored tax-only overlays for a company file. Returns a list (empty when none)."""
    company_id = CompanyStore(path).read().metadata["company_id"]
    return _read_tax_only(path, company_id)


def _overlay_content(record):
    return {k: v for k, v in record.items() if k != "stored_at"}


def _plan_tax_only_overlays(path, package, proposals):
    """Validate and collect new tax-only overlay records without writing anything.

    Called before any financial adjustment is posted, so an overlay conflict or damaged
    records group refuses the whole return package before the ledger changes.
    """
    if not proposals:
        return None, []
    security.permit(path, "records")
    company_id = package["company_id"]
    existing = _read_tax_only(path, company_id)
    by_id = {row["proposal_id"]: row for row in existing}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stored = []
    additions = []
    for proposal in proposals:
        record = {
            "proposal_id": proposal["proposal_id"],
            "company_id": proposal["company_id"],
            "source_package_id": proposal["source_package_id"],
            "source_export_id": proposal.get("source_export_id", package["export_id"]),
            "source_export_sha256": proposal.get("source_export_sha256", package["source_export_sha256"]),
            "source_book_sha256": proposal["source_book_sha256"],
            "source_company_generation": proposal["source_company_generation"],
            "package_id": package["package_id"],
            "return_package_sha256": package["package_sha256"],
            "tax_year": proposal["tax_year"],
            "reason": proposal["reason"],
            "supporting_record_ids": list(proposal.get("supporting_record_ids", [])),
            "overlay": proposal["overlay"],
            "stored_at": now,
        }
        previous = by_id.get(record["proposal_id"])
        if previous is not None:
            if payload_sha256(_overlay_content(previous)) != payload_sha256(_overlay_content(record)):
                raise TaxoraImportError(
                    f"Tax-only overlay {record['proposal_id']!r} already exists with different content; nothing was changed.")
            stored.append(previous)
            continue
        by_id[record["proposal_id"]] = record
        additions.append(record)
        stored.append(record)
    if not additions:
        return None, stored
    return additions, stored


def _write_tax_only(path, additions):
    if not additions:
        return
    from aera.company_records import update_group
    security.permit(path, "records")

    def mutate(current):
        rows = [dict(row) for row in current] if isinstance(current, (list, tuple)) else []
        by_id = {row.get("proposal_id"): row for row in rows if isinstance(row, dict)}
        for record in additions:
            previous = by_id.get(record["proposal_id"])
            if previous is not None:
                if payload_sha256(_overlay_content(previous)) != payload_sha256(_overlay_content(record)):
                    raise TaxoraImportError(
                        f"Tax-only overlay {record['proposal_id']!r} already exists with different content; nothing was changed.")
                continue
            rows.append(dict(record))
            by_id[record["proposal_id"]] = record
        return rows, None

    update_group(CompanyStore(path), TAX_ONLY_GROUP, list, mutate)


def _store_tax_only_overlays(path, package, proposals):
    data, stored = _plan_tax_only_overlays(path, package, proposals)
    _write_tax_only(path, data)
    return stored


def _posting_matches(saved, command):
    """True when a saved posting has the same date, description and splits as the command."""
    try:
        saved_splits = sorted((str(account), Decimal(str(value)))
                              for account, value in saved.get("splits", []))
        expected_splits = sorted((split.account_id, Decimal(str(split.value)))
                                 for split in command.splits)
    except (InvalidOperation, TypeError, ValueError):
        return False
    return (saved.get("posted_on") == command.posted_on
            and saved.get("description") == command.description
            and saved_splits == expected_splits)


def import_adjustments(service, path, proposals, *, actor, approved=False, current_book_sha256=None,
                       current_generation=None):
    """Post approved financial-book adjustment proposals through the common posting boundary.

    Retained for existing callers: returns one result per proposal, in input order, and is
    idempotent by journal ``command_id``.  ``tax_only`` proposals are refused here (use
    ``import_returned_package`` so they stay outside the financial book).  Nothing is posted
    unless ``approved`` is True.
    """
    if approved is not True:
        raise TaxoraImportError("Posting adjustments requires explicit human approval.")
    if not isinstance(actor, str) or not actor.strip():
        raise TaxoraImportError("An explicit actor is required.")
    if not isinstance(proposals, list):
        raise TaxoraImportError("Proposals must be a list.")
    company_id = CompanyStore(path).read().metadata["company_id"]
    commands = []
    for proposal in proposals:
        if not isinstance(proposal, dict):
            raise TaxoraImportError("Each adjustment proposal must be an object.")
        if current_book_sha256 is not None and proposal.get("source_book_sha256") != current_book_sha256:
            raise TaxoraImportError("Adjustment proposal was made from a different book revision; re-export first.")
        if current_generation is not None and proposal.get("source_company_generation") != current_generation:
            raise TaxoraImportError("Adjustment proposal was made from a different company generation; re-export first.")
        commands.append((proposal, validate_proposal(proposal, company_id)))
    results = []
    for proposal, command in commands:
        receipt = post_and_record(service, path, command, actor=actor.strip())
        results.append({"proposal_id": proposal["proposal_id"], "command_id": command.command_id,
                        "native_transaction_id": receipt.native_transaction_id,
                        "generation": receipt.generation, "imported_at": datetime.now(timezone.utc).isoformat()})
    return results


def import_returned_package(service, path, package, *, actor, approved=False, original_export=None):
    """Validate and import a sealed Taxora return package.

    ``approved=True`` is the human approval for the financial-book proposals in the package.
    Returns a dict with ``posted`` results, ``tax_only_overlays`` (stored separately; never
    posted), ``adjusted_trial_balance`` and identifiers.  The ledger changes only through the
    common posting boundary.  A repeat call with every financial adjustment already posted is
    idempotent and does not require the company to be back at the old generation.
    """
    if approved is not True:
        raise TaxoraImportError("Posting adjustments requires explicit human approval.")
    if not isinstance(actor, str) or not actor.strip():
        raise TaxoraImportError("An explicit actor is required.")
    validate_return_package(package, original_export)
    _store, snapshot, postings, account_types = _company_state(path)
    company_id = snapshot.metadata["company_id"]
    if company_id != package["company_id"]:
        raise TaxoraImportError("Return package belongs to another company; nothing was posted.")
    commands = []
    for proposal in package["adjustments"]:
        commands.append((proposal, validate_proposal(proposal, company_id)))
    existing_commands = {row.get("command_id") for row in postings}
    by_command = {row.get("command_id"): row for row in postings}
    package_commands = {command.command_id for _proposal, command in commands}
    already_ids = {command.command_id for _proposal, command in commands
                   if command.command_id in existing_commands}
    all_financial_already = bool(commands) and len(already_ids) == len(commands)
    # A retry after a partly failed multi-adjustment import must be allowed to finish: strip
    # only commands from this package, then require the remaining book and generation to be
    # exactly what the export saw. Any unrelated ledger change still makes the package stale.
    postings_without_package = [row for row in postings if row.get("command_id") not in package_commands]
    book_before_package = book_sha256(postings_without_package, account_types)
    generation_before_package = snapshot.generation - len(already_ids)
    stale = (package["source_book_sha256"] != book_before_package
             or package["source_company_generation"] != generation_before_package)
    if stale and not all_financial_already:
        raise TaxoraImportError(
            "Return package is stale: the company book or generation changed after the export. "
            "Re-export and return new adjustments; nothing was posted.")
    for _proposal, command in commands:
        if command.command_id in existing_commands and not _posting_matches(by_command[command.command_id], command):
            raise TaxoraImportError(
                f"command_id {command.command_id!r} already exists with different posting content; "
                "nothing was posted.")

    # Check overlay conflicts and permissions before any ledger posting. Overlays are written to the
    # company records group only after the ledger postings succeed; a retry can finish the write.
    overlay_data, stored_overlays = _plan_tax_only_overlays(path, package, package["tax_only_overlays"])

    posted = []
    already_proposals = []
    ledger_changed = False
    for proposal, command in commands:
        if command.command_id in existing_commands:
            prior = by_command[command.command_id]
            posted.append({
                "proposal_id": proposal["proposal_id"],
                "command_id": command.command_id,
                "native_transaction_id": prior.get("native_transaction_id"),
                "generation": snapshot.generation,
                "imported_at": None,
                "already_posted": True,
            })
            already_proposals.append(proposal["proposal_id"])
            continue
        receipt = post_and_record(service, path, command, actor=actor.strip())
        ledger_changed = True
        posted.append({
            "proposal_id": proposal["proposal_id"],
            "command_id": command.command_id,
            "native_transaction_id": receipt.native_transaction_id,
            "generation": receipt.generation,
            "imported_at": datetime.now(timezone.utc).isoformat(),
            "already_posted": False,
        })
        existing_commands.add(command.command_id)
        # Update our view so a package containing two distinct proposals uses fresh receipts.
        postings = postings + [{"command_id": command.command_id, "posted_on": command.posted_on,
                                "description": command.description,
                                "splits": [[s.account_id, s.value] for s in command.splits]}]

    _write_tax_only(path, overlay_data)
    return {
        "schema_version": IMPORT_RESULT_SCHEMA_VERSION,
        "package_id": package["package_id"],
        "package_sha256": package["package_sha256"],
        "export_id": package["export_id"],
        "source_export_sha256": package["source_export_sha256"],
        "posted": posted,
        "already_posted_proposal_ids": already_proposals,
        "ledger_changed": ledger_changed,
        "tax_only_overlays": stored_overlays,
        "adjusted_trial_balance": package.get("adjusted_trial_balance"),
    }
