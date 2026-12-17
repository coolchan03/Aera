"""Customer and vendor forecasts from caller-supplied monthly amounts only.

The forecast is the mean of the supplied months. No growth rate or external data is assumed.
"""
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


class ForecastError(ValueError):
    pass


def forecast_from_inputs(party, monthly_inputs, horizon):
    if not monthly_inputs:
        raise ForecastError(f"no supplied history for {party!r}; a forecast needs caller inputs")
    if type(horizon) is not int or horizon <= 0:
        raise ForecastError("horizon must be a positive integer")
    values = list(monthly_inputs.values())
    if any(type(v) is not Decimal or not v.is_finite() for v in values):
        raise ForecastError("supplied amounts must be finite Decimal values")
    mean = (sum(values, Decimal("0")) / len(values)).quantize(CENT, rounding=ROUND_HALF_UP)
    return {"party": party, "months_used": tuple(sorted(monthly_inputs)),
            "monthly_forecast": mean, "horizon": horizon,
            "horizon_total": mean * horizon, "basis": "mean of caller-supplied months"}
