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

    def test_business_subledger_is_preserved_when_the_book_is_read_and_changed(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"</gnc:book>",
            b'<gnc:GncInvoice version="2.0.0"><invoice:guid>abc</invoice:guid></gnc:GncInvoice></gnc:book>')
        payload = gzip.compress(xml, mtime=0)
        result = self.engine.inspect(payload, snapshot.metadata)
        self.assertEqual(len(result.details["transactions"]), 1)
        root = next(a["id"] for a in result.details["accounts"] if a["type"] == "ROOT")
        changed = self.engine.create_account(payload, snapshot.metadata, {
            "name": "Kept", "code": "", "description": "", "account_type": "EXPENSE",
            "parent_id": root, "placeholder": False})
        self.assertIn(b'<gnc:GncInvoice version="2.0.0">', gzip.decompress(changed.native_payload))
        self.assertIn(b"<invoice:guid>abc</invoice:guid>", gzip.decompress(changed.native_payload))
        # The preserved record still reads back with the same transaction.
        self.assertEqual(len(self.engine.inspect(changed.native_payload, snapshot.metadata)
                             .details["transactions"]), 1)

    def test_extra_transaction_fields_are_preserved_and_rewrite_is_refused(self):
        receipt = self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"<trn:splits>", b'<trn:assoc><trn:type>tax</trn:type></trn:assoc><trn:splits>', 1)
        payload = gzip.compress(xml, mtime=0)
        result = self.engine.inspect(payload, snapshot.metadata)
        self.assertEqual(len(result.details["transactions"]), 1)
        root = next(a["id"] for a in result.details["accounts"] if a["type"] == "ROOT")
        changed = self.engine.create_account(payload, snapshot.metadata, {
            "name": "Added", "code": "", "description": "", "account_type": "EXPENSE",
            "parent_id": root, "placeholder": False})
        self.assertIn(b"<trn:assoc><trn:type>tax</trn:type></trn:assoc>",
                      gzip.decompress(changed.native_payload))
        bank, income = self.accounts("BANK")[0], self.accounts("INCOME")[0]
        from datetime import date
        from aera.models import ValidatedPosting, ValidatedSplit
        posting = ValidatedPosting(receipt.command_id, snapshot.metadata["company_id"], date(2026, 3, 6),
                                   "USD", 100, "Changed", (ValidatedSplit(bank, 500, ""),
                                                         ValidatedSplit(income, -500, "")))
        with self.assertRaisesRegex(NativeEngineError, "cannot rewrite safely"):
            self.engine.edit_transaction(payload, snapshot.metadata, receipt.native_transaction_id, posting,
                                         override_reconciled=False)

    def test_split_slots_and_account_lots_are_preserved_and_unsafe_merges_are_refused(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload)
        xml = xml.replace(b"<split:reconciled-state>n</split:reconciled-state>",
                          b"<split:slots><slot><slot:key>note</slot:key><slot:value type=\"string\">kept"
                          b"</slot:value></slot></split:slots><split:reconciled-state>n</split:reconciled-state>", 1)
        bank_id = self.accounts("BANK")[0].encode()
        marker = b"<act:id type=\"guid\">" + bank_id + b"</act:id>"
        xml = xml.replace(marker, marker + b"<act:lots><gnc:lot><lot:id type=\"guid\">" + b"a" * 32
                          + b"</lot:id></gnc:lot></act:lots>", 1)
        payload = gzip.compress(xml, mtime=0)
        result = self.engine.inspect(payload, snapshot.metadata)
        self.assertEqual(len(result.details["transactions"]), 1)
        changed = self.engine.update_account(payload, snapshot.metadata, self.accounts("BANK")[0],
                                             {"description": "Edited"})
        out = gzip.decompress(changed.native_payload)
        self.assertIn(b"<slot:key>note</slot:key>", out)
        self.assertIn(b"<gnc:lot>", out)
        with self.assertRaisesRegex(NativeEngineError, "owns GnuCash lots"):
            self.engine.merge_accounts(payload, snapshot.metadata, self.accounts("BANK")[0],
                                       self.accounts("ASSET")[0])

    def test_unused_foreign_declarations_are_preserved_but_foreign_accounts_are_refused(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        original = gzip.decompress(snapshot.native_payload)
        # An extra commodity declaration that no account or transaction uses does not change USD balances.
        foreign = original.replace(b"<gnc:commodity version=\"2.0.0\">",
                                   b'<gnc:commodity version="2.0.0"><cmdty:space>CURRENCY</cmdty:space>'
                                   b'<cmdty:id>EUR</cmdty:id></gnc:commodity><gnc:commodity version="2.0.0">', 1)
        result = self.engine.inspect(gzip.compress(foreign, mtime=0), snapshot.metadata)
        self.assertEqual(len(result.details["transactions"]), 1)
        root = next(a["id"] for a in result.details["accounts"] if a["type"] == "ROOT")
        changed = self.engine.create_account(gzip.compress(foreign, mtime=0), snapshot.metadata, {
            "name": "Kept currency", "code": "", "description": "", "account_type": "EXPENSE",
            "parent_id": root, "placeholder": False})
        self.assertIn(b"<cmdty:id>EUR</cmdty:id>", gzip.decompress(changed.native_payload))
        # An account that actually uses another currency is refused because its balance would not mean USD.
        import re
        account_eur = re.sub(rb"<act:commodity>.*?</act:commodity>",
                             b"<act:commodity><cmdty:space>CURRENCY</cmdty:space><cmdty:id>EUR</cmdty:id></act:commodity>",
                             original, count=1, flags=re.S)
        with self.assertRaisesRegex(NativeEngineError, "Unsupported currency"):
            self.engine.inspect(gzip.compress(account_eur, mtime=0), snapshot.metadata)
        # A transaction in another currency is refused too.
        transaction_eur = re.sub(rb"<trn:currency>.*?</trn:currency>",
                                 b"<trn:currency><cmdty:space>CURRENCY</cmdty:space><cmdty:id>EUR</cmdty:id></trn:currency>",
                                 original, count=1, flags=re.S)
        with self.assertRaisesRegex(NativeEngineError, "Unsupported currency"):
            self.engine.inspect(gzip.compress(transaction_eur, mtime=0), snapshot.metadata)

    def test_preserved_records_block_unsafe_account_deletion_and_merging(self):
        self.post()
        snapshot = CompanyStore(self.path).read()
        unused = self.accounts("ASSET")[0]
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"</gnc:book>", b"<gnc:note><gnc:account-ref>" + unused.encode() + b"</gnc:account-ref></gnc:note></gnc:book>")
        payload = gzip.compress(xml, mtime=0)
        with self.assertRaisesRegex(NativeEngineError, "used by preserved GnuCash records"):
            self.engine.delete_account(payload, snapshot.metadata, unused)
        with self.assertRaisesRegex(NativeEngineError, "used by preserved GnuCash records"):
            self.engine.merge_accounts(payload, snapshot.metadata, unused, self.accounts("BANK")[0])
        # An account that owns lots is also never deleted silently.
        marker = b"<act:id type=\"guid\">" + self.accounts("ASSET")[0].encode() + b"</act:id>"
        lot_xml = gzip.decompress(snapshot.native_payload).replace(
            marker, marker + b"<act:lots><gnc:lot><lot:id type=\"guid\">" + b"b" * 32
            + b"</lot:id></gnc:lot></act:lots>", 1)
        with self.assertRaisesRegex(NativeEngineError, "owns GnuCash lots"):
            self.engine.delete_account(gzip.compress(lot_xml, mtime=0), snapshot.metadata,
                                       self.accounts("ASSET")[0])

    def test_transaction_referenced_by_a_preserved_record_is_not_deleted(self):
        receipt = self.post()
        snapshot = CompanyStore(self.path).read()
        xml = gzip.decompress(snapshot.native_payload).replace(
            b"</gnc:book>", b"<gnc:note><gnc:transaction-ref>" + receipt.native_transaction_id.encode()
            + b"</gnc:transaction-ref></gnc:note></gnc:book>")
        payload = gzip.compress(xml, mtime=0)
        with self.assertRaisesRegex(NativeEngineError, "used by preserved GnuCash records"):
            self.engine.delete_transaction(payload, snapshot.metadata, receipt.native_transaction_id,
                                           override_reconciled=False)
        # The preserved record and transaction can still be read.
        result = self.engine.inspect(payload, snapshot.metadata)
        self.assertEqual(len(result.details["transactions"]), 1)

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
