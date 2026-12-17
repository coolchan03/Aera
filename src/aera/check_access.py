"""Role-gated access rules for voiding and reprinting checks, with an audit log.

Roles and the action grants are a caller-visible policy in this module. Every decision,
allowed or denied, is recorded with actor, reason and check number.
"""
from dataclasses import dataclass

ROLE_ACTIONS = {
    "clerk": frozenset({"issue"}),
    "accountant": frozenset({"issue", "void", "reprint"}),
    "administrator": frozenset({"issue", "void", "reprint"}),
}


class CheckAccessError(PermissionError):
    pass


@dataclass(frozen=True)
class AccessEvent:
    outcome: str
    role: str
    action: str
    check_number: object
    actor: str
    reason: str


class CheckAccessPolicy:
    def __init__(self):
        self._log = []

    @property
    def log(self):
        return tuple(self._log)

    def authorize(self, role, action, check_number=None, actor="", reason=""):
        allowed = role in ROLE_ACTIONS and action in ROLE_ACTIONS[role]
        outcome = "allowed" if allowed else "denied"
        self._log.append(AccessEvent(outcome, role, action, check_number, actor, reason))
        if not allowed:
            if role not in ROLE_ACTIONS:
                raise CheckAccessError(f"unknown role {role!r}")
            if action not in {a for grants in ROLE_ACTIONS.values() for a in grants}:
                raise CheckAccessError(f"unknown action {action!r}")
            raise CheckAccessError(f"role {role!r} may not {action} checks")
        return True
