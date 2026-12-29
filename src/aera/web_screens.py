"""The web versions of the desktop-only screens, described once and drawn by one script in the web page.

A screen has tables (editable ones are saved rows, the others are read only), form fields and actions.
Every calculation and posting goes through the same code as the desktop app. Roles are checked here
because a web request has no desktop sign-in."""
import base64
import binascii
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import direct_deposit, inventory_posting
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


def _decode_b64(value, label):
    """Bytes from a file field (raw base64 or a data: URL), with a plain refusal."""
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"Choose {label} first.")
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    try:
        data = base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, binascii.Error, UnicodeEncodeError):
        raise ValueError(f"{label}: the file data is not valid base64.") from None
    if not data:
        raise ValueError(f"{label}: the file is empty.")
    return data


def _yes(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("yes", "true", "1", "y", "on")


def _optional_int(value, label):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"{label} must be a whole number.") from None


def _check_layout_group(ws):
    """Legacy compact layout group, kept for the classic Check layout screen and older files."""
    saved = load_state(CompanyStore(ws.path)).get("check_layout") or {}
    return dict(saved) if isinstance(saved, dict) else {}


def _save_check_layout_group(ws, group):
    update_group(CompanyStore(ws.path), "check_layout", dict, lambda _c: (group, group))


def _check_designer_library(ws):
    """The shared check-designer layouts, including the current layout (same store as desktop)."""
    return check_service.designer_library(ws)


def _active_check_layout(ws):
    """The shared current check-designer layout (legacy layout converted when no designer layout exists)."""
    return check_service.designer_layout(ws)


def _positive_pay_library(ws):
    """The shared saved bank positive-pay profiles (same store as desktop)."""
    return check_service.positive_pay_library(ws)


def _parse_positive_pay_fields(text, fmt):
    """Parse 'source[:width[:align[:pad[:header]]]]' rows separated by ';' or line breaks."""
    from aera.positive_pay import PositivePayField
    rows = [part.strip() for part in re.split(r"[;\n]+", str(text or "")) if part.strip()]
    if not rows:
        raise ValueError("List at least the check_number and amount fields, one per ';'.")
    out = []
    for row in rows:
        parts = row.split(":", 4)
        source = parts[0].strip()
        width = None
        if len(parts) > 1 and parts[1].strip():
            try:
                width = int(parts[1].strip())
            except ValueError:
                raise ValueError(f"{source}: width must be a whole number.") from None
        if fmt != "fixed" and width is not None:
            raise ValueError(f"{source}: a delimited profile must leave the width blank; use format fixed for widths.")
        align = (parts[2].strip().lower() if len(parts) > 2 and parts[2].strip() else "left")
        pad_text = parts[3].strip() if len(parts) > 3 and parts[3].strip() else ""
        pad = "0" if pad_text in ("0", "zero") else " "
        header = parts[4].strip() if len(parts) > 4 else ""
        out.append(PositivePayField(source, header=header, width=width, align=align, pad=pad))
    return tuple(out)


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


def _chart_accounts(ws):
    """Saved chart accounts that are not groups (read-only view for the web screens)."""
    state = load_state(CompanyStore(ws.path))
    return [a for a in ((state.get("chart") or {}).get("accounts") or [])
            if isinstance(a, dict) and a.get("account_id") and not a.get("placeholder")]


def _account_labels(accounts):
    """account_id -> display label; add the code or id prefix when two accounts share a name."""
    counts = {}
    for account in accounts:
        name = str(account.get("name", ""))
        counts[name] = counts.get(name, 0) + 1
    labels = {}
    for account in accounts:
        name = str(account.get("name", ""))
        account_id = account["account_id"]
        labels[account_id] = name if counts.get(name, 0) == 1 else (
            f"{name} [{account.get('code') or account_id[:6]}]")
    return labels


def _saved_inventory_items(ws):
    raw = load_state(CompanyStore(ws.path)).get("inventory") or {}
    rows = []
    for item in raw.get("items") or []:
        if isinstance(item, dict) and item.get("item_id"):
            rows.append((str(item.get("item_id")), str(item.get("name", "")), str(item.get("unit", ""))))
    return sorted(rows)


class Inventory(Screen):
    key, title = "inventory", "Inventory"
    hint = ("Items, stock movements, costing estimate and ledger posting. The costing estimate is for review only "
            "and is not in the general ledger; posted figures are shown in the ledger tables. Save items and "
            "movements in the editable tables. Save the posting accounts and costing method, then select a "
            "movement in the stock table to post it. A posted manual movement can be voided with a reversing "
            "entry, but only when it is the latest movement for its item. Itemized invoice and bill lines with "
            "an inventory item move stock when the document is posted. Kinds are purchase, sale, adjustment_in "
            "and adjustment_out. Posting needs the native engine.")

    @staticmethod
    def _catalog(ws):
        from aera.ui import inventory_service
        choices = inventory_service.account_choices(ws) if ws.service is not None else []
        if choices:
            return choices
        return [{"account_id": a["account_id"], "name": a.get("name", ""), "code": a.get("code", ""),
                 "type": a.get("account_type", "")} for a in _chart_accounts(ws)
                if a.get("account_type") not in ("ROOT", "GROUP")]

    @staticmethod
    def _labels(ws):
        from aera.ui import inventory_service
        catalog = Inventory._catalog(ws)
        labels = _account_labels(catalog)
        return catalog, inventory_service.saved_accounts(ws), labels

    def fields(self, ws):
        from aera import inventory
        from aera.ui import inventory_service
        catalog, saved, labels = self._labels(ws)
        try:
            suggested = inventory_service.account_suggestions(ws)
        except ValueError:
            suggested = dict(saved)
        out = []
        for role in inventory_posting.ROLE_ORDER:
            choices = [a for a in catalog if a["type"] in inventory_posting.ROLE_TYPES[role]]
            current = saved.get(role) if saved.get(role) in labels else suggested.get(role, "")
            options = [""] + [labels[a["account_id"]] for a in choices]
            current_label = labels.get(current, "")
            if current_label and current_label not in options:
                options.append(current_label)
            out.append(_field(f"acct_{role}", "Posting account: " + inventory_posting.ROLE_LABELS[role],
                              current_label, options))
        try:
            method = inventory_service.saved_method(ws)
        except ValueError:
            method = inventory_posting.DEFAULT_METHOD
        out += [_field("method", "Costing method", method, list(inventory.METHODS)),
                _field("unit_price", "Sale price (for a sale movement only)"),
                _field("settlement", "Settlement (blank = credit/payable/receivable or adjustment)", "",
                       ["", "credit", "bank", "adjustment", "payable", "receivable"]),
                _field("void_on", "Void date (YYYY-MM-DD)", _today()), _field("void_reason", "Void reason")]
        return out

    def _account_mapping(self, ws, values):
        catalog, _saved, labels = self._labels(ws)
        by_label = {}
        for account in catalog:
            by_label.setdefault(labels[account["account_id"]], []).append(account["account_id"])
        mapping = {}
        for role in inventory_posting.ROLE_ORDER:
            text = str(values.get(f"acct_{role}", "") or "").strip()
            label = inventory_posting.ROLE_LABELS[role]
            if not text:
                mapping[role] = ""
            elif text in by_label and len(by_label[text]) == 1:
                mapping[role] = by_label[text][0]
            else:
                raise ValueError(f"Choose the {label} from the list.")
        return mapping

    def tables(self, ws):
        from aera.ui import inventory_service
        out = inventory_service.tables(ws, _table)
        try:
            ledger = inventory_service.item_ledger(ws)
        except (ValueError, PermissionError):
            ledger = []
        out.append(_table("ledger", "Stock movements (select one to post or void)",
                          ("Movement", "Item", "Date", "Kind", "In", "Out", "On hand", "Posted", "Status",
                           "Document"),
                          [(r["movement_id"], r["item_id"], r["date"], r["kind"], r["quantity_in"],
                            r["quantity_out"], r["on_hand"], "Yes" if r["posted"] else "",
                            "Voided" if r.get("voided") else "", r.get("document_id", "")) for r in ledger]))
        try:
            posted = inventory_service.posting_rows(ws)
        except (ValueError, PermissionError):
            posted = []
        out.append(_table("posted", "Posted inventory in the ledger",
                          ("Movement", "Item", "Kind", "Status", "Ledger transaction", "Inventory change", "COGS",
                           "Revenue", "Voided on", "Void transaction", "Void reason"),
                          [(r["movement_id"], r["item_id"], r["kind"], r["status"], r["native_transaction_id"],
                            r["inventory_change"], r["cogs"], r["revenue"], r.get("voided_on", ""),
                            r.get("void_native_transaction_id", ""), r.get("void_reason", "")) for r in posted]))
        return out

    def actions(self, ws):
        return [_action("save", "Save items and movements", "records", tables=True),
                _action("calculate", "Calculate estimate", "view", tables=True),
                _action("accounts", "Save posting accounts", "records", True),
                _action("method", "Save costing method", "records"),
                _action("reconcile", "Reconcile posted inventory", "view"),
                _action("post", "Post selected movement", "post", True, pick="ledger"),
                _action("void", "Void selected posted movement", "post", True, pick="ledger")]

    def run(self, ws, action, values, tables, user):
        from aera.ui import inventory_service
        if action == "save":
            inventory_service.save(ws, tables)
            return Result(message="Saved in the company file.")
        if action == "calculate":
            rows = inventory_service.calculate(tables)
            return Result(results=_table("results", "Results", inventory_service.RESULT_HEADERS, rows),
                          message=("Nonposting estimate: not in the general ledger." if rows else "Nothing to work out yet."))
        if action == "accounts":
            inventory_service.save_accounts(ws, self._account_mapping(ws, values))
            return Result(message="Posting accounts saved.")
        if action == "method":
            inventory_service.save_method(ws, str(values.get("method", "")).strip())
            return Result(message="Costing method saved.")
        if action == "reconcile":
            result = inventory_service.reconcile(ws)
            if not result["posted_movements"]:
                return Result(message="No inventory postings yet. Costing results are estimates only.")
            rows = [("Inventory asset", result["inventory_ledger"], result["inventory_expected"],
                     result["inventory_difference"]),
                    ("Cost of goods sold", result["cogs_ledger"], result["cogs_expected"],
                     result["cogs_difference"])]
            verdict = "Ties out" if result["reconciled"] else "Does not tie out"
            return Result(results=_table("results", "Inventory reconciliation",
                                         ("Account", "Ledger", "Expected", "Difference"), rows),
                          message=f"{verdict}. Method {result['method']}; "
                                  f"{result['posted_movements']} posted movement(s).")
        if action == "post":
            movement_id = str(values.get("row", "")).strip()
            price = str(values.get("unit_price", "") or "").strip() or None
            settlement = str(values.get("settlement", "") or "").strip() or None
            link = inventory_service.post_movement(ws, movement_id, unit_price=price, settlement=settlement,
                                                   actor=user or inventory_posting.ACTOR)
            return Result(message=f"Posted {movement_id} to the ledger: {link['native_transaction_id']}.")
        if action == "void":
            movement_id = str(values.get("row", "")).strip()
            link = inventory_service.void_movement(ws, movement_id,
                                                   void_on=str(values.get("void_on", "") or "").strip(),
                                                   reason=str(values.get("void_reason", "") or "").strip(),
                                                   actor=user or inventory_posting.ACTOR)
            return Result(message=f"Voided {movement_id} with reversing entry "
                                  f"{link['void_native_transaction_id']}.")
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
    hint = ("Printing records the check but posts nothing: enter the payment in the register. A saved check-designer "
            "layout and calibration offsets are used when one is active. Positive pay uses a saved bank profile when "
            "chosen, otherwise a generic CSV. No printer alignment or bank format is certified; test first.")

    def fields(self, ws):
        layouts = list(_check_designer_library(ws).names())
        active = _active_check_layout(ws).name
        profiles = _positive_pay_library(ws).names()
        return [_field("payee", "Payee"), _field("amount", "Amount"), _field("date", "Date", _today()),
                _field("memo", "Memo"), _field("account", "Expense account", "Operating expenses"),
                _field("first_number", "First check number", "1001"),
                _field("offset_x", "Move right (mm; blank = saved layout offset or zero)", ""),
                _field("offset_y", "Move down (mm; blank = saved layout offset or zero)", ""),
                _field("reason", "Reason for voiding"),
                _field("layout", "Saved check layout when printing", active if active in layouts else layouts[0], layouts),
                _field("profile", "Positive-pay bank profile", profiles[0] if profiles else "", ["", *profiles]),
                _field("reprint_reason", "Reason to reprint selected"),
                _field("reprint_actor", "Reprint requested by")]

    def tables(self, ws):
        return [_table("register", "Check register", ("Number", "Date", "Payee", "Amount", "Status"),
                       check_service.rows(ws))]

    def actions(self, ws):
        return [_action("print", "Print check", "post"),
                _action("void", "Void selected", "delete", pick="register"),
                _action("reprint", "Reprint selected", "post", pick="register"),
                _action("export", "Export positive pay", "export"),
                _action("sample", "Print layout test page")]

    @staticmethod
    def _chosen_layout(ws, values):
        name = str(values.get("layout", "") or "").strip()
        library = _check_designer_library(ws)
        if name and name in library.names():
            return library.get(name)
        return _active_check_layout(ws)

    @staticmethod
    def _override(values, key):
        text = str(values.get(key, "") or "").strip()
        return text or None

    def run(self, ws, action, values, tables, user):
        designer = self._chosen_layout(ws, values)
        if action == "print":
            book, pdf = check_service.write_designed(
                ws, payee=values.get("payee", ""), amount=values.get("amount", ""), day=values.get("date", ""),
                memo=str(values.get("memo", "") or " "), account=values.get("account", ""),
                first_number=values.get("first_number", "1001"), layout=designer,
                offset_x=self._override(values, "offset_x"), offset_y=self._override(values, "offset_y"))
            number = book.vouchers[-1].number
            check_service.save(ws, book)
            return Result(message=f"Check {number} recorded.", file=_file(f"check-{number}.pdf", pdf))
        if action == "void":
            number = _optional_int(values.get("row", ""), "Check number")
            if number is None:
                raise ValueError("Select a check first.")
            book = check_service.book(ws)
            if book is None:
                raise ValueError("There are no checks.")
            book = book.void_check(number, "accountant", str(values.get("reason", "") or ""), user or "web")
            check_service.save(ws, book)
            return Result(message=f"Check {number} voided; reason and actor recorded.")
        if action == "reprint":
            number = _optional_int(values.get("row", ""), "Check number")
            if number is None:
                raise ValueError("Select a check first.")
            reason = str(values.get("reprint_reason", "") or "").strip()
            if not reason:
                raise ValueError("Enter a reason to reprint the check.")
            book = check_service.book(ws)
            if book is None:
                raise ValueError("There are no checks.")
            actor = str(values.get("reprint_actor", "") or user or "web").strip()
            book = book.reprint_check(number, "accountant", reason, actor)
            pdf = book.render_check_pdf(number, designer_layout=designer)
            check_service.save(ws, book)
            return Result(message=f"Check {number} marked as reprinted; reason and actor recorded.",
                          file=_file(f"check-{number}-reprint.pdf", pdf))
        if action == "export":
            profile_name = str(values.get("profile", "")).strip()
            if profile_name:
                text = check_service.positive_pay_with_profile(ws, profile_name)
                safe = re.sub(r"[^A-Za-z0-9._-]+", "-", profile_name).strip("-") or "bank"
                return Result(file=_file(f"positive-pay-{safe}.csv", text.encode("utf-8")),
                              message=f"Rendered with the saved profile {profile_name!r}. "
                                      "Check the file against your bank's specification before sending it.")
            return Result(file=_file("positive-pay.csv", check_service.positive_pay(ws).encode("utf-8")),
                          message="Check your bank's required format before sending it.")
        if action == "sample":
            pdf = check_service.sample_designer_pdf(designer, offset_x=self._override(values, "offset_x"),
                                                    offset_y=self._override(values, "offset_y"))
            return Result(message="Layout test page ready; nothing was recorded.",
                          file=_file("check-designer-sample.pdf", pdf))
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
            group = _check_layout_group(ws)
            layout = check_service.clean_layout(values)
            group["layout"] = {k: list(v) if isinstance(v, tuple) else v for k, v in layout.items()}
            group.pop("designer", None)
            group.pop("active_layout", None)
            _save_check_layout_group(ws, group)
            return Result(message="Saved. Checks print with this layout from now on.")
        if action == "sample":
            return Result(message="Sample page ready; nothing was recorded.",
                          file=_file("check-sample.pdf", check_service.sample_pdf(check_service.clean_layout(values))))
        if action == "reset":
            group = _check_layout_group(ws)
            group["layout"] = {k: list(v) if isinstance(v, tuple) else v
                               for k, v in check_service.DEFAULT_LAYOUT.items()}
            group.pop("designer", None)
            group.pop("active_layout", None)
            _save_check_layout_group(ws, group)
            return Result(message="Back to the standard layout.")
        return super().run(ws, action, values, tables, user)


