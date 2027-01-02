"""What the worksheet screens work out, with no Qt, so the desktop and web apps share it."""
from aera import amounts
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import opening_payroll, payroll_deposits
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera import (controls, documents, forecasts, funds, hoa, intercompany, job_costing, loans, schedules,
                  vehicles, workpapers)
from aera.ui import book_links, services

def _money(value, name):
    try:
        number = Decimal(amounts.plain(value))
    except InvalidOperation:
        raise ValueError(f"{name}: {value!r} is not a number") from None
    if not number.is_finite():
        raise ValueError(f"{name}: {value!r} is not a number")
    return number

def _whole(value, name):
    number = _money(value, name)
    if number != number.to_integral_value():
        raise ValueError(f"{name}: {value!r} must be a whole number")
    return int(number)

def _day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{value!r} is not a date (YYYY-MM-DD)") from None

class Sheet:
    group = title = hint = ""
    tables = ()  # (name, accessible title, column titles)
    result_headers = ()
    load_label = load_ask = ""  # a "load from books" button, and the question it asks if it needs input

    def __init__(self, workspace):
        self.workspace = workspace

    def compute(self, data):
        raise NotImplementedError

    def choices(self, name, data):
        """{column number: values to pick from} for a table, given the rows on screen."""
        return {}

    def before_save(self, data):
        """Anything to record about the change from the saved rows to these."""

    def from_books(self, data, answer=""):
        """{table name: rows} to put in place of what is on screen. Nothing is saved."""
        raise NotImplementedError

class OrdersSheet(Sheet):
    group, title = "orders", "Estimates and purchase orders"
    hint = ("Kind is estimate or purchase order. Neither posts anything. Select one row and Convert to make "
            "it an invoice (estimate) or a bill (purchase order) dated today. To invoice or bill only part, type "
            "the amount under Convert now; the rest stays open. To receive or bill by quantity instead, list the "
            "order's lines in the second table: type a quantity under Convert quantity, or leave them all empty "
            "to take everything left. For sales tax on an estimate, give the rate and the tax account: it is added to "
            "each invoice made from its lines. Totals here are before tax.")
    tables = (("orders", "Order", ("Number", "Kind", "Customer or vendor", "Total", "Status", "Converted so far",
                                   "Convert now", "Tax rate %", "Tax account")),
              ("lines", "Order line", ("Order number", "Item ID", "Description", "Account", "Quantity", "Unit price",
                                       "Converted quantity", "Convert quantity")))
    result_headers = ("Kind", "Open", "Open total")

    def take_lines(self, data, number):
        """The order's lines to convert now: [(row, quantity, unit price)]. Empty when it has no lines."""
        mine = [r for r in data.get("lines", []) if str(r[0]).strip() == number]
        if not mine:
            return []
        for order in data.get("orders", []):  # an amount would be ignored and everything left billed
            done, asked = (str(v).strip() for v in (list(order) + [""] * 7)[5:7])
            if str(order[0]).strip() != number:
                continue
            if asked:
                raise ValueError(f"{number} has lines: type quantities under Convert quantity, not an amount under "
                                 "Convert now.")
            if done and _money(done, number):
                raise ValueError(f"{number} was already converted in part by amount, so converting its lines could "
                                 "bill the same thing twice. Convert the rest by amount (remove its lines), or "
                                 "reduce the line quantities and clear Converted so far.")
        asked_any = any(str((list(r) + [""] * 8)[7]).strip() for r in mine)
        out = []
        for row in mine:
            row[:] = (list(row) + [""] * 8)[:8]
            quantity, price = _money(row[4], number), _money(row[5], number)
            done = _money(row[6], number) if str(row[6]).strip() else Decimal("0")
            left = quantity - done
            asked = str(row[7]).strip()
            take = _money(asked, number) if asked else Decimal("0") if asked_any else left
            if quantity <= 0 or price < 0 or not 0 <= take <= left:
                raise ValueError(f"{number}: {row[2] or row[1]} has {left} left to convert.")
            if take:
                out.append((row, take, price))
        if not out:
            raise ValueError(f"{number} has nothing left to convert.")
        return out

    def convert_lines(self, data, number, row, party_id, kind, take):
        """Create the itemized invoice or bill for the quantities taken and mark them on the order."""
        from aera import itemized_documents
        from aera.ui import entry_service
        row[:] = (list(row) + [""] * 9)[:9]
        rate, tax_account = str(row[7]).strip(), ""
        if rate and _money(rate, number):
            if kind != "AR":
                raise ValueError(f"{number}: sales tax here is for estimates only. Clear the tax rate, then add "
                                 "purchase tax on the bill.")
            from aera.ui import sales
            tax_account = sales._account(self.workspace, row[8], ("LIABILITY",), "Sales tax account")
        else:
            rate = "0"
        accounts = {}
        for identity, name, _type in entry_service.accounts(self.workspace):
            accounts[identity] = accounts[name.lower()] = identity
        lines = []
        for line, quantity, price in take:
            account = accounts.get(str(line[3]).strip()) or accounts.get(str(line[3]).strip().lower())
            if not account:
                raise ValueError(f"{number}: there is no account called {line[3]!r}.")
            lines.append({"description": str(line[2]) or str(line[1]), "quantity": str(quantity),
                          "unit_price": str(price), "account_id": account, "item_id": str(line[1]).strip(),
                          "taxable": rate != "0"})
        doc_id = itemized_documents.approve_document(
            CompanyStore(self.workspace.path),
            {"kind": kind, "party_id": party_id, "document_number": "", "posted_on": date.today().isoformat(),
             "lines": lines, "tax_rate": rate, "tax_account": tax_account})
        for line, quantity, _price in take:
            line[6], line[7] = str((_money(line[6], number) if str(line[6]).strip() else 0) + quantity), ""
        left = sum((_money(r[4], number) - (_money(r[6], number) if str(r[6]).strip() else 0)
                    for r in (list(x) + [""] * 8 for x in data["lines"]) if str(r[0]).strip() == number),
                   Decimal("0"))
        row[4], row[6] = "converted" if left == 0 else "part converted", ""
        return doc_id

    def next_part(self, row):
        """(amount to convert now, converted total afterwards, status afterwards) for one order row."""
        order = self._order(row)
        rate = str((list(row) + [""] * 9)[7]).strip()
        if rate and _money(rate, order.document_id):
            raise ValueError(f"{order.document_id} has sales tax, which is added only when converting item lines. "
                             "Add its lines in the second table.")
        done, asked = (str(v).strip() for v in (list(row) + ["", ""])[5:7])
        done = _money(done, order.document_id) if done else Decimal("0")
        left = order.total - done
        if row[4] == "converted" or left <= 0:
            raise ValueError("That order is already converted.")
        amount = _money(asked, order.document_id) if asked else left
        if not 0 < amount <= left:
            raise ValueError(f"{order.document_id}: convert more than zero and no more than the {left:.2f} still open.")
        return amount, done + amount, "converted" if amount == left else "part converted"

    def _order(self, row):
        number, kind, _party, total, status = list(row)[:5]
        if not number or kind not in ("estimate", "purchase order"):
            raise ValueError("Every order needs a number, and a kind of estimate or purchase order.")
        cls = documents.Estimate if kind == "estimate" else documents.PurchaseOrder
        return cls(number, _party, _money(total, number), status or "draft")

    def compute(self, data):
        orders = []
        for row in data["orders"]:
            mine = [(list(x) + [""] * 8)[:8] for x in data.get("lines", []) if str(x[0]).strip() == row[0]]
            if mine:  # an order with lines is open by the quantities not yet converted
                left = sum(((_money(x[4], row[0]) - (_money(x[6], row[0]) if str(x[6]).strip() else 0))
                            * _money(x[5], row[0]) for x in mine), Decimal("0"))
                orders.append((row[1], self._order(row), left))
                continue
            order, done = self._order(row), str((list(row) + [""])[5]).strip()
            done = _money(done, order.document_id) if done else Decimal("0")
            orders.append((row[1], order, order.total - done))
        numbers = [o.document_id for _k, o, _left in orders]
        if len(numbers) != len(set(numbers)):
            raise ValueError("Two orders have the same number.")
        out = []
        for kind in ("estimate", "purchase order"):
            open_ones = [left for k, o, left in orders if k == kind and o.status != "converted"]
            if any(k == kind for k, _o, _left in orders):
                out.append((kind, len(open_ones), f"{sum(open_ones, Decimal('0')):.2f}"))
        return out

class MileageSheet(Sheet):
    group, title = "mileage", "Vehicles and mileage"
    hint = ("Purpose is business, personal, commuting or other. Trip miles must add up to the year's odometer "
            "readings. Enter the mileage rate and where it comes from; no rate is filled in for you. IRS business "
            "rates: 2026 was 0.725 to June 30 and 0.76 from July 1, so enter 0.725/0.76; 2027 is 0.765.")
    tables = (("vehicles", "Vehicle", ("Vehicle ID", "Description")),
              ("trips", "Trip", ("Trip ID", "Vehicle ID", "Date", "Miles", "Purpose", "Odometer start",
                                 "Odometer end")),
              ("years", "Year", ("Vehicle ID", "Year", "Odometer at start", "Odometer at end", "Rate per mile",
                                 "Rate source")))
    result_headers = ("Vehicle", "Year", "Business miles", "Business use %", "Mileage amount")

    def compute(self, data):
        log = vehicles.VehicleLog()
        for identity, description in data["vehicles"]:
            log = log.add_vehicle(identity, description)
        for trip, vehicle, day, miles, purpose, start, end in data["trips"]:
            log = log.add_trip({"trip_id": trip, "vehicle_id": vehicle, "trip_date": _day(day),
                                "miles": str(_money(miles, trip)), "purpose": purpose,
                                "odometer_start": _whole(start, trip), "odometer_end": _whole(end, trip)})
        out = []
        for vehicle, year, start, end, rate, source in data["years"]:
            first, _, second = str(rate).partition("/")  # "first half/second half" when the rate changed
            report = vehicles.annual_vehicle_report(log, vehicle, _whole(year, "year"), _money(start, "start"),
                                                    _money(end, "end"), _money(first, "rate"), source)
            amount = report["mileage_amount"]
            if second.strip():
                late = sum((t.miles for t in log.trips if t.vehicle_id == vehicle and t.purpose == "business"
                            and f"{year}-07-01" <= t.trip_date <= f"{year}-12-31"), Decimal("0"))
                amount = ((report["business_miles"] - late) * _money(first, "rate")
                          + late * _money(second.strip(), "rate")).quantize(Decimal("0.01"), rounding="ROUND_HALF_UP")
            out.append((vehicle, year, report["business_miles"], report["business_use_pct"], amount))
        return out

