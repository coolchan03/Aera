"""Credits on account: a vendor's credit memo, a customer's credit, or a deposit larger than what was owed.

A credit is recorded and posted once. It can then be used on any of that party's open invoices or bills (which
posts nothing, because both sides are already in accounts receivable or payable), paid out in cash, or undone.
Shared by the desktop and web apps."""
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import amounts, arap_posting, party_book
from aera.ar_ap import BookError, ReceivablesBook
from aera.company_records import load_state, update_group
from aera.party_book import RecordError
from aera.storage import CompanyStore
from aera.ui import entry_service, sales, services
from aera.ui.worksheet_logic import Sheet, _only_row

SOURCE_TYPES = {"AR": ("INCOME",), "AP": ("EXPENSE",)}


def _book(workspace):
    return load_state(CompanyStore(workspace.path)).get("receivables") or ReceivablesBook()


def _day(text):
    try:
        return date.fromisoformat(str(text).strip()).isoformat()
    except ValueError:
        raise RecordError(f"{text!r} is not a date (YYYY-MM-DD). Nothing was saved.") from None


def _money(text):
    try:
        value = Decimal(amounts.plain(text))
    except (InvalidOperation, ValueError):
        raise RecordError(f"{text!r} is not an amount. Nothing was saved.") from None
    if not value.is_finite() or value <= 0 or value != value.quantize(Decimal("0.01")):
        raise RecordError("Give an amount above zero, in dollars and cents. Nothing was saved.")
    return value


def _change(workspace, day, change, post=None):
    """Save change(book), then post it. When posting is refused, the book goes back to what it was."""
    store = CompanyStore(workspace.path)
    if day is not None:
        party_book.refuse_closed(store, day)
    saved = _book(workspace).to_dict()

    def mutate(book):
        try:
            return book, change(book)
        except BookError as error:
            raise RecordError(f"{error}. Nothing was saved.") from None

    result = update_group(store, "receivables", ReceivablesBook, mutate)
    if post is not None:
        try:
            post(result)
        except (ValueError, PermissionError) as error:
            update_group(store, "receivables", ReceivablesBook, lambda _c: (ReceivablesBook.from_dict(saved), None))
            raise RecordError(str(error)) from None
    return result


def _post(workspace, credit_id, **extra):
    return arap_posting.post_party_credit(workspace.service, workspace.path, credit_id, actor=services.POST_ACTOR,
                                          **extra)


def record(workspace, party_id, day, amount, account_id, memo=""):
    """A new credit on account, posted to the ledger. account_id: the income or expense it takes back."""
    sales._can_post(workspace)
    party = next((p for p in services.list_parties(workspace) if p["id"] == party_id), None)
    if party is None:
        raise RecordError("Choose a customer or vendor. Nothing was saved.")
    kind = "AR" if party["kind"] == "customer" else "AP"
    types = {i: str(k).upper() for i, _n, k in entry_service.accounts(workspace)}
    if types.get(account_id) not in SOURCE_TYPES[kind]:
        raise RecordError(f"Choose an {SOURCE_TYPES[kind][0].lower()} account for this credit. Nothing was saved.")
    day, value = _day(day), _money(amount)
    return _change(workspace, day,
                   lambda book: book.add_party_credit(kind, party_id, day, value, account_id, str(memo).strip()),
                   lambda credit_id: _post(workspace, credit_id))


def _posted(workspace, credit_id):
    links = arap_posting.read_links(CompanyStore(workspace.path))
    if f"credit:{credit_id}" not in links and f"deposit:{credit_id}" not in links:
        raise RecordError(f"{credit_id} is not in the ledger yet. Post it first. Nothing was saved.")


