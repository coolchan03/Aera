# DRAFT (M22.02): service-level role check and serialized writes.
# Mirrors app/routes/_roles.py: readonly and accountant cannot write.

from __future__ import annotations

import threading

from app.models.users import ROLE_ACCOUNTANT, ROLE_READONLY

_WRITE_DENIED = {ROLE_READONLY, ROLE_ACCOUNTANT}
_ledger_lock = threading.Lock()


class WriteDenied(Exception):
    pass


def require_write(role: str) -> None:
    if role in _WRITE_DENIED:
        raise WriteDenied(f"role {role} cannot write")


def serialized_write(role: str, fn, *args, **kwargs):
    """Run a write under the ledger lock so conflicting writes apply one at a time."""
    require_write(role)
    with _ledger_lock:
        return fn(*args, **kwargs)