class FundsSheet(Sheet):
    group, title = "funds", "Funds and HOA owners"
    hint = ("Restriction is " + ", ".join(funds.RESTRICTIONS) + ". Name a ledger account to take a fund's "
            "balance from your books. For HOA rows, kind is assessment or payment. Load from books takes fund "
            "amounts from entries tagged [Fund: id] and owner rows from customer invoices and payments.")
    load_label = "Load from books"
    tables = (("funds", "Fund", ("Fund ID", "Name", "Restriction", "Ledger account")),
              ("lines", "Fund amount", ("Fund ID", "Amount")),
              ("reserves", "Reserve", ("Reserve ID", "Fund ID", "Amount", "Purpose")),
              ("owners", "Owner entry", ("Unit", "Kind", "Period or date", "Amount", "Reference")))
    result_headers = ("Fund or unit", "Balance", "Reserved", "Available or owed")

    def compute(self, data):
        definitions = [funds.FundDefinition(*row[:3]) for row in data["funds"]]
        lines = [funds.FundLine(f, _money(a, f)) for f, a in data["lines"]]
        lines += [funds.FundLine(row[0], book_links.balance(self.workspace, row[3]))
                  for row in data["funds"] if len(row) > 3 and row[3]]
        balances = funds.fund_balances(definitions, lines)
        check = funds.reserve_check(definitions, balances,
                                    [funds.Reserve(r, f, _money(a, r), why) for r, f, a, why in data["reserves"]])
        out = [(d.name, balances.by_fund[d.fund_id], check.reserved_by_fund[d.fund_id],
                check.available_by_fund[d.fund_id]) for d in definitions]
        ledger = hoa.OwnerLedger()
        for unit, kind, when, amount, reference in data["owners"]:
            if kind not in ("assessment", "payment"):
                raise ValueError(f"{unit}: kind must be assessment or payment")
            add = ledger.assess if kind == "assessment" else ledger.pay
            ledger = add(unit, _money(amount, unit), when, reference) if kind == "payment" \
                else add(unit, when, _money(amount, unit), reference)
        for unit in dict.fromkeys(e.unit for e in ledger.entries):
            out.append((f"Unit {unit}", ledger.balance(unit), "", max(ledger.balance(unit), Decimal("0"))))
        return out

    def from_books(self, data, answer=""):
        out = {}
        amounts = book_links.fund_amounts(self.workspace)
        if amounts:
            out["lines"] = [[fund, f"{total:.2f}"] for fund, total in amounts]
        owners = book_links.owner_entries(self.workspace)
        if owners:
            out["owners"] = [list(row) for row in owners]
        if not out:
            raise ValueError("Nothing to load: there are no [Fund: id] entries and no customer invoices.")
        return out

class JobCostsSheet(Sheet):
    group, title = "job_costs", "Job costing"
    hint = "One row per cost. Figures are for review; nothing is posted."
    tables = (("costs", "Job cost", ("Job", "Category", "Amount")),)
    result_headers = ("Job", "Category", "Total")
    load_label = "Load from books"

    def from_books(self, data, answer=""):
        found = book_links.job_costs(self.workspace)
        if not found:
            raise ValueError("No entries are tagged. Put [Job: name] in an expense entry's description.")
        return {"costs": [[job, account, f"{total:.2f}"] for job, account, total in found]}

    def compute(self, data):
        ledger = job_costing.JobLedger()
        for job, category, amount in data["costs"]:
            ledger = ledger.add_cost(job, category, _money(amount, job))
        out = []
        for job in dict.fromkeys(j for j, _c, _a in ledger.entries):
            out += [(job, category, total) for category, total in ledger.by_category(job).items()]
            out.append((job, "All", ledger.job_total(job)))
        return out

class GroupCompaniesSheet(Sheet):
    group, title = "group_companies", "Group companies"
    hint = ("Amounts are debit positive. Each intercompany pair shares a link ID. Each company's balances "
            "and each elimination must sum to zero. The books of the companies are not changed.")
    load_label = "Load company balances"
    load_ask = "Company files beside this one, separated by commas"
    tables = (("intercompany", "Intercompany entry", ("Company", "Other company", "Link ID", "Amount", "Date")),
              ("balances", "Company balance", ("Company", "Account", "Amount")),
              ("eliminations", "Elimination line", ("Elimination ID", "Account", "Amount", "Approved by")))
    result_headers = ("Item", "Detail", "Amount")

    def compute(self, data):
        matched = intercompany.match_intercompany(
            [intercompany.IcEntry(a, b, link, _money(amount, link), _day(day))
             for a, b, link, amount, day in data["intercompany"]])
        out = [(f"Link {link}", "matched", "") for link in matched.matched]
        out += [(f"Link {i.link_id}", f"{i.kind}: {i.detail}", i.difference) for i in matched.issues]
        books = {}
        for company, account, amount in data["balances"]:
            accounts = books.setdefault(company, {})
            accounts[account] = accounts.get(account, Decimal("0")) + _money(amount, account)
        grouped = {}
        for identity, account, amount, approver in data["eliminations"]:
            entry = grouped.setdefault(identity, ({}, approver))
            entry[0][account] = entry[0].get(account, Decimal("0")) + _money(amount, identity)
        eliminations = [intercompany.Elimination(k, adjustments, who, k)
                        for k, (adjustments, who) in grouped.items()]
        if books:
            combined = intercompany.consolidate(books, eliminations)
            out += [("Consolidated", account, total) for account, total in sorted(combined.balances.items())]
        return out

    credentials = None  # company -> {"password"} or {"username", "user_password"}, set for one load only

    def from_books(self, data, answer=""):
        names = [n.strip() for n in answer.split(",") if n.strip()]
        if not names:
            raise ValueError("Name the company files to load, separated by commas.")
        rows = book_links.company_balances(self.workspace, names, self.credentials)
        if not rows:
            raise ValueError("Those companies have no entries yet.")
        return {"balances": [[company, account, f"{total:.2f}"] for company, account, total in rows]}

class ExchangeSheet(Sheet):
    group, title = "exchange", "Foreign currency gain or loss"
    hint = ("The books stay in one currency; this works out the difference to enter as a journal entry. Kind is "
            "receivable or payable. Rates are home currency for one unit of the foreign currency; enter them and "
            "say where they come from. Nothing is posted.")
    tables = (("items", "Item", ("Reference", "Kind", "Currency", "Foreign amount", "Rate booked",
                                 "Rate now or paid", "Rate source")),)
    result_headers = ("Reference", "Booked", "Now", "Gain (loss)")

    def compute(self, data):
        out, total = [], Decimal("0")
        for row in data["items"]:
            ref, kind, currency, amount, booked, now, source = (str(v).strip() for v in (list(row) + [""] * 7)[:7])
            if not ref or kind not in ("receivable", "payable") or not currency or not source:
                raise ValueError("Every item needs a reference, a kind of receivable or payable, a currency and "
                                 "a rate source.")
            foreign, first, second = (_money(v, ref) for v in (amount, booked, now))
            if foreign <= 0 or first <= 0 or second <= 0:
                raise ValueError(f"{ref}: the amount and both rates must be more than zero.")
            was = (foreign * first).quantize(Decimal("0.01"), ROUND_HALF_UP)
            is_now = (foreign * second).quantize(Decimal("0.01"), ROUND_HALF_UP)
            gain = is_now - was if kind == "receivable" else was - is_now
            total += gain
            out.append((ref, f"{was:.2f}", f"{is_now:.2f}", f"{gain:.2f}"))
        if out:
            out.append(("Total", "", "", f"{total:.2f}"))
        return out


class LoanApprovalSheet(Sheet):
    group, title = "loan_approvals", "Loan payment approval"
    hint = ("Optional. With yes under Require two people, a loan payment can be recorded only after a signed-in "
            "user other than the one recording it has listed it here and saved. Only an administrator can change "
            "the setting.")
    tables = (("setting", "Setting", ("Require two people (yes or no)",)),
              ("approvals", "Approval", ("Loan ID", "Payment number", "Approved by")))
    result_headers = ("Setting or loan", "Payment", "Approved by")

    def before_save(self, data):
        """The approver is the signed-in user, never what was typed."""
        from aera import security
        from aera.company_records import load_state
        saved = load_state(CompanyStore(self.workspace.path)).get(self.group) or {}
        required = _required(data)
        if required != _required(saved):
            security.permit(self.workspace.path, "users")
        known = {(str(r[0]), str(r[1])): r[2] for r in saved.get("approvals", []) if len(r) > 2}
        rows = []
        for row in data["approvals"]:
            loan, number = (str(v).strip() for v in (list(row) + ["", ""])[:2])
            if not loan and not number:
                continue
            _whole(number, loan)
            who = known.get((loan, number))
            if not who:
                who = security.permit(self.workspace.path, "post")
                if not who:
                    raise ValueError("Sign in as a company user to approve a payment.")
            rows.append([loan, number, who])
        data["approvals"] = rows

    def compute(self, data):
        out = [("Two people required", "", "yes" if _required(data) else "no")]
        return out + [tuple((list(r) + ["", "", ""])[:3]) for r in data["approvals"]]


