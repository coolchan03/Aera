"""One native operation per process. Never used as an independent ledger."""
from datetime import date, datetime, timezone
from decimal import Decimal
from fractions import Fraction
import gzip
import json
import os
from pathlib import Path
import re
import sys

# Running this file directly must still import the same command validator used
# by the service, even when the native interpreter has a separate site-packages.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aera.account_changes import (EDITABLE_TYPES, account_identity as checked_account_identity, create_spec,
                                  update_changes, validate_import_specs)
from aera.account_merge import check_merge
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.validation import validate_posting
from aera.reconciliation import Item, reconcile as reconcile_statement

class RuntimeUnavailable(RuntimeError):
    pass

class NativeInvariantError(RuntimeError):
    pass

def require(condition, message):
    if not condition:
        raise NativeInvariantError(message)

def runtime(request):
    # Keep the directory handles alive until process exit on Windows.
    handles = []
    if hasattr(os, "add_dll_directory"):
        for folder in [str(Path(sys.executable).parent), *request.get("dll_paths", ())]:
            if Path(folder).is_dir():
                handles.append(os.add_dll_directory(folder))
    try:
        import gnucash as gnc
        from gnucash import _sw_core_utils
        version = _sw_core_utils.gnc_version()
        revision = _sw_core_utils.gnc_vcs_rev()
        build_id = _sw_core_utils.gnc_build_id()
    except (ImportError, AttributeError, OSError) as error:
        raise RuntimeUnavailable("The interpreter cannot load the required GnuCash Python bindings.") from error
    if version != request["expected_version"]:
        raise RuntimeUnavailable("Unsupported GnuCash version; this adapter requires pinned GnuCash 5.17.")
    matching_hash = (isinstance(revision, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", revision)
                     and request["expected_revision"].startswith(revision.lower()))
    if revision != request["expected_version"] and not matching_hash:
        raise RuntimeUnavailable("GnuCash source revision does not match the pinned adapter revision.")
    return gnc, {"name": "GnuCash", "version": version, "revision": revision,
                 "build_id": build_id}, handles

def guid(entity):
    value = entity.GetGUID().to_string()
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) and value != "0" * 32,
            "Native entity has an invalid identity.")
    return value

def dangling_split_accounts(book_path):
    """Split account references in the saved XML that have no account in the file.

    Checked before GnuCash opens the file: its loader silently repairs such a split
    by creating an Orphan-USD account, which would otherwise look valid afterwards."""
    data = Path(book_path).read_bytes()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    refs = set(re.findall(rb'<split:account type="guid">([0-9a-f]{32})</split:account>', data))
    ids = set(re.findall(rb'<act:id type="guid">([0-9a-f]{32})</act:id>', data))
    return refs - ids

def numeric(value):
    require(value.check() == 0, "Native engine returned an invalid exact numeric.")
    num, denom = value.num(), value.denom()
    require(type(num) is int and type(denom) is int and denom > 0,
            "Native numeric denominator is invalid.")
    return {"num": num, "denom": denom}

def fraction(value):
    raw = numeric(value)
    return Fraction(raw["num"], raw["denom"])

def account_types(gnc):
    names = ("ROOT", "BANK", "CASH", "ASSET", "LIABILITY", "CREDIT", "EQUITY",
             "INCOME", "EXPENSE", "RECEIVABLE", "PAYABLE", "STOCK", "MUTUAL", "TRADING")
    return {getattr(gnc, "ACCT_TYPE_" + name): name for name in names}

def transaction_data(transaction, policy):
    currency = transaction.GetCurrency()
    require(currency is not None, "A native transaction has no currency.")
    # Transaction denomination is separate from each account's commodity.
    require(currency.get_namespace() == "CURRENCY"
            and currency.get_mnemonic() == policy["currency"]
            and currency.get_fraction() == policy["fraction"],
            "Unsupported native transaction currency or precision.")
    splits = []
    for split in transaction.GetSplitList():
        account = split.GetAccount()
        require(account is not None, "A native split has no account.")
        require(split.GetLot() is None, "Native lot transactions are unsupported by this journal version.")
        splits.append({"id": guid(split), "account_id": guid(account),
                       "value": numeric(split.GetValue()), "amount": numeric(split.GetAmount()),
                       "memo": split.GetMemo(), "action": split.GetAction(),
                       "reconcile": split.GetReconcile(),
                       "reconciled_at": split.GetDateReconciled().isoformat()})
    # Follow the pinned binding's upstream date test: convert its naive local
    # datetime back to UTC before taking the date. SetDate stores a neutral
    # intra-day timestamp; taking the local date can shift across timezones.
    # If a platform cannot convert an extreme date, fail closed before saving.
    posted_on = transaction.GetDate().astimezone(timezone.utc).date().isoformat()
    return {"id": guid(transaction), "posted_on": posted_on,
            "entered_at": transaction.GetDateEntered().isoformat(),
            "currency": currency.get_mnemonic(), "description": transaction.GetDescription(),
            "number": transaction.GetNum(), "notes": transaction.GetNotes(),
            "read_only": transaction.GetReadOnly(), "closing": bool(transaction.GetIsClosingTxn()),
            "type": transaction.GetTxnType(),
            "splits": sorted(splits, key=lambda s: s["id"])}

