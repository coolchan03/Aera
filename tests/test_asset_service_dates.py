# ruff: noqa: F811
# Pytest resolves the imported fixtures by their parameter names.
"""Purchase and service dates on real register, journal and migration paths."""

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.orm import Session

from app.models.accounts import Account, AccountType
from app.models.transactions import Transaction
from app.services.accounting import create_journal_entry
from tests.test_fixed_asset_acquisition import equipment_type  # noqa: F401
from tests.test_models_match_migrations import _cfg, migrated_client  # noqa: F401

URL = "/api/fixed-assets"
PURCHASE = "2026-01-15"
SERVICE = "2026-04-20"
PREVIOUS_REVISION = "c1128e5a7d0f"


def register(client, asset_type, **changes):
    return client.post(
        URL,
        json={
            "name": "Laser cutter",
            "asset_type_id": asset_type["id"],
            "purchase_date": PURCHASE,
            "purchase_price": "12000",
            "salvage_value": "2400",
            **changes,
        },
    )


def run(client, day):
    response = client.post(f"{URL}/run-depreciation", json={"run_date": day})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("method", "charge"),
    [
        ("straight_line", Decimal("160.00")),
        ("declining_balance", Decimal("200.00")),
    ],
)
def test_paid_purchase_and_depreciation_keep_distinct_dates(
    client,
    db_session,
    seed_accounts,
    equipment_type,
    method,
    charge,
):
    if method == "declining_balance":
        edit = client.put(
            f"{URL}/types/{equipment_type['id']}",
            json={
                "depreciation_method": method,
                "annual_rate": "0.20",
            },
        )
        assert edit.status_code == 200, edit.text
    response = register(
        client,
        equipment_type,
        placed_in_service_date=SERVICE,
        acquisition={"method": "paid_from", "account_id": seed_accounts["1000"].id},
    )
    assert response.status_code == 201, response.text
    asset = response.json()
    assert (
        asset["purchase_date"] == PURCHASE
        and asset["placed_in_service_date"] == SERVICE
    )
    purchase = (
        db_session.query(Transaction).filter_by(source_type="asset_acquisition").one()
    )
    assert purchase.date == date.fromisoformat(PURCHASE)
    path = f"{URL}/{asset['id']}"
    assert (
        client.put(path, json={"placed_in_service_date": "2026-02-28"}).status_code
        == 400
    )
    for day in ("2026-04-19", SERVICE, "2026-05-19"):
        assert run(client, day) == {"posted": 0, "skipped": 1, "total": 0}
    assert (
        db_session.query(Transaction).filter_by(source_type="depreciation").count() == 0
    )
    # Straight line: 9,600 / 60 months. Declining: 20% of 12,000 / 12.
    assert Decimal(str(run(client, "2026-05-20")["total"])) == charge
    assert run(client, "2026-05-20")["posted"] == 0
    entry = db_session.query(Transaction).filter_by(source_type="depreciation").one()
    assert entry.source_id == asset["id"]
    assert {line.account_id: (line.debit, line.credit) for line in entry.lines} == {
        equipment_type["depreciation_expense_account_id"]: (charge, Decimal("0")),
        equipment_type["accumulated_depreciation_account_id"]: (Decimal("0"), charge),
    }


def test_legacy_date_edits_and_depreciation_protection(client, equipment_type):
    asset = register(client, equipment_type).json()
    assert asset.get("placed_in_service_date") == PURCHASE
    path = f"{URL}/{asset['id']}"

    def change(**fields):
        return client.put(path, json=fields)

    # Old clients can correct a purchase date before any financial history.
    assert (
        change(purchase_date="2026-02-15").json()["placed_in_service_date"]
        == "2026-02-15"
    )
    assert change(placed_in_service_date=SERVICE).status_code == 200
    assert (
        change(purchase_date="2026-02-16").json()["placed_in_service_date"] == SERVICE
    )
    assert change(purchase_date="2026-04-21").status_code == 400
    assert change(placed_in_service_date=None).status_code == 422
    assert run(client, "2026-05-20")["posted"] == 1
    assert change(placed_in_service_date="2026-04-21").status_code == 400
    assert change(purchase_date="2026-01-01").status_code == 400
    assert (
        change(name="Cutting station", placed_in_service_date=SERVICE).status_code
        == 200
    )
    assert client.get(path).json()["placed_in_service_date"] == SERVICE