def _required(data):
    rows = data.get("setting") or []
    answer = str(rows[0][0]).strip().lower() if rows else ""
    if answer not in ("", "yes", "no"):
        raise ValueError("Require two people is yes or no.")
    return answer == "yes"


class PeriodLockSheet(Sheet):
    group, title = "period_lock", "Close and lock a period"
    hint = ("Enter the last day of the period. The preview lists what to look at first. Locking stops new "
            "entries and edits dated on or before that day. Only an administrator can reopen it, and must say why.")
    tables = (("lock", "Lock", ("Lock through (YYYY-MM-DD)",)),)
    result_headers = ("Check", "Figure")

    def through(self, data):
        rows = [r for r in data["lock"] if str(r[0]).strip()]
        if len(rows) != 1:
            raise ValueError("Give one date to lock through.")
        return date.fromisoformat(_day(str(rows[0][0]).strip()))

    def compute(self, data):
        from aera.company_records import load_state
        from aera.ui import services
        through = self.through(data).isoformat()
        store = CompanyStore(self.workspace.path)
        ledger = services.read_accounts(self.workspace)
        totals = {"INCOME": Decimal("0"), "EXPENSE": Decimal("0")}
        balance, count = Decimal("0"), 0
        for posting in ledger["postings"]:
            if posting["posted_on"] > through:
                continue
            count += 1
            for account, value in posting["splits"]:
                balance += Decimal(value)
                kind = ledger["types"].get(account)
                if kind in totals:
                    totals[kind] += Decimal(value)
        state = load_state(store)
        book = state.get("bank_lines")
        waiting = sum(1 for x in book.lines if x.date <= through and x.status in ("unmatched", "categorised")) \
            if book else 0
        closed = store.read().closed_through
        tasks = (state.get("close_checklist") or {}).get("tasks", [])
        return [("Locked now through", closed.isoformat() if closed else "not locked"),
                ("Entries dated on or before " + through, str(count)),
                ("Do those entries balance", "yes" if balance == 0 else f"no, off by {balance:.2f}"),
                ("Income to date", f"{-totals['INCOME']:.2f}"),
                ("Expenses to date", f"{totals['EXPENSE']:.2f}"),
                ("Net income to date", f"{-totals['INCOME'] - totals['EXPENSE']:.2f}"),
                ("Bank lines still to categorise, match or post", str(waiting)),
                ("Checklist tasks without a name", str(sum(1 for t in tasks if not str(t[2]).strip())))]

    def reopen(self, data, reason):
        """Move the lock back to the entered date, or remove it when the table is empty. Administrators only."""
        from aera import security
        who = security.permit(self.workspace.path, "users")
        rows = [r for r in data["lock"] if str(r[0]).strip()]
        through = self.through(data) if rows else None
        if not str(reason).strip():
            raise ValueError("Say why the period is being reopened.")
        store = CompanyStore(self.workspace.path)
        store.reopen_period(through, actor=who or "Aera user", reason=str(reason).strip(),
                            expected_generation=store.read().generation)
        return through

    def lock(self, data):
        """Lock the books through the entered date. Returns the date."""
        from aera import security
        who = security.permit(self.workspace.path, "accounts")  # managers and administrators close the books
        through = self.through(data)
        if through >= date.today():
            raise ValueError("Lock a period that has already ended.")
        store = CompanyStore(self.workspace.path)
        snapshot = store.read()
        if snapshot.closed_through and through <= snapshot.closed_through:
            raise ValueError(f"Already locked through {snapshot.closed_through.isoformat()}.")
        store.close_period(through, actor=who or "Aera user", expected_generation=snapshot.generation)
        return through


class CloseChecklistSheet(Sheet):
    group, title = "close_checklist", "Close checklist"
    hint = "Enter each period's tasks. Fill in who completed a task when it is done."
    tables = (("tasks", "Task", ("Period", "Task", "Completed by")),)
    result_headers = ("Period", "Still open", "Ready to close")

    def compute(self, data):
        periods = {}
        for period, task, who in data["tasks"]:
            if not period or not task:
                raise ValueError("Every task needs a period and a description.")
            periods.setdefault(period, []).append((task, who))
        out = []
        for period, tasks in periods.items():
            checklist = controls.ClosingChecklist(period, [t for t, _w in tasks])
            for task, who in tasks:
                if who:
                    checklist = checklist.complete(task, who)
            out.append((period, "; ".join(checklist.open_items()), "yes" if checklist.can_close() else "no"))
        return out

class AccrualsSheet(Sheet):
    group, title = "accruals", "Prepaid and accrual schedules"
    hint = ("Start month is YYYY-MM. Amounts are released evenly. Name the expense account and the prepaid or "
            "accrual account, then 'Post a month' posts that month's releases once.")
    tables = (("schedules", "Schedule", ("Name", "Amount", "Start month", "Months", "Expense account",
                                         "Balance sheet account")),)
    result_headers = ("Name", "Month", "Release", "In the books")

    def compute(self, data):
        """Each release and whether it was posted, then what is left to release against each account's balance."""
        out, left = [], {}
        for row in data["schedules"]:
            name, amount, start, months, _expense, account = (list(row) + [""] * 6)[:6]
            for release in schedules.prepaid_schedule(_money(amount, name), start, _whole(months, name)):
                done = book_links.already_posted(self.workspace, f"accrual|{name}|{release.period}")
                out.append((name, release.period, f"{release.amount:.2f}", "posted" if done else ""))
                if account and not done:
                    left[account] = left.get(account, Decimal("0")) + release.amount
        for account, remaining in left.items():
            try:
                held = abs(book_links.balance(self.workspace, account))
            except ValueError:
                continue
            out.append((f"Tie-out: {account}", "left to release / balance", f"{remaining:.2f}",
                        "ties" if held == remaining else f"balance is {held:.2f}"))
        return out

class ForecastsSheet(Sheet):
    group, title = "forecasts", "Customer and vendor forecasts"
    hint = "Enter past monthly amounts. The forecast is their average; no growth is assumed."
    tables = (("history", "Past month", ("Customer or vendor", "Month", "Amount")),
              ("horizon", "Forecast length", ("Customer or vendor", "Months ahead")))
    result_headers = ("Customer or vendor", "Per month", "Total")
    load_label = "Load history from books"

    def from_books(self, data, answer=""):
        rows = book_links.monthly_history(self.workspace)
        if not rows:
            raise ValueError("There are no invoices or bills to take history from.")
        out = {"history": [[name, month, f"{total:.2f}"] for name, month, total in rows]}
        if not data.get("horizon"):
            out["horizon"] = [[name, "3"] for name in dict.fromkeys(r[0] for r in rows)]
        return out

    def compute(self, data):
        history = {}
        for party, month, amount in data["history"]:
            history.setdefault(party, {})[month] = _money(amount, party)
        out = []
        for party, months in data["horizon"]:
            made = forecasts.forecast_from_inputs(party, history.get(party, {}), _whole(months, party))
            out.append((party, f"{made['monthly_forecast']:.2f}", f"{made['horizon_total']:.2f}"))
        return out

class WorkpapersSheet(Sheet):
    group, title = "workpapers", "Workpapers and review notes"
    hint = "One note per row. Fill in who resolved a note; keep resolved notes as the record."
    tables = (("notes", "Review note", ("Workpaper", "Author role", "Note", "Resolved by")),)
    result_headers = ("Workpaper", "Notes", "Open")

    def compute(self, data):
        log = workpapers.WorkpaperLog()
        for paper, role, text, resolver in data["notes"]:
            note = log.add_note(paper, role, text)
            if resolver:
                log.resolve(note.note_id, resolver)
        return [(paper, len(log.notes(paper)), sum(not n.resolved for n in log.notes(paper)))
                for paper in dict.fromkeys(row[0] for row in data["notes"])]

OWNER_KINDS = ("owner", "partner", "shareholder", "member")


class OwnersSheet(Sheet):
    group, title = "owners", "Owners, partners and shareholders"
    hint = ("One row per owner. Kind is " + ", ".join(OWNER_KINDS) + ". Percentages are of profit, loss, capital "
            "and stock, 0 to 100; leave one empty if it does not apply. From and To are the days the person held the "
            "share (To empty while they still do). Name the equity accounts that hold their contributions and their "
            "draws or distributions; the Taxora export totals them for the year. No tax ID is kept here.")
    tables = (("owners", "Owner", ("Name", "Kind", "Profit %", "Loss %", "Capital %", "Stock %", "From", "To",
                                   "Contributions account", "Draws account")),)
    result_headers = ("Name", "Kind", "Profit %", "Contributions", "Draws")

    def rows(self, data, start=None, end=None):
        """Each owner as a dict, with the year's contributions and draws from the named accounts."""
        out, totals = [], {}
        for kind in ("Profit %", "Loss %", "Capital %", "Stock %"):
            totals[kind] = Decimal("0")
        for row in data["owners"]:
            name, kind, profit, loss, capital, stock, first, last, paid_in, drawn = (list(row) + [""] * 10)[:10]
            if not str(name).strip():
                raise ValueError("Each owner needs a name.")
            if kind not in OWNER_KINDS:
                raise ValueError(f"{name}: kind must be one of {', '.join(OWNER_KINDS)}")
            shares = {}
            for label, value in (("Profit %", profit), ("Loss %", loss), ("Capital %", capital), ("Stock %", stock)):
                if str(value).strip():
                    amount = _money(value, f"{name} {label}")
                    if not 0 <= amount <= 100:
                        raise ValueError(f"{name}: {label} must be from 0 to 100")
                    shares[label] = amount
                    if not str(last).strip():
                        totals[label] += amount
            if str(first).strip():
                _day(first)
            if str(last).strip():
                _day(last)
            out.append({"name": str(name).strip(), "kind": kind, "shares": shares, "from": str(first).strip(),
                        "to": str(last).strip(),
                        "contributions": book_links.period_change(self.workspace, paid_in, start, end, credit=True)
                        if str(paid_in).strip() else None,
                        "draws": book_links.period_change(self.workspace, drawn, start, end, credit=False)
                        if str(drawn).strip() else None})
        for label, total in totals.items():
            if total > 100:
                raise ValueError(f"Current owners' {label} adds up to {total}, more than 100.")
        return out

    def compute(self, data):
        return [(o["name"], o["kind"], o["shares"].get("Profit %", ""),
                 "" if o["contributions"] is None else o["contributions"], "" if o["draws"] is None else o["draws"])
                for o in self.rows(data)]


