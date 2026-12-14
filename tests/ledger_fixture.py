"""Synthetic native-inspection details for report and check tests.

The shape matches what the GnuCash worker returns. It is test data only and is
never used as a ledger by the application.
"""
from itertools import count

from aera.ledger import LedgerView
from aera.templates import TEMPLATES

_ids = count(1)


def _id():
    return f"{next(_ids):032x}"


class Book:
    def __init__(self, template="sole_proprietorship"):
        self.template = template
        self.root = _id()
        self.accounts = [{"id": self.root, "name": "Synthetic", "code": "", "type": "ROOT",
                          "parent_id": None, "placeholder": True}]
        self.by_code = {}
        for item in TEMPLATES[template]:
            identity = _id()
            parent = self.root if item.parent_code is None else self.by_code[item.parent_code]
            self.accounts.append({"id": identity, "name": item.name, "code": item.code,
                                  "type": item.account_type, "parent_id": parent,
                                  "placeholder": item.placeholder})
            self.by_code[item.code] = identity
        self.transactions = []

    def post(self, posted_on, description, *legs, reconcile="n"):
        """legs: (account_code, cents) pairs, debits positive."""
        transaction = {"id": _id(), "posted_on": posted_on, "description": description, "splits": []}
        for code, cents in legs:
            transaction["splits"].append({"id": _id(), "account_id": self.by_code[code],
                                          "value": {"num": cents, "denom": 100}, "memo": "",
                                          "reconcile": reconcile})
        assert sum(s["value"]["num"] for s in transaction["splits"]) == 0
        self.transactions.append(transaction)
        return transaction

    def details(self):
        return {"accounts": self.accounts, "transactions": self.transactions}

    def view(self):
        return LedgerView.from_native(self.details(), template=self.template)
