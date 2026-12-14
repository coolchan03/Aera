"""Small JSON command-line workflow for synthetic foundation companies."""
import argparse
from dataclasses import asdict
from datetime import date
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from .company import CompanyService, command_from_dict, company_path, list_companies
from .engine import GnuCashEngine, NativeEngineError, NativeRuntimeUnavailable
from .inventory import InventoryIncomplete
from .storage import CompanyStore, RevisionConflict
from .templates import TEMPLATES
from .validation import ValidationError

def _reject_nonfinite(value):
    raise ValueError("Nonfinite JSON values are unsupported.")

def _json_file(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_constant=_reject_nonfinite)

def _date(text):
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise ValueError("Use a YYYY-MM-DD date.")
    return date.fromisoformat(text)

def _print(value, stream=None):
    print(json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2), file=stream or sys.stdout)

def _engine(args):
    # Company books are written only by the pinned GnuCash release. Verifying
    # against another release is done in the native test harness, never here.
    return GnuCashEngine(Path(args.gnucash_python), Path(args.stage_root),
                         module_paths=args.module_path, dll_paths=args.dll_path)

# ----- bookkeeping feature commands -------------------------------------------
# These commands compute, propose or record supporting detail. None of them
# posts to the ledger: every figure is for review and is posted, if at all,
# through the normal journal boundary. Commands that only touch application
# records open the company file directly and never need the native engine.
RULE_RECORD = "transaction_rule"
INVENTORY_ITEM_RECORD = "inventory_item"
INVENTORY_MOVEMENT_RECORD = "inventory_movement"
FEATURE_ACTIONS = frozenset({"attach", "documents", "detach", "missing-documents", "asset",
                             "repairs-check", "reconcile", "inventory", "rules", "suggest"})
BANK_SIDE_TYPES = frozenset({"BANK", "CASH", "CREDIT"})
# A stock quote comes only from quote_securities. A researched (ai_research)
# value is recorded as proposed and counts only after asset accept-value.
MANUAL_VALUATION_SOURCES = ("manual", "appraisal", "tax_roll", "vehicle_listing", "ai_research")
HISTORY_LINE_PREFIX = "ledger:"
PROPOSALS_NOTE = ("Proposals only. Nothing was posted or saved; a person reviews each proposal "
                  "before anything is posted through the journal.")
UNCHECKED_ENTITY_WARNING = ("Aera did not check that this {label} exists: attaching does not open the "
                            "native book. Check the id with documents or missing-documents.")


def _actor_option(command, *, required=True):
    command.add_argument("--actor", required=required,
                         help="Name recorded in the audit trail for anything written.")


def _revision_option(command):
    command.add_argument("--expected-revision", type=int, default=0,
                         help="0 to add a new record; the current revision to replace one.")


def _optional_date(text):
    return None if text is None else _date(text)


def _input_bytes(path, label):
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        raise ValueError(f"The {label} file {path} was not found.") from None
    except OSError as error:
        raise ValueError(f"The {label} file {path} could not be read ({error.strerror or 'error'}).") from None


def _input_json(path, label):
    content = _input_bytes(path, label)
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"The {label} file {path} is not UTF-8 text.") from None
    try:
        return json.loads(text, parse_constant=_reject_nonfinite)
    except json.JSONDecodeError as error:
        raise ValueError(f"The {label} file {path} is not valid JSON "
                         f"(line {error.lineno}, column {error.colno}).") from None


def _store(path):
    store = CompanyStore(company_path(path))
    if not store.path.is_file():
        raise ValueError(f"Company file {store.path} was not found.")
    return store


def _ledger(args):
    """Read-only native book, through the one GnuCash boundary."""
    _store(args.path)
    return CompanyService(_engine(args)).ledger(args.path)


def _check_new(store, record_type, record_id, expected_revision, label):
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("Expected revision must be zero or a positive whole number.")
    if expected_revision == 0 and store.get_record(record_type, record_id) is not None:
        raise ValueError(f"{label} {record_id} already exists. To replace it, pass "
                         "--expected-revision with its current revision.")


