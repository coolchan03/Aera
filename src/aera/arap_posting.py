"""Native posting for invoices, bills, customer payments and vendor bill payments.

Accounting rule (v1, simplest correct path). Every document becomes an ordinary GnuCash journal:
  invoice        Dr Accounts Receivable  / Cr Income
  customer pay   Dr Bank                 / Cr Accounts Receivable
  bill           Dr Expense              / Cr Accounts Payable
  bill payment   Dr Accounts Payable     / Cr Bank
Customer and vendor identity stays in Aera's party records; the GnuCash side uses accounts only.
The account used for each role is the first non-placeholder account of the required type in the native
chart. Missing accounts are refused with their type named; nothing is created silently.

A payment posts only after its invoice or bill has its own native transaction, so a receivable or
payable is never driven negative by a payment that has no document behind it.

Every posting goes through CompanyService.post. Command IDs are derived from the company and the
document (or payment), so a retry returns the existing receipt and never posts twice. The saved link
(group "arap_ledger") is written after the native publish; a crash between the two is repaired by the
next retry, which returns the same receipt and then writes the link.
"""
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import uuid

from aera import security
from aera.engine import NativeRuntimeUnavailable
from aera.models import PostingCommand, SplitInput
from aera.postings import read_postings, record_posting
from aera.company_records import update_group
from aera.company_records import load_state
from aera.storage import CompanyStore

LINK_GROUP = "arap_links"
DEPOSIT_PREFIX = "DEP-"  # deposit ids from party_book; their applications post with the deposit
PENDING = "pending native"
POSTED = "posted native"
_NAMESPACE = uuid.UUID("3b8e2c4d-9f1a-4c6e-8d2b-7a5f0e9c1d24")

# role -> (native account type, human label used in refusals)
ROLES = {
    "receivable": ("RECEIVABLE", "accounts receivable"),
    "payable": ("PAYABLE", "accounts payable"),
    "income": ("INCOME", "income"),
    "expense": ("EXPENSE", "expense"),
    "bank": ("BANK", "bank"),
}


class ArapPostingError(ValueError):
    """A refusal with a message the UI shows verbatim. Nothing was posted."""


@dataclass(frozen=True)
class Link:
    key: str
    kind: str
    doc_id: str
    payment_id: str
    command_id: str
    native_transaction_id: str
    posted_on: str
    # Set (recorded, never deleted) when an owner override changed the posting this link points to:
    # the command ID of that change. A broken link no longer blocks later changes.
    broken_by: str = ""


def choose_accounts(native_accounts):
    """role -> account_id from the native book. Raises ArapPostingError naming the first missing type."""
    return choose_roles(native_accounts, ROLES)


def deposit_roles(*, fee):
    """Deposits need a bank and a receivable; an expense account only when a merchant fee is posted."""
    roles = {"receivable": ROLES["receivable"], "bank": ROLES["bank"]}
    if fee:
        roles["expense"] = ROLES["expense"]
    return roles


ACCOUNTS_GROUP = "document_accounts"  # the accounts a person chose, role -> account id
ACCOUNT_CHOICES = (("receivable", "Accounts receivable"), ("payable", "Accounts payable"),
                   ("income", "Sales income"), ("expense", "Bill expense"), ("bank", "Bank account"),
                   ("fee", "Card and merchant fees"))
_FEE_HINTS = ("merchant", "card fee", "bank charge", "bank fee", "fee", "office")


def account_type_for(role):
    return ROLES["expense" if role == "fee" else role][0]