class CheckDesigner(Screen):
    key, title, view = "checkdesigner", "Check designer and calibration", "records"
    hint = ("Design a check or voucher in millimetres, with a calibration offset. Print the test page on plain paper "
            "and hold it against the stock; adjust the X/Y offset and save. Saving a layout makes it active for "
            "printing checks. A preview records nothing. Layouts are shared with the desktop check screen.")

    @staticmethod
    def _form_values(layout):
        values = check_service.designer_values(layout)
        values["layout_name"] = layout.name
        values["page_width_mm"] = str(layout.page_width_mm)
        values["page_height_mm"] = str(layout.page_height_mm)
        return values

    def _current(self, ws):
        return _active_check_layout(ws)

    def fields(self, ws):
        from aera.check_designer import ALIGNMENTS, PAGE_PRESETS, default_fields
        layout = self._current(ws)
        values = self._form_values(layout)
        names = list(_check_designer_library(ws).names())
        out = [_field("open_layout", "Saved layout to open", layout.name if layout.name in names else names[0], names),
               _field("layout_name", "Layout name when saving", values["layout_name"]),
               _field("page_preset", "Page size", values["page_preset"], [*PAGE_PRESETS, "custom"]),
               _field("page_width_mm", "Page width (mm; custom page only)", values["page_width_mm"]),
               _field("page_height_mm", "Page height (mm; custom page only)", values["page_height_mm"]),
               _field("offset_x", "Printer offset right (+/- mm)", values["offset_x"]),
               _field("offset_y", "Printer offset down (+/- mm)", values["offset_y"])]
        names_in_layout = [f.name for f in layout.fields]
        bases = list(default_fields())
        for name in names_in_layout:
            if name not in [b.name for b in bases]:
                from aera.check_designer import DesignerField
                bases.append(layout.field(name))
        for field in bases:
            out += [_field(f"{field.name}_x", f"{field.label}: across (mm)", values.get(f"{field.name}_x", str(field.x_mm))),
                    _field(f"{field.name}_y", f"{field.label}: down (mm)", values.get(f"{field.name}_y", str(field.y_mm))),
                    _field(f"{field.name}_width", f"{field.label}: width (mm)", values.get(f"{field.name}_width", str(field.width_mm))),
                    _field(f"{field.name}_height", f"{field.label}: height (mm)", values.get(f"{field.name}_height", str(field.height_mm))),
                    _field(f"{field.name}_font_size", f"{field.label}: font size", values.get(f"{field.name}_font_size", str(field.font_size))),
                    _field(f"{field.name}_align", f"{field.label}: align", values.get(f"{field.name}_align", field.align), list(ALIGNMENTS))]
        return out

    def actions(self, ws):
        return [_action("open", "Open saved layout"), _action("save", "Save layout and make active", "records"),
                _action("delete", "Delete saved layout", "records"), _action("sample", "Print test page")]

    def _build(self, ws, values):
        from dataclasses import replace
        from aera.check_designer import PAGE_PRESETS
        library = _check_designer_library(ws)
        opened = str(values.get("open_layout", "") or "").strip()
        base = library.get(opened) if opened in library.names() else self._current(ws)
        clean = dict(values)
        chosen_name = str(values.get("layout_name", values.get("name", base.name)) or base.name).strip() or base.name
        clean["name"] = chosen_name
        layout = check_service.clean_designer_values(clean, base)
        preset = str(values.get("page_preset", base.page_preset) or base.page_preset).strip()
        if preset not in PAGE_PRESETS:
            try:
                width = Decimal(str(values.get("page_width_mm", layout.page_width_mm)).strip())
                height = Decimal(str(values.get("page_height_mm", layout.page_height_mm)).strip())
            except (InvalidOperation, ValueError):
                raise ValueError("Page width and height must be numbers in millimetres.") from None
            layout = replace(layout, page_width_mm=width, page_height_mm=height, page_preset="custom")
        return layout

    def run(self, ws, action, values, tables, user):
        if action == "open":
            name = str(values.get("open_layout", "")).strip()
            library = _check_designer_library(ws)
            if name not in library.names():
                raise ValueError("Choose a saved layout first.")
            layout = library.get(name)
            out = self._form_values(layout)
            out["open_layout"] = layout.name
            return Result(values=out, message=f"Opened {layout.name!r}. Nothing was changed.")
        if action == "sample":
            layout = self._build(ws, values)
            return Result(message="Test page ready; nothing was recorded.",
                          file=_file("check-designer-sample.pdf", check_service.sample_designer_pdf(layout)))
        if action == "save":
            layout = self._build(ws, values)
            check_service.save_designer_layout(ws, layout)
            out = self._form_values(layout)
            out["open_layout"] = layout.name
            return Result(values=out, message=f"Saved {layout.name!r}; it is now active for check printing.")
        if action == "delete":
            name = str(values.get("layout_name", "") or values.get("open_layout", "")).strip()
            if not name:
                raise ValueError("Name the saved layout to delete.")
            library = _check_designer_library(ws)
            if name not in library.names():
                raise ValueError(f"There is no saved layout called {name!r}.")
            current = self._current(ws)
            library = library.remove(name)
            if not library.layouts:
                from aera.check_designer import default_check_layout
                library = library.add(default_check_layout())
            if current.name == name:
                current = library.layouts[0]
            data = {"layout": current.to_dict(), "layouts": library.to_dict()}
            update_group(CompanyStore(ws.path), check_service.DESIGNER_GROUP, dict, lambda _c: (data, data))
            out = self._form_values(current)
            out["open_layout"] = current.name
            return Result(values=out, message=f"Deleted saved layout {name!r}.")
        return super().run(ws, action, values, tables, user)