def _feature_parsers(actions):
    from .assets import NONRESIDENTIAL_MONTHS
    attach = actions.add_parser("attach", help="Attach a supporting document. Never changes the ledger.")
    attach.add_argument("path")
    attach.add_argument("file")
    attach.add_argument("--kind", required=True)
    attach.add_argument("--entity-type", required=True)
    attach.add_argument("--entity-id", required=True)
    attach.add_argument("--note", default="")
    _actor_option(attach)
    documents = actions.add_parser("documents", help="List attached documents.")
    documents.add_argument("path")
    documents.add_argument("--entity-type")
    documents.add_argument("--entity-id")
    documents.add_argument("--kind")
    detach = actions.add_parser("detach", help="Detach a document link. The stored file is kept.")
    detach.add_argument("path")
    detach.add_argument("link_id")
    _actor_option(detach)
    missing = actions.add_parser("missing-documents", help="Suggest receipts and documents worth adding.")
    missing.add_argument("path")
    missing.add_argument("--threshold", default="75.00")
    missing.add_argument("--start")
    missing.add_argument("--end")

    asset = actions.add_parser("asset", help="Fixed asset register. Never posts.")
    asset_actions = asset.add_subparsers(dest="asset_action", required=True)
    add = asset_actions.add_parser("add", help="Add an asset from a JSON object.")
    add.add_argument("path")
    add.add_argument("--json", required=True)
    _revision_option(add)
    _actor_option(add)
    split = asset_actions.add_parser("split", help="Split a property's cost into land and building.")
    split.add_argument("path")
    split.add_argument("--group-id", required=True)
    split.add_argument("--name", required=True)
    split.add_argument("--total-cost", required=True)
    split.add_argument("--land-share")
    split.add_argument("--land-cost")
    split.add_argument("--tax-roll-land")
    split.add_argument("--tax-roll-improvements")
    split.add_argument("--acquired-on", required=True)
    split.add_argument("--placed-in-service")
    split.add_argument("--life-months", type=int, default=NONRESIDENTIAL_MONTHS)
    split.add_argument("--land-account-id", default="")
    split.add_argument("--building-account-id", default="")
    split.add_argument("--address", default="")
    split.add_argument("--parcel-id", default="")
    split.add_argument("--save", action="store_true",
                       help="Save the land, building and property group; otherwise only show them.")
    _actor_option(split, required=False)
    group = asset_actions.add_parser("group", help="Create or edit a property group's name, address "
                                                   "and parcel id.")
    group.add_argument("path")
    group.add_argument("group_id")
    group.add_argument("--name")
    group.add_argument("--address")
    group.add_argument("--parcel-id")
    _revision_option(group)
    _actor_option(group)
    listing = asset_actions.add_parser("list", help="List register assets and property groups.")
    listing.add_argument("path")
    depreciation = asset_actions.add_parser("depreciation", help="Book depreciation for a period.")
    depreciation.add_argument("path")
    depreciation.add_argument("--start", required=True)
    depreciation.add_argument("--end", required=True)
    depreciation.add_argument("--convention", default="full_month")
    value = asset_actions.add_parser("value", help="Record a market value a person found.")
    value.add_argument("path")
    value.add_argument("asset_id")
    value.add_argument("--value", required=True)
    value.add_argument("--as-of", required=True)
    value.add_argument("--source", required=True)
    value.add_argument("--detail", default="")
    _actor_option(value)
    accept = asset_actions.add_parser("accept-value", help="Accept a proposed (researched) value.")
    accept.add_argument("path")
    accept.add_argument("asset_id")
    accept.add_argument("valuation_id")
    accept.add_argument("--approve", action="store_true")
    _actor_option(accept)
    request = asset_actions.add_parser("value-request",
                                       help="Describe what an assistant should look up. Never fetches.")
    request.add_argument("path")
    request.add_argument("asset_id")
    check = asset_actions.add_parser("land-split-check", help="Find property with no land recorded.")
    check.add_argument("path")

    repairs = actions.add_parser("repairs-check", help="Flag repairs that may need capitalizing.")
    repairs.add_argument("path")
    repairs.add_argument("--start", required=True)
    repairs.add_argument("--end", required=True)
    repairs.add_argument("--share", default="0.10")
    repairs.add_argument("--item", default="2500.00")

    reconcile = actions.add_parser("reconcile", help="Bank and card reconciliation.")
    reconcile_actions = reconcile.add_subparsers(dest="reconcile_action", required=True)
    prepare = reconcile_actions.add_parser("prepare", help="Work out a reconciliation without saving.")
    prepare.add_argument("path")
    prepare.add_argument("--account", required=True)
    prepare.add_argument("--statement-date", required=True)
    prepare.add_argument("--ending-balance", required=True)
    prepare.add_argument("--cleared", nargs="*", default=[])
    finish = reconcile_actions.add_parser("finish", help="Check a prepared reconciliation again and save it.")
    finish.add_argument("path")
    finish.add_argument("--prepared", required=True)
    finish.add_argument("--acknowledge", action="store_true")
    finish.add_argument("--approve", action="store_true")
    _actor_option(finish)
    rec_list = reconcile_actions.add_parser("list", help="List finished reconciliations.")
    rec_list.add_argument("path")
    rec_list.add_argument("--account")

    inventory = actions.add_parser("inventory", help="Inventory records and cost flow. Never posts.")
    inventory_actions = inventory.add_subparsers(dest="inventory_action", required=True)
    for name, label in (("add-item", "Add an inventory item from a JSON object."),
                        ("add-movement", "Add an inventory movement from a JSON object.")):
        sub = inventory_actions.add_parser(name, help=label)
        sub.add_argument("path")
        sub.add_argument("--json", required=True)
        _revision_option(sub)
        _actor_option(sub)
    cost = inventory_actions.add_parser("cost", help="Cost of goods sold and ending inventory.")
    cost.add_argument("path")
    cost.add_argument("--method", required=True)
    compare = inventory_actions.add_parser("compare", help="Compare FIFO, LIFO and weighted average.")
    compare.add_argument("path")
    for sub in (cost, compare):
        sub.add_argument("--start")
        sub.add_argument("--end")

    rules = actions.add_parser("rules", help="Transaction rules for imported bank lines.")
    rules_actions = rules.add_subparsers(dest="rules_action", required=True)
    rule_add = rules_actions.add_parser("add", help="Add a rule from a JSON object.")
    rule_add.add_argument("path")
    rule_add.add_argument("--json", required=True)
    _revision_option(rule_add)
    _actor_option(rule_add)
    rule_list = rules_actions.add_parser("list", help="List rules in the order they apply.")
    rule_list.add_argument("path")
    suggest = actions.add_parser("suggest", help="Propose rules, categories and recurring labels.")
    suggest.add_argument("path")
    suggest.add_argument("--lines", required=True)


