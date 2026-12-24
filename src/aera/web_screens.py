"""The web versions of the desktop-only screens, described once and drawn by one script in the web page.

A screen has tables (editable ones are saved rows, the others are read only), form fields and actions.
Every calculation and posting goes through the same code as the desktop app. Roles are checked here
because a web request has no desktop sign-in."""
import base64
from datetime import date

from aera import direct_deposit
from aera.company_records import load_state, update_group
from aera.security import require_permission
from aera.storage import CompanyStore
from aera.ui import (book_links, check_service, payroll_actions, rules_service, services, tax_forms_service,
                     worksheet_logic as wl)


class Result(dict):
    """message, results {columns, rows}, file {filename, content_b64}."""


def _field(name, label, default="", options=None):
    return {"name": name, "label": label, "default": default, "options": options}


def _table(name, title, columns, rows, editable=False):
    return {"name": name, "title": title, "columns": list(columns), "editable": editable,
            "rows": [["" if v is None else str(v) for v in row] for row in rows]}


def _action(name, label, permission="view", engine=False, pick=None, tables=False):
    """pick: the table whose chosen row the action works on. tables: it sends the edited rows."""
    return {"name": name, "label": label, "permission": permission, "engine": engine, "pick": pick,
            "tables": tables}


def _file(name, data):
    return {"filename": name, "content_b64": base64.b64encode(data).decode("ascii")}


def _today():
    return date.today().isoformat()


class Screen:
    key = title = hint = ""
    view = "view"

    def fields(self, ws):
        return []

    def tables(self, ws):
        return []

    def actions(self, ws):
        return []

    def run(self, ws, action, values, tables, user):
        raise ValueError("Unknown action.")


class SheetScreen(Screen):
    def __init__(self, key, sheet, view="view", save="records", extra=()):
        self.key, self.sheet, self.view, self.save_permission, self.extra = key, sheet, view, save, extra
        self.title, self.hint = sheet.title, sheet.hint

    def tables(self, ws):
        saved = load_state(CompanyStore(ws.path)).get(self.sheet.group) or {}
        return [_table(name, spoken, headers, saved.get(name, []), True)
                for name, spoken, headers in self.sheet.tables]

    def actions(self, ws):
        load = [_action("load", self.sheet.load_label, self.view, tables=True)] if self.sheet.load_label else []
        return [_action("save", "Save", self.save_permission, tables=True),
                _action("calculate", "Calculate", self.view, tables=True), *load, *[a for a, _f, _r in self.extra]]

    def fields(self, ws):
        out, seen = [], set()
        if self.sheet.load_ask:
            out.append(_field("load", self.sheet.load_ask))
        for _action_, fields, _run in self.extra:
            for field in fields:
                if field["name"] not in seen:
                    seen.add(field["name"])
                    out.append(field)
        return out

    def _data(self, tables):
        data = {}
        for name, _spoken, headers in self.sheet.tables:
            rows = tables.get(name, [])
            if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
                raise ValueError(f"{name}: rows are expected.")
            padded = [[str(v).strip() for v in r][:len(headers)] + [""] * (len(headers) - len(r)) for r in rows]
            data[name] = [r for r in padded if any(r)]
        return data

    def run(self, ws, action, values, tables, user):
        sheet = self.sheet(ws)
        data = self._data(tables)
        if action == "save":
            sheet.compute(data)  # rows that cannot be worked out are not stored
            sheet.before_save(data)
            update_group(CompanyStore(ws.path), self.sheet.group, dict, lambda _c: (data, data))
            return Result(message="Saved in the company file.")
        if action == "calculate":
            rows = sheet.compute(data)
            return Result(results=_table("results", "Results", self.sheet.result_headers, rows),
                          message="" if rows else "Nothing to work out yet.")
        if action == "load" and self.sheet.load_label:
            loaded = sheet.from_books(data, str(values.get("load", "")))
            return Result(tables=loaded, message="Loaded from your books. Press Save to keep the rows.")
        for spec, _fields, run in self.extra:
            if spec["name"] == action:
                return run(sheet, data, values)
        raise ValueError("Unknown action.")


