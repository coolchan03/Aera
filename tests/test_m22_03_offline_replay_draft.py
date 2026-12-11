"""DRAFT M22.03. Expected: first replay applies and bumps version to 1; replaying the same
op id again is a duplicate with no second change; an op based on version 0 after the
server is at version 1 is a conflict and leaves the data untouched."""

from app.services.offline_replay import OfflineReplayer


def test_replay_applies_once_and_duplicate_is_noop():
    r = OfflineReplayer()
    op = {"op_id": "o-1", "base_version": 0, "key": "memo", "value": "draft A"}
    assert r.replay(op) == "applied"
    assert r.replay(op) == "duplicate"
    assert r.version == 1 and r.data == {"memo": "draft A"}


def test_stale_offline_edit_is_a_conflict_not_an_overwrite():
    r = OfflineReplayer()
    r.replay({"op_id": "o-1", "base_version": 0, "key": "memo", "value": "server edit"})
    result = r.replay({"op_id": "o-2", "base_version": 0, "key": "memo", "value": "offline edit"})
    assert result == "conflict"
    assert r.data == {"memo": "server edit"}
    assert r.conflicts == [{"op_id": "o-2", "base_version": 0, "current_version": 1}]
