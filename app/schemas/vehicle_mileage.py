from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StringConstraints, field_validator, model_validator
from app.schemas.common import StrictModel

# Numeric JSON values can be rounded by the sending client; require an exact
# decimal string with at most two fractional digits instead.
Odometer = Annotated[str, StringConstraints(strict=True, pattern=r'^[0-9]{1,7}(\.[0-9]{1,2})?$', max_length=10)]
Name = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)]
Place = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=200)]
Revision = Annotated[StrictInt, Field(ge=1, le=2147483646)]


def units(text: str) -> int:
    whole, dot, fraction = text.partition('.')
    return int(whole)*100 + int(fraction.ljust(2,'0') if dot else '0')


class VehicleFields(StrictModel):
    name: Name
    description: Text = ''


class VehicleCreate(VehicleFields):
    record_id: UUID


class VehicleUpdate(VehicleFields):
    revision: Revision
    active: StrictBool


class TripFields(StrictModel):
    trip_date: date
    start_miles: Odometer
    end_miles: Odometer
    category: Literal['business','personal','commuting','other']
    purpose: Text = ''
    origin: Place = ''
    destination: Place = ''

    @field_validator('trip_date', mode='before')
    @classmethod
    def calendar_date(cls, value):
        # Avoid Pydantic's numeric epoch coercion for a trip date.
        if not isinstance(value, (str, date)) or (isinstance(value,str) and len(value)!=10):
            raise ValueError('Enter a calendar date (YYYY-MM-DD).')
        return value

    @model_validator(mode='after')
    def valid_trip(self):
        if not 1900 <= self.trip_date.year <= 2199:
            raise ValueError('Trip year must be between 1900 and 2199.')
        if units(self.end_miles)<=units(self.start_miles):
            raise ValueError('Ending odometer must exceed starting odometer.')
        if self.category=='business' and not self.purpose:
            raise ValueError('Describe the business purpose of this trip.')
        return self


class TripCreate(TripFields):
    record_id: UUID


class TripUpdate(TripFields):
    revision: Revision


class TripVoid(StrictModel):
    revision: Revision
    reason: Annotated[str,StringConstraints(strict=True,strip_whitespace=True,min_length=1,max_length=1000)]


class ReadingUpdate(StrictModel):
    revision: Annotated[StrictInt,Field(ge=0,le=2147483646)]
    opening_miles: Odometer
    closing_miles: Odometer

    @model_validator(mode='after')
    def valid_reading(self):
        if units(self.closing_miles)<units(self.opening_miles):
            raise ValueError('Closing odometer cannot be below opening odometer.')
        return self


class ExpenseCreate(StrictModel):
    record_id: UUID
    source_line_id: Annotated[StrictInt,Field(gt=0,le=2147483647)]
    source_hash: Annotated[str,StringConstraints(strict=True,pattern='^[0-9a-f]{64}$',min_length=64,max_length=64)]
    category: Literal['fuel','maintenance','insurance','registration','interest','parking_tolls','lease','other']