def _convert(sheet, data, values):
    number = str(values.get("number", "")).strip()
    row = next((r for r in data["orders"] if r[0] == number), None)
    if row is None:
        raise ValueError("Give the number of the order to convert.")
    order = sheet._order(row)
    wanted = "customer" if row[1] == "estimate" else "vendor"
    party = next((p for p in services.list_parties(sheet.workspace)
                  if p["kind"] == wanted and p["name"].lower() == row[2].lower()), None)
    if party is None:
        raise ValueError(f"There is no {wanted} called {row[2]!r}. Add them first.")
    if row[4] == "converted":
        raise ValueError("That order is already converted.")
    sheet.compute(data)
    services.create_document(sheet.workspace, "AR" if wanted == "customer" else "AP", party["id"],
                             str(order.total), _today())
    row[4] = "converted"
    update_group(CompanyStore(sheet.workspace.path), "orders", dict, lambda _c: (data, data))
    return Result(message="Converted. See Documents.")


def _reimburse(sheet, data, values):
    posted = 0
    for vehicle, year, _miles, _pct, amount in sheet.compute(data):
        book_links.post_once(sheet.workspace, f"mileage|{vehicle}|{year}", _today(), f"Mileage {vehicle} {year}",
                             str(values.get("expense", "")), str(values.get("paid_from", "")), amount)
        posted += 1
    return Result(message=f"Posted {posted} reimbursement(s).")


def _post_month(sheet, data, values):
    from aera import schedules
    month, posted, messages = str(values.get("month", "")).strip(), 0, []
    for row in data["schedules"]:
        name, amount, start, months, expense, balance = (list(row) + [""] * 6)[:6]
        try:
            release = next((r for r in schedules.prepaid_schedule(wl._money(amount, name), start,
                                                                  wl._whole(months, name))
                            if r.period == month), None)
            if release is None:
                continue
            if not expense or not balance:
                raise ValueError("name both accounts first")
            book_links.post_once(sheet.workspace, f"accrual|{name}|{month}", f"{month}-01",
                                 f"{name} release {month}", expense, balance, release.amount)
            posted += 1
        except (ValueError, PermissionError) as error:
            messages.append(f"{name}: {error}")
    return Result(message=" ".join([f"Posted {posted} release(s)."] + messages))


class Inventory(Screen):
    key, title = "inventory", "Inventory"
    hint = "Kind of movement is receipt, sale or adjustment. Nothing is posted to the ledger."

    def tables(self, ws):
        from aera.ui import inventory_service
        return inventory_service.tables(ws, _table)

    def actions(self, ws):
        return [_action("save", "Save", "records", tables=True), _action("calculate", "Calculate", tables=True)]

    def run(self, ws, action, values, tables, user):
        from aera.ui import inventory_service
        if action == "save":
            inventory_service.save(ws, tables)
            return Result(message="Saved in the company file.")
        if action == "calculate":
            return Result(results=_table("results", "Results", inventory_service.RESULT_HEADERS,
                                         inventory_service.calculate(tables)))
        return super().run(ws, action, values, tables, user)


