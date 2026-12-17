"""Forms 1099-NEC for payments made in 2026, worked out but never filed.

The rules follow the Instructions for Forms 1099-MISC and 1099-NEC
(Rev. December 2026), retrieved from IRS.gov on 2026-12-17:

* box 1a: nonemployee compensation of $2,000 or more in the year (the
  threshold for payments after 2025); a form is needed at that amount;
* payments to a corporation generally need no form, except attorneys' fees;
* box 2: an "X" for direct sales of consumer products totaling $5,000 or
  more, with no dollar amount;
* box 3: excess golden parachute payments, which box 1a also includes;
* box 4: backup withholding, which needs a form whatever the amount;
* payments made by payment card or through a payment network go on Form
  1099-K instead and are left out here;
* boxes 5 to 7: state information for up to two states;
* file and furnish by January 31, or the next business day.

Names, addresses, TINs and the filing itself stay with the person who files.
"""
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
from types import MappingProxyType


class InformationReturnError(ValueError):
    """Information return inputs Aera cannot work out without guessing."""


FORM_1099_NEC_2026 = MappingProxyType({
    "form": "1099-NEC", "tax_year": 2026, "source_id": "irs-i1099mec-2026-12",
    "title": "Instructions for Forms 1099-MISC and 1099-NEC (Rev. December 2026)",
    "nonemployee_compensation_threshold": Decimal("2000.00"),
    "direct_sales_threshold": Decimal("5000.00"),
    "max_states": 2,
})
_KINDS = ("nonemployee_compensation", "direct_sales", "excess_golden_parachute",
          "backup_withholding")
_PAYEE_KINDS = ("individual", "partnership", "estate", "trust", "corporation")
_PAYMENT_FIELDS = {"payee_id", "payee_name", "payee_kind", "attorney", "kind", "amount",
                   "paid_on", "paid_by_card", "source_id", "state"}


def _cents(value, label):
    if isinstance(value, bool) or not isinstance(value, str):
        raise InformationReturnError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise InformationReturnError(f"{label} is not a number.") from error
    if not amount.is_finite() or amount < 0 or amount.quantize(Decimal("0.01")) != amount:
        raise InformationReturnError(f"{label} must be cents and not negative.")
    return amount


def _money(amount):
    return format(amount.quantize(Decimal("0.01")), ".2f")


