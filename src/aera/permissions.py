"""Explicit role-to-action authorization for sensitive accounting operations."""
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType


class PermissionDenied(PermissionError):
    pass


class Role(str, Enum):
    VIEWER = "viewer"
    BOOKKEEPER = "bookkeeper"
    ACCOUNTANT = "accountant"
    ADMIN = "admin"


_ACTIONS = {
    "view": {Role.VIEWER, Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "view_attachments": {Role.VIEWER, Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "view_bank_feed": {Role.VIEWER, Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "add_attachment": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "manage_bank_feed": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "review_import": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "post_journal": {Role.ACCOUNTANT, Role.ADMIN},
    "close_period": {Role.ACCOUNTANT, Role.ADMIN},
    "approve_taxora": {Role.ACCOUNTANT, Role.ADMIN},
    "create_backup": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "restore_backup": {Role.ADMIN},
    "manage_permissions": {Role.ADMIN},
    "manage_company": {Role.ACCOUNTANT, Role.ADMIN},
    "manage_payables": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "approve_payables": {Role.ACCOUNTANT, Role.ADMIN},
    "manage_drafts": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    # Preparing a proposal is read-only validation; publishing still requires
    # the separate post_journal permission and human approval workflow.
    "prepare_proposals": {Role.VIEWER, Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
}

# These operations change or approve company-owned accounting state.  A
# non-admin must be explicitly bound to a company before they can perform one.
# Read-only access remains compatible with unbound in-memory books.
_COMPANY_SCOPED_ACTIONS = {
    "manage_bank_feed",
    "review_import",
    "view_bank_feed",
    "post_journal",
    "close_period",
    "approve_taxora",
    "create_backup",
    "manage_company",
    "manage_payables",
    "approve_payables",
    "manage_drafts",
    "prepare_proposals",
}


@dataclass(frozen=True)
class UserPermissions:
    user_id: str
    role: Role
    company_ids: tuple = ()

    def __post_init__(self):
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValueError("User ID is required.")
        if not isinstance(self.role, Role):
            raise ValueError("Role must be explicit.")
        if not isinstance(self.company_ids, (tuple, list)) or any(
                not isinstance(company_id, str) or not company_id.strip() for company_id in self.company_ids):
            raise ValueError("Company scopes must be nonempty strings.")
        object.__setattr__(self, "user_id", self.user_id.strip())
        object.__setattr__(self, "company_ids", tuple(dict.fromkeys(
            company_id.strip() for company_id in self.company_ids)))

    def authorize(self, action, *, company_id=None):
        if not isinstance(action, str) or action.strip() not in _ACTIONS:
            raise PermissionDenied("Unknown action is denied by default.")
        action = action.strip()
        if self.role not in _ACTIONS[action]:
            raise PermissionDenied(f"Role {self.role.value} cannot perform {action}.")
        if self.role != Role.ADMIN and action in _COMPANY_SCOPED_ACTIONS and company_id is None:
            raise PermissionDenied("A company scope is required.")
        if company_id is not None:
            if not isinstance(company_id, str) or not company_id.strip():
                raise PermissionDenied("A company scope is required.")
            if self.role != Role.ADMIN and company_id.strip() not in self.company_ids:
                raise PermissionDenied("User is not authorized for this company.")
        return True


class PermissionBook:
    """Admin-managed user roles and company scopes with retained changes."""

    def __init__(self):
        self._users = {}
        self._history = []

    @staticmethod
    def _actor(actor):
        if not isinstance(actor, UserPermissions):
            raise PermissionDenied("An administrator identity is required.")
        actor.authorize("manage_permissions")
        return actor

    @property
    def users(self):
        return tuple(self._users[key] for key in sorted(self._users))

    @property
    def history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._history)

    def _removing_last_admin(self, user_id):
        admins = [user for user in self._users.values() if user.role is Role.ADMIN]
        return len(admins) == 1 and admins[0].user_id == user_id

    def add(self, actor, user_id, role, company_ids=()):
        self._actor(actor)
        user = UserPermissions(user_id, role, company_ids)
        if user.user_id in self._users:
            raise ValueError("User permissions already exist.")
        self._users[user.user_id] = user
        self._history.append({"action": "added", "user_id": user.user_id,
                              "actor_id": actor.user_id, "role": user.role.value,
                              "company_ids": user.company_ids})
        return user

    def update(self, actor, user_id, role, company_ids=()):
        self._actor(actor)
        key = user_id.strip() if isinstance(user_id, str) else user_id
        if key not in self._users:
            raise ValueError("User permissions were not found.")
        user = UserPermissions(key, role, company_ids)
        if self._users[key].role is Role.ADMIN and user.role is not Role.ADMIN \
                and self._removing_last_admin(key):
            raise PermissionDenied("The last administrator cannot be demoted.")
        self._users[key] = user
        self._history.append({"action": "updated", "user_id": key,
                              "actor_id": actor.user_id, "role": user.role.value,
                              "company_ids": user.company_ids})
        return user

    def remove(self, actor, user_id):
        self._actor(actor)
        key = user_id.strip() if isinstance(user_id, str) else user_id
        if key not in self._users:
            raise ValueError("User permissions were not found.")
        if self._removing_last_admin(key):
            raise PermissionDenied("The last administrator cannot be removed.")
        removed = self._users.pop(key)
        self._history.append({"action": "removed", "user_id": key,
                              "actor_id": actor.user_id, "role": removed.role.value,
                              "company_ids": removed.company_ids})
        return removed

    def get(self, user_id):
        key = user_id.strip() if isinstance(user_id, str) else user_id
        if key not in self._users:
            raise ValueError("User permissions were not found.")
        return self._users[key]

    def authorize_user(self, user_id, action, *, company_id=None):
        user = self.get(user_id)
        user.authorize(action, company_id=company_id)
        return user
