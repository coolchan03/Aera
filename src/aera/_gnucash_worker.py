"""One native operation per process. Never used as an independent ledger."""
from datetime import datetime, timezone
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import sys

# Running this file directly must still import the same command validator used
# by the service, even when the native interpreter has a separate site-packages.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.validation import validate_posting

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
    expected_revision = request["expected_revision"]
    matching_hash = (isinstance(revision, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", revision)
                     and expected_revision.startswith(revision.lower()))
    matching_build_id = (isinstance(build_id, str)
                         and build_id.lower() == expected_revision.lower())
    if revision != request["expected_version"] and not matching_hash and not matching_build_id:
        raise RuntimeUnavailable("GnuCash source revision does not match the pinned adapter revision.")
    return gnc, {"name": "GnuCash", "version": version, "revision": revision,
                 "build_id": build_id}, handles

def guid(entity):
    value = entity.GetGUID().to_string()
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) and value != "0" * 32,
            "Native entity has an invalid identity.")
    return value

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

def post(gnc, session, metadata, posting, book_view, objects):
    # ValidatedPosting is constructible Python data. Reuse the central validator
    # at this process boundary so it cannot become an alternate posting route.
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

def execute(request):
    gnc, version, dll_handles = runtime(request)
    metadata = request["metadata"]
    require(metadata["currency"] == "USD" and metadata["fraction"] == 100,
            "This native foundation supports USD companies only.")
    path = Path(request["book_path"]).resolve()
    # Native URI parsing does not percent-decode Windows paths. Preserve spaces.
    uri = "xml:///" + path.as_posix().lstrip("/")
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
        if request["operation"] == "post":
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
        return {"ok": True, "book": book_view, "details": details, "transaction_id": identity}
    finally:
        if session is not None:
            try:
                session.end()
            finally:
                session.destroy()
        # Process exit, after this response, closes native transaction-log streams.
        # No native handles are allowed to survive a worker invocation.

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