class PositivePayProfiles(Screen):
    key, title, view = "positivepay", "Positive-pay bank profiles", "records"
    hint = ("Define a bank's positive-pay layout from its specification. Fields are separated by ';' and each is "
            "source[:width[:align[:pad[:header]]]] with source from account, check_number, issue_date, amount, payee, "
            "status. Width is required for fixed-width. No bank format is certified here.")

    def fields(self, ws):
        from aera.positive_pay import AMOUNT_STYLES, DATE_FORMATS, FORMATS, VOID_MODES
        profiles = _positive_pay_library(ws).names()
        first = _positive_pay_library(ws).profiles[0] if profiles else None
        defaults = self._values_from(first) if first is not None else check_service.positive_pay_profile_values()
        defaults["include_voids"] = "Yes" if defaults.get("include_voids") in ("1", "Yes", True) else "No"
        defaults["column_header"] = "Yes" if defaults.get("column_header") in ("1", "Yes", True) else "No"
        if defaults.get("delimiter") == "\t":
            defaults["delimiter"] = "tab"
        return [_field("open_profile", "Saved profile to open", profiles[0] if profiles else "", ["", *profiles]),
                _field("name", "Profile name", defaults.get("name", "")),
                _field("bank_name", "Bank name", defaults.get("bank_name", "")),
                _field("format", "Format", defaults.get("format", "delimited"), list(FORMATS)),
                _field("delimiter", "Delimiter (one character; tab for tab)", defaults.get("delimiter", ",")),
                _field("date_format", "Date format", defaults.get("date_format", "%Y-%m-%d"), list(DATE_FORMATS)),
                _field("amount_places", "Amount decimal places (0-6)", str(defaults.get("amount_places", "2"))),
                _field("amount_style", "Amount style", defaults.get("amount_style", "decimal"), list(AMOUNT_STYLES)),
                _field("void_mode", "Void mode", defaults.get("void_mode", "status"), list(VOID_MODES)),
                _field("include_voids", "Include void checks", defaults.get("include_voids", "No"), ["No", "Yes"]),
                _field("issued_code", "Issued/status code (optional)", defaults.get("issued_code", "")),
                _field("void_code", "Void code (optional)", defaults.get("void_code", "")),
                _field("column_header", "Write column header row", defaults.get("column_header", "Yes"), ["Yes", "No"]),
                _field("fields", "Fields in order, comma separated", defaults.get("fields", "")),
                _field("widths", "Fixed widths (one per field; fixed format only)", defaults.get("widths", "")),
                _field("aligns", "Alignments (left or right, one per field)", defaults.get("aligns", "")),
                _field("headers", "Column headers (one per field, optional)", defaults.get("headers", "")),
                _field("header_lines", "Header lines (separate with |)",
                       " | ".join(defaults.get("header_lines") or []) if isinstance(defaults.get("header_lines"), (list, tuple))
                       else str(defaults.get("header_lines") or "")),
                _field("trailer_template", "Trailer template, e.g. {row_count},{issued_total}",
                       defaults.get("trailer_template", "")),
                _field("line_ending", "Line ending", str(defaults.get("line_ending", "LF")).upper(), ["LF", "CRLF"])]

    def tables(self, ws):
        rows = []
        for profile in _positive_pay_library(ws).profiles:
            rows.append((profile.name, profile.bank_name, profile.format, profile.date_format,
                         profile.amount_places, profile.amount_style, profile.void_mode,
                         ", ".join(profile.field_sources)))
        return [_table("profiles", "Saved bank profiles", ("Name", "Bank", "Format", "Date", "Places", "Amount", "Void",
                                                         "Fields"), rows)]

    def actions(self, ws):
        return [_action("open", "Open selected profile"), _action("save", "Save bank profile", "records"),
                _action("delete", "Delete saved profile", "records")]

    @staticmethod
    def _values_from(profile):
        values = check_service.positive_pay_profile_values(profile)
        values["include_voids"] = "Yes" if values.get("include_voids") in ("1", "Yes", True) else "No"
        values["column_header"] = "Yes" if values.get("column_header") in ("1", "Yes", True) else "No"
        values["delimiter"] = "tab" if values.get("delimiter") == "\t" else values.get("delimiter", ",")
        values["line_ending"] = "CRLF" if values.get("line_ending") == "\r\n" else "LF"
        header_lines = values.get("header_lines") or []
        values["header_lines"] = " | ".join(header_lines) if isinstance(header_lines, (list, tuple)) else str(header_lines)
        return {key: values.get(key, "") for key in (
            "name", "bank_name", "format", "delimiter", "date_format", "amount_places", "amount_style",
            "void_mode", "include_voids", "issued_code", "void_code", "column_header", "fields", "widths",
            "aligns", "headers", "header_lines", "trailer_template", "line_ending")}

    def _profile_from(self, values):
        from aera.positive_pay import PositivePayProfile
        name = str(values.get("name", "") or values.get("profile_name", "")).strip()
        fmt = str(values.get("format", "delimited")).strip() or "delimited"
        fields = _parse_positive_pay_fields(values.get("fields", ""), fmt)
        delim = str(values.get("delimiter", ",") or ",")
        delimiter = "\t" if delim.strip().lower() in ("tab", "\\t") else delim
        if len(delimiter) != 1:
            raise ValueError("The delimiter must be one character (use tab for a tab).")
        header_lines = tuple(part.strip() for part in str(values.get("header_lines", "") or "").split("|")
                             if part.strip())
        ending = "\r\n" if str(values.get("line_ending", "LF")).strip().lower() in ("crlf", "windows", "\\r\\n") else "\n"
        return PositivePayProfile(
            name=name, bank_name=str(values.get("bank_name", "") or "").strip(), fields=fields, format=fmt,
            delimiter=delimiter, date_format=str(values.get("date_format", "%Y-%m-%d")),
            amount_places=_optional_int(values.get("amount_places", "2"), "Amount places"),
            amount_style=str(values.get("amount_style", "decimal")), void_mode=str(values.get("void_mode", "status")),
            include_voids=_yes(values.get("include_voids")), issued_code=str(values.get("issued_code", "") or "").strip(),
            void_code=str(values.get("void_code", "") or "").strip(), column_header=_yes(values.get("column_header", "Yes")),
            header_lines=header_lines, trailer_template=str(values.get("trailer_template", "") or ""),
            line_ending=ending)

    def run(self, ws, action, values, tables, user):
        library = _positive_pay_library(ws)
        if action == "open":
            name = str(values.get("open_profile", "")).strip()
            if not name:
                raise ValueError("Choose a saved profile first.")
            profile = library.get(name)
            out = self._values_from(profile)
            out["open_profile"] = profile.name
            return Result(values=out, message=f"Opened {name!r}. Nothing was changed.")
        if action == "save":
            profile = self._profile_from(values)
            check_service.save_positive_pay_profile(ws, profile)
            out = self._values_from(profile)
            out["open_profile"] = profile.name
            return Result(values=out, message=f"Saved bank profile {profile.name!r}.")
        if action == "delete":
            name = str(values.get("name", "") or values.get("profile_name", "") or values.get("open_profile", "")).strip()
            if not name:
                raise ValueError("Choose or name the saved profile to delete.")
            check_service.delete_positive_pay_profile(ws, name)
            remaining = _positive_pay_library(ws).names()
            return Result(values={"open_profile": remaining[0] if remaining else ""},
                          message=f"Deleted bank profile {name!r}.")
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
    hint = ("Check a payment against the lender's statement, approve splitting bank payments of one exact amount on "
            "a loan automatically, and review or post a loan payment split for a money-out bank line. The signed-in "
            "user is recorded as the approver; a source or reason is required. A payment split posts once. Rate "
            "changes and interest by days are set on the loan itself. Select a bank line to review or post its split.")

    def fields(self, ws):
        from aera import loan_review
        loans = [l.loan_id for l in services.list_loans(ws)]
        return [_field("loan", "Loan", loans[0] if loans else "", loans),
                _field("interest", "Statement interest"), _field("principal", "Statement principal"),
                _field("ending_balance", "Statement balance after it (optional)"),
                _field("statement_date", "Statement date (YYYY-MM-DD)", _today()),
                _field("source", "Statement or approval source", "Bank line review"),
                _field("amount", "Bank amount each time (optional check for a rule)"),
                _field("fees", "Fees in it", "0"), _field("escrow", "Escrow in it", "0"),
                _field("period", "Payment number (blank = next unpaid)"),
                _field("mode", "Split mode", "suggested", list(loan_review.SUPPORTED_MODES)),
                _field("manual_interest", "Manual interest (manual mode)"),
                _field("manual_principal", "Manual principal (manual mode)"),
                _field("loan_account", "Loan account", "", ["", *_account_names(ws, ("LIABILITY",))]),
                _field("interest_account", "Interest account", "", ["", *_account_names(ws, ("EXPENSE",))]),
                _field("fee_account", "Fee account", "", ["", *_account_names(ws, ("EXPENSE",))]),
                _field("escrow_account", "Escrow account", "", ["", *_account_names(ws, ("ASSET",))])]

    def tables(self, ws):
        from aera import bank_review, loan_review
        store = CompanyStore(ws.path)
        rows = []
        for loan in services.list_loans(ws):
            rows += [(f"{loan.loan_id}:{r['number']}", r["due"], f"{r['payment']:.2f}", f"{r['interest']:.2f}",
                      f"{r['principal']:.2f}", f"{r['balance']:.2f}", "Yes" if r["posted"] else "")
                     for r in services.loan_schedule(ws, loan.loan_id)]
        book = bank_review.read_book(store)
        lines = [(line.provider_id, line.date, line.description, format(line.amount, "f"), line.status)
                 for line in (book.lines if book is not None else ())
                 if line.status in ("unmatched", "categorised") and line.amount < 0]
        saved = load_state(store).get("loan_split_rules") or []
        rules = [(r.get("loan_id", ""), r.get("amount", ""), r.get("fees", ""), r.get("escrow", ""),
                  r.get("approved_by", ""), r.get("source", ""), r.get("approved_at", ""))
                 for r in saved if isinstance(r, dict) and r.get("loan_id")]
        history = [(r.get("loan_id_target", ""), r.get("action", ""), r.get("period", ""), r.get("mode", ""),
                    r.get("approved_by", ""), r.get("source", ""), r.get("actor", ""), r.get("approved_at", ""),
                    r.get("command_id", ""))
                   for r in saved if isinstance(r, dict) and r.get("kind") == loan_review.APPROVAL_KIND]
        return [_table("payments", "Loan payments", ("Payment", "Due", "Payment", "Interest", "Principal",
                                                     "Balance", "In the books"), rows),
                _table("lines", "Money-out bank lines to review (select one)",
                       ("Line", "Date", "Description", "Amount", "Status"), lines),
                _table("rules", "Approved automatic split rules",
                       ("Loan", "Amount", "Fees", "Escrow", "Approved by", "Source", "Approved at"), rules),
                _table("history", "Approval history (newest last)",
                       ("Loan", "Action", "Period", "Mode", "Approved by", "Source", "Actor", "At", "Command"),
                       history)]

    def actions(self, ws):
        return [_action("statement", "Check selected payment against the statement", "records", pick="payments"),
                _action("split", "Approve automatic split rule", "records"),
                _action("review", "Review selected bank line split", "view", pick="lines"),
                _action("post", "Post selected bank line split", "post", True, pick="lines"),
                _action("history", "Show approval history", "view")]

    @staticmethod
    def _period(values):
        text = str(values.get("period", "") or "").strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            raise ValueError("Payment number must be a whole number.") from None

    def run(self, ws, action, values, tables, user):
        from decimal import Decimal, InvalidOperation
        from aera import loan_review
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
            loan_id = str(values.get("loan", "")).strip()
            period = self._period(values)
            fees_text = str(values.get("fees") or "0").strip()
            escrow_text = str(values.get("escrow") or "0").strip()
            if period is None:
                waiting = next((r for r in loan_review.schedule_rows(ws, loan_id) if not r["posted"]), None)
                if waiting is None:
                    raise ValueError("Every scheduled payment is already in the books.")
                period = waiting["number"]
            amount_text = str(values.get("amount", "") or "").strip()
            if amount_text:
                try:
                    row = next(r for r in loan_review.schedule_rows(ws, loan_id) if r["number"] == period)
                    expected = row["payment"] + Decimal(fees_text) + Decimal(escrow_text)
                except (StopIteration, InvalidOperation):
                    raise ValueError("Payment number, fees or escrow is not valid.") from None
                if Decimal(amount_text) != expected:
                    raise ValueError(f"The bank amount {amount_text} does not match payment {period} plus fees and "
                                     f"escrow ({expected}). Nothing was saved.")
            rule = loan_review.approve_rule(ws, loan_id, period=period, fees=fees_text, escrow=escrow_text,
                                            approved_by=user, source=values.get("source", ""), actor=user)
            return Result(message=f"Automatic split approved for payment {period} by {user}. Bank payments of "
                                  f"exactly {rule['amount']} on this loan will be split automatically.")
        if action in ("review", "post"):
            provider_id = str(values.get("row", "")).strip()
            loan_id = str(values.get("loan", "")).strip()
            mode = str(values.get("mode") or "suggested").strip()
            period = self._period(values)
            fees = str(values.get("fees") or "0").strip()
            escrow = str(values.get("escrow") or "0").strip()
            manual = None
            if mode == "manual":
                manual = (values.get("manual_interest", ""), values.get("manual_principal", ""), fees, escrow)
            if action == "review":
                review = loan_review.review_payment(ws, provider_id, loan_id, period=period, mode=mode,
                                                    fees=fees, escrow=escrow, manual=manual)
                pairs = [("Loan", review.loan_name), ("Bank line", f"{review.line_date} {review.line_description}"),
                         ("Bank amount", review.bank_amount), ("Payment", f"{review.period} of {review.periods}"),
                         ("Mode", review.mode), ("Interest", review.interest), ("Principal", review.principal),
                         ("Fees", review.fees), ("Escrow", review.escrow), ("Total", review.total),
                         ("Scheduled payment", review.scheduled_payment), ("Scheduled interest", review.scheduled_interest),
                         ("Scheduled principal", review.scheduled_principal), ("Expected total", review.expected_total),
                         ("Can post", "Yes" if review.can_post else "No"), ("Notes", " ".join(review.notes)),
                         ("Warnings", " ".join(review.warnings)), ("Blockers", " ".join(review.blockers))]
                return Result(results=_table("results", "Loan payment review", ("Item", "Value"),
                                             [(k, str(v)) for k, v in pairs]),
                              message="Ready to post. Review the split and press Post, or press Approve automatic split rule "
                                      "to save a rule. Nothing is posted until Post." if review.can_post else
                                      "Cannot post yet. Read the Blockers below.")
            if not provider_id:
                raise ValueError("Select a money-out bank line first.")
            result = loan_review.post_payment(
                ws, provider_id, loan_id, period=period, mode=mode, fees=fees, escrow=escrow, manual=manual,
                loan_account=_account_id(ws, values.get("loan_account", ""), "loan account"),
                interest_account=_account_id(ws, values.get("interest_account", ""), "interest account"),
                fee_account=_account_id(ws, values.get("fee_account", ""), "fee account") or None,
                escrow_account=_account_id(ws, values.get("escrow_account", ""), "escrow account") or None,
                approved_by=user, source=values.get("source", ""), actor=user)
            if result["status"] == "already_posted":
                return Result(message=f"Payment {result['number']} is already in the books. No new posting was made.")
            message = (f"Payment {result['number']} is in the books: interest {result['interest']}, principal "
                       f"{result['principal']}, fees {result['fees']}, escrow {result['escrow']}. The line is "
                       f"matched to it. Approved by {user}.")
            if result.get("tie_out", {}).get("matches_approved_split"):
                message += " Bank and loan sides tie out."
            return Result(message=message)
        if action == "history":
            loan_id = str(values.get("loan", "")).strip()
            rows = loan_review.approval_history(ws, loan_id) if loan_id else []
            columns = ("Loan", "Action", "Period", "Mode", "Approved by", "Source", "Actor", "At", "Command")
            table = [(r.get("loan_id_target", ""), r.get("action", ""), r.get("period", ""), r.get("mode", ""),
                      r.get("approved_by", ""), r.get("source", ""), r.get("actor", ""), r.get("approved_at", ""),
                      r.get("command_id", "")) for r in rows]
            return Result(results=_table("results", "Approval history", columns, table),
                          message="No approvals recorded for this loan." if not table else "")
        return super().run(ws, action, values, tables, user)


