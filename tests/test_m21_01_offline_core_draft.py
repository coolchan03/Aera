"""DRAFT M21.01: core invoice and payment workflow with network sockets disabled.
Expected: the same hand-computed result as M08.01 (invoice 100, paid 40 -> A/R 60.00),
with outbound connections and DNS lookups refused, so no AI or network call can be made."""

import socket
from decimal import Decimal

import pytest

from app.models.contacts import Customer


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("network disabled for M21.01")
    # outbound connect and name lookup only; local socketpair used by the test client stays available
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def test_core_workflow_completes_with_network_disabled(client, db_session, seed_accounts, no_network):
    cust = Customer(name="Offline Core Customer", is_active=True)
    db_session.add(cust)
    db_session.commit()
    inv = client.post("/api/invoices", json={
        "customer_id": cust.id, "date": "2026-07-01", "tax_rate": 0,
        "lines": [{"description": "Work", "quantity": 1, "rate": 100}],
    })
    assert inv.status_code == 201, inv.text
    pay = client.post("/api/payments", json={
        "customer_id": cust.id, "date": "2026-07-15", "amount": 40,
        "allocations": [{"invoice_id": inv.json()["id"], "amount": 40}],
    })
    assert pay.status_code == 201, pay.text
    after = client.get(f"/api/invoices/{inv.json()['id']}").json()
    assert Decimal(str(after["balance_due"])) == Decimal("60.00")