def prepare_forms_1099_nec_2026(payments, *, rules=FORM_1099_NEC_2026):
    """Total each payee's 2026 payments and say which need Form 1099-NEC."""
    from .payroll import _next_business_day

    needed = {"form", "tax_year", "source_id", "nonemployee_compensation_threshold",
              "direct_sales_threshold", "max_states"}
    if not isinstance(rules, Mapping) or not needed <= set(rules):
        raise InformationReturnError("Form 1099-NEC rules need: " + ", ".join(sorted(needed)) + ".")
    if not isinstance(payments, (tuple, list)) or not payments:
        raise InformationReturnError("At least one payment is required.")
    all_sources = set()
    year = rules["tax_year"]
    payees = {}
    for index, payment in enumerate(payments, 1):
        label = f"Payment {index}"
        if not isinstance(payment, Mapping) or set(payment) != _PAYMENT_FIELDS:
            raise InformationReturnError(
                f"{label} needs exactly: " + ", ".join(sorted(_PAYMENT_FIELDS)) + ".")
        texts = [payment[key] for key in ("payee_id", "payee_name", "source_id")]
        if any(not isinstance(value, str) or not value.strip() for value in texts):
            raise InformationReturnError(f"{label} needs a payee ID, payee name and source.")
        if payment["payee_kind"] not in _PAYEE_KINDS:
            raise InformationReturnError(f"{label} payee kind must be one of: {', '.join(_PAYEE_KINDS)}.")
        if payment["kind"] not in _KINDS:
            raise InformationReturnError(f"{label} kind must be one of: {', '.join(_KINDS)}.")
        if not isinstance(payment["attorney"], bool) or not isinstance(payment["paid_by_card"], bool):
            raise InformationReturnError(f"{label} attorney and paid by card must be true or false.")
        if type(payment["paid_on"]) is not date or payment["paid_on"].year != year:
            raise InformationReturnError(f"{label} must be paid in {year}.")
        amount = _cents(payment["amount"], f"{label} amount")
        payee_id = payment["payee_id"].strip()
        identity = (payment["payee_name"].strip(), payment["payee_kind"], payment["attorney"])
        entry = payees.setdefault(payee_id, {"identity": identity, "totals": dict.fromkeys(_KINDS, Decimal("0")),
                                             "card": Decimal("0"), "states": {}, "sources": set()})
        if entry["identity"] != identity:
            raise InformationReturnError(f"Payee {payee_id} has different names or kinds across payments.")
        if payment["source_id"].strip() in all_sources:
            raise InformationReturnError(f"{label} repeats a source already counted.")
        all_sources.add(payment["source_id"].strip())
        entry["sources"].add(payment["source_id"].strip())
        state = payment["state"]
        if payment["paid_by_card"]:
            if payment["kind"] in ("backup_withholding", "direct_sales") or state is not None:
                raise InformationReturnError(
                    f"{label}: a card payment goes on Form 1099-K, so it carries no withholding, "
                "direct sales or state amounts here.")
            entry["card"] += amount
            continue
        entry["totals"][payment["kind"]] += amount
        if state is not None:
            if (not isinstance(state, Mapping) or
                    set(state) != {"state", "payer_state_id", "state_income", "state_tax_withheld"}):
                raise InformationReturnError(
                    f"{label} state needs state, payer state ID, state income and state tax withheld.")
            if any(not isinstance(state[key], str) or not state[key].strip()
                   for key in ("state", "payer_state_id")):
                raise InformationReturnError(f"{label} state and payer state ID are required.")
            key = (state["state"].strip(), state["payer_state_id"].strip())
            other = [item for item in entry["states"] if item[0] == key[0] and item != key]
            if other:
                raise InformationReturnError(f"Payee {payee_id} has two payer IDs for {key[0]}.")
            totals = entry["states"].setdefault(key, [Decimal("0"), Decimal("0")])
            totals[0] += _cents(state["state_income"], f"{label} state income")
            totals[1] += _cents(state["state_tax_withheld"], f"{label} state tax withheld")
    forms, not_required = {}, {}
    threshold = rules["nonemployee_compensation_threshold"]
    for payee_id in sorted(payees):
        entry = payees[payee_id]
        name, kind, attorney = entry["identity"]
        totals = entry["totals"]
        if totals["excess_golden_parachute"] > totals["nonemployee_compensation"]:
            raise InformationReturnError(
                f"Payee {payee_id}: box 1a includes golden parachute payments, so box 3 can't exceed it.")
        corporation_exempt = kind == "corporation" and not attorney
        direct_sales = totals["direct_sales"] >= rules["direct_sales_threshold"]
        reasons = []
        if totals["backup_withholding"] > 0:
            reasons.append("backup withholding")
        if totals["nonemployee_compensation"] >= threshold and not corporation_exempt:
            reasons.append("nonemployee compensation of $2,000 or more")
        if direct_sales:
            reasons.append("direct sales of $5,000 or more")
        if not reasons:
            if corporation_exempt and totals["nonemployee_compensation"] >= threshold:
                why = "payments to a corporation generally need no Form 1099-NEC"
            elif entry["card"] and not any(totals.values()):
                why = "paid by card or payment network, which goes on Form 1099-K"
            else:
                why = "below the reporting thresholds"
            not_required[payee_id] = {"name": name, "reason": why,
                                      "nonemployee_compensation": _money(totals["nonemployee_compensation"]),
                                      "paid_by_card": _money(entry["card"])}
            continue
        if len(entry["states"]) > rules["max_states"]:
            raise InformationReturnError(
                f"Payee {payee_id}: a Form 1099-NEC holds two states; file another form for the rest.")
        forms[payee_id] = {
            "name": name, "payee_kind": kind, "attorney": attorney, "reasons": tuple(reasons),
            "1a": _money(totals["nonemployee_compensation"]), "2": direct_sales,
            "3": _money(totals["excess_golden_parachute"]), "4": _money(totals["backup_withholding"]),
            "states": tuple({"5": _money(values[1]), "6": f"{state} {payer_id}",
                             "7": _money(values[0])}
                            for (state, payer_id), values in sorted(entry["states"].items())),
            "paid_by_card_left_out": _money(entry["card"]),
            "source_ids": tuple(sorted(entry["sources"]))}
    due = _next_business_day(date(year + 1, 1, 31))
    payload = {"form": rules["form"], "tax_year": year, "source_id": rules["source_id"],
               "forms": forms, "not_required": not_required,
               "totals": {"count": len(forms),
                          "1a": _money(sum((Decimal(form["1a"]) for form in forms.values()), Decimal("0"))),
                          "4": _money(sum((Decimal(form["4"]) for form in forms.values()), Decimal("0")))},
               "due_to_irs": due.isoformat(), "due_to_recipients": due.isoformat(),
               "source_ids": tuple(sorted({item for entry in payees.values() for item in entry["sources"]})),
               "complete_form": False,
               "remaining_required_review": (
                   "Payer and recipient names, addresses and TINs from Forms W-9",
                   "Confirm each payee's tax classification and any attorney fees",
                   "Box 1b cash tips, box 1c occupation codes and box 1d overtime, where they apply",
                   "E-file when filing 10 or more information returns in all")}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["forms"] = MappingProxyType({
        key: MappingProxyType({**value, "states": tuple(MappingProxyType(item) for item in value["states"])})
        for key, value in forms.items()})
    payload["not_required"] = MappingProxyType({key: MappingProxyType(value)
                                                for key, value in not_required.items()})
    payload["totals"] = MappingProxyType(payload["totals"])
    return MappingProxyType(payload)