def choose_roles(native_accounts, roles, details=None, chosen_by_person=None, fee=False):
    """role -> account_id for the given roles. A person's saved choice wins; otherwise the account with the lowest
    code, never a payroll one (for a merchant fee, one that sounds like fees). details: id -> {"name", "code"}.
    Raises ArapPostingError naming the first missing type."""
    chosen = {}
    for role, (account_type, label) in roles.items():
        wanted = "fee" if fee and role == "expense" else role

        def order(a, wanted=wanted):
            info = (details or {}).get(a.account_id, {})
            name = info.get("name", "").lower()
            hint = next((i for i, h in enumerate(_FEE_HINTS) if h in name), len(_FEE_HINTS)) if wanted == "fee" else 0
            return (a.account_id != (chosen_by_person or {}).get(wanted), "payroll" in name, hint,
                    info.get("code") or "~", name, a.account_id)

        matches = sorted((a for a in native_accounts
                          if a.account_type == account_type and not a.placeholder), key=order)
        if not matches:
            raise ArapPostingError(
                f"The chart has no non-placeholder {account_type} account for {label}. "
                f"Add one under Accounts, then post again. Nothing was posted.")
        chosen[role] = matches[0].account_id
    return chosen


def _cents(text, label, *, allow_zero):
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise ArapPostingError(f"{label} is not a valid decimal number. Nothing was posted.") from None
    if not value.is_finite() or value < 0 or (value == 0 and not allow_zero):
        raise ArapPostingError(f"{label} must be {'zero or ' if allow_zero else ''}a positive number. "
                               "Nothing was posted.")
    if value.as_tuple().exponent < -2:
        raise ArapPostingError(f"{label} has more than two decimal places. Nothing was posted.")
    return value.quantize(Decimal("0.01"))


def _money(text):
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise ArapPostingError("Amount is not a valid decimal number. Nothing was posted.") from None
    if not value.is_finite() or value <= 0:
        raise ArapPostingError("Amount must be a positive number. Nothing was posted.")
    if value.as_tuple().exponent < -2:
        raise ArapPostingError("Amount has more than two decimal places. Nothing was posted.")
    return f"{value:.2f}"


def command_id_for(company_id, key):
    return str(uuid.uuid5(_NAMESPACE, f"{company_id}:{key}"))


def _fmt(value):
    """Plain exact decimal text with two places (never '-0.00')."""
    value = Decimal(value)
    if value == 0:
        return "0.00"
    return ("-" if value < 0 else "") + f"{abs(value):.2f}"


def _journal(command_id, company_id, posted_on, description, debit_account, credit_account, amount):
    value = _money(amount)
    negative = "-" + value
    return PostingCommand(command_id, company_id, posted_on, "USD", description,
                          (SplitInput(debit_account, value), SplitInput(credit_account, negative)),
                          kind="document")


def _itemized_document_command(doc, accounts, company_id, plan=None):
    """Multi-line invoice or bill: one split per account used, plus AR/AP and tax.

    plan comes from inventory_posting.prepare_document when lines name inventory items. Its extra
    splits (COGS and inventory for a sale) are added to the same command; item-linked bill lines debit
    the inventory asset account instead of their expense account.
    """
    from aera import inventory_posting, itemized_documents
    receivable = doc["kind"] == "AR"
    if not receivable and doc["kind"] != "AP":
        raise ArapPostingError("Unknown document kind. Nothing was posted.")
    if inventory_posting.linked_lines(doc) and plan is None:
        raise ArapPostingError("This document names inventory items. Post it through post_document so "
                               "inventory and cost of goods sold are posted together. Nothing was posted.")
    control_role = "receivable" if receivable else "payable"
    try:
        lines = itemized_documents.posting_lines(doc, accounts[control_role],
                                                 inventory_account=(plan or {}).get("inventory_account", ""))
    except ValueError as error:
        message = str(error).rstrip(".")
        if "Nothing was posted" not in message:
            message += ". Nothing was posted."
        raise ArapPostingError(message) from None
    if plan:
        for account, value, memo in plan.get("splits") or ():
            amount = Decimal(str(value))
            if amount != 0:
                lines.append((account, amount, memo))
        if sum((Decimal(value) for _a, value, _m in lines), Decimal("0")) != 0:
            raise ArapPostingError("The document and inventory splits do not balance. Nothing was posted.")
    splits = tuple(SplitInput(account, _fmt(value), memo) for account, value, memo in lines if value != 0)
    if len(splits) < 2:
        raise ArapPostingError("The invoice or bill has no nonzero posting lines. Nothing was posted.")
    description = f"Invoice {doc['id']}" if receivable else f"Bill {doc['id']}"
    return PostingCommand(command_id_for(company_id, doc["id"]), company_id, doc["posted_on"], "USD",
                          description, splits, kind="document")