def _itemized_kind(raw):
    text = str(raw or "").strip()
    low = text.lower()
    if low in ("ar", "invoice") or low.startswith("invoice"):
        return "AR"
    if low in ("ap", "bill") or low.startswith("bill"):
        return "AP"
    return ""


class ItemizedDocs(Screen):
    key, title, view = "itemized", "Itemized invoices and bills", "view"
    hint = ("Create itemized invoices and bills, save drafts, approve, preview, post, void unposted documents or reverse "
            "a posted item-linked document. A draft is not in balances. In the Account column type an account name from "
            "the Chart accounts table (income for invoices, expense for bills). In the Inventory item column type a "
            "saved item ID from Saved inventory items, or leave it blank; an item moves stock when the document is "
            "posted. Use Credit note / stock return to return item lines (all remaining, selected lines, or price only). "
            "Posting, returns and posted reversals need the native engine.")
    LINE_HEADERS = ("Description", "Qty", "Unit price", "Account", "Taxable", "Inventory item")

    def fields(self, ws):
        from aera import itemized_documents
        accounts = _chart_accounts(ws)
        labels = _account_labels(accounts)
        parties = sorted({p.get("name", "") for p in services.list_parties(ws) if p.get("name")})
        tax = [a for a in accounts if a.get("account_type") in itemized_documents.TAX_ACCOUNT_TYPES]
        return [_field("kind", "Type", "Invoice (AR)", ["Invoice (AR)", "Bill (AP)"]),
                _field("party", "Customer or vendor", "", parties),
                _field("document_number", "Document number (blank = automatic)"),
                _field("date", "Document date (YYYY-MM-DD)", _today()),
                _field("due_date", "Due date (YYYY-MM-DD)"), _field("terms", "Terms"),
                _field("discount", "Discount", "0.00"), _field("tax_rate", "Tax rate %", "0"),
                _field("tax_account", "Tax account (when tax is above zero)", "", ["", *[labels[a["account_id"]] for a in tax]]),
                _field("memo", "Memo"),
                _field("draft_id", "Draft ID (set by Open draft; blank = new draft)"),
                _field("doc_id", "Approved document ID (set by Open document; blank = new)"),
                _field("void_reason", "Reason to void or reverse selected document"),
                _field("void_date", "Void or reversal date (YYYY-MM-DD)", _today()),
                _field("credit_amount", "Credit note amount (stock return)"),
                _field("credit_date", "Credit note date (YYYY-MM-DD)", _today()),
                _field("return_mode", "Stock return", "Return all remaining items (full credit)",
                       ["Return all remaining items (full credit)", "Return selected lines", "Price-only credit (no stock return)"])]

    def _draft_rows(self, ws):
        from aera import itemized_documents
        store = CompanyStore(ws.path)
        names = {p["id"]: p["name"] for p in services.list_parties(ws)}
        rows = []
        for draft in itemized_documents.list_drafts(store):
            rows.append((draft.get("draft_id", ""), itemized_documents.KIND_LABEL.get(draft.get("kind"), draft.get("kind", "")),
                         draft.get("party_name") or names.get(draft.get("party_id"), ""), draft.get("document_number", ""),
                         draft.get("posted_on", ""), draft.get("total", "")))
        return rows

    def _doc_rows(self, ws):
        from aera import itemized_documents
        store = CompanyStore(ws.path)
        extras = itemized_documents.list_extras(store)
        names = {p["id"]: p["name"] for p in services.list_parties(ws)}
        rows = []
        for doc in services.list_documents(ws):
            extra = extras.get(doc["id"]) or {}
            if not extra.get("itemized"):
                continue
            rows.append((doc["id"], itemized_documents.KIND_LABEL.get(doc["kind"], doc["kind"]),
                         names.get(doc["party_id"], ""), extra.get("document_number", ""), doc["posted_on"],
                         doc["total"], extra.get("lifecycle_label") or doc["status"], extra.get("due_date", ""),
                         doc["ledger"]))
        return rows

    def _voided_rows(self, ws):
        from aera import itemized_documents
        store = CompanyStore(ws.path)
        names = {p["id"]: p["name"] for p in services.list_parties(ws)}
        rows = []
        for row in itemized_documents.voided_rows(store):
            rows.append((row.get("id", ""), itemized_documents.KIND_LABEL.get(row.get("kind"), row.get("kind", "")),
                         names.get(row.get("party"), ""), row.get("voided_on", ""), row.get("reason", ""),
                         row.get("total", "")))
        return rows

    def tables(self, ws):
        accounts = [a for a in _chart_accounts(ws) if a.get("account_type") not in ("ROOT", "GROUP")]
        return [_table("lines", "Lines", self.LINE_HEADERS, [["", "", "", "", "", ""]], True),
                _table("drafts", "Saved drafts (select one to open or drop)",
                       ("Draft", "Kind", "Party", "Document no", "Date", "Total"), self._draft_rows(ws)),
                _table("returns", "Stock return lines for Credit note / stock return (1-based line number, quantity to return)",
                       ("Line number", "Quantity to return"), [["", ""], ["", ""], ["", ""]], True),
                _table("docs", "Itemized documents (select one to open, void, reverse, credit or post)",
                       ("Document", "Kind", "Party", "Document no", "Date", "Total", "Status", "Due", "Ledger"),
                       self._doc_rows(ws)),
                _table("voided", "Voided before posting", ("Document", "Kind", "Party", "Voided on", "Reason", "Total"),
                       self._voided_rows(ws)),
                _table("items", "Saved inventory items (type an ID in the Inventory item column, or leave blank)",
                       ("Item", "Name", "Unit"), _saved_inventory_items(ws)),
                _table("accounts", "Chart accounts (type a name in the Account column; income for invoices, expense for bills)",
                       ("Name", "Type", "Code"), [(a.get("name", ""), a.get("account_type", ""), a.get("code", ""))
                                                    for a in sorted(accounts, key=lambda a: (
                                                        a.get("account_type", ""), a.get("code") or "~",
                                                        (a.get("name") or "").lower()))])]

    def actions(self, ws):
        return [_action("preview", "Preview totals", "view", tables=True),
                _action("open_draft", "Open selected draft", "view", pick="drafts"),
                _action("open_doc", "Open selected document", "view", pick="docs"),
                _action("save_draft", "Save draft", "records", tables=True),
                _action("drop_draft", "Drop selected draft", "records", pick="drafts"),
                _action("approve", "Approve or save changes", "records", tables=True),
                _action("void", "Void selected unposted document", "records", pick="docs"),
                _action("return", "Credit note / stock return", "post", True, pick="docs"),
                _action("reverse", "Reverse posted item-linked document", "post", True, pick="docs"),
                _action("post", "Post selected document", "post", True, pick="docs")]

    def _line_rows(self, raw):
        rows = []
        for row in raw or []:
            if not isinstance(row, (list, tuple)):
                continue
            values = [str(v).strip() if v is not None else "" for v in list(row)[:6]]
            values += [""] * (6 - len(values))
            rows.append(values)
        return rows

    def _fields(self, ws, values, tables, *, need_party=True):
        from aera import itemized_documents
        kind = _itemized_kind(values.get("kind"))
        if kind not in itemized_documents.KINDS:
            raise ValueError("Choose Invoice (AR) or Bill (AP).")
        accounts = _chart_accounts(ws)
        labels = _account_labels(accounts)
        line_ids = {a["account_id"] for a in accounts if a.get("account_type") in itemized_documents.LINE_ACCOUNT_TYPES[kind]}
        party_name = str(values.get("party", "") or "").strip()
        party_id = ""
        if party_name:
            wanted = itemized_documents.PARTY_KIND[kind]
            matches = [p["id"] for p in services.list_parties(ws)
                       if p.get("name") == party_name and p.get("kind") == wanted]
            if len(matches) == 1:
                party_id = matches[0]
            elif len(matches) > 1:
                raise ValueError("More than one contact has that name; rename one or choose another.")
            elif need_party:
                raise ValueError("Choose a customer for the invoice." if kind == "AR" else "Choose a vendor for the bill.")
        elif need_party:
            raise ValueError("Choose a customer for the invoice." if kind == "AR" else "Choose a vendor for the bill.")
        tax_text = str(values.get("tax_account", "") or "").strip()
        tax_id = ""
        if tax_text:
            matches = sorted({a["account_id"] for a in accounts
                              if a.get("account_type") in itemized_documents.TAX_ACCOUNT_TYPES
                              and (labels[a["account_id"]] == tax_text or a.get("name") == tax_text)})
            if len(matches) != 1:
                raise ValueError("Choose the tax account from the list.")
            tax_id = matches[0]
        lines = []
        number = 0
        for row in self._line_rows(tables.get("lines", [])):
            if not any(row):
                continue
            number += 1
            description, quantity, unit_price, account_text, taxable_text, item_id = row
            if not description:
                raise ValueError(f"Line {number}: enter a description.")
            matches = sorted({a["account_id"] for a in accounts if a["account_id"] in line_ids
                              and (labels[a["account_id"]] == account_text or a.get("name") == account_text)})
            if len(matches) != 1:
                want = "income" if kind == "AR" else "expense"
                raise ValueError(f"Line {number}: type one {want} account name from the Chart accounts table in the "
                                 "Account column.")
            taxable_low = taxable_text.lower()
            if taxable_low in ("yes", "true", "1", "y"):
                taxable = True
            elif taxable_low in ("", "no", "false", "0", "n"):
                taxable = False
            else:
                raise ValueError(f"Line {number}: Taxable must be Yes or No.")
            lines.append({"description": description, "quantity": quantity, "unit_price": unit_price,
                          "account_id": matches[0], "account_name": labels.get(matches[0], ""),
                          "item_id": item_id, "taxable": taxable})
        return {"kind": kind, "party_id": party_id, "document_number": str(values.get("document_number", "") or "").strip(),
                "posted_on": str(values.get("date", "") or "").strip(),
                "due_date": str(values.get("due_date", "") or "").strip(),
                "terms": str(values.get("terms", "") or "").strip(),
                "discount": str(values.get("discount", "") or "0.00").strip(),
                "tax_rate": str(values.get("tax_rate", "") or "0").strip(), "tax_account": tax_id,
                "memo": str(values.get("memo", "") or "").strip(), "class_name": "", "project": "", "location": "",
                "lines": lines}

    def _saved_lines(self, ws, lines):
        labels = _account_labels(_chart_accounts(ws))
        out = []
        for line in lines or []:
            account_name = line.get("account_name") or labels.get(line.get("account_id", ""), line.get("account_id", ""))
            out.append([str(line.get("description", "")), str(line.get("quantity", "")), str(line.get("unit_price", "")),
                        str(account_name), "Yes" if line.get("taxable") else "No", str(line.get("item_id", ""))])
        return out

    @staticmethod
    def _party_name(ws, party_id):
        return next((p.get("name", "") for p in services.list_parties(ws) if p.get("id") == party_id), "")

    def _values_from(self, ws, data, *, draft=False):
        labels = _account_labels(_chart_accounts(ws))
        tax_label = labels.get(data.get("tax_account", ""), "")
        kind_label = "Invoice (AR)" if data.get("kind") == "AR" else "Bill (AP)"
        values = {
            "kind": kind_label, "party": self._party_name(ws, data.get("party_id") if draft else data.get("party")),
            "document_number": data.get("document_number", ""), "date": data.get("posted_on", ""),
            "due_date": data.get("due_date", ""), "terms": data.get("terms", ""),
            "discount": data.get("discount", "0.00"), "tax_rate": data.get("tax_rate", "0"),
            "tax_account": tax_label, "memo": data.get("memo", ""),
            "draft_id": data.get("draft_id", "") if draft else "", "doc_id": "" if draft else data.get("id", ""),
            "void_reason": "", "void_date": _today(),
        }
        lines = data.get("lines") if draft else (data.get("details") or {}).get("lines", [])
        return values, self._saved_lines(ws, lines)

    def _result_tables(self, ws, lines_rows):
        return {"lines": self._line_rows(lines_rows), "drafts": self._draft_rows(ws), "docs": self._doc_rows(ws),
                "voided": self._voided_rows(ws)}

    def run(self, ws, action, values, tables, user):
        from aera import itemized_documents
        store = CompanyStore(ws.path)
        incoming = tables.get("lines", [])
        if action == "preview":
            fields = self._fields(ws, values, tables, need_party=False)
            numbers = itemized_documents.preview(fields)
            results = _table("results", "Document preview",
                             ("Line", "Description", "Qty", "Unit price", "Amount", "Discount share", "Net amount",
                              "Taxable", "Inventory item"),
                             [(i, line["description"], line["quantity"], line["unit_price"], line["amount"],
                               line["discount_share"], line["net_amount"], "Yes" if line["taxable"] else "No",
                               line["item_id"]) for i, line in enumerate(numbers["lines"], 1)])
            return Result(results=results,
                          message=f"Subtotal {numbers['subtotal']}, discount {numbers['discount']}, tax {numbers['tax']} "
                                  f"({numbers['tax_rate']}%), total {numbers['total']}. Nothing was saved.")
        if action == "open_draft":
            draft_id = str(values.get("row", "")).strip()
            if not draft_id:
                raise ValueError("Select a draft first.")
            values_out, lines = self._values_from(ws, itemized_documents.get_draft(store, draft_id), draft=True)
            return Result(values=values_out, tables=self._result_tables(ws, lines),
                          message=f"Draft {draft_id} loaded. Edit it, then press Save draft or Approve or save changes.")
        if action == "open_doc":
            doc_id = str(values.get("row", "")).strip()
            if not doc_id:
                raise ValueError("Select a document first.")
            row = itemized_documents.get_itemized(store, doc_id)
            if row is None:
                raise ValueError("That document is not an itemized invoice or bill.")
            data = dict(row.get("details") or {})
            data.update({"id": row["id"], "kind": row["kind"], "party": row["party"], "posted_on": row["posted_on"]})
            values_out, lines = self._values_from(ws, data, draft=False)
            editable, reason = itemized_documents.editable_reason(store, doc_id)
            message = f"Document {doc_id} loaded."
            if not editable:
                message += f" {reason} You can still view it, or post it from the documents table."
            return Result(values=values_out, tables=self._result_tables(ws, lines), message=message)
        if action == "save_draft":
            fields = self._fields(ws, values, tables)
            draft_id = str(values.get("draft_id", "") or "").strip() or None
            new_id = itemized_documents.save_draft(store, fields, draft_id=draft_id)
            return Result(values={"draft_id": new_id, "doc_id": ""}, tables=self._result_tables(ws, incoming),
                          message=f"Draft {new_id} saved. It is not in balances or the ledger.")
        if action == "drop_draft":
            draft_id = str(values.get("row", "")).strip()
            if not draft_id:
                raise ValueError("Select a draft first.")
            itemized_documents.drop_draft(store, draft_id)
            clear = {"draft_id": ""} if str(values.get("draft_id", "")).strip() == draft_id else {}
            return Result(values=clear, tables=self._result_tables(ws, incoming),
                          message=f"Draft {draft_id} dropped. Nothing entered balances.")
        if action == "approve":
            fields = self._fields(ws, values, tables)
            draft_id = str(values.get("draft_id", "") or "").strip() or None
            doc_id = str(values.get("doc_id", "") or "").strip() or None
            target = itemized_documents.approve_document(store, fields, draft_id=draft_id, doc_id=doc_id)
            message = (f"Saved changes to {target}. It is ready to post." if doc_id else
                       f"Approved {target}. It is ready to post; not yet in the ledger.")
            return Result(values={"doc_id": target, "draft_id": ""}, tables=self._result_tables(ws, incoming),
                          message=message)
        if action == "void":
            doc_id = str(values.get("row", "")).strip()
            if not doc_id:
                raise ValueError("Select a document first.")
            reason = str(values.get("void_reason", "") or "").strip()
            if not reason:
                raise ValueError("Enter a reason to void the document. Nothing was changed.")
            itemized_documents.void_document(store, doc_id, reason, on=str(values.get("void_date", "") or "").strip(),
                                             service=ws.service, actor=user or "aera-web")
            clear = {"doc_id": ""} if str(values.get("doc_id", "")).strip() == doc_id else {}
            return Result(values=clear, tables=self._result_tables(ws, incoming),
                          message=f"{doc_id} voided before posting. Nothing is in the ledger.")
        if action == "reverse":
            doc_id = str(values.get("row", "")).strip()
            if not doc_id:
                raise ValueError("Select a posted item-linked document first.")
            reason = str(values.get("void_reason", "") or "").strip()
            if not reason:
                raise ValueError("Enter a reason to reverse the document. Nothing was changed.")
            record = itemized_documents.void_document(
                store, doc_id, reason, on=str(values.get("void_date", "") or "").strip(),
                service=ws.service, actor=user or "aera-web")
            clear = {"doc_id": ""} if str(values.get("doc_id", "")).strip() == doc_id else {}
            return Result(values=clear, tables=self._result_tables(ws, incoming),
                          message=f"{doc_id} reversed in the ledger and its stock movements were reversed."
                                  + (f" Reversal {record.get('reversal')}" if isinstance(record, dict) and record.get("reversal") else ""))
        if action == "return":
            doc_id = str(values.get("row", "")).strip()
            if not doc_id:
                raise ValueError("Select a posted itemized document first.")
            amount = str(values.get("credit_amount", "") or "").strip()
            if not amount:
                raise ValueError("Enter the credit note amount.")
            mode = str(values.get("return_mode", "")).strip()
            if mode.startswith("Price-only"):
                returns = []
            elif mode.startswith("Return selected"):
                returns = []
                for row in tables.get("returns", []):
                    cells = [str(v or "").strip() for v in list(row) + ["", ""]][:2]
                    if not any(cells):
                        continue
                    if not cells[0] or not cells[1]:
                        raise ValueError("Each stock return line needs a line number and a quantity.")
                    try:
                        line_index = int(cells[0])
                    except ValueError:
                        raise ValueError(f"Stock return line {cells[0]!r} must be a whole line number.") from None
                    returns.append({"line_index": line_index, "quantity": cells[1]})
                if not returns:
                    raise ValueError("Enter at least one line number and quantity to return, or choose another return mode.")
            else:
                returns = None
            credit_id = itemized_documents.credit_with_returns(
                ws.service, ws.path, doc_id, amount, str(values.get("credit_date", "") or "").strip(),
                returns, actor=user or "aera-web")
            return Result(tables=self._result_tables(ws, incoming),
                          message=f"Credit note {credit_id} is in the ledger"
                                  + (" with stock returned." if returns != [] else " without a stock movement."))
        if action == "post":
            doc_id = str(values.get("row", "")).strip()
            if not doc_id:
                raise ValueError("Select an itemized document first.")
            services.post_document(ws, doc_id, actor=user)
            return Result(tables=self._result_tables(ws, incoming),
                          message=f"{doc_id} is in the ledger. Posting the same document again does not post a second time.")
        return super().run(ws, action, values, tables, user)


