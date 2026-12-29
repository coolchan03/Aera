"""A pure-Python engine over GnuCash's XML book format, for places GnuCash itself cannot run (the browser).

It offers the same operations as aera.engine.GnuCashEngine and the same refusals. It is NOT GnuCash: the
desktop app keeps using the real engine, and tests check that GnuCash opens what this writes and reads the
same figures.

The engine reads USD accounts and transactions with fraction 100, ordinary accounts and placeholder groups,
balanced transactions with two or more splits, and reconciliation state and date. GnuCash-only records that
Aera does not calculate from (business subledgers, scheduled transactions, account lots, split slots, extra
transaction fields, other declared commodities and price entries) are kept unchanged in the XML. A transaction
that carries details which rewriting its splits could drop is read and deleted safely (unless another preserved
record refers to it), but editing its splits is refused. Accounts and transactions in another currency are
refused because the balances would not mean the same thing.
"""
from __future__ import annotations

import gzip
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from fractions import Fraction
from xml.dom import minidom

from aera.account_changes import EDITABLE_TYPES, create_spec, update_changes, validate_import_specs
from aera.account_merge import check_merge
from aera.engine import NativeEngineError, NativeResult
from aera.models import AccountView, BookView, ValidatedPosting
from aera.reconciliation import Item, reconcile as reconcile_statement

_NS = ("gnc act book cd cmdty price slot split sx trn ts fs bgt recurrence lot addr billterm bt-days bt-prox "
       "cust employee entry invoice job order owner taxtable tte vendor").split()
_STAMP = "%Y-%m-%d %H:%M:%S +0000"
_TYPES = ("ROOT", "BANK", "CASH", "ASSET", "LIABILITY", "CREDIT", "EQUITY", "INCOME", "EXPENSE", "RECEIVABLE",
          "PAYABLE", "STOCK", "MUTUAL", "TRADING")
RUNTIME = {"name": "Aera browser engine", "version": "2", "revision": "", "build_id": ""}
SUPPORTED_SUBSET = (
    "USD company currency with fraction 100",
    "ordinary accounts and placeholder groups",
    "balanced transactions with two or more splits",
    "reconciliation state and date",
)
_BOOK_TAGS = {"book:id", "gnc:count-data", "gnc:commodity", "gnc:account", "gnc:transaction", "gnc:pricedb",
              "gnc:slots"}
_ACCOUNT_TAGS = {"act:name", "act:id", "act:type", "act:commodity", "act:commodity-scu", "act:non-standard-scu",
                 "act:code", "act:description", "act:slots", "act:parent", "act:lots"}
_TRANSACTION_TAGS = {"trn:id", "trn:currency", "trn:num", "trn:date-posted", "trn:date-entered", "trn:description",
                     "trn:slots", "trn:splits"}
_SPLIT_TAGS = {"split:id", "split:memo", "split:action", "split:reconciled-state", "split:reconcile-date",
               "split:value", "split:quantity", "split:account", "split:lot", "split:slots"}
_RECONCILED = ("n", "y", "c")


def _require(condition, message):
    if not condition:
        raise NativeEngineError(message)


def _kids(node, tag):
    return [c for c in node.childNodes if c.nodeType == c.ELEMENT_NODE and c.tagName == tag]


def _kid(node, tag):
    found = _kids(node, tag)
    return found[0] if found else None


def _text(node, tag, default=""):
    child = _kid(node, tag)
    return default if child is None else "".join(t.data for t in child.childNodes if t.nodeType != t.ELEMENT_NODE)


def _new_guid():
    return uuid.uuid4().hex