def document_command(doc, accounts, company_id, plan=None):
    """Invoice (AR kind) or bill (AP kind): itemized lines when saved, otherwise a two-split journal."""
    key = doc["id"]
    details = doc.get("details") or {}
    if details.get("itemized"):
        return _itemized_document_command(doc, accounts, company_id, plan)
    if doc["kind"] == "AR":
        return _journal(command_id_for(company_id, key), company_id, doc["posted_on"],
                        f"Invoice {doc['id']}", accounts["receivable"], accounts["income"], doc["total"])
    if doc["kind"] == "AP":
        return _journal(command_id_for(company_id, key), company_id, doc["posted_on"],
                        f"Bill {doc['id']}", accounts["expense"], accounts["payable"], doc["total"])
    raise ArapPostingError("Unknown document kind. Nothing was posted.")


def payment_command(doc, payment_id, amount, on, accounts, company_id):
    """Customer payment (Dr Bank / Cr AR) or vendor bill payment (Dr AP / Cr Bank)."""
    key = f"{doc['id']}/{payment_id}"
    if not on:
        raise ArapPostingError("Payment has no date. Nothing was posted.")
    if doc["kind"] == "AR":
        return _journal(command_id_for(company_id, "payment:" + key), company_id, on,
                        f"Payment {payment_id} on invoice {doc['id']}",
                        accounts["bank"], accounts["receivable"], amount)
    if doc["kind"] == "AP":
        return _journal(command_id_for(company_id, "bill-payment:" + key), company_id, on,
                        f"Bill payment {payment_id} on bill {doc['id']}",
                        accounts["payable"], accounts["bank"], amount)
    raise ArapPostingError("Unknown document kind. Nothing was posted.")


def deposit_command(deposit, accounts, company_id):
    """Customer deposit as one balanced journal.

    deposit: dict with deposit_id, on, gross, fee, applied (sum over invoices) and unapplied (excess).
    Dr Bank (gross less fee, what the bank receives) / Dr Fee expense (fee) / Cr Accounts Receivable
    (gross). The merchant fee is an expense; invoices are cleared by the gross, so applied plus the
    unapplied excess equals the gross deposit.
    """
    gross = _cents(deposit["gross"], "Deposit", allow_zero=False)
    fee = _cents(deposit["fee"], "Merchant fee", allow_zero=True)
    applied = _cents(deposit["applied"], "Applied amount", allow_zero=True)
    unapplied = _cents(deposit["unapplied"], "Unapplied amount", allow_zero=True)
    if fee > gross:
        raise ArapPostingError("Merchant fee cannot exceed the gross deposit. Nothing was posted.")
    if applied + unapplied != gross:
        raise ArapPostingError("Applied and unapplied amounts do not add up to the gross deposit. "
                               "Nothing was posted.")
    if fee > 0 and "expense" not in accounts:
        raise ArapPostingError("The chart has no non-placeholder EXPENSE account for the merchant fee. "
                               "Add one under Accounts, then post again. Nothing was posted.")
    splits = []
    net = gross - fee
    if net > 0:
        splits.append(SplitInput(accounts["bank"], f"{net:.2f}"))
    if fee > 0:
        splits.append(SplitInput(accounts["expense"], f"{fee:.2f}"))
    splits.append(SplitInput(accounts["receivable"], f"-{gross:.2f}"))
    return PostingCommand(command_id_for(company_id, "deposit:" + deposit["deposit_id"]), company_id,
                          deposit["on"], "USD", f"Deposit {deposit['deposit_id']}", tuple(splits),
                          kind="document")


