"""Read-only book review and journal-backed asset history.

Amounts come from the existing register and ledger. A missing or changed
account mapping is evidence to review, not permission to infer depreciation.
Tax workpapers are intentionally not consulted. The existing full-month
calculation convention is unchanged; a review previews that exact convention.
"""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
import json

from fastapi import HTTPException
from sqlalchemy.orm import selectinload

from app.models.accounts import Account, AccountType
from app.models.fixed_assets import FixedAsset, FixedAssetStatus, FixedAssetType
from app.models.transactions import Transaction
from app.services.accounting import _q
from app.services.bank_register import voided_transaction_ids
from app.services.fixed_assets import (
    DISPOSAL_ACCOUNT_NAME, DISPOSAL_ACCOUNT_NUMBER, book_value, exact_asset_money, period_depreciation,
)

ZERO = Decimal("0.00")


def money(value):
    return f"{_q(Decimal(str(value or 0))):.2f}"


def day(value):
    return value.isoformat() if value is not None else None


def refuse(message):
    raise HTTPException(400, message)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True).encode("ascii")).hexdigest()


def require_preview(expected, review):
    if expected is not None and expected != review["preview_token"]:
        raise HTTPException(409, "The asset, account mapping or calculation changed. Preview again before posting.")


def lock_asset_types(db, assets):
    ids = sorted({a.asset_type_id for a in assets})
    if ids:
        # Asset rows are locked by the caller. Lock policy rows in a stable
        # order so the preview and posting use the same configured accounts.
        db.query(FixedAssetType).filter(FixedAssetType.id.in_(ids)).order_by(
            FixedAssetType.id).with_for_update().populate_existing().all()


def account(db, account_id, allowed, label):
    a = db.get(Account, account_id) if account_id is not None else None
    if a is None or not a.is_active or a.account_type not in allowed:
        refuse(f"Choose an active {label} account of the correct account type.")
    return a


def validate_depreciation_accounts(db, atype):
    if atype.asset_account_id is not None:
        cost = account(db, atype.asset_account_id, {AccountType.ASSET}, "fixed asset")
        if cost.bank_kind:
            refuse("The fixed asset account cannot be a bank account.")
    accum = account(db, atype.accumulated_depreciation_account_id, {AccountType.ASSET}, "accumulated depreciation")
    expense = account(db, atype.depreciation_expense_account_id, {AccountType.EXPENSE, AccountType.COGS}, "depreciation expense")
    if accum.id == atype.asset_account_id or accum.bank_kind or expense.id == atype.asset_account_id:
        refuse("The fixed asset, accumulated depreciation and depreciation expense accounts must be distinct, with no bank account as accumulated depreciation.")


def find_disposal_account(db):
    a = db.query(Account).filter_by(account_number=DISPOSAL_ACCOUNT_NUMBER).first()
    if a is None:
        a = db.query(Account).filter_by(name=DISPOSAL_ACCOUNT_NAME).order_by(Account.id).first()
    if a is not None:
        account(db, a.id, {AccountType.EXPENSE, AccountType.INCOME}, "gain/loss on asset disposal")
        if a.name != DISPOSAL_ACCOUNT_NAME:
            refuse("Account 7999 is already used for another purpose. Review the gain/loss account mapping.")
    return a


def policy(asset):
    t = asset.asset_type
    return {"asset_id": asset.id, "asset_number": asset.asset_number, "name": asset.name,
            "asset_type_id": t.id, "status": asset.status.value,
            "purchase_date": day(asset.purchase_date), "placed_in_service_date": day(asset.placed_in_service_date),
            "last_depreciation_date": day(asset.last_depreciation_date),
            "cost": money(asset.purchase_price), "salvage": money(asset.salvage_value),
            "accumulated": money(asset.accumulated_depreciation),
            "book_depreciable": t.book_depreciable, "method": t.depreciation_method.value,
            "life_years": str(t.effective_life_years), "annual_rate": str(t.annual_rate),
            "asset_account_id": t.asset_account_id, "accumulated_account_id": t.accumulated_depreciation_account_id,
            "expense_account_id": t.depreciation_expense_account_id}