class _Book:
    def __init__(self, payload, metadata):
        self.metadata = metadata
        try:
            data = gzip.decompress(payload) if payload[:2] == b"\x1f\x8b" else payload
            self.compressed = payload[:2] == b"\x1f\x8b"
            self.document = minidom.parseString(data)
            self.book = _kid(self.document.documentElement, "gnc:book")
        except Exception as error:
            raise NativeEngineError(f"The book cannot be read ({error.__class__.__name__}).") from None
        _require(self.book is not None, "The file holds no GnuCash book.")

    # --- XML helpers
    def element(self, parent, tag, text=None, before=None, **attributes):
        node = self.document.createElement(tag)
        for key, value in attributes.items():
            node.setAttribute(key.replace("_", ":"), value)
        if text is not None:
            node.appendChild(self.document.createTextNode(text))
        parent.insertBefore(node, before)
        return node

    def put(self, node, tag, text, order, **attributes):
        """Set, add or (text None) remove a child, keeping GnuCash's element order."""
        child = _kid(node, tag)
        if text is None:
            if child is not None:
                node.removeChild(child)
            return
        if child is None:
            later = order[order.index(tag) + 1:]
            before = next((c for c in node.childNodes if c.nodeType == c.ELEMENT_NODE and c.tagName in later), None)
            child = self.element(node, tag, before=before, **attributes)
        while child.firstChild:
            child.removeChild(child.firstChild)
        child.appendChild(self.document.createTextNode(text))

    def serialize(self):
        counts = {"account": len(self.accounts()), "transaction": len(self.transactions())}
        for kind, count in counts.items():
            found = [n for n in _kids(self.book, "gnc:count-data") if n.getAttribute("cd:type") == kind]
            if not count:
                for node in found:
                    self.book.removeChild(node)
                continue
            if found:
                node = found[0]
                while node.firstChild:
                    node.removeChild(node.firstChild)
                node.appendChild(self.document.createTextNode(str(count)))
            else:
                before = _kid(self.book, "gnc:commodity")
                self.element(self.book, "gnc:count-data", str(count), before=before, cd_type=kind)
        data = self.document.toxml(encoding="utf-8")
        return gzip.compress(data, mtime=0) if self.compressed else data

    # --- slots
    @staticmethod
    def slot(node, holder, key):
        slots = _kid(node, holder)
        for slot in _kids(slots, "slot") if slots else ():
            if _text(slot, "slot:key") == key:
                value = _kid(slot, "slot:value")
                inner = _kid(value, "gdate")
                return _text(value, "gdate") if inner else _text(slot, "slot:value")
        return None

    def set_slot(self, node, holder, key, kind, value, order):
        slots = _kid(node, holder)
        existing = next((s for s in _kids(slots, "slot") if _text(s, "slot:key") == key), None) if slots else None
        if existing is not None:
            slots.removeChild(existing)
        if value is not None:
            if slots is None:
                later = order[order.index(holder) + 1:]
                before = next((c for c in node.childNodes
                               if c.nodeType == c.ELEMENT_NODE and c.tagName in later), None)
                slots = self.element(node, holder, before=before)
            slot = self.element(slots, "slot")
            self.element(slot, "slot:key", key)
            holder_value = self.element(slot, "slot:value", None if kind == "gdate" else value, type=kind)
            if kind == "gdate":
                self.element(holder_value, "gdate", value)
        elif slots is not None and not _kids(slots, "slot"):
            node.removeChild(slots)

    # --- accounts
    def accounts(self):
        return _kids(self.book, "gnc:account")

    def account(self, identity):
        return next((a for a in self.accounts() if _text(a, "act:id") == identity), None)

    def transactions(self):
        return _kids(self.book, "gnc:transaction")

    def splits(self, transaction):
        holder = _kid(transaction, "trn:splits")
        return _kids(holder, "trn:split") if holder else []

    def sort_accounts(self):
        """GnuCash reads a parent before its children."""
        nodes = self.accounts()
        if not nodes:
            return
        marker = nodes[-1].nextSibling
        children = {}
        for node in nodes:
            children.setdefault(_text(node, "act:parent"), []).append(node)
        ordered, queue = [], list(children.get("", []))
        while queue:
            node = queue.pop(0)
            ordered.append(node)
            queue = children.get(_text(node, "act:id"), []) + queue
        _require(len(ordered) == len(nodes), "An account is not connected to the top level.")
        for node in nodes:
            self.book.removeChild(node)
        for node in ordered:
            self.book.insertBefore(node, marker)

    # --- unsupported-feature checks (fail closed before reading or changing anything)
    def _supported_children(self, node, allowed, what):
        for child in node.childNodes:
            if child.nodeType != child.ELEMENT_NODE:
                continue
            _require(child.tagName in allowed,
                     f"This book uses a GnuCash {what} feature that Aera's browser edition does not support "
                     f"({child.tagName}).")

    def _refuse_unsupported(self):
        # Book-level GnuCash records (invoices, customers, employees, scheduled transactions, lots,
        # unused commodity declarations and prices) do not change the account balances this engine reads.
        # They stay in the document and are written back by serialize(), so they are preserved instead of
        # refused. Accounts and transactions are checked one by one below and must use the company currency.
        pass

    @staticmethod
    def _text_of(node):
        return "".join(t.data for t in node.childNodes if t.nodeType != t.ELEMENT_NODE).strip()

    def _preserved_references(self, identity, ignore=("gnc:account", "gnc:transaction")):
        """Tags of preserved GnuCash records that refer to identity, ignoring the ordinary account/split nodes."""
        found = []
        for holder in self.book.childNodes:
            if holder.nodeType != holder.ELEMENT_NODE or holder.tagName in ignore:
                continue
            nodes = [holder] + list(holder.getElementsByTagName("*"))
            if any(self._text_of(node) == identity for node in nodes):
                found.append(holder.tagName)
        return sorted(set(found))

    # --- reading
    def _money(self, text):
        try:
            number, _, denominator = text.partition("/")
            result = Fraction(int(number), int(denominator or 1))
        except (ValueError, ZeroDivisionError):
            raise NativeEngineError("The book holds an invalid amount.") from None
        return result

    def _commodity(self, node):
        _require(node is not None and _text(node, "cmdty:space") == "CURRENCY"
                 and _text(node, "cmdty:id") == self.metadata["currency"], "Unsupported currency in the book.")

    def read(self):
        """(BookView, details), refusing what the real engine refuses."""
        metadata = self.metadata
        views, details, totals = [], [], {}
        roots = 0
        self._refuse_unsupported()
        for node in self.accounts():
            # Account lots and extra GnuCash account fields are preserved untouched. Editing the name or
            # other ordinary fields does not rewrite them; merging an account that owns lots is refused.
            identity, kind = _text(node, "act:id"), _text(node, "act:type")
            _require(len(identity) == 32 and identity not in totals, "Invalid or duplicate account identity.")
            self._commodity(_kid(node, "act:commodity"))
            fraction = int(_text(node, "act:commodity-scu", "100"))
            _require(fraction == metadata["fraction"], "Unsupported account precision.")
            kind = kind if kind in _TYPES else "UNSUPPORTED"
            parent = _text(node, "act:parent") or None
            if parent is None:
                roots += 1
                _require(kind == "ROOT" and _text(node, "act:description")
                         == "Aera company " + metadata["company_id"], "The book belongs to another company.")
            placeholder = self.slot(node, "act:slots", "placeholder") == "true"
            totals[identity] = Fraction(0)
            views.append(AccountView(identity, metadata["company_id"], metadata["currency"], fraction, kind,
                                     placeholder, False))
            details.append({"id": identity, "name": _text(node, "act:name"), "code": _text(node, "act:code"),
                            "description": _text(node, "act:description"), "type": kind, "parent_id": parent,
                            "currency": metadata["currency"], "fraction": fraction, "placeholder": placeholder,
                            "hidden": self.slot(node, "act:slots", "hidden") == "true"})
        _require(roots == 1, "The book must have exactly one top-level account.")
        transactions, seen = [], set()
        for node in self.transactions():
            identity = _text(node, "trn:id")
            _require(identity not in seen, "Duplicate transaction identity.")
            seen.add(identity)
            self._commodity(_kid(node, "trn:currency"))
            splits, total = [], Fraction(0)
            for split in self.splits(node):
                account = _text(split, "split:account")
                _require(account in totals, "A split refers to an account that is not in the book.")
                # Split lots, split slots and extra split fields are kept in the document. They are not
                # needed for USD balances; editing a transaction that has them is refused below.
                state = _text(split, "split:reconciled-state", "n")
                _require(state in _RECONCILED, "An unsupported reconciliation state is in the book.")
                value = self._money(_text(split, "split:value"))
                amount = self._money(_text(split, "split:quantity"))
                _require(value == amount, "Unsupported multicurrency split.")
                total += value
                totals[account] += value
                when = _kid(split, "split:reconcile-date")
                reconciled = (datetime.strptime(_text(when, "ts:date"), "%Y-%m-%d %H:%M:%S %z")
                              if when is not None else datetime.fromtimestamp(0, timezone.utc))
                numbers = {"num": value.numerator, "denom": value.denominator}
                splits.append({"id": _text(split, "split:id"), "account_id": account, "value": numbers,
                               "amount": dict(numbers), "memo": _text(split, "split:memo"),
                               "action": _text(split, "split:action"),
                               "reconcile": _text(split, "split:reconciled-state", "n"),
                               "reconciled_at": reconciled.replace(tzinfo=None).isoformat()})
            _require(len(splits) >= 2 and total == 0, "A transaction in the book is unbalanced.")
            posted = _text(_kid(node, "trn:date-posted"), "ts:date")
            entered = _kid(node, "trn:date-entered")
            entered = (datetime.strptime(_text(entered, "ts:date"), "%Y-%m-%d %H:%M:%S %z")
                       if entered is not None else datetime.fromtimestamp(0, timezone.utc))
            transactions.append({
                "id": identity,
                "posted_on": datetime.strptime(posted, "%Y-%m-%d %H:%M:%S %z").astimezone(timezone.utc)
                .date().isoformat(),
                "entered_at": entered.replace(tzinfo=None).isoformat(), "currency": metadata["currency"],
                "description": _text(node, "trn:description"), "number": _text(node, "trn:num"),
                "notes": self.slot(node, "trn:slots", "notes"),
                "read_only": self.slot(node, "trn:slots", "trn-read-only"),
                "closing": self.slot(node, "trn:slots", "book_closing") not in (None, "0"),
                "type": self.slot(node, "trn:slots", "trn-txn-type") or "\x00",  # as GnuCash reports "no type"
                "splits": sorted(splits, key=lambda s: s["id"])})
        view = BookView(metadata["company_id"], metadata["currency"], metadata["fraction"],
                        tuple(sorted(views, key=lambda a: a.account_id)))
        return view, {"accounts": sorted(details, key=lambda a: a["id"]),
                      "transactions": sorted(transactions, key=lambda t: t["id"]),
                      "balances": {k: {"num": v.numerator, "denom": v.denominator} for k, v in totals.items()},
                      "runtime": RUNTIME}


