"""DRAFT M21.05 (interfaces only, no real endpoints or credentials).
Expected: a connector registered with ref 'cred-ollama-1' and scope 'read' may read and
may not write; an unknown connector is refused; a secret-looking value is refused at
registration; a duplicate name is refused; the description never contains a secret."""

import pytest

from app.services.connector_registry import ConnectorError, ConnectorRegistry


def test_scoped_connector_reads_but_cannot_write():
    reg = ConnectorRegistry()
    reg.register("ollama-local", "cred-ollama-1", {"read"})
    reg.check("ollama-local", "read")
    with pytest.raises(ConnectorError):
        reg.check("ollama-local", "write")


def test_unknown_connector_is_refused():
    with pytest.raises(ConnectorError):
        ConnectorRegistry().check("nope", "read")


def test_secret_value_is_refused_at_registration():
    with pytest.raises(ConnectorError):
        ConnectorRegistry().register("atlas", "sk-live-abc123", {"read"})


def test_duplicate_name_is_refused():
    reg = ConnectorRegistry()
    reg.register("openclaw", "cred-oc-1", {"read"})
    with pytest.raises(ConnectorError):
        reg.register("openclaw", "cred-oc-2", {"read"})


def test_description_holds_reference_not_secret():
    reg = ConnectorRegistry()
    reg.register("atlas", "cred-atlas-7", {"read", "report"})
    d = reg.describe("atlas")
    assert d == {"name": "atlas", "credential_ref": "cred-atlas-7", "scopes": ["read", "report"]}