def validate_register(asset):
    cost, accum, salvage = (Decimal(money(x)) for x in (
        asset.purchase_price, asset.accumulated_depreciation, asset.salvage_value))
    if cost <= 0 or not ZERO <= salvage <= cost or not ZERO <= accum <= cost:
        refuse(f"Review the cost, salvage and accumulated depreciation for {asset.asset_number}.")
    if not asset.asset_type.book_depreciable and accum:
        refuse(f"Nondepreciable asset {asset.asset_number} has accumulated depreciation. Correct the register before posting.")


def depreciation_review(db, run_date, assets=None):
    if assets is None:
        assets = db.query(FixedAsset).filter_by(status=FixedAssetStatus.REGISTERED).order_by(FixedAsset.id).all()
    rows = []
    total = ZERO
    evidence = asset_transaction_map(db, assets)
    for a in assets:
        validate_register(a)
        amount = period_depreciation(a, run_date)
        history = book_history(db, a, evidence)
        if amount:
            validate_depreciation_accounts(db, a.asset_type)
            reason = "history_review_required" if history["posting_blockers"] else "ready"
        elif not a.asset_type.book_depreciable:
            reason = "nondepreciable"
        elif book_value(a) <= Decimal(money(a.salvage_value)):
            reason = "salvage_reached"
        else:
            reason = "no_full_month_or_zero_charge"
        if reason == "history_review_required":
            amount = ZERO
        total += amount
        rows.append({**policy(a), "reason": reason, "proposed_depreciation": money(amount),
                     "carrying_value_before": money(book_value(a)),
                     "carrying_value_after": money(book_value(a)-amount),
                     "history_status": history["history_status"], "warnings": history["warnings"],
                     "posting_blockers": history["posting_blockers"], "history_digest": digest(history)})
    result = {"run_date": day(run_date), "assets": rows, "posting_count": sum(r["reason"] == "ready" for r in rows),
              "skipped_count": sum(r["reason"] != "ready" for r in rows), "total_depreciation": money(total),
              "blocked_count": sum(r["reason"] == "history_review_required" for r in rows),
              "book_only": True, "ledger_posted": False,
              "convention": "Existing full-month book calculation from service date or last cutoff; no tax calculation."}
    result["preview_token"] = digest(result)
    return result


def asset_transaction_map(db, assets):
    """Fetch source evidence once for an entire register preview."""
    numbers = {a.id: a.asset_number for a in assets}
    by_id = defaultdict(list)
    if not numbers:
        return by_id, set()
    rows = (db.query(Transaction).options(selectinload(Transaction.lines))
            .filter(Transaction.source_id.in_(numbers),
                    Transaction.source_type.in_(("asset_acquisition", "opening_balance", "depreciation", "asset_disposal")))
            .order_by(Transaction.date, Transaction.id).all())
    for t in rows:
        # Other modules also use opening_balance. A coincidental numeric
        # source id does not establish an asset link.
        if t.source_type == "opening_balance" and not (t.description or "").startswith(
                f"Opening balance: {numbers[t.source_id]} "):
            continue
        by_id[t.source_id].append(t)
    return by_id, voided_transaction_ids(db, [t.id for rows in by_id.values() for t in rows])


def net(lines, account_id, credit=False):
    if account_id is None:
        return ZERO
    return sum(((line.credit-line.debit if credit else line.debit-line.credit) for line in lines
                if line.account_id == account_id), ZERO)


