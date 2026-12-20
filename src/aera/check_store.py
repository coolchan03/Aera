"""Saved check books in the company file (records group "check_books").

Each book keeps the full CheckBook JSON: register, layout, vouchers and the access log for
allowed and denied void/reprint actions. Books are addressed by a caller-supplied book id and
bank account. Opening, issuing, voiding, reprinting, payment links, print states and the
positive-pay layout all persist through the company file, so they survive restart and travel in
backup and restore. No printer alignment or bank format is certified here.
"""
from datetime import date as calendar_date
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from aera.check_access import AccessEvent, CheckAccessError
from aera.check_flow import CheckBook, CheckDraft, CheckFlowError
from aera.checks import CheckError, PositivePaySpec, positive_pay_from_spec
from aera.company_records import load_state, update_group

GROUP = "check_books"


class CheckStoreError(CheckFlowError):
    pass


def _text(value, label, limit, *, required=False):
    if not isinstance(value, str):
        raise CheckStoreError(f"{label} must be text")
    text = value.strip()
    if required and not text:
        raise CheckStoreError(f"{label} is required")
    if len(text) > limit:
        raise CheckStoreError(f"{label} must be at most {limit} characters")
    return text


def _book_id(value):
    text = _text(value, "Book id", 128, required=True)
    if ":" in text:
        raise CheckStoreError("Book id cannot contain a colon")
    return text


