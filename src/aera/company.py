"""Company workflows sharing one validation and native publication boundary."""
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
import hashlib
import json
import re
import sqlite3
from types import MappingProxyType
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from .models import PostingCommand, SplitInput
from .storage import CompanyStore, RevisionConflict
from .templates import TEMPLATES
from .validation import _native_text, validate_posting
from .taxora_transfer import build_transfer, validate_transfer_freshness
from .taxora import TaxoraContractError, validate_adjustment_proposal

@dataclass(frozen=True)
class CompanyProfile:
    company_id: str
    name: str
    template: str
    currency: str
    fiscal_year_start_month: int
    fraction: int = 100


class SchedulePostingRecoveryRequired(RuntimeError):
    """The ledger post succeeded but its schedule event needs a retry after reload."""

    def __init__(self, receipt):
        super().__init__("Ledger posting succeeded; reload the schedule and retry the same source entry.")
        self.receipt = receipt


class LoanPostingRecoveryRequired(RuntimeError):
    """The ledger post succeeded but saving the loan failed; reload and retry the same payment."""

    def __init__(self, receipt):
        super().__init__("Ledger posting succeeded; reload the loan and retry the same payment.")
        self.receipt = receipt


class DepreciationPostingRecoveryRequired(RuntimeError):
    """The ledger post succeeded but saving the asset register failed; reload and retry."""

    def __init__(self, receipt):
        super().__init__("Ledger posting succeeded; reload the asset register and retry the same entry.")
        self.receipt = receipt


class LeasePostingRecoveryRequired(RuntimeError):
    """The ledger post succeeded but saving the lease failed; reload and retry."""

    def __init__(self, receipt):
        super().__init__("Ledger posting succeeded; reload the lease and retry the same journal.")
        self.receipt = receipt


class OverheadPostingRecoveryRequired(RuntimeError):
    """The native allocation posted but its planning receipt needs a retry."""

    def __init__(self, receipt):
        super().__init__("Overhead journal posted; reload the allocation book and retry to link its receipt.")
        self.receipt = receipt


class PayrollPostingRecoveryRequired(RuntimeError):
    """The payroll ledger action posted; durable payroll links need a retry."""

    def __init__(self, receipt):
        super().__init__("Payroll ledger action posted; reload payroll records and retry the same operation.")
        self.receipt = receipt

def validate_profile(name, template="business", currency="USD", fiscal_year_start_month=1):
    if not _native_text(name) or not name.strip() or len(name) > 200:
        raise ValueError("Company name must contain 1 to 200 valid text characters.")
    if not isinstance(template, str) or template not in TEMPLATES:
        raise ValueError("Choose business, hoa, nonprofit, or government.")
    if currency != "USD":
        raise ValueError("This foundation supports USD companies only.")
    if type(fiscal_year_start_month) is not int or not 1 <= fiscal_year_start_month <= 12:
        raise ValueError("Fiscal year start month must be an integer from 1 to 12.")
    return CompanyProfile(str(uuid4()), name.strip(), template, currency, fiscal_year_start_month)

_RESERVED = re.compile(r"(?i)(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|$)")

def company_path(value):
    path = Path(value)
    if path.suffix.lower() != ".aera":
        raise ValueError("Choose a file with the .aera extension; extensions are never changed silently.")
    for part in path.parts:
        if part == path.anchor:
            continue
        if part.endswith((" ", ".")) or _RESERVED.match(part):
            raise ValueError("Company paths cannot contain reserved names or trailing spaces/dots.")
        if any(ord(ch) < 32 or ch in '<>:"|?*' for ch in part):
            raise ValueError("Company path contains a Windows-invalid character.")
    return path.absolute()

def command_from_dict(value):
    if not isinstance(value, dict):
        raise ValueError("Posting JSON must be an object.")
    required = {"command_id", "company_id", "posted_on", "currency", "description", "splits"}
    if not required <= value.keys() or value.keys() - required - {"kind"}:
        raise ValueError("Posting JSON has missing or unknown fields.")
    if not isinstance(value["splits"], list):
        raise ValueError("Posting splits must be a JSON array.")
    splits = []
    for item in value["splits"]:
        if not isinstance(item, dict) or not {"account_id", "value"} <= item.keys() \
                or item.keys() - {"account_id", "value", "memo"}:
            raise ValueError("A split requires account_id, value, and optional memo.")
        splits.append(SplitInput(item["account_id"], item["value"], item.get("memo", "")))
    return PostingCommand(value["command_id"], value["company_id"], value["posted_on"],
                          value["currency"], value["description"], tuple(splits),
                          value.get("kind", "journal"))

def reversal_command_from_transaction(transaction, *, company_id, command_id, posted_on):
    """Build an exact, source-linked inverse journal from native read-back data."""
    if not isinstance(transaction, dict):
        raise ValueError("A native transaction record is required.")
    source_id = transaction.get("id")
    try:
        if not isinstance(source_id, str) or not UUID(source_id).int:
            raise ValueError
        source_date = date.fromisoformat(transaction["posted_on"])
        reversal_date = date.fromisoformat(posted_on)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("The source transaction identity or date is invalid.") from error
    if reversal_date < source_date:
        raise ValueError("A reversal cannot be dated before its source transaction.")
    if not isinstance(transaction.get("currency"), str) or not transaction["currency"].strip():
        raise ValueError("The source transaction currency is invalid.")
    description = transaction.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("The source transaction description is invalid.")
    native_splits = transaction.get("splits")
    if not isinstance(native_splits, (list, tuple)) or len(native_splits) < 2:
        raise ValueError("The source transaction must have at least two native splits.")
    splits = []
    for item in native_splits:
        if not isinstance(item, dict) or not isinstance(item.get("account_id"), str):
            raise ValueError("A native source split is invalid.")
        value = item.get("value")
        if (not isinstance(value, dict) or set(value) != {"num", "denom"}
                or type(value["num"]) is not int or type(value["denom"]) is not int
                or value["denom"] <= 0):
            raise ValueError("A native source split has an invalid exact amount.")
        exact = Fraction(value["num"], value["denom"])
        try:
            amount = Decimal(exact.numerator) / Decimal(exact.denominator)
        except (InvalidOperation, ZeroDivisionError) as error:
            raise ValueError("A native source split amount cannot be represented exactly.") from error
        if Fraction(amount) != exact:
            raise ValueError("A native source split amount cannot be represented exactly.")
        memo = item.get("memo", "")
        if not isinstance(memo, str):
            raise ValueError("A native source split memo is invalid.")
        splits.append(SplitInput(item["account_id"], format(-amount, "f"), memo))
    return PostingCommand(command_id, company_id, reversal_date.isoformat(),
                          transaction["currency"],
                          f"Reversal of {source_id}: {description.strip()}", tuple(splits))

def _native_transaction_matches_command(transaction, command):
    """Compare native read-back exactly to a validated command's rational splits."""
    if not isinstance(transaction, dict) or not isinstance(command, Mapping):
        return False
    if any(transaction.get(key) != command.get(expected) for key, expected in (
            ("posted_on", "posted_on"), ("currency", "currency"),
            ("description", "description"))):
        return False
    actual_splits = transaction.get("splits")
    expected_splits = command.get("splits")
    if (not isinstance(actual_splits, (tuple, list)) or
            not isinstance(expected_splits, (tuple, list))):
        return False
    actual = []
    try:
        for split in actual_splits:
            if not isinstance(split, dict):
                return False
            value = split.get("value")
            if (not isinstance(value, dict) or set(value) != {"num", "denom"} or
                    type(value["num"]) is not int or type(value["denom"]) is not int or
                    value["denom"] <= 0 or not isinstance(split.get("account_id"), str) or
                    not isinstance(split.get("memo", ""), str)):
                return False
            actual.append((split["account_id"], Fraction(value["num"], value["denom"]),
                           split.get("memo", "")))
        expected = []
        fraction = command.get("fraction")
        if type(fraction) is not int or fraction <= 0:
            return False
        for split in expected_splits:
            if (not isinstance(split, dict) or
                    set(split) != {"account_id", "value_minor", "memo"} or
                    not isinstance(split["account_id"], str) or
                    type(split["value_minor"]) is not int or
                    not isinstance(split["memo"], str)):
                return False
            expected.append((split["account_id"], Fraction(split["value_minor"], fraction),
                             split["memo"]))
    except (TypeError, ValueError, ZeroDivisionError):
        return False
    return Counter(actual) == Counter(expected)

def _post_authority(approved, actor, expected_generation):
    if approved is not True:
        raise PermissionError("Posting requires explicit approval.")
    if not _native_text(actor) or not actor.strip() or len(actor) > 200:
        raise ValueError("An explicit actor of at most 200 characters is required.")
    if type(expected_generation) is not int or expected_generation < 0:
        raise ValueError("Expected generation must be a nonnegative integer.")

