"""The browser engine: the same company operations as the desktop, and files GnuCash itself accepts."""
import gzip
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import NativeEngineError
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore
from aera.ui import sample_company, services
from aera.xml_engine import XmlEngine


class XmlEngineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "X.aera"
        self.engine = XmlEngine()
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Browser & <Test>")

    def accounts(self, *kinds):
        _snapshot, native = self.service.inspect(self.path)
        return [a.account_id for a in native.book.accounts if a.account_type in kinds and not a.placeholder]

    def post(self, amount="10.50"):
        snapshot, _native = self.service.inspect(self.path)
        bank, income = self.accounts("BANK")[0], self.accounts("INCOME")[0]
        command = PostingCommand(str(uuid4()), snapshot.metadata["company_id"], "2026-03-05", "USD", "Sale <1>",
                                 (SplitInput(bank, amount, "memo"), SplitInput(income, "-" + amount)))
        return self.service.post(self.path, command, expected_generation=snapshot.generation, actor="t",
                                 approved=True)

    def test_post_then_read_back_exactly(self):
        receipt = self.post()
        _snapshot, native = self.service.inspect(self.path)
        (transaction,) = native.details["transactions"]
        self.assertEqual(transaction["id"], receipt.native_transaction_id)
        self.assertEqual((transaction["posted_on"], transaction["description"]), ("2026-03-05", "Sale <1>"))
        self.assertEqual(sorted(Decimal(s["value"]["num"]) / s["value"]["denom"] for s in transaction["splits"]),
                         [Decimal("-10.5"), Decimal("10.5")])

    def test_refuses_another_companys_book_and_a_dangling_split(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        with self.assertRaises(NativeEngineError):
            self.engine.inspect(snapshot.native_payload, dict(snapshot.metadata, company_id=str(uuid4())))
        import gzip
        broken = gzip.decompress(snapshot.native_payload).replace(
            b'<split:account type="guid">', b'<split:account type="guid">ff', 1)
        with self.assertRaisesRegex(NativeEngineError, "not in the book"):
            self.engine.inspect(broken, snapshot.metadata)

    def test_unsupported_business_subledger_is_refused(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"</gnc:book>",
            b'<gnc:GncInvoice version="2.0.0"><invoice:guid>abc</invoice:guid></gnc:GncInvoice></gnc:book>')
        with self.assertRaisesRegex(NativeEngineError, "does not support"):
            self.engine.inspect(gzip.compress(xml, mtime=0), snapshot.metadata)

    def test_unknown_transaction_feature_is_refused(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"<trn:splits>", b'<trn:assoc><trn:type>tax</trn:type></trn:assoc><trn:splits>', 1)
        with self.assertRaisesRegex(NativeEngineError, "does not support"):
            self.engine.inspect(gzip.compress(xml, mtime=0), snapshot.metadata)

    def test_the_template_commodity_gnucash_writes_on_save_is_accepted(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"</gnc:commodity>",
            b'</gnc:commodity><gnc:commodity version="2.0.0"><cmdty:space>template</cmdty:space>'
            b"<cmdty:id>template</cmdty:id></gnc:commodity>", 1)
        (transaction,) = self.engine.inspect(gzip.compress(xml, mtime=0), snapshot.metadata).details["transactions"]
        self.assertEqual(len(transaction["splits"]), 2)

    def test_another_currency_declaration_is_refused(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"<cmdty:id>USD</cmdty:id>", b"<cmdty:id>EUR</cmdty:id>", 1)
        with self.assertRaisesRegex(NativeEngineError, "does not support"):
            self.engine.inspect(gzip.compress(xml, mtime=0), snapshot.metadata)

    def test_the_example_company_builds(self):
        workspace = sample_company.create(self.folder / "S.aera", self.engine)
        self.assertGreater(len(services.read_home(workspace, "2026-12-31")["balances"]), 5)

    @unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1", "needs the GnuCash engine")
    def test_gnucash_reads_what_this_writes_and_can_add_to_it(self):
        from aera.engine import GnuCashEngine
        sample_company.create(self.folder / "S.aera", self.engine)
        snapshot = CompanyStore(self.folder / "S.aera").read()
        real = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), self.folder / "stage")
        ours = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        theirs = real.inspect(snapshot.native_payload, snapshot.metadata)
        for key in ("accounts", "transactions", "balances"):
            strip = lambda d: __import__("aera.engine", fromlist=["x"])._snapshot_value(d)
            if key == "transactions":  # times are local in GnuCash and UTC here
                pick = lambda d: [{k: v for k, v in t.items() if k not in ("entered_at", "splits")} |
                                  {"splits": [{k: v for k, v in s.items() if k != "reconciled_at"}
                                              for s in t["splits"]]} for t in d]
                for a, b in zip(strip(pick(ours.details[key])), strip(pick(theirs.details[key]))):
                    self.assertEqual(a, b)
                self.assertEqual(len(ours.details[key]), len(theirs.details[key]))
            else:
                self.assertEqual(strip(ours.details[key]), strip(theirs.details[key]), key)
        # and what GnuCash saves again, the browser engine opens
        again = real.create_account(snapshot.native_payload, snapshot.metadata, {
            "name": "Added by GnuCash", "code": "", "description": "", "account_type": "EXPENSE",
            "parent_id": next(a["id"] for a in ours.details["accounts"] if a["type"] == "ROOT"),
            "placeholder": False})
        self.engine.inspect(again.native_payload, snapshot.metadata)


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1", "needs the GnuCash engine")
class AgreesWithGnuCashTests(unittest.TestCase):
    """Every kind of change, made by the browser engine to a book GnuCash created, reads the same in GnuCash."""

    def test_each_change(self):
        from dataclasses import asdict
        from datetime import date
        from aera.engine import GnuCashEngine, _snapshot_value
        from aera.company import CompanyProfile
        from aera.models import ValidatedPosting, ValidatedSplit
        from aera.templates import TEMPLATES

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        real = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder.name) / "stage")
        ours = XmlEngine()
        profile = CompanyProfile(str(uuid4()), "Parity", "business", "USD", 1)
        metadata = asdict(profile)
        payload = real.create(profile, TEMPLATES["business"]).native_payload

        def agree(result, step):
            theirs = real.inspect(result.native_payload, metadata)
            for key in ("accounts", "transactions", "balances"):
                mine, gnucash = result.details[key], theirs.details[key]
                if key == "transactions":
                    mine, gnucash = ([dict(t, entered_at="", splits=[dict(s, reconciled_at=s["reconciled_at"][:10]
                                      if s["reconcile"] == "y" else "") for s in t["splits"]]) for t in side]
                                     for side in (mine, gnucash))
                self.assertEqual(_snapshot_value(mine), _snapshot_value(gnucash), f"{step}: {key}")
            return result.native_payload

        details = ours.inspect(payload, metadata).details
        ids = {a["name"]: a["id"] for a in details["accounts"]}
        root = next(a["id"] for a in details["accounts"] if a["type"] == "ROOT")

        def posting(amount, debit, credit):
            return ValidatedPosting(str(uuid4()), profile.company_id, date(2026, 3, 5), "USD", 100, "Entry",
                                    (ValidatedSplit(debit, amount, "m"), ValidatedSplit(credit, -amount, "")))

        made = ours.create_account(payload, metadata, {"name": "Extra", "code": "", "description": "d",
                                                       "account_type": "EXPENSE", "parent_id": root,
                                                       "placeholder": False})
        payload, extra = agree(made, "create account"), made.account_id
        payload = agree(ours.update_account(payload, metadata, extra, {"name": "Renamed", "description": ""}),
                        "edit account")
        first = ours.post(payload, metadata, posting(1234, extra, ids["Operating bank"]))
        payload = agree(first, "post")
        payload = agree(ours.edit_transaction(payload, metadata, first.transaction_id,
                                              posting(2000, extra, ids["Operating bank"]),
                                              override_reconciled=False), "edit entry")
        payload = agree(ours.merge_accounts(payload, metadata, extra, ids["Office and administration"]), "merge")
        state = ours.inspect(payload, metadata).details
        split = next(s for s in state["transactions"][0]["splits"] if s["account_id"] == ids["Operating bank"])
        payload = agree(ours.reconcile(payload, metadata, account_id=ids["Operating bank"], split_ids=[split["id"]],
                                       statement_date="2026-03-31", beginning="0", ending="-20.00"), "reconcile")
        with self.assertRaises(NativeEngineError):
            ours.delete_transaction(payload, metadata, first.transaction_id, override_reconciled=False)
        payload = agree(ours.delete_transaction(payload, metadata, first.transaction_id, override_reconciled=True),
                        "delete entry")
        # and the other way round: GnuCash changes it again, the browser engine reads it
        last = real.post(payload, metadata, posting(500, ids["Office and administration"], ids["Operating bank"]))
        agree(ours.inspect(last.native_payload, metadata), "GnuCash posts afterwards")
