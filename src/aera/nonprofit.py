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
        self._pledges = {}
        self._pledge_receipts = {}
        self._grants = {}
        self._expenses = {}
        self._in_kind_uses = {}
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
                "kind": kind_key, "pledge_id": None,
                "acknowledgement_id": None, "acknowledged_on": None}
        self._gifts[key] = gift
        self._sources.add(source)
        return self._gift_view(gift)

    def record_pledge(self, pledge_id, donor_id, fund_id, amount, promised_on, due_on, source_id):
        values = (pledge_id, donor_id, fund_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise NonprofitError("Pledge, donor, fund, and source IDs are required.")
        key, donor, fund_key, source = (value.strip() for value in values)
        if key in self._pledges or source in self._sources or fund_key not in self._funds:
            raise NonprofitError("Pledge, source, or fund identity is invalid or already recorded.")
        if (type(promised_on) is not date or type(due_on) is not date or due_on < promised_on):
            raise NonprofitError("Pledge promise and due dates are invalid.")
        value = _amount(amount, "Pledge amount", positive=True)
        pledge = {"pledge_id": key, "donor_id": donor, "fund_id": fund_key,
                  "amount": value, "promised_on": promised_on, "due_on": due_on,
                  "source_id": source, "received": Decimal("0"), "gift_ids": []}
        self._pledges[key] = pledge
        self._sources.add(source)
        return MappingProxyType({"pledge_id": key, "donor_id": donor, "fund_id": fund_key,
                                 "amount": _format(value), "remaining": _format(value),
                                 "promised_on": promised_on.isoformat(), "due_on": due_on.isoformat(),
                                 "source_id": source})

    def record_grant(self, grant_id, fund_id, grantor, amount, period_start, period_end, source_id):
        values = (grant_id, fund_id, grantor, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise NonprofitError("Grant, fund, grantor, and source IDs are required.")
        key, fund_key, grantor_name, source = (value.strip() for value in values)
        if key in self._grants or fund_key not in self._funds or source in self._sources:
            raise NonprofitError("Grant, fund, or source identity is invalid or already recorded.")
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise NonprofitError("Grant award period is invalid.")
        value = _amount(amount, "Grant award", positive=True)
        grant = {"grant_id": key, "fund_id": fund_key, "grantor": grantor_name,
                 "amount": value, "period_start": period_start, "period_end": period_end,
                 "source_id": source}
        self._grants[key] = grant
        self._sources.add(source)
        return MappingProxyType({"grant_id": key, "fund_id": fund_key, "grantor": grantor_name,
                                 "amount": _format(value), "period_start": period_start.isoformat(),
                                 "period_end": period_end.isoformat(), "source_id": source})

    def pledge_balance(self, pledge_id):
        key = pledge_id.strip() if isinstance(pledge_id, str) else pledge_id
        if not isinstance(key, str) or key not in self._pledges:
            raise NonprofitError("Known pledge ID is required.")
        pledge = self._pledges[key]
        return _format(pledge["amount"] - pledge["received"])

    def apply_pledge_receipt(self, pledge_id, gift_id, amount, received_on, source_id, *, kind="cash"):
        key = pledge_id.strip() if isinstance(pledge_id, str) else pledge_id
        if not isinstance(key, str) or key not in self._pledges:
            raise NonprofitError("Known pledge ID is required.")
        if not isinstance(gift_id, str) or not gift_id.strip() or not isinstance(source_id, str) or not source_id.strip():
            raise NonprofitError("Gift and receipt source IDs are required.")
        gift_key, source = gift_id.strip(), source_id.strip()
        if type(received_on) is not date:
            raise NonprofitError("Pledge receipt date is required.")
        value = _amount(amount, "Pledge receipt", positive=True)
        kind_key = kind.strip().lower() if isinstance(kind, str) else kind
        pledge = self._pledges[key]
        if received_on < pledge["promised_on"] or kind_key not in self._GIFT_KINDS:
            raise NonprofitError("Pledge receipt date or gift kind is invalid.")
        prior = self._pledge_receipts.get(gift_key)
        if prior is not None:
            if (prior["pledge_id"] != key or prior["amount"] != value or
                    prior["received_on"] != received_on or prior["source_id"] != source or
                    prior["kind"] != kind_key):
                raise NonprofitError("Pledge receipt ID was reused with different details.")
            return _format(prior["remaining_after"])
        if gift_key in self._gifts or source in self._sources:
            raise NonprofitError("Gift or receipt source ID already exists.")
        if pledge["received"] + value > pledge["amount"]:
            raise NonprofitError("Pledge receipts cannot exceed the remaining pledge amount.")
        self.record_gift(gift_key, pledge["donor_id"], pledge["fund_id"], _format(value),
                         received_on, source, kind=kind_key)
        self._gifts[gift_key]["pledge_id"] = key
        pledge["received"] += value
        pledge["gift_ids"].append(gift_key)
        remaining = pledge["amount"] - pledge["received"]
        self._pledge_receipts[gift_key] = {"pledge_id": key, "amount": value,
                                           "received_on": received_on, "source_id": source,
                                           "kind": kind_key, "remaining_after": remaining}
        return _format(remaining)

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

    def record_expense(self, expense_id, fund_id, amount, incurred_on, source_id, *,
                       function, purpose, grant_id=None):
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
        grant_key = grant_id.strip() if isinstance(grant_id, str) else grant_id
        grant = None
        if grant_id is not None:
            if not isinstance(grant_key, str) or grant_key not in self._grants:
                raise NonprofitError("Known grant ID is required.")
            grant = self._grants[grant_key]
            if grant["fund_id"] != fund_key or not grant["period_start"] <= incurred_on <= grant["period_end"]:
                raise NonprofitError("Grant expense must match the fund and award period.")
            spent = sum((item["amount"] for item in self._expenses.values()
                         if item["grant_id"] == grant_key), Decimal("0"))
            if spent + value > grant["amount"]:
                raise NonprofitError("Grant expenses cannot exceed the award balance.")
        balance = self.fund_balance(fund_key, as_of=incurred_on)
        if value > Decimal(balance):
            raise NonprofitError("Expense cannot exceed available cash gifts in the fund.")
        expense = {"expense_id": key, "fund_id": fund_key, "amount": value,
                   "incurred_on": incurred_on, "source_id": source,
                   "function": function_key, "purpose": purpose_key, "grant_id": grant_key}
        self._expenses[key] = expense
        self._sources.add(source)
        result = {"expense_id": key, "fund_id": fund_key,
                  "amount": _format(value), "source_id": source,
                  "function": function_key, "purpose": purpose_key,
                  "grant_id": grant_key, "fund_balance": self.fund_balance(fund_key)}
        if grant is not None:
            result["grant_balance"] = _format(grant["amount"] - spent - value)
        return MappingProxyType(result)

    def record_in_kind_use(self, use_id, gift_id, amount, used_on, source_id, *, function, purpose):
        values = (use_id, gift_id, source_id, function, purpose)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise NonprofitError("In-kind use, gift, source, function, and purpose are required.")
        key, gift_key, source, function_key, purpose_key = (value.strip() for value in values)
        if key in self._in_kind_uses or source in self._sources or gift_key not in self._gifts:
            raise NonprofitError("In-kind use, source, or gift identity is invalid or already recorded.")
        if type(used_on) is not date or function_key not in self._FUNCTIONS:
            raise NonprofitError("In-kind use date or functional category is unsupported.")
        gift = self._gifts[gift_key]
        if gift["kind"] != "in_kind" or used_on < gift["received_on"]:
            raise NonprofitError("Use must reference an available in-kind gift and cannot predate it.")
        restriction = self._funds[gift["fund_id"]]["restriction_purpose"]
        if restriction is not None and purpose_key != restriction:
            raise NonprofitError("Use purpose does not satisfy this fund's restriction.")
        value = _amount(amount, "In-kind use amount", positive=True)
        used_total = sum((item["amount"] for item in self._in_kind_uses.values()
                          if item["gift_id"] == gift_key), Decimal("0"))
        if used_total + value > gift["amount"]:
            raise NonprofitError("In-kind use cannot exceed the remaining gift value.")
        use = {"use_id": key, "gift_id": gift_key, "fund_id": gift["fund_id"],
               "amount": value, "used_on": used_on, "source_id": source,
               "function": function_key, "purpose": purpose_key}
        self._in_kind_uses[key] = use
        self._sources.add(source)
        return _format(gift["amount"] - used_total - value)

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
        for use in self._in_kind_uses.values():
            if not period_start <= use["used_on"] <= period_end:
                continue
            function = use["function"]
            totals[function] += use["amount"]
            fund = by_fund.setdefault(use["fund_id"], {key: Decimal("0") for key in totals})
            fund[function] += use["amount"]
            sources.append(use["source_id"])
        return MappingProxyType({
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "by_function": MappingProxyType({key: _format(value) for key, value in totals.items()}),
            "by_fund": MappingProxyType({fund_id: MappingProxyType(
                {key: _format(value) for key, value in values.items()})
                for fund_id, values in sorted(by_fund.items())}),
            "source_ids": tuple(sorted(sources)),
        })

    def grant_summary(self, grant_id, *, as_of):
        key = grant_id.strip() if isinstance(grant_id, str) else grant_id
        if not isinstance(key, str) or key not in self._grants:
            raise NonprofitError("Known grant ID is required.")
        if type(as_of) is not date:
            raise NonprofitError("Grant summary date must be a calendar date.")
        grant = self._grants[key]
        expenses = tuple(expense for expense in self._expenses.values()
                         if expense["grant_id"] == key and expense["incurred_on"] <= as_of)
        spent = sum((expense["amount"] for expense in expenses), Decimal("0"))
        return MappingProxyType({
            "grant_id": key,
            "fund_id": grant["fund_id"],
            "grantor": grant["grantor"],
            "award": _format(grant["amount"]),
            "spent": _format(spent),
            "remaining": _format(grant["amount"] - spent),
            "as_of": as_of.isoformat(),
            "grant_source_id": grant["source_id"],
            "expense_source_ids": tuple(sorted(expense["source_id"] for expense in expenses)),
        })

    @staticmethod
    def _gift_view(gift):
        return MappingProxyType({
            "gift_id": gift["gift_id"], "donor_id": gift["donor_id"],
            "fund_id": gift["fund_id"], "amount": _format(gift["amount"]),
            "received_on": gift["received_on"].isoformat(), "source_id": gift["source_id"],
            "kind": gift["kind"], "acknowledgement_id": gift["acknowledgement_id"],
            "pledge_id": gift["pledge_id"],
            "acknowledged_on": gift["acknowledged_on"].isoformat()
            if gift["acknowledged_on"] else None,
        })