class CompanyService:
    def __init__(self, engine):
        self.engine = engine

    @staticmethod
    def _bind_ar_ap_posting(ar_book, event_id, command, validated, *, event_type,
                            expected_generation, actor, approved, permissions,
                            document_id=None, payment_id=None, reversal_source_id=None):
        _post_authority(approved, actor, expected_generation)
        if permissions is not None:
            permissions.authorize("post_journal", company_id=command.company_id)
        ar_book.begin_ledger_posting(
            event_id, command, validated.request_hash, event_type=event_type,
            document_id=document_id, payment_id=payment_id,
            reversal_source_id=reversal_source_id)

    @staticmethod
    def _store(path, encryption_password=None):
        return CompanyStore(company_path(path), encryption_password)

    def create(self, path, *, name, template="business", currency="USD",
               fiscal_year_start_month=1, encryption_password=None):
        path = company_path(path)
        if path.exists():
            raise FileExistsError(path)
        if not path.parent.is_dir():
            raise FileNotFoundError(path.parent)
        profile = validate_profile(name, template, currency, fiscal_year_start_month)
        native = self.engine.create(profile, TEMPLATES[template])
        if native.book.company_id != profile.company_id or native.book.currency != profile.currency:
            raise ValueError("Native company identity does not match the requested profile.")
        metadata = asdict(profile)
        metadata.update({"security": "encrypted-development" if encryption_password is not None
                         else "plaintext-development",
                         "native_engine": native.details.get("runtime", {"name": "GnuCash"})})
        return CompanyStore.create(path, metadata, native.native_payload,
                                   encryption_password=encryption_password)

    def inspect(self, path, *, encryption_password=None, permissions=None):
        snapshot = self._store(path, encryption_password).read(permissions=permissions)
        return snapshot, self.engine.inspect(snapshot.native_payload, snapshot.metadata)

    def prepare_transaction_reversal(self, path, transaction_id, posted_on, *,
                                     reconciliation_books=(), encryption_password=None,
                                     permissions=None):
        """Preview an exact source reversal and list matched statements needing review."""
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise ValueError("A source transaction identity is required.")
        try:
            requested_id = str(UUID(transaction_id.strip()))
        except (TypeError, ValueError, AttributeError) as error:
            raise ValueError("Source transaction identity is invalid.") from error
        if not isinstance(reconciliation_books, (tuple, list)):
            raise ValueError("Reconciliation books must be supplied as a list or tuple.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        transactions = native.details.get("transactions")
        if not isinstance(transactions, (tuple, list)):
            raise ValueError("Native read-back has no transaction history.")
        matches = []
        for item in transactions:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise ValueError("Native transaction history contains an invalid record.")
            try:
                identity = str(UUID(item["id"]))
            except (TypeError, ValueError, AttributeError) as error:
                raise ValueError("Native transaction history contains an invalid identity.") from error
            if identity == requested_id:
                matches.append(item)
        if len(matches) != 1:
            raise ValueError("Source transaction was not found uniquely in the company ledger.")
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera:reversal:{snapshot.metadata['company_id']}:{requested_id}:{posted_on}"))
        command = reversal_command_from_transaction(
            matches[0], company_id=snapshot.metadata["company_id"],
            command_id=command_id, posted_on=posted_on)
        validate_posting(command, native.book, snapshot.closed_through)
        impacts = []
        for book in reconciliation_books:
            impact_reader = getattr(book, "transaction_change_impact", None)
            if not callable(impact_reader):
                raise ValueError("A reconciliation book cannot report transaction impact.")
            impacts.extend(impact_reader(matches[0]["id"]))
        return MappingProxyType({
            "source_transaction_id": matches[0]["id"],
            "expected_generation": snapshot.generation,
            "command": command,
            "reconciliation_impacts": tuple(impacts),
            "requires_reconciliation_review": bool(impacts),
        })

    def post_loan_payment(self, path, loan_store, loan_id, payment_id, *, cash_account_id,
                          loan_account_id, interest_account_id, fee_account_id=None,
                          escrow_account_id=None, expected_generation, actor, approved=False,
                          encryption_password=None, permissions=None):
        """Post one applied loan payment and keep its native receipt with the saved loan.

        The accounts must be native accounts of the right kind: cash is a bank
        or cash account, the loan a liability, interest and fees expenses and
        escrow an asset, so principal can never be expensed.
        """
        from .loans import LoanError, SQLiteLoanStore
        if not isinstance(loan_store, SQLiteLoanStore):
            raise ValueError("Ledger loan posting requires a saved loan.")
        _post_authority(approved, actor, expected_generation)
        loan = loan_store.load(loan_id)
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if loan.company_id != company_id:
            raise ValueError("Loan belongs to a different company.")
        lines = loan.payment_journal_splits(
            payment_id, cash_account_id=cash_account_id, loan_account_id=loan_account_id,
            interest_account_id=interest_account_id, fee_account_id=fee_account_id,
            escrow_account_id=escrow_account_id)
        account_types = {account.account_id: account.account_type for account in native.book.accounts}
        expected_kinds = {"cash": {"BANK", "CASH"}, "principal": {"LIABILITY", "CREDIT"},
                          "interest": {"EXPENSE"}, "fee": {"EXPENSE"}, "escrow": {"ASSET"}}
        for account_id, _value, memo in lines:
            role = memo.rsplit(" ", 1)[-1]
            if account_types.get(account_id) not in expected_kinds[role]:
                raise ValueError(f"The loan {role} account must be a native "
                                 f"{' or '.join(sorted(expected_kinds[role])).lower()} account.")
        payment = next(item for item in loan.payments if item.payment_id == payment_id)
        command = PostingCommand(
            str(uuid5(NAMESPACE_URL, f"aera:loan-payment:{company_id}:{loan.loan_id}:{payment_id}")),
            company_id, payment.payment_date.isoformat(), snapshot.metadata["currency"],
            f"Loan payment: {loan.loan_id} / {payment_id}",
            tuple(SplitInput(account_id, value, memo) for account_id, value, memo in lines))
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        try:
            loan.record_ledger_receipt(payment_id, {
                "command_id": receipt.command_id, "generation": receipt.generation,
                "payload_hash": receipt.payload_hash,
                "native_transaction_id": receipt.native_transaction_id,
                "posted_on": command.posted_on,
                "splits": [{"account_id": split.account_id, "value": split.value, "memo": split.memo}
                           for split in command.splits]})
            loan_store.save(loan)
        except Exception as error:
            raise LoanPostingRecoveryRequired(receipt) from error
        return receipt

    def reverse_loan_payment(self, path, loan_store, loan_id, payment_id, *, reversed_on,
                             reversal_id, source_id, expected_generation, actor, approved=False,
                             encryption_password=None, permissions=None):
        """Reverse a posted loan payment: post the exact inverse journal, keep its
        receipt, then reverse the payment in the loan schedule."""
        from datetime import date as _date
        from .loans import SQLiteLoanStore
        if not isinstance(loan_store, SQLiteLoanStore):
            raise ValueError("Ledger loan reversal requires a saved loan.")
        if not isinstance(reversed_on, _date):
            raise ValueError("The reversal date must be a calendar date.")
        _post_authority(approved, actor, expected_generation)
        loan = loan_store.load(loan_id)
        snapshot, _native = self.inspect(path, encryption_password=encryption_password,
                                         permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if loan.company_id != company_id:
            raise ValueError("Loan belongs to a different company.")
        posted = loan.ledger_receipts.get(payment_id)
        if posted is None:
            raise ValueError("Only a payment posted to the ledger has a journal to reverse.")
        if reversed_on.isoformat() < posted["posted_on"]:
            raise ValueError("A reversal cannot be dated before the payment it reverses.")
        memo = f"Reversal of loan {loan.loan_id} payment {payment_id}"
        splits = []
        for split in posted["splits"]:
            value = split["value"]
            inverse = value[1:] if value.startswith("-") else "-" + value
            splits.append(SplitInput(split["account_id"], inverse, memo))
        receipt_shape = {"command_id": "", "generation": 0, "payload_hash": "",
                         "native_transaction_id": "", "posted_on": reversed_on.isoformat(),
                         "splits": [{"account_id": split.account_id, "value": split.value,
                                     "memo": split.memo} for split in splits]}
        # Rehearse on a copy so a payment that can't be reversed never reaches the ledger.
        rehearsal = type(loan).from_payload(loan.to_payload())
        if payment_id not in rehearsal.ledger_reversals:
            rehearsal.record_ledger_reversal(payment_id, receipt_shape)
        rehearsal.reverse_payment(payment_id, reversal_id, source_id)
        command = PostingCommand(
            str(uuid5(NAMESPACE_URL,
                      f"aera:loan-payment-reversal:{company_id}:{loan.loan_id}:{payment_id}")),
            company_id, reversed_on.isoformat(), snapshot.metadata["currency"],
            f"Loan payment reversal: {loan.loan_id} / {payment_id}", tuple(splits))
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        try:
            if payment_id not in loan.ledger_reversals:
                loan.record_ledger_reversal(payment_id, {
                    "command_id": receipt.command_id, "generation": receipt.generation,
                    "payload_hash": receipt.payload_hash,
                    "native_transaction_id": receipt.native_transaction_id,
                    "posted_on": command.posted_on,
                    "splits": [{"account_id": split.account_id, "value": split.value,
                                "memo": split.memo} for split in command.splits]})
            loan.reverse_payment(payment_id, reversal_id, source_id)
            loan_store.save(loan)
        except Exception as error:
            raise LoanPostingRecoveryRequired(receipt) from error
        return receipt

    def post_asset_depreciation(self, path, asset_store, register_id, entry_id, *,
                                expense_account_id, accumulated_account_id, expected_generation,
                                actor, approved=False, encryption_password=None, permissions=None):
        """Post one recorded book depreciation entry: debit a native expense account and
        credit a native asset (accumulated depreciation) account, then keep the receipt."""
        from .assets_mileage import SQLiteAssetStore
        if not isinstance(asset_store, SQLiteAssetStore):
            raise ValueError("Ledger depreciation posting requires a saved asset register.")
        _post_authority(approved, actor, expected_generation)
        register = asset_store.load(register_id)
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if register.company_id != company_id:
            raise ValueError("Asset register belongs to a different company.")
        entry = next((item for item in register.book_entries if item["entry_id"] == entry_id), None)
        if entry is None:
            raise ValueError("Depreciation entry was not found.")
        account_types = {account.account_id: account.account_type for account in native.book.accounts}
        if not isinstance(expense_account_id, str) or account_types.get(expense_account_id) != "EXPENSE":
            raise ValueError("Depreciation expense must post to a native expense account.")
        if (not isinstance(accumulated_account_id, str)
                or account_types.get(accumulated_account_id) != "ASSET"):
            raise ValueError("Accumulated depreciation must post to a native asset account.")
        amount = entry["amount"]
        memo = f"Depreciation {entry['asset_id']} through {entry['period_end'].isoformat()}"
        command = PostingCommand(
            str(uuid5(NAMESPACE_URL,
                      f"aera:depreciation:{company_id}:{register.register_id}:{entry['entry_id']}")),
            company_id, entry["period_end"].isoformat(), snapshot.metadata["currency"],
            f"Book depreciation: {entry['entry_id']}",
            (SplitInput(expense_account_id, amount, memo),
             SplitInput(accumulated_account_id, f"-{amount}", memo)))
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        try:
            register.record_depreciation_receipt(entry["entry_id"], {
                "command_id": receipt.command_id, "generation": receipt.generation,
                "payload_hash": receipt.payload_hash,
                "native_transaction_id": receipt.native_transaction_id,
                "posted_on": command.posted_on,
                "splits": [{"account_id": split.account_id, "value": split.value, "memo": split.memo}
                           for split in command.splits]})
            asset_store.save(register)
        except Exception as error:
            raise DepreciationPostingRecoveryRequired(receipt) from error
        return receipt

    def _post_role_journal(self, path, *, key, company_id_of, description, posted_on, lines,
                           accounts, expected_kinds, expected_generation, actor, approved,
                           encryption_password, permissions, label):
        """Post (role, value) lines to native accounts whose kinds suit each role."""
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if company_id_of != company_id:
            raise ValueError(f"The {label} belongs to a different company.")
        account_types = {account.account_id: account.account_type for account in native.book.accounts}
        splits = []
        for role, value in lines:
            account_id = accounts.get(role)
            if not isinstance(account_id, str) or account_types.get(account_id) not in expected_kinds[role]:
                raise ValueError(f"The {label} {role.replace('_', '-')} account must be a native "
                                 f"{' or '.join(sorted(expected_kinds[role])).lower()} account.")
            splits.append(SplitInput(account_id, format(value, "f"), f"{description} {role}"))
        command = PostingCommand(str(uuid5(NAMESPACE_URL, f"aera:{key}:{company_id}")), company_id,
                                 posted_on.isoformat(), snapshot.metadata["currency"], description,
                                 tuple(splits))
        receipt = self.post(path, command, expected_generation=expected_generation, actor=actor,
                            approved=approved, encryption_password=encryption_password,
                            permissions=permissions)
        record = {"command_id": receipt.command_id, "generation": receipt.generation,
                  "payload_hash": receipt.payload_hash,
                  "native_transaction_id": receipt.native_transaction_id,
                  "posted_on": command.posted_on,
                  "splits": [{"account_id": split.account_id, "value": split.value, "memo": split.memo}
                             for split in command.splits]}
        return receipt, record

    def post_asset_acquisition(self, path, asset_store, register_id, asset_id, *, asset_account_id,
                               funding_account_id, improvement_id=None, expected_generation, actor,
                               approved=False, encryption_password=None, permissions=None):
        """Post an asset's (or one improvement's) cost: debit the native fixed-asset
        account, credit the bank, cash, payable, card or loan account that paid for it."""
        from .assets_mileage import SQLiteAssetStore
        if not isinstance(asset_store, SQLiteAssetStore):
            raise ValueError("Ledger asset posting requires a saved asset register.")
        _post_authority(approved, actor, expected_generation)
        register = asset_store.load(register_id)
        kind, key, posted_on, cost = register.acquisition_journal(asset_id, improvement_id)
        amount = Decimal(cost)
        if amount <= 0:
            raise ValueError("There is no cost to post.")
        receipt, record = self._post_role_journal(
            path, key=f"asset-{kind}:{register.register_id}:{key}", company_id_of=register.company_id,
            description=f"Asset {kind} {key}", posted_on=posted_on,
            lines=[("asset", amount), ("funding", -amount)],
            accounts={"asset": asset_account_id, "funding": funding_account_id},
            expected_kinds={"asset": {"ASSET"},
                            "funding": {"BANK", "CASH", "PAYABLE", "CREDIT", "LIABILITY"}},
            expected_generation=expected_generation, actor=actor, approved=approved,
            encryption_password=encryption_password, permissions=permissions, label="asset")
        try:
            register.record_ledger_receipt(kind, key, record)
            asset_store.save(register)
        except Exception as error:
            raise DepreciationPostingRecoveryRequired(receipt) from error
        return receipt

    def post_asset_disposal(self, path, asset_store, register_id, asset_id, *, asset_account_id,
                            accumulated_account_id, proceeds_account_id, gain_account_id,
                            loss_account_id, expected_generation, actor, approved=False,
                            encryption_password=None, permissions=None):
        """Post a disposal: proceeds in, accumulated depreciation cleared, cost removed
        and the book gain (income) or loss (expense) for the difference."""
        from .assets_mileage import SQLiteAssetStore
        if not isinstance(asset_store, SQLiteAssetStore):
            raise ValueError("Ledger asset posting requires a saved asset register.")
        _post_authority(approved, actor, expected_generation)
        register = asset_store.load(register_id)
        journal = register.disposal_journal(asset_id)
        result = Decimal(journal["gain_or_loss"])
        lines = [("proceeds", Decimal(journal["proceeds"])),
                 ("accumulated", Decimal(journal["accumulated"])),
                 ("asset", -Decimal(journal["cost"])),
                 ("gain", -result) if result > 0 else ("loss", -result)]
        receipt, record = self._post_role_journal(
            path, key=f"asset-disposal:{register.register_id}:{journal['asset_id']}",
            company_id_of=register.company_id, description=f"Asset disposal {journal['asset_id']}",
            posted_on=journal["disposal_date"], lines=[line for line in lines if line[1]],
            accounts={"proceeds": proceeds_account_id, "accumulated": accumulated_account_id,
                      "asset": asset_account_id, "gain": gain_account_id, "loss": loss_account_id},
            expected_kinds={"proceeds": {"BANK", "CASH", "RECEIVABLE"}, "accumulated": {"ASSET"},
                            "asset": {"ASSET"}, "gain": {"INCOME"}, "loss": {"EXPENSE"}},
            expected_generation=expected_generation, actor=actor, approved=approved,
            encryption_password=encryption_password, permissions=permissions, label="asset")
        try:
            register.record_ledger_receipt("disposal", journal["asset_id"], record)
            asset_store.save(register)
        except Exception as error:
            raise DepreciationPostingRecoveryRequired(receipt) from error
        return receipt

    def post_lease_journal(self, path, lease_store, lease_id, journal_id, *, accounts,
                           expected_generation, actor, approved=False, encryption_password=None,
                           permissions=None):
        """Post one lease journal (commencement, remeasurement:N, payment:N, cost:N or
        termination). accounts maps right_of_use, liability, cash, expense, gain and
        loss to native accounts of a suitable kind."""
        from .leases import SQLiteLeaseStore
        if not isinstance(lease_store, SQLiteLeaseStore):
            raise ValueError("Ledger lease posting requires a saved lease.")
        if not isinstance(accounts, Mapping):
            raise ValueError("Lease accounts are required.")
        _post_authority(approved, actor, expected_generation)
        lease = lease_store.load(lease_id)
        posted_on, lines = lease.journal(journal_id)
        receipt, record = self._post_role_journal(
            path, key=f"lease:{lease.lease_id}:{journal_id}", company_id_of=lease.company_id,
            description=f"Lease {lease.lease_id} {journal_id}", posted_on=posted_on, lines=lines,
            accounts=dict(accounts),
            expected_kinds={"right_of_use": {"ASSET"}, "liability": {"LIABILITY"},
                            "cash": {"BANK", "CASH"}, "expense": {"EXPENSE"}, "gain": {"INCOME"},
                            "loss": {"EXPENSE"}},
            expected_generation=expected_generation, actor=actor, approved=approved,
            encryption_password=encryption_password, permissions=permissions, label="lease")
        try:
            lease.record_ledger_receipt(journal_id, record)
            lease_store.save(lease)
        except Exception as error:
            raise LeasePostingRecoveryRequired(receipt) from error
        return receipt

    def post_schedule_entry(self, path, schedule, *, entry_id, entry_date, kind, amount,
                            source_id, schedule_account_id, counter_account_id,
                            expected_generation, actor, approved=False, run_id=None,
                            reverses_entry_id=None, encryption_password=None,
                            permissions=None):
        """Post and record one prepaid/accrual schedule event with retry-stable identity."""
        from .schedules import AccrualSchedule, PrepaidSchedule, ScheduleError
        if not isinstance(schedule, PrepaidSchedule):
            raise ValueError("A prepaid or accrual schedule is required.")
        if not schedule.is_durable:
            raise ValueError("Ledger schedule posting requires a durable schedule store.")
        _post_authority(approved, actor, expected_generation)
        snapshot = self._store(path, encryption_password).read(permissions=permissions)
        if schedule.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Schedule belongs to a different company.")
        values = {"entry_id": entry_id, "entry_date": entry_date, "kind": kind,
                  "amount": amount, "source_id": source_id, "run_id": run_id,
                  "reverses_entry_id": reverses_entry_id}
        existing = schedule.entry_by_source(source_id)
        if existing is None:
            entry = schedule.preview_entry(**values)
        else:
            try:
                normalized_amount = format(Decimal(amount), "f")
            except (InvalidOperation, TypeError, ValueError) as error:
                raise ScheduleError("Schedule entry amount is invalid.") from error
            prior_run = next((item["run_id"] for item in schedule.release_history
                              if item["entry_id"] == existing.entry_id), None)
            normalized_run = run_id.strip() if isinstance(run_id, str) else run_id
            normalized_reversal = (reverses_entry_id.strip()
                                   if isinstance(reverses_entry_id, str) else reverses_entry_id)
            if (existing.entry_id != str(entry_id).strip()
                    or existing.entry_date != entry_date
                    or existing.kind != str(kind).strip()
                    or existing.amount != normalized_amount
                    or existing.reverses_entry_id != normalized_reversal
                    or prior_run != normalized_run):
                raise ValueError("Schedule source ID was reused with changed entry content.")
            entry = existing
        try:
            exact_amount = Decimal(entry.amount)
        except InvalidOperation as error:
            raise ScheduleError("Saved schedule amount is invalid.") from error
        if exact_amount <= 0:
            raise ScheduleError("A ledger schedule posting must have a positive amount.")
        value = format(exact_amount, "f")
        if isinstance(schedule, AccrualSchedule):
            positive_account, negative_account = (
                (counter_account_id, schedule_account_id)
                if entry.kind in {"addition", "reversal"}
                else (schedule_account_id, counter_account_id))
        else:
            positive_account, negative_account = (
                (schedule_account_id, counter_account_id)
                if entry.kind in {"addition", "reversal"}
                else (counter_account_id, schedule_account_id))
        command_id = str(uuid5(
            NAMESPACE_URL,
            f"aera:schedule:{snapshot.metadata['company_id']}:{schedule.schedule_id}:{entry.source_id}"))
        command = PostingCommand(
            command_id, snapshot.metadata["company_id"], entry.entry_date.isoformat(),
            snapshot.metadata["currency"],
            f"{schedule.schedule_type.title()} schedule {entry.kind}: {schedule.schedule_id} / {entry.entry_id}",
            (SplitInput(positive_account, value, f"Schedule source {entry.source_id}"),
             SplitInput(negative_account, f"-{value}", f"Schedule source {entry.source_id}")))
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        schedule_receipt = {
            "command_id": receipt.command_id, "generation": receipt.generation,
            "payload_hash": receipt.payload_hash,
            "native_transaction_id": receipt.native_transaction_id,
            "posted_on": command.posted_on, "currency": command.currency,
            "splits": tuple({"account_id": split.account_id, "value": split.value,
                             "memo": split.memo} for split in command.splits),
        }
        if existing is None:
            try:
                schedule.record(**values, ledger_receipt=schedule_receipt)
            except Exception as error:
                raise SchedulePostingRecoveryRequired(receipt) from error
        elif existing.ledger_receipt != schedule_receipt:
            raise ScheduleError("Saved schedule entry lacks the matching durable ledger receipt.")
        return receipt

    def rename(self, path, name, *, actor, expected_generation, encryption_password=None,
               permissions=None):
        store = self._store(path, encryption_password)
        snapshot = store.read()
        if permissions is not None:
            permissions.authorize("manage_company", company_id=snapshot.metadata["company_id"])
        if not _native_text(name) or not name.strip() or len(name) > 200:
            raise ValueError("Company name must contain 1 to 200 valid text characters.")
        return store.rename(name.strip(), actor=actor, expected_generation=expected_generation,
                            permissions=permissions, company_id=snapshot.metadata["company_id"])

    def validate(self, path, command, *, encryption_password=None, permissions=None):
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        return validate_posting(command, native.book, snapshot.closed_through)

    def export_taxora(self, path, *, package_id, tax_year, period, generated_at,
                      accounting_basis="accrual", taxora_client_id=None, sections=None,
                      encryption_password=None, permissions=None):
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        engine = snapshot.metadata.get("native_engine", {})
        engine_version = engine.get("version", "unknown") if isinstance(engine, dict) else str(engine)
        return build_transfer(
            package_id=package_id, company_id=snapshot.metadata["company_id"],
            tax_year=tax_year, currency=snapshot.metadata["currency"],
            accounting_basis=accounting_basis, period=period,
            company_generation=snapshot.generation, book_payload=snapshot.native_payload,
            generated_at=generated_at, aera_version="development",
            engine_version=engine_version, taxora_client_id=taxora_client_id,
            sections=sections,
        )

    def validate_taxora_export(self, path, package, *, encryption_password=None, permissions=None):
        """Validate a Taxora envelope against the current authorized snapshot."""
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        checked = validate_transfer_freshness(
            package, company_generation=snapshot.generation,
            book_payload=snapshot.native_payload)
        if checked["company_id"] != snapshot.metadata["company_id"]:
            raise ValueError("Transfer package company does not match the company file.")
        return checked

    def prepare_taxora_adjustment(self, path, proposal, *, encryption_password=None,
                                  permissions=None):
        checked = validate_adjustment_proposal(proposal)
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        if checked["company_id"] != snapshot.metadata["company_id"]:
            raise TaxoraContractError("Adjustment company does not match the company file.")
        if checked["source_company_generation"] != snapshot.generation:
            raise RevisionConflict("Adjustment source generation is stale.")
        if checked["source_book_sha256"] != snapshot.payload_hash:
            raise RevisionConflict("Adjustment source book hash is stale.")
        if checked["scope"] != "financial_book":
            raise TaxoraContractError("Tax-only adjustments cannot enter the ledger posting path.")
        command = command_from_dict(checked["journal"])
        return validate_posting(command, native.book, snapshot.closed_through)

    def post_taxora_adjustment(self, path, proposal, *, actor, approved=False,
                               encryption_password=None, permissions=None):
        checked = validate_adjustment_proposal(proposal)
        snapshot = self._store(path, encryption_password).read()
        if checked["company_id"] != snapshot.metadata["company_id"]:
            raise TaxoraContractError("Adjustment company does not match the company file.")
        if checked["scope"] != "financial_book":
            raise TaxoraContractError("Tax-only adjustments cannot enter the ledger posting path.")
        # Let the common posting boundary resolve an identical retry before
        # rejecting a stale generation. A hash mismatch against the current
        # generation is never an eligible retry and must fail closed here.
        if (checked["source_company_generation"] == snapshot.generation and
                checked["source_book_sha256"] != snapshot.payload_hash):
            raise RevisionConflict("Adjustment source book hash is stale.")
        command = command_from_dict(checked["journal"])
        return self.post(path, command,
                         expected_generation=checked["source_company_generation"],
                         actor=actor, approved=approved, encryption_password=encryption_password,
                         permissions=permissions)

    def post_batch(self, path, batch, *, batch_id, command_id, posted_on, description,
                   expected_generation, actor, approved=False, encryption_password=None,
                   permissions=None):
        """Route an approved review batch through the ordinary posting boundary."""
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        command = batch.as_posting_command(
            batch_id, command_id=command_id, company_id=snapshot.metadata["company_id"],
            posted_on=posted_on, currency=snapshot.metadata["currency"],
            description=description)
        return self.post(path, command, expected_generation=expected_generation,
                         actor=actor, approved=approved, encryption_password=encryption_password,
                         permissions=permissions)

    def post_overhead_allocation(self, path, allocation_book, run_id, *, pool_account_id,
                                 target_account_ids, expected_generation, actor, approved=False,
                                 encryption_password=None, permissions=None):
        """Post a reviewed durable overhead run through the common journal boundary."""
        from .planning import OverheadAllocationBook
        if not isinstance(allocation_book, OverheadAllocationBook) or not allocation_book.is_durable:
            raise ValueError("Overhead posting requires a durable allocation book.")
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        if allocation_book.book_id != snapshot.metadata["company_id"]:
            raise ValueError("Overhead allocation book does not match the company.")
        command = allocation_book.posting_command(
            run_id, company_id=snapshot.metadata["company_id"],
            currency=snapshot.metadata["currency"], pool_account_id=pool_account_id,
            target_account_ids=target_account_ids)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        try:
            allocation_book.record_posting_receipt(
                run_id, asdict(receipt), tuple({"account_id": split.account_id,
                                                "value": split.value, "memo": split.memo}
                                               for split in command.splits))
        except Exception as error:
            raise OverheadPostingRecoveryRequired(receipt) from error
        return receipt

    def post_invoice(self, path, ar_book, invoice_id, *, command_id, posted_on,
                     receivables_account_id, revenue_account_ids,
                     tax_payable_account_id=None, inventory_book=None,
                     cogs_account_ids=None, inventory_asset_account_id=None,
                     expected_generation, actor,
                     approved=False, encryption_password=None, permissions=None):
        """Post an invoice, with optional source-matched FIFO COGS, through the journal boundary."""
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("Invoice posting requires an AR/AP book.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        if inventory_book is not None:
            from .inventory import InventoryBook
            if not isinstance(inventory_book, InventoryBook) or not inventory_book.is_durable:
                raise ValueError("Invoice COGS requires a durable inventory book.")
            if inventory_book.book_id != snapshot.metadata["company_id"]:
                raise ValueError("Invoice COGS inventory book does not match the company.")
            if (not isinstance(cogs_account_ids, Mapping) or
                    not isinstance(inventory_asset_account_id, str) or
                    not inventory_asset_account_id.strip()):
                raise ValueError("Invoice COGS requires item account mappings and an inventory asset account.")
            account_types = {account.account_id: account.account_type
                             for account in native.book.accounts}
            cogs_accounts = set()
            for account_id in cogs_account_ids.values():
                if not isinstance(account_id, str) or not account_id.strip():
                    raise ValueError("Every COGS account ID must be a nonempty string.")
                cogs_accounts.add(account_id.strip())
            if any(account_types.get(account_id) != "EXPENSE" for account_id in cogs_accounts):
                raise ValueError("Every COGS account must be a native expense account.")
            if account_types.get(inventory_asset_account_id.strip()) != "ASSET":
                raise ValueError("Inventory relief requires a native asset account.")
        elif cogs_account_ids is not None or inventory_asset_account_id is not None:
            raise ValueError("Invoice COGS mappings require a durable inventory book.")
        command = ar_book.posting_command(
            invoice_id, command_id=command_id,
            company_id=snapshot.metadata["company_id"], posted_on=posted_on,
            currency=snapshot.metadata["currency"],
            receivables_account_id=receivables_account_id,
            revenue_account_ids=revenue_account_ids,
            tax_payable_account_id=tax_payable_account_id,
            inventory_book=inventory_book, cogs_account_ids=cogs_account_ids,
            inventory_asset_account_id=inventory_asset_account_id)
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        if inventory_book is not None:
            from aera.inventory import InventoryError
            document = ar_book.document_snapshot(invoice_id)
            try:
                inventory_book.validate_invoice_cogs_claim(
                    invoice_id, tuple(line["source_id"] for line in document.lines),
                    validated.request_hash)
            except InventoryError as error:
                raise ValueError(f"Invoice COGS source claim failed: {error}") from error
        self._bind_ar_ap_posting(
            ar_book, f"invoice:{invoice_id}", command, validated, event_type="invoice",
            expected_generation=expected_generation, actor=actor, approved=approved,
            permissions=permissions, document_id=invoice_id)
        if inventory_book is not None:
            try:
                inventory_book.claim_invoice_cogs(
                    invoice_id, tuple(line["source_id"] for line in document.lines),
                    validated.request_hash)
            except InventoryError as error:
                raise ValueError(f"Invoice COGS source claim failed: {error}") from error
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            f"invoice:{invoice_id}", command, receipt, request_hash=validated.request_hash,
            event_type="invoice", document_id=invoice_id)
        return receipt

    def post_customer_payment(self, path, ar_book, payment_id, *, command_id, posted_on,
                              bank_account_id, receivables_account_id,
                              fee_expense_account_id=None, expected_generation, actor,
                              approved=False, encryption_password=None, permissions=None):
        """Post payment cash and receivable reduction through the shared boundary."""
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("Customer payment posting requires an AR/AP book.")
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        command = ar_book.payment_posting_command(
            payment_id, command_id=command_id, company_id=snapshot.metadata["company_id"],
            posted_on=posted_on, currency=snapshot.metadata["currency"],
            bank_account_id=bank_account_id, receivables_account_id=receivables_account_id,
            fee_expense_account_id=fee_expense_account_id)
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        self._bind_ar_ap_posting(
            ar_book, f"customer-payment:{payment_id}", command, validated,
            event_type="customer_payment", expected_generation=expected_generation,
            actor=actor, approved=approved, permissions=permissions, payment_id=payment_id)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            f"customer-payment:{payment_id}", command, receipt,
            request_hash=validated.request_hash, event_type="customer_payment",
            payment_id=payment_id)
        return receipt

    def post_credit_memo(self, path, ar_book, credit_id, *, command_id, posted_on,
                         receivables_account_id, returns_account_id, tax_payable_account_id=None,
                         expected_generation, actor, approved=False,
                         encryption_password=None, permissions=None):
        """Post a customer credit memo to receivables and sales returns."""
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook) or not ar_book.is_durable:
            raise ValueError("Customer credit memo posting requires durable AR/AP records.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        account_types = {account.account_id: account.account_type for account in native.book.accounts}
        credit = ar_book.document_snapshot(credit_id)
        if (account_types.get(receivables_account_id) != "RECEIVABLE" or
                account_types.get(returns_account_id) != "INCOME" or
                (Decimal(credit.tax_amount) > 0 and
                 account_types.get(tax_payable_account_id) not in {"LIABILITY", "CREDIT"})):
            raise ValueError("Credit memos require a native receivables account and sales-returns income account.")
        command = ar_book.credit_posting_command(
            credit_id, command_id=command_id, company_id=snapshot.metadata["company_id"],
            posted_on=posted_on, currency=snapshot.metadata["currency"],
            receivables_account_id=receivables_account_id,
            returns_account_id=returns_account_id,
            tax_payable_account_id=tax_payable_account_id)
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        self._bind_ar_ap_posting(
            ar_book, f"credit:{credit_id}", command, validated, event_type="credit",
            expected_generation=expected_generation, actor=actor, approved=approved,
            permissions=permissions, document_id=credit_id)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            f"credit:{credit_id}", command, receipt, request_hash=validated.request_hash,
            event_type="credit", document_id=credit_id)
        return receipt

    def post_customer_refund(self, path, ar_book, refund_source_id, *, command_id, posted_on,
                             bank_account_id, receivables_account_id,
                             fee_expense_account_id=None, expected_generation, actor,
                             approved=False, encryption_password=None, permissions=None):
        """Pay a saved customer credit memo through the native journal boundary."""
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook) or not ar_book.is_durable:
            raise ValueError("Customer refund posting requires durable AR/AP records.")
        source = refund_source_id.strip() if isinstance(refund_source_id, str) else ""
        settlement = next((item for item in ar_book.settlements
                           if item.get("source_id") == source and item.get("type") == "refund"), None)
        if settlement is None:
            raise ValueError("A saved customer refund settlement is required.")
        credit = ar_book.document_snapshot(settlement["document_id"])
        if credit.kind != "credit":
            raise ValueError("Customer refunds must settle a customer credit memo.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        account_types = {account.account_id: account.account_type for account in native.book.accounts}
        if (account_types.get(bank_account_id) not in {"BANK", "CASH"} or
                account_types.get(receivables_account_id) != "RECEIVABLE" or
                (fee_expense_account_id is not None and
                 account_types.get(fee_expense_account_id) != "EXPENSE")):
            raise ValueError("Customer refunds require native bank, receivables and optional fee accounts.")
        command = ar_book.refund_posting_command(
            source, command_id=command_id, company_id=snapshot.metadata["company_id"],
            posted_on=posted_on, currency=snapshot.metadata["currency"],
            bank_account_id=bank_account_id, receivables_account_id=receivables_account_id,
            fee_expense_account_id=fee_expense_account_id)
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        event_id = f"customer-refund:{source}"
        self._bind_ar_ap_posting(
            ar_book, event_id, command, validated, event_type="customer_refund",
            expected_generation=expected_generation, actor=actor, approved=approved,
            permissions=permissions, document_id=credit.document_id, payment_id=source)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            event_id, command, receipt, request_hash=validated.request_hash,
            event_type="customer_refund", document_id=credit.document_id, payment_id=source)
        return receipt

    def post_customer_payment_reversal(
            self, path, ar_book, payment_id, reversal_source_id, *, posted_on,
            expected_generation, actor, approved=False, reconciliation_books=(),
            encryption_password=None, permissions=None):
        """Reverse a posted customer payment through the native journal boundary."""
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook) or not ar_book.is_durable:
            raise ValueError("Customer payment reversal requires durable AR/AP records.")
        payment_key = payment_id.strip() if isinstance(payment_id, str) else ""
        reversal_key = reversal_source_id.strip() if isinstance(reversal_source_id, str) else ""
        if not payment_key or not reversal_key:
            raise ValueError("Payment and reversal source IDs are required.")
        event_id = f"customer-payment-reversal:{reversal_key}"
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        original = next((record for record in ar_book.ledger_receipts
                         if record.get("event_id") == f"customer-payment:{payment_key}" and
                         record.get("event_type") == "customer_payment"), None)
        if original is None:
            raise ValueError("A successfully posted customer payment is required before reversal.")
        original_intent = next((intent for intent in ar_book.ledger_posting_intents
                                if intent.get("event_id") == original["event_id"]), None)
        if (original_intent is None or
                original_intent.get("company_id") != snapshot.metadata["company_id"] or
                original.get("currency") != snapshot.metadata["currency"]):
            raise ValueError("Customer payment receipt does not match this company and currency.")
        plan = self.prepare_transaction_reversal(
            path, original["native_transaction_id"], posted_on,
            reconciliation_books=reconciliation_books,
            encryption_password=encryption_password, permissions=permissions)
        command = plan["command"]
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        self._bind_ar_ap_posting(
            ar_book, event_id, command, validated,
            event_type="customer_payment_reversal", expected_generation=expected_generation,
            actor=actor, approved=approved, permissions=permissions,
            payment_id=payment_key, reversal_source_id=reversal_key)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            event_id, command, receipt, request_hash=validated.request_hash,
            event_type="customer_payment_reversal", payment_id=payment_key,
            reversal_source_id=reversal_key)
        return MappingProxyType({"receipt": receipt, "reconciliation_impacts": plan[
            "reconciliation_impacts"], "requires_reconciliation_review": plan[
            "requires_reconciliation_review"]})

    def post_bill(self, path, ar_book, bill_id, *, command_id, posted_on,
                  payables_account_id, expense_account_id=None, expense_account_ids=None,
                  goods_received_account_id=None, purchase_receipt_store=None,
                  expected_generation, actor,
                  approved=False, encryption_password=None, permissions=None):
        """Post a vendor bill's expense and payable through the common boundary."""
        from .ar_ap import ArApBook
        if permissions is None:
            raise PermissionError("Vendor bill posting requires company-scoped role permissions.")
        if not isinstance(actor, str) or permissions.user_id != actor.strip():
            raise PermissionError("Vendor bill actor must match the authorized company user.")
        if not isinstance(ar_book, ArApBook):
            raise ValueError("Vendor bill posting requires an AR/AP book.")
        ar_book.require_document_approved(bill_id, "bill")
        bill = ar_book.document_snapshot(bill_id)
        receipt_lines = tuple(line for line in bill.lines
                              if line.get("purchase_receipt_id") is not None)
        if receipt_lines:
            if purchase_receipt_store is None:
                raise ValueError("Receipt-linked bills require their purchase receipt store.")
            from .purchase_receipts import PurchaseReceiptError, SQLitePurchaseReceiptStore
            if not isinstance(purchase_receipt_store, SQLitePurchaseReceiptStore):
                raise ValueError("Purchase receipt storage is invalid.")
            try:
                purchase_receipt_store.verify_bill_allocation(
                    bill.document_id, bill.source_id, receipt_lines)
            except PurchaseReceiptError as error:
                raise ValueError(f"Receipt-linked bill failed source verification: {error}") from error
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        command = ar_book.bill_posting_command(
            bill_id, command_id=command_id, company_id=snapshot.metadata["company_id"],
            posted_on=posted_on, currency=snapshot.metadata["currency"],
            payables_account_id=payables_account_id,
            expense_account_id=expense_account_id,
            expense_account_ids=expense_account_ids,
            goods_received_account_id=goods_received_account_id)
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        self._bind_ar_ap_posting(
            ar_book, f"bill:{bill_id}", command, validated, event_type="bill",
            expected_generation=expected_generation, actor=actor, approved=approved,
            permissions=permissions, document_id=bill_id)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            f"bill:{bill_id}", command, receipt, request_hash=validated.request_hash,
            event_type="bill", document_id=bill_id)
        return receipt

    def configure_ap_approval_policy(self, path, ar_book, kind, *, approver_ids, source_id,
                                     required_approvals=1, permissions, permission_book,
                                     encryption_password=None):
        from .ar_ap import ArApBook
        from .permissions import PermissionBook
        if not isinstance(ar_book, ArApBook) or not isinstance(permission_book, PermissionBook):
            raise ValueError("AR/AP and permission books are required.")
        snapshot = self._store(path, encryption_password).read()
        if permissions is None:
            raise PermissionError("Configuring payables approval requires company-scoped permissions.")
        permissions.authorize("manage_payables", company_id=snapshot.metadata["company_id"])
        if not isinstance(approver_ids, (tuple, list, set, frozenset)):
            raise ValueError("Configured AP approvers must be a sequence of authorized users.")
        normalized = tuple(approver_ids)
        for user_id in normalized:
            permission_book.authorize_user(
                user_id, "approve_payables", company_id=snapshot.metadata["company_id"])
        return ar_book.configure_document_approval(
            kind, approver_ids=normalized, source_id=source_id,
            required_approvals=required_approvals, configured_by=permissions.user_id)

    def request_ap_approval(self, path, ar_book, document_id, *, permissions, source_id=None,
                            submitted_on=None, encryption_password=None):
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("An AR/AP book is required.")
        snapshot = self._store(path, encryption_password).read()
        if permissions is None:
            raise PermissionError("Submitting a payables document requires company-scoped permissions.")
        permissions.authorize("manage_payables", company_id=snapshot.metadata["company_id"])
        return ar_book.request_document_approval(
            document_id, permissions.user_id, source_id=source_id, submitted_on=submitted_on)

    def ap_approval_reminders(self, path, ar_book, as_of, *, permissions, interval_days=7,
                              encryption_password=None):
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("An AR/AP book is required.")
        snapshot = self._store(path, encryption_password).read()
        if permissions is None:
            raise PermissionError("Reading payables reminders requires company-scoped permissions.")
        permissions.authorize("manage_payables", company_id=snapshot.metadata["company_id"])
        return ar_book.approval_reminders(as_of, interval_days=interval_days)

    def record_ap_approval_reminder(self, path, ar_book, document_id, reminder_id, *,
                                    recorded_on, source_id, permissions, interval_days=7,
                                    encryption_password=None):
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("An AR/AP book is required.")
        snapshot = self._store(path, encryption_password).read()
        if permissions is None:
            raise PermissionError("Recording payables reminders requires company-scoped permissions.")
        permissions.authorize("manage_payables", company_id=snapshot.metadata["company_id"])
        return ar_book.record_approval_reminder(
            document_id, reminder_id, permissions.user_id, recorded_on=recorded_on,
            source_id=source_id, interval_days=interval_days)

    def approve_ap_document(self, path, ar_book, document_id, *, permissions, source_id=None,
                            encryption_password=None):
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("An AR/AP book is required.")
        snapshot = self._store(path, encryption_password).read()
        if permissions is None:
            raise PermissionError("Approving payables requires company-scoped permissions.")
        permissions.authorize("approve_payables", company_id=snapshot.metadata["company_id"])
        return ar_book.approve_document(
            document_id, permissions.user_id, source_id=source_id)

    def reject_ap_document(self, path, ar_book, document_id, *, permissions, source_id=None,
                           encryption_password=None):
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("An AR/AP book is required.")
        snapshot = self._store(path, encryption_password).read()
        if permissions is None:
            raise PermissionError("Rejecting payables requires company-scoped permissions.")
        permissions.authorize("approve_payables", company_id=snapshot.metadata["company_id"])
        return ar_book.reject_document(
            document_id, permissions.user_id, source_id=source_id)

    def post_vendor_payment(self, path, ar_book, bill_id, settlement_source_id, *,
                            command_id, posted_on, bank_account_id, payables_account_id,
                            fee_expense_account_id=None, expected_generation, actor,
                            approved=False, encryption_password=None, permissions=None):
        """Post a vendor settlement through the company journal boundary."""
        from .ar_ap import ArApBook
        if not isinstance(ar_book, ArApBook):
            raise ValueError("Vendor payment posting requires an AR/AP book.")
        ar_book.require_document_approved(bill_id, "bill")
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        command = ar_book.vendor_payment_posting_command(
            bill_id, settlement_source_id, command_id=command_id,
            company_id=snapshot.metadata["company_id"], posted_on=posted_on,
            currency=snapshot.metadata["currency"], bank_account_id=bank_account_id,
            payables_account_id=payables_account_id,
            fee_expense_account_id=fee_expense_account_id)
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        self._bind_ar_ap_posting(
            ar_book, f"vendor-payment:{settlement_source_id}", command, validated,
            event_type="vendor_payment", expected_generation=expected_generation,
            actor=actor, approved=approved, permissions=permissions,
            payment_id=settlement_source_id)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        ar_book.record_ledger_receipt(
            f"vendor-payment:{settlement_source_id}", command, receipt,
            request_hash=validated.request_hash, event_type="vendor_payment",
            payment_id=settlement_source_id)
        return receipt

    def post_sales_tax_payment(self, path, sales_tax_book, package, *, receipt_id,
                               amount, occurred_on, posted_on, bank_account_id,
                               tax_payable_account_id, expected_generation, actor,
                               approved=False, external_reference=None,
                               encryption_password=None, permissions=None):
        """Post a reviewed sales-tax remittance and retain its ledger receipt."""
        from .sales_tax import SalesTaxBook, TaxRuleError
        if not isinstance(sales_tax_book, SalesTaxBook):
            raise ValueError("Sales-tax payment requires a SalesTaxBook.")
        _post_authority(approved, actor, expected_generation)
        snapshot, _ = self.inspect(path, encryption_password=encryption_password,
                                   permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if snapshot.metadata["currency"] != "USD":
            raise ValueError("Sales-tax ledger payments currently require a USD company.")
        if permissions is not None:
            permissions.authorize("post_journal", company_id=company_id)
            if permissions.user_id != actor.strip():
                raise PermissionError("Posting actor must match the authenticated user.")
        if (not isinstance(posted_on, str) or len(posted_on) != 10
                or not all(isinstance(value, str) and value.strip()
                           for value in (bank_account_id, tax_payable_account_id))):
            raise ValueError("Sales-tax payment date and ledger accounts are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise ValueError("Sales-tax payment posting date must use YYYY-MM-DD.") from error
        if not isinstance(receipt_id, str) or not receipt_id.strip():
            raise ValueError("Sales-tax receipt ID is required.")
        if not isinstance(package, MappingProxyType):
            raise ValueError("A generated sales-tax filing package is required.")
        package_hash = package.get("sha256")
        if not isinstance(package_hash, str) or not package_hash.strip():
            raise ValueError("A generated sales-tax filing package is required.")
        try:
            normalized_amount = sales_tax_book.normalize_payment_amount(amount)
        except TaxRuleError as error:
            raise ValueError("Sales-tax payment amount is invalid.") from error
        identity = "|".join((company_id, package_hash, receipt_id.strip(),
                             normalized_amount, posted_on, bank_account_id.strip(),
                             tax_payable_account_id.strip()))
        command_id = str(uuid5(NAMESPACE_URL, "aera-sales-tax-payment:" + identity))
        try:
            proposed = sales_tax_book.validate_filing_receipt(
                package, action="payment", receipt_id=receipt_id, actor=actor,
                occurred_on=occurred_on, approved=approved, amount=amount,
                external_reference=external_reference, ledger_command_id=command_id)
        except TaxRuleError as error:
            raise ValueError("Sales-tax payment receipt conflicts with a prior payment.") from error
        memo = f"Sales tax {package['jurisdiction']} {package['period']} ({package['sha256']})"
        command = PostingCommand(
            command_id, company_id, posted_on, "USD",
            f"Sales tax payment {package['jurisdiction']} {package['period']}",
            (SplitInput(tax_payable_account_id, proposed["amount"], memo),
             SplitInput(bank_account_id, "-" + proposed["amount"], memo)))
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        try:
            sales_tax_book.record_filing_receipt(
                package, action="payment", receipt_id=receipt_id, actor=actor,
                occurred_on=occurred_on, approved=approved, amount=amount,
                external_reference=external_reference, ledger_receipt=receipt,
                ledger_command=validated.as_dict(), ledger_request_hash=validated.request_hash)
        except TaxRuleError as error:
            raise ValueError("Ledger payment posted, but its tax-book receipt needs recovery.") from error
        return receipt

    def reconcile_sales_tax_ledger(self, path, sales_tax_book, *,
                                   encryption_password=None, permissions=None):
        """Verify durable sales-tax payment receipts against native ledger read-back."""
        from .sales_tax import SalesTaxBook
        if not isinstance(sales_tax_book, SalesTaxBook) or not sales_tax_book.is_durable:
            raise ValueError("Sales-tax ledger reconciliation requires a durable sales-tax book.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        transactions = native.details.get("transactions")
        if not isinstance(transactions, (tuple, list)):
            raise ValueError("Native read-back has no transaction history.")
        by_id = {}
        for transaction in transactions:
            if not isinstance(transaction, dict) or not isinstance(transaction.get("id"), str):
                raise ValueError("Native transaction history contains an invalid record.")
            try:
                transaction_id = str(UUID(transaction["id"]))
            except (TypeError, ValueError, AttributeError) as error:
                raise ValueError("Native transaction history contains an invalid identity.") from error
            by_id.setdefault(transaction_id, []).append(transaction)
        rows, missing, source_ids = [], [], set()
        for payment in sales_tax_book.filing_receipts:
            if payment["action"] != "payment":
                continue
            command = payment.get("ledger_command")
            transaction_id = payment.get("ledger_transaction_id")
            valid = isinstance(command, Mapping) and isinstance(transaction_id, str)
            if valid:
                try:
                    transaction_id = str(UUID(transaction_id))
                    request_hash = hashlib.sha256(json.dumps(
                        dict(command), ensure_ascii=False, sort_keys=True,
                        separators=(",", ":")).encode("utf-8")).hexdigest()
                    matches = by_id.get(transaction_id, ())
                    valid = (command.get("command_id") == payment.get("ledger_command_id") and
                             command.get("company_id") == company_id and
                             payment.get("ledger_request_hash") == request_hash and
                             len(matches) == 1 and
                             _native_transaction_matches_command(matches[0], command))
                except (TypeError, ValueError, AttributeError):
                    valid = False
            if valid:
                source_ids.add(transaction_id)
            else:
                missing.append((payment.get("receipt_id"),
                                "sales-tax payment transaction missing or does not match its receipt"))
            rows.append(MappingProxyType({"receipt_id": payment.get("receipt_id"),
                                          "transaction_id": transaction_id if valid else None,
                                          "matched": bool(valid)}))
        return MappingProxyType({
            "company_id": company_id, "company_generation": snapshot.generation,
            "transactions": tuple(rows), "missing_or_mismatched": tuple(missing),
            "source_transaction_ids": tuple(sorted(source_ids)),
            "reconciled": bool(rows) and not missing,
        })

    def reconcile_sales_tax_activity_ledger(self, path, sales_tax_book, ar_book,
                                            jurisdiction, period, *,
                                            encryption_password=None, permissions=None):
        """Tie every filing activity to a taxed AR/AP line and its native journal."""
        from .ar_ap import ArApBook
        from .sales_tax import SalesTaxBook
        if (not isinstance(sales_tax_book, SalesTaxBook) or not sales_tax_book.is_durable or
                not isinstance(ar_book, ArApBook) or not ar_book.is_durable):
            raise ValueError("Sales-tax activity reconciliation requires durable tax and AR/AP books.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if sales_tax_book.book_id != company_id or ar_book.book_id != company_id:
            raise ValueError("Sales-tax and AR/AP books must belong to the company ledger.")
        package = sales_tax_book.filing_package(jurisdiction, period)
        try:
            package_content = json.loads(package["content"])
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError("Sales-tax filing package content is invalid.") from error
        transactions = native.details.get("transactions")
        if not isinstance(transactions, (tuple, list)):
            raise ValueError("Native read-back has no transaction history.")
        transactions_by_id = {}
        for transaction in transactions:
            if isinstance(transaction, dict) and isinstance(transaction.get("id"), str):
                try:
                    transaction_id = str(UUID(transaction["id"]))
                except (TypeError, ValueError, AttributeError):
                    continue
                transactions_by_id.setdefault(transaction_id, []).append(transaction)
        receipts = {item.get("document_id"): item for item in ar_book.ledger_receipts
                    if item.get("event_type") in {"invoice", "credit"}}
        source_lines = {}
        for document in ar_book.documents(kind="invoice") + ar_book.documents(kind="credit"):
            for line in document.lines:
                source = line.get("source_id")
                if isinstance(source, str) and source:
                    if source in source_lines:
                        raise ValueError("AR/AP tax line source is ambiguous.")
                    source_lines[source] = (document, line)

        def receipt_matches(receipt, transaction):
            if (not isinstance(receipt, Mapping) or not isinstance(transaction, dict) or
                    str(UUID(receipt.get("native_transaction_id"))) !=
                    str(UUID(transaction.get("id"))) or
                    receipt.get("posted_on") != transaction.get("posted_on") or
                    receipt.get("currency") != transaction.get("currency")):
                return False
            expected, actual = [], []
            try:
                for split in receipt["splits"]:
                    expected.append((split["account_id"], Fraction(Decimal(split["value"])),
                                     split["memo"]))
                for split in transaction["splits"]:
                    value = split["value"]
                    actual.append((split["account_id"], Fraction(value["num"], value["denom"]),
                                   split.get("memo", "")))
            except (KeyError, TypeError, ValueError, InvalidOperation, ZeroDivisionError):
                return False
            return Counter(expected) == Counter(actual)

        rows, missing, used_sources, transaction_documents = [], [], set(), {}
        tax_activities_by_source = {activity.source_id: activity
                                    for activity in sales_tax_book.activities}
        for source_id, (document, line) in source_lines.items():
            tax_activity = tax_activities_by_source.get(source_id)
            if tax_activity is None:
                missing.append((source_id, "taxed AR/AP line has no sales-tax activity record"))
                continue
            sign = Decimal("-1") if document.kind == "credit" else Decimal("1")
            if (Decimal(tax_activity.taxable_amount) != sign * Decimal(line["subtotal"]) or
                    Decimal(tax_activity.tax) != sign * Decimal(line["tax"])):
                missing.append((tax_activity.activity_id,
                                "saved sales-tax activity differs from its AR/AP line"))
        for activity in package_content.get("activities", ()):
            source_id = activity.get("source_id")
            link = source_lines.get(source_id)
            reason = None
            transaction_id = None
            if link is None:
                reason = "activity source does not match a taxed AR/AP line"
            else:
                document, line = link
                sign = Decimal("-1") if document.kind == "credit" else Decimal("1")
                expected_taxable = sign * Decimal(line["subtotal"])
                expected_tax = sign * Decimal(line["tax"])
                if (Decimal(activity["taxable_amount"]) != expected_taxable or
                        Decimal(activity["tax"]) != expected_tax or source_id in used_sources):
                    reason = "activity amounts or source uniqueness differ from the AR/AP line"
                receipt = receipts.get(document.document_id)
                if reason is None and not isinstance(receipt, Mapping):
                    reason = "taxed AR/AP document has no native ledger receipt"
                if reason is None:
                    transaction_id = receipt.get("native_transaction_id")
                    try:
                        canonical_transaction_id = str(UUID(transaction_id))
                    except (TypeError, ValueError, AttributeError):
                        canonical_transaction_id = None
                    matches = transactions_by_id.get(canonical_transaction_id, ())
                    if (canonical_transaction_id is None or len(matches) != 1 or
                            canonical_transaction_id in transaction_documents and
                            transaction_documents[canonical_transaction_id] != document.document_id or
                            not receipt_matches(receipt, matches[0])):
                        reason = "native transaction does not match the document posting receipt"
                    else:
                        tax_splits = [split for split in receipt["splits"]
                                      if "sales-tax liability" in split.get("memo", "")]
                        posted_tax = sum((Decimal(split["value"]) for split in tax_splits), Decimal("0"))
                        if posted_tax != -Decimal(document.tax_amount) * sign:
                            reason = "native sales-tax liability split differs from the taxed document"
                if reason is None:
                    used_sources.add(source_id)
                    transaction_documents[canonical_transaction_id] = document.document_id
            matched = reason is None
            if not matched:
                missing.append((activity.get("activity_id"), reason))
            rows.append(MappingProxyType({
                "activity_id": activity.get("activity_id"), "source_id": source_id,
                "document_id": link[0].document_id if link else None,
                "transaction_id": str(UUID(transaction_id)) if matched else None,
                "location_id": activity.get("location_id"),
                "taxable_amount": activity.get("taxable_amount"), "tax": activity.get("tax"),
                "matched": matched,
            }))
        return MappingProxyType({
            "company_id": company_id, "company_generation": snapshot.generation,
            "jurisdiction": package["jurisdiction"], "period": package["period"],
            "package_sha256": package["sha256"], "activities": tuple(rows),
            "missing_or_mismatched": tuple(missing),
            "native_transaction_ids": tuple(sorted(transaction_documents)),
            "reconciled": bool(rows) and not missing,
        })

    def post_payroll_run(self, path, payroll_book, run_id, *, posted_on,
                         cash_account_id, earnings_account_ids,
                         deduction_account_ids, employer_expense_account_ids,
                         employer_liability_account_ids, expected_generation, actor,
                         approved=False, encryption_password=None, permissions=None):
        """Post an approved payroll run with explicit, company-scoped accounts."""
        from .payroll import PayrollError, PayrollRunBook
        if not isinstance(payroll_book, PayrollRunBook) or not payroll_book.is_durable:
            raise ValueError("Payroll posting requires a durable payroll run book.")
        _post_authority(approved, actor, expected_generation)
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if payroll_book.book_id != company_id:
            raise ValueError("Payroll run book belongs to a different company.")
        if permissions is None:
            raise PermissionError("Payroll posting requires company-scoped role permissions.")
        permissions.authorize("post_journal", company_id=company_id)
        if permissions.user_id != actor.strip():
            raise PermissionError("Payroll posting actor must match the authenticated user.")
        run = payroll_book.get(run_id)
        if run.status != "approved":
            raise ValueError("Only approved payroll runs can be posted.")
        if run.pay_date is None or posted_on != run.pay_date.isoformat():
            raise ValueError("Payroll journal date must match the saved run pay date.")
        if snapshot.metadata["currency"] != "USD":
            raise ValueError("Payroll posting currently requires a USD company.")
        if (not run.earnings or
                sum((Decimal(value) for value in run.earnings.values()), Decimal("0")) != Decimal(run.gross) or
                sum((Decimal(value) for value in run.deductions.values()), Decimal("0")) !=
                Decimal(run.gross) - Decimal(run.net)):
            raise ValueError("Payroll run needs complete earning and deduction breakdowns.")
        maps = {
            "earning": (earnings_account_ids, set(run.earnings)),
            "deduction": (deduction_account_ids, set(run.deductions)),
            "employer expense": (employer_expense_account_ids, set(run.employer_liabilities)),
            "employer liability": (employer_liability_account_ids, set(run.employer_liabilities)),
        }
        normalized_maps = {}
        for label, (account_map, expected) in maps.items():
            if not isinstance(account_map, Mapping):
                raise ValueError("Payroll account mappings must be explicit mappings.")
            normalized = {}
            for key, value in account_map.items():
                if (not isinstance(key, str) or not key.strip() or
                        not isinstance(value, str) or not value.strip() or key.strip() in normalized):
                    raise ValueError(f"Payroll {label} account mappings are invalid.")
                normalized[key.strip()] = value.strip()
            if set(normalized) != expected:
                raise ValueError(f"Payroll {label} mappings must exactly cover saved run lines.")
            normalized_maps[label] = normalized
        if not isinstance(cash_account_id, str) or not cash_account_id.strip():
            raise ValueError("Payroll cash account is required.")
        cash_account_id = cash_account_id.strip()
        account_types = {account.account_id: account.account_type
                         for account in native.book.accounts}
        if account_types.get(cash_account_id) not in {"BANK", "CASH"}:
            raise ValueError("Payroll cash account must be a native bank or cash account.")
        for key, account_id in normalized_maps["earning"].items():
            if account_types.get(account_id) != "EXPENSE":
                raise ValueError(f"Payroll earnings account for {key} must be an expense account.")
        for key, account_id in normalized_maps["deduction"].items():
            if account_types.get(account_id) not in {"LIABILITY", "CREDIT"}:
                raise ValueError(f"Payroll deduction account for {key} must be a liability account.")
        for key, account_id in normalized_maps["employer expense"].items():
            if account_types.get(account_id) != "EXPENSE":
                raise ValueError(f"Employer payroll cost account for {key} must be an expense account.")
        for key, account_id in normalized_maps["employer liability"].items():
            if account_types.get(account_id) not in {"LIABILITY", "CREDIT"}:
                raise ValueError(f"Employer liability account for {key} must be a liability account.")
        memo = f"Payroll run {run.run_id}"
        splits = [SplitInput(normalized_maps["earning"][key], amount,
                             f"{memo} earnings: {key}")
                  for key, amount in sorted(run.earnings.items())]
        splits.extend(SplitInput(normalized_maps["deduction"][key], "-" + amount,
                                 f"{memo} deduction: {key}")
                      for key, amount in sorted(run.deductions.items()))
        for key, amount in sorted(run.employer_liabilities.items()):
            splits.append(SplitInput(normalized_maps["employer expense"][key], amount,
                                     f"{memo} employer cost: {key}"))
            splits.append(SplitInput(normalized_maps["employer liability"][key], "-" + amount,
                                     f"{memo} employer liability: {key}"))
        splits.append(SplitInput(cash_account_id, "-" + run.net, f"{memo} net pay"))
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera:payroll:{company_id}:{run.run_id}"))
        command = PostingCommand(command_id, company_id, posted_on, "USD",
                                 f"Payroll run {run.run_id}", tuple(splits))
        validated = self.validate(path, command, encryption_password=encryption_password,
                                  permissions=permissions)
        receipt = self.post(path, command, expected_generation=expected_generation,
                            actor=actor, approved=approved,
                            encryption_password=encryption_password, permissions=permissions)
        try:
            payroll_book.record_payment(
                run.run_id, run.net, f"payroll-payment:{company_id}:{run.run_id}")
            employee_withholding_records = tuple({
                "run_id": run.run_id, "kind": f"employee withholding: {key}",
                "amount": amount,
                "source_id": f"payroll-withholding:{company_id}:{run.run_id}:{key}"}
                for key, amount in sorted(run.deductions.items()) if Decimal(amount) > 0)
            employer_liability_records = tuple({
                "run_id": run.run_id, "kind": key, "amount": amount,
                "source_id": f"payroll-liability:{company_id}:{run.run_id}:{key}"}
                for key, amount in sorted(run.employer_liabilities.items()))
            liability_records = employee_withholding_records + employer_liability_records
            if liability_records:
                payroll_book.record_liability_batch(liability_records)
            payroll_book.record_ledger_receipt(
                run.run_id, validated.as_dict(), {
                    "command_id": receipt.command_id,
                    "generation": receipt.generation,
                    "payload_hash": receipt.payload_hash,
                    "native_transaction_id": receipt.native_transaction_id,
                    "request_hash": validated.request_hash,
                })
        except PayrollError as error:
            raise PayrollPostingRecoveryRequired(receipt) from error
        return receipt

    def reverse_payroll_run(self, path, payroll_book, run_id, *, posted_on,
                            expected_generation, actor, approved=False,
                            reconciliation_books=(), encryption_password=None,
                            permissions=None):
        """Reverse a posted payroll journal and retain its exact native receipt."""
        from .payroll import PayrollError, PayrollRunBook
        if not isinstance(payroll_book, PayrollRunBook) or not payroll_book.is_durable:
            raise ValueError("Payroll reversal requires a durable payroll run book.")
        _post_authority(approved, actor, expected_generation)
        if not isinstance(reconciliation_books, (tuple, list)):
            raise ValueError("Reconciliation books must be supplied as a list or tuple.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if payroll_book.book_id != company_id:
            raise ValueError("Payroll run book belongs to a different company.")
        if permissions is None:
            raise PermissionError("Payroll reversal requires company-scoped role permissions.")
        permissions.authorize("post_journal", company_id=company_id)
        if permissions.user_id != actor.strip():
            raise PermissionError("Payroll reversal actor must match the authenticated user.")
        run = payroll_book.get(run_id)
        if run.status != "approved":
            raise ValueError("Only approved payroll runs can be reversed.")
        original = next((item for item in payroll_book.ledger_receipts
                         if item.get("run_id") == run.run_id), None)
        if original is None:
            raise ValueError("A native ledger receipt is required before reversing payroll.")
        existing_payment_reversal = next((item for item in payroll_book.payment_reversals
                                          if item.get("run_id") == run.run_id), None)
        if (existing_payment_reversal is not None and
                existing_payment_reversal.get("ledger_receipt") is None):
            raise PayrollError("Payroll payment reversal lacks a matching native ledger receipt.")
        prior_reversal = existing_payment_reversal
        if prior_reversal is not None:
            ledger_receipt = prior_reversal["ledger_receipt"]
            reversal_command = ledger_receipt["command"]
            if reversal_command["posted_on"] != posted_on:
                raise ValueError("A payroll reversal already exists on a different date.")
            receipt_values = ledger_receipt["native_receipt"]
            receipt = self._store(path, encryption_password).get_receipt(
                receipt_values["command_id"], receipt_values["request_hash"])
            if receipt is None or receipt.native_transaction_id != receipt_values["native_transaction_id"]:
                raise PayrollError("Saved payroll reversal does not match the company ledger receipt.")
            impacts = ()
        else:
            original_transaction_id = original["native_receipt"]["native_transaction_id"]
            stable_reversal_id = str(uuid5(
                NAMESPACE_URL, f"aera:payroll-reversal:{company_id}:{run.run_id}"))
            transactions = native.details.get("transactions")
            if not isinstance(transactions, (tuple, list)):
                raise ValueError("Native read-back has no transaction history.")
            matches = [item for item in transactions
                       if isinstance(item, dict) and item.get("id") == original_transaction_id]
            if len(matches) != 1:
                raise ValueError("Original payroll transaction was not found uniquely in the ledger.")
            command = reversal_command_from_transaction(
                matches[0], company_id=company_id, command_id=stable_reversal_id,
                posted_on=posted_on)
            validated = validate_posting(command, native.book)
            saved_receipt = self._store(path, encryption_password).get_receipt(
                stable_reversal_id, validated.request_hash, permissions=permissions,
                company_id=company_id)
            impacts = []
            for reconciliation_book in reconciliation_books:
                impact_reader = getattr(reconciliation_book, "transaction_change_impact", None)
                if not callable(impact_reader):
                    raise ValueError("A reconciliation book cannot report transaction impact.")
                impacts.extend(impact_reader(original_transaction_id))
            if saved_receipt is not None:
                receipt = saved_receipt
            else:
                receipt = self.post(path, command, expected_generation=expected_generation,
                                    actor=actor, approved=approved,
                                    encryption_password=encryption_password,
                                    permissions=permissions)
            ledger_receipt = {"command": validated.as_dict(), "native_receipt": {
                "command_id": receipt.command_id, "generation": receipt.generation,
                "payload_hash": receipt.payload_hash,
                "native_transaction_id": receipt.native_transaction_id,
                "request_hash": validated.request_hash}}
        try:
            reversal_id = ledger_receipt["native_receipt"]["command_id"]
            payroll_book.reverse_payment(
                run.run_id, reversal_id,
                f"payroll-payment-reversal:{company_id}:{run.run_id}",
                ledger_receipt=ledger_receipt)
            for liability in payroll_book.liabilities:
                if liability.run_id != run.run_id:
                    continue
                liability_reversal_id = str(uuid5(
                    NAMESPACE_URL,
                    f"aera:payroll-liability-reversal:{company_id}:{run.run_id}:{liability.kind}"))
                payroll_book.reverse_liability(
                    run.run_id, liability.kind, liability_reversal_id,
                    f"payroll-liability-reversal:{company_id}:{run.run_id}:{liability.kind}")
        except PayrollError as error:
            raise PayrollPostingRecoveryRequired(receipt) from error
        return MappingProxyType({"receipt": receipt,
                                 "reconciliation_impacts": tuple(impacts),
                                 "requires_reconciliation_review": bool(impacts)})

    def reconcile_payroll_ledger(self, path, payroll_book, period_start, period_end, *,
                                 encryption_password=None, permissions=None):
        """Reconcile durable payroll run receipts to native transaction read-back."""
        from .payroll import PayrollRunBook
        if not isinstance(payroll_book, PayrollRunBook) or not payroll_book.is_durable:
            raise ValueError("Payroll ledger reconciliation requires a durable payroll run book.")
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise ValueError("Payroll reconciliation requires a valid inclusive date range.")
        snapshot, native = self.inspect(path, encryption_password=encryption_password,
                                        permissions=permissions)
        company_id = snapshot.metadata["company_id"]
        if payroll_book.book_id != company_id:
            raise ValueError("Payroll run book belongs to a different company.")
        native_transactions = native.details.get("transactions")
        if not isinstance(native_transactions, (tuple, list)):
            raise ValueError("Native read-back has no transaction history.")
        by_id = {}
        for transaction in native_transactions:
            if not isinstance(transaction, dict) or not isinstance(transaction.get("id"), str):
                raise ValueError("Native transaction history contains an invalid record.")
            try:
                transaction_id = str(UUID(transaction["id"]))
            except (TypeError, ValueError, AttributeError) as error:
                raise ValueError("Native transaction history contains an invalid identity.") from error
            by_id.setdefault(transaction_id, []).append(transaction)
        original_receipts = {item["run_id"]: item for item in payroll_book.ledger_receipts}
        payment_reversals = {item["run_id"]: item for item in payroll_book.payment_reversals}
        superseded = {run.corrects_run_id for run in payroll_book.runs
                      if run.corrects_run_id is not None}
        candidates = [run for run in payroll_book.runs
                      if run.status == "approved" and run.pay_date is not None and
                      period_start <= run.pay_date <= period_end]
        rows, missing, sources = [], [], set()

        def verify_entry(entry, kind):
            if not isinstance(entry, Mapping):
                return None
            if kind == "payroll":
                command = entry.get("command")
                receipt = entry.get("native_receipt")
            else:
                ledger_entry = entry.get("ledger_receipt")
                if not isinstance(ledger_entry, Mapping):
                    return None
                command = ledger_entry.get("command")
                receipt = ledger_entry.get("native_receipt")
            if not isinstance(command, Mapping) or not isinstance(receipt, Mapping):
                return None
            try:
                transaction_id = str(UUID(receipt["native_transaction_id"]))
                command_id = command["command_id"]
                request_hash = hashlib.sha256(json.dumps(
                    dict(command), ensure_ascii=False, sort_keys=True,
                    separators=(",", ":")).encode("utf-8")).hexdigest()
            except (KeyError, TypeError, ValueError, AttributeError):
                return None
            if (receipt.get("command_id") != command_id or
                    receipt.get("request_hash") != request_hash or
                    command.get("company_id") != company_id):
                return None
            matches = by_id.get(transaction_id, ())
            if len(matches) != 1 or not _native_transaction_matches_command(matches[0], command):
                return None
            return transaction_id

        for run in candidates:
            original_entry = original_receipts.get(run.run_id)
            transaction_id = verify_entry(original_entry, "payroll")
            matched = transaction_id is not None
            if not matched:
                missing.append((run.run_id, "payroll transaction missing or does not match its receipt"))
            else:
                sources.add(transaction_id)
            rows.append(MappingProxyType({"run_id": run.run_id, "kind": "payroll",
                                          "transaction_id": transaction_id,
                                          "matched": matched,
                                          "selected_for_period": run.run_id not in superseded}))
            reversal = payment_reversals.get(run.run_id)
            if reversal is not None:
                reversal_transaction_id = verify_entry(reversal, "reversal")
                reversal_matched = reversal_transaction_id is not None
                if not reversal_matched:
                    missing.append((run.run_id, "payroll reversal missing or does not match its receipt"))
                else:
                    sources.add(reversal_transaction_id)
                rows.append(MappingProxyType({"run_id": run.run_id, "kind": "reversal",
                                              "transaction_id": reversal_transaction_id,
                                              "matched": reversal_matched,
                                              "selected_for_period": False}))
        summary = payroll_book.statutory_summary(period_start, period_end)
        reconciled = (bool(candidates) and not missing and summary["source_coverage_complete"]
                      and summary["breakdown_complete"] and summary["liabilities_reconciled"]
                      and summary.get("employee_withholdings_reconciled", False))
        return MappingProxyType({
            "company_id": company_id, "company_generation": snapshot.generation,
            "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
            "run_summary": summary, "transactions": tuple(rows),
            "missing_or_mismatched": tuple(missing),
            "source_transaction_ids": tuple(sorted(sources)),
            "reconciled": reconciled,
        })

    def prepare_payroll_withholding_report(self, path, payroll_book, period_start, period_end,
                                           tax_rules, *, jurisdictions,
                                           encryption_password=None, permissions=None,
                                           report_book=None):
        from .payroll import prepare_withholding_period_report
        reconciliation = self.reconcile_payroll_ledger(
            path, payroll_book, period_start, period_end,
            encryption_password=encryption_password, permissions=permissions)
        if not reconciliation["reconciled"]:
            raise ValueError("Payroll withholding report requires a reconciled native ledger period.")
        report = prepare_withholding_period_report(
            reconciliation["run_summary"], tax_rules, jurisdictions=jurisdictions)
        payload = {
            "company_id": reconciliation["company_id"],
            "company_generation": reconciliation["company_generation"],
            "period_start": reconciliation["period_start"],
            "period_end": reconciliation["period_end"],
            "native_transaction_ids": reconciliation["source_transaction_ids"],
            "payroll_source_ids": reconciliation["run_summary"]["source_ids"],
            "reconciled": True, "report": report,
        }
        payload["reconciliation_sha256"] = hashlib.sha256(json.dumps(
            {key: value for key, value in payload.items() if key != "report"} |
            {"report_sha256": report["sha256"]}, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        if report_book is not None:
            from .payroll import PayrollReportBook
            if not isinstance(report_book, PayrollReportBook):
                raise ValueError("Payroll report snapshots require a PayrollReportBook.")
            snapshot = report_book.record_reconciled("withholding", payload)
            payload["report_snapshot_id"] = snapshot["snapshot_id"]
            payload["report_snapshot_sha256"] = snapshot["snapshot_sha256"]
        return MappingProxyType(payload)

    def prepare_payroll_unemployment_report(self, path, payroll_book, period_start, period_end,
                                            tax_rules, *, jurisdictions,
                                            encryption_password=None, permissions=None,
                                            report_book=None):
        from .payroll import prepare_unemployment_period_report
        reconciliation = self.reconcile_payroll_ledger(
            path, payroll_book, period_start, period_end,
            encryption_password=encryption_password, permissions=permissions)
        if not reconciliation["reconciled"]:
            raise ValueError("Payroll unemployment report requires a reconciled native ledger period.")
        report = prepare_unemployment_period_report(
            reconciliation["run_summary"], tax_rules, jurisdictions=jurisdictions)
        payload = {
            "company_id": reconciliation["company_id"],
            "company_generation": reconciliation["company_generation"],
            "period_start": reconciliation["period_start"],
            "period_end": reconciliation["period_end"],
            "native_transaction_ids": reconciliation["source_transaction_ids"],
            "payroll_source_ids": reconciliation["run_summary"]["source_ids"],
            "reconciled": True, "report": report,
        }
        payload["reconciliation_sha256"] = hashlib.sha256(json.dumps(
            {key: value for key, value in payload.items() if key != "report"} |
            {"report_sha256": report["sha256"]}, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        if report_book is not None:
            from .payroll import PayrollReportBook
            if not isinstance(report_book, PayrollReportBook):
                raise ValueError("Payroll report snapshots require a PayrollReportBook.")
            snapshot = report_book.record_reconciled("unemployment", payload)
            payload["report_snapshot_id"] = snapshot["snapshot_id"]
            payload["report_snapshot_sha256"] = snapshot["snapshot_sha256"]
        return MappingProxyType(payload)

    def post(self, path, command, *, expected_generation, actor, approved=False,
             draft_id=None, draft_revision=None, encryption_password=None, permissions=None):
        _post_authority(approved, actor, expected_generation)
        store = self._store(path, encryption_password)
        snapshot = store.read()
        if permissions is not None:
            permissions.authorize("post_journal", company_id=snapshot.metadata["company_id"])
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        # Canonicalize and validate the request without a lock first. A receipt
        # remains retryable after generation advances or its period is closed.
        validated = validate_posting(command, native.book)
        existing = store.get_receipt(validated.command_id, validated.request_hash)
        if existing is not None:
            return existing
        if snapshot.generation != expected_generation:
            raise RevisionConflict("Company changed; reload and validate again.")
        validated = validate_posting(command, native.book, snapshot.closed_through)
        if (draft_id is None) != (draft_revision is None):
            raise ValueError("Draft ID and revision must be provided together.")
        if draft_id is not None:
            if type(draft_revision) is not int or draft_revision < 1:
                raise ValueError("Draft revision must be a positive integer.")
            draft = store.get_draft(draft_id)
            if draft is None or draft["revision"] != draft_revision:
                raise RevisionConflict("Draft changed; reload before posting.")
            # A caller cannot consume an unrelated draft with this posting.
            from_draft = validate_posting(command_from_dict(draft["payload"]), native.book)
            if from_draft.request_hash != validated.request_hash:
                raise RevisionConflict("Approved posting does not match this draft revision.")
        result = self.engine.post(snapshot.native_payload, snapshot.metadata, validated)
        if result.transaction_id is None or not UUID(result.transaction_id).int:
            raise ValueError("Native worker did not return a transaction identity.")
        if result.book.company_id != snapshot.metadata["company_id"]:
            raise ValueError("Native worker returned a different company.")
        return store.publish(expected_generation=expected_generation,
                             command_id=validated.command_id, request_hash=validated.request_hash,
                             native_payload=result.native_payload,
                             native_transaction_id=result.transaction_id, actor=actor.strip(),
                             posted_on=validated.posted_on,
                             draft_id=draft_id, draft_revision=draft_revision,
                             permissions=permissions, company_id=snapshot.metadata["company_id"])

def list_companies(directory, *, encryption_password=None):
    folder = Path(directory)
    if not folder.is_dir():
        raise FileNotFoundError(folder)
    companies = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
        if path.is_file() and path.suffix.lower() == ".aera":
            try:
                snapshot = CompanyStore(company_path(path), encryption_password).read()
                companies.append({"path": str(path.absolute()), "metadata": snapshot.metadata,
                                  "generation": snapshot.generation,
                                  "closed_through": snapshot.closed_through.isoformat()
                                  if snapshot.closed_through else None})
            except (OSError, ValueError, sqlite3.Error) as error:
                companies.append({"path": str(path.absolute()), "error": str(error)})
    return companies