class DepositNeedsReview(ArapPostingError):
    """A saved deposit that must be reviewed by a person before it can post. Its saved state is unchanged."""


def read_corrections(store):
    from aera.company_records import load_state
    return list(load_state(store).get("deposit_corrections") or [])


def _legacy_net_ids(data):
    """Legacy net-basis deposit ids, read from a saved book dict (same rule as ReceivablesBook)."""
    from aera.ar_ap import GROSS_BASIS
    return {f["deposit_id"] for f in data["fees"]
            if "gross" in f and f.get("basis") != GROSS_BASIS and Decimal(f["fee"]) > 0}


def deposit_facts(store, deposit_id):
    """The saved deposit's amounts, and the invoices it was applied to. Refuses what cannot be posted."""
    from aera.company_records import load_state
    from aera.ar_ap import ReceivablesBook
    data = (load_state(store).get("receivables") or ReceivablesBook()).to_dict()
    fee_row = next((f for f in data["fees"] if f["deposit_id"] == deposit_id), None)
    if fee_row is None:
        raise ArapPostingError(f"No deposit {deposit_id!r} in this company. Nothing was posted.")
    replaced = next((r for r in read_corrections(store) if r["replaces_deposit_id"] == deposit_id), None)
    if replaced is not None:
        raise ArapPostingError(
            f"Deposit {deposit_id} is reversed and replaced by {replaced['replaced_by_deposit_id']}. "
            "Post that deposit instead. Nothing was posted.")
    if deposit_id in _legacy_net_ids(data):
        raise DepositNeedsReview(
            f"Deposit {deposit_id} was recorded before invoices were cleared by the gross amount: its "
            "invoices were reduced by the net amount after the merchant fee. Review it and decide how to "
            "correct it before posting. Nothing was posted.")
    if "gross" not in fee_row:
        raise ArapPostingError(
            f"Deposit {deposit_id} was recorded before gross amounts were saved, so it cannot be posted. "
            "Nothing was posted.")
    if not fee_row.get("on"):
        raise ArapPostingError(f"Deposit {deposit_id} has no date. Nothing was posted.")
    applied = Decimal("0")
    documents = []
    for doc in data["documents"]:
        for payment_id, amount, _on in doc["payments"]:
            if payment_id == deposit_id:
                if doc["kind"] != "AR":
                    raise ArapPostingError(f"Deposit {deposit_id} is applied to a bill. Nothing was posted.")
                applied += Decimal(amount)
                documents.append(doc["id"])
    links = read_links(store)
    for doc_id in documents:
        link = links.get(doc_id)
        if link is None or not link.native_transaction_id:
            raise ArapPostingError(
                f"Post invoice {doc_id} to the ledger before posting deposit {deposit_id}. Nothing was posted.")
    return {"deposit_id": deposit_id, "on": fee_row["on"], "gross": str(fee_row["gross"]),
            "fee": str(fee_row["fee"]), "applied": str(applied), "unapplied": str(fee_row["unapplied"]),
            "documents": documents}


def post_deposit(service, path, deposit_id, *, actor):
    """Post one customer deposit natively. Returns its Link. A saved link is returned without a native call."""
    store = CompanyStore(path)
    facts = deposit_facts(store, deposit_id)
    fee_positive = Decimal(facts["fee"]) > 0
    label = f"deposit {deposit_id}"
    return _post(service, path, key="deposit:" + deposit_id, kind="deposit", doc_id="",
                 payment_id=deposit_id, label=label, actor=actor,
                 roles=deposit_roles(fee=fee_positive),
                 make_command=lambda accounts, company: deposit_command(facts, accounts, company))


