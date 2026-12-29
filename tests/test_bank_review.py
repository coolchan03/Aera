"""Saved bank lines, idempotent sync, categorise/match/post and controlled reconciliation.
Synthetic data only. The demo engine stands in for the native engine (see aera.ui.demo)."""
import tempfile
import unittest
from unittest import mock
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from aera import bank_review, security
from aera.bank_lines import BankLineBook, BankLineError, empty_book
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.reconciliation import ReconciliationHistory
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
EXPENSE = "c" * 32
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    """Test-only feed adapter behind the common interface."""
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


def tx(pid, amount="-10.00", description="Synthetic payee", date="2026-03-02"):
    return FeedTransaction(pid, date, D(amount), description)


class BankLineBookTests(unittest.TestCase):
    def test_add_new_skips_known_ids(self):
        book, added = empty_book().add_new([tx("p1"), tx("p2")])
        self.assertEqual(added, 2)
        book, added = book.add_new([tx("p2"), tx("p3")])
        self.assertEqual(added, 1)
        self.assertEqual([l.provider_id for l in book.lines], ["p1", "p2", "p3"])
        self.assertEqual(book.unmatched_count(), 3)

    def test_codec_round_trip_gives_identical_bytes_and_digest(self):
        book, _ = empty_book().with_bank_account(BANK).add_new([tx("p1", "-12.34"), tx("p2", "5.00")])
        book = book.categorise("p2", INCOME)
        text = encode_records({"bank_lines": book})
        restored = decode_records(text)["bank_lines"]
        self.assertEqual(restored, book)
        self.assertEqual(restored.digest(), book.digest())
        self.assertEqual(encode_records({"bank_lines": restored}), text)
        self.assertEqual([l.fingerprint for l in restored.lines], [l.fingerprint for l in book.lines])

    def test_stored_line_that_does_not_match_its_hash_is_refused(self):
        book, _ = empty_book().add_new([tx("p1", "-12.34")])
        data = book.to_dict()
        data["lines"][0]["amount"] = "-99.99"
        with self.assertRaises(BankLineError):
            BankLineBook.from_dict(data)

    def test_unknown_version_and_status_are_refused(self):
        with self.assertRaises(BankLineError):
            BankLineBook.from_dict({"version": 2, "bank_account_id": None, "lines": []})
        book, _ = empty_book().add_new([tx("p1")])
        data = book.to_dict()
        data["lines"][0]["status"] = "approved"
        with self.assertRaises(BankLineError):
            BankLineBook.from_dict(data)

    def test_transitions_follow_the_status_rules(self):
        book, _ = empty_book().add_new([tx("p1")])
        with self.assertRaises(BankLineError):
            book.mark_posted("p1", "x")          # must be categorised first
        with self.assertRaises(BankLineError):
            book.categorise("p1", "")            # no silent suspense account
        book = book.categorise("p1", INCOME)
        self.assertEqual(book.line("p1").status, "categorised")
        book = book.mark_posted("p1", "cmd-1")
        with self.assertRaises(BankLineError):
            book.categorise("p1", INCOME)        # posted lines cannot be recategorised

    def test_edit_line_updates_values_fingerprint_and_keeps_status_and_category(self):
        book, _ = empty_book().with_bank_account(BANK).add_new(
            [tx("p1", "-10.00", "Synthetic old", "2026-03-02"), tx("p2", "25.00", "Synthetic receipt", "2026-03-03")])
        book = book.categorise("p2", INCOME)
        edited = book.edit_line("p2", date="2026-03-05", amount="26.50", description="Corrected receipt")
        line = edited.line("p2")
        self.assertEqual((line.provider_id, line.date, line.amount, line.description, line.status,
                          line.category_account_id), ("p2", "2026-03-05", D("26.50"), "Corrected receipt",
                                                     "categorised", INCOME))
        self.assertEqual(line.fingerprint, FeedTransaction("p2", "2026-03-05", D("26.50"), "Corrected receipt").fingerprint)
        restored = decode_records(encode_records({"bank_lines": edited}))["bank_lines"]
        self.assertEqual(restored, edited)
        self.assertEqual(restored.digest(), edited.digest())

        unchanged = edited.edit_line("p1", description="New payee")
        self.assertEqual((unchanged.line("p1").date, unchanged.line("p1").amount, unchanged.line("p1").description),
                         ("2026-03-02", D("-10.00"), "New payee"))
        self.assertNotEqual(unchanged.line("p1").fingerprint, edited.line("p1").fingerprint)

    def test_reverse_signs_after_edit_uses_corrected_amount_and_matches_its_hash(self):
        book, _ = empty_book().with_bank_account(BANK).add_new([tx("p1", "-10.00")])
        book = book.edit_line("p1", amount="-12.50", date="2026-03-06").reverse_signs()[0]
        line = book.line("p1")
        self.assertEqual((line.amount, line.date, line.status), (D("12.50"), "2026-03-06", "unmatched"))
        self.assertEqual(line.fingerprint, line.transaction().fingerprint)
        self.assertEqual(BankLineBook.from_dict(book.to_dict()).line("p1"), line)

    def test_edit_line_validates_input_and_requires_a_change(self):
        book, _ = empty_book().add_new([tx("p1", "-10.00", "Synthetic", "2026-03-02")])
        before = book.digest()
        with self.assertRaises(BankLineError):
            book.edit_line("p1")
        for kwargs in ({"date": "2026-02-30"}, {"date": "03/02/2026"}, {"date": 20260302},
                       {"amount": "0.00"}, {"amount": "0"}, {"amount": "NaN"}, {"amount": "Infinity"},
                       {"amount": "-10.005"}, {"amount": "ten"}, {"amount": True},
                       {"description": "one\ntwo"}, {"description": "x" * 501}, {"description": 5},
                       {"amount": "1" + "0" * 40}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(BankLineError):
                    book.edit_line("p1", **kwargs)
        with self.assertRaises(BankLineError):
            book.edit_line("missing", date="2026-03-02")
        self.assertEqual(book.digest(), before)

    def test_edit_line_refuses_matched_and_posted_lines(self):
        book, _ = empty_book().add_new([tx("m1"), tx("s1"), tx("p1")])
        book = book.match("m1", "cmd-1")
        book = book.categorise("s1", INCOME).mark_posted("s1", "cmd-2")
        book = book.categorise("p1", INCOME).mark_posted("p1", "cmd-3")
        before = book.digest()
        for provider_id, status in (("m1", "matched"), ("s1", "posted"), ("p1", "posted")):
            with self.subTest(provider_id=provider_id):
                with self.assertRaises(BankLineError) as ctx:
                    book.edit_line(provider_id, amount="1.00")
                self.assertIn(status, str(ctx.exception))
                self.assertIn("cannot be edited", str(ctx.exception))
        self.assertEqual(book.digest(), before)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Sync")
        self.store = CompanyStore(self.path)

    def test_no_sync_means_no_saved_group(self):
        self.assertNotIn("bank_lines", load_state(self.store))

    def test_sync_saves_lines_and_rerun_adds_nothing(self):
        adapter = FakeAdapter([tx("p1"), tx("p2", "4.00")])
        first = bank_review.sync_into_company(self.store, adapter=adapter, credential=CRED, consent=CONSENT,
                                              since="2026-01-01", bank_account_id=BANK)
        self.assertEqual((first["added"], first["unmatched"]), (2, 2))
        before = load_state(self.store)["bank_lines"].digest()
        again = bank_review.sync_into_company(self.store, adapter=adapter, credential=CRED, consent=CONSENT,
                                              since="2026-01-01")
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["duplicates"], 2)
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        self.assertEqual(load_state(self.store)["bank_lines"].bank_account_id, BANK)

    def test_changed_content_is_counted_for_review_not_applied(self):
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([tx("p1", "-10.00")]), credential=CRED,
                                      consent=CONSENT, since="2026-01-01")
        result = bank_review.sync_into_company(self.store, adapter=FakeAdapter([tx("p1", "-12.00")]),
                                               credential=CRED, consent=CONSENT, since="2026-01-01")
        self.assertEqual(result["changed_needs_review"], 1)
        self.assertEqual(load_state(self.store)["bank_lines"].line("p1").amount, D("-10.00"))

    def test_refused_sync_saves_nothing(self):
        with self.assertRaises(BankReviewError):
            bank_review.sync_into_company(self.store, adapter=FakeAdapter([tx("p1")]), credential=CRED,
                                          consent=None, since="2026-01-01")
        self.assertNotIn("bank_lines", load_state(self.store))


class ReviewActionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Review")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(
            self.store, adapter=FakeAdapter([tx("p1", "-10.00", "Synthetic vendor", "2026-03-02"),
                                             tx("p2", "25.00", "Synthetic receipt", "2026-03-03"),
                                             tx("p3", "-7.00", "Synthetic other", "2026-03-04")]),
            credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)

    def test_categorise_requires_known_account(self):
        with self.assertRaises(BankReviewError):
            bank_review.categorise(self.store, "p1", "not-an-account", {INCOME})
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        self.assertEqual(load_state(self.store)["bank_lines"].line("p1").status, "categorised")

    def test_edit_line_saves_and_the_posting_uses_the_corrected_values(self):
        result = bank_review.edit_line(self.store, "p1", date="2026-03-05", amount="-11.25",
                                       description="Corrected vendor")
        self.assertEqual(result, {"provider_id": "p1", "date": "2026-03-05", "amount": "-11.25",
                                  "description": "Corrected vendor", "status": "unmatched",
                                  "category_account_id": None, "command_id": None,
                                  "fingerprint": FeedTransaction("p1", "2026-03-05", D("-11.25"),
                                                                 "Corrected vendor").fingerprint})
        self.assertEqual(read_postings(self.store), [])  # editing never posts
        line = load_state(self.store)["bank_lines"].line("p1")
        self.assertEqual((line.date, line.amount, line.description), ("2026-03-05", D("-11.25"), "Corrected vendor"))
        self.assertEqual(bank_review.read_book(self.store).line("p1"), line)
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")
        posting = read_postings(self.store)[0]
        self.assertEqual((posting["posted_on"], posting["splits"]),
                         ("2026-03-05", [[BANK, "-11.25"], [INCOME, "11.25"]]))

    def test_edit_line_refusals_change_nothing(self):
        before = load_state(self.store)["bank_lines"].digest()
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.edit_line(self.store, "p1", date="not-a-date")
        self.assertIn("Nothing was changed", str(ctx.exception))
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.edit_line(self.store, "missing", amount="-5.00")
        self.assertIn("Nothing was changed", str(ctx.exception))
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")
        posted = load_state(self.store)["bank_lines"].digest()
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.edit_line(self.store, "p1", amount="-99.00")
        self.assertIn("already posted", str(ctx.exception))
        self.assertIn("Nothing was changed", str(ctx.exception))
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), posted)
        self.assertEqual(load_state(self.store)["bank_lines"].line("p1").amount, D("-10.00"))

    def test_edit_line_checks_records_permission(self):
        before = load_state(self.store)["bank_lines"].digest()
        security.sign_in(self.path, {"username": "limited", "role": "user"})
        self.addCleanup(security.sign_out_all)
        with patch.object(bank_review.security, "permit",
                          side_effect=security.AccessDenied("Role 'user' may not records.")) as permit:
            with self.assertRaises(security.AccessDenied):
                bank_review.edit_line(self.store, "p1", amount="-12.00")
        permit.assert_called_once_with(self.path, "records")
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        # The role matrix gives "user" the records permission; the same signed-in session is allowed.
        security.sign_out_all()
        security.sign_in(self.path, {"username": "staff", "role": "user"})
        saved = bank_review.edit_line(self.store, "p1", amount="-12.00")
        self.assertEqual(saved["amount"], "-12.00")

    def test_post_refuses_without_category_and_writes_nothing(self):
        before = load_state(self.store)["bank_lines"].digest()
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.post_line(self.store, self.service, "p1", actor="test")
        self.assertIn("Nothing was posted", str(ctx.exception))
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        self.assertEqual(read_postings(self.store), [])

    def test_post_refuses_without_engine(self):
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        with self.assertRaises(BankReviewError) as ctx:
            bank_review.post_line(self.store, None, "p1", actor="test")
        self.assertIn("native GnuCash engine", str(ctx.exception))
        self.assertEqual(load_state(self.store)["bank_lines"].line("p1").status, "categorised")

    def test_post_goes_through_the_engine_and_is_recorded_once(self):
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        receipt = bank_review.post_line(self.store, self.service, "p1", actor="test")
        line = load_state(self.store)["bank_lines"].line("p1")
        self.assertEqual(line.status, "posted")
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["command_id"], line.command_id)
        self.assertEqual(postings[0]["splits"], [[BANK, "-10.00"], [INCOME, "10.00"]])
        self.assertTrue(receipt.generation > 0)
        with self.assertRaises(BankReviewError):
            bank_review.post_line(self.store, self.service, "p1", actor="test")  # already posted

    def test_match_links_an_existing_entry_without_posting(self):
        from aera.postings import record_posting
        from aera.models import PostingCommand, SplitInput
        command = PostingCommand("00000000-0000-0000-0000-00000000abcd", self.company_id(), "2026-03-03", "USD",
                                 "Existing entry", (SplitInput(BANK, "25.00"), SplitInput(INCOME, "-25.00")))
        record_posting(self.store, command)
        bank_review.match(self.store, "p2", command.command_id)
        self.assertEqual(load_state(self.store)["bank_lines"].line("p2").status, "matched")
        self.assertEqual(len(read_postings(self.store)), 1)  # no new posting

    def test_match_refuses_mismatched_entries_and_double_use(self):
        from aera.postings import record_posting
        from aera.models import PostingCommand, SplitInput
        wrong = PostingCommand("00000000-0000-0000-0000-00000000beef", self.company_id(), "2026-03-03", "USD",
                               "Wrong amount", (SplitInput(BANK, "26.00"), SplitInput(INCOME, "-26.00")))
        record_posting(self.store, wrong)
        with self.assertRaises(BankReviewError):
            bank_review.match(self.store, "p2", wrong.command_id)
        with self.assertRaises(BankReviewError):
            bank_review.match(self.store, "p2", "00000000-0000-0000-0000-00000000ffff")
        right = PostingCommand("00000000-0000-0000-0000-00000000cafe", self.company_id(), "2026-03-03", "USD",
                               "Right", (SplitInput(BANK, "25.00"), SplitInput(INCOME, "-25.00")))
        record_posting(self.store, right)
        bank_review.match(self.store, "p2", right.command_id)
        with self.assertRaises(BankReviewError):
            bank_review.match(self.store, "p3", right.command_id)

    def company_id(self):
        return self.store.read().metadata["company_id"]

    def _reconcile(self, statement_date, beginning, ending):
        """Show the preview, then confirm it (no audit entries: the synthetic company has no edits)."""
        preview = bank_review.reconciliation_preview(self.store, statement_date=statement_date, beginning=beginning,
                                                     ending=ending, audit_entries=[])
        return bank_review.reconcile_account(self.store, statement_date, beginning, ending, audit_entries=[],
                                             confirmed=preview)

    def test_reconciliation_saves_only_when_it_ties(self):
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")   # -10.00 on 2026-03-02
        with self.assertRaises(BankReviewError) as ctx:
            self._reconcile("2026-03-31", "100.00", "95.00")
        self.assertIn("does not tie", str(ctx.exception))
        self.assertNotIn("reconciliation", load_state(self.store))
        self._reconcile("2026-03-31", "100.00", "90.00")
        history = load_state(self.store)["reconciliation"]
        record = history.latest(BANK)
        self.assertEqual((record.statement_date, record.difference, record.cleared_ids), ("2026-03-31", D("0"), ("p1",)))

    def test_reconciliation_does_not_clear_the_same_line_twice(self):
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")
        self._reconcile("2026-03-31", "100.00", "90.00")
        self._reconcile("2026-04-30", "90.00", "90.00")  # nothing new to clear, ties
        second = load_state(self.store)["reconciliation"].latest(BANK)
        self.assertEqual(second.cleared_ids, ())