def state(gnc, book, metadata):
    require(not book.use_trading_accounts(), "Native trading books are unsupported by this journal version.")
    root = book.get_root_account()
    require(root is not None, "The native book has no root account.")
    require(root.GetDescription() == "Aera company " + metadata["company_id"],
            "Native company identity does not match its envelope.")
    kinds = account_types(gnc)
    all_accounts = [root, *root.get_descendants()]
    views, details, balances, objects = [], [], {}, {}
    for account in all_accounts:
        identity = guid(account)
        require(identity not in objects, "Duplicate native account identity.")
        commodity = account.GetCommodity()
        require(commodity is not None, "A native account has no commodity.")
        name = commodity.get_mnemonic()
        require(commodity.get_namespace() == "CURRENCY", "Unsupported native account commodity.")
        # ROOT is structural, but Aera assigns it the same native currency.
        # Use the effective SCU; the internal SCUi field can legitimately be 0.
        require(name == metadata["currency"]
                and commodity.get_fraction() == metadata["fraction"]
                and account.GetCommoditySCU() == metadata["fraction"],
                "Unsupported native account currency or precision.")
        kind = kinds.get(account.GetType(), "UNSUPPORTED")
        parent = account.get_parent()
        views.append({"account_id": identity, "company_id": metadata["company_id"],
                      "currency": name, "fraction": account.GetCommoditySCU(),
                      "account_type": kind, "placeholder": bool(account.GetPlaceholder()),
                      "inactive": False})
        details.append({"id": identity, "name": account.GetName(), "code": account.GetCode(),
                        "description": account.GetDescription(), "type": kind,
                        "parent_id": guid(parent) if parent is not None else None,
                        "currency": name, "fraction": account.GetCommoditySCU(),
                        "placeholder": bool(account.GetPlaceholder()), "hidden": bool(account.GetHidden())})
        balances[identity] = numeric(account.GetBalance())
        objects[identity] = account
    require(len(objects) == len(all_accounts), "Native account catalogue is not unique.")
    query = gnc.Query()
    try:
        query.search_for("Trans")
        query.set_book(book)
        transactions = [transaction_data(gnc.Transaction(instance=item), metadata) for item in query.run()]
    finally:
        query.destroy()
    transactions.sort(key=lambda t: t["id"])
    require(len({t["id"] for t in transactions}) == len(transactions),
            "Duplicate native transaction identity.")
    for transaction in transactions:
        require(len(transaction["splits"]) >= 2, "A native transaction has insufficient splits.")
        require(transaction["currency"] == metadata["currency"], "Unsupported native transaction currency.")
        total = Fraction(0)
        for split in transaction["splits"]:
            require(split["account_id"] in objects, "A native split refers to an orphan account.")
            value = Fraction(split["value"]["num"], split["value"]["denom"])
            amount = Fraction(split["amount"]["num"], split["amount"]["denom"])
            require(value == amount, "Unsupported multicurrency native split.")
            total += value
        require(total == 0, "A native transaction is unbalanced.")
    return {"company_id": metadata["company_id"], "currency": metadata["currency"],
            "fraction": metadata["fraction"], "accounts": sorted(views, key=lambda a: a["account_id"])}, {
                "accounts": sorted(details, key=lambda a: a["id"]),
                "transactions": transactions, "balances": balances}, objects

def make_accounts(gnc, book, metadata, template):
    currency = book.get_table().lookup("CURRENCY", metadata["currency"])
    require(currency is not None, "Requested native currency is unavailable.")
    require(currency.get_fraction() == metadata["fraction"], "Native currency precision differs.")
    root = book.get_root_account()
    if root is None:
        root = gnc.Account(book)
        root.SetType(gnc.ACCT_TYPE_ROOT)
        book.set_root_account(root)
    root.BeginEdit()
    root.SetName(metadata["name"])
    root.SetDescription("Aera company " + metadata["company_id"])
    root.SetCommodity(currency)
    root.SetPlaceholder(True)
    root.CommitEdit()
    by_code = {}
    for item in template:
        require(item["code"] not in by_code, "Duplicate template account code.")
        parent = root if item["parent_code"] is None else by_code.get(item["parent_code"])
        require(parent is not None, "Template parent must precede its child.")
        account = gnc.Account(book)
        account.BeginEdit()
        account.SetName(item["name"])
        account.SetCode(item["code"])
        account.SetType(getattr(gnc, "ACCT_TYPE_" + item["account_type"]))
        account.SetCommodity(currency)
        account.SetCommoditySCU(metadata["fraction"])
        account.SetPlaceholder(item["placeholder"])
        parent.append_child(account)
        account.CommitEdit()
        by_code[item["code"]] = account