class Rules(Screen):
    key, title = "rules", "Rules and recurring"
    hint = "Suggestions change nothing until you accept one. Import bank files on the Banking screen."

    def _accounts(self, ws):
        types, names, _cash = services.company_types(ws)
        return {names.get(a, a): a for a in types if types[a] in ("INCOME", "EXPENSE")}

    def fields(self, ws):
        return [_field("text", "When the description contains"),
                _field("account", "Suggest account", options=sorted(self._accounts(ws)))]

    def tables(self, ws):
        _types, names, _cash = services.company_types(ws)
        review = rules_service.review(ws)
        suggestions, recurring = review or ([], [])
        return [_table("suggestions", "Suggestions (line, date, description, amount, account, why)",
                       ("Line", "Date", "Description", "Amount", "Suggested account", "Why"),
                       [(p, d, t, a, names.get(acct, ""), why) for p, d, t, a, acct, why in suggestions]),
                _table("rules", "Rules", ("Contains", "Account"),
                       [(r.conditions[0].value, names.get(r.actions.get("category_account_id"), ""))
                        for r in rules_service.saved_rules(ws)]),
                _table("recurring", "Recurring", ("Item", "How often", "Typical amount", "Next expected"),
                       recurring)]

    def actions(self, ws):
        return [_action("add", "Add rule", "records"),
                _action("accept", "Accept selected suggestion", "records", pick="suggestions")]

    def run(self, ws, action, values, tables, user):
        if action == "add":
            rules_service.add_rule(ws, values.get("text", ""), self._accounts(ws).get(values.get("account")))
            return Result(message="Rule added.")
        if action == "accept":
            review = rules_service.review(ws)
            row = next((s for s in (review[0] if review else []) if s[0] == values.get("row")), None)
            if row is None or not row[4]:
                raise ValueError("That line has no suggestion.")
            services.bank_categorise(ws, row[0], row[4])
            return Result(message="Categorised. Post it from the Banking screen.")
        return super().run(ws, action, values, tables, user)


class Checks(Screen):
    key, title = "checks", "Checks"
    hint = ("Printing records the check but posts nothing: enter the payment in the register. Alignment with your "
            "check stock is not guaranteed; test on plain paper.")

    def fields(self, ws):
        return [_field("payee", "Payee"), _field("amount", "Amount"), _field("date", "Date", _today()),
                _field("memo", "Memo"), _field("account", "Expense account", "Operating expenses"),
                _field("first_number", "First check number", "1001"), _field("offset_x", "Move right (mm)", "0"),
                _field("offset_y", "Move down (mm)", "0"), _field("reason", "Reason for voiding")]

    def tables(self, ws):
        return [_table("register", "Check register", ("Number", "Date", "Payee", "Amount", "Status"),
                       check_service.rows(ws))]

    def actions(self, ws):
        return [_action("print", "Print check", "post"), _action("void", "Void selected", "delete", pick="register"),
                _action("export", "Export positive pay", "export")]

    def run(self, ws, action, values, tables, user):
        if action == "print":
            book, pdf = check_service.write(
                ws, payee=values.get("payee", ""), amount=values.get("amount", ""), day=values.get("date", ""),
                memo=values.get("memo", ""), account=values.get("account", ""),
                first_number=values.get("first_number", "1001"), offset_x=values.get("offset_x", 0),
                offset_y=values.get("offset_y", 0))
            check_service.save(ws, book)
            number = book.vouchers[-1].number
            return Result(message=f"Check {number} recorded.", file=_file(f"check-{number}.pdf", pdf))
        if action == "void":
            check_service.void(ws, values.get("row", ""), values.get("reason", ""))
            return Result(message="Voided.")
        if action == "export":
            return Result(file=_file("positive-pay.csv", check_service.positive_pay(ws).encode("utf-8")),
                          message="Check your bank's required format before sending it.")
        return super().run(ws, action, values, tables, user)