class MatchingCaseTests(unittest.TestCase):
    setUp = ReviewActionTests.setUp

    def test_look_alike_lines_are_listed_and_kept(self):
        bank_review.sync_into_company(
            self.store, adapter=FakeAdapter([tx("p9", "-10.00", "synthetic  vendor", "2026-03-02")]),
            credential=CRED, consent=CONSENT, since="2026-01-01")
        (group,) = bank_review.possible_duplicates(load_state(self.store)["bank_lines"])
        self.assertEqual(sorted(line.provider_id for line in group), ["p1", "p9"])

    def test_deposit_net_of_fee_posts_and_matches_the_line(self):
        posted = []  # the demo ledger has only two accounts, so the command is captured here
        with mock.patch("aera.postings.post_and_record", lambda _s, _p, command, **_k: posted.append(command)):
            bank_review.post_net_of_fee(self.store, self.service, "p2", gross="26.00", clearing_account=INCOME,
                                        fee_account=EXPENSE, actor="Test")
        self.assertEqual([(x.account_id, x.value) for x in posted[0].splits],
                         [(BANK, "25.00"), (EXPENSE, "1.00"), (INCOME, "-26.00")])
        self.assertEqual(load_state(self.store)["bank_lines"].line("p2").status, "matched")

    def test_deposit_net_of_fee_needs_a_larger_gross(self):
        for gross in ("25.00", "20", "x"):
            with self.assertRaisesRegex(BankReviewError, "Nothing was posted"):
                bank_review.post_net_of_fee(self.store, self.service, "p2", gross=gross, clearing_account="c",
                                            fee_account="f", actor="Test")