def _feature(args):
    action = args.action
    if action in ("attach", "documents", "detach", "missing-documents"):
        return _documents_command(args)
    if action == "asset":
        return _asset_command(args)
    if action == "repairs-check":
        from .ledger import parse_money
        from .repairs import repairs_check
        start, end = _date(args.start), _date(args.end)
        share = parse_money(args.share)
        return repairs_check(_ledger(args), start, end, share_threshold=share,
                             item_threshold=args.item).as_dict()
    if action == "reconcile":
        return _reconcile_command(args)
    if action == "inventory":
        return _inventory_command(args)
    if action == "rules":
        return _rules_command(args)
    if action == "suggest":
        return _suggest_command(args)
    raise ValueError("Unsupported command.")


def _check_attach_entity(store, entity_type, entity_id):
    """True when the entity was found in the company file; False when it lives
    in the native book, which attaching does not open. Unknown ids that the
    company file can answer for are refused."""
    from .assets import AssetRegister
    from .documents import ENTITY_TYPES
    if entity_type not in ENTITY_TYPES:
        return False  # the document library refuses it with the list of types
    if entity_type == "asset":
        if not isinstance(entity_id, str) or AssetRegister(store).get_asset(entity_id) is None:
            raise ValueError(f"Asset {entity_id} is not in the register. Check the asset id "
                             "with asset list.")
        return True
    if entity_type == "inventory_item":
        record = store.get_record(INVENTORY_ITEM_RECORD, entity_id)
        if record is None or record["retired"]:
            raise ValueError(f"Inventory item {entity_id} is not recorded.")
        return True
    if entity_type == "reconciliation":
        if not any(r["content"].get("reconciliation_id") == entity_id for r in store.list_reconciliations()):
            raise ValueError(f"Reconciliation {entity_id} is not recorded.")
        return True
    return False


def _documents_command(args):
    from .assets import AssetRegister
    from .documents import DocumentLibrary, _document
    store = _store(args.path)
    library = DocumentLibrary(store)
    if args.action == "attach":
        checked = _check_attach_entity(store, args.entity_type, args.entity_id)
        content = _input_bytes(args.file, "document")
        document = library.attach(content, filename=Path(args.file).name, kind=args.kind,
                                  entity_type=args.entity_type, entity_id=args.entity_id,
                                  actor=args.actor, note=args.note)
        result = {"document": document.as_dict(), "ledger_changed": False, "entity_checked": checked}
        if not checked:
            label = args.entity_type.replace("_", " ")
            result["warning"] = UNCHECKED_ENTITY_WARNING.format(label=label)
        return result
    if args.action == "documents":
        if (args.entity_type is None) != (args.entity_id is None):
            raise ValueError("Give both --entity-type and --entity-id, or neither.")
        if args.kind is not None and args.entity_type is not None:
            raise ValueError("List by entity or by --kind, not both.")
        if args.entity_type is not None:
            found = library.documents_for(args.entity_type, args.entity_id)
        elif args.kind is not None:
            found = library.documents_of_kind(args.kind)
        else:
            found = [_document(row) for row in store.attachment_links()]
        return {"documents": [document.as_dict() for document in found]}
    if args.action == "detach":
        library.detach(args.link_id, args.actor)
        return {"detached": args.link_id, "ledger_changed": False,
                "note": "The stored file and the link's history are kept."}
    start, end = _optional_date(args.start), _optional_date(args.end)
    if start is not None and end is not None and end < start:
        raise ValueError("End date must be on or after the start date.")
    assets = AssetRegister(store).assets()
    found = library.missing_documents(_ledger(args), receipt_threshold=args.threshold,
                                      start=start, end=end, assets=assets)
    return {"suggestions": found, "suggestions_only": True,
            "note": "Suggestions only. Nothing is blocked or posted."}