def post_party_credit(service, path, credit_id, *, actor, use_id="", bank="", cancel=False):
    """Post a credit on account, the cash paid out of it (use_id, bank), or its reversal (cancel)."""
    from aera.ar_ap import ReceivablesBook
    from aera.company_records import load_state
    store = CompanyStore(path)
    book = load_state(store).get("receivables") or ReceivablesBook()
    source = next((c for c in book.credit_sources() if c["id"] == credit_id), None)
    if source is None:
        raise ArapPostingError(f"No credit {credit_id!r} in this company. Nothing was posted.")
    use = next((u for u in book.credit_uses(credit_id) if u["id"] == use_id), None)
    role, receivable = ("receivable", True) if source["kind"] == "AR" else ("payable", False)
    key = f"credit:{credit_id}" + (f"/{use_id}" if use_id else "/cancelled" if cancel else "")
    original = read_links(store).get(f"deposit:{credit_id}" if source["deposit"] else f"credit:{credit_id}")
    if (use_id or cancel) and (original is None or not original.native_transaction_id):
        raise ArapPostingError(f"Post {credit_id} to the ledger first. Nothing was posted.")

    def make(accounts, company):
        owed = accounts[role]
        if original is not None and (use_id or cancel):  # the account the credit really sits in
            entry = next((p for p in read_postings(store) if p["command_id"] == original.command_id), None)
            side = [a for a, v in (entry["splits"] if entry else []) if (Decimal(v) < 0) == receivable]
            owed = side[0] if len(side) == 1 else owed
        other, amount, on = (bank, use["amount"], use["on"]) if use_id else (
            source["account"], source["amount"], source["cancelled_on"] if cancel else source["on"])
        # Giving the credit: customer Dr income, Cr receivable; vendor Dr payable, Cr expense. The rest reverse it.
        debit, credit = (other, owed) if receivable != bool(use_id or cancel) else (owed, other)
        text = (f"Credit {credit_id} paid out" if use_id else f"Cancel credit {credit_id}" if cancel
                else f"Credit {credit_id}" + (f": {source['memo']}" if source["memo"] else ""))
        return _journal(command_id_for(company, key), company, on, text, debit, credit, amount)

    return _post(service, path, key=key, kind="party credit", doc_id="", payment_id=credit_id,
                 label=f"credit {credit_id}", actor=actor, roles={role: ROLES[role]}, make_command=make)


DEPOSIT_TO_GROUP = "receipt_deposit_accounts"  # payment id -> account a sales receipt was paid into


def set_deposit_account(store, payment_id, account_id):
    update_group(store, DEPOSIT_TO_GROUP, dict, lambda rows: (dict(rows, **{payment_id: account_id}), None))


WRITE_OFF_GROUP = "write_off_accounts"  # credit id -> expense account a written-off amount is charged to


def set_write_off_account(store, credit_id, account_id):
    update_group(store, WRITE_OFF_GROUP, dict, lambda rows: (dict(rows, **{credit_id: account_id}), None))


def links_from_state(state):
    """key -> Link for every saved native posting of a document or payment."""
    return {row["key"]: Link(**row) for row in state.get(LINK_GROUP, [])}


def read_links(store):
    from aera.company_records import load_state
    return links_from_state(load_state(store))


def ledger_label(link):
    """Shown per record: the native transaction id once posted, otherwise 'pending native'."""
    if link is None or not link.native_transaction_id:
        return PENDING
    return f"{POSTED} {link.native_transaction_id}"


def _save_link(store, link):
    def append(rows):
        kept = [r for r in rows if r["key"] != link.key]
        return kept + [asdict(link)], None
    update_group(store, LINK_GROUP, list, append)


def _document(store, doc_id):
    from aera.ar_ap import ReceivablesBook
    from aera.company_records import load_state
    book = load_state(store).get("receivables") or ReceivablesBook()
    for doc in book.to_dict()["documents"]:
        if doc["id"] == doc_id:
            return doc
    raise ArapPostingError(f"No invoice or bill {doc_id!r} in this company. Nothing was posted.")