class SameDayChangeWindowTests(unittest.TestCase):
    """A change made later the same UTC day as a reconciliation is listed at the next reconciliation."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Same Day")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([tx("p1", "-10.00", "Synthetic", "2026-03-02")]),
                                      credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")

    @staticmethod
    def _audit(timestamp, sequence, previous_hash):
        from aera.audit_log import _hash_of
        entry = {"sequence": sequence, "timestamp": timestamp, "actor": "synthetic-user", "command_id": "cmd-1",
                 "action": "delete", "transaction_id": "txn-1",
                 "before": {"posted_on": "2026-03-02", "description": "Synthetic", "splits": [
                     {"account_id": BANK, "value": "5.00", "memo": ""}, {"account_id": INCOME, "value": "-5.00",
                                                                           "memo": ""}]},
                 "after": {}, "reason": "Synthetic removal", "reconciled_touched": True,
                 "previous_hash": previous_hash}
        entry["entry_hash"] = _hash_of(entry)
        return entry

    def test_change_made_later_the_same_day_as_the_reconciliation_is_listed(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        saved_at = datetime(2026, 3, 31, 12, 0, tzinfo=timezone.utc)
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-03-31", beginning="100.00",
                                                     ending="90.00", audit_entries=[])
        with patch.object(bank_review, "_utc_now", return_value=saved_at.isoformat()):
            bank_review.reconcile_account(self.store, "2026-03-31", "100.00", "90.00", audit_entries=[],
                                          confirmed=preview)
        saved = load_state(self.store)["reconciliation"].latest(BANK)
        self.assertEqual(saved.reconciled_at, saved_at.isoformat())
        self.assertEqual(saved.beginning, D("100.00"))
        # Made at 15:00 UTC on the same day, after the save at 12:00 UTC.
        later = [self._audit("2026-03-31T15:00:00+00:00", 1, "0" * 64)]
        # Made before the save on the same day: must not be listed.
        earlier = [self._audit("2026-03-31T09:00:00+00:00", 1, "0" * 64)]
        watch_later = bank_review.reconciliation_watch(self.store, as_of="2026-04-30", audit_entries=later)
        watch_earlier = bank_review.reconciliation_watch(self.store, as_of="2026-04-30", audit_entries=earlier)
        self.assertEqual([c.sequence for c in watch_later.changes], [1])
        self.assertEqual(watch_earlier.changes, ())
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-04-30", beginning="90.00",
                                                     ending="85.00", audit_entries=later)
        self.assertEqual([c.sequence for c in preview.balance.changes], [1])
        self.assertEqual(preview.balance.adjustment, D("-5.00"))
        self.assertTrue(preview.balanced)

if __name__ == "__main__":
    unittest.main()