def test_disposal_freezes_service_date(client, equipment_type, seed_accounts):
    result = register(client, equipment_type, placed_in_service_date=SERVICE)
    assert result.status_code == 201, result.text
    path = f"{URL}/{result.json()['id']}"
    sold = client.post(
        f"{path}/dispose",
        json={
            "disposal_date": "2026-04-21",
            "proceeds": "12000",
            "deposit_account_id": seed_accounts["1000"].id,
        },
    )
    assert sold.status_code == 200, sold.text
    assert (
        client.put(path, json={"placed_in_service_date": PURCHASE}).status_code == 400
    )
    assert client.get(path).json()["placed_in_service_date"] == SERVICE


def test_service_before_purchase_refused_without_writes(
    client, db_session, equipment_type, seed_accounts
):
    result = register(
        client,
        equipment_type,
        placed_in_service_date="2026-01-14",
        acquisition={"method": "paid_from", "account_id": seed_accounts["1000"].id},
    )
    assert result.status_code == 400, result.text
    assert client.get(URL).json() == []
    assert (
        db_session.query(Transaction).filter_by(source_type="asset_acquisition").count()
        == 0
    )


@pytest.mark.parametrize(
    ("as_of", "taken", "first_run"),
    [
        ("2026-02-10", "0", "2026-05-20"),
        ("2026-06-10", "320", "2026-07-10"),
    ],
)
def test_opening_cutoff_and_service_date_both_apply(
    client, equipment_type, as_of, taken, first_run
):
    result = register(
        client,
        equipment_type,
        placed_in_service_date=SERVICE,
        acquisition={
            "method": "opening_balance",
            "as_of": as_of,
            "accumulated_depreciation": taken,
        },
    )
    assert result.status_code == 201, result.text
    assert run(client, "2026-04-19")["posted"] == 0
    assert Decimal(str(run(client, first_run)["total"])) == Decimal("160.00")
    [asset] = client.get(URL).json()
    assert Decimal(str(asset["accumulated_depreciation"])) == Decimal(taken) + Decimal(
        "160.00"
    )


def test_opening_depreciation_before_service_refused_atomically(
    client, db_session, equipment_type
):
    opening = {
        "method": "opening_balance",
        "as_of": "2026-02-10",
        "accumulated_depreciation": "1",
    }
    reg = register(
        client, equipment_type, placed_in_service_date=SERVICE, acquisition=opening
    )
    assert reg.status_code == 400, reg.text
    assert client.get(URL).json() == []
    reg = register(client, equipment_type, placed_in_service_date=SERVICE)
    assert reg.status_code == 201, reg.text
    path = f"{URL}/{reg.json()['id']}"
    assert client.post(f"{path}/post-purchase", json=opening).status_code == 400
    assert not client.get(path).json()["posted"]
    assert (
        db_session.query(Transaction).filter_by(source_type="opening_balance").count()
        == 0
    )


def test_csv_validates_each_service_date(client, equipment_type):
    csv = (
        "name,asset_type,purchase_date,purchase_price,placed_in_service_date\n"
        "Cutter,Equipment,2026-01-15,12000,2026-04-20\n"
        "Early,Equipment,2026-01-15,12000,2026-01-14\n"
        "Bad,Equipment,2026-01-15,12000,January\n"
        "Legacy,Equipment,2026-01-15,12000,\n"
    )
    result = client.post(
        f"{URL}/import-csv", files={"file": ("assets.csv", csv, "text/csv")}
    ).json()
    assert result["imported"] == 2
    assert [err["row"] for err in result["errors"]] == [3, 4]
    assert {a["name"]: a["placed_in_service_date"] for a in client.get(URL).json()} == {
        "Cutter": SERVICE,
        "Legacy": PURCHASE,
    }