def book_history(db, asset, evidence=None):
    t = asset.asset_type
    by_id, voided = evidence if evidence is not None else asset_transaction_map(db, [asset])
    txns = by_id[asset.id]
    rows, warnings, blockers = [], [], []
    voided_acquisition = False
    latest_book_charge = None
    total, opening, linked_cost = ZERO, ZERO, ZERO
    annual = defaultdict(lambda: {"opening_depreciation": ZERO, "posted_depreciation": ZERO})
    sales = []
    for tx in txns:
        lines = tx.lines
        accum = net(lines, t.accumulated_depreciation_account_id, credit=True)
        cost = net(lines, t.asset_account_id)
        charge = net(lines, t.depreciation_expense_account_id)
        is_void = tx.id in voided
        verified = False
        amount = None
        if tx.source_type == "depreciation":
            verified = accum > ZERO and accum == charge and len(lines) == 2 and tx.date >= asset.placed_in_service_date
            if verified:
                amount = accum
                if not is_void:
                    total += amount
                    latest_book_charge = max(latest_book_charge or tx.date, tx.date)
                    annual[tx.date.year]["posted_depreciation"] += amount
        elif tx.source_type in ("asset_acquisition", "opening_balance"):
            verified = (cost == Decimal(money(asset.purchase_price)) and accum >= ZERO and
                        tx.date >= asset.purchase_date and (not accum or tx.date >= asset.placed_in_service_date) and
                        (tx.source_type == "opening_balance" or accum == ZERO))
            if is_void:
                voided_acquisition = True
            if verified:
                if tx.source_type == "opening_balance":
                    amount = accum
                    if not is_void:
                        opening += amount
                        if amount:
                            latest_book_charge = max(latest_book_charge or tx.date, tx.date)
                        annual[tx.date.year]["opening_depreciation"] += amount
                if not is_void:
                    linked_cost += cost
        else:
            # These are the original disposal splits, not a second valuation.
            proceeds = Decimal(money(asset.disposal_proceeds))
            carrying = Decimal(money(asset.purchase_price))-Decimal(money(asset.accumulated_depreciation))
            gain = proceeds-carrying
            # Match the actual cost and accumulator release, and the existing
            # gain/loss journal's labelled residual (not just a computed gain).
            residual_lines = [line for line in lines if (line.description or "") in (
                f"Gain on disposal {asset.asset_number}", f"Loss on disposal {asset.asset_number}")]
            residual = sum((line.credit-line.debit for line in residual_lines), ZERO)
            proceeds_lines = [line for line in lines if (line.description or "") == f"Disposal proceeds {asset.asset_number}"]
            received = sum((line.debit-line.credit for line in proceeds_lines), ZERO)
            verified = (asset.status == FixedAssetStatus.DISPOSED and tx.date == asset.disposal_date and
                        cost == -Decimal(money(asset.purchase_price)) and
                        accum == -Decimal(money(asset.accumulated_depreciation)) and
                        residual == gain and received == proceeds and
                        len(lines) == 1 + bool(proceeds) + bool(Decimal(money(asset.accumulated_depreciation))) + bool(gain))
            if verified and not is_void:
                sales.append({"transaction_id": tx.id, "date": day(tx.date), "proceeds": money(received),
                              "carrying_value": money(carrying), "gain_loss": money(residual)})
        if is_void or not verified:
            message = f"Journal {tx.id}: {'voided' if is_void else 'source or current mapping needs review'}."
            warnings.append(message)
            if not is_void:
                blockers.append(message)
        rows.append({"transaction_id": tx.id, "date": day(tx.date), "kind": tx.source_type,
                     "status": "voided" if is_void else "linked" if verified else "review",
                     "book_depreciation": money(amount) if amount is not None else None,
                     "description": tx.description,
                     "lines": [{"account_id": line.account_id, "debit": money(line.debit), "credit": money(line.credit)}
                               for line in sorted(lines, key=lambda x: x.id)]})
    if latest_book_charge is not None and (asset.last_depreciation_date is None or asset.last_depreciation_date < latest_book_charge):
        message = "The register depreciation cutoff precedes linked book charges. Review the cutoff before posting or forecasting."
        warnings.append(message)
        blockers.append(message)
    registered = Decimal(money(asset.accumulated_depreciation))
    gap = registered-opening-total
    if gap:
        message = "Register accumulated depreciation differs from linked opening and depreciation journals. The difference is not inferred to be depreciation."
        warnings.append(message)
        blockers.append(message)
    if linked_cost != Decimal(money(asset.purchase_price)):
        warnings.append("Purchase cost is not fully supported by uniquely linked acquisition journals. It may have been entered separately; review the ledger.")
        if voided_acquisition or linked_cost:
            blockers.append("Linked acquisition evidence has been voided or does not match the registered cost.")
    if asset.status == FixedAssetStatus.DISPOSED and len(sales) != 1:
        warnings.append("The recorded disposal could not be uniquely verified against its journal.")
    return {**policy(asset), "format": "aera.asset-book-history.v1", "book_only": True,
            "carrying_value_before_disposal_or_current": money(book_value(asset)),
            "active_register_carrying_value": money(book_value(asset)) if asset.status == FixedAssetStatus.REGISTERED else "0.00",
            "linked_acquisition_cost": money(linked_cost), "linked_opening_depreciation": money(opening),
            "linked_posted_depreciation": money(total), "unexplained_accumulated_difference": money(gap),
            "annual": [{"year": y, **{k: money(v) for k,v in values.items()}} for y,values in sorted(annual.items())],
            "journals": rows, "disposal": sales[0] if len(sales)==1 else None,
            "history_status": "review" if warnings else "linked_journals_match", "warnings": warnings,
            "posting_blockers": blockers}