def _decode(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - {"books"}:
        raise CheckStoreError("saved check books group has an unexpected shape")
    books = raw.get("books", {})
    if not isinstance(books, dict):
        raise CheckStoreError("saved check books must be a mapping")
    out = {}
    for book_id, record in books.items():
        if not isinstance(book_id, str) or not book_id or ":" in book_id:
            raise CheckStoreError("saved check book id is damaged")
        if not isinstance(record, dict) or set(record) != {"book_id", "label", "book", "positive_pay_spec"}:
            raise CheckStoreError(f"saved check book {book_id!r} has missing or unknown fields")
        if record["book_id"] != book_id:
            raise CheckStoreError(f"saved check book {book_id!r} has a mismatched id")
        label = _text(record["label"], "Book label", 200)
        if not isinstance(record["book"], dict):
            raise CheckStoreError(f"saved check book {book_id!r} has a damaged book record")
        try:
            book = CheckBook.from_json(json.dumps(record["book"]))
        except CheckStoreError:
            raise
        except Exception as error:
            raise CheckStoreError(f"saved check book {book_id!r} is damaged: {error}") from None
        if not book.register.account.strip():
            raise CheckStoreError(f"saved check book {book_id!r} has no bank account")
        spec_raw = record["positive_pay_spec"]
        spec = None
        if spec_raw is not None:
            try:
                spec = PositivePaySpec.from_dict(spec_raw)
            except Exception as error:
                raise CheckStoreError(
                    f"saved check book {book_id!r} has a damaged positive-pay spec: {error}") from None
        out[book_id] = {"label": label, "book": book, "positive_pay_spec": spec}
    return out


def _encode(books):
    payload = {}
    for book_id, record in sorted(books.items()):
        book = record["book"]
        payload[book_id] = {
            "book_id": book_id,
            "label": record["label"],
            "book": json.loads(book.to_json()),
            "positive_pay_spec": record["positive_pay_spec"].to_dict()
            if record["positive_pay_spec"] is not None else None,
        }
    return {"books": payload}


def _load(store):
    return _decode(load_state(store).get(GROUP))


def _save(store, books):
    return update_group(store, GROUP, dict, lambda _old: (_encode(books), None))


def create_book(store, book_id, account, first_number, layout, label="", positive_pay_spec=None):
    """Open and save a new check book. Refuses a duplicate id, bad layout or bad spec."""
    book_id = _book_id(book_id)
    account = _text(account, "Bank account", 128, required=True)
    if type(first_number) is not int or first_number < 1:
        raise CheckStoreError("first check number must be a positive whole number")
    label = _text(label, "Book label", 200) if label else account
    if positive_pay_spec is not None and not isinstance(positive_pay_spec, PositivePaySpec):
        raise CheckStoreError("positive-pay layout must be a PositivePaySpec")
    try:
        book = CheckBook.open(account, first_number, layout)
    except CheckFlowError:
        raise
    except Exception as error:
        raise CheckStoreError(str(error)) from None

    def mutate(books):
        if book_id in books:
            raise CheckStoreError(f"check book {book_id!r} already exists")
        updated = dict(books)
        updated[book_id] = {"label": label, "book": book, "positive_pay_spec": positive_pay_spec}
        return updated, book

    return _mutate_books(store, mutate)


def _mutate_books(store, mutate):
    def wrapped(raw):
        updated, result = mutate(_decode(raw))
        return _encode(updated), result
    return update_group(store, GROUP, dict, wrapped)


def list_books(store):
    """Summary rows for every saved check book, sorted by book id."""
    books = _load(store)
    rows = []
    for book_id in sorted(books):
        record = books[book_id]
        book = record["book"]
        rows.append({"book_id": book_id, "label": record["label"],
                     "account": book.register.account, "next_number": book.register.next_number,
                     "check_count": len(book.register.checks), "voucher_count": len(book.vouchers),
                     "has_positive_pay_spec": record["positive_pay_spec"] is not None})
    return tuple(rows)


def get_book(store, book_id):
    """One saved CheckBook. Raises CheckStoreError when the id is unknown or data is damaged."""
    book_id = _book_id(book_id)
    books = _load(store)
    if book_id not in books:
        raise CheckStoreError(f"no check book with id {book_id!r}")
    return books[book_id]["book"]


def get_positive_pay_spec(store, book_id):
    book_id = _book_id(book_id)
    books = _load(store)
    if book_id not in books:
        raise CheckStoreError(f"no check book with id {book_id!r}")
    return books[book_id]["positive_pay_spec"]


def _update(store, book_id, change):
    book_id = _book_id(book_id)

    def mutate(books):
        if book_id not in books:
            raise CheckStoreError(f"no check book with id {book_id!r}")
        record = books[book_id]
        new_book, new_spec, label, result = change(record["book"], record["positive_pay_spec"],
                                                   record["label"])
        updated = dict(books)
        updated[book_id] = {"label": label, "book": new_book, "positive_pay_spec": new_spec}
        return updated, result

    try:
        return _mutate_books(store, mutate)
    except CheckStoreError:
        raise
    except CheckError as error:
        raise CheckStoreError(str(error)) from None


def set_positive_pay_spec(store, book_id, spec):
    if not isinstance(spec, PositivePaySpec):
        raise CheckStoreError("positive-pay layout must be a PositivePaySpec")
    return _update(store, book_id, lambda book, _spec, label: (book, spec, label, spec))


def _payment_exists(store, payment_id):
    book = load_state(store).get("receivables")
    if book is None:
        return False
    data = book.to_dict() if hasattr(book, "to_dict") else book
    if not isinstance(data, dict):
        return False
    for document in data.get("documents", []):
        if not isinstance(document, dict):
            continue
        for payment in document.get("payments", []):
            if isinstance(payment, (list, tuple)) and payment and payment[0] == payment_id:
                return True
    return False


def print_check(store, book_id, draft):
    """Issue the next check and save its book. Returns voucher, check and saved book."""
    if getattr(draft, "payment_id", ""):
        if not _payment_exists(store, draft.payment_id):
            raise CheckStoreError(f"payment {draft.payment_id!r} is not saved in this company")

    def change(book, spec, label):
        new_book = book.print_check(draft)
        check = new_book.register.get(new_book.register.checks[-1].number)
        voucher = new_book.vouchers[-1]
        return new_book, spec, label, {"voucher": voucher, "check": check, "book": new_book}

    return _update(store, book_id, change)


def issue_check(store, book_id, *, payee, amount, date, memo="", voucher_lines=None,
                account=None, payment_id="", draft_id=""):
    """Issue and save the next check. Supply voucher_lines or one account for a one-line voucher."""
    book_id = _book_id(book_id)
    payee = _text(payee, "Payee", 200, required=True)
    if isinstance(amount, bool):
        raise CheckStoreError("amount must be a positive number with at most two decimal places")
    if not isinstance(amount, Decimal):
        try:
            amount = Decimal(str(amount).strip())
        except (InvalidOperation, ValueError):
            raise CheckStoreError("amount must be a positive number with at most two decimal places") from None
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise CheckStoreError("amount must be a positive number with at most two decimal places")
    if not isinstance(date, str):
        raise CheckStoreError("date must be an ISO date (YYYY-MM-DD)")
    date_text = date.strip()
    try:
        calendar_date.fromisoformat(date_text)
    except ValueError:
        raise CheckStoreError("date must be an ISO date (YYYY-MM-DD)") from None
    memo = _text(memo, "Memo", 200)
    payment_id = _text(payment_id, "Payment id", 128) if payment_id else ""
    if voucher_lines is None:
        if account is None:
            raise CheckStoreError("voucher_lines or account is required")
        account = _text(account, "Account", 128, required=True)
        voucher_lines = ((account, memo or "Check payment", amount),)
    else:
        if isinstance(voucher_lines, (str, bytes)):
            raise CheckStoreError("voucher lines must be account, description and amount rows")
        try:
            voucher_lines = tuple(voucher_lines)
        except TypeError:
            raise CheckStoreError("voucher lines must be account, description and amount rows") from None
    if draft_id:
        draft_id = _text(draft_id, "Draft id", 128, required=True)
    else:
        book = get_book(store, book_id)
        draft_id = f"{book_id}-{book.register.next_number}"
    try:
        draft = CheckDraft(draft_id, payee, amount, date_text, memo, voucher_lines,
                           payment_id=payment_id)
    except CheckFlowError:
        raise
    except (TypeError, ValueError) as error:
        raise CheckStoreError(str(error)) from None
    return print_check(store, book_id, draft)


def check_details(store, book_id, number):
    """One saved check, its voucher when present, and its access events."""
    book_id = _book_id(book_id)
    if type(number) is not int:
        raise CheckStoreError("check number must be a whole number")
    book = get_book(store, book_id)
    try:
        check = book.register.get(number)
    except CheckError as error:
        raise CheckStoreError(str(error)) from None
    voucher = next((item for item in book.vouchers if item.number == number), None)
    events = tuple(event for event in book.access_log if event.check_number == number)
    return {"check": check, "voucher": voucher, "access_events": events}


def _book_change(change):
    def apply(book, spec, label):
        new_book = change(book)
        return new_book, spec, label, new_book
    return apply


def _gated_change(store, book_id, number, role, action, reason, actor, change):
    """Run a role-gated action and also persist a denied access event before re-raising."""
    try:
        return _update(store, book_id, _book_change(change))
    except CheckAccessError:
        books = _load(store)
        if book_id in books:
            def mark(current):
                record = current[book_id]
                book = record["book"]
                event = AccessEvent("denied", role, action, number, actor, reason)
                marked = CheckBook(book.register, book.layout, book.vouchers,
                                   book.access_log + (event,))
                updated = dict(current)
                updated[book_id] = {"label": record["label"], "book": marked,
                                    "positive_pay_spec": record["positive_pay_spec"]}
                return updated, marked
            _mutate_books(store, mark)
        raise


def void_check(store, book_id, number, role, reason, actor):
    return _gated_change(store, book_id, number, role, "void", reason, actor,
                         lambda book: book.void_check(number, role, reason, actor))


def reprint_check(store, book_id, number, role, reason, actor):
    return _gated_change(store, book_id, number, role, "reprint", reason, actor,
                         lambda book: book.reprint_check(number, role, reason, actor))


def link_payment(store, book_id, number, payment_id):
    if isinstance(payment_id, str) and payment_id.strip():
        if not _payment_exists(store, payment_id.strip()):
            raise CheckStoreError(f"payment {payment_id.strip()!r} is not saved in this company")
    return _update(store, book_id, _book_change(
        lambda book: book.link_payment(number, payment_id)))


def mark_waiting_to_print(store, book_id, number):
    return _update(store, book_id, _book_change(lambda book: book.mark_waiting_to_print(number)))


def mark_printed(store, book_id, number):
    return _update(store, book_id, _book_change(lambda book: book.mark_printed(number)))


def access_log(store, book_id):
    return get_book(store, book_id).access_log


def positive_pay_for_book(store, book_id, spec=None):
    """Positive-pay text for a saved book. A caller spec overrides the saved one; without
    either the export is refused because no bank layout is assumed."""
    book_id = _book_id(book_id)
    books = _load(store)
    if book_id not in books:
        raise CheckStoreError(f"no check book with id {book_id!r}")
    chosen = spec if spec is not None else books[book_id]["positive_pay_spec"]
    if not isinstance(chosen, PositivePaySpec):
        raise CheckStoreError("this check book has no saved positive-pay layout")
    return positive_pay_from_spec(books[book_id]["book"].register, chosen)


def export_positive_pay(store, book_id, destination=None, spec=None):
    """Return positive-pay text and, when destination is given, write the UTF-8 file there.

    The saved or caller spec is required and no bank layout is assumed. Writing checks the
    destination first so a refused export does not create or replace a file.
    """
    text = positive_pay_for_book(store, book_id, spec)
    if destination is None:
        return text
    if not isinstance(destination, (str, Path)):
        raise CheckStoreError("export destination must be a path")
    path = Path(destination)
    if str(path).strip() == "" or path.name in ("", ".", ".."):
        raise CheckStoreError("export destination must be a file path")
    if path.exists() and path.is_dir():
        raise CheckStoreError("export destination is a directory, not a file")
    if not path.parent.exists() or not path.parent.is_dir():
        raise CheckStoreError("export destination folder does not exist")
    try:
        path.write_text(text, encoding="utf-8", newline="")
    except OSError as error:
        raise CheckStoreError(f"positive-pay export could not be written: {error}") from None
    return text
