"""Saved printer alignment profiles for blank check stock.

Offsets and scale are in millimetres/percent from the top-left of the page. A profile is saved
per blank check stock in the company file records group ``printer_alignment``. A profile never
certifies alignment; the user still tests it on real blank stock.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from aera.checks import CheckError, CheckLayout, LayoutField
from aera.company_records import load_state, update_group

GROUP = "printer_alignment"
MAX_OFFSET = Decimal("25")
MIN_SCALE = Decimal("90")
MAX_SCALE = Decimal("110")


class AlignmentError(ValueError):
    """The alignment profile cannot be used. Nothing was changed."""


@dataclass(frozen=True)
class AlignmentProfile:
    stock_id: str
    x_offset_mm: Decimal = Decimal("0")
    y_offset_mm: Decimal = Decimal("0")
    scale_percent: Decimal = Decimal("100")

    def to_dict(self):
        return {"stock_id": self.stock_id, "x_offset_mm": str(self.x_offset_mm),
                "y_offset_mm": str(self.y_offset_mm), "scale_percent": str(self.scale_percent)}

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise AlignmentError("saved alignment profile has an unexpected shape")
        allowed = {"stock_id", "x_offset_mm", "y_offset_mm", "scale_percent"}
        if set(value) != allowed:
            raise AlignmentError("saved alignment profile has missing or unknown fields")
        stock_id = value["stock_id"]
        if not isinstance(stock_id, str) or not stock_id.strip():
            raise AlignmentError("saved alignment profile needs a stock id")
        try:
            profile = cls(stock_id.strip(), Decimal(str(value["x_offset_mm"])),
                          Decimal(str(value["y_offset_mm"])), Decimal(str(value["scale_percent"])))
        except (InvalidOperation, ValueError):
            raise AlignmentError("saved alignment profile has a non-numeric value") from None
        return validate_profile(profile)


def _clean(value, label):
    if isinstance(value, bool):
        raise AlignmentError(f"{label} must be a number.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise AlignmentError(f"{label} must be a number.") from None
    if not number.is_finite():
        raise AlignmentError(f"{label} must be finite.")
    return number.quantize(Decimal("0.01"))


def validate_profile(profile):
    if not isinstance(profile, AlignmentProfile):
        raise AlignmentError("an alignment profile is required.")
    if not isinstance(profile.stock_id, str) or not profile.stock_id.strip():
        raise AlignmentError("alignment profile needs a stock id.")
    x = _clean(profile.x_offset_mm, "Horizontal offset")
    y = _clean(profile.y_offset_mm, "Vertical offset")
    scale = _clean(profile.scale_percent, "Scale")
    if abs(x) > MAX_OFFSET or abs(y) > MAX_OFFSET:
        raise AlignmentError(f"Offsets must be between -{MAX_OFFSET} and {MAX_OFFSET} mm.")
    if not MIN_SCALE <= scale <= MAX_SCALE:
        raise AlignmentError(f"Scale must be between {MIN_SCALE} and {MAX_SCALE} percent.")
    return AlignmentProfile(profile.stock_id.strip(), x, y, scale)


def make_profile(stock_id, x_offset_mm="0", y_offset_mm="0", scale_percent="100"):
    return validate_profile(AlignmentProfile(stock_id, x_offset_mm, y_offset_mm, scale_percent))


def apply_profile(layout, profile):
    """Return a new CheckLayout shifted and scaled from the top-left of the page."""
    if not isinstance(layout, CheckLayout):
        raise AlignmentError("a check layout is required.")
    profile = validate_profile(profile)
    factor = profile.scale_percent / Decimal("100")
    fields = []
    for field in layout.fields:
        x = field.x * factor + profile.x_offset_mm
        y = field.y * factor + profile.y_offset_mm
        width = field.width * factor
        height = field.height * factor
        if x < 0 or y < 0:
            raise AlignmentError(f"Field {field.name} moves outside the page with this offset.")
        if x + width > layout.page_width or y + height > layout.page_height:
            raise AlignmentError(f"Field {field.name} moves outside the page with these settings.")
        fields.append(LayoutField(field.name, x.quantize(Decimal("0.01")), y.quantize(Decimal("0.01")),
                                  width.quantize(Decimal("0.01")), height.quantize(Decimal("0.01"))))
    try:
        return CheckLayout(layout.page_width, layout.page_height, tuple(fields))
    except CheckError as error:
        raise AlignmentError(str(error)) from None


def load_profile(store, stock_id):
    profiles = load_state(store).get(GROUP) or {}
    if not isinstance(profiles, dict):
        raise AlignmentError("saved printer alignment group has an unexpected shape")
    raw = profiles.get(stock_id)
    if raw is None:
        return AlignmentProfile(stock_id)
    return AlignmentProfile.from_dict(raw)


def save_profile(store, stock_id, x_offset_mm="0", y_offset_mm="0", scale_percent="100"):
    profile = make_profile(stock_id, x_offset_mm, y_offset_mm, scale_percent)

    def mutate(current):
        if not isinstance(current, dict):
            raise AlignmentError("saved printer alignment group has an unexpected shape")
        updated = dict(current)
        updated[profile.stock_id] = profile.to_dict()
        return updated, profile

    return update_group(store, GROUP, dict, mutate)


def reset_profile(store, stock_id):
    """Remove the saved profile for one stock, returning it to the template."""

    def mutate(current):
        if not isinstance(current, dict):
            raise AlignmentError("saved printer alignment group has an unexpected shape")
        if stock_id not in current:
            return current, AlignmentProfile(stock_id)
        updated = dict(current)
        del updated[stock_id]
        return updated, AlignmentProfile(stock_id)

    return update_group(store, GROUP, dict, mutate)