def use(workspace, credit_id, doc_id, day, amount=""):
    """Use a credit on one invoice or bill. An empty amount uses as much as fits. Returns the amount."""
    services.require(workspace, "records")
    book, day = _book(workspace), _day(day)
    if doc_id not in {d["id"] for d in book.to_dict()["documents"]}:
        raise RecordError(f"There is no invoice or bill numbered {doc_id!r}. Nothing was saved.")
    _find(book, credit_id)
    _posted(workspace, credit_id)
    if doc_id not in arap_posting.read_links(CompanyStore(workspace.path)):
        raise RecordError(f"{doc_id} is not in the ledger yet. Post it first. Nothing was saved.")
    value = (_money(amount) if str(amount).strip()
             else min(book.credit_open(credit_id), book.balance(doc_id)))
    _change(workspace, day, lambda b: b.use_party_credit(credit_id, doc_id, value, day))
    return value


def pay_out(workspace, credit_id, bank_id, day, amount=""):
    """A credit settled in cash: the vendor pays it to us, or we pay it to the customer."""
    sales._can_post(workspace)
    book, day = _book(workspace), _day(day)
    _find(book, credit_id)
    _posted(workspace, credit_id)
    value = _money(amount) if str(amount).strip() else book.credit_open(credit_id)
    store = CompanyStore(workspace.path)

    def post(use_id):
        _post(workspace, credit_id, use_id=use_id, bank=bank_id)
        arap_posting.set_deposit_account(store, use_id, bank_id)

    _change(workspace, day, lambda b: b.use_party_credit(credit_id, "", value, day), post)
    return value


def take_back(workspace, credit_id):
    """Take a credit off every invoice or bill it was used on."""
    services.require(workspace, "records")
    book = _book(workspace)
    _find(book, credit_id)
    for used in book.credit_uses(credit_id):
        if used["doc_id"]:
            party_book.refuse_closed(CompanyStore(workspace.path), used["on"])
    return _change(workspace, None, lambda b: b.take_back_credit(credit_id))


def cancel(workspace, credit_id, day):
    """Reverse a credit that was entered by mistake."""
    sales._can_post(workspace)
    day = _day(day)
    _posted(workspace, credit_id)
    _change(workspace, day, lambda b: b.cancel_party_credit(credit_id, day),
            lambda _r: _post(workspace, credit_id, cancel=True))


def _find(book, credit_id):
    found = next((c for c in book.credit_sources() if c["id"] == credit_id), None)
    if found is None:
        raise RecordError(f"There is no credit numbered {credit_id!r}. Nothing was saved.")
    return found


