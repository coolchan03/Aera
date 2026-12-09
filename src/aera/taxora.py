"""Strict draft boundary for Taxora adjustment proposals."""
from copy import deepcopy
from datetime import date
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from uuid import UUID


class TaxoraContractError(ValueError):
    pass


_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ACCOUNT = re.compile(r"^[0-9a-f]{32}$")


def _uuid(value, label):
    try:
        identity = UUID(value)
        if not identity.int:
            raise TaxoraContractError(f"{label} cannot be the zero UUID.")
        return str(identity)
    except (AttributeError, ValueError, TypeError) as error:
        raise TaxoraContractError(f"{label} must be a UUID.") from error


def validate_adjustment_proposal(value):
    if not isinstance(value, dict):
        raise TaxoraContractError("Adjustment proposal must be an object.")
    required = {"proposal_id", "company_id", "source_package_id", "source_book_sha256",
                "scope", "tax_year", "reason", "source_company_generation", "journal"}
    if set(value) != required:
        raise TaxoraContractError("Adjustment proposal fields are incomplete or unknown.")
    result = deepcopy(value)
    result["proposal_id"] = _uuid(value["proposal_id"], "Proposal ID")
    result["company_id"] = _uuid(value["company_id"], "Company ID")
    result["source_package_id"] = _uuid(value["source_package_id"], "Source package ID")
    if not isinstance(value["source_book_sha256"], str) or not _HEX64.fullmatch(value["source_book_sha256"]):
        raise TaxoraContractError("Source book hash must be lowercase SHA-256.")
    scope = value["scope"].strip() if isinstance(value["scope"], str) else value["scope"]
    if scope not in ("financial_book", "tax_only"):
        raise TaxoraContractError("Proposal scope is unsupported.")
    result["scope"] = scope
    if type(value["tax_year"]) is not int or not 1900 <= value["tax_year"] <= 9999:
        raise TaxoraContractError("Tax year is invalid.")
    if not isinstance(value["reason"], str) or not value["reason"].strip():
        raise TaxoraContractError("Proposal reason is required.")
    result["reason"] = value["reason"].strip()
    if type(value["source_company_generation"]) is not int or value["source_company_generation"] < 0:
        raise TaxoraContractError("Source company generation is invalid.")
    journal = value["journal"]
    if not isinstance(journal, dict) or set(journal) != {"command_id", "company_id", "posted_on",
            "currency", "description", "kind", "splits"}:
        raise TaxoraContractError("Journal fields are incomplete or unknown.")
    result["journal"]["command_id"] = _uuid(journal["command_id"], "Command ID")
    result["journal"]["company_id"] = _uuid(journal["company_id"], "Journal company ID")
    if result["journal"]["company_id"] != result["company_id"]:
        raise TaxoraContractError("Journal company does not match proposal company.")
    try:
        posted_on = date.fromisoformat(journal["posted_on"])
    except (TypeError, ValueError) as error:
        raise TaxoraContractError("Journal date is invalid.") from error
    if posted_on.year != value["tax_year"]:
        raise TaxoraContractError("Journal date must belong to the proposal tax year.")
    if (journal["kind"] != "journal" or not isinstance(journal["currency"], str) or
            not re.fullmatch(r"[A-Z]{3}", journal["currency"])):
        raise TaxoraContractError("Journal kind or currency is invalid.")
    if not isinstance(journal["description"], str) or not journal["description"].strip():
        raise TaxoraContractError("Journal description is required.")
    result["journal"]["description"] = journal["description"].strip()
    if not isinstance(journal["splits"], list) or len(journal["splits"]) < 2:
        raise TaxoraContractError("Journal requires at least two splits.")
    total = Decimal("0")
    for split_index, split in enumerate(journal["splits"]):
        if not isinstance(split, dict) or set(split) != {"account_id", "value", "memo"}:
            raise TaxoraContractError("Journal split fields are invalid.")
        account_id = split["account_id"].strip() if isinstance(split["account_id"], str) else None
        if account_id is None or not _ACCOUNT.fullmatch(account_id):
            raise TaxoraContractError("Journal account ID is invalid.")
        if not isinstance(split["value"], str) or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", split["value"]):
            raise TaxoraContractError("Journal values must be exact decimal strings.")
        try:
            total += Decimal(split["value"])
        except InvalidOperation as error:
            raise TaxoraContractError("Journal values must be exact decimal strings.") from error
        if not isinstance(split["memo"], str):
            raise TaxoraContractError("Journal memo must be text.")
        result_split = result["journal"]["splits"][split_index]
        result_split["account_id"] = account_id
        result_split["value"] = split["value"]
        result_split["memo"] = split["memo"].strip()
    if total != 0:
        raise TaxoraContractError("Journal splits must balance to zero.")
    return result


class AdjustmentInbox:
    def __init__(self):
        self._approved = {}
        self._approval_history = {}

    @property
    def approvals(self):
        return tuple(deepcopy(self._approved[key]) for key in sorted(self._approved))

    def approval_history(self, proposal_id):
        key = _uuid(proposal_id, "Proposal ID")
        return tuple(deepcopy(item) for item in self._approval_history.get(key, ()))

    def approve_for_posting(self, proposal, actor, *, permissions=None, company_id=None,
                            current_company_generation=None, current_book_sha256=None):
        checked = validate_adjustment_proposal(proposal)
        if current_company_generation is not None:
            if (type(current_company_generation) is not int or current_company_generation < 0 or
                    current_company_generation != checked["source_company_generation"]):
                raise TaxoraContractError("Adjustment proposal is stale for the current company generation.")
        if current_book_sha256 is not None:
            if (not isinstance(current_book_sha256, str) or
                    not _HEX64.fullmatch(current_book_sha256) or
                    current_book_sha256 != checked["source_book_sha256"]):
                raise TaxoraContractError("Adjustment proposal is stale for the current book.")
        if company_id is not None:
            try:
                scoped_company = _uuid(company_id, "Approval company ID")
            except TaxoraContractError as error:
                raise TaxoraContractError("Approval company scope must match the proposal company.") from error
            if scoped_company != checked["company_id"]:
                raise TaxoraContractError("Approval company scope must match the proposal company.")
        if permissions is not None:
            permissions.authorize("approve_taxora", company_id=checked["company_id"])
        if checked["scope"] != "financial_book":
            raise TaxoraContractError("Tax-only proposals cannot be approved for ledger posting.")
        if not isinstance(actor, str) or not actor.strip():
            raise TaxoraContractError("Local approval actor is required.")
        proposal_hash = hashlib.sha256(json.dumps(checked, sort_keys=True,
                    separators=(",", ":")).encode()).hexdigest()
        prior = self._approved.get(checked["proposal_id"])
        if prior is not None:
            if prior["proposal_hash"] != proposal_hash:
                raise TaxoraContractError("Proposal ID was already approved with different content.")
            return deepcopy(prior)
        result = {"proposal": deepcopy(checked), "actor": actor.strip(), "proposal_hash": proposal_hash}
        self._approved[checked["proposal_id"]] = result
        self._approval_history[checked["proposal_id"]] = (deepcopy(result),)
        return deepcopy(result)