def _post(service, path, *, key, kind, doc_id, payment_id, label, make_command, actor, roles=None,
          extra_check=None, publish_extra=None):
    """One native publish for one record. A saved link is returned without a native call."""
    security.permit(path, "post")
    if service is None:
        raise ArapPostingError(
            f"The GnuCash engine is not configured, so {label} was not posted and stays {PENDING}.")
    store = CompanyStore(path)
    existing = read_links(store).get(key)
    if existing is not None and existing.native_transaction_id:
        return existing
    try:
        snapshot, native = service.inspect(path)
        if extra_check is not None:
            try:
                extra_check(native.book.accounts)
            except ValueError as error:
                message = str(error).rstrip(".")
                if "Nothing was posted" not in message:
                    message += ". Nothing was posted."
                raise ArapPostingError(message) from None
        state = load_state(CompanyStore(path))
        details = {a["account_id"]: a for a in (state.get("chart") or {}).get("accounts", [])}
        accounts = choose_roles(native.book.accounts, ROLES if roles is None else roles, details,
                                state.get(ACCOUNTS_GROUP), fee=kind == "deposit")
        if doc_id and key != doc_id:  # reverse or settle the accounts the invoice or bill really used
            accounts.update(_used_accounts(CompanyStore(path), doc_id, payment_id, kind))
        command = make_command(accounts, snapshot.metadata["company_id"])
        receipt = service.post(path, command, expected_generation=snapshot.generation,
                               actor=actor, approved=True)
    except ArapPostingError:
        raise
    except NativeRuntimeUnavailable:
        raise ArapPostingError(
            f"The GnuCash engine is unavailable, so {label} was not posted and stays {PENDING}.") from None
    if not receipt.native_transaction_id:
        raise ArapPostingError(f"Native post returned no transaction id; {label} is not marked posted.")
    # keep the app's own record, which reports and balances read
    record_posting(CompanyStore(path), command, receipt.native_transaction_id)
    if publish_extra is not None:
        # Inventory links are saved before the AR/AP link: a crash after the native post can then be
        # repaired by the retry (same command id, same receipt), never leaving an AR/AP link without them.
        publish_extra(command, receipt, accounts)
    link = Link(key, kind, doc_id, payment_id, command.command_id,
                receipt.native_transaction_id, command.posted_on)
    _save_link(CompanyStore(path), link)
    return link


def _used_accounts(store, doc_id, payment_id, kind):
    """Roles taken from the posted invoice or bill and, for a refund, from the posted payment."""
    links, postings = read_links(store), {p["command_id"]: p for p in read_postings(store)}
    document = _document(store, doc_id)
    receivable = document["kind"] == "AR"

    def sides(link):
        entry = postings.get(link.command_id) if link is not None else None
        splits = entry["splits"] if entry else []
        debit = [a for a, v in splits if Decimal(v) > 0]
        credit = [a for a, v in splits if Decimal(v) < 0]
        return (debit[0], credit[0]) if len(debit) == 1 and len(credit) == 1 else None

    found = {}
    link = links.get(doc_id)
    entry = postings.get(link.command_id) if link is not None else None
    if entry:
        totals = {}
        for account, raw in entry["splits"]:
            totals[account] = totals.get(account, Decimal("0")) + Decimal(str(raw))
        if receivable:
            debits = [a for a, v in totals.items() if v > 0]
            if len(debits) == 1:
                found["receivable"] = debits[0]
        else:
            credits = [a for a, v in totals.items() if v < 0]
            if len(credits) == 1:
                found["payable"] = credits[0]
    original = sides(link)
    if original:
        debit, credit = original
        if receivable:
            found.setdefault("receivable", debit)
            found.setdefault("income", credit)
        else:
            found.setdefault("expense", debit)
            found.setdefault("payable", credit)
    refunded = next((r[1] for r in document.get("refunds", []) if r[0] == payment_id), None)
    paid = sides(links.get(f"{doc_id}/{refunded}")) if refunded else None
    if paid:
        found["bank"] = paid[0] if receivable else paid[1]
    return found