def _asset_command(args):
    from .assets import (ASSET_RECORD, AssetRegister, RealPropertyGroup, Valuation,
                         asset_from_dict, depreciation_for_period, needs_land_split,
                         split_real_property, valuation_request)
    store = _store(args.path)
    register = AssetRegister(store)
    sub = args.asset_action
    if sub == "add":
        asset = asset_from_dict(_input_json(args.json, "asset"))
        _check_new(store, ASSET_RECORD, asset.asset_id, args.expected_revision, "Asset")
        revision = register.save_asset(asset, expected_revision=args.expected_revision, actor=args.actor)
        prompts = [p for p in needs_land_split(register.assets()) if p["asset_id"] == asset.asset_id]
        return {"asset": asset.as_dict(), "revision": revision, "land_split_prompts": prompts}
    if sub == "split":
        land, building = split_real_property(
            args.group_id, args.name, args.total_cost, args.land_share,
            acquired_on=_date(args.acquired_on), tax_roll_land=args.tax_roll_land,
            tax_roll_improvements=args.tax_roll_improvements, land_cost=args.land_cost,
            useful_life_months=args.life_months, placed_in_service=_optional_date(args.placed_in_service),
            land_account_id=args.land_account_id, building_account_id=args.building_account_id)
        result = {"land": land.as_dict(), "building": building.as_dict(), "saved": False,
                  "note": "Not posted. Review the split; pass --save to record both assets."}
        if args.save:
            if not args.actor:
                raise ValueError("Saving a split needs --actor, the name recorded in the audit trail.")
            existing = register.get_group(args.group_id)
            group = None
            if existing is not None:
                stored = existing[0]
                if stored.name != args.name:
                    raise ValueError(f"Property group {args.group_id} already exists under the name "
                                     f"{stored.name!r}. Use a new --group-id for a different property, "
                                     "or give its stored --name to add to it.")
                if args.address or args.parcel_id:
                    raise ValueError(f"Property group {args.group_id} already exists; its address and "
                                     "parcel id were not changed. Run the split without them and use "
                                     "asset group to change them.")
            else:
                group = RealPropertyGroup(args.group_id, args.name, args.address, args.parcel_id)
            # Group, land and building are saved in one transaction: all or nothing.
            register.save_property((land, building), group=group, actor=args.actor)
            result.update(saved=True, note="Saved to the asset register. Not posted to the ledger.")
        return result
    if sub == "group":
        return _asset_group(register, args)
    if sub == "list":
        return {"assets": [a.as_dict() for a in register.assets()],
                "groups": [g.as_dict() for g in register.groups()]}
    if sub == "depreciation":
        start, end = _date(args.start), _date(args.end)
        return depreciation_for_period(register.assets(), start, end, args.convention).as_dict()
    if sub == "value":
        if args.source not in MANUAL_VALUATION_SOURCES:
            raise ValueError("Use --source " + ", ".join(MANUAL_VALUATION_SOURCES) + ". Stock quotes "
                             "come only from a quote lookup.")
        valuation = Valuation(args.asset_id, _date(args.as_of), args.value, args.source, args.detail)
        recorded = register.record_valuation(valuation, actor=args.actor)
        result = {"valuation": recorded.as_dict(), "counts": recorded.counts}
        if not recorded.counts:
            result["note"] = ("Recorded as a proposed value. It does not count until a person accepts "
                              f"it: asset accept-value PATH {recorded.asset_id} {recorded.valuation_id} "
                              "--actor NAME --approve.")
        return result
    if sub == "accept-value":
        if not args.approve:
            raise PermissionError("Accepting a proposed value requires explicit approval (--approve).")
        if register.get_asset(args.asset_id) is None:
            raise ValueError(f"Asset {args.asset_id} is not in the register.")
        accepted = register.accept_valuation(args.asset_id, args.valuation_id, actor=args.actor)
        return {"valuation": accepted.as_dict(), "counts": accepted.counts,
                "note": "Accepted. This value now counts as the asset's market value on its date. "
                        "Not posted to the ledger."}
    if sub == "value-request":
        found = register.get_asset(args.asset_id)
        if found is None:
            raise ValueError(f"Asset {args.asset_id} is not in the register.")
        asset = found[0]
        group = register.get_group(asset.group_id) if asset.group_id else None
        return {"request": valuation_request(asset, group[0] if group else None), "fetched": False,
                "note": "Aera looked nothing up. Give this request to an internet-connected "
                        "assistant. Record its answer with asset value --source ai_research, which "
                        "saves it as a proposed value; it counts only after a person accepts it "
                        "with asset accept-value --approve."}
    if sub == "land-split-check":
        return {"prompts": needs_land_split(register.assets())}
    raise ValueError("Unsupported asset command.")