class LoanRatesSheet(Sheet):
    group, title = "loan_rates", "Variable-rate loans"
    hint = ("Payments a year can be 12, 4, 26, 52 and so on; rates are annual, as fractions (0.06 is 6%). The payment is worked out again "
            "at each rate change.")
    tables = (("loans", "Loan", ("Name", "Principal", "Starting rate", "Payments", "Payments a year")),
              ("changes", "Rate change", ("Name", "From payment", "New rate")))
    result_headers = ("Name", "No.", "Payment", "Interest", "Principal", "Balance")

    def compute(self, data):
        out = []
        for name, principal, rate, months, *rest in data["loans"]:
            changes = {_whole(month, name): str(_money(new, name))
                       for loan, month, new in data["changes"] if loan == name}
            for row in loans.variable_rate_schedule(str(_money(principal, name)), str(_money(rate, name)),
                                                    _whole(months, name), changes,
                                                    _whole(rest[0], name) if rest and rest[0] else 12):
                out.append((name, row.period, row.payment, row.interest, row.principal, row.closing_balance))
        return out


FIELDS = (("employee_id", "Employee ID"), ("name", "Name"), ("state", "State"), ("filing_status", "Filing status"),
          ("pay_periods", "Pay periods a year"), ("salary", "Salary per pay"), ("hourly_rate", "Hourly rate"),
          ("il_line1", "IL line 1"), ("il_line2", "IL line 2"), ("state_exemptions", "Exemptions / dependents"),
          ("la_block", "LA block A"), ("az_percent", "AZ percent"), ("al_exemption", "AL exemption"), ("co_allowance", "CO allowance"),
          ("mo_status", "MO status"),
          ("ks_personal", "KS personal"), ("state_allow", "Allowances"), ("ca_estimated", "CA estimated"), ("id_child", "ID child $"), ("state_code", "CT/NJ code"), ("state_amount", "IA/MS $"),
           ("second_income", "Spouse earns"), ("one_earner", "WV one job"), ("county_rate", "IN/MD county %"), ("va_age_blind", "VA age/blind"), ("state_extra", "Extra state tax"),
          ("suta_rate", "Unemployment rate %"), ("step2", "W-4 step 2 (yes/no)"), ("step3", "W-4 step 3"),
          ("step4a", "W-4 4a"), ("step4b", "W-4 4b"), ("step4c", "W-4 4c"), ("pretax", "Pre-tax health/cafeteria"), ("posttax", "After-tax deductions"),
          # Saved rows are read by position, so new columns go at the end only.
          ("in_dependents", "IN dependents"), ("in_adopted", "IN adopted"), ("inactive", "Inactive (yes)"),
          ("retirement", "Retirement per pay"), ("employer_match", "Employer match"),
          ("bank_routing", "Bank routing no."), ("bank_account", "Bank account no."), ("bank_type", "checking / savings"),
          ("retirement_plan", "Plan: 401k / 403b / simple"), ("hsa", "HSA per pay"),
          ("roth", "Roth deferral per pay"), ("employer_hsa", "Employer HSA per pay"),
          ("hsa_coverage", "HSA coverage: self / family"), ("hsa_55_or_older", "55 or older (yes)"),
          ("prior_hsa", "HSA paid so far this year"), ("hsa_months", "Months with HSA coverage (empty: 12)"),
          ("hsa_outside", "HSA paid outside payroll this year"),
          ("in_first_time", "IN first-time dependents"), ("training_rate", "Second employer rate % (MS, CA, RI, NJ)"),
          ("employer_size", "Headcount for paid leave"), ("program_exempt", "Exempt state program codes"),
          ("mn_small_rate", "MN small-employer rate (yes)"),
          ("catch_up", "Retirement catch-up: 50 or 60"), ("prior_deferrals", "Retirement deferred before Aera"),
          ("suta_status", "Unemployment exempt / reimbursing: reason"),
          ("bonus", "Bonus taxed at flat 22% federal"),
          ("period_start", "Pay period first day"), ("period_end", "Pay period last day"),
          ("use_2026_state_rules", "Use 2026 state rules (yes)"),
          ("local_name", "Local tax: city or district"), ("local_rate", "Local tax rate %"),
          ("local_exemption", "Local exempt amount each pay"),
          ("tips_paid", "Tips paid with this check"), ("tips_kept", "Cash tips the employee kept"),
          ("tip_code", "Tipped occupation code"),
          ("state_split", "Split pay: GA 30; NY 20 exemptions=1"))


def employer_rates(rows):
    """Checked (state, "unemployment" or "training", rate, first day, last day) records. Two records for the same
    state and tax may not cover the same day."""
    out = []
    for row in rows:
        state, tax, rate, start, end = (list(row) + [""] * 5)[:5]
        state, tax = state.strip().upper(), tax.strip().lower() or "unemployment"
        if len(state) != 2 or tax not in ("unemployment", "training"):
            raise ValueError("Give a two-letter state, and unemployment or training.")
        try:
            number = Decimal(rate.strip())
            first = date.fromisoformat(start.strip())
            last = date.fromisoformat(end.strip()) if end.strip() else date.max
        except (ValueError, ArithmeticError):
            raise ValueError(f"{state}: give a rate, a first day as YYYY-MM-DD and, if ended, a last day.") from None
        if not number.is_finite() or not 0 <= number <= 20 or last < first:
            raise ValueError(f"{state}: the rate must be 0 to 20 percent and the last day not before the first.")
        for other_state, other_tax, _rate, other_first, other_last in out:
            if (other_state, other_tax) == (state, tax) and first <= other_last and other_first <= last:
                raise ValueError(f"{state} has two {tax} rates covering the same days; end one of them first.")
        out.append((state, tax, number, first, last))
    return out


def rate_on(workspace, state, tax, day):
    """The saved employer rate in force on a day, or None."""
    rows = (load_state(CompanyStore(workspace.path)).get("employer_rates") or {}).get("rates", [])
    return next((rate for s, t, rate, first, last in employer_rates(rows)
                 if (s, t) == (state, tax) and first <= day <= last), None)


class EmployerRatesSheet(Sheet):
    group, title = "employer_rates", "Employer unemployment rates"
    hint = ("Your assigned rates, with the dates each applies. A new pay run uses the rate in force on its pay "
            "date when the rate is left blank. Tax is unemployment or training. Leave the last day empty while "
            "the rate is current.")
    tables = (("rates", "Rate", ("State", "Tax", "Rate %", "First day", "Last day")),)
    result_headers = ("State", "Tax", "Rate %")

    def before_save(self, data):
        employer_rates(data["rates"])

    def compute(self, data):
        return [(state, tax, str(rate)) for state, tax, rate, _first, _last in employer_rates(data["rates"])]


def runs_with_openings(workspace):
    """Saved pay runs plus the opening balances, for forms and reports. Posting uses saved runs only."""
    from aera.opening_payroll import opening_runs
    from aera.payroll_run_store import load_pay_runs
    store = CompanyStore(workspace.path)
    rows = (load_state(store).get("opening_payroll") or {}).get("balances", [])
    return tuple(opening_runs(rows)) + tuple(load_pay_runs(store))


class OpeningPayrollSheet(Sheet):
    group, title = "opening_payroll", "Payroll before Aera"
    hint = ("Wages paid and taxes withheld this year before your first pay run here, as totals for each employee "
            "paid through a date, usually each quarter's end. Year-end forms and returns include them. They are "
            "not posted to the books and their deposits are not scheduled again.")
    tables = (("balances", "Total", opening_payroll.COLUMNS),)
    result_headers = ("Paid through", "Employees", "Gross pay")

    def before_save(self, data):
        opening_payroll.opening_runs(data["balances"])

    def compute(self, data):
        return [(run.pay_date.isoformat(), str(len(run.results)), f"{sum(r.gross for r in run.results):.2f}")
                for run in opening_payroll.opening_runs(data["balances"])]


class PayoffSheet(Sheet):
    group, title = "payoff_quotes", "Loan payoff quote"
    hint = ("An estimate to check against the lender's payoff letter. Payments made is how many scheduled "
            "payments are paid. Day basis is 360 or 365, from the loan documents. Fees are any the lender adds.")
    tables = (("quotes", "Quote", ("Loan ID", "Payments made", "Payoff date", "Day basis", "Fees")),)
    result_headers = ("Loan", "Principal", "Interest", "Total to pay off", "Per day after", "Interest from")

    def compute(self, data):
        from aera import loans
        saved = {x.loan_id: x for x in loans.list_loans(CompanyStore(self.workspace.path))}
        out = []
        for row in data["quotes"]:
            identity, made, on, basis, fees = (str(v).strip() for v in (list(row) + [""] * 5)[:5])
            if identity not in saved:
                raise ValueError(f"There is no loan with the ID {identity!r}.")
            principal, interest, total, per_diem, since = loans.payoff_quote(
                saved[identity], _whole(made or "0", identity), _day(on),
                day_basis=_whole(basis, identity) if basis else 0,
                fees=_money(fees, identity) if fees else Decimal("0"))
            out.append((identity, f"{principal:.2f}", f"{interest:.2f}", f"{total:.2f}", f"{per_diem:.2f}", since))
        return out