def create_account(gnc, session, metadata, spec, objects, before):
    """Create one account under an existing parent. The spec is already validated by aera.account_changes."""
    require(spec["account_type"] in EDITABLE_TYPES, "Unsupported account type for creation.")
    parent = objects.get(spec["parent_id"])
    require(parent is not None, "Parent account does not exist in the native book.")
    require(parent.GetType() != gnc.ACCT_TYPE_TRADING, "Native trading accounts are unsupported.")
    if spec["code"]:
        require(not any(a["code"] == spec["code"] for a in before["accounts"]),
                "An account with this code already exists.")
    currency = session.book.get_table().lookup("CURRENCY", metadata["currency"])
    require(currency is not None, "Requested native currency is unavailable.")
    account = gnc.Account(session.book)
    account.BeginEdit()
    account.SetName(spec["name"])
    account.SetCode(spec["code"])
    account.SetDescription(spec["description"])
    account.SetType(getattr(gnc, "ACCT_TYPE_" + spec["account_type"]))
    account.SetCommodity(currency)
    account.SetCommoditySCU(metadata["fraction"])
    account.SetPlaceholder(spec["placeholder"])
    parent.append_child(account)
    account.CommitEdit()
    session.raise_backend_errors("CommitEdit")
    return guid(account)

def update_account(gnc, session, objects, account_id, changes, before):
    """Edit name, code, description, type, parent or placeholder. A type change needs an account with no
    splits. A new parent must be a placeholder (group) account or the top level and must not be the account
    itself or one of its descendants. An account with postings cannot become a placeholder."""
    account = objects.get(account_id)
    require(account is not None, "Account to edit does not exist in the native book.")
    require(account.GetType() != gnc.ACCT_TYPE_ROOT, "The native root account cannot be edited.")
    if "code" in changes and changes["code"]:
        require(not any(a["code"] == changes["code"] and a["id"] != account_id for a in before["accounts"]),
                "An account with this code already exists.")
    if "account_type" in changes:
        current = next(a["type"] for a in before["accounts"] if a["id"] == account_id)
        if changes["account_type"] != current:
            require(not account.GetSplitList(), "Account type can change only while the account has no splits.")
    old_parent = account.get_parent()
    old_parent_id = guid(old_parent) if old_parent is not None else None
    new_parent = None
    if "parent_id" in changes:
        new_parent = objects.get(changes["parent_id"])
        require(new_parent is not None, "The new parent account does not exist in the native book.")
        require(new_parent.GetType() != gnc.ACCT_TYPE_TRADING, "Native trading accounts are unsupported.")
        require(new_parent.GetType() == gnc.ACCT_TYPE_ROOT or bool(new_parent.GetPlaceholder()),
                "The new parent must be a placeholder (group) account or top level.")
        cursor = new_parent
        while cursor is not None:
            require(guid(cursor) != account_id, "An account cannot be moved under itself or one of its children.")
            cursor = cursor.get_parent()
        if changes["parent_id"] == old_parent_id:
            new_parent = None
    if changes.get("placeholder") is True and not account.GetPlaceholder():
        require(not account.GetSplitList(), "An account with postings cannot become a placeholder.")
    account.BeginEdit()
    if "name" in changes:
        account.SetName(changes["name"])
    if "code" in changes:
        account.SetCode(changes["code"])
    if "description" in changes:
        account.SetDescription(changes["description"])
    if "account_type" in changes:
        account.SetType(getattr(gnc, "ACCT_TYPE_" + changes["account_type"]))
    if "placeholder" in changes:
        account.SetPlaceholder(changes["placeholder"])
    if new_parent is not None:
        new_parent.append_child(account)
    account.CommitEdit()
    session.raise_backend_errors("CommitEdit")
    return account_id

def delete_account(gnc, session, objects, account_id, before):
    """Delete one account with no child accounts and no splits. Refused for the root account."""
    account = objects.get(account_id)
    require(account is not None, "Account to delete does not exist in the native book.")
    require(account.GetType() != gnc.ACCT_TYPE_ROOT, "The native root account cannot be deleted.")
    require(not any(a["parent_id"] == account_id for a in before["accounts"]),
            "The account has child accounts; delete or move them first.")
    require(not account.GetSplitList(), "The account has postings; its splits cannot be deleted.")
    account.BeginEdit()
    destroy = getattr(account, "Destroy", None)
    if destroy is None:
        # Older bindings do not wrap xaccAccountDestroy as a method; call the wrapped function.
        from gnucash import gnucash_core_c
        gnucash_core_c.xaccAccountDestroy(account.get_instance())
    else:
        destroy()
    session.raise_backend_errors("Destroy")

def merge_accounts(gnc, session, objects, source_id, target_id, before):
    """Move every split of source to target with GnuCash's own function, then delete source."""
    check_merge({a["id"]: a for a in before["accounts"]}, source_id, target_id)
    from gnucash import gnucash_core_c
    gnucash_core_c.xaccAccountMoveAllSplits(objects[source_id].get_instance(), objects[target_id].get_instance())
    session.raise_backend_errors("MoveAllSplits")
    delete_account(gnc, session, objects, source_id, before)

