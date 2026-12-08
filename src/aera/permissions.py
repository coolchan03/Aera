"""Explicit role-to-action authorization for sensitive accounting operations."""
from dataclasses import dataclass
from enum import Enum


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
    "add_attachment": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "review_import": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "post_journal": {Role.ACCOUNTANT, Role.ADMIN},
    "close_period": {Role.ACCOUNTANT, Role.ADMIN},
    "approve_taxora": {Role.ACCOUNTANT, Role.ADMIN},
    "create_backup": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
    "restore_backup": {Role.ADMIN},
    "manage_permissions": {Role.ADMIN},
    "manage_company": {Role.ACCOUNTANT, Role.ADMIN},
}


@dataclass(frozen=True)
class UserPermissions:
    user_id: str
    role: Role

    def __post_init__(self):
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValueError("User ID is required.")
        if not isinstance(self.role, Role):
            raise ValueError("Role must be explicit.")
        object.__setattr__(self, "user_id", self.user_id.strip())

    def authorize(self, action):
        if not isinstance(action, str) or action.strip() not in _ACTIONS:
            raise PermissionDenied("Unknown action is denied by default.")
        action = action.strip()
        if self.role not in _ACTIONS[action]:
            raise PermissionDenied(f"Role {self.role.value} cannot perform {action}.")
        return True
