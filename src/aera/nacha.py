"""Build a validated payroll ACH file from an approved, in-memory payment set.

Record layout and balancing approach adapted from SlowBooks Pro 2026 v2.32.0,
``app/services/nacha_export.py`` at commit
``9b7ae33a87ba53f60f84426cc2724f3b99b56637``. Rewritten for Aera's exact-cent
inputs, explicit profile, and validation boundary; no SlowBooks ORM or storage
code is included. See THIRD_PARTY_NOTICES.md for the required license notice.

The generated file is a draft export. The originating bank's current ACH
specification, authorization, prenote requirements, effective date rules, and
file acceptance must be verified before transmitting a live file.
"""
from dataclasses import dataclass
from datetime import date
import re


class NachaError(ValueError):
    """Invalid payroll ACH input or file construction failure."""


RECORD_LENGTH = 94
BLOCKING_FACTOR = 10


@dataclass(frozen=True)
class PayrollDeposit:
    employee_id: str
    destination_id: str
    employee_name: str
    routing_number: str
    account_number: str
    account_kind: str
    amount_cents: int


@dataclass(frozen=True)
class NachaOrigin:
    immediate_destination: str
    immediate_origin: str
    destination_name: str
    origin_name: str
    company_name: str
    company_id: str
    company_routing_number: str
    company_account_number: str


def validate_routing_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{9}", value):
        return False
    return sum(int(digit) * weight for digit, weight in
               zip(value, (3, 7, 1, 3, 7, 1, 3, 7, 1))) % 10 == 0


def _numeric(value, width, label):
    if type(value) is not int or value < 0 or value >= 10 ** width:
        raise NachaError(f"{label} must fit an unsigned {width}-digit field.")
    return str(value).zfill(width)


def _text(value, width, label, *, required=False):
    if not isinstance(value, str) or (required and not value.strip()):
        raise NachaError(f"{label} is required as text.")
    if len(value) > width or any(ord(char) < 32 or ord(char) > 126 for char in value):
        raise NachaError(f"{label} must be printable ASCII and at most {width} characters.")
    return value.ljust(width)


def _routing_fields(value, label):
    if not validate_routing_number(value):
        raise NachaError(f"{label} must be a valid nine-digit ABA routing number.")
    return value[:8], value[8]


def _record(value):
    if len(value) != RECORD_LENGTH:
        raise NachaError("An ACH record did not have the required 94 characters.")
    return value


def _file_header(origin, created_on, creation_time, modifier):
    destination = _text(" " + origin.immediate_destination, 10, "Immediate destination")
    origin_id = _text(origin.immediate_origin, 10, "Immediate origin", required=True)
    rec = ("101" + destination + origin_id + created_on.strftime("%y%m%d") +
           creation_time + modifier + "09410" + "1" +
           _text(origin.destination_name, 23, "Destination name") +
           _text(origin.origin_name, 23, "Origin name") + " " * 8)
    return _record(rec)


def _batch_header(origin, effective_on, originating_dfi, batch_number):
    rec = ("5200" + _text(origin.company_name, 16, "Company name", required=True) +
           " " * 20 + _text(origin.company_id, 10, "Company ID", required=True) +
           "PPD" + _text("PAYROLL", 10, "Entry description") + " " * 6 + effective_on.strftime("%y%m%d") +
           " " * 3 + "1" + originating_dfi +
           _numeric(batch_number, 7, "Batch number"))
    return _record(rec)


def _entry_detail(txn_code, routing, account_number, amount_cents,
                  individual_id, individual_name, originating_dfi, sequence):
    routing_prefix, check_digit = _routing_fields(routing, "Entry routing number")
    if type(amount_cents) is not int or amount_cents <= 0 or amount_cents >= 10 ** 10:
        raise NachaError("Each ACH entry amount must be positive whole cents within field limits.")
    rec = ("6" + txn_code + routing_prefix + check_digit +
           _text(account_number, 17, "Account number", required=True) +
           _numeric(amount_cents, 10, "Entry amount") +
           _text(individual_id, 15, "Employee ID", required=True) +
           _text(individual_name, 22, "Employee name", required=True) +
           " " * 2 + "0" + originating_dfi + _numeric(sequence, 7, "Trace sequence"))
    return _record(rec)


def _batch_control(entry_count, entry_hash, total_debit, total_credit,
                   origin, originating_dfi, batch_number):
    rec = ("8200" + _numeric(entry_count, 6, "Batch entry count") +
           _numeric(entry_hash % 10_000_000_000, 10, "Batch entry hash") +
           _numeric(total_debit, 12, "Batch debit total") +
           _numeric(total_credit, 12, "Batch credit total") +
           _text(origin.company_id, 10, "Company ID", required=True) + " " * 25 +
           originating_dfi + _numeric(batch_number, 7, "Batch number"))
    return _record(rec)


def _file_control(entry_count, entry_hash, total_debit, total_credit, block_count):
    rec = ("9" + "000001" + _numeric(block_count, 6, "File block count") +
           _numeric(entry_count, 8, "File entry count") +
           _numeric(entry_hash % 10_000_000_000, 10, "File entry hash") +
           _numeric(total_debit, 12, "File debit total") +
           _numeric(total_credit, 12, "File credit total") + " " * 39)
    return _record(rec)