class DelawareDepositsSheet(Sheet):
    group, title = "delaware_withholding", "Delaware withholding schedule"
    hint = ("Enter the Delaware tax withheld from July 1, 2024 to June 30, 2025; leave the table empty if there is "
            "no record, which means monthly filing. Dates are for 2026 pay runs, with 2026 state holidays.")
    tables = (("lookback", "Lookback", ("Tax withheld July 2024 - June 2025",)),)
    result_headers = ("Period ending", "Withheld", "Due")

    def _total(self, data):
        rows = [r for r in data["lookback"] if str(r[0]).strip()]
        if len(rows) > 1:
            raise ValueError("Give one lookback total.")
        if not rows:
            return None
        try:
            total = Decimal(amounts.plain(rows[0][0]))
        except ArithmeticError:
            raise ValueError("The lookback total is not an amount.") from None
        if not total.is_finite() or total < 0:
            raise ValueError("The lookback total cannot be negative.")
        return total

    def before_save(self, data):
        self._total(data)

    def compute(self, data):
        from aera.payroll_run_store import load_pay_runs
        total = self._total(data)
        rows = payroll_deposits.delaware_withholding(load_pay_runs(CompanyStore(self.workspace.path)), total)
        return [("Filing frequency", payroll_deposits.delaware_frequency(total), "")] + [
            (end.isoformat(), f"{amount:.2f}", due.isoformat()) for end, amount, due in rows]


class EmployeesSheet(Sheet):
    group, title = "employees_pay", "Employees"
    hint = ("Saved here once, then added to a new pay run with 'Add saved employees'. Filing status is single, "
            "mfj, mfs or hoh. Type yes under Inactive to keep an employee's record but leave them out of new pay "
            "runs.")
    tables = (("employees", "Employee", tuple(label for _key, label in FIELDS)),
              ("other_states", "Additional state or employer",
               ("Employee ID", "State", "Employer or entity", "Start date", "Unemployment rate %", "Exemptions / allowances")))
    result_headers = ("Employee ID", "Name or change", "State or date")

    def before_save(self, data):
        """Keep what changed for each employee, and when. Bank account numbers are not copied into the history."""
        store = CompanyStore(self.workspace.path)
        old = {r[0]: r for r in (load_state(store).get(self.group) or {}).get("employees", [])}
        new = {r[0]: r for r in data["employees"]}
        today, changes = date.today().isoformat(), []
        for identity in dict.fromkeys([*old, *new]):
            if identity not in old:
                changes.append([identity, "added", today])
                continue
            if identity not in new:
                changes.append([identity, "removed", today])
                continue
            for column, (key, label) in enumerate(FIELDS):
                was, now = ((row[column] if column < len(row) else "") for row in (old[identity], new[identity]))
                if was != now:
                    detail = f"{label} changed" if key.startswith("bank_") else f"{label}: {was or 'blank'} to {now or 'blank'}"
                    changes.append([identity, detail, today])
        if changes:
            update_group(store, "employee_history", list, lambda past: (list(past) + changes, None))

    def compute(self, data):
        seen = set()
        for row in data["employees"]:
            if not row[0] or not row[1]:
                raise ValueError("Every employee needs an ID and a name.")
            if row[0] in seen:
                raise ValueError(f"Two employees have the ID {row[0]!r}.")
            seen.add(row[0])
        home = {row[0]: row[2].strip().upper() for row in data["employees"]}
        places = set()
        for row in data.get("other_states", []):
            row = list(row) + [""] * (6 - len(row))
            identity, state = row[0], row[1].strip().upper()
            if identity not in home:
                raise ValueError(f"Add employee {identity!r} above before giving them another state.")
            if len(state) != 2 or not state.isalpha():
                raise ValueError(f"{identity}: give the state as two letters.")
            if state == home[identity] or (identity, state) in places:
                raise ValueError(f"{identity} already has {state}.")
            places.add((identity, state))
        history = load_state(CompanyStore(self.workspace.path)).get("employee_history") or []
        return [(row[0], row[1], row[2]) for row in data["employees"]] + [tuple(r) for r in reversed(history)]


def saved_pay_rows(workspace, pay_date):
    """Pay-run rows for the saved employees, with this year's wages from approved earlier runs filled in."""
    services.require(workspace, "payroll")
    store = CompanyStore(workspace.path)
    saved = (load_state(store).get("employees_pay") or {}).get("employees", [])
    year = str(pay_date)[:4]
    paid = {}
    for run in runs_with_openings(workspace):
        day = run.pay_date.isoformat()
        if run.status == "approved" and day.startswith(year) and day < str(pay_date):
            for result in run.results:
                # The recorded prior wages carry any opening balance typed on the first run.
                before = max(paid.get(result.employee_id, Decimal("0")), result.prior_medicare or Decimal("0"))
                paid[result.employee_id] = before + result.fica_wages
    keys = [key for key, _label in FIELDS]
    rows = [dict(zip(keys, row), prior_wages=str(paid.get(row[0], Decimal("0")))) for row in saved]
    extras = (load_state(store).get("employees_pay") or {}).get("other_states", [])
    for row in rows:
        row["other_states"] = [list(e) + [""] * (6 - len(e)) for e in extras if e and e[0] == row.get("employee_id")]
    return [row for row in rows if str(row.get("inactive", "")).strip().lower() not in ("yes", "y", "1", "true")]


# Answers that belong to one state's withholding form, so they do not carry over to another state.
STATE_KEYS = ("il_line1", "il_line2", "state_exemptions", "la_block", "az_percent", "al_exemption", "co_allowance",
              "mo_status", "ks_personal", "state_allow", "ca_estimated", "id_child", "state_code", "state_amount",
              "second_income", "one_earner", "county_rate", "va_age_blind", "state_extra", "suta_rate",
              "suta_wage_base", "in_dependents", "in_adopted", "state_split")


def for_state(saved, state, paid_on=""):
    """A saved employee's pay row for one of their states. Raises for a state they were not given."""
    state = str(state or "").strip().upper()
    if not state or state == str(saved.get("state", "")).strip().upper():
        return saved
    for extra in saved.get("other_states", []):
        if extra[1].strip().upper() == state:
            if extra[3] and paid_on and str(paid_on) < extra[3]:
                raise ValueError(f"{saved.get('name')}: {state} starts on {extra[3]}.")
            row = {**saved, **{key: "" for key in STATE_KEYS}, "state": state, "suta_rate": extra[4]}
            row["state_exemptions"] = row["state_allow"] = extra[5]
            return row
    raise ValueError(f"{saved.get('name') or saved.get('employee_id')} is not set up for {state}. "
                     "Add it under Employees, Additional state or employer.")


SAMPLE = {
    "loan_rates": {"loans": [["Test line", "12000.00", "0.06", "12", "12"]], "changes": [["Test line", "7", "0.09"]]},
    "accruals": {"schedules": [["Insurance", "1200.00", "2026-01", "12", "Operating expenses", "Operating bank"]]},
    "forecasts": {"history": [["Example Bakery (test)", "2026-10", "150.00"],
                              ["Example Bakery (test)", "2026-11", "250.00"]],
                  "horizon": [["Example Bakery (test)", "3"]]},
    "workpapers": {"notes": [["Bank", "manager", "Confirm statement balance", ""]]},
    "orders": {"orders": [["EST-1", "estimate", "Example Bakery (test)", "750.00", "draft"],
                          ["PO-1", "purchase order", "Placeholder Supplies (test)", "320.00", "draft"]]},
    "mileage": {"vehicles": [["VAN", "Test van"]],
                "trips": [["T1", "VAN", "2026-02-02", "40", "business", "1000", "1040"],
                          ["T2", "VAN", "2026-02-03", "10", "personal", "1040", "1050"]],
                "years": [["VAN", "2026", "1000", "1050", "0.50", "Test rate, not an official rate"]]},
    "funds": {"funds": [["OP", "Operating", "unrestricted", ""], ["RES", "Reserve", "temporarily_restricted", ""]],
              "lines": [["OP", "5000.00"], ["RES", "12000.00"]],
              "reserves": [["R1", "RES", "8000.00", "Roof replacement"]],
              "owners": [["101", "assessment", "2026-Q1", "300.00", "A1"],
                         ["101", "payment", "2026-02-01", "200.00", "P1"]]},
    "job_costs": {"costs": [["Job A", "labor", "400.00"], ["Job A", "materials", "250.00"]]},
    "group_companies": {
        "intercompany": [["North", "South", "L1", "500.00", "2026-03-31"],
                         ["South", "North", "L1", "-500.00", "2026-03-31"]],
        "balances": [["North", "Due from affiliate", "500.00"], ["North", "Equity", "-500.00"],
                     ["South", "Cash", "500.00"], ["South", "Due to affiliate", "-500.00"]],
        "eliminations": [["E1", "Due from affiliate", "-500.00", "Test approver"],
                         ["E1", "Due to affiliate", "500.00", "Test approver"]]},
    "close_checklist": {"tasks": [["2026-11", "Reconcile bank", "Test approver"],
                                  ["2026-11", "Review open bills", ""]]},
}


SAMPLE_ROWS = [["E-1", "Test Employee", "TX", "single", "26", "2000.00"] + [""] * 7 + ["2.7"] + [""] * 20]