def post_document(service, path, doc_id, *, actor):
    """Post an invoice (AR) or bill (AP) natively. Returns its Link."""
    store = CompanyStore(path)
    doc = _document(store, doc_id)
    label = f"{'invoice' if doc['kind'] == 'AR' else 'bill'} {doc_id}"
    extra_check = None
    publish_extra = None
    plan = {}
    if (doc.get("details") or {}).get("itemized"):
        def extra_check(native_accounts):
            from aera import inventory_posting, itemized_documents
            itemized_documents.validate_posting_accounts(doc, native_accounts)
            plan["value"] = inventory_posting.prepare_document(path, doc, native_accounts)

        def publish_extra(command, receipt, accounts):
            from aera import inventory_posting
            inventory_posting.publish_document_links(
                path, plan.get("value"), command_id=command.command_id,
                native_transaction_id=receipt.native_transaction_id)
    return _post(service, path, key=doc_id, kind=doc["kind"], doc_id=doc_id, payment_id="",
                 label=label, actor=actor, extra_check=extra_check, publish_extra=publish_extra,
                 make_command=lambda accounts, company: document_command(doc, accounts, company, plan.get("value")))


def _credit_reversal_splits(store, doc, accounts, amount, adjustment_id=None):
    """Reversal lines for a credit note on an itemized document, taken from its posted entry.

    The control account (AR or AP) moves by the credit amount; every other account the
    document used is reversed in proportion to what it still holds after earlier credit notes.
    That keeps repeated partial credits exact, so a fully credited document leaves zero in
    each income, expense and tax account it posted to.
    """
    from aera import itemized_documents
    links = read_links(store)
    link = links.get(doc["id"])
    postings = {p["command_id"]: p for p in read_postings(store)}
    entry = postings.get(link.command_id) if link else None
    if entry is None:
        return None
    value = _cents(amount, "Credit", allow_zero=False)
    totals = {}
    for account, raw in entry["splits"]:
        totals[account] = totals.get(account, Decimal("0.00")) + Decimal(str(raw))
    # Add earlier credit notes back to the original balances to get what is still un-reversed.
    company_id = ""
    try:
        company_id = CompanyStore(store.path).read().metadata.get("company_id", "")
    except Exception:
        company_id = ""
    remaining = dict(totals)
    if company_id:
        for credit_id, _credit_amount in doc.get("credits", []):
            if credit_id == adjustment_id:
                continue
            command_id = command_id_for(company_id, f"credit:{doc['id']}/{credit_id}")
            prior = postings.get(command_id)
            if prior is None:
                continue
            for account, raw in prior["splits"]:
                remaining[account] = remaining.get(account, Decimal("0.00")) + Decimal(str(raw))
    receivable = doc["kind"] == "AR"
    control = accounts.get("receivable" if receivable else "payable")
    if control not in remaining or (remaining[control] > 0) != receivable:
        candidates = [a for a, v in remaining.items() if (v > 0) == receivable]
        if len(candidates) != 1:
            return None
        control = candidates[0]
    others = [(a, v) for a, v in remaining.items() if a != control and v != 0]
    if not others:
        return None
    weights = [abs(v) for _a, v in others]
    if sum(weights, Decimal("0")) < value:
        return None
    shares = itemized_documents.largest_remainder(value, weights)
    splits = [(control, -value if receivable else value, f"Credit note {doc['id']}")]
    for (account, original_value), share in zip(others, shares):
        reversal = -share if original_value > 0 else share
        if reversal != 0:
            splits.append((account, reversal, f"Credit note {doc['id']}"))
    if sum((v for _a, v, _m in splits), Decimal("0.00")) != 0:
        return None
    return splits


