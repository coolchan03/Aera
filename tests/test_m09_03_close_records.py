"""M09.03: close checklist ticks, workpapers with notes, dimension history.

Expected values are written out by hand from the scenario below.
"""

from datetime import date

import pytest

from app.models.classes import TxnClass
from app.models.close_records import DimensionAssignmentHistory
from app.models.jobs import Job
from app.models.transactions import TransactionLine
from app.services import close_records as cr

PERIOD = date(2026, 3, 31)
OTHER_PERIOD = date(2026, 2, 28)


def _any_line_id(db, txn_id):
    return db.query(TransactionLine.id).filter(TransactionLine.transaction_id == txn_id).first()[0]


# ---------------------------------------------------------------------------
# Checklist ticks: the latest event per activity decides
# ---------------------------------------------------------------------------


def test_the_latest_tick_event_decides_each_activity(db_session):
    cr.set_tick(db_session, PERIOD, "bank_reconciliations", ticked=True, actor="Reviewer A")
    cr.set_tick(db_session, PERIOD, "ar_review", ticked=True, actor="Reviewer A")
    state = cr.set_tick(db_session, PERIOD, "ar_review", ticked=False, actor="Reviewer B", note="AR changed")

    assert state["bank_reconciliations"]["ticked"] is True
    assert state["bank_reconciliations"]["actor"] == "Reviewer A"
    assert state["ar_review"]["ticked"] is False
    assert state["ar_review"]["actor"] == "Reviewer B"
    assert state["ar_review"]["note"] == "AR changed"
    assert state["ap_review"]["ticked"] is False
    assert state["ap_review"]["actor"] is None


def test_ticks_are_kept_per_period(db_session):
    cr.set_tick(db_session, PERIOD, "ap_review", ticked=True, actor="Reviewer A")
    other = cr.tick_state(db_session, OTHER_PERIOD)
    assert not any(v["ticked"] for v in other.values())


def test_a_tick_names_a_known_activity_and_a_reviewer(db_session):
    with pytest.raises(ValueError):
        cr.set_tick(db_session, PERIOD, "not_an_activity", ticked=True, actor="Reviewer A")
    with pytest.raises(ValueError):
        cr.set_tick(db_session, PERIOD, "ap_review", ticked=True, actor="  ")


# ---------------------------------------------------------------------------
# Workpapers and notes: persisted, ordered, never edited
# ---------------------------------------------------------------------------


def test_workpapers_and_notes_survive_a_reopen_in_order(db_session):
    wp = cr.create_workpaper(db_session, PERIOD, "Accrued payroll", "Preparer")
    cr.add_note(db_session, wp.id, "Pulled from the register", "Preparer")
    cr.add_note(db_session, wp.id, "Agreed to the payroll register", "Reviewer A")
    db_session.commit()
    wp_id = wp.id

    db_session.expire_all()  # a fresh read, as after a restart
    got = cr.workpaper_with_notes(db_session, wp_id)

    assert got["name"] == "Accrued payroll"
    assert got["period_end"] == "2026-03-31"
    assert [n["body"] for n in got["notes"]] == [
        "Pulled from the register",
        "Agreed to the payroll register",
    ]
    assert [n["author"] for n in got["notes"]] == ["Preparer", "Reviewer A"]
    listed = cr.list_workpapers(db_session, PERIOD)
    assert [w["id"] for w in listed] == [wp_id]
    assert cr.list_workpapers(db_session, OTHER_PERIOD) == []


def test_a_note_needs_a_workpaper_and_text(db_session):
    with pytest.raises(LookupError):
        cr.add_note(db_session, 999999, "orphan", "Preparer")
    wp = cr.create_workpaper(db_session, PERIOD, "Depreciation", "Preparer")
    with pytest.raises(ValueError):
        cr.add_note(db_session, wp.id, "   ", "Preparer")
    assert cr.workpaper_with_notes(db_session, wp.id)["notes"] == []


# ---------------------------------------------------------------------------
# Dimension history: each change is a row, read back as of a date
# ---------------------------------------------------------------------------