class TaxForms(Screen):
    key, title, view = "taxforms", "Tax forms", "payroll"
    hint = ("Tax year 2026, filled from approved pay runs and bill payments on the official IRS forms. Nothing is "
            "filed. W-2 Copy A, W-3, W-3c and 1096 cannot be filed from a printout. On 941-X you choose the process, tick the certifications and sign. Check every figure.")

    def _subjects(self, ws):
        return {label: list(value) for label, value in tax_forms_service.subjects(ws)}

    def fields(self, ws):
        return [_field("form", "Form", options=list(tax_forms_service.FORMS)),
                _field("quarter", "Quarter", "1", ["1", "2", "3", "4"]), _field("deposits", "Deposits made", "0"),
                _field("subject", "Details for", options=list(self._subjects(ws)))]

    def tables(self, ws):
        saved = tax_forms_service.profile(ws)
        rows = []
        for label, (group, key) in self._subjects(ws).items():
            record = saved[group] if group == "employer" else saved[group].get(key, {})
            rows += [(label, field, record.get(field, "")) for field in tax_forms_service.FIELDS[group]]
        return [_table("details", "Taxpayer details", ("Details for", "Detail", "Value"), rows, True)]

    def actions(self, ws):
        return [_action("details", "Save details", "payroll", tables=True),
                _action("preview", "Preview", "payroll"), _action("pdf", "Save PDF", "payroll")]

    def run(self, ws, action, values, tables, user):
        subjects = self._subjects(ws)
        if action == "details":
            grouped = {}
            for label, field, value in tables.get("details", []):
                grouped.setdefault(label, {})[field] = value
            for label, record in grouped.items():
                if label not in subjects:
                    raise ValueError(f"Unknown entry {label!r}.")
                tax_forms_service.save_details(ws, *subjects[label], record)
            return Result(message="Details saved in the company file.")
        chosen = subjects.get(values.get("subject")) or ["employer", ""]
        form = values.get("form", "941")
        lines, make = tax_forms_service.build(ws, form, quarter=int(values.get("quarter") or 1),
                                              subject=tuple(chosen), deposits=values.get("deposits", "0"))
        results = _table("results", "Form lines", ("Line", "Value"), lines)
        if action == "preview":
            return Result(results=results)
        return Result(results=results, file=_file(f"{form}-2026.pdf", make()),
                      message="The file contains taxpayer numbers; store it safely.")


class NewPayRun(Screen):
    key, title, view = "newpayrun", "New pay run", "payroll"
    hint = ("Your saved employees are filled in. Enter hours for hourly staff, change this pay's amounts if needed, "
            "and delete the row of anyone not paid. Preview shows the figures; Save makes a draft for someone else "
            "to approve. Add people and their tax details under Employees.")
    COLUMNS = (("employee_id", "Employee ID"), ("name", "Name"), ("salary", "Salary this pay"),
               ("hourly_rate", "Hourly rate"), ("regular_hours", "Hours"), ("overtime_hours", "Extra overtime hours"),
               ("pretax", "Pre-tax health"), ("retirement", "Retirement"), ("retirement_plan", "Plan"), ("hsa", "HSA"), ("employer_match", "Employer match"),
               ("posttax", "After-tax deductions"), ("roth", "Roth deferral"), ("employer_hsa", "Employer HSA"))

    def fields(self, ws):
        return [_field("run_id", "Run ID", f"PAY-{_today()}"), _field("date", "Pay date (YYYY-MM-DD)", _today())]

    def tables(self, ws):
        rows = [[row.get(key, "") for key, _label in self.COLUMNS] for row in wl.saved_pay_rows(ws, _today())]
        return [_table("pay", "Employee", [label for _key, label in self.COLUMNS], rows, True)]

    def actions(self, ws):
        return [_action("preview", "Preview", "payroll", tables=True),
                _action("create", "Save as draft", "payroll", tables=True)]

    def run(self, ws, action, values, tables, user):
        if action not in ("preview", "create"):
            return super().run(ws, action, values, tables, user)
        paid_on = str(values.get("date", "")).strip()
        saved = {row["employee_id"]: row for row in wl.saved_pay_rows(ws, paid_on)}
        rows = []
        for typed in tables.get("pay", []):
            entered = {key: str(value).strip() for (key, _label), value in zip(self.COLUMNS, typed)}
            if not any(entered.values()):
                continue
            if entered.get("employee_id") not in saved:
                raise ValueError(f"{entered.get('employee_id') or 'A row'} is not an active saved employee. "
                                 "Add them under Employees first.")
            rows.append({**saved[entered["employee_id"]], **entered})
        ids = [row["employee_id"] for row in rows]
        if len(ids) != len(set(ids)):
            raise ValueError("An employee is listed twice.")
        run = services.create_pay_run(ws, str(values.get("run_id", "")), paid_on, user, rows, save=action == "create")
        figures = [(r.name, r.gross, r.income_tax, r.state_income_tax,
                    r.ss_employee + r.medicare_employee + r.additional_medicare,
                    r.pretax + r.hsa + r.retirement + r.roth + r.posttax, r.net_pay) for r in run.results]
        return Result(results=_table("results", "Pay", ("Name", "Gross", "Federal tax", "State tax",
                                                        "Social Security and Medicare", "Deductions", "Net pay"), figures),
                      message="Saved as a draft. Someone else approves it under Payroll." if action == "create" else "")