class PartyCreditsSheet(Sheet):
    group, title = "partycredits", "Credits on account"
    hint = ("For a vendor's credit memo, a customer's credit, or a deposit larger than what was owed. Record the "
            "credit, then use it on any of that name's open invoices or bills, or choose a bank account when it is "
            "settled in cash. Calculate lists every credit. To undo one, take it off its invoices or bills first, "
            "then cancel it.")
    load_label = "Suggest uses"
    tables = (("credit", "New credit", ("Customer or vendor", "Date", "Amount", "Income or expense account",
                                        "Their reference")),
              ("use", "Credit to use", ("Credit number", "Invoice, bill or bank account", "Date", "Amount")),
              ("undo", "Credit to undo", ("Credit number", "Date cancelled")))
    result_headers = ("Credit", "Customer or vendor", "Date", "Amount", "Used", "Paid out", "Left")

    def _names(self):
        return {p["id"]: p["name"] for p in services.list_parties(self.workspace)}

    def _accounts(self, kinds):
        return {name: i for i, name, kind in entry_service.accounts(self.workspace) if str(kind).upper() in kinds}

    def choices(self, name, data):
        book = _book(self.workspace)
        if name == "credit":
            return {0: sorted(self._names().values(), key=str.lower), 3: sorted(self._accounts(("INCOME", "EXPENSE")))}
        if name == "undo":
            return {0: [c["id"] for c in book.credit_sources() if not c["deposit"] and not c["cancelled_on"]
                        or book.credit_uses(c["id"])]}
        open_documents = [d["id"] for d in book.to_dict()["documents"] if book.balance(d["id"]) > 0]
        return {0: [c["id"] for c in book.credit_sources() if book.credit_open(c["id"])],
                1: [*open_documents, *sorted(self._accounts(("BANK", "CASH")))]}

    def compute(self, data):
        book, names, rows = _book(self.workspace), self._names(), []
        for c in book.credit_sources():
            uses = book.credit_uses(c["id"])
            total = lambda cash: sum((u["amount"] for u in uses if bool(u["doc_id"]) != cash), Decimal("0"))
            rows.append((c["id"] + (" (cancelled)" if c["cancelled_on"] else ""), names.get(c["party"], c["party"]),
                         c["on"], f"{c['amount']:.2f}", f"{total(False):.2f}", f"{total(True):.2f}",
                         f"{book.credit_open(c['id']):.2f}"))
        return rows

    def from_books(self, data, answer=""):
        """Each unused credit against that party's oldest open invoices or bills."""
        book, today, rows = _book(self.workspace), date.today().isoformat(), []
        documents = sorted(book.to_dict()["documents"], key=lambda d: (d["posted_on"], d["id"]))
        left = {d["id"]: book.balance(d["id"]) for d in documents}
        for credit in book.credit_sources():
            unused = book.credit_open(credit["id"])
            for doc in documents:
                part = min(unused, left[doc["id"]])
                if part > 0 and (doc["kind"], doc["party"]) == (credit["kind"], credit["party"]):
                    rows.append([credit["id"], doc["id"], max(today, doc["posted_on"], credit["on"]), f"{part:.2f}"])
                    unused -= part
                    left[doc["id"]] -= part
        return {"use": rows}

    def _done(self, name):
        update_group(CompanyStore(self.workspace.path), self.group, dict,
                     lambda saved: ({k: v for k, v in saved.items() if k != name}, None))

    def record(self, data):
        who, day, amount, account, memo = (str(v).strip() for v in
                                           (list(_only_row(data, "credit", "New credit")) + [""] * 5)[:5])
        party = [i for i, n in self._names().items() if n.lower() == who.lower()]
        if len(party) != 1:
            raise ValueError(f"Choose one customer or vendor from the list; {who!r} matches {len(party)}.")
        accounts = {n.lower(): i for n, i in self._accounts(("INCOME", "EXPENSE")).items()}
        identity = record(self.workspace, party[0], day, amount, accounts.get(account.lower(), ""), memo)
        self._done("credit")
        return f"{identity} is recorded and posted. Use it below, or leave it on account."

    def use(self, data):
        rows = [[str(v).strip() for v in (list(r) + [""] * 4)[:4]] for r in data.get("use", []) if any(r)]
        if not rows:
            raise ValueError("List at least one credit to use.")
        banks = {n.lower(): i for n, i in self._accounts(("BANK", "CASH")).items()}
        done = []
        for credit, target, day, amount in rows:
            try:
                value = (pay_out(self.workspace, credit, banks[target.lower()], day, amount)
                         if target.lower() in banks else use(self.workspace, credit, target, day, amount))
            except ValueError as error:
                raise ValueError(f"{credit} on {target}: {error}"
                                 + (f" Already done: {'; '.join(done)}. Remove those rows." if done else "")) from None
            done.append(f"{value:.2f} of {credit} on {target}")
        self._done("use")
        return "Used " + "; ".join(done) + "."

    def undo(self, data):
        credit, day = (str(v).strip() for v in (list(_only_row(data, "undo", "Credit to undo")) + [""] * 2)[:2])
        count = take_back(self.workspace, credit)
        if count:
            message = f"{credit} is off {count} invoice(s) or bill(s) and can be used again. Undo it once more to cancel it."
        else:
            cancel(self.workspace, credit, day)
            message = f"{credit} is cancelled and reversed in the ledger."
            self._done("undo")
        return message