def post_adjustment(service, path, doc_id, adjustment_id, kind, amount, on, *, actor, payment_id=""):
    """Post a credit note (reverses part of the invoice or bill) or a refund (reverses part of a payment)."""
    from aera.company_records import load_state
    store = CompanyStore(path)
    doc = _document(store, doc_id)
    bad_debt = (load_state(store).get(WRITE_OFF_GROUP) or {}).get(adjustment_id) if kind == "credit" else None
    if kind == "credit" and not bad_debt and (doc.get("details") or {}).get("itemized"):
        from aera import inventory_posting
        if inventory_posting.linked_lines(doc):
            raise ArapPostingError(
                f"{doc_id} includes inventory items and this credit note is refused, because it would leave stock "
                "and cost of goods sold unchanged. Use Return items for goods sent back; otherwise reverse with a "
                "manual journal entry and adjust stock separately. Nothing was posted.")

    def make(accounts, company):
        receivable = doc["kind"] == "AR"
        if bad_debt:
            debit, credit = (bad_debt, accounts["receivable"]) if receivable else (accounts["payable"], bad_debt)
            label = f"Write off {doc_id}" if receivable else f"Discount taken on {doc_id}"
            return _journal(command_id_for(company, f"credit:{doc_id}/{adjustment_id}"), company, on,
                            label, debit, credit, amount)
        if kind == "credit" and (doc.get("details") or {}).get("itemized"):
            splits = _credit_reversal_splits(store, doc, accounts, amount, adjustment_id)
            if splits:
                return PostingCommand(command_id_for(company, f"credit:{doc_id}/{adjustment_id}"), company, on,
                                      "USD", f"Credit {adjustment_id} on {doc_id}",
                                      tuple(SplitInput(a, _fmt(v), memo) for a, v, memo in splits),
                                      kind="document")
        if kind == "credit":
            debit, credit = (("income", "receivable") if receivable else ("payable", "expense"))
        else:
            debit, credit = (("receivable", "bank") if receivable else ("bank", "payable"))
        # A refund comes back out of wherever that payment went, not out of the default bank account.
        chosen = dict(accounts)
        if kind == "refund" and payment_id:
            from aera import backup_withholding
            went_to = (backup_withholding.account_for(store, payment_id)
                       or (load_state(store).get(DEPOSIT_TO_GROUP) or {}).get(payment_id))
            if went_to:
                chosen["bank"] = went_to
        return _journal(command_id_for(company, f"{kind}:{doc_id}/{adjustment_id}"), company, on,
                        f"{kind.title()} {adjustment_id} on {doc_id}", chosen[debit], chosen[credit], amount)

    return _post(service, path, key=f"{doc_id}/{adjustment_id}", kind=doc["kind"], doc_id=doc_id,
                 payment_id=adjustment_id, label=f"{kind} {adjustment_id}", make_command=make, actor=actor)


def post_payment(service, path, doc_id, payment_id, *, actor):
    """Post one payment against a document that is itself posted natively. Returns its Link."""
    if payment_id.startswith(DEPOSIT_PREFIX):
        raise ArapPostingError(
            f"{payment_id} is a customer deposit. Post the deposit to the ledger instead. Nothing was posted.")
    store = CompanyStore(path)
    doc = _document(store, doc_id)
    if doc["kind"] not in ("AR", "AP"):
        raise ArapPostingError("Unknown document kind. Nothing was posted.")
    document_link = read_links(store).get(doc_id)
    if document_link is None or not document_link.native_transaction_id:
        raise ArapPostingError(
            f"Post {doc_id} to the ledger before posting its payments. Nothing was posted.")
    match = [p for p in doc["payments"] if p[0] == payment_id]
    if len(match) != 1:
        raise ArapPostingError(f"No payment {payment_id!r} on {doc_id}. Nothing was posted.")
    _, amount, on = match[0]
    label = f"payment {payment_id} on {doc_id}"
    from aera import backup_withholding
    from aera.company_records import load_state
    withheld_to = (backup_withholding.account_for(store, payment_id)
                   or (load_state(store).get(DEPOSIT_TO_GROUP) or {}).get(payment_id))
    return _post(service, path, key=f"{doc_id}/{payment_id}", kind="payment", doc_id=doc_id,
                 payment_id=payment_id, label=label, actor=actor,
                 make_command=lambda accounts, company: payment_command(
                     doc, payment_id, amount, on,
                     dict(accounts, bank=withheld_to) if withheld_to else accounts, company))
