"""Explicit decimal-string terms for a nonposting planning scenario."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
import re

from pydantic import BeforeValidator, Field, StrictBool, StrictInt, model_validator
from app.schemas.common import StrictModel, MAX_LINE_AMOUNT


def decimal_text(value, places):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,13}(?:\.[0-9]{1,' + str(places) + r'})?', value):
        raise ValueError(f'Use a nonnegative decimal string with up to {places} decimal places.')
    return Decimal(value)

def iso_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('Use an ISO calendar date (YYYY-MM-DD).')
    return date.fromisoformat(value)


CalendarDate = Annotated[date, BeforeValidator(iso_date)]
Money = Annotated[Decimal, BeforeValidator(lambda v: decimal_text(v,2)), Field(ge=0,le=MAX_LINE_AMOUNT)]
Rate = Annotated[Decimal, BeforeValidator(lambda v: decimal_text(v,6)), Field(ge=0,le=100)]
Period = Annotated[StrictInt, Field(ge=1, le=600)]
Frequency = Literal['weekly','biweekly','monthly','quarterly','annual']
CompoundFrequency = Literal['daily','weekly','biweekly','monthly','quarterly','annual']


class RateChange(StrictModel):
    period: Period
    apr_percent: Rate


class ExtraPrincipal(StrictModel):
    period: Period
    amount: Money


class LoanPlanRequest(StrictModel):
    balance_date: CalendarDate
    beginning_balance: Money = Field(gt=0)
    apr_percent: Rate
    method: Literal['simple','compound'] = 'compound'
    payment_frequency: Frequency = 'monthly'
    compounding_frequency: CompoundFrequency = 'monthly'
    installments: Period
    regular_payment: Money | None = None
    fee_per_payment: Money = Decimal('0.00')
    escrow_per_payment: Money = Decimal('0.00')
    payoff_at_maturity: StrictBool = False
    rate_changes: list[RateChange] = Field(default_factory=list, max_length=600)
    additional_principal: list[ExtraPrincipal] = Field(default_factory=list, max_length=600)

    @model_validator(mode='after')
    def validate_schedule(self):
        if not 1900 <= self.balance_date.year <= 2199:
            raise ValueError('Balance date must be in years 1900–2199.')
        for label, items in [('rate change', self.rate_changes), ('additional principal', self.additional_principal)]:
            periods = [r.period for r in items]
            if len(set(periods)) != len(periods) or any(p > self.installments for p in periods):
                raise ValueError(f'Each {label} must have a unique installment within the modeled term.')
        if self.regular_payment is not None and self.regular_payment <= 0:
            raise ValueError('The regular payment must be positive.')
        return self