class SalesReceiptSheet(Sheet):
    group, title = "salesreceipt", "Sales receipt"
    hint = ("For a sale paid on the spot. Fill in one sale row and the items sold, then Record sales receipt: it "
            "makes a paid invoice and posts both to the ledger. Accounts are named as in your chart. Calculate "
            "shows the total first.")
    tables = (("sale", "Sale", ("Customer", "Date", "Deposit to", "Tax rate %", "Sales tax account")),
              ("lines", "Item sold", ("Description", "Income account", "Quantity", "Unit price", "Item ID")))
    result_headers = ("Item", "Amount")

    def _one(self, data):
        rows = [r for r in data.get("sale", []) if any(str(v).strip() for v in r)]
        if len(rows) != 1:
            raise ValueError("Fill in exactly one row under Sale.")
        return rows[0]

    def compute(self, data):
        from aera import itemized_documents
        from aera.ui import sales
        if not data.get("sale") and not data.get("lines"):
            return []
        fields, _deposit = sales.receipt_fields(self.workspace, self._one(data), data["lines"])
        numbers = itemized_documents.preview(fields)
        out = [(line["description"], f'{Decimal(line["net_amount"]):.2f}') for line in numbers["lines"]]
        return out + [("Tax", f'{Decimal(numbers["tax"]):.2f}'), ("Total", f'{Decimal(numbers["total"]):.2f}')]

    def record(self, data):
        from aera.ui import sales
        number, total = sales.record_receipt(self.workspace, self._one(data), data["lines"])
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))  # no repeats
        return f"Recorded sale {number} for {total:.2f}, paid and posted."


class CancelReceiptSheet(Sheet):
    group, title = "cancelreceipt", "Cancel a sales receipt"
    hint = ("For a sales receipt that should not stand, such as a mistake or a full refund. It gives the money back "
            "from the account it went into and takes the sale out of income and sales tax. The receipt stays on "
            "file. Find its number under Invoices and bills or Search.")
    tables = (("receipt", "Receipt", ("Receipt number", "Date of the refund")),)
    result_headers = ("Item", "Amount")

    def compute(self, data):
        return []

    def cancel(self, data):
        from aera.ui import sales
        number, day = (str(v).strip() for v in (list(_only_row(data, "receipt", "Receipt")) + [""] * 2)[:2])
        number, total = sales.cancel_receipt(self.workspace, number, day)
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Cancelled sales receipt {number} and gave back {total:.2f}."


class FinanceChargeSheet(Sheet):
    group, title = "financecharge", "Late-payment finance charges"
    hint = ("Calculate lists invoices past due by more than the grace days and the charge on each. Charge then "
            "adds one finance charge invoice per late customer and posts it. Interest is simple, on the open "
            "balance, from the due date or the last charge. Check what rate your state and your invoices allow.")
    tables = (("terms", "Terms", ("As of date", "Yearly rate %", "Grace days", "Minimum per customer",
                                  "Finance charge income account")),)
    result_headers = ("Customer", "Invoice", "Days", "Open balance", "Charge")

    def _one(self, data):
        rows = [r for r in data.get("terms", []) if any(str(v).strip() for v in r)]
        if len(rows) != 1:
            raise ValueError("Fill in exactly one row of terms.")
        return rows[0]

    def compute(self, data):
        from aera.ui import sales
        if not data.get("terms"):
            return []
        names = {p["id"]: p["name"] for p in services.list_parties(self.workspace)}
        return [(names.get(party, party), invoice, str(days), f"{balance:.2f}", f"{charge:.2f}")
                for party, invoice, days, balance, charge in sales.late_charges(self.workspace, self._one(data))]

    def charge(self, data):
        from aera.ui import sales
        made = sales.apply_late_charges(self.workspace, self._one(data))
        if not made:
            return "No invoice is late enough to charge. Nothing was posted."
        return f"Charged and posted: {', '.join(made)}."


def _only_row(data, table, title):
    rows = [r for r in data.get(table, []) if any(str(v).strip() for v in r)]
    if len(rows) != 1:
        raise ValueError(f"Fill in exactly one row under {title}.")
    return rows[0]


class CopyDocumentSheet(Sheet):
    group, title = "copydoc", "Copy an invoice or bill"
    hint = ("Makes a new invoice or bill with the same customer or vendor and lines, dated as you say, and posts "
            "it. Give the number of the one to copy, such as INV-0001.")
    tables = (("copy", "Copy", ("Number to copy", "New date")),)
    result_headers = ("New number",)

    def compute(self, data):
        return []

    def make(self, data):
        from aera.ui import sales
        made = sales.copy_document(self.workspace, *_only_row(data, "copy", "Copy"))
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Created and posted {made}."


class WriteOffSheet(Sheet):
    group, title = "writeoff", "Write off a bad debt"
    hint = ("Clears what a customer will never pay on one invoice and charges it to an expense account you keep "
            "for bad debts. Sales stay as they were.")
    tables = (("writeoff", "Write-off", ("Invoice number", "Date", "Bad debt expense account")),)
    result_headers = ("Invoice",)

    def compute(self, data):
        return []

    def write(self, data):
        from aera.ui import sales
        number, amount = sales.write_off(self.workspace, *_only_row(data, "writeoff", "Write-off"))
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Wrote off {amount:.2f} on {number}."


class PaySalesTaxSheet(Sheet):
    group, title = "paysalestax", "Pay sales tax"
    hint = ("Records what you paid the tax agency out of a sales tax account. Load fills in what that account owes "
            "now; change the amount to what you actually paid. File the return with the agency yourself.")
    load_label, load_ask = "Load what is owed", "Sales tax account name"
    tables = (("payment", "Payment", ("Date", "Sales tax account", "Paid from account", "Amount")),)
    result_headers = ("Sales tax account", "Owed now")

    def compute(self, data):
        out = []
        for row in data.get("payment", []):
            name = str((list(row) + [""] * 4)[1]).strip()
            if name:
                out.append((name, f"{book_links.balance(self.workspace, name):.2f}"))
        return out

    def from_books(self, data, answer=""):
        from datetime import date
        owed = book_links.balance(self.workspace, answer)
        if owed <= 0:
            raise ValueError(f"{answer} owes nothing now.")
        return {"payment": [[date.today().isoformat(), str(answer).strip(), "", f"{owed:.2f}"]]}

    def pay(self, data):
        from aera.ui import entry_service, sales
        sales._can_post(self.workspace)
        day, tax_name, bank_name, amount = (str(v).strip() for v in
                                            (list(_only_row(data, "payment", "Payment")) + [""] * 4)[:4])
        tax = sales._account(self.workspace, tax_name, ("LIABILITY",), "Sales tax account")
        bank = sales._account(self.workspace, bank_name, ("BANK", "CASH", "CREDIT"), "Paid from")
        value, owed = _money(amount, "Amount"), book_links.balance(self.workspace, tax_name)
        if not 0 < value <= owed:
            raise ValueError(f"Pay more than zero and no more than the {owed:.2f} that {tax_name} owes.")
        entry_service.post_command(self.workspace, entry_service.new_split_command(
            self.workspace, day, f"Sales tax payment: {tax_name}", [(tax, value, ""), (bank, -value, "")]))
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Recorded a sales tax payment of {value:.2f}."


class DepositsSheet(Sheet):
    group, title = "deposits", "Make deposits"
    hint = ("For money you hold before taking it to the bank. Receive it into an account such as Undeposited funds, "
            "then Load it here, remove what is not in this deposit, fill in the date and bank account, and Make "
            "the deposit. It posts one entry, matching one line on your bank statement.")
    load_label, load_ask = "Load money waiting", "Holding account name (for example Undeposited funds)"
    tables = (("deposit", "Deposit", ("Date", "Holding account", "Bank account")),
              ("items", "Money in this deposit", ("Entry ID", "Received", "Description", "Amount")))
    result_headers = ("Items", "Deposit total")

    def _waiting(self, holding):
        """{entry id: (date, description, amount)} received into the holding account and not yet deposited."""
        from uuid import UUID, uuid5
        from aera.ui import entry_service
        account = book_links.account_id(self.workspace, holding)
        postings = entry_service.saved_postings(self.workspace)
        ids = {p["command_id"] for p in postings}
        reversal = lambda i: str(uuid5(UUID(i), "reversal"))
        made = load_state(CompanyStore(self.workspace.path)).get("made_deposits") or {}
        given_back = self._refunded(account, postings, reversal)
        out = {}
        for posting in postings:
            key = posting["command_id"]
            used = made.get(key)
            if reversal(key) in ids or (used and reversal(used) not in ids):
                continue
            amount = sum((Decimal(v) for a, v in posting["splits"] if a == account), Decimal("0"))
            amount -= given_back.get(key, Decimal("0"))
            if amount > 0 and not str(posting.get("description", "")).startswith("Reversal of "):
                out[key] = (posting["posted_on"], posting.get("description", ""), amount)
        return out

    def _refunded(self, account, postings, reversal):
        """{payment's entry id: what was refunded of it out of the holding account}."""
        from aera import arap_posting
        store = CompanyStore(self.workspace.path)
        book = load_state(store).get("receivables")
        links = arap_posting.read_links(store)
        by_id = {p["command_id"]: p for p in postings}
        out = {}
        for doc in (book.to_dict()["documents"] if book else []):
            for refund_id, payment_id, _amount in doc["refunds"]:
                paid, back = links.get(f"{doc['id']}/{payment_id}"), links.get(f"{doc['id']}/{refund_id}")
                if not paid or not back or back.command_id not in by_id or reversal(back.command_id) in by_id:
                    continue
                gone = -sum((Decimal(v) for a, v in by_id[back.command_id]["splits"] if a == account), Decimal("0"))
                if gone > 0:
                    out[paid.command_id] = out.get(paid.command_id, Decimal("0")) + gone
        return out

    def compute(self, data):
        items = [r for r in data.get("items", []) if str(r[0]).strip()]
        total = sum((_money((list(r) + [""] * 4)[3], "Amount") for r in items), Decimal("0"))
        return [(str(len(items)), f"{total:.2f}")] if items else []

    def from_books(self, data, answer=""):
        from datetime import date
        waiting = self._waiting(answer)
        if not waiting:
            raise ValueError(f"Nothing is waiting in {answer}.")
        return {"deposit": [[date.today().isoformat(), str(answer).strip(), ""]],
                "items": [[key, day, text, f"{amount:.2f}"] for key, (day, text, amount)
                          in sorted(waiting.items(), key=lambda kv: kv[1][0])]}

    def make(self, data):
        from aera.ui import entry_service, sales
        sales._can_post(self.workspace)
        day, holding_name, bank_name = (str(v).strip() for v in
                                        (list(_only_row(data, "deposit", "Deposit")) + [""] * 3)[:3])
        holding = book_links.account_id(self.workspace, holding_name)
        bank = sales._account(self.workspace, bank_name, ("BANK", "CASH"), "Bank account")
        if bank == holding:
            raise ValueError("The bank account must differ from the holding account.")
        waiting = self._waiting(holding_name)
        chosen = [str(r[0]).strip() for r in data.get("items", []) if str(r[0]).strip()]
        if not chosen or len(chosen) != len(set(chosen)) or any(key not in waiting for key in chosen):
            raise ValueError("Load the money waiting again: an item is missing, listed twice or already deposited.")
        total = sum((waiting[key][2] for key in chosen), Decimal("0"))
        command = entry_service.new_split_command(self.workspace, day, f"Deposit of {len(chosen)} item(s)",
                                                  [(bank, total, ""), (holding, -total, "")])
        entry_service.post_command(self.workspace, command)
        store = CompanyStore(self.workspace.path)
        update_group(store, "made_deposits", dict,
                     lambda current: ({**current, **{key: command.command_id for key in chosen}}, None))
        update_group(store, self.group, dict, lambda _c: ({}, None))
        return f"Deposited {total:.2f} from {len(chosen)} item(s)."


