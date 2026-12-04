"""4.2: a purchase order can be received against (checklist 4.2).

POST /api/purchase-orders/{id}/receive takes the quantities that arrived
on each line. It moves each line's received quantity up, refuses more than
was ordered, leaves the PO partly received until every line is in, and
refuses a PO that was never sent.
"""

from decimal import Decimal

from app.models.contacts import Vendor
from app.models.purchase_orders import POStatus, PurchaseOrder


def _sent_po(client, db_session, qty=10):
    vendor = Vendor(name="Receive Test Vendor")
    db_session.add(vendor)
    db_session.commit()
    r = client.post(
        "/api/purchase-orders",
        json={
            "vendor_id": vendor.id,
            "date": "2026-03-01",
            "lines": [
                {"description": "Lumber", "quantity": qty, "rate": 4},
                {"description": "Nails", "quantity": 2, "rate": 10},
            ],
        },
    )
    assert r.status_code == 201, r.text
    po = r.json()
    row = db_session.get(PurchaseOrder, po["id"])
    row.status = POStatus.SENT
    db_session.commit()
    return po


def _line_ids(po):
    return [ln["id"] for ln in po["lines"]]


def test_a_partial_receipt_marks_the_po_partly_received(client, db_session):
    po = _sent_po(client, db_session)
    lumber = _line_ids(po)[0]
    r = client.post(
        f"/api/purchase-orders/{po['id']}/receive",
        json={"lines": [{"line_id": lumber, "quantity": 4}]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "partial"
    got = {ln["id"]: Decimal(str(ln["received_qty"])) for ln in body["lines"]}
    assert got[lumber] == 4
    assert got[_line_ids(po)[1]] == 0


def test_receiving_every_line_in_full_marks_the_po_received(client, db_session):
    po = _sent_po(client, db_session)
    ids = _line_ids(po)
    r = client.post(
        f"/api/purchase-orders/{po['id']}/receive",
        json={
            "lines": [
                {"line_id": ids[0], "quantity": 10},
                {"line_id": ids[1], "quantity": 2},
            ]
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "received"


def test_more_than_was_ordered_is_refused(client, db_session):
    po = _sent_po(client, db_session)
    lumber = _line_ids(po)[0]
    r = client.post(
        f"/api/purchase-orders/{po['id']}/receive",
        json={"lines": [{"line_id": lumber, "quantity": 11}]},
    )
    assert r.status_code == 400, r.text
    assert "more than" in r.json()["detail"].lower()


def test_receipts_add_up_across_calls(client, db_session):
    po = _sent_po(client, db_session)
    lumber = _line_ids(po)[0]
    for qty in (3, 3):
        r = client.post(
            f"/api/purchase-orders/{po['id']}/receive",
            json={"lines": [{"line_id": lumber, "quantity": qty}]},
        )
        assert r.status_code == 200, r.text
    over = client.post(
        f"/api/purchase-orders/{po['id']}/receive",
        json={"lines": [{"line_id": lumber, "quantity": 5}]},
    )
    assert over.status_code == 400
    got = {ln["id"]: ln["received_qty"] for ln in over.json().get("lines", [])}
    assert got == {} or got[lumber] == 6


def test_a_draft_po_cannot_be_received(client, db_session):
    vendor = Vendor(name="Draft Vendor")
    db_session.add(vendor)
    db_session.commit()
    po = client.post(
        "/api/purchase-orders",
        json={
            "vendor_id": vendor.id,
            "date": "2026-03-01",
            "lines": [{"description": "Bolts", "quantity": 1, "rate": 1}],
        },
    ).json()
    r = client.post(
        f"/api/purchase-orders/{po['id']}/receive",
        json={"lines": [{"line_id": _line_ids(po)[0], "quantity": 1}]},
    )
    assert r.status_code == 400, r.text


def test_a_line_from_another_po_is_refused(client, db_session):
    po = _sent_po(client, db_session)
    other = _sent_po(client, db_session)
    r = client.post(
        f"/api/purchase-orders/{po['id']}/receive",
        json={"lines": [{"line_id": _line_ids(other)[0], "quantity": 1}]},
    )
    assert r.status_code == 400, r.text
