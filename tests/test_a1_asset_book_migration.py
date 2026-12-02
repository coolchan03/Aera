"""Upgrade a company with existing fixed assets without rewriting their history."""
from pathlib import Path
import sqlite3

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

import app
from app.models.fixed_assets import FixedAssetType, FixedAsset

ROOT = Path(app.__file__).resolve().parent.parent
BEFORE = "a84c5d62f9a7"
AFTER = "a85d6e73f0b8"


def config(path):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["database_url"] = "sqlite:///" + path.as_posix()
    return cfg


def records(path):
    with sqlite3.connect(path) as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name <> 'alembic_version'")]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        result = {}
        for name in names:
            cols = [r[1] for r in db.execute(f'PRAGMA table_info("{name}")') if r[1] != 'book_depreciable']
            result[name] = (cols, db.execute('SELECT '+','.join('"'+c+'"' for c in cols)+f' FROM "{name}"').fetchall())
        return result


def test_classification_upgrade_and_protected_downgrade(tmp_path):
    path = tmp_path / "asset-migration.db"
    cfg=config(path)
    command.upgrade(cfg, BEFORE)
    # Insert against the old schema, not the new ORM's additional column.
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO fixed_asset_types (id,name,depreciation_method,effective_life_years,is_active) VALUES (701,'Historical equipment','STRAIGHT_LINE',5,1)")
        db.execute("INSERT INTO fixed_assets (id,asset_number,name,asset_type_id,status,purchase_date,placed_in_service_date,purchase_price,salvage_value,accumulated_depreciation,last_depreciation_date) VALUES (702,'FA-HIST','Historical equipment',701,'REGISTERED','2020-01-01','2020-04-01',10000,1000,2400,'2024-01-01')")
        db.commit()
    before=records(path)
    command.upgrade(cfg, AFTER)
    assert records(path)==before
    engine=create_engine('sqlite:///'+path.as_posix())
    cols={c['name']:c for c in inspect(engine).get_columns('fixed_asset_types')}
    assert set(cols)==set(FixedAssetType.__table__.columns.keys()) and not cols['book_depreciable']['nullable']
    with Session(engine) as db:
        a=db.get(FixedAsset,702)
        assert a.asset_type.book_depreciable is True and str(a.accumulated_depreciation)=='2400.00'
    engine.dispose()
    command.downgrade(cfg, BEFORE)
    assert records(path)==before
    command.upgrade(cfg, AFTER)
    engine=create_engine('sqlite:///'+path.as_posix())
    with Session(engine) as db:
        db.add(FixedAssetType(name='Land classification',book_depreciable=False))
        db.commit()
    engine.dispose()
    preserved=records(path)
    with pytest.raises(RuntimeError,match='Nondepreciable asset types exist'):
        command.downgrade(cfg, BEFORE)
    assert records(path)==preserved
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()==(AFTER,)
        assert db.execute("SELECT book_depreciable FROM fixed_asset_types WHERE name='Land classification'").fetchone()==(0,)
