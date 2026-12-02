"""Loan allocation uses the existing ledger and independently stated amounts."""

from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.accounts import Account, AccountType
from app.models.banking import BankAccount, BankTransaction
from app.models.request_keys import RequestKey
from app.models.transactions import Transaction, TransactionLine
from app.services.accounting import create_journal_entry
from app.services.ofx_import import import_transactions


@pytest.fixture
def loan_case(client, db_session, seed_accounts):
    accounts = {}
    for role, name, kind in (
        ("principal", "Vehicle loan", AccountType.LIABILITY),
        ("interest", "Loan interest", AccountType.EXPENSE),
        ("fee", "Loan servicing fees", AccountType.EXPENSE),
        ("escrow", "Lender escrow", AccountType.ASSET),
    ):
        account = Account(name=name, account_type=kind, is_active=True)
        db_session.add(account)
        db_session.flush()
        accounts[role] = account.id
    bank_id = seed_accounts["1000"].id
    feed = BankAccount(name="Synthetic checking", account_id=bank_id)
    db_session.add(feed)
    create_journal_entry(
        db_session,
        date(2026, 9, 1),
        "Independent fixture: original loan proceeds",
        [
            {"account_id": bank_id, "debit": Decimal("10000"), "credit": 0},
            {
                "account_id": accounts["principal"],
                "debit": 0,
                "credit": Decimal("10000"),
            },
        ],
        source_type="manual",
    )
    db_session.commit()
    imported = import_transactions(
        db_session,
        feed.id,
        [
            {
                "fitid": "loan-001",
                "date": date(2026, 9, 15),
                "amount": Decimal("-600"),
                "payee": "LENDER ACH",
                "memo": "Statement payment",
                "check_number": "103",
            }
        ],
    )
    assert imported["imported"] == 1
    bt = db_session.query(BankTransaction).one()
    body = {
        "account_id": bank_id,
        "statement_date": "2026-09-15",
        "payment_amount": "600.00",
        "principal_account_id": accounts["principal"],
        "interest_account_id": accounts["interest"],
        "interest_amount": "60.00",
        "escrow_account_id": accounts["escrow"],
        "escrow_amount": "40.00",
    }
    return {
        "accounts": accounts,
        "bank_id": bank_id,
        "feed_id": feed.id,
        "line_id": bt.id,
        "body": body,
        "url": f"/api/banking/transactions/{bt.id}/loan-payment",
    }


def _snapshot(db):
    db.expire_all()
    return (
        db.query(Transaction).count(),
        db.query(TransactionLine).count(),
        {a.id: a.balance for a in db.query(Account).all()},
        [
            (b.id, b.transaction_id, b.transaction_line_id, b.match_status)
            for b in db.query(BankTransaction).order_by(BankTransaction.id)
        ],
        db.query(RequestKey).count(),
    )


def _post(client, case, **changes):
    return client.post(
        case["url"],
        json={**case["body"], **changes},
        headers={"Idempotency-Key": "synthetic-loan-001"},
    )