def book_projection(db, asset, first_run_date, frequency, periods):
    """Simulate native runs from the current register, never mutate an ORM row."""
    from app.services.loan_planning import due_date

    if asset.status != FixedAssetStatus.REGISTERED:
        refuse("Only an active registered asset can be projected.")
    if frequency not in ("monthly", "quarterly", "annual") or not 1 <= periods <= 120:
        refuse("Choose monthly, quarterly or annual runs and 1 to 120 periods.")
    validate_register(asset)
    history = book_history(db, asset)
    if history["posting_blockers"]:
        refuse("The linked asset journal history does not agree with the register. Review book history before forecasting.")
    if first_run_date < max(asset.purchase_date, asset.last_depreciation_date or asset.purchase_date):
        refuse("The first forecast run cannot precede the purchase or current register cutoff.")
    if any(r["date"] > day(first_run_date) for r in history["journals"] if r["status"] != "voided"):
        refuse("The first forecast run cannot precede existing linked asset journals.")
    try:
        dates = [due_date(first_run_date, frequency, i) for i in range(periods)]
    except (OverflowError, ValueError):
        refuse("The forecast extends beyond supported calendar dates.")

    simulated = SimpleNamespace(
        status=asset.status, placed_in_service_date=asset.placed_in_service_date,
        last_depreciation_date=asset.last_depreciation_date, purchase_price=asset.purchase_price,
        salvage_value=asset.salvage_value, accumulated_depreciation=asset.accumulated_depreciation,
        asset_type=asset.asset_type,
    )
    opening = book_value(simulated)
    annual = defaultdict(lambda: ZERO)
    rows = []
    for run_date in dates:
        before = book_value(simulated)
        amount = period_depreciation(simulated, run_date)
        if amount:
            simulated.accumulated_depreciation = _q(simulated.accumulated_depreciation + amount)
            simulated.last_depreciation_date = run_date
        annual[run_date.year] += amount
        rows.append({"run_date": day(run_date), "opening_book_value": money(before),
                     "projected_depreciation": money(amount),
                     "accumulated_depreciation": money(simulated.accumulated_depreciation),
                     "closing_book_value": money(book_value(simulated))})
    return {**policy(asset), "format": "aera.asset-book-projection.v1", "book_only": True,
            "ledger_posted": False, "first_run_date": day(first_run_date), "frequency": frequency,
            "periods": periods, "opening_book_value": money(opening),
            "closing_book_value": money(book_value(simulated)),
            "projected_depreciation": money(opening-book_value(simulated)),
            "annual": [{"year": year, "projected_depreciation": money(amount)}
                       for year, amount in sorted(annual.items())],
            "runs": rows, "warnings": history["warnings"],
            "convention": "Forward estimate from the current register using unchanged book terms, native full-month calculation and selected posting cadence; no tax calculation. Actual postings and mapping/closing-period checks are separate."}