def require_merge_only(before, after, source, target):
    """Only the source account is gone and only the splits' account changed."""
    require([a for a in before["accounts"] if a["id"] != source] == after["accounts"],
            "Native merge changed another account.")
    moved = [dict(t, splits=[dict(s, account_id=target if s["account_id"] == source else s["account_id"])
                             for s in t["splits"]]) for t in before["transactions"]]
    require(moved == after["transactions"], "Native merge changed more than the account of the moved splits.")

def import_accounts(gnc, session, metadata, specs, objects, before):
    """Create all accounts of a chart import in one native edit. Returns the new account ids in row
    order. Each spec has parent_id (existing account) or parent_row (earlier imported row)."""
    currency = session.book.get_table().lookup("CURRENCY", metadata["currency"])
    require(currency is not None, "Requested native currency is unavailable.")
    existing_codes = {a["code"] for a in before["accounts"] if a["code"]}
    seen_codes = set()
    created_objects = []
    created_ids = []
    for spec in specs:
        require(spec["account_type"] in EDITABLE_TYPES, "Unsupported account type for creation.")
        if spec["code"]:
            require(spec["code"] not in existing_codes and spec["code"] not in seen_codes,
                    "An account with this code already exists.")
            seen_codes.add(spec["code"])
        parent = (objects.get(spec["parent_id"]) if spec["parent_id"] is not None
                  else created_objects[spec["parent_row"]])
        require(parent is not None, "Parent account does not exist in the native book.")
        require(parent.GetType() != gnc.ACCT_TYPE_TRADING, "Native trading accounts are unsupported.")
        require(parent.GetType() == gnc.ACCT_TYPE_ROOT or bool(parent.GetPlaceholder()),
                "An imported parent account must be a placeholder (group) account or top level.")
        account = gnc.Account(session.book)
        account.BeginEdit()
        account.SetName(spec["name"])
        account.SetCode(spec["code"])
        account.SetDescription(spec["description"])
        account.SetType(getattr(gnc, "ACCT_TYPE_" + spec["account_type"]))
        account.SetCommodity(currency)
        account.SetCommoditySCU(metadata["fraction"])
        account.SetPlaceholder(spec["placeholder"])
        parent.append_child(account)
        account.CommitEdit()
        created_objects.append(account)
        created_ids.append(guid(account))
    session.raise_backend_errors("CommitEdit")
    return created_ids

def check_new_transaction(transaction, posting, expected):
    actual = transaction_data(transaction, posting)
    require(actual["description"] == posting["description"]
            and actual["posted_on"] == posting["posted_on"]
            and actual["currency"] == posting["currency"],
            "Native transaction fields differ from the validated command.")
    require({s["id"] for s in actual["splits"]} == set(expected),
            "Native engine added, removed, or duplicated a split.")
    require(len(actual["splits"]) == len(expected), "Native split count differs.")
    total = Fraction(0)
    for split in actual["splits"]:
        intended = expected[split["id"]]
        amount = Fraction(intended["value_minor"], posting["fraction"])
        require(split["account_id"] == intended["account_id"] and split["memo"] == intended["memo"],
                "Native split account or memo differs from the command.")
        require(Fraction(split["value"]["num"], split["value"]["denom"]) == amount
                and Fraction(split["amount"]["num"], split["amount"]["denom"]) == amount,
                "Native engine rounded or changed a split amount.")
        total += amount
    require(total == 0 and fraction(transaction.GetImbalanceValue()) == 0,
            "Native transaction is not exactly balanced.")
    return actual

def canonical_posting(posting, book_view, metadata):
    """Re-run the central validator on a posting received at the process boundary.
    ValidatedPosting is constructible Python data, so the check is repeated here."""
    require(posting["currency"] == metadata["currency"] == "USD"
            and posting["fraction"] == metadata["fraction"] == 100, "Unsupported posting currency.")
    splits = []
    for item in posting["splits"]:
        units = item["value_minor"]
        require(type(units) is int, "Native split value must be an exact integer.")
        whole, cents = divmod(abs(units), 100)
        decimal = ("-" if units < 0 else "") + str(whole) + "." + format(cents, "02d")
        splits.append(SplitInput(item["account_id"], decimal, item["memo"]))
    command = PostingCommand(posting["command_id"], posting["company_id"], posting["posted_on"],
                             posting["currency"], posting["description"], tuple(splits), posting["kind"])
    native_book = BookView(book_view["company_id"], book_view["currency"], book_view["fraction"],
                           tuple(AccountView(**item) for item in book_view["accounts"]))
    checked = validate_posting(command, native_book)
    require(checked.as_dict() == posting, "Native request differs from the canonical validated command.")
    return checked