def test_fresh_migrated_company_registers_both_dates(migrated_client):
    c = migrated_client
    t = c.post(
        f"{URL}/types", json={"name": "New equipment", "effective_life_years": 5}
    )
    assert t.status_code == 201, t.text
    for changes, expected in [
        ({}, PURCHASE),
        ({"placed_in_service_date": SERVICE}, SERVICE),
    ]:
        created = register(c, t.json(), **changes)
        assert created.status_code == 201, created.text
        assert created.json().get("placed_in_service_date") == expected


def test_upgrade_preserves_old_assets_and_posted_journal(tmp_path):
    path = tmp_path / "old.db"
    config = _cfg(path)
    # Seed at head so the ORM matches the schema, then walk back to the old one.
    command.upgrade(config, "head")
    engine = sa.create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        expense = Account(name="Prior expense", account_type=AccountType.EXPENSE)
        accum = Account(name="Prior accumulated", account_type=AccountType.ASSET)
        db.add_all([expense, accum])
        db.flush()
        db.execute(
            sa.text("""
            INSERT INTO fixed_asset_types (id,name,depreciation_method,effective_life_years,is_active,
            accumulated_depreciation_account_id,depreciation_expense_account_id)
            VALUES (901,'Legacy equipment','STRAIGHT_LINE',5,1,:a,:e)"""),
            {"a": accum.id, "e": expense.id},
        )
        for id_, status in [(902, "REGISTERED"), (903, "DISPOSED")]:
            db.execute(
                sa.text("""
                INSERT INTO fixed_assets (id,asset_number,name,asset_type_id,status,purchase_date,
                placed_in_service_date,purchase_price,salvage_value,accumulated_depreciation,
                last_depreciation_date,disposal_date)
                VALUES (:id,:num,'Legacy cutter',901,:status,'2026-01-15','2026-01-15',12000,2400,320,
                '2026-03-15',:disposed)"""),
                {
                    "id": id_,
                    "num": f"FA-{id_}",
                    "status": status,
                    "disposed": "2026-03-18" if status == "DISPOSED" else None,
                },
            )
        create_journal_entry(
            db,
            date(2026, 3, 15),
            "Prior depreciation",
            [
                {"account_id": expense.id, "debit": Decimal("320.00"), "credit": 0},
                {"account_id": accum.id, "debit": 0, "credit": Decimal("320.00")},
            ],
            source_type="depreciation",
            source_id=902,
        )
        db.commit()
    engine.dispose()
    command.downgrade(config, PREVIOUS_REVISION)

    def snapshot():
        with sqlite3.connect(path) as con:
            # Compare the columns that existed before the upgrade (the approval
            # columns are new in head and are NULL on every row).
            tx_cols = ",".join(
                r[1] for r in con.execute("PRAGMA table_info(transactions)")
                if r[1] not in ("adjustment_approved_by", "adjustment_approved_at")
            )
            assets = con.execute(
                "SELECT id,status,purchase_date,purchase_price,salvage_value,"
                "accumulated_depreciation,last_depreciation_date,disposal_date FROM fixed_assets ORDER BY id"
            ).fetchall()
            return (
                assets,
                con.execute(f"SELECT {tx_cols} FROM transactions ORDER BY id").fetchall(),
                con.execute("SELECT * FROM transaction_lines ORDER BY id").fetchall(),
            )

    original = snapshot()
    command.upgrade(config, "head")
    assert snapshot() == original
    with sqlite3.connect(path) as con:
        assert "placed_in_service_date" in {
            c[1] for c in con.execute("PRAGMA table_info(fixed_assets)")
        }
        assert con.execute(
            "SELECT placed_in_service_date FROM fixed_assets ORDER BY id"
        ).fetchall() == [
            (PURCHASE,),
            (PURCHASE,),
        ]
    from app.services.fixed_assets import run_depreciation

    with Session(engine) as db:
        assert run_depreciation(db, date(2026, 3, 15))["posted"] == 0
        assert Decimal(
            str(run_depreciation(db, date(2026, 4, 15))["total"])
        ) == Decimal("160.00")
    engine.dispose()