def disposal_review(db, asset, disposal_date, proceeds, deposit_account_id, catch_up_depreciation=False):
    if asset.status != FixedAssetStatus.REGISTERED:
        refuse("Asset is already disposed")
    validate_register(asset)
    if disposal_date < asset.purchase_date or (asset.last_depreciation_date and disposal_date < asset.last_depreciation_date):
        refuse("Disposal cannot precede the purchase or the last recorded depreciation/opening cutoff.")
    try:
        proceeds = exact_asset_money(proceeds)
    except ValueError:
        refuse("Enter nonnegative disposal proceeds to the cent.")
    if proceeds < ZERO:
        refuse("Enter nonnegative disposal proceeds to the cent.")
    t = asset.asset_type
    asset_account = account(db, t.asset_account_id, {AccountType.ASSET}, "fixed asset")
    if asset_account.bank_kind:
        refuse("The fixed asset account cannot be a bank account.")
    if proceeds:
        deposit = account(db, deposit_account_id, {AccountType.ASSET}, "proceeds deposit")
        if deposit.id in (t.asset_account_id, t.accumulated_depreciation_account_id):
            refuse("Proceeds cannot be deposited into the fixed asset or accumulated depreciation account.")
    history = book_history(db, asset)
    if any(r["date"] > day(disposal_date) for r in history["journals"] if r["status"] != "voided"):
        refuse("A linked asset journal is dated after this disposal. Review the asset's history before posting.")
    if any(r["kind"] == "asset_disposal" and r["status"] != "voided" for r in history["journals"]):
        refuse("An existing disposal journal is linked to this asset. Review the register before posting again.")
    if history["posting_blockers"]:
        refuse("The linked asset journal history does not agree with the register. Review the book history before disposal.")
    warnings = list(history["warnings"])
    due = None
    try:
        due = period_depreciation(asset, disposal_date)
    except HTTPException:
        if catch_up_depreciation:
            raise
        warnings.append("Book depreciation settings are incomplete. Final depreciation could not be estimated.")
    catch_up = due if catch_up_depreciation else ZERO
    if due and not catch_up_depreciation:
        warnings.append("The native book calculation has additional depreciation due. This disposal excludes it as requested.")
    accumulated = Decimal(money(asset.accumulated_depreciation)) + catch_up
    if catch_up:
        validate_depreciation_accounts(db, t)
    elif accumulated:
        accum_account = account(db, t.accumulated_depreciation_account_id, {AccountType.ASSET}, "accumulated depreciation")
        if accum_account.id == asset_account.id or accum_account.bank_kind:
            refuse("Use a distinct, nonbank accumulated depreciation account.")
    cost = Decimal(money(asset.purchase_price))
    carrying = cost - accumulated
    residual = proceeds - carrying
    gain_account = find_disposal_account(db) if residual else None
    if gain_account and gain_account.id in (t.asset_account_id, t.accumulated_depreciation_account_id,
                                           t.depreciation_expense_account_id, deposit_account_id):
        refuse("The gain/loss account must be distinct from the asset, depreciation and deposit accounts.")
    result = {**policy(asset), "disposal_date": day(disposal_date), "proceeds": money(proceeds),
              "deposit_account_id": deposit_account_id, "catch_up_depreciation": bool(catch_up_depreciation),
              "depreciation_due": money(due) if due is not None else None,
              "proposed_depreciation": money(catch_up), "accumulated_at_disposal": money(accumulated),
              "carrying_value_at_disposal": money(carrying), "gain_loss": money(residual),
              "gain_loss_account_id": gain_account.id if gain_account else None,
              "gain_loss_account_will_be_created": bool(residual and gain_account is None),
              "history_digest": digest(history), "warnings": warnings, "book_only": True, "ledger_posted": False}
    result["preview_token"] = digest(result)
    return result