def post(gnc, session, metadata, posting, book_view, objects):
    checked = canonical_posting(posting, book_view, metadata)
    when = checked.posted_on
    transaction = gnc.Transaction(session.book)
    transaction.BeginEdit()
    expected = {}
    try:
        currency = session.book.get_table().lookup("CURRENCY", posting["currency"])
        transaction.SetCurrency(currency)
        transaction.SetDate(when.day, when.month, when.year)
        transaction.SetDateEnteredSecs(datetime.now())
        transaction.SetDescription(posting["description"])
        for item in posting["splits"]:
            split = gnc.Split(session.book)
            split.SetParent(transaction)
            split.SetAccount(objects[item["account_id"]])
            split.SetMemo(item["memo"])
            value = gnc.GncNumeric(item["value_minor"], posting["fraction"])
            require(value.check() == 0, "Invalid native numeric before mutation.")
            split.SetAmount(value)
            split.SetValue(value)
            expected[guid(split)] = item
        check_new_transaction(transaction, posting, expected)
        identity = guid(transaction)
        transaction.CommitEdit()
        session.raise_backend_errors("CommitEdit")
        require(not transaction.IsOpen(), "Native transaction edit did not close.")
        check_new_transaction(transaction, posting, expected)
        return identity
    except BaseException:
        # This whole staging book is discarded. Native rollback can leave scrub
        # side effects, so it is never used as the authoritative recovery boundary.
        if transaction.IsOpen():
            transaction.RollbackEdit()
        raise

def native_transaction(gnc, book, identity):
    query = gnc.Query()
    try:
        query.search_for("Trans")
        query.set_book(book)
        found = [gnc.Transaction(instance=item) for item in query.run()]
    finally:
        query.destroy()
    matches = [t for t in found if guid(t) == identity]
    require(len(matches) == 1, "Transaction to change does not exist in the native book.")
    return matches[0]

def require_not_reconciled_unless(before_transactions, identity, override):
    """A transaction with any reconciled split needs an explicit override. Returns whether one was touched."""
    old = {t["id"]: t for t in before_transactions}
    require(identity in old, "Transaction to change does not exist in the native book.")
    touched = any(s["reconcile"] == "y" for s in old[identity]["splits"])
    require(override or not touched,
            "The transaction touches a reconciled split; an explicit override is required.")
    return touched

def edit_transaction(gnc, session, objects, before, identity, posting, override):
    """Replace the description, date and splits of one posted transaction. The transaction identity is kept."""
    require_not_reconciled_unless(before["transactions"], identity, override)
    transaction = native_transaction(gnc, session.book, identity)
    when = date.fromisoformat(posting["posted_on"])
    transaction.BeginEdit()
    expected = {}
    try:
        transaction.SetDate(when.day, when.month, when.year)
        transaction.SetDescription(posting["description"])
        for split in list(transaction.GetSplitList()):
            split.Destroy()
        for item in posting["splits"]:
            split = gnc.Split(session.book)
            split.SetParent(transaction)
            split.SetAccount(objects[item["account_id"]])
            split.SetMemo(item["memo"])
            value = gnc.GncNumeric(item["value_minor"], posting["fraction"])
            require(value.check() == 0, "Invalid native numeric before mutation.")
            split.SetAmount(value)
            split.SetValue(value)
            expected[guid(split)] = item
        transaction.CommitEdit()
        session.raise_backend_errors("CommitEdit")
        require(not transaction.IsOpen(), "Native transaction edit did not close.")
        check_new_transaction(transaction, posting, expected)
    except BaseException:
        if transaction.IsOpen():
            transaction.RollbackEdit()
        raise

def delete_transaction(gnc, session, before, identity, override):
    require_not_reconciled_unless(before["transactions"], identity, override)
    transaction = native_transaction(gnc, session.book, identity)
    transaction.BeginEdit()
    transaction.Destroy()
    transaction.CommitEdit()
    session.raise_backend_errors("CommitEdit")

def require_transaction_edit(before, after, target, posting):
    """Read-back: the target has the requested fields; every other transaction and account is unchanged."""
    require(after["accounts"] == before["accounts"], "Native edit changed the account catalogue.")
    old = {t["id"]: t for t in before["transactions"]}
    new = {t["id"]: t for t in after["transactions"]}
    require(set(new) == set(old), "Native edit changed the transaction identity set.")
    for key, value in old.items():
        if key != target:
            require(new[key] == value, "Native edit modified another transaction.")
    changed = new[target]
    require(changed["description"] == posting["description"] and changed["posted_on"] == posting["posted_on"]
            and changed["currency"] == posting["currency"], "Native read-back differs from the requested edit.")

def require_transaction_delete(before, after, target):
    require(after["accounts"] == before["accounts"], "Native delete changed the account catalogue.")
    old = {t["id"]: t for t in before["transactions"]}
    new = {t["id"]: t for t in after["transactions"]}
    require(target in old and target not in new and set(new) == set(old) - {target},
            "Native read-back still contains the deleted transaction or lost another one.")
    for key, value in new.items():
        require(value == old[key], "Native delete modified another transaction.")

def transaction_identity_or_fail(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) and value != "0" * 32,
            "Transaction identity must be a 32-character hexadecimal GUID.")
    return value