def test_a_dimension_reads_back_as_it_stood_on_each_date(client, db_session, seed_accounts):
    accounts = seed_accounts
    r = client.post(
        "/api/journal",
        json={
            "date": "2026-01-15",
            "description": "Class history line",
            "lines": [
                {"account_id": accounts["6900"].id, "debit": "42.00", "credit": "0"},
                {"account_id": accounts["1000"].id, "debit": "0", "credit": "42.00"},
            ],
        },
    )
    assert r.status_code == 201, r.text
    line_id = _any_line_id(db_session, r.json()["id"])
    north = TxnClass(name="North")
    south = TxnClass(name="South")
    east = TxnClass(name="East")
    db_session.add_all([north, south, east])
    db_session.flush()

    cr.record_dimension(db_session, line_id, "class", north.id, effective_date=date(2026, 1, 1), actor="Preparer")
    cr.record_dimension(db_session, line_id, "class", south.id, effective_date=date(2026, 3, 15), actor="Preparer")
    # recorded later, but effective from 2026-02-01: it is in force in February
    cr.record_dimension(db_session, line_id, "class", east.id, effective_date=date(2026, 2, 1), actor="Reviewer A")
    db_session.commit()

    assert cr.dimension_as_of(db_session, line_id, "class", date(2025, 12, 31)) is None
    assert cr.dimension_as_of(db_session, line_id, "class", date(2026, 1, 20))["value_id"] == north.id
    assert cr.dimension_as_of(db_session, line_id, "class", date(2026, 2, 10))["value_id"] == east.id
    assert cr.dimension_as_of(db_session, line_id, "class", date(2026, 3, 20))["value_id"] == south.id
    assert cr.dimension_as_of(db_session, line_id, "job", date(2026, 3, 20)) is None
    assert db_session.query(DimensionAssignmentHistory).filter_by(transaction_line_id=line_id).count() == 3


def test_a_dimension_change_must_name_a_real_class_or_job(db_session, client, seed_accounts, seed_customer):
    accounts = seed_accounts
    r = client.post(
        "/api/journal",
        json={
            "date": "2026-01-15",
            "description": "Job history line",
            "lines": [
                {"account_id": accounts["6900"].id, "debit": "9.00", "credit": "0"},
                {"account_id": accounts["1000"].id, "debit": "0", "credit": "9.00"},
            ],
        },
    )
    assert r.status_code == 201, r.text
    line_id = _any_line_id(db_session, r.json()["id"])
    with pytest.raises(LookupError):
        cr.record_dimension(db_session, line_id, "class", 987654, effective_date=date(2026, 1, 1), actor="Preparer")
    job = Job(customer_id=seed_customer.id, name="Synthetic job")
    db_session.add(job)
    db_session.flush()
    cr.record_dimension(db_session, line_id, "job", job.id, effective_date=date(2026, 1, 1), actor="Preparer")
    assert cr.dimension_as_of(db_session, line_id, "job", date(2026, 1, 1))["value_id"] == job.id
    with pytest.raises(ValueError):
        cr.record_dimension(db_session, line_id, "department", None, effective_date=date(2026, 1, 1), actor="x")


# ---------------------------------------------------------------------------
# HTTP: the same records through the routes
# ---------------------------------------------------------------------------


def test_the_routes_tick_note_and_read_back(client, db_session):
    r = client.post(
        "/api/close-records/ticks",
        json={"period_end": "2026-03-31", "activity": "ap_review", "ticked": True},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ap_review"]["ticked"] is True
    got = client.get("/api/close-records/ticks", params={"period_end": "2026-03-31"}).json()
    assert got["ap_review"]["ticked"] is True
    assert got["ar_review"]["ticked"] is False

    bad = client.post(
        "/api/close-records/ticks",
        json={"period_end": "2026-03-31", "activity": "nope", "ticked": True},
    )
    assert bad.status_code == 400

    wp = client.post(
        "/api/close-records/workpapers",
        json={"period_end": "2026-03-31", "name": "Prepaids"},
    )
    assert wp.status_code == 201, wp.text
    wp_id = wp.json()["id"]
    note = client.post(f"/api/close-records/workpapers/{wp_id}/notes", json={"body": "Agreed to invoice"})
    assert note.status_code == 201, note.text
    listed = client.get("/api/close-records/workpapers", params={"period_end": "2026-03-31"}).json()
    assert [n["body"] for n in listed[0]["notes"]] == ["Agreed to invoice"]
    missing = client.post("/api/close-records/workpapers/999999/notes", json={"body": "x"})
    assert missing.status_code == 404