class StateReturns(Screen):
    key, title, view = "statereturns", "State unemployment returns (TX, MS)", "payroll"
    hint = ("Quarterly unemployment return worksheets for Texas (TWC Form C-3) and Mississippi (MDES Form UI-2 and "
            "UI-3), built from approved pay runs. Worksheets only: not an e-file and not an official form. Verify every "
            "figure with the agency before filing. Employee Social Security numbers are not stored. Enter the "
            "employer's assigned contribution rate.")

    def fields(self, ws):
        return [_field("state", "State and form", "Texas - TWC Form C-3",
                       ["Texas - TWC Form C-3", "Mississippi - MDES Form UI-2/UI-3"]),
                _field("quarter", "Quarter", "1", ["1", "2", "3", "4"]),
                _field("year", "Tax year", _today()[:4]),
                _field("rate", "Employer UI contribution rate %"),
                _field("training", "Mississippi training rate % (enter 0 if none)")]

    def tables(self, ws):
        return [_table("employees", "Employee wages in this return",
                       ("Employee ID", "Employee name", "UI wages this quarter", "Wages in earlier quarters",
                        "Taxable wages", "Wages over the base"), [])]

    def actions(self, ws):
        return [_action("preview", "Build worksheet", "payroll"), _action("pdf", "Save worksheet PDF", "payroll")]

    def run(self, ws, action, values, tables, user):
        from aera import state_returns
        from aera.payroll_run_store import load_pay_runs
        if action not in ("preview", "pdf"):
            return super().run(ws, action, values, tables, user)
        state = "MS" if str(values.get("state", "")).strip().lower().startswith("miss") else "TX"
        try:
            year = int(str(values.get("year", "")).strip())
            quarter = int(str(values.get("quarter", "")).strip())
        except ValueError:
            raise ValueError("Tax year and quarter must be whole numbers.") from None
        training = str(values.get("training", "") or "").strip() if state == "MS" else None
        result = state_returns.build_return(load_pay_runs(CompanyStore(ws.path)), state, year, quarter,
                                            str(values.get("rate", "") or ""), training if state == "MS" else None)
        lines = list(state_returns.worksheet_lines(result))
        employees = [state_returns.employee_row(e) for e in result.employees]
        check = ("Reconciles with payroll SUTA." if result.reconciled else
                 f"Does not reconcile with payroll SUTA; difference {state_returns.signed_money(result.payroll_difference)}.")
        message = (f"{result.form_short} {result.period_label} worksheet. Total due "
                   f"{state_returns.money(result.total_due)}. {check} Not an e-file.")
        if result.warnings:
            message += " Read the Check before filing rows."
        answer = Result(results=_table("results", "Worksheet lines", ("Line", "Value"), lines),
                        tables={"employees": [list(row) for row in employees]}, message=message)
        if action == "pdf":
            answer["file"] = _file(f"state-return-{state}-{year}-Q{quarter}.pdf",
                                   state_returns.pdf_bytes(result, company_name=ws.name if ws is not None else ""))
        return answer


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
                _field("timing", "Paid", "arrears", ["arrears", "advance"]), _field("approved_by", "Treatment approved by"),
                _field("effective_period", "Completed months before the change"),
                _field("new_payments", "New monthly payments after those months (comma separated)"),
                _field("new_rate", "Modified annual discount rate %"), _field("reason", "Reason for change"),
                _field("after_period", "Terminate after month"), _field("penalty", "Termination penalty", "0"),
                _field("journal", "Other lease journal to post (e.g. remeasurement:2 or termination)"),
                _field("class_term", "Classify: term (months)"), _field("class_life", "Classify: economic life (months)"),
                _field("class_pv", "Classify: present value of payments"), _field("class_fair", "Classify: fair value"),
                _field("class_rule", "Classify: rule reference"),
                _field("class_term_threshold", "Classify: term threshold (fraction)"),
                _field("class_pv_threshold", "Classify: present-value threshold (fraction)"),
                _field("class_transfer", "Classify: ownership transfers", "No", ["No", "Yes"]),
                _field("class_purchase", "Classify: purchase option certain", "No", ["No", "Yes"])]

    def tables(self, ws):
        rows = []
        changes = []
        for lease in services.list_leases(ws):
            rows += [(f"{lease.lease_id}:{r['period']}", r["due_date"].isoformat(), r["payment"], r["interest"],
                      r["lease_cost"], r["liability"], r["right_of_use"], r["paid_on"] or "",
                      ", ".join(k for k, done in (("payment", r["payment_posted"]), ("cost", r["cost_posted"])) if done))
                     for r in services.lease_schedule(ws, lease.lease_id)]
            payload = lease.to_payload()
            changes.append((lease.lease_id, "Original terms", payload["commencement"],
                            f"{len(payload['payments'])} month(s), paid in {payload['timing']}",
                            payload.get("source_id", "")))
            for change in lease.modifications:
                changes.append((lease.lease_id, "Modification", change["effective_on"].isoformat(),
                                f"after month {change['from_period']}: " + " / ".join(change["payments"]),
                                f"{change['reason']} (approved by {change['approved_by']})"))
            for paid in lease.payments_made():
                changes.append((lease.lease_id, "Payment", paid["paid_on"],
                                f"month {paid['period']}: {paid['amount']}", paid.get("source_id", "")))
            ended = lease.termination
            if ended is not None:
                changes.append((lease.lease_id, "Termination", ended["terminated_on"].isoformat(),
                                f"after month {ended['after_period']}; penalty {ended['penalty']}; "
                                f"gain or loss {ended['gain_or_loss']}", ended["reason"]))
        return [_table("months", "Lease months", ("Month", "Due", "Payment", "Interest", "Lease cost", "Liability",
                                                  "Right of use", "Paid", "In the books"), rows),
                _table("changes", "Lease changes and payments", ("Lease", "Change", "When", "Details",
                                                                 "Source or reason"), changes)]

    def actions(self, ws):
        return [_action("new", "Save new lease", "records"),
                _action("modify", "Modify remaining payments", "records"),
                _action("terminate", "Terminate lease", "records"),
                _action("classify", "Classify a lease (no save)"),
                _action("pay", "Record selected month's payment", "records", pick="months"),
                _action("commencement", "Post commencement", "post", True),
                _action("payment", "Post selected payment entry", "post", True, pick="months"),
                _action("cost", "Post selected month's cost", "post", True, pick="months"),
                _action("postjournal", "Post another lease journal (by field)", "post", True),
                _action("booktax", "Show book vs tax worksheet"),
                _action("tieout", "Tie out selected month", "view", pick="months")]

    def run(self, ws, action, values, tables, user):
        from aera.lease_accounting import LeaseAccounting
        lease_id, _, month = str(values.get("row", "")).rpartition(":")
        accounts = {key: _account_id(ws, values.get(key, ""), label.lower()) for key, label, _k in LEASE_ACCOUNT_FIELDS}
        if action == "modify":
            lease = str(values.get("lease", "")).strip() or lease_id
            try:
                period = int(str(values.get("effective_period", "")).strip())
            except ValueError:
                raise ValueError("Completed months before the change must be a whole number.") from None
            payments = tuple(part.strip() for part in
                             str(values.get("new_payments", "")).replace("/", ",").split(",") if part.strip())
            if not payments:
                raise ValueError("Enter the new monthly payment after those months.")
            services.modify_lease(ws, lease, effective_period=period, payments=payments,
                                  annual_rate_percent=str(values.get("new_rate", "") or "").strip() or None,
                                  source_id=values.get("source", ""), reason=values.get("reason", ""),
                                  approved_by=values.get("approved_by", ""))
            return Result(message=f"Lease {lease} is modified from month {period + 1}. Post its remeasurement "
                                  "journal to put the change in the books.")
        if action == "terminate":
            lease = str(values.get("lease", "")).strip() or lease_id
            try:
                after = int(str(values.get("after_period", "")).strip())
            except ValueError:
                raise ValueError("Termination month must be a whole number.") from None
            services.terminate_lease(ws, lease, after_period=after, penalty=values.get("penalty") or "0",
                                     source_id=values.get("source", ""), reason=values.get("reason", ""))
            return Result(message=f"Lease {lease} is terminated after month {after}. Post its termination journal "
                                  "to put it in the books.")
        if action == "postjournal":
            lease = str(values.get("lease", "")).strip() or lease_id
            journal = str(values.get("journal", "")).strip()
            if not journal:
                raise ValueError("Enter the lease journal to post, such as termination or remeasurement:2.")
            services.post_lease_entry(ws, lease, journal, accounts)
            return Result(message=f"Lease journal {journal} is in the books.")
        if action == "booktax":
            from aera.lease_accounting import book_tax_worksheet
            lease = next((l for l in services.list_leases(ws)
                          if l.lease_id == (str(values.get("lease", "")).strip() or lease_id)), None)
            if lease is None:
                raise ValueError("Choose a lease first.")
            rows = [(r["period"], r["due_date"].isoformat(), r["book_cost"], r["cash_rent"], r["difference"],
                     r["cumulative_difference"]) for r in book_tax_worksheet(lease)]
            return Result(results=_table("results", "Book vs tax lease worksheet",
                                         ("Month", "Due", "Book lease cost", "Cash rent", "Difference",
                                          "Cumulative difference"), rows),
                          message="Worksheet only; nothing is posted and tax treatment is not decided.")
        if action == "classify":
            from decimal import Decimal as _Decimal, InvalidOperation
            from aera.leases import LeaseInputs, LeaseRules, classify_lease
            try:
                inputs = LeaseInputs(str(values.get("new_id", "lease")).strip() or "lease",
                                     int(str(values.get("class_term", "")).strip()),
                                     int(str(values.get("class_life", "")).strip()),
                                     _Decimal(str(values.get("class_pv", "")).strip()),
                                     _Decimal(str(values.get("class_fair", "")).strip()),
                                     values.get("class_transfer") == "Yes", values.get("class_purchase") == "Yes")
                rules = LeaseRules(str(values.get("class_rule", "")).strip(),
                                   _Decimal(str(values.get("class_term_threshold", "")).strip()),
                                   _Decimal(str(values.get("class_pv_threshold", "")).strip()))
                result = classify_lease(inputs, rules)
            except (ValueError, InvalidOperation) as error:
                raise ValueError(f"Not classified: {error}") from None
            criteria = ", ".join(result.criteria_met) if result.criteria_met else "none"
            text = (f"{result.classification.capitalize()} lease under {result.rule_reference}. "
                    f"Criteria met: {criteria}.")
            if result.classification == "finance":
                text += " Aera does not compute finance lease accounting and will not save it as supported."
            return Result(message=text)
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
                _field("basis", "Tax basis (optional; empty = book cost basis)"),
                _field("year", "Report year", _today()[:4]),
                _field("book_life", "Book useful life (years) for book vs tax"),
                _field("book_salvage", "Book salvage value", "0")]

    def actions(self, ws):
        return [_action("save", "Save for this asset", "records"),
                _action("delete", "Delete saved attribute", "records"),
                _action("report", "Show the report"), _action("booktax", "Show book vs tax")]

    def run(self, ws, action, values, tables, user):
        from decimal import Decimal
        from aera.tax_depreciation import TaxAttribute
        if action == "save":
            years = values.get("years", "")
            basis_text = str(values.get("basis", "") or "").strip()
            services.save_tax_attribute(ws, TaxAttribute(
                values.get("asset", ""), str(values.get("jurisdiction", "")).strip(), values.get("method", ""),
                str(values.get("source", "")).strip(),
                (years if years == "27.5" else int(years)) if values.get("method") == "MACRS" else None,
                values.get("convention", ""), Decimal(values.get("section_179") or "0"),
                Decimal(values.get("bonus") or "0"), Decimal(basis_text) if basis_text else None,
                str(values.get("disposed_on", "")).strip()))
            return Result(message="Saved.")
        if action == "delete":
            services.delete_tax_attribute(ws, values.get("asset", ""), str(values.get("jurisdiction", "")).strip())
            return Result(message="Deleted.")
        if action == "booktax":
            from datetime import date as _date
            from decimal import InvalidOperation
            from aera.depreciation import straight_line_schedule
            from aera.tax_depreciation import asset_tax_years
            assets = services.list_assets(ws)
            asset = next((a for a in assets if a.asset_id == values.get("asset", "")), None)
            if asset is None:
                return Result(message="Choose a depreciable asset first.")
            jurisdiction = str(values.get("jurisdiction", "")).strip()
            attributes = services.list_tax_attributes(ws)
            attribute = next((a for a in attributes
                              if a.asset_id == asset.asset_id and a.jurisdiction == jurisdiction), None)
            if attribute is None:
                return Result(message="Save the tax attribute for this asset and return first.")
            placed_year = _date.fromisoformat(asset.placed_in_service).year
            try:
                life = int(str(values.get("book_life", "")).strip())
            except ValueError:
                return Result(message="No book schedule: enter the book useful life in whole years.")
            try:
                if asset.business_basis <= 0:
                    raise ValueError("The asset has no positive business basis.")
                if life <= 0:
                    raise ValueError("The book useful life must be a whole number above zero.")
                salvage = Decimal(str(values.get("book_salvage", "") or "0").strip())
                disposed_in = None
                if attribute.disposed_on:
                    disposal_year = _date.fromisoformat(attribute.disposed_on).year
                    if disposal_year < placed_year:
                        raise ValueError("The disposal date is before the asset was placed in service.")
                    disposed_in = disposal_year - placed_year + 1
                book_rows = straight_line_schedule(asset.business_basis, salvage, life, disposed_in_year=disposed_in)
            except (ValueError, InvalidOperation) as error:
                return Result(message=f"No book schedule: {error}")
            tax = asset_tax_years(asset, attribute, attributes, assets)
            if tax["missing"]:
                return Result(message=f"No tax schedule: {tax['missing']}")
            book = {placed_year + index: row.amount for index, row in enumerate(book_rows)}
            tax_by_year = {row["tax_year"]: row for row in tax["years"]}
            if not tax_by_year:
                return Result(message="No tax schedule: the attribute has no tax years.")
            last_tax_year = max(tax_by_year)
            rows = []
            for year in sorted(set(book) | set(tax_by_year)):
                book_amount = book.get(year, Decimal("0.00"))
                tax_row = tax_by_year.get(year)
                if tax_row is None:
                    rows.append((year, f"{book_amount:,.2f}", "0.00", f"{-book_amount:,.2f}",
                                 "After the tax recovery period."))
                elif tax_row["amount"] is None:
                    rows.append((year, f"{book_amount:,.2f}", "Missing", "", tax_row["note"]))
                else:
                    tax_amount = tax_row["amount"]
                    rows.append((year, f"{book_amount:,.2f}", f"{tax_amount:,.2f}",
                                 f"{tax_amount - book_amount:,.2f}", tax_row["note"]))
            return Result(results=_table("results", "Book vs tax depreciation",
                                         ("Year", "Book straight-line", "Tax MACRS", "Tax minus book", "Note"), rows),
                          message=f"Book vs tax worksheet for {asset.asset_id} ({jurisdiction}) through "
                                  f"{last_tax_year}. Nothing is posted.")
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
        return [_action("preview", "Preview property split"),
                _action("property", "Save property purchase", "records"),
                _action("market", "Record market value", "records"), _action("repair", "Check repair")]

    def run(self, ws, action, values, tables, user):
        from aera.assets import PROPERTY_FIELDS, REPAIR_QUESTIONS, repair_text, split_purchase_price
        if action == "preview":
            entered = {k: str(values.get(k, "")).strip() for k, _l, _d in PROPERTY_FIELDS}
            if not entered.get("allocation_basis"):
                raise ValueError("Say what the land and building values come from, such as the county assessment.")
            land_cost, building_cost = split_purchase_price(entered["total_cost"], entered["land_value"],
                                                            entered["building_value"])
            return Result(message=(f"Building {entered['building_id']}: {building_cost:,.2f}, depreciable. "
                                   f"Land {entered['land_id']}: {land_cost:,.2f}, not depreciated. "
                                   f"Values come from: {entered['allocation_basis']}. Nothing is saved or posted."))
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