class _AssetPosting(Sheet):
    """What book depreciation and disposals this app has posted. A voided entry no longer counts."""

    def _records(self):
        from uuid import UUID, uuid5
        from aera.ui import entry_service
        saved = load_state(CompanyStore(self.workspace.path)).get("book_depreciation") or {}
        ids = {p["command_id"] for p in entry_service.saved_postings(self.workspace)}

        def standing(key):
            return key in ids and str(uuid5(UUID(key), "reversal")) not in ids
        posted = {asset: {k: v for k, v in entries.items() if standing(k)}
                  for asset, entries in (saved.get("posted") or {}).items()}
        disposed = {asset: key for asset, key in (saved.get("disposed") or {}).items() if standing(key)}
        return posted, disposed

    def _taken(self, asset_id):
        return sum((Decimal(v) for v in self._records()[0].get(asset_id, {}).values()), Decimal("0"))

    def _asset(self, asset_id):
        found = next((a for a in services.list_assets(self.workspace) if a.asset_id == asset_id), None)
        if found is None:
            raise ValueError(f"There is no asset {asset_id!r} under Assets and loans.")
        return found


class BookDepreciationSheet(_AssetPosting):
    group, title = "bookdepreciation", "Post depreciation"
    hint = ("Straight-line book depreciation on each asset's business basis, posted to the ledger. Load the assets, "
            "give each a useful life in whole years (and salvage value, if any), then Post. Each asset is brought up "
            "to where its schedule stands at the end of the year, so posting a year twice adds nothing. The first "
            "year counts as a full year. Tax depreciation is separate.")
    load_label = "Load assets"
    tables = (("entry", "Depreciation entry", ("Year", "Date", "Depreciation expense account",
                                              "Accumulated depreciation account")),
              ("assets", "Asset", ("Asset ID", "Useful life (years)", "Salvage value")))
    result_headers = ("Asset", "To post")

    def from_books(self, data, answer=""):
        from datetime import date
        disposed = self._records()[1]
        known = {str(r[0]).strip(): (list(r) + ["", ""])[:3] for r in data.get("assets", []) if str(r[0]).strip()}
        rows = [known.get(a.asset_id, [a.asset_id, "", ""]) for a in services.list_assets(self.workspace)
                if a.depreciable and a.business_basis > 0 and a.asset_id not in disposed]
        if not rows:
            raise ValueError("No depreciable assets are saved under Assets and loans.")
        entry = data.get("entry") or [[str(date.today().year), f"{date.today().year}-12-31", "", ""]]
        return {"entry": entry, "assets": rows}

    def _amounts(self, data):
        from aera.depreciation import straight_line_schedule
        year_text = str((list(_only_row(data, "entry", "Depreciation entry")) + [""])[0]).strip()
        if not (year_text.isdigit() and len(year_text) == 4):
            raise ValueError("Give the year as four digits.")
        disposed, out = self._records()[1], []
        for row in data.get("assets", []):
            asset_id, life, salvage = (str(v).strip() for v in (list(row) + ["", ""])[:3])
            if not asset_id or not life:
                continue
            if not life.isdigit() or not 0 < int(life) <= 100:
                raise ValueError(f"{asset_id}: the useful life must be a whole number of years.")
            asset = self._asset(asset_id)
            number = int(year_text) - int(asset.placed_in_service[:4]) + 1
            if asset_id in disposed or number < 1 or not asset.depreciable:
                continue
            basis = asset.business_basis.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            schedule = straight_line_schedule(basis, _money(salvage or "0", asset_id), int(life))
            due = schedule[min(number, int(life)) - 1].accumulated - self._taken(asset_id)
            if due > 0:
                out.append((asset_id, due))
        return out

    def compute(self, data):
        if not data.get("entry") or not data.get("assets"):
            return []
        return [(asset, f"{amount:.2f}") for asset, amount in self._amounts(data)]

    def post(self, data):
        from aera.ui import entry_service, sales
        sales._can_post(self.workspace)
        _year, day, expense_name, accumulated_name = (
            str(v).strip() for v in (list(_only_row(data, "entry", "Depreciation entry")) + [""] * 4)[:4])
        expense = sales._account(self.workspace, expense_name, ("EXPENSE",), "Depreciation expense account")
        accumulated = sales._account(self.workspace, accumulated_name, ("ASSET",), "Accumulated depreciation account")
        amounts = self._amounts(data)
        if not amounts:
            raise ValueError("Nothing is left to post for that year.")
        total = sum((amount for _asset, amount in amounts), Decimal("0"))
        command = entry_service.new_split_command(
            self.workspace, day, "Depreciation: " + ", ".join(asset for asset, _a in amounts)[:200],
            [(expense, total, ""), (accumulated, -total, "")])
        entry_service.post_command(self.workspace, command)

        def mutate(current):
            posted = {k: dict(v) for k, v in (current.get("posted") or {}).items()}
            for asset, amount in amounts:
                posted.setdefault(asset, {})[command.command_id] = f"{amount:.2f}"
            return {**current, "posted": posted}, None
        update_group(CompanyStore(self.workspace.path), "book_depreciation", dict, mutate)
        return f"Posted {total:.2f} of depreciation for {len(amounts)} asset(s)."


class AssetDisposalSheet(_AssetPosting):
    group, title = "assetdisposal", "Sell or scrap an asset"
    hint = ("Takes an asset off the books: its cost, its depreciation and what you got for it, with the gain or "
            "loss. Leave Depreciation to date empty to use what Post depreciation has posted. Proceeds are 0 for "
            "an asset you scrapped. Check the tax effect with your accountant.")
    tables = (("disposal", "Disposal", ("Asset ID", "Date", "Proceeds", "Received into", "Asset account",
                                        "Accumulated depreciation account", "Gain or loss account",
                                        "Depreciation to date")),)
    result_headers = ("Line", "Amount")

    def _work(self, data):
        from aera.depreciation import dispose_asset
        row = [str(v).strip() for v in (list(_only_row(data, "disposal", "Disposal")) + [""] * 8)[:8]]
        asset = self._asset(row[0])
        taken = _money(row[7], row[0]) if row[7] else self._taken(asset.asset_id)
        proceeds = _money(row[2] or "0", row[0])
        return row, asset, taken, proceeds, dispose_asset(asset.cost_basis, taken, proceeds, row[1])

    def compute(self, data):
        if not data.get("disposal"):
            return []
        _row, asset, taken, proceeds, result = self._work(data)
        return [("Cost", f"{asset.cost_basis:.2f}"), ("Depreciation to date", f"{taken:.2f}"),
                ("Book value", f"{result.net_book_value:.2f}"), ("Proceeds", f"{proceeds:.2f}"),
                ("Gain" if result.gain_loss >= 0 else "Loss", f"{abs(result.gain_loss):.2f}")]

    def dispose(self, data):
        from aera.ui import entry_service, sales
        sales._can_post(self.workspace)
        row, asset, taken, proceeds, result = self._work(data)
        if asset.asset_id in self._records()[1]:
            raise ValueError(f"{asset.asset_id} was already disposed of.")
        lines = [(sales._account(self.workspace, row[4], ("ASSET",), "Asset account"), -asset.cost_basis, "")]
        if taken:
            lines.append((sales._account(self.workspace, row[5], ("ASSET",), "Accumulated depreciation account"),
                          taken, ""))
        if proceeds:
            lines.append((sales._account(self.workspace, row[3], ("BANK", "CASH", "ASSET"), "Received into"),
                          proceeds, ""))
        if result.gain_loss:
            lines.append((sales._account(self.workspace, row[6], ("INCOME", "EXPENSE"), "Gain or loss account"),
                          -result.gain_loss, ""))
        command = entry_service.new_split_command(self.workspace, row[1], f"Disposal of {asset.asset_id}", lines)
        entry_service.post_command(self.workspace, command)
        update_group(CompanyStore(self.workspace.path), "book_depreciation", dict, lambda current: (
            {**current, "disposed": {**(current.get("disposed") or {}), asset.asset_id: command.command_id},
             "disposal_facts": {**(current.get("disposal_facts") or {}), command.command_id: {
                 "proceeds": f"{proceeds:.2f}", "book_depreciation": f"{taken:.2f}",
                 "book_gain_or_loss": f"{result.gain_loss:.2f}"}}}, None))
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Removed {asset.asset_id} from the books."


