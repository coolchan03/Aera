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
        return [_table("suggestions", "Suggestions (line, date, description, amount, account, why, how sure)",
                       ("Line", "Date", "Description", "Amount", "Suggested account", "Why", "How sure"),
                       [(p, d, t, a, names.get(acct, ""), why, sure) for p, d, t, a, acct, why, sure in suggestions]),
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


class CheckLayout(Screen):
    key, title, view = "checklayout", "Check layout", "view"
    hint = ("Where each item prints, in millimetres from the top-left corner of a letter page. Print a sample on "
            "plain paper and hold it against your check stock before printing real checks. A sample records nothing.")

    def fields(self, ws):
        current = check_service.layout_values(check_service.check_layout(ws))
        out = []
        for key, label in check_service.LAYOUT_FIELDS:
            out += [_field(f"{key}_x", f"{label}: across (mm)", current[f"{key}_x"]),
                    _field(f"{key}_y", f"{label}: down (mm)", current[f"{key}_y"])]
        return out + [_field("font_size", "Font size (8 to 14)", current["font_size"])]

    def actions(self, ws):
        return [_action("save", "Save layout", "records"), _action("sample", "Print a sample page"),
                _action("reset", "Back to the standard layout", "records")]

    def run(self, ws, action, values, tables, user):
        if action == "save":
            check_service.save_layout(ws, check_service.clean_layout(values))
            return Result(message="Saved. Checks print with this layout from now on.")
        if action == "sample":
            return Result(message="Sample page ready; nothing was recorded.",
                          file=_file("check-sample.pdf", check_service.sample_pdf(check_service.clean_layout(values))))
        if action == "reset":
            check_service.save_layout(ws, dict(check_service.DEFAULT_LAYOUT))
            return Result(message="Back to the standard layout.")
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


# --- loans, leases, assets, bank imports, entry tags and group sign-ins ----------------------------------------

def _account_names(ws, kinds):
    from aera.ui import entry_service
    return [name for _i, name, kind in entry_service.accounts(ws) if kind in kinds]


def _account_id(ws, name, label):
    from aera.ui import entry_service
    if not name:
        return ""
    found = [i for i, n, _k in entry_service.accounts(ws) if n == name]
    if len(found) != 1:
        raise ValueError(f"Choose the {label} from the list.")
    return found[0]


class LoanTools(Screen):
    key, title, view = "loantools", "Loan statements and automatic splits", "view"
    hint = ("Check a payment against the lender's statement, or approve splitting bank payments of one exact amount "
            "on a loan automatically. Rate changes and interest by days are set on the loan itself.")

    def fields(self, ws):
        loans = [l.loan_id for l in services.list_loans(ws)]
        return [_field("loan", "Loan", loans[0] if loans else "", loans),
                _field("interest", "Statement interest"), _field("principal", "Statement principal"),
                _field("ending_balance", "Statement balance after it (optional)"),
                _field("statement_date", "Statement date (YYYY-MM-DD)", _today()), _field("source", "Statement"),
                _field("amount", "Bank amount each time (for a split)"), _field("fees", "Fees in it", "0"),
                _field("escrow", "Escrow in it", "0"), _field("approved_by", "Approved by")]

    def tables(self, ws):
        rows = []
        for loan in services.list_loans(ws):
            rows += [(f"{loan.loan_id}:{r['number']}", r["due"], f"{r['payment']:.2f}", f"{r['interest']:.2f}",
                      f"{r['principal']:.2f}", f"{r['balance']:.2f}", "Yes" if r["posted"] else "")
                     for r in services.loan_schedule(ws, loan.loan_id)]
        return [_table("payments", "Loan payments", ("Payment", "Due", "Payment", "Interest", "Principal",
                                                     "Balance", "In the books"), rows)]

    def actions(self, ws):
        return [_action("statement", "Check selected payment against the statement", "records", pick="payments"),
                _action("split", "Approve automatic split", "records")]

    def run(self, ws, action, values, tables, user):
        if action == "statement":
            loan_id, _, number = str(values.get("row", "")).rpartition(":")
            result = services.reconcile_loan_statement(
                ws, loan_id, int(number or 0), interest=values.get("interest", ""),
                principal=values.get("principal", ""), ending_balance=values.get("ending_balance") or None,
                statement_date=values.get("statement_date", ""), source=values.get("source", ""))
            return Result(message="The statement matches the schedule." if result["matched"] else
                          "The statement differs (statement less schedule): "
                          + ", ".join(f"{k} {v}" for k, v in result["differences"].items()) + ".")
        if action == "split":
            services.approve_loan_split_rule(ws, values.get("loan", ""), amount=values.get("amount", ""),
                                             fees=values.get("fees") or "0", escrow=values.get("escrow") or "0",
                                             approved_by=values.get("approved_by", ""), source=values.get("source", ""))
            return Result(message=f"Bank payments of exactly {values.get('amount')} on this loan will be split "
                                  "automatically.")
        return super().run(ws, action, values, tables, user)


LEASE_ACCOUNT_FIELDS = (("right_of_use", "Right-of-use asset account", ("ASSET",)),
                        ("liability", "Lease liability account", ("LIABILITY",)),
                        ("cash", "Paid from", ("BANK", "CASH", "CREDIT")),
                        ("expense", "Lease expense account", ("EXPENSE",)),
                        ("gain", "Gain account", ("INCOME",)), ("loss", "Loss account", ("EXPENSE",)))


class Leases(Screen):
    key, title, view = "leases", "Leases", "view"
    hint = ("An operating lease (with a discount rate) or a short-term lease (no rate). Select a month to record its "
            "payment or post its entries; each entry posts once. Tie out compares the schedule with the ledger.")

    def fields(self, ws):
        leases = [l.lease_id for l in services.list_leases(ws)]
        return [_field("lease", "Lease", leases[0] if leases else "", leases),
                *[_field(key, label, "", ["", *_account_names(ws, kinds)]) for key, label, kinds in LEASE_ACCOUNT_FIELDS],
                _field("paid_on", "Date paid (YYYY-MM-DD)"), _field("source", "Bank record or lease document"),
                _field("new_id", "New lease ID"), _field("commencement", "New lease starts (YYYY-MM-DD)"),
                _field("months", "Months", "12"), _field("payment", "Monthly payment"),
                _field("rate", "Annual discount rate % (empty for short-term)"),
                _field("timing", "Paid", "arrears", ["arrears", "advance"]), _field("approved_by", "Treatment approved by")]

    def tables(self, ws):
        rows = []
        for lease in services.list_leases(ws):
            rows += [(f"{lease.lease_id}:{r['period']}", r["due_date"].isoformat(), r["payment"], r["interest"],
                      r["lease_cost"], r["liability"], r["right_of_use"], r["paid_on"] or "",
                      ", ".join(k for k, done in (("payment", r["payment_posted"]), ("cost", r["cost_posted"])) if done))
                     for r in services.lease_schedule(ws, lease.lease_id)]
        return [_table("months", "Lease months", ("Month", "Due", "Payment", "Interest", "Lease cost", "Liability",
                                                  "Right of use", "Paid", "In the books"), rows)]

    def actions(self, ws):
        return [_action("new", "Save new lease", "records"),
                _action("pay", "Record selected month's payment", "records", pick="months"),
                _action("commencement", "Post commencement", "post", True),
                _action("payment", "Post selected payment entry", "post", True, pick="months"),
                _action("cost", "Post selected month's cost", "post", True, pick="months"),
                _action("tieout", "Tie out selected month", "view", pick="months")]

    def run(self, ws, action, values, tables, user):
        from aera.lease_accounting import LeaseAccounting
        lease_id, _, month = str(values.get("row", "")).rpartition(":")
        accounts = {key: _account_id(ws, values.get(key, ""), label.lower()) for key, label, _k in LEASE_ACCOUNT_FIELDS}
        if action == "new":
            short = not str(values.get("rate", "")).strip()
            lease = LeaseAccounting(
                lease_id=str(values.get("new_id", "")).strip(),
                policy="short_term_straight_line" if short else "asc842_operating",
                commencement=date.fromisoformat(str(values.get("commencement", ""))),
                payments=(str(values.get("payment", "")),) * int(values.get("months") or 0),
                timing=values.get("timing", "arrears"), annual_rate_percent=None if short else values.get("rate"),
                source_id=values.get("source", ""), approved_by=values.get("approved_by", ""))
            services.save_new_lease(ws, lease)
            return Result(message="Saved.")
        if action == "pay":
            row = services.lease_schedule(ws, lease_id)[int(month) - 1]
            services.record_lease_payment(ws, lease_id, int(month),
                                          paid_on=values.get("paid_on") or row["due_date"].isoformat(),
                                          amount=row["payment"], source_id=values.get("source", ""))
            return Result(message=f"Month {month}'s payment is recorded.")
        if action in ("commencement", "payment", "cost"):
            lease = lease_id or values.get("lease", "")
            journal = "commencement" if action == "commencement" else f"{action}:{month}"
            services.post_lease_entry(ws, lease, journal, accounts)
            return Result(message=f"{journal} is in the books.")
        if action == "tieout":
            tie = services.lease_tie_out(ws, lease_id, int(month), liability_account=accounts["liability"],
                                         right_of_use_account=accounts["right_of_use"])
            return Result(message=("Ties out. " if tie["reconciled"] else "Does not tie out. ")
                          + f"Liability: schedule {tie['scheduled_liability']}, ledger {tie['ledger_liability']}. "
                          + f"Right of use: schedule {tie['scheduled_right_of_use']}, "
                          + f"ledger {tie['ledger_right_of_use']}.")
        return super().run(ws, action, values, tables, user)


class TaxDepreciation(Screen):
    key, title, view = "taxdepreciation", "Tax depreciation", "view"
    hint = ("Record how each asset is depreciated on each return, then show a year's report. Aera computes MACRS "
            "from IRS Publication 946; another method stays missing for you to enter by hand. Nothing is posted.")

    def fields(self, ws):
        assets = [a.asset_id for a in services.list_assets(ws) if a.depreciable]
        return [_field("asset", "Asset", assets[0] if assets else "", assets),
                _field("jurisdiction", "Return", "US-federal"), _field("method", "Method", "MACRS", ["MACRS", "other"]),
                _field("years", "Recovery period (years)", "7", ["3", "5", "7", "10", "15", "20", "27.5", "39"]),
                _field("convention", "Convention", "", ["", "half_year", "mid_quarter", "mid_month"]),
                _field("section_179", "Section 179", "0"), _field("bonus", "Special allowance %", "0"),
                _field("disposed_on", "Disposed of (YYYY-MM-DD)"), _field("source", "Source of these choices"),
                _field("year", "Report year", _today()[:4])]

    def actions(self, ws):
        return [_action("save", "Save for this asset", "records"), _action("report", "Show the report")]

    def run(self, ws, action, values, tables, user):
        from decimal import Decimal
        from aera.tax_depreciation import TaxAttribute
        if action == "save":
            years = values.get("years", "")
            services.save_tax_attribute(ws, TaxAttribute(
                values.get("asset", ""), str(values.get("jurisdiction", "")).strip(), values.get("method", ""),
                str(values.get("source", "")).strip(),
                (years if years == "27.5" else int(years)) if values.get("method") == "MACRS" else None,
                values.get("convention", ""), Decimal(values.get("section_179") or "0"),
                Decimal(values.get("bonus") or "0"), None, str(values.get("disposed_on", "")).strip()))
            return Result(message="Saved.")
        if action == "report":
            result = services.tax_depreciation_report(ws, int(values.get("year") or 0),
                                                      str(values.get("jurisdiction", "")).strip())
            return Result(results=_table("results", "Tax depreciation", ("Asset", "Amount", "Source", "Note"),
                                         [(l["asset_id"], l["amount"], l["source"], l.get("note", ""))
                                          for l in result["lines"]]),
                          message=f"Total {result['total']:,.2f}."
                                  + (f" Missing: {', '.join(result['missing'])}." if result["missing"] else ""))
        return super().run(ws, action, values, tables, user)


class AssetTools(Screen):
    key, title, view = "assettools", "Property, market values and repairs", "view"
    hint = ("Split a property purchase into land (not depreciated) and building, record an asset's market value, "
            "or check whether a repair may have to be capitalized.")

    def fields(self, ws):
        from aera.assets import PROPERTY_FIELDS, REPAIR_QUESTIONS
        assets = [a.asset_id for a in services.list_assets(ws)]
        return [*[_field(k, l, d) for k, l, d in PROPERTY_FIELDS],
                _field("asset", "Asset for a market value", assets[0] if assets else "", assets),
                _field("value", "Market value"), _field("as_of", "As of (YYYY-MM-DD)", _today()),
                _field("provider", "Market value from"), _field("reference", "Reference"),
                _field("repair_amount", "Repair amount"),
                *[_field(k, l, "No", ["No", "Yes"]) for k, l in REPAIR_QUESTIONS]]

    def tables(self, ws):
        rows = services.market_value_report(ws, _today())
        return [_table("assets", "Assets", ("Asset", "Description", "Cost basis", "Market value", "As of"),
                       [(r["asset_id"], r["description"], r["cost_basis"], r["market_value"] or "", r["as_of"] or "")
                        for r in rows])]

    def actions(self, ws):
        return [_action("property", "Save property purchase", "records"),
                _action("market", "Record market value", "records"), _action("repair", "Check repair")]

    def run(self, ws, action, values, tables, user):
        from aera.assets import PROPERTY_FIELDS, REPAIR_QUESTIONS, repair_text
        if action == "property":
            land, building = services.add_real_property(ws, **{k: str(values.get(k, "")).strip()
                                                                for k, _l, _d in PROPERTY_FIELDS})
            return Result(message=f"Building {building.cost}, land {land.cost}. The land is not depreciated.")
        if action == "market":
            services.record_market_value(ws, values.get("asset", ""), as_of=values.get("as_of", ""),
                                         value=values.get("value", ""), source=values.get("reference", ""),
                                         provider=values.get("provider", ""))
            return Result(message="Saved.")
        if action == "repair":
            return Result(message=repair_text(values.get("repair_amount") or "0",
                                              {k: values.get(k) == "Yes" for k, _l in REPAIR_QUESTIONS}))
        return super().run(ws, action, values, tables, user)


class BankImports(Screen):
    key, title, view = "bankimports", "Imported bank files", "view"
    hint = ("Each imported bank file with who agreed, its lines and its SHA-256. Reverse every entry posted from "
            "one file, or post a bank line as a loan payment when an automatic split is approved for that loan.")

    def fields(self, ws):
        loans = [l.loan_id for l in services.list_loans(ws)]
        return [_field("reversal_date", "Date of reversing entries (YYYY-MM-DD)", _today()), _field("reason", "Reason"),
                _field("loan", "Loan", loans[0] if loans else "", loans),
                _field("loan_account", "Loan account", "", ["", *_account_names(ws, ("LIABILITY",))]),
                _field("interest_account", "Interest account", "", ["", *_account_names(ws, ("EXPENSE",))])]

    def tables(self, ws):
        from aera import bank_review
        imports = [(r["import_id"], r["imported_at"], r["format"], len(r["provider_ids"]), r["granted_by"],
                    r["sha256"], (r.get("reversal") or {}).get("reversed_on", ""))
                   for r in services.list_bank_imports(ws)]
        book = bank_review.read_book(CompanyStore(ws.path))
        lines = [(l.provider_id, l.date, l.description, format(l.amount, "f"), l.status)
                 for l in (book.lines if book else ()) if l.status in ("unmatched", "categorised") and l.amount < 0]
        return [_table("imports", "Imported files", ("Import", "When", "Format", "Lines", "Agreed by", "SHA-256",
                                                     "Reversed"), imports),
                _table("lines", "Money-out lines to review", ("Line", "Date", "Description", "Amount", "Status"), lines)]

    def actions(self, ws):
        return [_action("reverse", "Reverse selected import", "post", True, pick="imports"),
                _action("loan", "Post selected line as a loan payment", "post", True, pick="lines")]

    def run(self, ws, action, values, tables, user):
        if action == "reverse":
            result = services.reverse_bank_import(ws, values.get("row", ""), reversal_date=values.get("reversal_date", ""),
                                                  reason=values.get("reason", ""), actor=user or services.POST_ACTOR)
            return Result(message=f"Reversed {len(result['command_ids'])} entries."
                          + (f" {len(result['matched_lines_left'])} matched line(s) were left alone."
                             if result["matched_lines_left"] else ""))
        if action == "loan":
            result = services.bank_split_loan_payment(
                ws, values.get("row", ""), values.get("loan", ""),
                loan_account=_account_id(ws, values.get("loan_account", ""), "loan account"),
                interest_account=_account_id(ws, values.get("interest_account", ""), "interest account"))
            if result["status"] == "posted":
                return Result(message=f"Payment {result['number']} is in the books and the line is matched to it.")
            return Result(message=result["reason"])
        return super().run(ws, action, values, tables, user)


class EntryTags(Screen):
    key, title, view = "entrytags", "Job, project, class and fund on entries", "view"
    hint = ("Select an entry and give its job, project, class or fund. These win over [Job: name] style tags in the "
            "description. Leave one empty to remove it.")

    def fields(self, ws):
        from aera.ui.report_view import TAG_WORDS
        return [_field(word, word.capitalize()) for word in TAG_WORDS]

    def tables(self, ws):
        from aera.ui.report_view import posting_tags
        rows = []
        for posting in reversed(services.tagged_postings(ws)[-200:]):
            tags = posting_tags(posting)
            rows.append((posting["command_id"], posting["posted_on"], posting.get("description", ""),
                         tags.get("job", ""), tags.get("project", ""), tags.get("class", ""), tags.get("fund", "")))
        return [_table("entries", "Latest 200 entries", ("Entry", "Date", "Description", "Job", "Project", "Class",
                                                         "Fund"), rows)]

    def actions(self, ws):
        return [_action("save", "Save for selected entry", "records", pick="entries")]

    def run(self, ws, action, values, tables, user):
        from aera.ui.report_view import TAG_WORDS
        if action == "save":
            services.set_entry_tags(ws, values.get("row", ""), **{w: values.get(w, "") for w in TAG_WORDS})
            return Result(message="Saved.")
        return super().run(ws, action, values, tables, user)


class GroupScreen(SheetScreen):
    """The group worksheet, with a protected company's sign-in given for one load only."""

    def fields(self, ws):
        return [*super().fields(ws), _field("signin_company", "Protected company (for its sign-in)"),
                _field("company_password", "Its company password"), _field("signin_username", "Or its username"),
                _field("signin_password", "And that user's password")]

    def run(self, ws, action, values, tables, user):
        if action == "load" and values.get("signin_company"):
            sheet = self.sheet(ws)
            given = {}
            if values.get("company_password"):
                given["password"] = values["company_password"]
            if values.get("signin_username"):
                given.update(username=values["signin_username"], user_password=values.get("signin_password", ""))
            company = str(values["signin_company"]).strip()
            sheet.credentials = {company[:-5] if company.lower().endswith(".aera") else company: given}
            loaded = sheet.from_books(self._data(tables), str(values.get("load", "")))
            return Result(tables=loaded, message="Loaded from your books. Press Save to keep the rows.")
        return super().run(ws, action, values, tables, user)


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
    GroupScreen("group", wl.GroupCompaniesSheet), SheetScreen("close", wl.CloseChecklistSheet),
    SheetScreen("accruals", wl.AccrualsSheet, extra=[_extra(
        "post", "Post a month", "post", _post_month, [_field("month", "Month (YYYY-MM)", _today()[:7])], True)]),
    SheetScreen("forecasts", wl.ForecastsSheet), SheetScreen("workpapers", wl.WorkpapersSheet),
    SheetScreen("loanrates", wl.LoanRatesSheet),
    SheetScreen("employees", wl.EmployeesSheet, view="payroll", save="payroll"),
    Inventory(), Rules(), Checks(), TaxForms(), NewPayRun(), DirectDeposit(), PostingAccounts(), PayrollActions(), Credits(),
    LoanTools(), Leases(), TaxDepreciation(), AssetTools(), BankImports(), EntryTags(), CheckLayout())}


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