class Vehicles(Screen):
    key, title, view = "vehicles", "Vehicle records, evidence and reports", "view"
    hint = ("Keep vehicles, trips, attached evidence (receipts, logs, photos) and actual expenses in the company "
            "file. Evidence is hashed and checked. Compare mileage and actual methods, claim one per vehicle-year, "
            "tie actual expenses to posted lines, and export the annual CSV or PDF. A claim can never be changed "
            "or doubled.")

    def fields(self, ws):
        from aera import vehicle_records as vr
        store = CompanyStore(ws.path)
        vehicles = [v["vehicle_id"] for v in vr.list_vehicles(store)]
        trips = [t["trip_id"] for t in vr.list_trips(store)]
        accounts = _account_labels(_chart_accounts(ws))
        account_names = [accounts[a["account_id"]] for a in _chart_accounts(ws)
                         if a.get("account_type") in ("EXPENSE", "ASSET", "LIABILITY", "BANK", "CREDIT")]
        out = [_field("vehicle_id", "New vehicle ID"), _field("description", "Vehicle description"),
                _field("trip_id", "New trip ID"), _field("trip_vehicle", "Trip vehicle", vehicles[0] if vehicles else "", vehicles),
                _field("trip_date", "Trip date (YYYY-MM-DD)", _today()), _field("miles", "Trip miles"),
                _field("purpose", "Purpose", "business", ["business", "commuting", "personal", "other"]),
                _field("odometer_start", "Trip odometer start"), _field("odometer_end", "Trip odometer end"),
                _field("evidence_file", "Evidence file", ""),
                _field("evidence_file_name", "Evidence file name"),
                _field("evidence_kind", "Evidence kind", "receipt",
                       ["receipt", "fuel_receipt", "maintenance_invoice", "repair_invoice", "insurance",
                        "registration", "odometer_photo", "trip_log", "other"]),
                _field("evidence_vehicle", "Evidence vehicle (optional)", "", ["", *vehicles]),
                _field("evidence_trip", "Evidence trip (optional)", "", ["", *trips]),
                _field("evidence_year", "Evidence year (optional)"),
                _field("expense_vehicle", "Expense vehicle", vehicles[0] if vehicles else "", vehicles),
                _field("expense_date", "Expense date (YYYY-MM-DD)", _today()), _field("expense_amount", "Expense amount"),
                _field("expense_account", "Expense account (name)", "", account_names),
                _field("expense_description", "Expense description"),
                _field("expense_posting_id", "Linked posting/split ID (optional)"),
                _field("year", "Report / claim year", _today()[:4]),
                _field("year_vehicle", "Report / claim vehicle", vehicles[0] if vehicles else "", vehicles),
                _field("year_odometer_start", "Year odometer start"), _field("year_odometer_end", "Year odometer end"),
                _field("rate", "Mileage rate per mile"), _field("rate_source", "Mileage rate source"),
                _field("claim_source", "Actual-expense claim source"),
                _field("require_evidence", "Require evidence", "Yes", ["Yes", "No"])]
        out[9]["type"] = "file"
        return out

    def tables(self, ws):
        from aera import vehicle_records as vr
        store = CompanyStore(ws.path)
        return [_table("vehicles", "Vehicles", ("Vehicle", "Description"),
                       [(v["vehicle_id"], v["description"]) for v in vr.list_vehicles(store)]),
                _table("trips", "Trips", ("Trip", "Vehicle", "Date", "Miles", "Purpose", "Odometer start", "Odometer end"),
                       [(t["trip_id"], t["vehicle_id"], t["trip_date"], t["miles"], t["purpose"],
                         t["odometer_start"], t["odometer_end"]) for t in vr.list_trips(store)]),
                _table("evidence", "Evidence (hashes verified on read)",
                       ("Evidence", "File", "Kind", "Bytes", "SHA-256", "Vehicle", "Trip", "Year"),
                       [(e["evidence_id"], e["file_name"], e["kind"], e["size"], e["sha256"], e.get("vehicle_id") or "",
                         e.get("trip_id") or "", e.get("year") or "") for e in vr.list_evidence(store)]),
                _table("expenses", "Actual vehicle expenses",
                       ("Expense", "Vehicle", "Date", "Amount", "Account", "Description", "Posting link"),
                       [(e["expense_id"], e["vehicle_id"], e["expense_date"], e["amount"], e["account"],
                         e.get("description", ""), e.get("posting_id") or "") for e in vr.list_expenses(store)]),
                _table("claims", "Deduction claims (one method per vehicle-year)",
                       ("Claim", "Vehicle", "Year", "Method", "Amount", "Source", "Evidence IDs"),
                       [(c["claim_id"], c["vehicle_id"], c["year"], c["method"], c["amount"], c["source"],
                         ", ".join(c.get("evidence_ids", []))) for c in vr.list_claims(store)])]

    def actions(self, ws):
        return [_action("add_vehicle", "Save vehicle", "records"),
                _action("add_trip", "Save trip", "records"),
                _action("add_evidence", "Upload evidence", "records"),
                _action("verify_evidence", "Verify all evidence hashes", "view"),
                _action("add_expense", "Save actual expense", "records"),
                _action("compare", "Compare mileage and actual", "view"),
                _action("claim_mileage", "Claim mileage method", "records"),
                _action("claim_actual", "Claim actual-expense method", "records"),
                _action("tieout", "Tie expenses to ledger", "view"),
                _action("export_csv", "Export annual report CSV", "export"),
                _action("export_pdf", "Export annual report PDF", "export")]

    @staticmethod
    def _account_id(ws, name):
        labels = _account_labels(_chart_accounts(ws))
        wanted = str(name or "").strip()
        found = sorted({aid for aid, label in labels.items() if label == wanted})
        if len(found) != 1:
            raise ValueError("Choose the expense account from the list.")
        return found[0]

    def _year_args(self, values):
        year = _optional_int(values.get("year"), "Report year")
        if year is None:
            raise ValueError("Enter the report / claim year, such as 2026.")
        vehicle = str(values.get("year_vehicle", "") or "").strip()
        if not vehicle:
            raise ValueError("Choose the vehicle for the report or claim.")
        return (vehicle, year, values.get("year_odometer_start"), values.get("year_odometer_end"),
                values.get("rate"), values.get("rate_source"))

    def run(self, ws, action, values, tables, user):
        from aera import vehicle_records as vr
        from aera.postings import read_postings
        store = CompanyStore(ws.path)
        if action == "add_vehicle":
            saved = vr.add_vehicle(store, values.get("vehicle_id", ""), values.get("description", ""))
            return Result(message=f"Saved vehicle {saved['vehicle_id']}.")
        if action == "add_trip":
            saved = vr.add_trip(store, values.get("trip_id", ""), values.get("trip_vehicle", ""),
                                values.get("trip_date", ""), values.get("miles", ""), values.get("purpose", ""),
                                values.get("odometer_start", ""), values.get("odometer_end", ""))
            return Result(message=f"Saved trip {saved['trip_id']}.")
        if action == "add_evidence":
            data = _decode_b64(values.get("evidence_file", ""), "evidence file")
            file_name = str(values.get("evidence_file_name", "") or "evidence").strip()
            saved = vr.add_evidence(store, file_name, data, str(values.get("evidence_kind", "")).strip(),
                                    vehicle_id=str(values.get("evidence_vehicle", "") or "").strip() or None,
                                    trip_id=str(values.get("evidence_trip", "") or "").strip() or None,
                                    year=_optional_int(values.get("evidence_year"), "Evidence year"),
                                    added_by=user or "aera-web")
            return Result(message=f"Saved evidence {saved['evidence_id']} with SHA-256 {saved['sha256']}.")
        if action == "verify_evidence":
            count = vr.verify_all_evidence(store)
            return Result(message=f"Verified {count} evidence file(s); all hashes and sizes match.")
        if action == "add_expense":
            saved = vr.add_expense(store, values.get("expense_vehicle", ""), values.get("expense_date", ""),
                                   values.get("expense_amount", ""), self._account_id(ws, values.get("expense_account", "")),
                                   values.get("expense_description", ""),
                                   posting_id=str(values.get("expense_posting_id", "") or "").strip() or None)
            return Result(message=f"Saved expense {saved['expense_id']}. It is deducted only at claim time.")
        require = _yes(values.get("require_evidence", "Yes"))
        if action == "compare":
            vehicle, year, start, end, rate, source = self._year_args(values)
            result = vr.compare_deductions(store, vehicle, year, start, end, rate, source,
                                           require_evidence=require)
            rows = [("Business miles", f"{result['business_miles']:,}"), ("Business use %", f"{result['business_use_pct']}%"),
                    ("Actual expenses", f"{result['total_expenses']:.2f}"), ("Mileage amount", f"{result['mileage_amount']:.2f}"),
                    ("Actual method amount", f"{result['actual_amount']:.2f}"), ("Difference (actual - mileage)", f"{result['difference']:.2f}"),
                    ("Higher", result["higher"]), ("Claimed method", result.get("claimed_method") or "none yet"),
                    ("Evidence IDs", ", ".join(result["evidence_ids"]) or "none")]
            return Result(results=_table("results", "Mileage vs actual", ("Item", "Value"), rows),
                          message="Comparison only; no method was claimed and nothing was posted.")
        if action == "claim_mileage":
            vehicle, year, start, end, rate, source = self._year_args(values)
            saved = vr.claim_mileage(store, vehicle, year, start, end, rate, source, require_evidence=require)
            return Result(message=f"Claimed mileage method for {saved['vehicle_id']} {saved['year']}: {saved['amount']}.")
        if action == "claim_actual":
            vehicle, year, start, end, _rate, _source = self._year_args(values)
            saved = vr.claim_actual(store, vehicle, year, start, end, values.get("claim_source", ""),
                                    require_evidence=require, require_tied=True, postings=read_postings(store))
            return Result(message=f"Claimed actual-expense method for {saved['vehicle_id']} {saved['year']}: {saved['amount']}.")
        if action == "tieout":
            vehicle, year, *_ = self._year_args(values)
            result = vr.ledger_tie_out(store, vehicle, year, postings=read_postings(store))
            rows = [("Recorded expenses", f"{result['recorded_total']:.2f}"), ("Matched ledger", f"{result['ledger_total']:.2f}"),
                    ("Difference", f"{result['difference']:.2f}"), ("Ties out", "Yes" if result["ties"] else "No"),
                    ("Unmatched expenses", len(result["unmatched_expenses"])),
                    ("Unmatched ledger lines", len(result["unmatched_ledger_lines"]))]
            return Result(results=_table("results", "Vehicle expense tie-out", ("Item", "Value"), rows),
                          message=("Actual expenses tie to the ledger." if result["ties"] else
                                   "Actual expenses do not tie to the ledger; nothing was changed."))
        if action in ("export_csv", "export_pdf"):
            vehicle, year, start, end, rate, source = self._year_args(values)
            fmt = "csv" if action == "export_csv" else "pdf"
            content = vr.export_annual_report(store, vehicle, year, start, end, rate, source, fmt=fmt,
                                              require_evidence=require)
            data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            return Result(message=f"Annual vehicle report exported ({fmt.upper()}); source evidence IDs are listed.",
                          file=_file(f"vehicle-report-{vehicle}-{year}.{fmt}", data))
        return super().run(ws, action, values, tables, user)


