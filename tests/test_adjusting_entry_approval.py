"""2.7: an adjusting entry is approved before it stands, with an audit trail
(checklist 2.7).

An accountant posts an adjusting entry; it is pending until a different
sign-in approves it. The approver's name and the time are kept on the entry,
and the approval is written to the audit log. A person cannot approve an
entry they posted, and only an adjusting entry takes an approval.
"""

from app.models.audit import AuditLog
from app.models.users import ROLE_ACCOUNTANT, User
from app.models.transactions import Transaction
from app.services import auth as auth_service

ADMIN_PW = "test-password-123"
CPA_PW = "cpa-password-123"


def _mk_user(db, username, password, role):
    db.add(
        User(
            username=username,
            display_name=username.title(),
            password_hash=auth_service.hash_password(password),
            role=role,
            is_active=True,
        )
    )
    db.commit()


def _login_as(client, username, password):
    client.post("/api/auth/logout")
    r = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert r.status_code == 200, r.text


def _adjusting_entry(client, accts):
    r = client.post(
        "/api/journal",
        json={
            "date": "2026-06-30",
            "description": "year-end accrual",
            "is_adjusting": True,
            "lines": [
                {"account_id": accts["6000"].id, "debit": "250.00"},
                {"account_id": accts["1000"].id, "credit": "250.00"},
            ],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_an_accountants_adjusting_entry_waits_for_another_sign_in(
    client, db_session, seed_accounts
):
    _mk_user(db_session, "cpa", CPA_PW, ROLE_ACCOUNTANT)
    _login_as(client, "cpa", CPA_PW)
    txn_id = _adjusting_entry(client, seed_accounts)

    txn = db_session.get(Transaction, txn_id)
    assert txn.adjustment_approved_by is None
    assert txn.adjustment_approved_at is None


def test_a_different_sign_in_approves_it_and_the_approval_is_kept(
    client, db_session, seed_accounts
):
    _mk_user(db_session, "cpa", CPA_PW, ROLE_ACCOUNTANT)
    _login_as(client, "cpa", CPA_PW)
    txn_id = _adjusting_entry(client, seed_accounts)

    _login_as(client, "admin", ADMIN_PW)
    r = client.post(f"/api/journal/{txn_id}/approve-adjustment")
    assert r.status_code == 200, r.text
    assert r.json()["approved_by"] == "admin"
    assert r.json()["approved_at"]

    db_session.expire_all()
    txn = db_session.get(Transaction, txn_id)
    assert txn.adjustment_approved_by == "admin"
    assert txn.adjustment_approved_at is not None


def test_the_approval_is_written_to_the_audit_log(
    client, db_session, seed_accounts
):
    _mk_user(db_session, "cpa", CPA_PW, ROLE_ACCOUNTANT)
    _login_as(client, "cpa", CPA_PW)
    txn_id = _adjusting_entry(client, seed_accounts)
    _login_as(client, "admin", ADMIN_PW)
    assert client.post(f"/api/journal/{txn_id}/approve-adjustment").status_code == 200

    rows = (
        db_session.query(AuditLog)
        .filter(AuditLog.table_name == "transactions", AuditLog.record_id == txn_id)
        .all()
    )
    assert any(
        r.new_values and r.new_values.get("adjustment_approved_by") == "admin"
        for r in rows
    ), [r.new_values for r in rows]


def test_the_poster_cannot_approve_their_own_entry(
    client, db_session, seed_accounts
):
    _login_as(client, "admin", ADMIN_PW)
    txn_id = _adjusting_entry(client, seed_accounts)
    r = client.post(f"/api/journal/{txn_id}/approve-adjustment")
    assert r.status_code == 400, r.text
    assert "posted" in r.json()["detail"].lower()


def test_an_ordinary_entry_takes_no_approval(client, db_session, seed_accounts):
    _login_as(client, "admin", ADMIN_PW)
    r = client.post(
        "/api/journal",
        json={
            "date": "2026-06-30",
            "description": "ordinary",
            "lines": [
                {"account_id": seed_accounts["6000"].id, "debit": "10.00"},
                {"account_id": seed_accounts["1000"].id, "credit": "10.00"},
            ],
        },
    )
    txn_id = r.json()["id"]
    r = client.post(f"/api/journal/{txn_id}/approve-adjustment")
    assert r.status_code == 400, r.text
    assert "adjusting" in r.json()["detail"].lower()