def reconcile_splits(gnc, session, objects, before, account_id, request):
    """Set reconcile flag 'y' and the reconciled date on the named splits of one account. Refused unless the
    statement ties exactly. A split already reconciled on the same date is left as it is (idempotent)."""
    require(account_id in objects, "Reconcile account does not exist in the native book.")
    account = objects[account_id]
    require(isinstance(request, dict) and set(request) == {"split_ids", "statement_date", "beginning", "ending"},
            "Invalid reconcile request.")
    ids = request["split_ids"]
    require(isinstance(ids, list) and ids and len(set(ids)) == len(ids), "Reconcile needs unique split identities.")
    statement = date.fromisoformat(request["statement_date"])
    wanted = {guid(split): split for split in account.GetSplitList() if guid(split) in ids}
    require(set(wanted) == set(ids), "A reconcile split does not belong to this account.")
    items = []
    for split_id in ids:
        split = wanted[split_id]
        value = fraction(split.GetValue())
        items.append(Item(split_id, Decimal(value.numerator) / Decimal(value.denominator)))
        if split.GetReconcile() == "y":
            require(split.GetDateReconciled().date() == statement,
                    "A split is already reconciled on another date.")
    outcome = reconcile_statement(Decimal(request["beginning"]), Decimal(request["ending"]), items)
    require(outcome.balanced, "Statement does not tie: native reconcile refused.")
    pending = [split for split in wanted.values() if split.GetReconcile() != "y"]
    when = int(datetime(statement.year, statement.month, statement.day, 12, tzinfo=timezone.utc).timestamp())
    for split in pending:
        transaction = split.GetParent()
        transaction.BeginEdit()
        split.SetReconcile("y")
        split.SetDateReconciledSecs(when)
        transaction.CommitEdit()
        session.raise_backend_errors("CommitEdit")

def unreconcile_splits(gnc, session, objects, account_id, request):
    """Set reconcile flag 'n' on the named splits of one account."""
    require(account_id in objects, "Reconcile account does not exist in the native book.")
    require(isinstance(request, dict) and set(request) == {"split_ids"}, "Invalid unreconcile request.")
    ids = request["split_ids"]
    require(isinstance(ids, list) and ids and len(set(ids)) == len(ids), "Unreconcile needs unique splits.")
    wanted = {guid(split): split for split in objects[account_id].GetSplitList() if guid(split) in ids}
    require(set(wanted) == set(ids), "A split to unreconcile does not belong to this account.")
    for split in wanted.values():
        transaction = split.GetParent()
        transaction.BeginEdit()
        split.SetReconcile("n")
        transaction.CommitEdit()
        session.raise_backend_errors("CommitEdit")

def require_unreconcile_only(before, after, request):
    """Read-back: only the reconcile flag (and its date) of the named splits changed."""
    require(after["accounts"] == before["accounts"], "Native unreconcile changed the account catalogue.")
    require(after["balances"] == before["balances"], "Native unreconcile changed a balance.")
    old = {t["id"]: t for t in before["transactions"]}
    new = {t["id"]: t for t in after["transactions"]}
    require(set(old) == set(new), "Native unreconcile changed the transaction identity set.")
    targets, seen = set(request["split_ids"]), set()
    for key, transaction in old.items():
        changed = new[key]
        require([s["id"] for s in transaction["splits"]] == [s["id"] for s in changed["splits"]],
                "Native unreconcile changed split identities.")
        for old_split, new_split in zip(transaction["splits"], changed["splits"]):
            if new_split["id"] in targets:
                seen.add(new_split["id"])
                require(new_split["reconcile"] == "n", "Native read-back still shows the split reconciled.")
                comparable = dict(new_split, reconcile=old_split["reconcile"],
                                  reconciled_at=old_split["reconciled_at"])
                require(comparable == old_split, "Native unreconcile changed more than the flag.")
            else:
                require(new_split == old_split, "Native unreconcile modified an unrelated split.")
        base = {k: v for k, v in changed.items() if k != "splits"}
        require(base == {k: v for k, v in transaction.items() if k != "splits"},
                "Native unreconcile changed transaction fields.")
    require(seen == targets, "Native read-back is missing a split.")

def require_reconcile_only(before, after, request):
    """Read-back: the named splits are reconciled on the statement date; nothing else changed."""
    require(after["accounts"] == before["accounts"], "Native reconcile changed the account catalogue.")
    require(after["balances"] == before["balances"], "Native reconcile changed a balance.")
    old = {t["id"]: t for t in before["transactions"]}
    new = {t["id"]: t for t in after["transactions"]}
    require(set(old) == set(new), "Native reconcile changed the transaction identity set.")
    targets = set(request["split_ids"])
    seen = set()
    for key, transaction in old.items():
        changed = new[key]
        require([s["id"] for s in transaction["splits"]] == [s["id"] for s in changed["splits"]],
                "Native reconcile changed split identities.")
        for old_split, new_split in zip(transaction["splits"], changed["splits"]):
            if new_split["id"] in targets:
                seen.add(new_split["id"])
                require(new_split["reconcile"] == "y"
                        and new_split["reconciled_at"].startswith(request["statement_date"]),
                        "Native read-back does not show the reconciled split.")
                comparable = dict(new_split, reconcile=old_split["reconcile"],
                                  reconciled_at=old_split["reconciled_at"])
                require(comparable == old_split, "Native reconcile changed more than the flag and date.")
            else:
                require(new_split == old_split, "Native reconcile modified an unrelated split.")
        base = {k: v for k, v in changed.items() if k != "splits"}
        require(base == {k: v for k, v in transaction.items() if k != "splits"},
                "Native reconcile changed transaction fields.")
    require(seen == targets, "Native read-back is missing a reconciled split.")

