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

from aera.engine import NativeRuntimeUnavailable
from aera.models import PostingCommand, SplitInput
from aera.company_records import update_group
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


def choose_roles(native_accounts, roles):
    """role -> account_id for the given roles. Raises ArapPostingError naming the first missing type."""
    chosen = {}
    for role, (account_type, label) in roles.items():
        matches = sorted((a for a in native_accounts
                          if a.account_type == account_type and not a.placeholder),
                         key=lambda a: a.account_id)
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


def _journal(command_id, company_id, posted_on, description, debit_account, credit_account, amount):
    value = _money(amount)
    negative = "-" + value
    return PostingCommand(command_id, company_id, posted_on, "USD", description,
                          (SplitInput(debit_account, value), SplitInput(credit_account, negative)),
                          kind="document")


def document_command(doc, accounts, company_id):
    """Invoice (AR kind) or bill (AP kind). A no-tax invoice or bill is an ordinary two-split journal.
    An invoice with sales tax has three splits: Dr Accounts Receivable for the total, Cr Income for
    the subtotal and Cr the tax rate's payable account (doc["tax_payable_account_id"]) for the tax.
    A bill with purchase tax has three splits: Dr Expense for the subtotal, Dr the bill's purchase tax
    account (doc["purchase_tax_account_id"]) for the tax and Cr Accounts Payable for the total."""
    key = doc["id"]
    number = doc.get("number") or doc["id"]
    if doc["kind"] == "AR":
        tax = _cents(doc.get("tax_amount", "0"), "Sales tax", allow_zero=True)
        if tax > 0:
            total = _cents(doc["total"], "Invoice total", allow_zero=False)
            subtotal = _cents(doc.get("subtotal", str(total - tax)), "Subtotal", allow_zero=False)
            if subtotal + tax != total:
                raise ArapPostingError("Subtotal plus sales tax does not add up to the invoice total. "
                                       "Nothing was posted.")
            payable = str(doc.get("tax_payable_account_id") or "").strip()
            if not payable:
                raise ArapPostingError("The invoice's sales tax rate has no payable account. "
                                       "Set the payable account on the rate, then post again. "
                                       "Nothing was posted.")
            return PostingCommand(command_id_for(company_id, key), company_id, doc["posted_on"], "USD",
                                  f"Invoice {number}",
                                  (SplitInput(accounts["receivable"], f"{total:.2f}"),
                                   SplitInput(accounts["income"], f"-{subtotal:.2f}"),
                                   SplitInput(payable, f"-{tax:.2f}")), kind="document")
        return _journal(command_id_for(company_id, key), company_id, doc["posted_on"],
                        f"Invoice {number}", accounts["receivable"], accounts["income"], doc["total"])
    if doc["kind"] == "AP":
        tax = _cents(doc.get("purchase_tax_amount", "0"), "Purchase tax", allow_zero=True)
        if tax > 0:
            total = _cents(doc["total"], "Bill total", allow_zero=False)
            subtotal = _cents(doc.get("subtotal", str(total - tax)), "Subtotal", allow_zero=False)
            if subtotal + tax != total:
                raise ArapPostingError("Subtotal plus purchase tax does not add up to the bill total. "
                                       "Nothing was posted.")
            tax_account = str(doc.get("purchase_tax_account_id") or "").strip()
            if not tax_account:
                raise ArapPostingError("The bill's purchase tax has no account. Set the purchase tax account, "
                                       "then post again. Nothing was posted.")
            return PostingCommand(command_id_for(company_id, key), company_id, doc["posted_on"], "USD",
                                  f"Bill {number}",
                                  (SplitInput(accounts["expense"], f"{subtotal:.2f}"),
                                   SplitInput(tax_account, f"{tax:.2f}"),
                                   SplitInput(accounts["payable"], f"-{total:.2f}")), kind="document")
        return _journal(command_id_for(company_id, key), company_id, doc["posted_on"],
                        f"Bill {number}", accounts["expense"], accounts["payable"], doc["total"])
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


def credit_command(doc, credit_id, amount, on, accounts, company_id):
    """Credit memo against a posted invoice or bill. AR: Dr Income / Cr Receivable.
    AP: Dr Payable / Cr Expense. The credit amount is the amount applied to the document."""
    key = f"{doc['id']}/{credit_id}"
    if not on:
        raise ArapPostingError("Credit has no date. Nothing was posted.")
    if doc["kind"] == "AR":
        return _journal(command_id_for(company_id, "credit:" + key), company_id, on,
                        f"Credit {credit_id} on invoice {doc['id']}",
                        accounts["income"], accounts["receivable"], amount)
    if doc["kind"] == "AP":
        return _journal(command_id_for(company_id, "credit:" + key), company_id, on,
                        f"Credit {credit_id} on bill {doc['id']}",
                        accounts["payable"], accounts["expense"], amount)
    raise ArapPostingError("Unknown document kind. Nothing was posted.")


def refund_command(doc, refund_id, amount, on, accounts, company_id):
    """Refund of a customer payment (Dr Receivable / Cr Bank) or vendor bill payment
    (Dr Bank / Cr Payable). Principal is not an expense."""
    key = f"{doc['id']}/{refund_id}"
    if not on:
        raise ArapPostingError("Refund has no date. Nothing was posted.")
    if doc["kind"] == "AR":
        return _journal(command_id_for(company_id, "refund:" + key), company_id, on,
                        f"Refund {refund_id} on invoice {doc['id']}",
                        accounts["receivable"], accounts["bank"], amount)
    if doc["kind"] == "AP":
        return _journal(command_id_for(company_id, "refund:" + key), company_id, on,
                        f"Refund {refund_id} on bill {doc['id']}",
                        accounts["bank"], accounts["payable"], amount)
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