class StatementReview(Screen):
    key, title, view = "statementreview", "Statement review and corrections", "view"
    hint = ("Upload a PDF statement to read text-layer or OCR rows and compare them with saved bank lines. Apply a "
            "reviewed correction to an unmatched or categorised line with a reason; the audit record keeps before/after "
            "values and page evidence. A correction never changes the ledger, status or category. Matched or posted "
            "lines are refused.")

    def fields(self, ws):
        pdf = _field("statement_pdf", "Statement PDF file", "")
        pdf["type"] = "file"
        return [pdf,
                _field("year", "Statement year (for dates without one)", _today()[:4]),
                _field("page", "Page number (blank = all pages)"),
                _field("date", "Corrected date (YYYY-MM-DD; blank = keep)"),
                _field("amount", "Corrected amount (blank = keep)"),
                _field("description", "Corrected description (blank = keep)"),
                _field("reason", "Reason for correction"),
                _field("flags", "Review flags (comma separated, optional)"),
                _field("confidence", "Statement confidence 0-1 (optional)"),
                _field("statement_line_json", "Statement line evidence JSON (optional)")]

    def tables(self, ws):
        from aera import bank_review, statement_review
        store = CompanyStore(ws.path)
        book = bank_review.read_book(store)
        lines = []
        if book is not None:
            for line in book.lines:
                lines.append((line.provider_id, line.date, line.description, f"{line.amount:f}", line.status))
        history = [(r.get("review_id", ""), r.get("provider_id", ""), r.get("reviewed_at", ""), r.get("actor", ""),
                    r.get("reason", ""), f"{r.get('before', {}).get('date', '')} / {r.get('before', {}).get('amount', '')} -> "
                    f"{r.get('after', {}).get('date', '')} / {r.get('after', {}).get('amount', '')}")
                   for r in statement_review.review_history(store)]
        return [_table("bank_lines", "Saved bank lines (select one to correct)",
                       ("Line", "Date", "Description", "Amount", "Status"), lines),
                _table("history", "Correction history", ("Review", "Line", "At", "Actor", "Reason", "Date / amount change"),
                       history)]

    def actions(self, ws):
        return [_action("read", "Read statement PDF and compare", "records"),
                _action("correct", "Apply reviewed correction", "records", pick="bank_lines")]

    def run(self, ws, action, values, tables, user):
        from aera import ocr, statement_review
        store = CompanyStore(ws.path)
        if action == "read":
            data = _decode_b64(values.get("statement_pdf", ""), "statement PDF")
            try:
                year = int(str(values.get("year", "")).strip())
            except ValueError:
                raise ValueError("Statement year must be a whole number.") from None
            page_no = _optional_int(values.get("page"), "Page number")
            pages = ocr.pdf_pages(data)
            report = ocr.statement_lines_report(pages, year)
            diagnosis = statement_review.diagnose_saved(store, report, page=page_no)
            rows = []
            for row in diagnosis["rows"]:
                st = row["statement"]
                saved = row["saved"] or {}
                rows.append((row["index"] + 1, st.get("page") or "", st.get("date", ""), st.get("description", ""),
                             st.get("amount", ""), row["status"], ", ".join(row["differences"]),
                             row["matched_provider_id"] or "", saved.get("date", ""), saved.get("amount", ""),
                             ", ".join(row["unresolved"])))
            counts = diagnosis["counts"]
            message = (f"Read {counts['rows']} statement row(s): {counts['match']} match, {counts['mismatch']} differ, "
                       f"{counts['needs_review']} need review, {counts['missing_in_books']} not in the books; "
                       f"{counts['missing_from_statement']} saved line(s) not paired, {counts['unresolved_rows']} unresolved row(s). "
                       "Nothing was changed.")
            answer = Result(results=_table("results", "Statement compared with saved bank lines",
                                           ("#", "Page", "Statement date", "Description", "Amount", "Status", "Differences",
                                            "Saved line", "Saved date", "Saved amount", "Flags"), rows),
                            message=message)
            if diagnosis["unresolved_rows"]:
                answer["results"]["rows"].extend([("", u.get("page") or "", "", f"UNRESOLVED: {u.get('text', '')}", "",
                                                    "unresolved", u.get("reason", ""), "", "", "",
                                                    ", ".join(u.get("flags", []))) for u in diagnosis["unresolved_rows"]])
            return answer
        if action == "correct":
            provider_id = str(values.get("row", "") or "").strip()
            if not provider_id:
                raise ValueError("Select a saved bank line first.")
            reason = str(values.get("reason", "") or "").strip()
            if not reason:
                raise ValueError("Enter a reason for the correction.")
            date_value = str(values.get("date", "") or "").strip() or None
            amount_value = str(values.get("amount", "") or "").strip() or None
            description_value = str(values.get("description", "") or "").strip() or None
            if date_value is None and amount_value is None and description_value is None:
                raise ValueError("Give a corrected date, amount or description.")
            statement_line = None
            raw_line = str(values.get("statement_line_json", "") or "").strip()
            if raw_line:
                try:
                    statement_line = json.loads(raw_line)
                except ValueError:
                    raise ValueError("Statement line evidence must be valid JSON.") from None
                if not isinstance(statement_line, dict):
                    raise ValueError("Statement line evidence must be a JSON object.")
            flags = [part.strip() for part in str(values.get("flags", "") or "").split(",") if part.strip()]
            result = statement_review.apply_reviewed_correction(
                store, provider_id, date=date_value, amount=amount_value, description=description_value,
                actor=user or "aera-web", reason=reason, page=_optional_int(values.get("page"), "Page number"),
                statement_line=statement_line, flags=flags, confidence=str(values.get("confidence", "") or "").strip() or None)
            line = result["line"]
            return Result(message=f"Corrected bank line {provider_id}: date {line['date']}, amount {line['amount']}, "
                                  f"description {line['description']!r}. Ledger, status and category are unchanged. "
                                  f"Audit record {result['review']['review_id']} saved.")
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
    ItemizedDocs(), StateReturns(), LoanTools(), Leases(), TaxDepreciation(), AssetTools(), BankImports(), EntryTags(),
    CheckLayout(), CheckDesigner(), PositivePayProfiles(), Vehicles(), StatementReview())}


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
