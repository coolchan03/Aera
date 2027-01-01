"""Changes to customers, vendors, products and settings lists are kept with who made them."""
import unittest

import test_sales_and_statements as base
from aera import list_status, party_book, security
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def trail(self):
        return [tuple(r) for r in services.run_report(self.ws, "audit_trail", "2000-01-01", "2999-12-31").rows[1:]]

    def history(self):
        return load_state(CompanyStore(self.ws.path)).get("list_history") or []

    def test_contact_edits_say_who_and_what(self):
        store = CompanyStore(self.ws.path)
        party = services.list_parties(self.ws)[0]
        with security.request_scope(self.ws.path, "admin", "dana"):
            party_book.save_party(store, dict(party, phone="555-0100"), party["id"])
        last = self.history()[-1]
        self.assertEqual((last["who"], last["record"]), ("dana", "Cash sales"))
        self.assertEqual(last["change"], "phone: blank to 555-0100")
        row = next(r for r in self.trail() if "555-0100" in r[4])
        self.assertEqual(row[1:3], ("dana", "contact changed"))

    def test_saving_without_a_change_adds_nothing(self):
        store, party = CompanyStore(self.ws.path), services.list_parties(self.ws)[0]
        before = self.history()
        party_book.save_party(store, party, party["id"])
        self.assertEqual(self.history(), before)

    def test_worksheet_rows_inactive_marks_and_merges(self):
        store = CompanyStore(self.ws.path)
        update_group(store, "products", dict, lambda _c: ({"products": [["Widget", "25.00"]]}, None))
        update_group(store, "products", dict, lambda _c: ({"products": [["Widget", "30.00"]]}, None))
        self.assertIn("25.00 to 30.00", self.history()[-1]["change"])
        keep = services.list_parties(self.ws)[0]["id"]
        other = party_book.save_party(store, {"kind": "customer", "name": "Twice"})["id"]
        list_status.set_inactive(store, "parties", other)
        self.assertEqual((self.history()[-1]["record"], self.history()[-1]["change"]), ("Twice", "marked inactive"))
        party_book.merge_parties(store, other, keep)
        self.assertEqual(self.history()[-1]["change"], "merged into Cash sales")

    def test_history_cannot_be_dropped_by_an_ordinary_save(self):
        store = CompanyStore(self.ws.path)
        party_book.save_party(store, {"kind": "customer", "name": "Second"})
        count = len(self.history())
        update_group(store, "parties", list, lambda _c: ([], None))
        self.assertEqual(len(self.history()), count + 2)  # both contacts removed, both noted


if __name__ == "__main__":
    unittest.main()
