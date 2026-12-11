"""DRAFT M08.04: 1099 eligibility is exposed in the vendor summary API.
Expected: a vendor saved with is_1099_eligible True reports true; one saved with False
reports false; is_1099_vendor is reported separately and is not used as a stand-in."""

from app.models.contacts import Vendor


def test_vendor_summary_exposes_1099_eligibility(client, db_session):
    eligible = Vendor(name="Eligible Sub", is_active=True, is_1099_eligible=True, is_1099_vendor=False)
    not_eligible = Vendor(name="Corp Vendor", is_active=True, is_1099_eligible=False, is_1099_vendor=False)
    db_session.add_all([eligible, not_eligible])
    db_session.commit()
    a = client.get(f"/api/vendors/{eligible.id}/summary").json()
    b = client.get(f"/api/vendors/{not_eligible.id}/summary").json()
    assert a["is_1099_eligible"] is True and a["is_1099_vendor"] is False
    assert b["is_1099_eligible"] is False
