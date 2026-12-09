"""Source-backed nonprofit fund, restriction, donor, and release records."""
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class FundError(ValueError):
    pass


def _money(value, label):
    if not isinstance(value, str):
        raise FundError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise FundError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise FundError(f"{label} must be positive and finite.")
    return amount


class FundBook:
    def __init__(self):
        self._funds = {}
        self._donations = {}
        self._releases = []
        self._release_sources = set()
        self._sources = set()
        self._release_reversals = {}

    @property
    def funds(self):
        return tuple(self._funds[key] for key in sorted(self._funds))

    @property
    def donations(self):
        return tuple(MappingProxyType(dict(self._donations[key]))
                     for key in sorted(self._donations))

    @property
    def releases(self):
        return tuple(MappingProxyType(dict(item)) for item in self._releases)

    @property
    def release_reversals(self):
        return tuple(MappingProxyType(dict(self._release_reversals[key]))
                     for key in sorted(self._release_reversals))

    def add_fund(self, fund_id, name, restriction):
        if not all(isinstance(value, str) and value.strip() for value in (fund_id, name)):
            raise FundError("Fund ID and name are required.")
        restriction_key = restriction.strip() if isinstance(restriction, str) else restriction
        if restriction_key not in {"restricted", "unrestricted"}:
            raise FundError("Fund restriction must be restricted or unrestricted.")
        key = fund_id.strip()
        if key in self._funds:
            raise FundError("Fund ID already exists.")
        self._funds[key] = MappingProxyType({"fund_id": key, "name": name.strip(),
                                             "restriction": restriction_key})
        return self._funds[key]

    def record_donation(self, donation_id, fund_id, donor_id, amount, source_id):
        values = (donation_id, fund_id, donor_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise FundError("Donation, fund, donor, and source IDs are required.")
        donation_key, fund_key = donation_id.strip(), fund_id.strip()
        if fund_key not in self._funds or donation_key in self._donations:
            raise FundError("Fund was not found or donation ID already exists.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise FundError("Fund source ID was already recorded.")
        value = _money(amount, "Donation amount")
        record = {"donation_id": donation_key, "fund_id": fund_key, "donor_id": donor_id.strip(),
                  "amount": format(value, "f"), "remaining": format(value, "f"),
                  "source_id": source_key}
        self._donations[donation_key] = record
        self._sources.add(source_key)
        return MappingProxyType(dict(record))

    def release(self, donation_id, amount, purpose, source_id):
        record = self._donations.get(donation_id.strip() if isinstance(donation_id, str) else donation_id)
        if record is None:
            raise FundError("Donation was not found.")
        if not isinstance(purpose, str) or not purpose.strip() or not isinstance(source_id, str) or not source_id.strip():
            raise FundError("Release purpose and source ID are required.")
        source_key = source_id.strip()
        if source_key in self._release_sources or source_key in self._sources:
            raise FundError("Release source ID was already recorded.")
        value = _money(amount, "Release amount")
        remaining = Decimal(record["remaining"])
        if value > remaining:
            raise FundError("Release exceeds remaining donation balance.")
        record["remaining"] = format(remaining - value, "f")
        self._release_sources.add(source_key)
        self._sources.add(source_key)
        release = {"donation_id": record["donation_id"], "fund_id": record["fund_id"],
                   "donor_id": record["donor_id"], "amount": format(value, "f"),
                   "remaining": record["remaining"], "purpose": purpose.strip(),
                   "source_id": source_key}
        self._releases.append(release)
        return MappingProxyType(dict(release))

    def release_batch(self, releases):
        """Record multiple restricted-fund releases atomically."""
        if not isinstance(releases, (tuple, list)) or not releases:
            raise FundError("A nonempty release batch is required.")
        allowed = {"donation_id", "amount", "purpose", "source_id"}
        original_donations = {key: dict(value) for key, value in self._donations.items()}
        original_releases = list(self._releases)
        original_release_sources = set(self._release_sources)
        original_sources = set(self._sources)
        try:
            recorded = []
            for values in releases:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise FundError("Fund release batch fields are invalid.")
                recorded.append(self.release(values["donation_id"], values["amount"],
                                             values["purpose"], values["source_id"]))
        except Exception:
            self._donations = original_donations
            self._releases = original_releases
            self._release_sources = original_release_sources
            self._sources = original_sources
            raise
        return tuple(recorded)

    def reverse_release(self, source_id, reversal_source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise FundError("Release source ID is required.")
        if not isinstance(reversal_source_id, str) or not reversal_source_id.strip():
            raise FundError("Release reversal source ID is required.")
        source_key, reversal_key = source_id.strip(), reversal_source_id.strip()
        if source_key in self._release_reversals:
            raise FundError("Release was already reversed.")
        if source_key not in self._release_sources:
            raise FundError("Release was not found.")
        if reversal_key in self._sources:
            raise FundError("Release reversal source ID was already recorded.")
        release = next(item for item in self._releases if item["source_id"] == source_key)
        donation = self._donations[release["donation_id"]]
        restored = Decimal(donation["remaining"]) + Decimal(release["amount"])
        donation["remaining"] = format(restored, "f")
        reversal = {"donation_id": donation["donation_id"], "fund_id": donation["fund_id"],
                    "source_id": source_key, "reversal_source_id": reversal_key,
                    "amount": release["amount"], "remaining": donation["remaining"]}
        self._release_reversals[source_key] = reversal
        self._sources.add(reversal_key)
        return MappingProxyType(dict(reversal))

    def donor_summary(self, donor_id=None):
        if donor_id is not None and (not isinstance(donor_id, str) or not donor_id.strip()):
            raise FundError("Donor ID filter is invalid.")
        selected = donor_id.strip() if isinstance(donor_id, str) else None
        totals = {}
        for donation in self._donations.values():
            donor = donation["donor_id"]
            if selected is not None and donor != selected:
                continue
            row = totals.setdefault(donor, {"donated": Decimal("0"), "remaining": Decimal("0"),
                                            "source_ids": []})
            row["donated"] += Decimal(donation["amount"])
            row["remaining"] += Decimal(donation["remaining"])
            row["source_ids"].append(donation["source_id"])
            row["source_ids"].extend(release["source_id"] for release in self._releases
                                     if release["donation_id"] == donation["donation_id"])
            row["source_ids"].extend(reversal["reversal_source_id"] for reversal in self._release_reversals.values()
                                     if reversal["donation_id"] == donation["donation_id"])
        return MappingProxyType({donor: MappingProxyType({
            "donated": format(row["donated"], "f"),
            "released": format(row["donated"] - row["remaining"], "f"),
            "remaining": format(row["remaining"], "f"),
            "source_ids": tuple(sorted(set(row["source_ids"])))})
            for donor, row in sorted(totals.items())})

    def fund_summary(self, fund_id=None):
        if fund_id is not None and (not isinstance(fund_id, str) or not fund_id.strip()):
            raise FundError("Fund ID filter is invalid.")
        selected = fund_id.strip() if isinstance(fund_id, str) else None
        if selected is not None and selected not in self._funds:
            raise FundError("Fund was not found.")
        totals = {}
        for donation in self._donations.values():
            if selected is not None and donation["fund_id"] != selected:
                continue
            fund = self._funds[donation["fund_id"]]
            row = totals.setdefault(donation["fund_id"],
                                    {"name": fund["name"], "restriction": fund["restriction"],
                                     "donated": Decimal("0"), "remaining": Decimal("0"),
                                     "source_ids": []})
            row["donated"] += Decimal(donation["amount"])
            row["remaining"] += Decimal(donation["remaining"])
            row["source_ids"].append(donation["source_id"])
            row["source_ids"].extend(release["source_id"] for release in self._releases
                                     if release["donation_id"] == donation["donation_id"])
            row["source_ids"].extend(reversal["reversal_source_id"] for reversal in self._release_reversals.values()
                                     if reversal["donation_id"] == donation["donation_id"])
        return MappingProxyType({fund: MappingProxyType({
            "name": row["name"], "restriction": row["restriction"],
            "donated": format(row["donated"], "f"),
            "released": format(row["donated"] - row["remaining"], "f"),
            "remaining": format(row["remaining"], "f"),
            "source_ids": tuple(sorted(set(row["source_ids"])))})
            for fund, row in sorted(totals.items())})
