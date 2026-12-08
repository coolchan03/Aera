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
    "manage_drafts": {Role.BOOKKEEPER, Role.ACCOUNTANT, Role.ADMIN},
}

# These operations change or approve company-owned accounting state.  A
# non-admin must be explicitly bound to a company before they can perform one.
# Read-only access remains compatible with unbound in-memory books.
_COMPANY_SCOPED_ACTIONS = {
    "review_import",
    "view_bank_feed",
    "post_journal",
    "close_period",
    "approve_taxora",
    "create_backup",
    "manage_company",
    "manage_drafts",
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