def _asset_group(register, args):
    from .assets import RealPropertyGroup
    if type(args.expected_revision) is not int or args.expected_revision < 0:
        raise ValueError("Expected revision must be zero or a positive whole number.")
    current = register.get_group(args.group_id)
    if current is None:
        if args.name is None:
            raise ValueError(f"Property group {args.group_id} does not exist yet; a new group needs --name.")
        group = RealPropertyGroup(args.group_id, args.name, args.address or "", args.parcel_id or "")
    else:
        stored, revision = current
        if args.expected_revision == 0:
            raise ValueError(f"Property group {args.group_id} already exists (revision {revision}). "
                             "To change it, pass --expected-revision with its current revision.")
        if args.name is None and args.address is None and args.parcel_id is None:
            raise ValueError("Give --name, --address or --parcel-id to change.")
        group = RealPropertyGroup(args.group_id,
                                  stored.name if args.name is None else args.name,
                                  stored.address if args.address is None else args.address,
                                  stored.parcel_id if args.parcel_id is None else args.parcel_id)
    revision = register.save_group(group, expected_revision=args.expected_revision, actor=args.actor)
    return {"group": group.as_dict(), "revision": revision, "ledger_changed": False}


def _reconcile_command(args):
    from .reconciliation import finish, prepare
    store = _store(args.path)
    sub = args.reconcile_action
    if sub == "list":
        return {"reconciliations": store.list_reconciliations(args.account)}
    if sub == "prepare":
        statement = _date(args.statement_date)
        return prepare(_ledger(args), store, args.account, statement, args.ending_balance, args.cleared)
    if sub == "finish":
        if not args.approve:
            raise PermissionError("Finishing a reconciliation saves a permanent report and requires "
                                  "explicit approval (--approve).")
        prepared = _input_json(args.prepared, "prepared reconciliation")
        needed = {"reconciliation_id", "account_id", "statement_date", "ending_balance", "cleared"}
        if not isinstance(prepared, dict) or not needed <= prepared.keys() \
                or not isinstance(prepared["cleared"], list) \
                or not all(isinstance(item, dict) and isinstance(item.get("split_id"), str)
                           for item in prepared["cleared"]):
            raise ValueError("That file is not a prepared reconciliation. Save the output of "
                             "reconcile prepare and pass it with --prepared.")
        # Work it out again from the book: a stale or edited file is never saved.
        fresh = prepare(_ledger(args), store, prepared["account_id"], _date(prepared["statement_date"]),
                        prepared["ending_balance"], [item["split_id"] for item in prepared["cleared"]])
        fresh["reconciliation_id"] = prepared["reconciliation_id"]
        if fresh != prepared:
            raise ValueError("The book or earlier reconciliations changed since this was prepared, or "
                             "the prepared file was edited. Run reconcile prepare again.")
        digest = finish(store, fresh, actor=args.actor, acknowledge_findings=args.acknowledge)
        return {"saved": True, "reconciliation_id": fresh["reconciliation_id"],
                "account_id": fresh["account_id"], "statement_date": fresh["statement_date"],
                "content_hash": digest}
    raise ValueError("Unsupported reconcile command.")


def _inventory_records(store):
    from .inventory import item_from_dict, movement_from_dict
    items = [item_from_dict(r["payload"]) for r in store.list_records(INVENTORY_ITEM_RECORD)]
    movements = [movement_from_dict(r["payload"]) for r in store.list_records(INVENTORY_MOVEMENT_RECORD)]
    return items, movements