def execute(request):
    gnc, version, dll_handles = runtime(request)
    metadata = request["metadata"]
    require(metadata["currency"] == "USD" and metadata["fraction"] == 100,
            "This native foundation supports USD companies only.")
    path = Path(request["book_path"]).resolve()
    # Native URI parsing does not percent-decode Windows paths. Preserve spaces.
    uri = "xml:///" + path.as_posix().lstrip("/")
    if request["operation"] != "create":
        require(not dangling_split_accounts(path), "A native split refers to an orphan account.")
    mode = gnc.SessionOpenMode.SESSION_NEW_STORE if request["operation"] == "create" else gnc.SessionOpenMode.SESSION_NORMAL_OPEN
    session = None
    try:
        # The constructor cleans itself up on backend errors; assignment only
        # occurs after success, avoiding a second destroy on constructor failure.
        session = gnc.Session(uri, mode)
        if request["operation"] == "create":
            make_accounts(gnc, session.book, metadata, request["template"])
        book_view, before, objects = state(gnc, session.book, metadata)
        identity = None
        account_identity = None
        if request["operation"] == "create_account":
            raw = request["account"]
            require(isinstance(raw, dict) and set(raw) <= {"name", "code", "description", "account_type",
                    "parent_id", "placeholder"}, "Invalid account request.")
            spec = create_spec(raw.get("name"), account_type=raw.get("account_type"),
                               parent_id=raw.get("parent_id"), code=raw.get("code", ""),
                               description=raw.get("description", ""),
                               placeholder=raw.get("placeholder", False))
            account_identity = create_account(gnc, session, metadata, spec, objects, before)
            book_view, after, _ = state(gnc, session.book, metadata)
            _require_only_account_changed(before, after, account_identity, created=True)
            _require_account_fields(after, account_identity, {
                "name": spec["name"], "code": spec["code"], "description": spec["description"],
                "type": spec["account_type"], "parent_id": spec["parent_id"],
                "placeholder": spec["placeholder"]})
            details = after
        elif request["operation"] == "update_account":
            account_identity = account_identity_or_fail(request["account_id"])
            changes = update_changes(request["changes"])
            update_account(gnc, session, objects, account_identity, changes, before)
            book_view, after, _ = state(gnc, session.book, metadata)
            _require_only_account_changed(before, after, account_identity, created=False)
            _require_account_fields(after, account_identity, {
                ("type" if k == "account_type" else k): v for k, v in changes.items()})
            details = after
        elif request["operation"] == "delete_account":
            account_identity = account_identity_or_fail(request["account_id"])
            delete_account(gnc, session, objects, account_identity, before)
            book_view, after, _ = state(gnc, session.book, metadata)
            _require_only_account_removed(before, after, account_identity)
            details = after
        elif request["operation"] == "merge_accounts":
            source = account_identity_or_fail(request["source_id"])
            account_identity = account_identity_or_fail(request["target_id"])
            merge_accounts(gnc, session, objects, source, account_identity, before)
            book_view, after, _ = state(gnc, session.book, metadata)
            require_merge_only(before, after, source, account_identity)
            details = after
        elif request["operation"] == "import_accounts":
            raw = request["accounts"]
            require(isinstance(raw, list), "Invalid chart import request.")
            specs = validate_import_specs(raw)
            created_ids = import_accounts(gnc, session, metadata, specs, objects, before)
            book_view, after, _ = state(gnc, session.book, metadata)
            _require_imported_accounts(before, after, created_ids, specs)
            details = after
        elif request["operation"] == "post":
            identity = post(gnc, session, metadata, request["posting"], book_view, objects)
            book_view, after, _ = state(gnc, session.book, metadata)
            require(after["accounts"] == before["accounts"], "Native posting changed the account catalogue.")
            old = {t["id"]: t for t in before["transactions"]}
            new = {t["id"]: t for t in after["transactions"]}
            require(set(new) == set(old) | {identity} and identity not in old,
                    "Native posting changed the transaction identity set unexpectedly.")
            require(all(new[key] == value for key, value in old.items()),
                    "Native posting modified a prior transaction.")
            details = after
        elif request["operation"] == "edit_transaction":
            identity = transaction_identity_or_fail(request["transaction_id"])
            override = request["override_reconciled"]
            require(type(override) is bool, "Override flag must be a boolean.")
            posting = canonical_posting(request["posting"], book_view, metadata).as_dict()
            edit_transaction(gnc, session, objects, before, identity, posting, override)
            book_view, after, _ = state(gnc, session.book, metadata)
            require_transaction_edit(before, after, identity, posting)
            details = after
        elif request["operation"] == "delete_transaction":
            identity = transaction_identity_or_fail(request["transaction_id"])
            override = request["override_reconciled"]
            require(type(override) is bool, "Override flag must be a boolean.")
            delete_transaction(gnc, session, before, identity, override)
            book_view, after, _ = state(gnc, session.book, metadata)
            require_transaction_delete(before, after, identity)
            details = after
        elif request["operation"] == "unreconcile":
            account_identity = account_identity_or_fail(request["account_id"])
            unreconcile_splits(gnc, session, objects, account_identity, request["reconcile"])
            book_view, after, _ = state(gnc, session.book, metadata)
            require_unreconcile_only(before, after, request["reconcile"])
            details = after
        elif request["operation"] == "reconcile":
            account_identity = account_identity_or_fail(request["account_id"])
            reconcile_splits(gnc, session, objects, before, account_identity, request["reconcile"])
            book_view, after, _ = state(gnc, session.book, metadata)
            require_reconcile_only(before, after, request["reconcile"])
            details = after
        elif request["operation"] in ("create", "inspect"):
            details = before
            if request["operation"] == "create":
                require(not details["transactions"], "Company creation must not invent transactions.")
                require(all(value["num"] == 0 for value in details["balances"].values()),
                        "A new company must have zero native balances.")
                require(len(book_view["accounts"]) == len(request["template"]) + 1,
                        "Native account count differs from the selected template.")
        else:
            raise NativeInvariantError("Unknown native operation.")
        if request["operation"] != "inspect":
            session.save()
        details["runtime"] = version
        return {"ok": True, "book": book_view, "details": details, "transaction_id": identity,
                "account_id": account_identity}
    finally:
        if session is not None:
            try:
                session.end()
            finally:
                session.destroy()
        # Process exit, after this response, closes native transaction-log streams.
        # No native handles are allowed to survive a worker invocation.

