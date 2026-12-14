"""Command-line bookkeeping features, driven through aera.cli.main.

Commands that only touch application records run with the native engine
disabled, which shows they never need GnuCash. Commands that read the book are
tested through a synthetic LedgerView stub in place of CompanyService.ledger.
"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from datetime import date
from fractions import Fraction

from aera import cli
from aera.assets import AssetRegister, latest_value
from aera.company import CompanyService
from aera.rules import BankLine
from aera.storage import CompanyStore, RevisionConflict
from ledger_fixture import Book

COMPANY = "33333333-3333-4333-8333-333333333333"
META = {"company_id": COMPANY, "name": "Synthetic CLI company", "currency": "USD", "fraction": 100}
PDF = b"%PDF-1.7 synthetic receipt"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _runtime():
    root = Path(__file__).resolve().parents[1] / ".runtime"
    root.mkdir(exist_ok=True)
    return root


class CliCase(unittest.TestCase):
    native = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cli-features-", dir=_runtime())
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.path = str(self.folder / "company.aera")
        self.store = CompanyStore.create(self.path, META, b"opaque")
        if not self.native:
            # Record-only commands must never build the native engine.
            patcher = mock.patch.object(cli, "_engine", side_effect=AssertionError("native engine used"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([str(a) for a in argv])
        return (code, json.loads(out.getvalue()) if out.getvalue() else None,
                json.loads(err.getvalue()) if err.getvalue() else None)

    def ok(self, *argv):
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 0, err)
        self.assertIsNone(err)
        return out

    def fails(self, *argv, says):
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 2, out)
        self.assertIsNone(out)
        self.assertIn(says, err["message"])
        return err

    def refused_by_parser(self, *argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err, \
                self.assertRaises(SystemExit) as raised:
            cli.main([str(a) for a in argv])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--actor", err.getvalue())

    def conflict(self, *argv, says):
        code, out, err = self.run_cli(*argv)
        self.assertEqual((code, out, err["error"]), (2, None, "revision_conflict"), err)
        self.assertIn(says, err["message"])
        return err

    def file(self, name, content):
        path = self.folder / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(json.dumps(content), encoding="utf-8")
        return str(path)


class DocumentCommandTests(CliCase):
    def test_attach_list_and_detach(self):
        receipt = self.file("receipt.pdf", PDF)
        attached = self.ok("attach", self.path, "--actor", "tester", receipt, "--kind", "receipt", "--entity-type", "transaction",
                           "--entity-id", "t1", "--note", "Synthetic")
        self.assertFalse(attached["ledger_changed"])
        document = attached["document"]
        self.assertEqual((document["kind"], document["filename"], document["note"]),
                         ("receipt", "receipt.pdf", "Synthetic"))
        by_entity = self.ok("documents", self.path, "--entity-type", "transaction", "--entity-id", "t1")
        self.assertEqual([d["link_id"] for d in by_entity["documents"]], [document["link_id"]])
        self.assertEqual(len(self.ok("documents", self.path, "--kind", "receipt")["documents"]), 1)
        self.assertEqual(self.ok("documents", self.path, "--kind", "invoice")["documents"], [])
        self.assertEqual(len(self.ok("documents", self.path)["documents"]), 1)
        self.ok("detach", self.path, document["link_id"], "--actor", "tester")
        self.assertEqual(self.ok("documents", self.path)["documents"], [])
        actors = {e["actor"] for e in self.store.audit_events() if e["action"].startswith("attachment.")}
        self.assertEqual(actors, {"tester"})

    def test_document_errors_are_plain(self):
        receipt = self.file("receipt.pdf", PDF)
        self.fails("attach", self.path, "--actor", "tester", receipt, "--kind", "napkin", "--entity-type", "transaction",
                   "--entity-id", "t1", says="Unknown document kind")
        self.fails("attach", self.path, "--actor", "tester", self.folder / "absent.pdf", "--kind", "receipt",
                   "--entity-type", "transaction", "--entity-id", "t1", says="was not found")
        self.fails("attach", self.path, "--actor", "tester", self.file("fake.pdf", PNG), "--kind", "receipt",
                   "--entity-type", "transaction", "--entity-id", "t1", says="do not look like")
        self.fails("documents", self.path, "--entity-type", "transaction", says="or neither")
        self.fails("documents", self.path, "--entity-type", "transaction", "--entity-id", "t1",
                   "--kind", "receipt", says="not both")
        self.fails("detach", self.path, "--actor", "tester", "no-such-link", says="not found")
        self.fails("documents", self.folder / "missing.aera", says="was not found")
        self.assertEqual(self.store.attachment_links(), [])

    def test_attach_checks_what_it_can(self):
        receipt = self.file("receipt.pdf", PDF)
        self.fails("attach", self.path, "--actor", "tester", receipt, "--kind", "vehicle_purchase",
                   "--entity-type", "asset", "--entity-id", "truk", says="not in the register")
        self.assertEqual(self.store.attachment_links(), [])
        self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("truck.json", VEHICLE))
        on_asset = self.ok("attach", self.path, "--actor", "tester", receipt, "--kind", "vehicle_purchase",
                           "--entity-type", "asset", "--entity-id", "truck")
        self.assertTrue(on_asset["entity_checked"])
        self.assertNotIn("warning", on_asset)
        for entity_type in ("transaction", "account"):
            unchecked = self.ok("attach", self.path, "--actor", "tester", receipt, "--kind", "receipt",
                                "--entity-type", entity_type, "--entity-id", "t-unknown")
            self.assertFalse(unchecked["entity_checked"])
            self.assertIn("did not check", unchecked["warning"])
        self.fails("attach", self.path, "--actor", "tester", receipt, "--kind", "receipt",
                   "--entity-type", "inventory_item", "--entity-id", "ghost", says="not recorded")

    def test_write_commands_require_an_actor(self):
        receipt = self.file("receipt.pdf", PDF)
        json_file = self.file("any.json", {})
        for argv in (("attach", self.path, receipt, "--kind", "receipt", "--entity-type", "transaction",
                      "--entity-id", "t1"),
                     ("detach", self.path, "link"),
                     ("asset", "add", self.path, "--json", json_file),
                     ("asset", "group", self.path, "g1", "--name", "Synthetic"),
                     ("asset", "value", self.path, "truck", "--value", "1.00", "--as-of", "2026-01-01",
                      "--source", "manual"),
                     ("asset", "accept-value", self.path, "truck", "v1", "--approve"),
                     ("inventory", "add-item", self.path, "--json", json_file),
                     ("inventory", "add-movement", self.path, "--json", json_file),
                     ("rules", "add", self.path, "--json", json_file),
                     ("reconcile", "finish", self.path, "--prepared", json_file, "--approve")):
            with self.subTest(command=argv[:2]):
                self.refused_by_parser(*argv)
        split = ("asset", "split", self.path, "--group-id", "lot", "--name", "Synthetic lot",
                 "--total-cost", "1000.00", "--land-share", "0.5", "--acquired-on", "2026-03-01")
        self.assertFalse(self.ok(*split)["saved"])
        self.fails(*split, "--save", says="needs --actor")
        self.assertEqual(self.ok("asset", "list", self.path), {"assets": [], "groups": []})
        self.assertFalse([e for e in self.store.audit_events() if e["action"] != "company.created"])


VEHICLE = {"asset_id": "truck", "name": "Synthetic truck", "kind": "vehicle", "acquired_on": "2026-01-15",
           "cost": "30000.00", "placed_in_service": "2026-01-15", "useful_life_months": 60}


class AssetCommandTests(CliCase):
    def test_add_list_and_depreciate(self):
        added = self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("truck.json", VEHICLE))
        self.assertEqual((added["revision"], added["land_split_prompts"]), (1, []))
        listed = self.ok("asset", "list", self.path)
        self.assertEqual([a["asset_id"] for a in listed["assets"]], ["truck"])
        period = self.ok("asset", "depreciation", self.path, "--start", "2026-01-01", "--end", "2026-12-31")
        self.assertEqual(period["per_asset"], {"truck": "6000.00"})
        self.assertEqual(period["total"], "6000.00")
        self.assertIn("Not posted", period["posting"])

    def test_add_errors(self):
        self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("truck.json", VEHICLE))
        self.fails("asset", "add", self.path, "--actor", "tester", "--json", self.file("truck.json", VEHICLE), says="already exists")
        self.fails("asset", "add", self.path, "--actor", "tester", "--json", self.file("float.json", {**VEHICLE, "asset_id": "t2",
                                                                                   "cost": 30000.5}),
                   says="exact decimal")
        self.fails("asset", "add", self.path, "--actor", "tester", "--json", self.file("bad.json", b"{not json"), says="not valid JSON")
        self.fails("asset", "depreciation", self.path, "--start", "January", "--end", "2026-12-31",
                   says="YYYY-MM-DD")

    def test_building_without_land_is_flagged(self):
        office = {"asset_id": "office", "name": "Synthetic office building", "kind": "building",
                  "acquired_on": "2026-01-01", "cost": "200000.00"}
        added = self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("office.json", office))
        self.assertEqual([p["asset_id"] for p in added["land_split_prompts"]], ["office"])
        self.assertEqual([p["asset_id"] for p in self.ok("asset", "land-split-check", self.path)["prompts"]],
                         ["office"])

    def test_split_shows_then_saves_land_and_building(self):
        common = ("asset", "split", self.path, "--group-id", "main-st", "--name", "Synthetic Main St",
                  "--total-cost", "400000.00", "--acquired-on", "2026-03-01", "--placed-in-service", "2026-03-01")
        shown = self.ok(*common, "--land-share", "0.25")
        self.assertEqual((shown["land"]["cost"], shown["building"]["cost"]), ("100000.00", "300000.00"))
        self.assertEqual(shown["building"]["useful_life_months"], 468)
        self.assertFalse(shown["saved"])
        self.assertEqual(self.ok("asset", "list", self.path)["assets"], [])
        saved = self.ok(*common, "--tax-roll-land", "50000.00", "--tax-roll-improvements", "150000.00",
                        "--address", "1 Synthetic Way", "--save", "--actor", "tester")
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["land"]["cost"], "100000.00")
        listed = self.ok("asset", "list", self.path)
        self.assertEqual(sorted(a["kind"] for a in listed["assets"]), ["building", "land"])
        self.assertEqual(listed["groups"][0]["address"], "1 Synthetic Way")
        self.assertEqual(self.ok("asset", "land-split-check", self.path)["prompts"], [])
        request = self.ok("asset", "value-request", self.path, "main-st-building")
        self.assertFalse(request["fetched"])
        self.assertEqual(request["request"]["evidence"], "tax_roll")
        self.assertEqual(request["request"]["details"]["address"], "1 Synthetic Way")
        self.fails(*common, "--land-share", "0.25", "--save", "--actor", "tester", says="already exists")

    def test_split_errors(self):
        common = ("asset", "split", self.path, "--group-id", "lot", "--name", "Synthetic lot",
                  "--total-cost", "1000.00", "--acquired-on", "2026-03-01")
        self.fails(*common, says="Split the land")
        self.fails(*common, "--land-share", "0.5", "--land-cost", "10.00", says="Give only one")
        self.fails(*common, "--land-share", "1.5", says="between 0 and 1")

    def test_values_and_value_requests(self):
        self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("truck.json", VEHICLE))
        value = self.ok("asset", "value", self.path, "--actor", "tester", "truck", "--value", "24500.00", "--as-of", "2026-06-30",
                        "--source", "vehicle_listing", "--detail", "Synthetic listing")
        self.assertEqual((value["valuation"]["status"], value["valuation"]["value"]), ("accepted", "24500"))
        request = self.ok("asset", "value-request", self.path, "truck")
        self.assertEqual((request["request"]["evidence"], request["fetched"]), ("vehicle_listing", False))
        self.fails("asset", "value", self.path, "--actor", "tester", "truck", "--value", "1.00", "--as-of", "2026-06-30",
                   "--source", "stock_quote", says="Use --source")
        self.fails("asset", "value", self.path, "--actor", "tester", "ghost", "--value", "1.00", "--as-of", "2026-06-30",
                   "--source", "manual", says="not in the register")
        self.fails("asset", "value", self.path, "--actor", "tester", "truck", "--value", "lots", "--as-of", "2026-06-30",
                   "--source", "manual", says="exact decimal")
        self.fails("asset", "value-request", self.path, "ghost", says="not in the register")
        saw = {**VEHICLE, "asset_id": "saw", "name": "Synthetic saw", "kind": "equipment"}
        self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("saw.json", saw))
        self.fails("asset", "value-request", self.path, "saw", says="no lookup")

    def split(self, *extra, group_id="main-st", name="Synthetic Main St"):
        return ("asset", "split", self.path, "--group-id", group_id, "--name", name,
                "--total-cost", "400000.00", "--land-share", "0.25", "--acquired-on", "2026-03-01",
                "--placed-in-service", "2026-03-01", *extra)

    def test_group_command_adds_an_address_later(self):
        self.ok(*self.split("--save", "--actor", "tester"))
        self.fails("asset", "value-request", self.path, "main-st-building", says="address or parcel id")
        self.fails("asset", "group", self.path, "main-st", "--address", "1 Synthetic Way", "--actor", "tester",
                   says="already exists (revision 1)")
        self.fails("asset", "group", self.path, "main-st", "--expected-revision", "1", "--actor", "tester",
                   says="Give --name, --address or --parcel-id")
        edited = self.ok("asset", "group", self.path, "main-st", "--address", "1 Synthetic Way",
                         "--expected-revision", "1", "--actor", "tester")
        self.assertEqual(edited["revision"], 2)
        self.assertEqual(edited["group"], {"group_id": "main-st", "name": "Synthetic Main St",
                                           "address": "1 Synthetic Way", "parcel_id": ""})
        request = self.ok("asset", "value-request", self.path, "main-st-building")
        self.assertEqual(request["request"]["details"]["address"], "1 Synthetic Way")
        self.assertIn("accept-value", request["note"])
        # A stale editor is told to reload, not that its input was bad.
        self.conflict("asset", "group", self.path, "main-st", "--parcel-id", "P-1", "--expected-revision", "1",
                      "--actor", "tester", says="reload")
        self.assertEqual(self.ok("asset", "list", self.path)["groups"][0]["parcel_id"], "")
        self.fails("asset", "group", self.path, "new-lot", "--address", "2 Synthetic Way", "--actor", "tester",
                   says="needs --name")
        created = self.ok("asset", "group", self.path, "new-lot", "--name", "Synthetic lot",
                          "--parcel-id", "P-2", "--actor", "tester")
        self.assertEqual((created["revision"], created["group"]["parcel_id"]), (1, "P-2"))

    def test_split_refuses_a_different_name_for_an_existing_group(self):
        self.ok(*self.split("--save", "--actor", "tester"))
        self.fails(*self.split("--save", "--actor", "tester", name="Synthetic Elm St"),
                   says="already exists under the name 'Synthetic Main St'")
        self.assertEqual(len(self.ok("asset", "list", self.path)["assets"]), 2)

    def test_split_save_is_all_or_nothing(self):
        building = {"asset_id": "main-st-building", "name": "Synthetic earlier building", "kind": "building",
                    "acquired_on": "2026-01-01", "cost": "1000.00"}
        self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("b.json", building))
        events = len(self.store.audit_events())
        self.conflict(*self.split("--save", "--actor", "tester", "--address", "1 Synthetic Way"),
                      says="main-st-building already exists")
        listed = self.ok("asset", "list", self.path)
        self.assertEqual(([a["asset_id"] for a in listed["assets"]], listed["groups"]), (["main-st-building"], []))
        self.assertEqual(len(self.store.audit_events()), events)

    def test_put_records_rolls_back_every_record(self):
        self.store.put_record("transaction_rule", "b", {"n": 1}, expected_revision=0, actor="tester")
        events = len(self.store.audit_events())
        with self.assertRaises(RevisionConflict):
            self.store.put_records([("transaction_rule", "a", {"n": 1}, 0),
                                    ("transaction_rule", "b", {"n": 2}, 0)], actor="tester")
        self.assertIsNone(self.store.get_record("transaction_rule", "a"))
        self.assertEqual(self.store.get_record("transaction_rule", "b")["payload"], {"n": 1})
        self.assertEqual(len(self.store.audit_events()), events)
        self.assertEqual(self.store.put_records([("transaction_rule", "a", {"n": 1}, 0),
                                                 ("transaction_rule", "b", {"n": 2}, 1)], actor="tester"), [1, 2])

    def test_researched_value_counts_only_after_acceptance(self):
        self.ok("asset", "add", self.path, "--actor", "tester", "--json", self.file("truck.json", VEHICLE))
        self.ok("asset", "value", self.path, "truck", "--value", "24000.00", "--as-of", "2026-06-30",
                "--source", "manual", "--actor", "tester")
        proposed = self.ok("asset", "value", self.path, "truck", "--value", "26000.00", "--as-of", "2026-07-31",
                           "--source", "ai_research", "--detail", "Synthetic listings", "--actor", "assistant")
        valuation_id = proposed["valuation"]["valuation_id"]
        self.assertEqual((proposed["valuation"]["status"], proposed["counts"]), ("proposed", False))
        self.assertIn("proposed", proposed["note"])
        register = AssetRegister(self.store)
        latest = latest_value("truck", register.valuations("truck"), date(2026, 12, 31))
        self.assertEqual(latest.value, 24000)
        code, out, err = self.run_cli("asset", "accept-value", self.path, "truck", valuation_id, "--actor", "tester")
        self.assertEqual((code, out, err["error"]), (2, None, "PermissionError"))
        self.assertIn("approval", err["message"])
        self.assertEqual(latest_value("truck", register.valuations("truck"), date(2026, 12, 31)).value, 24000)
        accepted = self.ok("asset", "accept-value", self.path, "truck", valuation_id, "--actor", "tester",
                           "--approve")
        self.assertEqual((accepted["valuation"]["status"], accepted["counts"]), ("accepted", True))
        latest = latest_value("truck", register.valuations("truck"), date(2026, 12, 31))
        self.assertEqual((latest.value, latest.accepted_by), (26000, "tester"))
        self.fails("asset", "accept-value", self.path, "truck", valuation_id, "--actor", "tester", "--approve",
                   says="already accepted")
        self.fails("asset", "accept-value", self.path, "ghost", valuation_id, "--actor", "tester", "--approve",
                   says="not in the register")


def _movement(movement_id, on, kind, quantity, unit_cost=None):
    return {"movement_id": movement_id, "item_id": "widget", "on": on, "kind": kind,
            "quantity": quantity, "unit_cost": unit_cost}


class InventoryCommandTests(CliCase):
    def setUp(self):
        super().setUp()
        self.ok("inventory", "add-item", self.path, "--actor", "tester", "--json",
                self.file("item.json", {"item_id": "widget", "name": "Synthetic widget"}))
        for movement in (_movement("m1", "2026-01-01", "purchase", "10", "1.00"),
                         _movement("m2", "2026-02-01", "purchase", "10", "2.00"),
                         _movement("m3", "2026-03-01", "sale", "15")):
            self.ok("inventory", "add-movement", self.path, "--actor", "tester", "--json", self.file("move.json", movement))

    def test_cost_flow_by_method(self):
        fifo = self.ok("inventory", "cost", self.path, "--method", "fifo")
        self.assertEqual((fifo["totals"]["cost_of_goods_sold"]["value"], fifo["totals"]["ending"]["value"]),
                         ("20.00", "10.00"))
        compared = self.ok("inventory", "compare", self.path)["methods"]
        self.assertEqual(compared["lifo"], {"cost_of_goods_sold": "25.00", "ending_inventory": "5.00"})
        self.assertEqual(compared["weighted_average"],
                         {"cost_of_goods_sold": "22.50", "ending_inventory": "7.50"})
        window = self.ok("inventory", "cost", self.path, "--method", "fifo", "--start", "2026-02-01",
                         "--end", "2026-02-28")
        self.assertEqual(window["totals"]["opening"]["value"], "10.00")
        self.assertEqual(window["totals"]["cost_of_goods_sold"]["value"], "0.00")

    def test_inventory_errors(self):
        self.fails("inventory", "cost", self.path, "--method", "average", says="fifo, lifo or weighted_average")
        self.fails("inventory", "add-movement", self.path, "--actor", "tester", "--json",
                   self.file("ghost.json", {**_movement("m9", "2026-01-01", "purchase", "1", "1.00"),
                                            "item_id": "ghost"}), says="add it first")
        self.fails("inventory", "add-movement", self.path, "--actor", "tester", "--json",
                   self.file("priced.json", _movement("m9", "2026-04-01", "sale", "1", "1.00")),
                   says="do not give a unit cost")
        self.fails("inventory", "add-movement", self.path, "--actor", "tester", "--json",
                   self.file("again.json", _movement("m1", "2026-01-01", "purchase", "1", "1.00")),
                   says="already exists")
        self.ok("inventory", "add-movement", self.path, "--actor", "tester", "--json",
                self.file("oversell.json", _movement("m4", "2026-04-01", "sale", "50")))
        code, out, err = self.run_cli("inventory", "cost", self.path, "--method", "fifo")
        self.assertEqual((code, out, err["error"]), (2, None, "inventory_incomplete"))
        self.assertEqual([issue["code"] for issue in err["issues"]], ["negative_quantity"])


COFFEE = {"rule_id": "coffee", "name": "Coffee shops", "priority": 10,
          "conditions": [{"field": "description", "operator": "contains", "value": "coffee"}],
          "actions": {"category_account_id": "meals", "labels": ["meals"]}}


class RuleAndReconcileListTests(CliCase):
    def test_rules_add_list_and_replace(self):
        added = self.ok("rules", "add", self.path, "--actor", "tester", "--json", self.file("rule.json", COFFEE))
        self.assertEqual(added["revision"], 1)
        self.ok("rules", "add", self.path, "--actor", "tester", "--json", self.file("first.json", {**COFFEE, "rule_id": "a-first",
                                                                              "priority": 1}))
        self.assertEqual([r["rule_id"] for r in self.ok("rules", "list", self.path)["rules"]],
                         ["a-first", "coffee"])
        self.fails("rules", "add", self.path, "--actor", "tester", "--json", self.file("rule.json", COFFEE), says="already exists")
        replaced = self.ok("rules", "add", self.path, "--actor", "tester", "--json", self.file("rule.json", {**COFFEE, "name": "Cafe"}),
                           "--expected-revision", "1")
        self.assertEqual(replaced["revision"], 2)

    def test_rule_errors(self):
        self.fails("rules", "add", self.path, "--actor", "tester", "--json", self.file("r.json", {**COFFEE, "conditions": []}),
                   says="at least one condition")
        nested = {**COFFEE, "conditions": [{"field": "description", "operator": "regex", "value": "(a+)+"}]}
        self.fails("rules", "add", self.path, "--actor", "tester", "--json", self.file("r.json", nested), says="repeats a group")
        self.fails("rules", "add", self.path, "--actor", "tester", "--json", self.file("r.json", [COFFEE]), says="must be an object")
        self.assertEqual(self.ok("rules", "list", self.path)["rules"], [])

    def test_revision_conflicts_are_reported_as_such(self):
        draft = self.file("draft.json", {"description": "Synthetic"})
        self.assertEqual(self.ok("draft-save", self.path, "d1", draft, "--expected-revision", "0")["revision"], 1)
        err = self.conflict("draft-save", self.path, "d1", draft, "--expected-revision", "0", says="reload")
        self.assertIn("retry", err)
        self.ok("rules", "add", self.path, "--actor", "tester", "--json", self.file("rule.json", COFFEE))
        self.conflict("rules", "add", self.path, "--actor", "tester", "--json", self.file("rule.json", COFFEE),
                      "--expected-revision", "2", says="reload")

    def test_reconcile_list(self):
        self.assertEqual(self.ok("reconcile", "list", self.path), {"reconciliations": []})
        self.assertEqual(self.ok("reconcile", "list", self.path, "--account", "x"), {"reconciliations": []})
        self.fails("reconcile", "list", self.folder / "missing.aera", says="was not found")
        self.fails("reconcile", "list", self.folder / "missing.txt", says=".aera extension")


class LedgerCommandTests(CliCase):
    """Commands that read the native book, through a synthetic LedgerView."""
    native = True

    def setUp(self):
        super().setUp()
        self.book = Book()
        self.code = self.book.by_code
        patcher = mock.patch.object(CompanyService, "ledger", side_effect=lambda path: self.book.view())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_repairs_check(self):
        self.book.post("2026-02-01", "Rent", ("6100", 300_000), ("1010", -300_000))
        self.book.post("2026-03-01", "Roof patch", ("6300", 50_000), ("1010", -50_000))
        self.book.post("2026-04-01", "New roof", ("6300", 300_000), ("1010", -300_000))
        checked = self.ok("repairs-check", self.path, "--start", "2026-01-01", "--end", "2026-12-31")
        self.assertTrue(checked["needs_review"])
        self.assertEqual(checked["share_percent"], "53.85")
        self.assertEqual([item["description"] for item in checked["items"]], ["New roof"])
        quiet = self.ok("repairs-check", self.path, "--start", "2026-01-01", "--end", "2026-12-31",
                        "--share", "0.60", "--item", "5000.00")
        self.assertFalse(quiet["needs_review"])
        self.fails("repairs-check", self.path, "--start", "2026-01-01", "--end", "2026-12-31", "--share", "lots",
                   says="exact decimal")
        self.fails("repairs-check", self.path, "--start", "2026-01-01", "--end", "2026-12-31", "--share", "2",
                   says="at most 1")

    def test_missing_documents_counts_register_assets(self):
        rent = self.book.post("2026-02-01", "Rent", ("6100", 300_000), ("1010", -300_000))
        self.book.post("2026-03-01", "Truck", ("1530", 3_000_000), ("1010", -3_000_000))
        codes = sorted(s["code"] for s in self.ok("missing-documents", self.path)["suggestions"])
        self.assertEqual(codes, ["asset_purchase_document_missing", "receipt_missing", "receipt_missing"])
        self.ok("attach", self.path, "--actor", "tester", self.file("rent.pdf", PDF), "--kind", "receipt",
                "--entity-type", "transaction", "--entity-id", rent["id"])
        self.ok("asset", "add", self.path, "--actor", "tester", "--json",
                self.file("truck.json", {**VEHICLE, "account_id": self.code["1530"]}))
        self.ok("attach", self.path, "--actor", "tester", self.file("bill.pdf", b"%PDF-1.7 synthetic bill of sale"),
                "--kind", "vehicle_purchase", "--entity-type", "asset", "--entity-id", "truck")
        result = self.ok("missing-documents", self.path)
        self.assertTrue(result["suggestions_only"])
        self.assertEqual([s["code"] for s in result["suggestions"]], ["receipt_missing"])
        self.assertEqual(self.ok("missing-documents", self.path, "--threshold", "50000.00")["suggestions"], [])
        self.fails("missing-documents", self.path, "--threshold", "-1", says="cannot be negative")

    def test_missing_documents_refuses_reversed_dates(self):
        self.fails("missing-documents", self.path, "--start", "2026-12-31", "--end", "2026-01-01",
                   says="End date must be on or after the start date.")
        self.assertEqual(self.ok("missing-documents", self.path, "--start", "2026-03-01",
                                 "--end", "2026-03-01")["suggestions"], [])

    def test_suggest_proposes_without_saving(self):
        for month in (1, 2, 3):
            self.book.post(f"2026-0{month}-05", f"STREAMCO {month:02d}/05 #4411", ("6200", 1_549), ("1010", -1_549))
        self.book.post("2026-03-10", "Split supplies", ("6200", 1_000), ("6600", 1_000), ("1010", -2_000))
        self.book.post("2026-03-11", "Journal only", ("6200", 500), ("6600", -500))
        self.ok("rules", "add", self.path, "--actor", "tester", "--json", self.file("rule.json", {
            "rule_id": "stream", "name": "Streaming", "priority": 1,
            "conditions": [{"field": "description", "operator": "contains", "value": "streamco"}],
            "actions": {"labels": ["subscription"]}}))
        lines = self.file("lines.json", [
            {"line_id": "b1", "on": "2026-04-05", "description": "STREAMCO 04/05 #4411", "amount": "-15.49",
             "account_id": self.code["1010"]},
            {"line_id": "b2", "on": "2026-04-06", "description": "Unknown shop", "amount": "-3.00"}])
        before = self.store.read().generation
        result = self.ok("suggest", self.path, "--lines", lines)
        self.assertTrue(result["proposals_only"])
        self.assertEqual(result["history_lines_learned"], 3)
        first, second = result["results"]
        self.assertEqual(first["rule"]["matched_rule_ids"], ["stream"])
        self.assertEqual(first["suggestion"]["category_account_id"], self.code["6200"])
        self.assertEqual(first["recurring_label"], result["recurring"][0]["label"])
        self.assertIn("b1", result["recurring"][0]["line_ids"])
        self.assertEqual((second["rule"]["matched_rule_ids"], second["suggestion"], second["recurring_label"]),
                         ([], None, None))
        self.assertEqual(self.store.read().generation, before)
        self.fails("suggest", self.path, "--lines", self.file("obj.json", {"line_id": "b1"}), says="JSON list")
        self.fails("suggest", self.path, "--lines", self.file("float.json", [
            {"line_id": "b1", "on": "2026-04-05", "description": "x", "amount": -1.5}]), says="Bank line 1")
        self.fails("suggest", self.path, "--lines", self.file("dupe.json", [
            {"line_id": "b1", "on": "2026-04-05", "description": "x", "amount": "-1.00"}] * 2), says="appears twice")

    def stream_history(self, months=(1, 2, 3)):
        return [self.book.post(f"2026-{m:02d}-05", f"STREAMCO {m:02d}/05 #4411", ("6200", 1_549), ("1010", -1_549))
                for m in months]

    def stream_lines(self, months):
        return self.file("lines.json", [
            {"line_id": f"b{m}", "on": f"2026-{m:02d}-05", "description": f"STREAMCO {m:02d}/05 #4411",
             "amount": "-15.49", "account_id": self.code["1010"]} for m in months])

    def test_suggest_ignores_history_that_the_import_repeats(self):
        self.stream_history()
        full = self.ok("suggest", self.path, "--lines", self.stream_lines((1, 2, 3)))
        self.assertEqual([s["line_ids"] for s in full["recurring"]], [["b1", "b2", "b3"]])
        self.assertEqual(full["history_lines_learned"], 3)
        self.assertTrue(all(r["recurring_label"] for r in full["results"]))

    def test_suggest_with_partly_repeated_history(self):
        posted = self.stream_history()
        bank = self.code["1010"]
        history_ids = [f"ledger:{next(s['id'] for s in t['splits'] if s['account_id'] == bank)}" for t in posted]
        partial = self.ok("suggest", self.path, "--lines", self.stream_lines((3, 4)))
        self.assertEqual([s["line_ids"] for s in partial["recurring"]],
                         [[history_ids[0], history_ids[1], "b3", "b4"]])

    def test_repeated_history_is_matched_one_for_one(self):
        bank = self.code["1010"]
        two = [BankLine(f"ledger:{n}", date(2026, 3, 5), "STREAMCO", Fraction(-1549, 100), account_id=bank)
               for n in (1, 2)]
        imported = [BankLine("b3", date(2026, 3, 5), "STREAMCO", Fraction(-1549, 100), account_id=bank)]
        self.assertEqual([l.line_id for l in cli._without_imported(two, imported)], ["ledger:2"])
        elsewhere = [BankLine("c1", date(2026, 3, 5), "STREAMCO", Fraction(-1549, 100), account_id="other")]
        self.assertEqual(cli._without_imported(two, elsewhere), two)

    def test_suggest_refuses_reserved_line_ids(self):
        self.fails("suggest", self.path, "--lines", self.file("lines.json", [
            {"line_id": "ledger:abc", "on": "2026-04-05", "description": "x", "amount": "-1.00"}]),
            says="reserved for the book's own history")

    def test_reconcile_finish_requires_approval(self):
        bank, cleared = self.reconciliation_book()
        prepared = self.ok("reconcile", "prepare", self.path, "--account", bank, "--statement-date", "2026-01-31",
                           "--ending-balance", "600.00", "--cleared", *cleared)
        code, out, err = self.run_cli("reconcile", "finish", self.path, "--actor", "tester",
                                      "--prepared", self.file("prepared.json", prepared))
        self.assertEqual((code, out, err["error"]), (2, None, "PermissionError"))
        self.assertIn("explicit approval", err["message"])
        self.assertEqual(self.store.list_reconciliations(), [])

    def reconciliation_book(self):
        bank = self.code["1010"]
        deposit = self.book.post("2026-01-05", "Deposit", ("1010", 100_000), ("4100", -100_000))
        rent = self.book.post("2026-01-10", "Rent", ("6100", 40_000), ("1010", -40_000))
        self.book.post("2026-01-30", "Check 101", ("6200", 5_000), ("1010", -5_000))
        return bank, [next(s["id"] for s in t["splits"] if s["account_id"] == bank) for t in (deposit, rent)]

    def test_reconcile_prepare_finish_and_list(self):
        bank, cleared = self.reconciliation_book()
        prepared = self.ok("reconcile", "prepare", self.path, "--account", bank, "--statement-date", "2026-01-31",
                           "--ending-balance", "600.00", "--cleared", *cleared)
        self.assertEqual(prepared["difference"], "0.00")
        self.assertEqual([o["description"] for o in prepared["outstanding"]], ["Check 101"])
        self.assertEqual(self.ok("reconcile", "list", self.path)["reconciliations"], [])
        edited = self.file("edited.json", {**prepared, "ending_balance": "650.00"})
        self.fails("reconcile", "finish", self.path, "--actor", "tester", "--approve", "--prepared", edited, says="changed since this was prepared")
        saved = self.ok("reconcile", "finish", self.path, "--actor", "tester", "--approve", "--prepared", self.file("prepared.json", prepared))
        self.assertTrue(saved["saved"])
        listed = self.ok("reconcile", "list", self.path, "--account", bank)["reconciliations"]
        self.assertEqual([r["content_hash"] for r in listed], [saved["content_hash"]])
        self.assertEqual(listed[0]["actor"], "tester")
        self.fails("reconcile", "finish", self.path, "--actor", "tester", "--approve", "--prepared", self.file("prepared.json", prepared),
                   says="already reconciled")

    def test_reconcile_errors(self):
        bank, cleared = self.reconciliation_book()
        self.fails("reconcile", "prepare", self.path, "--account", self.code["6100"], "--statement-date",
                   "2026-01-31", "--ending-balance", "0.00", says="Choose a bank")
        self.fails("reconcile", "prepare", self.path, "--account", bank, "--statement-date", "2026-01-31",
                   "--ending-balance", "600.00", "--cleared", "not-a-split", says="not open items")
        off = self.ok("reconcile", "prepare", self.path, "--account", bank, "--statement-date", "2026-01-31",
                      "--ending-balance", "650.00", "--cleared", *cleared)
        self.fails("reconcile", "finish", self.path, "--actor", "tester", "--approve", "--prepared", self.file("off.json", off),
                   says="difference is 50.00")
        self.fails("reconcile", "finish", self.path, "--actor", "tester", "--approve", "--prepared", self.file("junk.json", {"a": 1}),
                   says="not a prepared reconciliation")
        self.assertEqual(self.store.list_reconciliations(), [])


if __name__ == "__main__":
    unittest.main()
