"""Custom formula check route (Section 17), rough draft.

POST /api/reports/formulas/evaluate with {"formula": "...", "rows": {"name": amount}}
returns the value. Formulas are checked and evaluated by app/services/report_formulas;
nothing is stored and no ledger figure is read here.
"""

from typing import Optional

from fastapi import HTTPException
from pydantic import Field

from app.routes.reports._router import router
from app.schemas.common import StrictModel
from app.services.report_formulas import evaluate, validate

MAX_ROWS = 100


class FormulaRequest(StrictModel):
    formula: str = Field(max_length=200)
    rows: dict[str, Optional[float]] = Field(default_factory=dict)


@router.post("/formulas/evaluate")
def evaluate_formula(body: FormulaRequest):
    if len(body.rows) > MAX_ROWS:
        raise HTTPException(status_code=422, detail=f"at most {MAX_ROWS} rows")
    try:
        formula = validate(body.formula)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"formula": formula, "value": evaluate(formula, body.rows)}
