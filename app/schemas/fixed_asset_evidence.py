"""Exact, explicit inputs for reviewed tax records, never statutory defaults."""
from typing import Annotated, Literal

from pydantic import Field, StrictInt, StringConstraints, model_validator

from app.models.fixed_asset_evidence import MAX_CENTS
from app.schemas.common import StrictModel

# No floating point JSON amounts, exponent notation or silent sub-cent rounding.
Money = Annotated[str, StringConstraints(strict=True, pattern=r'^[0-9]{1,13}(\.[0-9]{1,2})?$', max_length=16)]
Percent = Annotated[str, StringConstraints(strict=True, pattern=r'^[0-9]{1,3}(\.[0-9]{1,2})?$', max_length=6)]
RequiredText = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=2000)]
OptionalText = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=2000)]
Revision = Annotated[StrictInt, Field(ge=0, le=2147483646)]
AssetId = Annotated[StrictInt, Field(gt=0, le=2147483647)]
JURISDICTIONS = ('US-FED',) + tuple('US-'+s for s in (
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO '
    'MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'
).split())


def units(text: str) -> int:
    whole, dot, frac = text.partition('.')
    return int(whole)*100 + int(frac.ljust(2, '0') if dot else '0')


SourceToken = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]


class TaxRecordInput(StrictModel):
    expected_revision: Revision
    expected_asset_source: SourceToken
    classification: Literal['depreciable', 'nondepreciable']
    classification_reason: RequiredText
    business_use_percent: Percent
    opening_basis: Money
    basis_increases: Money
    basis_decreases: Money
    depreciation: Money
    source_reference: RequiredText
    adjustment_explanation: OptionalText
    correction_reason: RequiredText

    @model_validator(mode='after')
    def validate_basis(self):
        opening, inc, dec, depr = map(units, (self.opening_basis, self.basis_increases, self.basis_decreases, self.depreciation))
        business = units(self.business_use_percent)
        if business > 10000:
            raise ValueError('Business use must be between 0 and 100 percent.')
        if opening + inc > MAX_CENTS or dec + depr > opening + inc:
            raise ValueError('Adjustments and depreciation cannot produce a negative or excessive basis.')
        if depr and (self.classification == 'nondepreciable' or not business):
            raise ValueError('Nondepreciable or zero-business-use evidence cannot include business depreciation.')
        if (inc or dec) and not self.adjustment_explanation:
            raise ValueError('Explain the basis increases and decreases.')
        return self


class ComponentInput(StrictModel):
    component_asset_id: AssetId
    note: RequiredText


class ComponentRetire(StrictModel):
    reason: RequiredText


class TaxRecordWithdraw(StrictModel):
    expected_revision: Annotated[StrictInt, Field(ge=1, le=2147483646)]
    expected_asset_source: SourceToken
    reason: RequiredText