def _inventory_command(args):
    from .inventory import compare_methods, cost_flow, item_from_dict, movement_from_dict
    store = _store(args.path)
    sub = args.inventory_action
    if sub == "add-item":
        item = item_from_dict(_input_json(args.json, "inventory item"))
        _check_new(store, INVENTORY_ITEM_RECORD, item.item_id, args.expected_revision, "Inventory item")
        revision = store.put_record(INVENTORY_ITEM_RECORD, item.item_id, item.as_dict(),
                                    expected_revision=args.expected_revision, actor=args.actor)
        return {"item": item.as_dict(), "revision": revision}
    if sub == "add-movement":
        movement = movement_from_dict(_input_json(args.json, "inventory movement"))
        if store.get_record(INVENTORY_ITEM_RECORD, movement.item_id) is None:
            raise ValueError(f"Inventory item {movement.item_id} is not recorded; add it first "
                             "with inventory add-item.")
        _check_new(store, INVENTORY_MOVEMENT_RECORD, movement.movement_id, args.expected_revision,
                   "Inventory movement")
        revision = store.put_record(INVENTORY_MOVEMENT_RECORD, movement.movement_id, movement.as_dict(),
                                    expected_revision=args.expected_revision, actor=args.actor)
        return {"movement": movement.as_dict(), "revision": revision}
    start, end = _optional_date(args.start), _optional_date(args.end)
    items, movements = _inventory_records(store)
    if sub == "cost":
        return cost_flow(items, movements, args.method, start, end).as_dict()
    if sub == "compare":
        return compare_methods(items, movements, start, end).as_dict()
    raise ValueError("Unsupported inventory command.")


def _stored_rules(store):
    from .rules import rule_from_dict
    rules = [rule_from_dict(r["payload"]) for r in store.list_records(RULE_RECORD)]
    return sorted(rules, key=lambda r: (r.priority, r.rule_id))


def _rules_command(args):
    from .rules import rule_from_dict
    store = _store(args.path)
    if args.rules_action == "add":
        rule = rule_from_dict(_input_json(args.json, "rule"))
        _check_new(store, RULE_RECORD, rule.rule_id, args.expected_revision, "Rule")
        revision = store.put_record(RULE_RECORD, rule.rule_id, rule.as_dict(),
                                    expected_revision=args.expected_revision, actor=args.actor)
        return {"rule": rule.as_dict(), "revision": revision}
    if args.rules_action == "list":
        return {"rules": [rule.as_dict() for rule in _stored_rules(store)]}
    raise ValueError("Unsupported rules command.")


def _history_lines(ledger):
    """Categorized history from the book: two-split transactions with one bank or card side."""
    from .rules import BankLine
    lines = []
    for transaction in ledger.transactions:
        if len(transaction.splits) != 2:
            continue
        sides = [s for s in transaction.splits
                 if ledger.accounts[s.account_id].account_type in BANK_SIDE_TYPES]
        if len(sides) != 1 or sides[0].value == 0:
            continue
        bank = sides[0]
        other = next(s for s in transaction.splits if s is not bank)
        lines.append(BankLine(f"{HISTORY_LINE_PREFIX}{bank.split_id}", transaction.posted_on, transaction.description,
                              bank.value, account_id=bank.account_id,
                              category_account_id=other.account_id))
    return lines


def _without_imported(history, lines):
    """History lines not already present among the imported lines.

    An imported line and a posted transaction on the same account, date and
    amount are the same charge seen twice; counting both would break
    recurring detection. Matching is one-for-one, so two separate same-day
    charges are kept apart.
    """
    pending = {}
    for line in lines:
        if line.account_id:
            key = (line.account_id, line.on, line.amount)
            pending[key] = pending.get(key, 0) + 1
    kept = []
    for line in history:
        key = (line.account_id, line.on, line.amount)
        if pending.get(key):
            pending[key] -= 1
            continue
        kept.append(line)
    return kept