class MemorizedSheet(Sheet):
    group, title = "memorized", "Memorized transactions"
    hint = ("Things you enter on a schedule. What to repeat is an invoice number, a bill number, or the "
            "description of a journal entry. Every is week, month, quarter or year. Enter what is due creates "
            "and posts each one up to today and moves its next date on.")
    tables = (("memorized", "Memorized", ("Name", "What to repeat", "Every", "Next date", "Day of month")),)
    result_headers = ("Name", "Next date", "Due now")

    def compute(self, data):
        from datetime import date
        from aera.ui import sales
        out = []
        for row in data.get("memorized", []):
            name, what, every, due = (str(v).strip() for v in (list(row) + [""] * 4)[:4])
            if not what or every.lower() not in sales.EVERY:
                raise ValueError(f"{name or what}: say what to repeat, and week, month, quarter or year.")
            out.append((name, due, "yes" if date.fromisoformat(due) <= date.today() else "no"))
        return out

    def enter_due(self, data, today=None):
        from datetime import date
        from aera.ui import sales
        sales._can_post(self.workspace)
        self.compute(data)
        today = today or date.today()
        rows = [(list(r) + [""] * 5)[:5] for r in data.get("memorized", [])]
        made = []
        for row in rows:
            every, due = str(row[2]).strip().lower(), date.fromisoformat(str(row[3]).strip())
            anchor = int(str(row[4]).strip() or due.day)
            for _ in range(60):  # a date typed years back cannot run away
                if due > today:
                    break
                made.append(sales.enter_again(self.workspace, row[1], due))
                due = sales.next_date(due, every, anchor)
                row[3], row[4] = due.isoformat(), str(anchor)
                update_group(CompanyStore(self.workspace.path), self.group, dict,  # saved after each, never twice
                             lambda _c: ({"memorized": rows}, None))
        data["memorized"] = rows
        return f"Entered {len(made)}: {', '.join(made)}." if made else "Nothing is due yet."


class PayBillsSheet(Sheet):
    group, title = "paybills", "Pay bills"
    hint = ("Load open bills, remove the ones you are not paying, and change an amount to pay part of a bill. "
            "Then fill in the date and the account you pay from, and Pay these bills.")
    load_label = "Load open bills"
    tables = (("payment", "Payment", ("Date", "Pay from account")),
              ("bills", "Bill to pay", ("Bill number", "Amount")))
    result_headers = ("Bill", "Amount")

    def compute(self, data):
        return [(r[0], r[1] or "all that is open") for r in data.get("bills", []) if str(r[0]).strip()]

    def from_books(self, data, answer=""):
        from aera.ui import sales
        return {"bills": [[number, f"{balance:.2f}"] for number, balance in sales.open_bills(self.workspace)]}

    def pay(self, data):
        from aera.ui import sales
        chosen = [(str(r[0]).strip(), (list(r) + [""])[1]) for r in data.get("bills", []) if str(r[0]).strip()]
        if not chosen:
            raise ValueError("List at least one bill to pay.")
        paid = sales.pay_bills(self.workspace, chosen, *_only_row(data, "payment", "Payment"))
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        total = sum(value for _n, value in paid)
        return f"Paid {len(paid)} bill(s), {total:.2f} in all."


class ReceivePaymentsSheet(Sheet):
    group, title = "receivepayments", "Receive payments"
    hint = ("One payment from a customer can cover several invoices. Load open invoices, remove the ones it does "
            "not cover, change an amount for a part payment, fill in the date and the account you deposit to, and "
            "Record these payments.")
    load_label = "Load open invoices"
    tables = (("payment", "Payment", ("Date", "Deposit to account")),
              ("invoices", "Invoice paid", ("Invoice number", "Amount")))
    result_headers = ("Invoice", "Amount")

    def compute(self, data):
        return [(r[0], r[1] or "all that is open") for r in data.get("invoices", []) if str(r[0]).strip()]

    def from_books(self, data, answer=""):
        from aera.ui import sales
        return {"invoices": [[n, f"{b:.2f}"] for n, b in sales.open_invoices_for_payment(self.workspace)]}

    def receive(self, data):
        from aera.ui import sales
        chosen = [(str(r[0]).strip(), (list(r) + [""])[1]) for r in data.get("invoices", []) if str(r[0]).strip()]
        if not chosen:
            raise ValueError("List at least one invoice.")
        paid = sales.pay_bills(self.workspace, chosen, *_only_row(data, "payment", "Payment"), kind="AR")
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        total = sum(value for _n, value in paid)
        return f"Received {total:.2f} on {len(paid)} invoice(s)."


class SearchSheet(Sheet):
    group, title = "search", "Find"
    hint = "Type a name, number, amount or word to find customers, vendors, invoices, bills and ledger entries."
    tables = (("find", "Find", ("Find",)),)
    result_headers = ("Type", "Date", "Description", "Amount")

    def compute(self, data):
        from aera.ui import sales
        return sales.search(self.workspace, _only_row(data, "find", "Find")[0])


class BusinessInfoSheet(Sheet):
    group, title = "businessinfo", "Company information"
    permission = "accounts"
    hint = "Your business name and contact details, printed on invoices and customer statements. One row."
    tables = (("business", "Company", ("Business name", "Address", "Phone", "Email")),)
    result_headers = ("Printed as",)

    def compute(self, data):
        row = _only_row(data, "business", "Company")
        return [(", ".join(str(v).strip() for v in row if str(v).strip()),)]


class OpeningBalancesSheet(Sheet):
    group, title = "openingbalances", "Opening balances"
    permission = "accounts"
    hint = ("For a new company: what each bank, asset, credit card and loan account stood at on your start date. "
            "Type owed amounts as positive numbers. Enter opening balances posts one entry against your equity "
            "account. Enter unpaid invoices and bills separately, so they can be paid later.")
    tables = (("start", "Start", ("Date", "Equity account")), ("balances", "Balance", ("Account", "Balance")))
    result_headers = ("Account", "Balance")

    def compute(self, data):
        return [tuple(r[:2]) for r in data.get("balances", []) if str(r[0]).strip()]

    def enter(self, data):
        from aera.ui import sales
        sales.services.require(self.workspace, "accounts")
        rows = [(r[0], (list(r) + [""])[1]) for r in data.get("balances", []) if str(r[0]).strip()]
        count = sales.opening_balances(self.workspace, *_only_row(data, "start", "Start"), rows)
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Posted opening balances ({count} lines)."


class ProductsSheet(Sheet):
    group, title = "products", "Products and services"
    hint = ("What you sell, with its usual price and income account. On a sales receipt, type the name as the "
            "description and leave price and account empty to use these. Stock items are kept under Inventory.")
    tables = (("products", "Product or service", ("Name", "Price", "Income account")),)
    result_headers = ("Name", "Price")

    def compute(self, data):
        out, seen = [], set()
        for row in data.get("products", []):
            name, price = (str(v).strip() for v in (list(row) + [""] * 2)[:2])
            if not name:
                continue
            if name.lower() in seen:
                raise ValueError(f"{name} is listed twice.")
            seen.add(name.lower())
            out.append((name, f"{_money(price, name):.2f}"))
        return out


class PriceLevelsSheet(Sheet):
    group, title = "pricelevels", "Price levels"
    permission = "accounts"
    hint = ("A named discount or markup on the Products prices, such as Wholesale -10. Give the level to a customer "
            "under Customers and vendors.")
    tables = (("levels", "Price level", ("Level", "Percent change")),)
    result_headers = ("Level", "Change")

    def compute(self, data):
        out, seen = [], set()
        for row in data.get("levels", []):
            name, percent = (str(v).strip() for v in (list(row) + [""] * 2)[:2])
            if not name:
                continue
            if name.lower() in seen:
                raise ValueError(f"{name} is listed twice.")
            seen.add(name.lower())
            try:
                value = Decimal(percent.replace("%", ""))
            except ArithmeticError:
                raise ValueError(f"{name}: the percent change is not a number.") from None
            if not value.is_finite() or not -100 <= value <= 1000:
                raise ValueError(f"{name}: give a percent between -100 and 1000.")
            out.append((name, f"{value:+f}%"))
        return out


class CreditLimitsSheet(Sheet):
    group, title = "creditlimits", "Credit limits and notes"
    permission = "accounts"  # managers and administrators
    hint = ("The most a customer may owe you, and anything to remember about them. An invoice that would pass "
            "the limit is refused.")
    tables = (("limits", "Customer limit", ("Customer", "Limit", "Note")),)
    result_headers = ("Customer", "Limit", "Note")

    def compute(self, data):
        out = []
        for row in data.get("limits", []):
            name, limit, note = (str(v).strip() for v in (list(row) + [""] * 3)[:3])
            if name:
                out.append((name, f"{_money(limit, name):.2f}" if limit else "none", note))
        return out


class DiscountSheet(Sheet):
    group, title = "discount", "Early-payment discount"
    hint = ('Apply the discount the terms promise (such as "2% 10 Net 30") when an invoice or bill is paid in '
            "time. On an invoice use a discounts expense account; on a bill, a discounts income account. Then "
            "receive or pay the rest as usual.")
    tables = (("discount", "Discount", ("Invoice or bill number", "Date paid", "Discounts account")),)
    result_headers = ("Number",)

    def compute(self, data):
        return []

    def give(self, data):
        from aera.ui import sales
        number, amount = sales.take_discount(self.workspace, *_only_row(data, "discount", "Discount"))
        update_group(CompanyStore(self.workspace.path), self.group, dict, lambda _c: ({}, None))
        return f"Applied a discount of {amount:.2f} to {number}."
