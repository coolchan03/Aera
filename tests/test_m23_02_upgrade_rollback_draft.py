"""DRAFT M23.02 on a synthetic company file (no real migration is run here).
Expected: snapshot before an 'upgrade' (new column, new row) then restore returns the
original rows and no new column; a restored company matches the snapshot row for row."""

import sqlite3

from app.services.company_backup import restore, snapshot


def _rows(path):
    with sqlite3.connect(path) as c:
        return c.execute("select id, name from customer order by id").fetchall()


def test_upgrade_then_rollback_restores_original_company(tmp_path):
    db = tmp_path / "company.sqlite"
    with sqlite3.connect(db) as c:
        c.execute("create table customer (id integer primary key, name text)")
        c.executemany("insert into customer (name) values (?)", [("Acme",), ("Birch",)])
    before = _rows(db)
    snap = tmp_path / "pre-upgrade.sqlite"
    snapshot(db, snap)

    # simulated upgrade: schema change and new data
    with sqlite3.connect(db) as c:
        c.execute("alter table customer add column tier text")
        c.execute("insert into customer (name, tier) values ('Cedar', 'gold')")
    assert len(_rows(db)) == 3

    restore(snap, db)  # rollback
    assert _rows(db) == before == [(1, "Acme"), (2, "Birch")]
    with sqlite3.connect(db) as c:
        cols = [r[1] for r in c.execute("pragma table_info(customer)")]
    assert cols == ["id", "name"]