def test_preview_is_read_only_and_calculates_principal(client, db_session, loan_case):
    before = _snapshot(db_session)
    r = client.post(loan_case["url"] + "/preview", json=loan_case["body"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["principal_amount"] == "500.00"
    assert out["payment_amount"] == "600.00"
    assert out["account_id"] == loan_case["bank_id"]
    assert [(a["component"], a["amount"]) for a in out["allocations"]] == [
        ("principal", "500.00"),
        ("interest", "60.00"),
        ("escrow", "40.00"),
    ]
    assert _snapshot(db_session) == before


@pytest.mark.parametrize("fee", ["0.00", "10.00"])
def test_payment_posts_one_balanced_journal_and_correct_reports(
    client, db_session, loan_case, fee
):
    case = loan_case
    source = db_session.get(BankTransaction, case["line_id"])
    original = (
        source.date,
        source.amount,
        source.payee,
        source.description,
        source.check_number,
        source.import_id,
        source.import_source,
    )
    r = _post(client, case, fee_account_id=case["accounts"]["fee"], fee_amount=fee)
    assert r.status_code == 200, r.text
    db_session.expire_all()
    source = db_session.get(BankTransaction, case["line_id"])
    assert (
        source.date,
        source.amount,
        source.payee,
        source.description,
        source.check_number,
        source.import_id,
        source.import_source,
    ) == original
    assert source.match_status == "added"
    txn = db_session.get(Transaction, source.transaction_id)
    assert txn.source_type == "bank_entry" and txn.source_id == source.id
    lines = db_session.query(TransactionLine).filter_by(transaction_id=txn.id).all()
    expected = {
        case["bank_id"]: (Decimal("0"), Decimal("600")),
        case["accounts"]["principal"]: (Decimal("500") - Decimal(fee), Decimal("0")),
        case["accounts"]["interest"]: (Decimal("60"), Decimal("0")),
        case["accounts"]["escrow"]: (Decimal("40"), Decimal("0")),
    }
    if Decimal(fee):
        expected[case["accounts"]["fee"]] = (Decimal(fee), Decimal("0"))
    assert {ln.account_id: (ln.debit, ln.credit) for ln in lines} == expected
    assert len(lines) == len(expected)
    assert all(ln.basis == "both" for ln in lines)
    assert (
        sum(ln.debit for ln in lines)
        == sum(ln.credit for ln in lines)
        == Decimal("600")
    )
    assert db_session.get(TransactionLine, source.transaction_line_id).cleared is True
    assert (
        db_session.query(Transaction).filter_by(source_type="bank_entry").count() == 1
    )
    assert db_session.get(Account, case["bank_id"]).balance == Decimal("9400")
    assert db_session.get(Account, case["accounts"]["principal"]).balance == Decimal(
        "9500"
    ) + Decimal(fee)
    assert db_session.get(Account, case["accounts"]["escrow"]).balance == Decimal("40")
    for basis in ("cash", "accrual"):
        report = client.get(
            "/api/reports/profit-loss",
            params={
                "start_date": "2026-09-01",
                "end_date": "2026-09-30",
                "basis": basis,
            },
        )
        assert report.status_code == 200, report.text
        assert Decimal(str(report.json()["net_income"])) == -Decimal("60") - Decimal(
            fee
        )
        assert Decimal(str(report.json()["total_expenses"])) == Decimal("60") + Decimal(
            fee
        )


def test_interest_only_payment_omits_zero_principal(client, db_session, loan_case):
    r = _post(client, loan_case, interest_amount="600.00", escrow_amount="0.00")
    assert r.status_code == 200, r.text
    lines = (
        db_session.query(TransactionLine)
        .filter_by(transaction_id=r.json()["transaction_id"])
        .all()
    )
    assert len(lines) == 2
    assert {ln.account_id for ln in lines} == {
        loan_case["bank_id"],
        loan_case["accounts"]["interest"],
    }


def test_principal_only_omits_zero_lines(client, db_session, loan_case):
    body = {
        k: v
        for k, v in loan_case["body"].items()
        if k
        not in (
            "interest_amount",
            "interest_account_id",
            "escrow_amount",
            "escrow_account_id",
        )
    }
    r = client.post(loan_case["url"], json=body)
    assert r.status_code == 200, r.text
    lines = (
        db_session.query(TransactionLine)
        .filter_by(transaction_id=r.json()["transaction_id"])
        .all()
    )
    assert len(lines) == 2
    assert next(
        ln for ln in lines if ln.account_id == loan_case["accounts"]["principal"]
    ).debit == Decimal("600")


@pytest.mark.parametrize(
    "field,value",
    [
        ("interest_amount", "NaN"),
        ("fee_amount", "Infinity"),
        ("escrow_amount", "-0.01"),
        ("interest_amount", "0.001"),
        ("payment_amount", "600.00000000000000000000000001"),
        ("interest_amount", "60.00000000000000000000000001"),
        ("interest_amount", 60.0),
        ("interest_amount", True),
        ("payment_amount", "10000000000000"),
        ("payment_amount", "0"),
        ("interest_amount", "1e10000"),
        ("interest_amount", "not money"),
        ("principal_account_id", 0),
        ("principal_account_id", True),
        ("unrecognized_component", "1"),
    ],
)
def test_invalid_request_shapes_cannot_write(
    client, db_session, loan_case, field, value
):
    before = _snapshot(db_session)
    r = _post(client, loan_case, **{field: value})
    assert r.status_code == 422, r.text
    assert _snapshot(db_session) == before


@pytest.mark.parametrize(
    "changes",
    [
        {"interest_amount": "560.01"},
        {"interest_account_id": None},
        {"fee_amount": "10.00"},
        {"payment_amount": "599.99"},
        {"statement_date": "2026-09-16"},
        {"account_id": 999999},
    ],
)
def test_invalid_allocation_and_stale_source_do_not_write(
    client, db_session, loan_case, changes
):
    before = _snapshot(db_session)
    r = _post(client, loan_case, **changes)
    assert r.status_code in (409, 422), r.text
    assert _snapshot(db_session) == before


@pytest.mark.parametrize(
    "component,number",
    [
        ("principal", "6000"),
        ("principal", "2000"),
        ("principal", "2200"),
        ("interest", "1000"),
        ("interest", "5000"),
        ("escrow", "6000"),
        ("escrow", "1000"),
        ("escrow", "1100"),
        ("escrow", "1200"),
        ("escrow", "1300"),
    ],
)
def test_component_roles_and_control_accounts_are_enforced(
    client, db_session, seed_accounts, loan_case, component, number
):
    before = _snapshot(db_session)
    r = _post(
        client, loan_case, **{f"{component}_account_id": seed_accounts[number].id}
    )
    assert r.status_code == 422, r.text
    assert _snapshot(db_session) == before


@pytest.mark.parametrize("component", ["principal", "interest", "fee", "escrow"])
def test_inactive_and_missing_accounts_are_refused_even_for_zero_components(
    client, db_session, loan_case, component
):
    account = db_session.get(Account, loan_case["accounts"][component])
    account.is_active = False
    db_session.commit()
    before = _snapshot(db_session)
    r = _post(client, loan_case, **{f"{component}_account_id": account.id})
    assert r.status_code == 422, r.text
    assert _snapshot(db_session) == before
    r = _post(client, loan_case, **{f"{component}_account_id": 999999})
    assert r.status_code == 422, r.text
    assert _snapshot(db_session) == before


@pytest.mark.parametrize(
    "mutation",
    [
        "deposit",
        "zero",
        "excluded",
        "in_books",
        "inactive_feed",
        "inactive_bank",
        "card",
    ],
)
def test_only_live_unmatched_bank_withdrawals_are_eligible(
    client, db_session, loan_case, mutation
):
    case = loan_case
    bt = db_session.get(BankTransaction, case["line_id"])
    if mutation == "deposit":
        bt.amount = Decimal("600")
    elif mutation == "zero":
        bt.amount = Decimal("0")
    elif mutation in ("excluded", "in_books"):
        bt.match_status = mutation
    elif mutation == "inactive_feed":
        db_session.get(BankAccount, case["feed_id"]).is_active = False
    elif mutation == "inactive_bank":
        db_session.get(Account, case["bank_id"]).is_active = False
    else:
        bank = db_session.get(Account, case["bank_id"])
        bank.account_type = AccountType.LIABILITY
        bank.bank_kind = "credit_card"
    db_session.commit()
    before = _snapshot(db_session)
    r = _post(client, case)
    assert r.status_code in (409, 422), r.text
    assert _snapshot(db_session) == before


def test_account_choices_follow_server_roles(
    client, db_session, seed_accounts, loan_case
):
    r = client.get("/api/banking/loan-payment-accounts")
    assert r.status_code == 200, r.text
    out = {name: {a["id"] for a in rows} for name, rows in r.json().items()}
    assert loan_case["accounts"]["principal"] in out["principal_accounts"]
    assert loan_case["accounts"]["escrow"] in out["escrow_accounts"]
    assert loan_case["accounts"]["interest"] in out["expense_accounts"]
    assert seed_accounts["2000"].id not in out["principal_accounts"]
    assert seed_accounts["1300"].id not in out["escrow_accounts"]
    assert loan_case["bank_id"] not in set().union(*out.values())


def test_same_key_replays_but_other_intents_cannot_post_again(
    client, db_session, loan_case
):
    first = _post(client, loan_case)
    assert first.status_code == 200, first.text
    before = _snapshot(db_session)
    replay = _post(client, loan_case, interest_amount="60.0", payment_amount="600")
    assert replay.status_code == 200 and replay.json() == first.json(), replay.text
    assert replay.headers.get("X-Replayed") == "true"
    assert replay.headers["Idempotency-Key"] == "synthetic-loan-001"
    changed = _post(client, loan_case, interest_amount="59.00")
    assert changed.status_code == 409, changed.text
    for headers in ({"Idempotency-Key": "other-intent"}, {}):
        r = client.post(loan_case["url"], json=loan_case["body"], headers=headers)
        assert r.status_code == 409, r.text
    assert _snapshot(db_session) == before


def test_closed_period_refuses_record_and_releases_key(client, db_session, loan_case):
    assert (
        client.put("/api/settings", json={"closing_date": "2026-09-30"}).status_code
        == 200
    )
    before = _snapshot(db_session)
    r = _post(client, loan_case)
    assert r.status_code == 403 and "clos" in r.text.lower(), r.text
    assert _snapshot(db_session) == before


def test_late_posting_failure_rolls_back_journal_link_balances_and_key(
    client, db_session, loan_case, monkeypatch
):
    from app.services import bank_matching

    real_link = bank_matching._link

    def fail_after_link(*args, **kwargs):
        real_link(*args, **kwargs)
        raise HTTPException(status_code=409, detail="Synthetic late failure")

    before = _snapshot(db_session)
    monkeypatch.setattr(bank_matching, "_link", fail_after_link)
    failed = _post(client, loan_case)
    assert failed.status_code == 409 and "Synthetic" in failed.text, failed.text
    assert _snapshot(db_session) == before
    monkeypatch.setattr(bank_matching, "_link", real_link)
    assert _post(client, loan_case).status_code == 200


def test_ordinary_entry_detail_and_void_reuse_the_same_posting(
    client, db_session, loan_case
):
    r = _post(client, loan_case)
    assert r.status_code == 200, r.text
    txn_id = r.json()["transaction_id"]
    detail = client.get(f"/api/banking/entries/{txn_id}")
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["splits"]) == 3
    void = client.post(f"/api/banking/entries/{txn_id}/void")
    assert void.status_code == 200, void.text
    db_session.expire_all()
    bt = db_session.get(BankTransaction, loan_case["line_id"])
    assert bt.match_status == "unmatched" and bt.transaction_id is None
    assert db_session.get(Account, loan_case["bank_id"]).balance == Decimal("10000")
    assert db_session.get(
        Account, loan_case["accounts"]["principal"]
    ).balance == Decimal("10000")
    assert db_session.get(
        Account, loan_case["accounts"]["interest"]
    ).balance == Decimal("0")
    assert db_session.get(Account, loan_case["accounts"]["escrow"]).balance == Decimal(
        "0"
    )


@pytest.mark.parametrize(
    "role,expected", [("readonly", 403), ("accountant", 403), ("bookkeeper", 200)]
)
def test_banking_write_permissions_are_inherited(
    client, db_session, loan_case, role, expected
):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.models.users import User
    from app.services import auth

    db_session.add(
        User(
            username=f"loan-{role}",
            display_name=f"Loan {role}",
            password_hash=auth.hash_password("synthetic-loan-test-password"),
            role=role,
            is_active=True,
        )
    )
    db_session.commit()
    user = TestClient(app)
    login = user.post(
        "/api/auth/login",
        json={"username": f"loan-{role}", "password": "synthetic-loan-test-password"},
    )
    assert login.status_code == 200, login.text
    before = _snapshot(db_session)
    response = user.post(loan_case["url"], json=loan_case["body"])
    assert response.status_code == expected, response.text
    if expected == 403:
        assert _snapshot(db_session) == before
    user.close()


@pytest.mark.parametrize("explicit", [False, True])
def test_review_dimensions_names_and_memo_reach_existing_journal(
    client, db_session, loan_case, explicit
):
    from app.models.classes import TxnClass
    from app.models.contacts import Customer, Vendor
    from app.models.jobs import Job

    customer = Customer(name="Synthetic construction customer", is_active=True)
    vendor = Vendor(name="Synthetic lender", is_active=True)
    cls = TxnClass(name="Synthetic location")
    db_session.add_all([customer, vendor, cls])
    db_session.flush()
    job = Job(customer_id=customer.id, name="Synthetic project", is_active=True)
    db_session.add(job)
    db_session.flush()
    picks = {
        "class_id": cls.id,
        "job_id": job.id,
        "customer_id": customer.id,
        "vendor_id": vendor.id,
        "payee": "Reviewed lender",
        "memo": "Reviewed payment memo",
    }
    if not explicit:
        source = db_session.get(BankTransaction, loan_case["line_id"])
        for field, value in picks.items():
            setattr(source, f"pick_{field}", value)
    db_session.commit()
    r = _post(client, loan_case, **(picks if explicit else {}))
    assert r.status_code == 200, r.text
    db_session.expire_all()
    txn = db_session.get(Transaction, r.json()["transaction_id"])
    assert txn.vendor_id == vendor.id and txn.description == "Reviewed lender"
    lines = db_session.query(TransactionLine).filter_by(transaction_id=txn.id).all()
    for ln in lines:
        assert ln.class_id == cls.id and ln.job_id == job.id
        if ln.account_id == loan_case["bank_id"]:
            assert ln.description == "Reviewed payment memo" and ln.customer_id is None
        else:
            assert ln.customer_id == customer.id
    source = db_session.get(BankTransaction, loan_case["line_id"])
    assert source.pick_class_id is None and source.pick_memo is None
    assert source.payee == "LENDER ACH"  # source words stay unchanged


def test_account_change_after_preview_is_revalidated(client, db_session, loan_case):
    preview = client.post(loan_case["url"] + "/preview", json=loan_case["body"])
    assert preview.status_code == 200, preview.text
    principal = db_session.get(Account, loan_case["accounts"]["principal"])
    principal.account_type = AccountType.EXPENSE
    db_session.commit()
    before = _snapshot(db_session)
    record = _post(client, loan_case)
    assert record.status_code == 422 and "liability" in record.text, record.text
    assert _snapshot(db_session) == before


def test_retry_identity_distinguishes_inherited_pick_from_explicit_clear(
    client, db_session, loan_case
):
    source = db_session.get(BankTransaction, loan_case["line_id"])
    source.pick_memo = "Previously reviewed source memo"
    db_session.commit()
    first = _post(client, loan_case)
    assert first.status_code == 200, first.text
    before = _snapshot(db_session)
    # Omitted means inherit the saved pick; explicit null means clear it.
    # Their Pydantic defaults are equal, but their request intentions are not.
    changed = _post(client, loan_case, memo=None)
    assert changed.status_code == 409, changed.text
    assert _snapshot(db_session) == before


def test_existing_register_editor_corrects_allocation_without_another_withdrawal(
    client, db_session, loan_case
):
    from tests.test_register_edit_entry import _form

    posted = _post(client, loan_case)
    assert posted.status_code == 200, posted.text
    txn_id = posted.json()["transaction_id"]
    detail = client.get(f"/api/banking/entries/{txn_id}").json()
    corrected = client.put(
        f"/api/banking/entries/{txn_id}",
        json=_form(
            detail,
            splits=[
                {
                    "category_account_id": loan_case["accounts"]["principal"],
                    "amount": "-490.00",
                    "description": "Loan principal",
                },
                {
                    "category_account_id": loan_case["accounts"]["interest"],
                    "amount": "-60.00",
                    "description": "Loan interest",
                },
                {
                    "category_account_id": loan_case["accounts"]["fee"],
                    "amount": "-10.00",
                    "description": "Loan fee",
                },
                {
                    "category_account_id": loan_case["accounts"]["escrow"],
                    "amount": "-40.00",
                    "description": "Loan escrow",
                },
            ],
        ),
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["id"] == txn_id
    db_session.expire_all()
    source = db_session.get(BankTransaction, loan_case["line_id"])
    assert source.transaction_id == txn_id and source.match_status == "added"
    assert db_session.get(TransactionLine, source.transaction_line_id).cleared is True
    assert (
        db_session.query(Transaction).filter_by(source_type="bank_entry").count() == 1
    )
    assert db_session.get(Account, loan_case["bank_id"]).balance == Decimal("9400")
    assert db_session.get(
        Account, loan_case["accounts"]["principal"]
    ).balance == Decimal("9510")