def account_identity_or_fail(value):
    require(isinstance(value, str), "Account identity must be text.")
    return checked_account_identity(value)

def _require_only_account_changed(before, after, target, *, created):
    old = {a["id"]: a for a in before["accounts"]}
    new = {a["id"]: a for a in after["accounts"]}
    if created:
        require(target not in old and set(new) == set(old) | {target},
                "Native account create changed the account set unexpectedly.")
    else:
        require(target in old and set(new) == set(old), "Native account edit changed the account set.")
    for key, value in old.items():
        if key != target:
            require(new[key] == value, "Native account edit modified another account.")
    require(after["transactions"] == before["transactions"], "Native account change altered transactions.")

def _require_only_account_removed(before, after, target):
    old = {a["id"]: a for a in before["accounts"]}
    new = {a["id"]: a for a in after["accounts"]}
    require(target in old and target not in new and set(new) == set(old) - {target},
            "Native account delete changed the account set unexpectedly.")
    for key, value in old.items():
        if key != target:
            require(new[key] == value, "Native account delete modified another account.")
    require(after["transactions"] == before["transactions"], "Native account delete altered transactions.")

def _require_imported_accounts(before, after, created_ids, specs):
    old = {a["id"]: a for a in before["accounts"]}
    new = {a["id"]: a for a in after["accounts"]}
    require(len(set(created_ids)) == len(created_ids) and not (set(created_ids) & set(old)),
            "Native chart import reused an existing account identity.")
    require(set(new) == set(old) | set(created_ids), "Native chart import changed the account set unexpectedly.")
    for key, value in old.items():
        require(new[key] == value, "Native chart import modified another account.")
    require(after["transactions"] == before["transactions"], "Native chart import altered transactions.")
    for account_id, spec in zip(created_ids, specs):
        parent_id = spec["parent_id"] if spec["parent_id"] is not None else created_ids[spec["parent_row"]]
        expected = {"name": spec["name"], "code": spec["code"], "description": spec["description"],
                    "type": spec["account_type"], "parent_id": parent_id, "placeholder": spec["placeholder"]}
        _require_account_fields(after, account_id, expected)

def _require_account_fields(after, target, expected):
    match = [a for a in after["accounts"] if a["id"] == target]
    require(len(match) == 1, "Native read-back does not contain the changed account.")
    for key, value in expected.items():
        field = "type" if key == "account_type" else key
        require(match[0].get(field) == value, "Native read-back differs from the requested account change.")

def main():
    response_path = Path(sys.argv[2])
    try:
        request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        result = execute(request)
        status = 0
    except RuntimeUnavailable as error:
        result = {"ok": False, "error": "runtime_unavailable", "message": str(error)}
        status = 3
    except BaseException as error:
        # Do not put company names, memo contents, or payloads in diagnostics.
        result = {"ok": False, "error": "native_failure",
                  "message": "Native operation failed its integrity checks (" + type(error).__name__ + ")."}
        status = 4
    response_path.write_text(json.dumps(result, ensure_ascii=True, allow_nan=False), encoding="utf-8")
    return status

if __name__ == "__main__":
    raise SystemExit(main())