def register_reconciliation(db):
    """Current active register versus the accrual GL, grouping shared accounts once.

    This is an all-posted-dates control, not a reconstructed historical balance
    sheet. Disposed assets stay in history, not in the active carrying value.
    Unmapped amounts and incompatible mappings remain visible separately.
    """
    from app.services.bank_register import gl_balances

    types = db.query(FixedAssetType).order_by(FixedAssetType.id).all()
    assets = db.query(FixedAsset).filter_by(status=FixedAssetStatus.REGISTERED).order_by(FixedAsset.id).all()
    by_type = defaultdict(list)
    for a in assets:
        by_type[a.asset_type_id].append(a)
    groups = {}
    missing = []
    cost_total = accum_total = ZERO
    for t in types:
        members = by_type[t.id]
        cost = sum((Decimal(money(a.purchase_price)) for a in members), ZERO)
        accum = sum((Decimal(money(a.accumulated_depreciation)) for a in members), ZERO)
        cost_total += cost
        accum_total += accum
        for aid, role, expected in ((t.asset_account_id, "cost", cost),
                                    (t.accumulated_depreciation_account_id, "accumulated_depreciation", -accum)):
            if aid is None:
                if members and (role == "cost" or accum or t.book_depreciable):
                    missing.append({"asset_type_id": t.id, "asset_type": t.name, "role": role,
                                    "asset_count": len(members), "expected_debit_balance": money(expected)})
                continue
            row = groups.setdefault(aid, {"account_id": aid, "roles": set(), "expected": ZERO, "types": []})
            row["roles"].add(role)
            row["expected"] += expected
            row["types"].append({"asset_type_id": t.id, "asset_type": t.name, "role": role,
                                 "asset_count": len(members), "expected_debit_balance": money(expected)})
    ledger = gl_balances(db, groups.keys())
    accounts = {a.id: a for a in db.query(Account).filter(Account.id.in_(groups)).all()} if groups else {}
    rows = []
    for aid, g in sorted(groups.items()):
        a = accounts.get(aid)
        roles = sorted(g["roles"])
        problems = []
        if len(roles) > 1:
            problems.append("Account is mapped for both cost and accumulated depreciation.")
        if a is None:
            problems.append("Mapped account is missing.")
        elif a.account_type != AccountType.ASSET:
            problems.append("Mapped account is not an asset account.")
        elif a.bank_kind:
            problems.append("Mapped fixed-asset account is a bank account.")
        if a is not None and not a.is_active:
            problems.append("Mapped account is inactive.")
        valid_basis = a is not None and a.account_type == AccountType.ASSET
        actual = _q(ledger[aid]) if valid_basis else None
        difference = _q(actual-g["expected"]) if actual is not None else None
        status = "mapping_review" if problems else "matches" if difference == ZERO else "difference"
        rows.append({"account_id": aid, "account_number": a.account_number if a else None,
                     "account_name": a.name if a else None, "roles": roles, "types": g["types"],
                     "expected_debit_balance": money(g["expected"]),
                     "ledger_debit_balance": money(actual) if actual is not None else None,
                     "ledger_less_register": money(difference) if difference is not None else None,
                     "status": status, "warnings": problems})
    return {"format": "aera.asset-register-reconciliation.v1", "scope": "current_register_all_posted_dates",
            "basis": "accrual", "book_only": True, "ledger_posted": False,
            "active_asset_count": len(assets), "register_cost": money(cost_total),
            "register_accumulated_depreciation": money(accum_total), "register_book_value": money(cost_total-accum_total),
            "accounts": rows, "unmapped": missing,
            "status": "review" if missing or any(r["status"] != "matches" for r in rows) else "mapped_balances_match",
            "note": "All posted accrual-ledger dates, including future-dated entries; current active register only. Shared mappings are grouped once. Matching totals do not prove that individual assets are correctly posted."}
