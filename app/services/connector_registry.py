# DRAFT (M21.05): connector interfaces with scoped credentials. No endpoints are configured
# here. A connector holds a credential reference (an id), never a secret value, and can use
# only the scopes granted to it. Secret-looking values are refused at registration.

from __future__ import annotations

SECRET_PREFIXES = ("sk-", "sk_", "pat_", "ghp_", "xoxb-")


class ConnectorError(Exception):
    pass


class ConnectorRegistry:
    def __init__(self):
        self._connectors: dict[str, dict] = {}

    def register(self, name: str, credential_ref: str, scopes: set[str]) -> None:
        if any(credential_ref.startswith(p) for p in SECRET_PREFIXES):
            raise ConnectorError("secret-looking value refused; store a reference id instead")
        if name in self._connectors:
            raise ConnectorError(f"connector {name} already registered")
        self._connectors[name] = {"credential_ref": credential_ref, "scopes": set(scopes)}

    def check(self, name: str, scope: str) -> None:
        conn = self._connectors.get(name)
        if conn is None:
            raise ConnectorError(f"unknown connector {name}")
        if scope not in conn["scopes"]:
            raise ConnectorError(f"{name} lacks scope {scope}")

    def describe(self, name: str) -> dict:
        conn = self._connectors[name]
        return {"name": name, "credential_ref": conn["credential_ref"], "scopes": sorted(conn["scopes"])}
