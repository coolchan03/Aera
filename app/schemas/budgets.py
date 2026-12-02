from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator
from app.schemas.common import StrictModel, MIN_REQUEST_YEAR, MAX_REQUEST_YEAR, BIGINT_MAX


class BudgetCreate(StrictModel):
    account_id: int = Field(ge=1, le=BIGINT_MAX, strict=True)
    year: int = Field(ge=MIN_REQUEST_YEAR, le=MAX_REQUEST_YEAR, strict=True)
    month: int = Field(ge=1, le=12, strict=True)
    amount: Decimal = Field(max_digits=15, decimal_places=2)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_bool(cls, value):
        if isinstance(value, bool):
            raise ValueError("Budget amount must be a monetary number.")
        return value


class BudgetUpdate(StrictModel):
    amount: Optional[Decimal] = None


class BudgetResponse(BaseModel):
    id: int
    account_id: int
    year: int
    month: int
    amount: Decimal
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class BudgetSeedRequest(StrictModel):
    source: Literal["budget", "actual"]
    source_year: int = Field(ge=MIN_REQUEST_YEAR, le=MAX_REQUEST_YEAR, strict=True)
    target_year: int = Field(ge=MIN_REQUEST_YEAR, le=MAX_REQUEST_YEAR, strict=True)
    adjust_percent: Decimal = Field(default=Decimal("0"), ge=-100, le=1000, decimal_places=2)
    basis: Literal["cash", "accrual"] | None = None
    exclude_adjusting: bool = False

    @field_validator("adjust_percent", mode="before")
    @classmethod
    def reject_bool(cls, value):
        if isinstance(value, bool):
            raise ValueError("Budget adjustment must be a percentage number.")
        return value


class BudgetSeedApply(BudgetSeedRequest):
    review_token: str = Field(pattern=r"^[0-9a-f]{64}$")