def _suggest_command(args):
    from .categorize import Categorizer
    from .recurring import find_recurring, label_lines
    from .rules import apply_rules, bank_line_from_dict
    raw = _input_json(args.lines, "bank lines")
    if not isinstance(raw, list):
        raise ValueError("The bank lines file must hold a JSON list of lines.")
    lines, seen = [], set()
    for number, item in enumerate(raw, 1):
        try:
            line = bank_line_from_dict(item)
        except ValueError as error:
            raise ValueError(f"Bank line {number}: {error}") from None
        if line.line_id.startswith(HISTORY_LINE_PREFIX):
            raise ValueError(f"Bank line {number}: line IDs starting with {HISTORY_LINE_PREFIX!r} are "
                             "reserved for the book's own history. Rename the line.")
        if line.line_id in seen:
            raise ValueError(f"Bank line {number}: the line ID {line.line_id!r} appears twice.")
        seen.add(line.line_id)
        lines.append(line)
    store = _store(args.path)
    rules = _stored_rules(store)
    history = _history_lines(_ledger(args))
    categorizer = Categorizer()
    learned = categorizer.learn(history)
    series = find_recurring(lines + _without_imported(history, lines))
    labels = label_lines(lines, series)
    results = []
    for line in lines:
        suggestion = categorizer.suggest(line)
        results.append({"line": line.as_dict(), "rule": apply_rules(rules, line).as_dict(),
                         "suggestion": suggestion.as_dict() if suggestion else None,
                         "recurring_label": labels.get(line.line_id)})
    return {"proposals_only": True, "note": PROPOSALS_NOTE, "history_lines_learned": learned,
            "results": results,
            "recurring": [item.as_dict() for item in series if seen & set(item.line_ids)]}


def parser():
    command = argparse.ArgumentParser(
        prog="aera", description="Aera foundation: plaintext synthetic companies; native GnuCash required for ledger work.")
    default_runtime = r"P:\AeraToolchains\msys64\ucrt64\bin\python.exe"
    command.add_argument("--gnucash-python", default=os.environ.get("AERA_GNUCASH_PYTHON", default_runtime))
    command.add_argument("--stage-root", default=str(Path(__file__).resolve().parents[2] / ".runtime" / "native"))
    command.add_argument("--module-path", action="append",
                         default=[p for p in os.environ.get("AERA_GNUCASH_MODULE_PATH", "").split(os.pathsep) if p])
    command.add_argument("--dll-path", action="append",
                         default=[p for p in os.environ.get("AERA_GNUCASH_DLL_PATH", "").split(os.pathsep) if p])
    actions = command.add_subparsers(dest="action", required=True)
    actions.add_parser("templates", help="Show empty starter account charts.")
    create = actions.add_parser("create", help="Create a new native-backed company without opening balances.")
    create.add_argument("path")
    create.add_argument("--name", required=True)
    create.add_argument("--template", choices=tuple(TEMPLATES), default="business")
    create.add_argument("--currency", default="USD")
    create.add_argument("--fiscal-start-month", type=int, default=1)
    listing = actions.add_parser("list", help="List .aera company metadata in a directory.")
    listing.add_argument("directory")
    info = actions.add_parser("info", help="Read a company manifest and optionally native accounts.")
    info.add_argument("path")
    info.add_argument("--native", action="store_true")
    for action in ("validate", "post"):
        posting = actions.add_parser(action, help="Validate or approve one ordinary same-currency journal.")
        posting.add_argument("path")
        posting.add_argument("posting_json")
        if action == "post":
            posting.add_argument("--expected-generation", type=int, required=True)
            posting.add_argument("--actor", required=True)
            posting.add_argument("--approve", action="store_true")
            posting.add_argument("--draft-id")
            posting.add_argument("--draft-revision", type=int)
    draft_save = actions.add_parser("draft-save", help="Autosave incomplete JSON without affecting the ledger.")
    draft_save.add_argument("path")
    draft_save.add_argument("draft_id")
    draft_save.add_argument("draft_json")
    draft_save.add_argument("--expected-revision", type=int, required=True)
    draft_show = actions.add_parser("draft-show", help="Read an autosaved draft.")
    draft_show.add_argument("path")
    draft_show.add_argument("draft_id")
    report = actions.add_parser("report", help="Profit and loss or balance sheet from the native book.")
    report.add_argument("path")
    report.add_argument("kind", choices=("pl", "bs"))
    report.add_argument("--start")
    report.add_argument("--end", required=True)
    report.add_argument("--basis", choices=("management", "tax"), default="management")
    report.add_argument("--tax-depreciation")
    report.add_argument("--tax-accumulated-depreciation")
    backup = actions.add_parser("backup", help="Make a hidden backup copy if one is due, and prune old copies.")
    backup.add_argument("path")
    backup.add_argument("--force", action="store_true")
    restore = actions.add_parser("restore", help="Restore a backup copy to a new company file.")
    restore.add_argument("path")
    restore.add_argument("backup")
    restore.add_argument("destination")
    close = actions.add_parser("close-period", help="Close posting dates through an inclusive date.")
    close.add_argument("path")
    close.add_argument("closed_through")
    close.add_argument("--expected-generation", type=int, required=True)
    close.add_argument("--actor", required=True)
    close.add_argument("--approve", action="store_true")
    _feature_parsers(actions)
    return command

