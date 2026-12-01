"""Statement template identifiers resolve only inside the authenticated company."""

from fastapi.testclient import TestClient

from app.main import app
from tests.test_served_companies import (  # noqa: F401
    A_PW,
    B_PW,
    _sign_in,
    served,
)


def test_same_template_number_cannot_cross_company_files(served):  # noqa: F811
    alpha, bravo = TestClient(app), TestClient(app)
    assert _sign_in(alpha, "pat", A_PW).status_code == 200
    assert _sign_in(bravo, "lee", B_PW, company="bravo.db").status_code == 200
    saved = []
    for client, note in (
        (alpha, "Alpha private disclosure"),
        (bravo, "Bravo private disclosure"),
    ):
        result = client.post(
            "/api/saved-reports",
            json={
                "name": "Same template number",
                "report_type": "financial_statements",
                "parameters": {"notes": note},
            },
        )
        assert result.status_code == 201, result.text
        saved.append(result.json())
    assert saved[0]["id"] == saved[1]["id"]
    for client, own, other in (
        (alpha, saved[0], saved[1]),
        (bravo, saved[1], saved[0]),
    ):
        result = client.get(
            "/api/reports/financial-statements/print",
            params={
                "start_date": "2025-01-01",
                "end_date": "2025-12-31",
                "template_id": own["id"],
            },
        )
        assert result.status_code == 200, result.text
        assert own["parameters"]["notes"] in result.text
        assert other["parameters"]["notes"] not in result.text
