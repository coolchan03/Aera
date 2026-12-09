"""Source-linked nonprofit gifts, restricted-fund spending, and donor statements."""
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class NonprofitError(ValueError):
    pass


def _amount(value, label, *, positive=False):
    if not isinstance(value, str):
        raise NonprofitError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise NonprofitError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount < 0 or (positive and amount == 0):
        raise NonprofitError(f"{label} must be finite and {'positive' if positive else 'nonnegative'}.")
    return amount


def _format(value):
    return format(value, "f")


class FundAccountingBook:
    """Keep donor gifts and restricted-fund workpapers separate from ledger posting."""

    _FUNCTIONS = {"program", "administration", "fundraising"}
    _GIFT_KINDS = {"cash", "in_kind"}

    def __init__(self):
        self._funds = {}
        self._gifts = {}
        self._expenses = {}
        self._sources = set()
        self._acknowledgements = set()

    def define_fund(self, fund_id, name, restriction_purpose, source_id):
        values = (fund_id, name, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise NonprofitError("Fund, name, and source IDs are required.")
        key, fund_name, source = (value.strip() for value in values)
        if restriction_purpose is not None and (
                not isinstance(restriction_purpose, str) or not restriction_purpose.strip()):
            raise NonprofitError("Fund restriction must be a nonempty purpose or None.")
        if key in self._funds or source in self._sources:
            raise NonprofitError("Fund or source ID already exists.")
        fund = {"fund_id": key, "name": fund_name,
                "restriction_purpose": restriction_purpose.strip() if restriction_purpose else None,
                "source_id": source}
        self._funds[key] = fund
        self._sources.add(source)
        return MappingProxyType(dict(fund))

    def record_gift(self, gift_id, donor_id, fund_id, amount, received_on, source_id, *, kind="cash"):
        values = (gift_id, donor_id, fund_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise NonprofitError("Gift, donor, fund, and source IDs are required.")
        key, donor, fund_key, source = (value.strip() for value in values)
        kind_key = kind.strip().lower() if isinstance(kind, str) else kind
        if key in self._gifts or source in self._sources or fund_key not in self._funds:
            raise NonprofitError("Gift, source, or fund identity is invalid or already recorded.")
        if type(received_on) is not date or kind_key not in self._GIFT_KINDS:
            raise NonprofitError("Gift date or kind is unsupported.")
        value = _amount(amount, "Gift amount", positive=True)
        gift = {"gift_id": key, "donor_id": donor, "fund_id": fund_key,
                "amount": value, "received_on": received_on, "source_id": source,
                "kind": kind_key, "acknowledgement_id": None, "acknowledged_on": None}
        self._gifts[key] = gift
        self._sources.add(source)
        return self._gift_view(gift)

    def acknowledge_gift(self, gift_id, acknowledgement_id, sent_on):
        key = gift_id.strip() if isinstance(gift_id, str) else gift_id
        ack_id = acknowledgement_id.strip() if isinstance(acknowledgement_id, str) else acknowledgement_id
        if not isinstance(key, str) or key not in self._gifts:
            raise NonprofitError("Known gift ID is required.")
        if not isinstance(ack_id, str) or not ack_id or type(sent_on) is not date:
            raise NonprofitError("Acknowledgment ID and sent date are required.")
        gift = self._gifts[key]
        if sent_on < gift["received_on"]:
            raise NonprofitError("Gift acknowledgment cannot predate the gift.")
        if gift["acknowledgement_id"] is not None:
            if gift["acknowledgement_id"] == ack_id and gift["acknowledged_on"] == sent_on:
                return self._gift_view(gift)
            raise NonprofitError("Gift acknowledgment cannot be changed once recorded.")
        if ack_id in self._acknowledgements:
            raise NonprofitError("Acknowledgment ID already exists.")
        gift["acknowledgement_id"] = ack_id
        gift["acknowledged_on"] = sent_on
        self._acknowledgements.add(ack_id)
        return self._gift_view(gift)

    def record_expense(self, expense_id, fund_id, amount, incurred_on, source_id, *, function, purpose):
        values = (expense_id, fund_id, source_id, function, purpose)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise NonprofitError("Expense, fund, source, function, and purpose are required.")
        key, fund_key, source, function_key, purpose_key = (value.strip() for value in values)
        if fund_key not in self._funds or key in self._expenses or source in self._sources:
            raise NonprofitError("Expense, source, or fund identity is invalid or already recorded.")
        if type(incurred_on) is not date or function_key not in self._FUNCTIONS:
            raise NonprofitError("Expense date or functional category is unsupported.")
        value = _amount(amount, "Expense amount", positive=True)
        fund = self._funds[fund_key]
        restriction = fund["restriction_purpose"]
        if restriction is not None and purpose_key != restriction:
            raise NonprofitError("Expense purpose does not satisfy this fund's restriction.")
        balance = self.fund_balance(fund_key, as_of=incurred_on)
        if value > Decimal(balance):
            raise NonprofitError("Expense cannot exceed available cash gifts in the fund.")
        expense = {"expense_id": key, "fund_id": fund_key, "amount": value,
                   "incurred_on": incurred_on, "source_id": source,
                   "function": function_key, "purpose": purpose_key}
        self._expenses[key] = expense
        self._sources.add(source)
        return MappingProxyType({"expense_id": key, "fund_id": fund_key,
                                 "amount": _format(value), "source_id": source,
                                 "function": function_key, "purpose": purpose_key,
                                 "fund_balance": self.fund_balance(fund_key)})

    def fund_balance(self, fund_id, *, as_of=None):
        key = fund_id.strip() if isinstance(fund_id, str) else fund_id
        if not isinstance(key, str) or key not in self._funds:
            raise NonprofitError("Known fund ID is required.")
        if as_of is not None and type(as_of) is not date:
            raise NonprofitError("Fund balance date must be a calendar date.")
        cash_gifts = sum((gift["amount"] for gift in self._gifts.values()
                          if gift["fund_id"] == key and gift["kind"] == "cash" and
                          (as_of is None or gift["received_on"] <= as_of)), Decimal("0"))
        expenses = sum((expense["amount"] for expense in self._expenses.values()
                        if expense["fund_id"] == key and
                        (as_of is None or expense["incurred_on"] <= as_of)), Decimal("0"))
        return _format(cash_gifts - expenses)

    def donor_statement(self, donor_id, period_start, period_end):
        if not isinstance(donor_id, str) or not donor_id.strip():
            raise NonprofitError("Donor ID is required.")
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise NonprofitError("Donor statement period is invalid.")
        gifts = tuple(sorted((gift for gift in self._gifts.values()
                              if gift["donor_id"] == donor_id.strip() and
                              period_start <= gift["received_on"] <= period_end),
                             key=lambda gift: (gift["received_on"], gift["gift_id"])))
        cash_total = sum((gift["amount"] for gift in gifts if gift["kind"] == "cash"), Decimal("0"))
        in_kind_total = sum((gift["amount"] for gift in gifts if gift["kind"] == "in_kind"), Decimal("0"))
        return MappingProxyType({
            "donor_id": donor_id.strip(),
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "cash_total": _format(cash_total),
            "in_kind_total": _format(in_kind_total),
            "gift_total": _format(cash_total + in_kind_total),
            "gifts": tuple(self._gift_view(gift) for gift in gifts),
            "unacknowledged_gift_ids": tuple(gift["gift_id"] for gift in gifts
                                              if gift["acknowledgement_id"] is None),
            "source_ids": tuple(sorted(gift["source_id"] for gift in gifts)),
        })

    def functional_expense_summary(self, period_start, period_end):
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise NonprofitError("Functional expense period is invalid.")
        totals = {function: Decimal("0") for function in sorted(self._FUNCTIONS)}
        by_fund = {}
        sources = []
        for expense in self._expenses.values():
            if not period_start <= expense["incurred_on"] <= period_end:
                continue
            function = expense["function"]
            totals[function] += expense["amount"]
            fund = by_fund.setdefault(expense["fund_id"], {key: Decimal("0") for key in totals})
            fund[function] += expense["amount"]
            sources.append(expense["source_id"])
        return MappingProxyType({
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "by_function": MappingProxyType({key: _format(value) for key, value in totals.items()}),
            "by_fund": MappingProxyType({fund_id: MappingProxyType(
                {key: _format(value) for key, value in values.items()})
                for fund_id, values in sorted(by_fund.items())}),
            "source_ids": tuple(sorted(sources)),
        })

    @staticmethod
    def _gift_view(gift):
        return MappingProxyType({
            "gift_id": gift["gift_id"], "donor_id": gift["donor_id"],
            "fund_id": gift["fund_id"], "amount": _format(gift["amount"]),
            "received_on": gift["received_on"].isoformat(), "source_id": gift["source_id"],
            "kind": gift["kind"], "acknowledgement_id": gift["acknowledgement_id"],
            "acknowledged_on": gift["acknowledged_on"].isoformat()
            if gift["acknowledged_on"] else None,
        })
