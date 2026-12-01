"""Legacy ORM inserts and CSV row isolation on file-backed company databases."""

from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.orm import Session

from app.database import Base
from app.models.fixed_assets import FixedAsset, FixedAssetType
from app.services.fixed_assets import import_assets_csv
from tests.test_models_match_migrations import _cfg


@pytest.fixture
def company(tmp_path, request):
    path = tmp_path / "company.db"
    engine = sa.create_engine(f"sqlite:///{path}")
    if getattr(request, "param", "fresh") == "upgrade":
        config = _cfg(path)
        command.upgrade(config, "c1128e5a7d0f")
        command.upgrade(config, "head")
    else:
        Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(FixedAssetType(name="Tools"))
        db.commit()
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.mark.parametrize("company", ["fresh", "upgrade"], indirect=True)
def test_legacy_orm_insert_defaults_to_its_own_purchase_date(company):
    with Session(company) as db:
        type_id = db.query(FixedAssetType.id).filter_by(name="Tools").scalar()
        for number, purchase, fields in [
            ("A", date(2026, 1, 1), {}),
            ("B", date(2026, 2, 1), {}),
            ("C", date(2026, 2, 1), {"placed_in_service_date": date(2026, 3, 1)}),
        ]:
            db.add(
                FixedAsset(
                    asset_number=number,
                    name=number,
                    asset_type_id=type_id,
                    purchase_price=Decimal("240"),
                    purchase_date=purchase,
                    **fields,
                )
            )
        db.commit()
    with Session(company) as db:
        assert db.scalars(
            sa.select(FixedAsset.placed_in_service_date).order_by(
                FixedAsset.asset_number
            )
        ).all() == [
            date(2026, 1, 1),
            date(2026, 2, 1),
            date(2026, 3, 1),
        ]


CSV = """name,asset_type,purchase_date,purchase_price
First,Tools,2026-01-01,1200
Refused,Tools,2026-01-01,1200
Last,Tools,2026-01-01,1200
"""


def test_rejected_insert_preserves_neighboring_csv_rows(company):
    with company.begin() as connection:
        connection.exec_driver_sql(
            """CREATE TRIGGER reject_one BEFORE INSERT ON fixed_assets
            WHEN NEW.name = 'Refused' BEGIN SELECT RAISE(ABORT, 'test rejection'); END"""
        )
    with Session(company) as db:
        result = import_assets_csv(db, CSV)
    assert result["imported"] == 2
    assert [error["row"] for error in result["errors"]] == [3]
    with Session(company) as db:
        rows = db.execute(
            sa.select(FixedAsset.name, FixedAsset.asset_number).order_by(FixedAsset.id)
        ).all()
        assert rows == [("First", "FA-0001"), ("Last", "FA-0002")]


def test_released_import_rows_roll_back_with_outer_transaction(company):
    with Session(company) as db:

        @sa.event.listens_for(db, "before_commit")
        def refuse_batch(session):
            if not session.in_nested_transaction():
                assert session.query(FixedAsset).count() == 3
                raise RuntimeError("Final commit refused")

        with pytest.raises(RuntimeError, match="Final commit refused"):
            import_assets_csv(db, CSV)
        db.rollback()
    with Session(company) as db:
        assert db.query(FixedAsset).count() == 0