def _post(service, path, *, key, kind, doc_id, payment_id, label, make_command, actor, roles=None):
    """One native publish for one record. A saved link is returned without a native call."""
    if service is None:
        raise ArapPostingError(
            f"The GnuCash engine is not configured, so {label} was not posted and stays {PENDING}.")
    store = CompanyStore(path)
    existing = read_links(store).get(key)
    if existing is not None and existing.native_transaction_id:
        return existing
    try:
        snapshot, native = service.inspect(path)
        accounts = choose_roles(native.book.accounts, ROLES if roles is None else roles)
        command = make_command(accounts, snapshot.metadata["company_id"])
        receipt = service.post(path, command, expected_generation=snapshot.generation,
                               actor=actor, approved=True)
    except NativeRuntimeUnavailable:
        raise ArapPostingError(
            f"The GnuCash engine is unavailable, so {label} was not posted and stays {PENDING}.") from None
    if not receipt.native_transaction_id:
        raise ArapPostingError(f"Native post returned no transaction id; {label} is not marked posted.")
    link = Link(key, kind, doc_id, payment_id, command.command_id,
                receipt.native_transaction_id, command.posted_on)
    _save_link(CompanyStore(path), link)
    return link


def post_document(service, path, doc_id, *, actor):
    """Post an invoice (AR) or bill (AP) natively. Returns its Link. An invoice with sales tax also
    credits the payable account saved on its tax rate; a rate that is no longer saved is refused.
    A bill with purchase tax debits the bill's saved purchase tax account for the tax."""
    store = CompanyStore(path)
    doc = _document(store, doc_id)
    tax = doc.get("tax_amount")
    if tax is not None and Decimal(str(tax)) > 0:
        from aera.company_records import load_state
        data = load_state(store).get("sales_tax") or {}
        rate = next((r for r in data.get("rates", []) if r.get("rate_id") == doc.get("tax_rate_id")), None)
        if rate is None:
            raise ArapPostingError(
                f"Invoice {doc_id} uses a sales tax rate that is no longer saved. Nothing was posted.")
        doc = {**doc, "tax_payable_account_id": rate.get("payable_account_id", "")}
    label = f"{'invoice' if doc['kind'] == 'AR' else 'bill'} {doc_id}"
    return _post(service, path, key=doc_id, kind=doc["kind"], doc_id=doc_id, payment_id="",
                 label=label, actor=actor,
                 make_command=lambda accounts, company: document_command(doc, accounts, company))


def post_credit(service, path, doc_id, credit_id, *, actor):
    """Post one saved credit memo after its document is posted natively. Returns its Link."""
    store = CompanyStore(path)
    doc = _document(store, doc_id)
    document_link = read_links(store).get(doc_id)
    if document_link is None or not document_link.native_transaction_id:
        raise ArapPostingError(
            f"Post {doc_id} to the ledger before posting its credits. Nothing was posted.")
    match = [c for c in doc.get("credits", []) if c[0] == credit_id]
    if len(match) != 1:
        raise ArapPostingError(f"No credit {credit_id!r} on {doc_id}. Nothing was posted.")
    credit = match[0]
    amount = credit[1]
    on = credit[2] if len(credit) > 2 and credit[2] else ""
    if not on:
        raise ArapPostingError(f"Credit {credit_id} has no date. Nothing was posted.")
    label = f"credit {credit_id} on {doc_id}"
    return _post(service, path, key=f"{doc_id}/{credit_id}", kind="credit", doc_id=doc_id,
                 payment_id=credit_id, label=label, actor=actor,
                 make_command=lambda accounts, company: credit_command(
                     doc, credit_id, amount, on, accounts, company))


def post_refund(service, path, doc_id, refund_id, *, actor):
    """Post one saved refund of a payment after its document is posted natively. Returns its Link."""
    store = CompanyStore(path)
    doc = _document(store, doc_id)
    document_link = read_links(store).get(doc_id)
    if document_link is None or not document_link.native_transaction_id:
        raise ArapPostingError(
            f"Post {doc_id} to the ledger before posting its refunds. Nothing was posted.")
    match = [r for r in doc.get("refunds", []) if r[0] == refund_id]
    if len(match) != 1:
        raise ArapPostingError(f"No refund {refund_id!r} on {doc_id}. Nothing was posted.")
    refund = match[0]
    amount = refund[2]
    on = refund[3] if len(refund) > 3 and refund[3] else ""
    if not on:
        raise ArapPostingError(f"Refund {refund_id} has no date. Nothing was posted.")
    label = f"refund {refund_id} on {doc_id}"
    return _post(service, path, key=f"{doc_id}/{refund_id}", kind="refund", doc_id=doc_id,
                 payment_id=refund_id, label=label, actor=actor,
                 make_command=lambda accounts, company: refund_command(
                     doc, refund_id, amount, on, accounts, company))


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
    return _post(service, path, key=f"{doc_id}/{payment_id}", kind="payment", doc_id=doc_id,
                 payment_id=payment_id, label=label, actor=actor,
                 make_command=lambda accounts, company: payment_command(
                     doc, payment_id, amount, on, accounts, company))