class PostingAccounts(Screen):
    key, title = "postingaccounts", "Accounts for invoices and bills"
    hint = ("Which accounts invoices, bills, payments, deposits and card fees post to. Leave one blank to use the "
            "account with the lowest code. Credits and refunds always reverse the accounts the original used. "
            "Entries already posted do not change.")
    view = "view"

    def fields(self, ws):
        return [_field(role, label, chosen, ["", *names])
                for role, label, chosen, names in services.document_account_choices(ws)]

    def actions(self, ws):
        return [_action("save", "Save", "accounts")]

    def run(self, ws, action, values, tables, user):
        if action != "save":
            return super().run(ws, action, values, tables, user)
        services.save_document_accounts(ws, values)
        return Result(message="Saved.")


class DirectDeposit(Screen):
    key, title, view = "directdeposit", "Direct deposit", "payroll"
    hint = ("Makes a bank file (NACHA) for an approved pay run. Employees need a routing and account number under "
            "Employees. Upload the file at your bank; nothing is sent from here and nothing is posted.")

    def fields(self, ws):
        saved = direct_deposit.read(ws)["settings"]
        return [_field(key, label, saved.get(key) or (ws.name if key == "company_name" else ""))
                for key, label in direct_deposit.SETTINGS] + [
                _field("again", "Make a run's file again", "No", ["No", "Yes"])]

    def tables(self, ws):
        from aera.payroll_run_store import load_pay_runs
        files = direct_deposit.read(ws)["files"]
        return [_table("runs", "Approved pay runs", ("Run", "Pay date", "Net pay", "File made"),
                       [(r.run_id, r.pay_date.isoformat(), f"{sum(x.net_pay for x in r.results):.2f}",
                         files.get(r.run_id, "")) for r in load_pay_runs(CompanyStore(ws.path))
                        if r.status == "approved"])]

    def actions(self, ws):
        return [_action("make", "Make bank file", "payroll", pick="runs")]

    def run(self, ws, action, values, tables, user):
        if action != "make":
            return super().run(ws, action, values, tables, user)
        run_id = values.get("row", "")
        text, left_out = direct_deposit.make_file(ws, run_id, values, again=values.get("again") == "Yes")
        return Result(message=direct_deposit.told(left_out), file=_file("direct-deposit-" + "".join(c if c.isalnum() else "-" for c in run_id) + ".ach", text.encode("ascii")))


class PayrollActions(Screen):
    key, title, view = "payrollactions", "Payroll payments and reversals", "payroll"
    hint = "Pay what payroll owes, or reverse an approved run. A posted run gets the opposite journal entry."

    def fields(self, ws):
        return [_field("role", "Pay which account", options=[r[0] for r in payroll_actions.liabilities(ws)]),
                _field("amount", "Amount"), _field("paid_from", "Paid from account", "Operating bank"),
                _field("date", "Date", _today())]

    def tables(self, ws):
        from aera.payroll_run_store import load_pay_runs
        return [_table("owed", "Owed", ("Role", "Account", "Owed"),
                       [(r, n, f"{o:.2f}") for r, n, o in payroll_actions.liabilities(ws)]),
                _table("runs", "Pay runs", ("Run", "Pay date", "Status"),
                       [(r.run_id, r.pay_date.isoformat(), r.status) for r in load_pay_runs(CompanyStore(ws.path))])]

    def actions(self, ws):
        return [_action("pay", "Pay", "post", engine=True),
                _action("reverse", "Reverse selected run", "payroll", engine=True, pick="runs")]

    def run(self, ws, action, values, tables, user):
        if action == "pay":
            payroll_actions.pay_liability(ws, values.get("role", ""), values.get("amount", ""),
                                          values.get("paid_from", ""), values.get("date", ""))
            return Result(message="Payment posted.")
        if action == "reverse":
            payroll_actions.reverse_run(ws, values.get("row", ""), values.get("date", ""), user)
            return Result(message="Run reversed.")
        return super().run(ws, action, values, tables, user)