def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action == "templates":
            result = {name: [asdict(a) for a in accounts] for name, accounts in TEMPLATES.items()}
        elif args.action == "list":
            result = list_companies(args.directory)
        elif args.action == "create":
            store = CompanyService(_engine(args)).create(
                args.path, name=args.name, template=args.template, currency=args.currency,
                fiscal_year_start_month=args.fiscal_start_month)
            snapshot = store.read()
            result = {"path": str(store.path), "metadata": snapshot.metadata,
                      "generation": snapshot.generation, "payload_hash": snapshot.payload_hash}
        elif args.action == "info":
            snapshot = CompanyStore(company_path(args.path)).read()
            result = {"metadata": snapshot.metadata, "generation": snapshot.generation,
                      "payload_hash": snapshot.payload_hash,
                      "closed_through": snapshot.closed_through.isoformat() if snapshot.closed_through else None}
            if args.native:
                result["native"] = _engine(args).inspect(snapshot.native_payload, snapshot.metadata).details
        elif args.action in ("validate", "post"):
            posting = command_from_dict(_json_file(args.posting_json))
            service = CompanyService(_engine(args))
            if args.action == "validate":
                checked = service.validate(args.path, posting)
                result = {**checked.as_dict(), "request_hash": checked.request_hash}
            else:
                receipt = service.post(args.path, posting, expected_generation=args.expected_generation,
                                       actor=args.actor, approved=args.approve,
                                       draft_id=args.draft_id, draft_revision=args.draft_revision)
                result = asdict(receipt)
        elif args.action == "draft-save":
            revision = CompanyStore(company_path(args.path)).save_draft(
                args.draft_id, _json_file(args.draft_json), args.expected_revision)
            result = {"draft_id": args.draft_id, "revision": revision}
        elif args.action == "draft-show":
            result = CompanyStore(company_path(args.path)).get_draft(args.draft_id)
            if result is None:
                raise ValueError("Draft was not found.")
        elif args.action == "report":
            from .reports import balance_sheet, profit_and_loss
            service = CompanyService(_engine(args))
            ledger = service.ledger(args.path)
            entity = CompanyStore(company_path(args.path)).read().metadata.get("template", "business")
            end = _date(args.end)
            if args.kind == "pl":
                if not args.start:
                    raise ValueError("A profit and loss report needs --start.")
                result = profit_and_loss(ledger, _date(args.start), end, basis=args.basis,
                                         entity_type=entity, tax_depreciation=args.tax_depreciation).as_dict()
            else:
                result = balance_sheet(ledger, end, basis=args.basis, entity_type=entity,
                                       tax_accumulated_depreciation=args.tax_accumulated_depreciation).as_dict()
        elif args.action == "backup":
            from .backups import BackupManager
            manager = BackupManager(company_path(args.path))
            made = manager.create() if args.force else manager.autosave_tick()
            if args.force:
                manager.prune()
            result = {"created": str(made) if made else None,
                      "backups": [{"created_at": c.isoformat(), "path": str(p)} for c, p in manager.backups()]}
        elif args.action == "restore":
            from .backups import BackupManager
            restored = BackupManager(company_path(args.path)).restore(Path(args.backup), company_path(args.destination))
            result = {"restored": str(restored)}
        elif args.action == "close-period":
            if not args.approve:
                raise PermissionError("Closing a period requires explicit approval.")
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", args.closed_through):
                raise ValueError("Use a YYYY-MM-DD close date.")
            generation = CompanyStore(company_path(args.path)).close_period(
                date.fromisoformat(args.closed_through), actor=args.actor,
                expected_generation=args.expected_generation)
            result = {"generation": generation, "closed_through": args.closed_through}
        elif args.action in FEATURE_ACTIONS:
            result = _feature(args)
        else:
            raise ValueError("Unsupported command.")
        _print(result)
        return 0
    except ValidationError as error:
        _print({"error": "validation", "issues": [asdict(issue) for issue in error.issues]}, sys.stderr)
        return 2
    except RevisionConflict as error:
        _print({"error": "revision_conflict", "message": str(error),
                "retry": "Reload the current record or company, review it and try again."}, sys.stderr)
        return 2
    except InventoryIncomplete as error:
        _print({"error": "inventory_incomplete", "message": str(error), "issues": error.issues}, sys.stderr)
        return 2
    except NativeRuntimeUnavailable as error:
        _print({"error": "native_runtime_unavailable", "message": str(error)}, sys.stderr)
        return 3
    except NativeEngineError as error:
        _print({"error": "native_failure", "message": str(error)}, sys.stderr)
        return 4
    except (OSError, ValueError, PermissionError, sqlite3.Error) as error:
        _print({"error": type(error).__name__, "message": str(error)}, sys.stderr)
        return 2
