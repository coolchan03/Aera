"""Builder for the source-backed Taxora transfer envelope draft v1."""
from copy import deepcopy
from datetime import date, datetime
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from uuid import UUID


class TransferError(ValueError):
    pass


_SECTIONS = ("trial_balance", "accounts", "tax_mappings", "transactions", "fixed_assets",
             "vehicles", "mileage", "actual_vehicle_expenses", "payroll", "ownership",
             "supporting_records")


def transfer_hash(package):
    if not isinstance(package, dict):
        raise TransferError("Transfer package must be an object.")
    unsigned = {key: value for key, value in package.items() if key != "transfer_sha256"}
    try:
        encoded = json.dumps(unsigned, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise TransferError("Transfer package cannot be canonically encoded.") from error
    return hashlib.sha256(encoded).hexdigest()


def verify_transfer_hash(package):
    if not isinstance(package, dict) or not isinstance(package.get("transfer_sha256"), str):
        raise TransferError("Transfer package hash is missing.")
    expected = transfer_hash(package)
    if package["transfer_sha256"] != expected:
        raise TransferError("Transfer package hash does not match its content.")
    return True


def validate_transfer_freshness(package, *, company_generation, book_payload):
    """Reject a structurally valid export that no longer describes the current book."""
    checked = validate_transfer_package(package)
    if type(company_generation) is not int or company_generation < 0:
        raise TransferError("Company generation is invalid.")
    if not isinstance(book_payload, bytes) or not book_payload:
        raise TransferError("Native book payload is required.")
    if checked["source"]["company_generation"] != company_generation:
        raise TransferError("Transfer package is stale for the current company generation.")
    if checked["source"]["book_payload_sha256"] != hashlib.sha256(book_payload).hexdigest():
        raise TransferError("Transfer package is stale for the current native book.")
    return checked


def validate_transfer_package(package):
    """Validate the signed transfer envelope structure after hash verification."""
    verify_transfer_hash(package)
    result = deepcopy(package)
    required = {"schema_version", "package_id", "company_id", "taxora_client_id",
                "tax_year", "currency", "accounting_basis", "period", "source",
                "sections", "transfer_sha256"}
    if set(package) != required or package["schema_version"] != "aera-taxora/1.0-draft":
        raise TransferError("Transfer package fields or schema version are invalid.")
    result["package_id"] = _uuid(package["package_id"], "Package ID")
    result["company_id"] = _uuid(package["company_id"], "Company ID")
    if package["taxora_client_id"] is not None:
        result["taxora_client_id"] = _uuid(package["taxora_client_id"], "Taxora client ID")
    if type(package["tax_year"]) is not int or not 1900 <= package["tax_year"] <= 9999:
        raise TransferError("Tax year is invalid.")
    if not isinstance(package["currency"], str) or not re.fullmatch(r"[A-Z]{3}", package["currency"]):
        raise TransferError("Currency is invalid.")
    accounting_basis = (package["accounting_basis"].strip().lower()
                        if isinstance(package["accounting_basis"], str)
                        else package["accounting_basis"])
    if accounting_basis not in {"cash", "accrual", "tax"}:
        raise TransferError("Accounting basis is invalid.")
    result["accounting_basis"] = accounting_basis
    period = package["period"]
    if not isinstance(period, dict) or set(period) != {"start", "end"}:
        raise TransferError("Transfer period is invalid.")
    try:
        start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
    except (TypeError, ValueError) as error:
        raise TransferError("Transfer period is invalid.") from error
    if start > end:
        raise TransferError("Transfer period is invalid.")
    tax_year = package["tax_year"]
    if not start.year <= tax_year <= end.year:
        raise TransferError("Tax year does not overlap the transfer period.")
    source = package["source"]
    if not isinstance(source, dict) or set(source) != {"company_generation", "book_payload_sha256",
                                                       "aera_version", "engine_version", "generated_at"}:
        raise TransferError("Transfer source metadata is invalid.")
    if type(source["company_generation"]) is not int or source["company_generation"] < 0:
        raise TransferError("Company generation is invalid.")
    if not isinstance(source["book_payload_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", source["book_payload_sha256"]):
        raise TransferError("Book payload hash is invalid.")
    for key in ("aera_version", "engine_version", "generated_at"):
        if not isinstance(source[key], str) or not source[key].strip():
            raise TransferError("Transfer source metadata is invalid.")
    try:
        generated_at = datetime.fromisoformat(source["generated_at"])
    except ValueError as error:
        raise TransferError("Generated-at timestamp is invalid.") from error
    if generated_at.tzinfo is None:
        raise TransferError("Generated-at timestamp must include a timezone.")
    sections = package["sections"]
    if not isinstance(sections, dict) or set(sections) != set(_SECTIONS):
        raise TransferError("Transfer sections are incomplete.")
    for name in _SECTIONS:
        result["sections"][name] = _section(sections[name], name)
    _validate_period_records(result["sections"], start, end, package["tax_year"])
    result["transfer_sha256"] = transfer_hash(result)
    return result


def _uuid(value, label):
    try:
        identity = UUID(value)
        if not identity.int:
            raise TransferError(f"{label} cannot be the zero UUID.")
        return str(identity)
    except (TypeError, ValueError, AttributeError) as error:
        raise TransferError(f"{label} must be a UUID.") from error


def _section(value, name):
    if not isinstance(value, dict) or set(value) - {"status", "records", "reason"}:
        raise TransferError(f"Section {name} has unknown fields.")
    status = value.get("status")
    if status == "available":
        if not isinstance(value.get("records"), list):
            raise TransferError(f"Available section {name} requires records.")
        records = deepcopy(value["records"])
        validator = {"trial_balance": _validate_trial_balance,
                     "fixed_assets": _validate_fixed_asset,
                     "mileage": _validate_mileage}.get(name)
        if validator:
            for record in records:
                validator(record)
            if name == "trial_balance":
                source_ids = [source for record in records
                              for source in record["source_split_ids"]]
                if len(source_ids) != len(set(source_ids)):
                    raise TransferError("Trial balance split evidence cannot be reused across rows.")
            if name == "mileage":
                source_ids = [source for record in records
                              for source in record.get("source_record_ids", [])]
                if len(source_ids) != len(set(source_ids)):
                    raise TransferError("Mileage source evidence cannot be reused across trips.")
            identity_field = {"trial_balance": "account_id", "fixed_assets": "asset_id",
                              "mileage": "trip_id"}.get(name)
            if identity_field:
                identities = [record[identity_field] for record in records]
                if len(identities) != len(set(identities)):
                    raise TransferError(f"Section {name} contains duplicate identities.")
        return {"status": status, "records": records}
    if status not in {"not_applicable", "unavailable"}:
        raise TransferError(f"Section {name} has unsupported status.")
    if value.get("records") is not None or not isinstance(value.get("reason"), str) or not value["reason"].strip():
        raise TransferError(f"Section {name} requires a reason and null records.")
    return {"status": status, "records": None, "reason": value["reason"].strip()}


def _decimal_string(value, label, *, minimum=None, maximum=None):
    if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise TransferError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise TransferError(f"{label} is invalid.") from error
    if not number.is_finite() or (minimum is not None and number < minimum) or (
            maximum is not None and number > maximum):
        raise TransferError(f"{label} is out of range.")


def _record(record, required, allowed, label):
    if not isinstance(record, dict) or set(record) - allowed or not required.issubset(record):
        raise TransferError(f"{label} record fields are invalid.")


def _native_guid(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise TransferError(f"{label} must be a native GUID.")


def _validate_trial_balance(record):
    required = {"account_id", "account_name", "net_debit_balance", "source_split_ids"}
    allowed = required | {"tax_mapping_id"}
    _record(record, required, allowed, "Trial balance")
    _native_guid(record["account_id"], "Account ID")
    if not isinstance(record["account_name"], str) or not record["account_name"].strip():
        raise TransferError("Account name is required.")
    _decimal_string(record["net_debit_balance"], "Trial balance amount")
    if not isinstance(record["source_split_ids"], list):
        raise TransferError("Trial balance source split IDs must be a list.")
    if len(record["source_split_ids"]) != len(set(record["source_split_ids"])):
        raise TransferError("Trial balance source split IDs must be unique within a row.")
    for identity in record["source_split_ids"]:
        _native_guid(identity, "Source split ID")


def _validate_fixed_asset(record):
    required = {"asset_id", "acquisition_date", "placed_in_service_date", "depreciable",
                "cost", "business_use_percent", "book_basis", "tax_basis"}
    allowed = required | {"classification_reason", "improvements", "disposition", "source_record_ids"}
    _record(record, required, allowed, "Fixed asset")
    _uuid(record["asset_id"], "Asset ID")
    _iso_date(record["acquisition_date"], "Asset acquisition date")
    service_date = record["placed_in_service_date"]
    if service_date is not None:
        _iso_date(service_date, "Asset placed-in-service date")
    if type(record["depreciable"]) is not bool:
        raise TransferError("Asset depreciable flag must be boolean.")
    _decimal_string(record["cost"], "Asset cost", minimum=Decimal("0"))
    _decimal_string(record["business_use_percent"], "Business use percent",
                    minimum=Decimal("0"), maximum=Decimal("100"))
    _decimal_string(record["book_basis"], "Book basis", minimum=Decimal("0"))
    if record["tax_basis"] is not None:
        _decimal_string(record["tax_basis"], "Tax basis", minimum=Decimal("0"))


def _validate_mileage(record):
    required = {"trip_id", "vehicle_id", "date", "purpose_category", "distance",
                "distance_unit", "business_purpose"}
    allowed = required | {"odometer_start", "odometer_end", "source_record_ids"}
    _record(record, required, allowed, "Mileage")
    _uuid(record["trip_id"], "Trip ID")
    _uuid(record["vehicle_id"], "Vehicle ID")
    _iso_date(record["date"], "Mileage date")
    if record["purpose_category"] not in {"business", "personal", "commuting", "other"}:
        raise TransferError("Mileage purpose is invalid.")
    if record["distance_unit"] not in {"mile", "kilometer"}:
        raise TransferError("Mileage distance unit is invalid.")
    _decimal_string(record["distance"], "Mileage distance", minimum=Decimal("0"))
    for field in ("odometer_start", "odometer_end"):
        if field in record:
            _decimal_string(record[field], "Mileage odometer", minimum=Decimal("0"))
    if not isinstance(record["business_purpose"], str):
        raise TransferError("Mileage business purpose must be text.")
    if "source_record_ids" in record:
        sources = record["source_record_ids"]
        if not isinstance(sources, list) or any(not isinstance(item, str) or not item.strip()
                                                 for item in sources):
            raise TransferError("Mileage source record IDs must be nonempty strings.")
        if len(sources) != len(set(sources)):
            raise TransferError("Mileage source record IDs must be unique within a trip.")


def _iso_date(value, label):
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as error:
        raise TransferError(f"{label} is invalid.") from error


def _validate_period_records(sections, start, end, tax_year):
    date_fields = {"fixed_assets": ("placed_in_service_date",),
                   "mileage": ("date",)}
    for section, fields in date_fields.items():
        content = sections[section]
        if content["status"] != "available":
            continue
        for record in content["records"]:
            for field in fields:
                value = record.get(field)
                if value is not None and not start <= date.fromisoformat(value) <= end:
                    raise TransferError(f"{section} record date falls outside the transfer period.")


def build_transfer(*, package_id, company_id, tax_year, currency, accounting_basis,
                   period, company_generation, book_payload, generated_at,
                   aera_version, engine_version, taxora_client_id=None, sections=None):
    package_id, company_id = _uuid(package_id, "Package ID"), _uuid(company_id, "Company ID")
    if taxora_client_id is not None:
        taxora_client_id = _uuid(taxora_client_id, "Taxora client ID")
    if type(tax_year) is not int or not 1900 <= tax_year <= 9999:
        raise TransferError("Tax year is invalid.")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise TransferError("Currency must be an uppercase ISO code.")
    accounting_basis = accounting_basis.strip().lower() if isinstance(accounting_basis, str) else accounting_basis
    if accounting_basis not in {"cash", "accrual", "tax"}:
        raise TransferError("Accounting basis is unsupported.")
    if not isinstance(period, tuple) or len(period) != 2 or any(not isinstance(item, date) for item in period) or period[0] > period[1]:
        raise TransferError("Transfer period is invalid.")
    if not period[0].year <= tax_year <= period[1].year:
        raise TransferError("Tax year does not overlap the transfer period.")
    if type(company_generation) is not int or company_generation < 0:
        raise TransferError("Company generation is invalid.")
    if not isinstance(book_payload, bytes) or not book_payload:
        raise TransferError("Native book payload is required.")
    if (not isinstance(generated_at, str) or not generated_at.strip() or
            not isinstance(aera_version, str) or not aera_version.strip() or
            not isinstance(engine_version, str) or not engine_version.strip()):
        raise TransferError("Generation and engine version metadata are required.")
    try:
        generated = datetime.fromisoformat(generated_at.strip())
    except ValueError as error:
        raise TransferError("Generated-at timestamp must be ISO-8601.") from error
    if generated.tzinfo is None:
        raise TransferError("Generated-at timestamp must include a timezone.")
    if sections is not None and not isinstance(sections, dict):
        raise TransferError("Transfer sections must be an object.")
    supplied = sections or {}
    if set(supplied) - set(_SECTIONS):
        raise TransferError("Unknown transfer section.")
    normalized = {}
    for name in _SECTIONS:
        normalized[name] = _section(supplied[name], name) if name in supplied else {
            "status": "unavailable", "records": None, "reason": "Not provided by Aera yet."}
    _validate_period_records(normalized, period[0], period[1], tax_year)
    package = {
        "schema_version": "aera-taxora/1.0-draft", "package_id": package_id,
        "company_id": company_id, "taxora_client_id": taxora_client_id,
        "tax_year": tax_year, "currency": currency, "accounting_basis": accounting_basis,
        "period": {"start": period[0].isoformat(), "end": period[1].isoformat()},
        "source": {"company_generation": company_generation,
                   "book_payload_sha256": hashlib.sha256(book_payload).hexdigest(),
                   "aera_version": aera_version.strip(), "engine_version": engine_version.strip(),
                   "generated_at": generated.isoformat()},
        "sections": normalized,
    }
    package["transfer_sha256"] = transfer_hash(package)
    return package