class Credits(Screen):
    key, title = "credits", "Credit notes and refunds"
    hint = "Choose an invoice or bill, then give a credit note or a refund."

    def fields(self, ws):
        return [_field("amount", "Amount"), _field("date", "Date", _today()),
                _field("account", "Offset or bank account", "Operating bank")]

    def tables(self, ws):
        names = {p["id"]: p["name"] for p in services.list_parties(ws)}
        rows = [(d["id"], d["label"], names.get(d["party_id"], ""), d["total"], d["balance"], d["status"])
                for d in services.list_documents(ws)]
        return [_table("documents", "Invoices and bills", ("Id", "Kind", "Party", "Total", "Balance", "Status"),
                       rows)]

    def actions(self, ws):
        return [_action("credit", "Credit note", "post", engine=True, pick="documents"),
                _action("refund", "Refund", "post", engine=True, pick="documents")]

    def run(self, ws, action, values, tables, user):
        run = {"credit": services.credit_document, "refund": services.refund_document}.get(action)
        if run is None:
            return super().run(ws, action, values, tables, user)
        _types, names, _cash = services.company_types(ws)
        account = next((i for i, n in names.items() if n.lower() == str(values.get("account", "")).lower()), None)
        if account is None:
            raise ValueError("There is no account with that name.")
        run(ws, values.get("row", ""), values.get("amount", ""), values.get("date", ""), account)
        return Result(message="Recorded.")


def _extra(name, label, permission, run, fields=(), engine=False):
    return (_action(name, label, permission, engine, tables=True), list(fields), run)


SCREENS = {screen.key: screen for screen in (
    SheetScreen("orders", wl.OrdersSheet, extra=[_extra(
        "convert", "Convert to invoice or bill", "records", _convert, [_field("number", "Order number to convert")])]),
    SheetScreen("mileage", wl.MileageSheet, extra=[_extra(
        "reimburse", "Post reimbursement", "post", _reimburse,
        [_field("expense", "Expense account"), _field("paid_from", "Paid from account")], True)]),
    SheetScreen("funds", wl.FundsSheet),
    SheetScreen("jobs", wl.JobCostsSheet),
    SheetScreen("group", wl.GroupCompaniesSheet), SheetScreen("close", wl.CloseChecklistSheet),
    SheetScreen("accruals", wl.AccrualsSheet, extra=[_extra(
        "post", "Post a month", "post", _post_month, [_field("month", "Month (YYYY-MM)", _today()[:7])], True)]),
    SheetScreen("forecasts", wl.ForecastsSheet), SheetScreen("workpapers", wl.WorkpapersSheet),
    SheetScreen("loanrates", wl.LoanRatesSheet),
    SheetScreen("employees", wl.EmployeesSheet, view="payroll", save="payroll"),
    Inventory(), Rules(), Checks(), TaxForms(), NewPayRun(), DirectDeposit(), PostingAccounts(), PayrollActions(), Credits())}


def listing(role):
    out = []
    for screen in SCREENS.values():
        try:
            require_permission(role, screen.view)
        except PermissionError:
            continue
        out.append({"key": screen.key, "title": screen.title})
    return out


def describe(ws, key, role):
    screen = SCREENS.get(key)
    if screen is None:
        raise KeyError(key)
    require_permission(role, screen.view)
    return {"key": key, "title": screen.title, "hint": screen.hint, "fields": screen.fields(ws),
            "tables": screen.tables(ws), "actions": screen.actions(ws)}


def act(ws, key, action, values, tables, role, user, engine_guard):
    screen = SCREENS.get(key)
    if screen is None:
        raise KeyError(key)
    require_permission(role, screen.view)
    spec = next((a for a in screen.actions(ws) if a["name"] == action), None)
    if spec is None:
        raise ValueError("Unknown action.")
    require_permission(role, spec["permission"])
    if spec["engine"]:
        engine_guard(ws)
    return screen.run(ws, action, values or {}, tables or {}, user)