_ACCOUNT_ORDER = ["act:name", "act:id", "act:type", "act:commodity", "act:commodity-scu", "act:non-standard-scu",
                  "act:code", "act:description", "act:slots", "act:parent", "act:lots"]
_TRN_ORDER = ["trn:id", "trn:currency", "trn:num", "trn:date-posted", "trn:date-entered", "trn:description",
              "trn:slots", "trn:splits"]
_SPLIT_ORDER = ["split:id", "split:memo", "split:action", "split:reconciled-state", "split:reconcile-date",
                "split:value", "split:quantity", "split:account", "split:lot", "split:slots"]


class XmlEngine:
    def create(self, profile, template):
        metadata = {"company_id": profile.company_id, "currency": profile.currency, "fraction": profile.fraction}
        _require(profile.currency == "USD" and profile.fraction == 100, "This engine supports USD companies only.")
        spaces = "".join(f' xmlns:{p}="http://www.gnucash.org/XML/{p}"' for p in _NS)
        usd = "<cmdty:space>CURRENCY</cmdty:space><cmdty:id>USD</cmdty:id>"
        text = (f'<?xml version="1.0" encoding="utf-8" ?>\n<gnc-v2{spaces}>\n'
                '<gnc:count-data cd:type="book">1</gnc:count-data>\n<gnc:book version="2.0.0">\n'
                f'<book:id type="guid">{_new_guid()}</book:id>\n'
                '<gnc:count-data cd:type="commodity">1</gnc:count-data>\n'
                f'<gnc:commodity version="2.0.0">{usd}<cmdty:get_quotes/><cmdty:quote_source>currency'
                '</cmdty:quote_source><cmdty:quote_tz/></gnc:commodity>\n</gnc:book>\n</gnc-v2>\n')
        book = _Book(text.encode("utf-8"), metadata)
        book.compressed = True
        root = self._new_account(book, {"name": profile.name, "code": "", "account_type": "ROOT",
                                        "description": "Aera company " + profile.company_id,
                                        "placeholder": True}, None)
        by_code = {}
        for item in template:
            _require(item.code not in by_code, "Duplicate template account code.")
            parent = root if item.parent_code is None else by_code.get(item.parent_code)
            _require(parent is not None, "Template parent must precede its child.")
            by_code[item.code] = self._new_account(book, {
                "name": item.name, "code": item.code, "account_type": item.account_type,
                "description": "", "placeholder": item.placeholder}, parent)
        return self._done(book)

    @staticmethod
    def _done(book, transaction_id=None, account_id=None):
        book.sort_accounts()
        payload = book.serialize()
        view, details = _Book(payload, book.metadata).read()
        return NativeResult(payload, view, transaction_id, details, account_id)

    @staticmethod
    def _new_account(book, spec, parent):
        node = book.element(book.book, "gnc:account", version="2.0.0",
                            before=_kid(book.book, "gnc:transaction"))
        identity = _new_guid()
        book.element(node, "act:name", spec["name"])
        book.element(node, "act:id", identity, type="guid")
        book.element(node, "act:type", spec["account_type"])
        commodity = book.element(node, "act:commodity")
        book.element(commodity, "cmdty:space", "CURRENCY")
        book.element(commodity, "cmdty:id", book.metadata["currency"])
        book.element(node, "act:commodity-scu", str(book.metadata["fraction"]))
        if spec["code"]:
            book.element(node, "act:code", spec["code"])
        if spec["description"]:
            book.element(node, "act:description", spec["description"])
        if spec["placeholder"]:
            book.set_slot(node, "act:slots", "placeholder", "string", "true", _ACCOUNT_ORDER)
        if parent is not None:
            book.element(node, "act:parent", parent, type="guid")
        return identity

    def _open(self, payload, metadata):
        book = _Book(payload, metadata)
        view, details = book.read()
        return book, view, details

    def inspect(self, payload, metadata):
        _book, view, details = self._open(payload, metadata)
        return NativeResult(payload, view, None, details)

    # --- accounts
    @staticmethod
    def _checked(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ValueError as error:
            raise NativeEngineError(str(error)) from None

    @staticmethod
    def _split_accounts(book):
        return {_text(s, "split:account") for t in book.transactions() for s in book.splits(t)}

    def _add(self, book, details, spec, parent_id, codes):
        _require(spec["account_type"] in EDITABLE_TYPES, "Unsupported account type for creation.")
        _require(book.account(parent_id) is not None, "Parent account does not exist in the book.")
        if spec["code"]:
            _require(spec["code"] not in codes, "An account with this code already exists.")
            codes.add(spec["code"])
        return self._new_account(book, spec, parent_id)

    def create_account(self, payload, metadata, spec):
        book, _view, details = self._open(payload, metadata)
        spec = self._checked(create_spec, spec.get("name"), account_type=spec.get("account_type"),
                             parent_id=spec.get("parent_id"), code=spec.get("code", ""),
                             description=spec.get("description", ""), placeholder=spec.get("placeholder", False))
        codes = {a["code"] for a in details["accounts"] if a["code"]}
        identity = self._add(book, details, spec, spec["parent_id"], codes)
        return self._done(book, account_id=identity)

    def import_accounts(self, payload, metadata, specs):
        book, _view, details = self._open(payload, metadata)
        specs = self._checked(validate_import_specs, specs)
        codes = {a["code"] for a in details["accounts"] if a["code"]}
        created = []
        for spec in specs:
            parent = spec["parent_id"] if spec["parent_id"] is not None else created[spec["parent_row"]]
            node = book.account(parent)
            _require(node is not None, "Parent account does not exist in the book.")
            _require(_text(node, "act:type") == "ROOT"
                     or book.slot(node, "act:slots", "placeholder") == "true",
                     "An imported parent account must be a placeholder (group) account or top level.")
            created.append(self._add(book, details, spec, parent, codes))
        return self._done(book)

    def update_account(self, payload, metadata, account_id, changes):
        book, _view, details = self._open(payload, metadata)
        changes = self._checked(update_changes, changes)
        node = book.account(account_id)
        _require(node is not None, "Account to edit does not exist in the book.")
        _require(_text(node, "act:type") != "ROOT", "The top-level account cannot be edited.")
        used = account_id in self._split_accounts(book)
        if changes.get("code"):
            _require(not any(a["code"] == changes["code"] and a["id"] != account_id for a in details["accounts"]),
                     "An account with this code already exists.")
        if changes.get("account_type", _text(node, "act:type")) != _text(node, "act:type"):
            _require(not used, "Account type can change only while the account has no splits.")
        if "parent_id" in changes:
            parent = book.account(changes["parent_id"])
            _require(parent is not None, "The new parent account does not exist in the book.")
            _require(_text(parent, "act:type") == "ROOT"
                     or book.slot(parent, "act:slots", "placeholder") == "true",
                     "The new parent must be a placeholder (group) account or top level.")
            cursor = parent
            while cursor is not None:
                _require(_text(cursor, "act:id") != account_id,
                         "An account cannot be moved under itself or one of its children.")
                cursor = book.account(_text(cursor, "act:parent"))
            book.put(node, "act:parent", changes["parent_id"], _ACCOUNT_ORDER, type="guid")
        if changes.get("placeholder") is True and book.slot(node, "act:slots", "placeholder") != "true":
            _require(not used, "An account with postings cannot become a placeholder.")
        if "name" in changes:
            book.put(node, "act:name", changes["name"], _ACCOUNT_ORDER)
        for key, tag in (("code", "act:code"), ("description", "act:description")):
            if key in changes:
                book.put(node, tag, changes[key] or None, _ACCOUNT_ORDER)
        if "account_type" in changes:
            book.put(node, "act:type", changes["account_type"], _ACCOUNT_ORDER)
        if "placeholder" in changes:
            book.set_slot(node, "act:slots", "placeholder", "string",
                          "true" if changes["placeholder"] else None, _ACCOUNT_ORDER)
        return self._done(book, account_id=account_id)

    def _delete(self, book, account_id):
        node = book.account(account_id)
        _require(node is not None, "Account to delete does not exist in the book.")
        _require(_text(node, "act:type") != "ROOT", "The top-level account cannot be deleted.")
        _require(not any(_text(a, "act:parent") == account_id for a in book.accounts()),
                 "The account has child accounts; delete or move them first.")
        _require(account_id not in self._split_accounts(book),
                 "The account has postings; its splits cannot be deleted.")
        lots = _kid(node, "act:lots")
        _require(lots is None or not any(c.nodeType == c.ELEMENT_NODE for c in lots.childNodes),
                 "This account owns GnuCash lots. Delete it in GnuCash so the lots are handled safely.")
        references = book._preserved_references(account_id)
        _require(not references,
                 f"This account is used by preserved GnuCash records ({', '.join(references)}). Delete or change it "
                 "in GnuCash; nothing was changed.")
        book.book.removeChild(node)

    def delete_account(self, payload, metadata, account_id):
        book, _view, _details = self._open(payload, metadata)
        self._delete(book, account_id)
        return self._done(book, account_id=account_id)

    def merge_accounts(self, payload, metadata, source_id, target_id):
        book, _view, details = self._open(payload, metadata)
        self._checked(check_merge, {a["id"]: a for a in details["accounts"]}, source_id, target_id)
        for identity in (source_id, target_id):
            node = book.account(identity)
            lots = _kid(node, "act:lots") if node is not None else None
            _require(lots is None or not any(c.nodeType == c.ELEMENT_NODE for c in lots.childNodes),
                     "This account owns GnuCash lots. Merge it in GnuCash so the lots move with its postings.")
        references = book._preserved_references(source_id)
        _require(not references,
                 f"This account is used by preserved GnuCash records ({', '.join(references)}). Merge it in GnuCash; "
                 "nothing was changed.")
        for transaction in book.transactions():
            for split in book.splits(transaction):
                if _text(split, "split:account") == source_id:
                    _require(_kid(split, "split:lot") is None,
                             "A split on this account uses a GnuCash lot. Merge it in GnuCash so the lot moves safely.")
                    book.put(split, "split:account", target_id, _SPLIT_ORDER, type="guid")
        self._delete(book, source_id)
        return self._done(book, account_id=target_id)

    # --- transactions
    @staticmethod
    def _transaction(book, identity):
        node = next((t for t in book.transactions() if _text(t, "trn:id") == identity), None)
        _require(node is not None, "Transaction to change does not exist in the book.")
        return node

    @staticmethod
    def _require_unreconciled(book, node, override):
        _require(type(override) is bool, "Override flag must be a boolean.")
        _require(override or not any(_text(s, "split:reconciled-state") == "y" for s in book.splits(node)),
                 "The transaction touches a reconciled split; an explicit override is required.")

    def _write(self, book, view, node, posting):
        """Put a validated posting's date, description and splits into a transaction element."""
        _require(isinstance(posting, ValidatedPosting), "Posting requires a validated command.")
        _require(posting.company_id == view.company_id and posting.currency == view.currency,
                 "The posting belongs to another company.")
        accounts = {a.account_id: a for a in view.accounts}
        _require(len(posting.splits) >= 2 and sum(s.value_minor for s in posting.splits) == 0,
                 "A transaction must have at least two splits that balance.")
        day = posting.posted_on
        date_posted = _kid(node, "trn:date-posted")
        if date_posted is None:
            date_posted = book.element(node, "trn:date-posted")
        book.put(date_posted, "ts:date", f"{day.isoformat()} 10:59:00 +0000", ["ts:date"])
        book.put(node, "trn:description", posting.description, _TRN_ORDER)
        book.set_slot(node, "trn:slots", "date-posted", "gdate", day.isoformat(), _TRN_ORDER)
        holder = _kid(node, "trn:splits")
        if holder is None:
            holder = book.element(node, "trn:splits")
        while holder.firstChild:
            holder.removeChild(holder.firstChild)
        for item in posting.splits:
            account = accounts.get(item.account_id)
            _require(account is not None and not account.placeholder and account.account_type != "ROOT",
                     "A split needs an account that can be posted to.")
            split = book.element(holder, "trn:split")
            book.element(split, "split:id", _new_guid(), type="guid")
            if item.memo:
                book.element(split, "split:memo", item.memo)
            book.element(split, "split:reconciled-state", "n")
            amount = f"{item.value_minor}/{posting.fraction}"
            book.element(split, "split:value", amount)
            book.element(split, "split:quantity", amount)
            book.element(split, "split:account", item.account_id, type="guid")

    def post(self, payload, metadata, posting):
        book, view, _details = self._open(payload, metadata)
        node = book.element(book.book, "gnc:transaction", version="2.0.0")
        identity = _new_guid()
        book.element(node, "trn:id", identity, type="guid")
        currency = book.element(node, "trn:currency")
        book.element(currency, "cmdty:space", "CURRENCY")
        book.element(currency, "cmdty:id", view.currency)
        entered = book.element(node, "trn:date-entered")
        book.element(entered, "ts:date", datetime.now(timezone.utc).strftime(_STAMP))
        self._write(book, view, node, posting)
        return self._done(book, transaction_id=identity)

    @staticmethod
    def _protected_transaction(node):
        """Describe GnuCash details that rewriting this transaction's splits would drop, or ""."""
        for child in node.childNodes:
            if child.nodeType == child.ELEMENT_NODE and child.tagName not in _TRANSACTION_TAGS:
                return child.tagName
        for split in _kids(_kid(node, "trn:splits"), "trn:split") if _kid(node, "trn:splits") else []:
            if _kid(split, "split:lot") is not None:
                return "a split lot"
            for child in split.childNodes:
                if child.nodeType != child.ELEMENT_NODE:
                    continue
                if child.tagName == "split:slots" and any(c.nodeType == c.ELEMENT_NODE for c in child.childNodes):
                    return "split slots"
                if child.tagName not in _SPLIT_TAGS:
                    return child.tagName
        return ""

    def edit_transaction(self, payload, metadata, transaction_id, posting, *, override_reconciled):
        book, view, _details = self._open(payload, metadata)
        node = self._transaction(book, transaction_id)
        self._require_unreconciled(book, node, override_reconciled)
        protected = self._protected_transaction(node)
        _require(not protected,
                 f"This transaction holds GnuCash {protected} data that the browser edition cannot rewrite safely. "
                 "It can be read and deleted here, or edited in GnuCash. Nothing was changed.")
        self._write(book, view, node, posting)
        return self._done(book, transaction_id=transaction_id)

    def delete_transaction(self, payload, metadata, transaction_id, *, override_reconciled):
        book, _view, _details = self._open(payload, metadata)
        node = self._transaction(book, transaction_id)
        self._require_unreconciled(book, node, override_reconciled)
        references = book._preserved_references(transaction_id, ("gnc:transaction",))
        _require(not references,
                 f"This transaction is used by preserved GnuCash records ({', '.join(references)}). Delete it in "
                 "GnuCash; nothing was changed.")
        book.book.removeChild(node)
        return self._done(book, transaction_id=transaction_id)

    def reconcile(self, payload, metadata, *, account_id, split_ids, statement_date, beginning, ending):
        book, _view, _details = self._open(payload, metadata)
        ids = list(split_ids)
        _require(book.account(account_id) is not None, "Reconcile account does not exist in the book.")
        _require(ids and len(set(ids)) == len(ids), "Reconcile needs unique split identities.")
        statement = self._checked(date.fromisoformat, statement_date)
        wanted = {_text(s, "split:id"): s for t in book.transactions() for s in book.splits(t)
                  if _text(s, "split:account") == account_id and _text(s, "split:id") in ids}
        _require(set(wanted) == set(ids), "A reconcile split does not belong to this account.")
        items = []
        for identity in ids:
            split = wanted[identity]
            value = book._money(_text(split, "split:value"))
            items.append(Item(identity, Decimal(value.numerator) / Decimal(value.denominator)))
            if _text(split, "split:reconciled-state") == "y":
                _require(_text(_kid(split, "split:reconcile-date"), "ts:date")[:10] == statement.isoformat(),
                         "A split is already reconciled on another date.")
        outcome = self._checked(reconcile_statement, Decimal(beginning), Decimal(ending), items)
        _require(outcome.balanced, "Statement does not tie: reconcile refused.")
        for split in wanted.values():
            if _text(split, "split:reconciled-state") == "y":
                continue
            book.put(split, "split:reconciled-state", "y", _SPLIT_ORDER)
            holder = _kid(split, "split:reconcile-date")
            if holder is None:
                holder = book.element(split, "split:reconcile-date", before=_kid(split, "split:value"))
            book.put(holder, "ts:date", f"{statement.isoformat()} 12:00:00 +0000", ["ts:date"])
        return self._done(book, account_id=account_id)