def build_payroll_nacha_file(origin, deposits, *, created_on, effective_on,
                             creation_time="0000", file_id_modifier="A",
                             batch_number=1, expected_net_pay_by_employee=None):
    """Build one balanced PPD payroll batch from explicit employee deposits.

    This function does not read or persist bank details. Callers must supply
    approved records from protected storage and must retain file-generation
    audit evidence without logging account or routing numbers.
    """
    if not isinstance(origin, NachaOrigin):
        raise NachaError("An ACH originating-company profile is required.")
    if not isinstance(deposits, (tuple, list)) or not deposits:
        raise NachaError("At least one employee direct-deposit entry is required.")
    if not isinstance(expected_net_pay_by_employee, dict) or not expected_net_pay_by_employee:
        raise NachaError("Expected approved net pay by employee is required for reconciliation.")
    if type(created_on) is not date or type(effective_on) is not date:
        raise NachaError("ACH creation and effective dates must be calendar dates.")
    if not isinstance(creation_time, str) or not re.fullmatch(r"[0-9]{4}", creation_time):
        raise NachaError("ACH creation time must contain four digits (HHMM).")
    if int(creation_time[:2]) > 23 or int(creation_time[2:]) > 59:
        raise NachaError("ACH creation time must be a valid 24-hour HHMM time.")
    if effective_on < created_on:
        raise NachaError("ACH effective date cannot precede the file creation date.")
    if not isinstance(file_id_modifier, str) or not re.fullmatch(r"[A-Z]", file_id_modifier):
        raise NachaError("ACH file ID modifier must be one uppercase letter.")
    if type(batch_number) is not int or not 1 <= batch_number <= 9_999_999:
        raise NachaError("ACH batch number is outside its supported range.")
    if not validate_routing_number(origin.immediate_destination):
        raise NachaError("Immediate destination must be a valid nine-digit ABA routing number.")
    company_routing_prefix, _ = _routing_fields(origin.company_routing_number,
                                                 "Company routing number")
    if not origin.company_account_number or len(origin.company_account_number) > 17:
        raise NachaError("Company account number must contain 1 to 17 characters.")
    originating_dfi = company_routing_prefix
    _text(origin.immediate_origin, 10, "Immediate origin", required=True)
    _text(origin.company_id, 10, "Company ID", required=True)
    _text(origin.company_name, 16, "Company name", required=True)

    validated = []
    seen_destinations = set()
    employee_totals = {}
    for item in deposits:
        if not isinstance(item, PayrollDeposit):
            raise NachaError("Each ACH entry must be a PayrollDeposit record.")
        if (not isinstance(item.employee_id, str) or not item.employee_id.strip() or
                not isinstance(item.destination_id, str) or not item.destination_id.strip()):
            raise NachaError("Employee and bank destination IDs are required.")
        destination_key = (item.employee_id, item.destination_id)
        if destination_key in seen_destinations:
            raise NachaError("A bank destination may appear only once per employee in a batch.")
        seen_destinations.add(destination_key)
        if item.account_kind not in {"checking", "savings"}:
            raise NachaError("ACH payroll deposits support checking or savings accounts.")
        _routing_fields(item.routing_number, "Employee routing number")
        _text(item.account_number, 17, "Employee account number", required=True)
        _text(item.employee_id, 15, "Employee ID", required=True)
        _text(item.employee_name, 22, "Employee name", required=True)
        if type(item.amount_cents) is not int or item.amount_cents <= 0:
            raise NachaError("Payroll deposit amounts must be positive whole cents.")
        employee_totals[item.employee_id] = employee_totals.get(item.employee_id, 0) + item.amount_cents
        validated.append(item)
    if (set(employee_totals) != set(expected_net_pay_by_employee) or any(
            not isinstance(employee_id, str) or type(amount) is not int or amount < 0
            for employee_id, amount in expected_net_pay_by_employee.items()) or
            employee_totals != expected_net_pay_by_employee):
        raise NachaError("ACH deposits do not equal approved net pay for each employee.")
    total_credit = sum(item.amount_cents for item in validated)
    if total_credit >= 10 ** 12:
        raise NachaError("Payroll ACH total exceeds the file control amount field.")

    entries = []
    entry_hash = 0
    total_debit = 0
    sequence = 0
    for item in validated:
        sequence += 1
        txn_code = "22" if item.account_kind == "checking" else "32"
        entries.append(_entry_detail(txn_code, item.routing_number,
            item.account_number, item.amount_cents, item.employee_id,
            item.employee_name, originating_dfi, sequence))
        entry_hash += int(item.routing_number[:8])
    sequence += 1
    entries.append(_entry_detail("27", origin.company_routing_number,
        origin.company_account_number, sum(item.amount_cents for item in validated),
        origin.company_id, origin.company_name, originating_dfi, sequence))
    entry_hash += int(company_routing_prefix)
    total_debit = sum(item.amount_cents for item in validated)
    entry_hash %= 10_000_000_000
    count = len(entries)

    records = [_file_header(origin, created_on, creation_time, file_id_modifier),
               _batch_header(origin, effective_on, originating_dfi, batch_number),
               *entries,
               _batch_control(count, entry_hash, total_debit, total_credit,
                              origin, originating_dfi, batch_number)]
    raw_count = len(records) + 1
    block_count = (raw_count + BLOCKING_FACTOR - 1) // BLOCKING_FACTOR
    records.append(_file_control(count, entry_hash, total_debit, total_debit, block_count))
    records.extend(["9" * RECORD_LENGTH] * (block_count * BLOCKING_FACTOR - len(records)))
    if any(len(record) != RECORD_LENGTH for record in records):
        raise NachaError("Generated ACH file contains an invalid record length.")
    return "\n".join(records)
