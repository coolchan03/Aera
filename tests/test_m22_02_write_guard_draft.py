"""DRAFT M22.02. Expected: admin and bookkeeper may write; readonly and accountant are
refused at the service; 50 concurrent increments under the lock all apply (no lost update)."""

import threading

import pytest

from app.models.users import ROLE_ADMIN, ROLE_BOOKKEEPER, ROLE_ACCOUNTANT, ROLE_READONLY
from app.services.write_guard import WriteDenied, require_write, serialized_write


@pytest.mark.parametrize("role", [ROLE_ADMIN, ROLE_BOOKKEEPER])
def test_writers_allowed(role):
    require_write(role)


@pytest.mark.parametrize("role", [ROLE_READONLY, ROLE_ACCOUNTANT])
def test_non_writers_refused(role):
    with pytest.raises(WriteDenied):
        require_write(role)


def test_concurrent_writes_are_serialized_without_lost_updates():
    state = {"n": 0}

    def bump():
        value = state["n"]
        state["n"] = value + 1  # read-modify-write; the lock must make it atomic

    threads = [threading.Thread(target=serialized_write, args=(ROLE_ADMIN, bump)) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["n"] == 50
