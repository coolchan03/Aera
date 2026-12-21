"""Split dimensions survive posting/reopen and forecast versions persist in the company file."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import forecast_versions, reports
from aera.company import CompanyService, command_from_dict
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.report_view import splits_from_postings
from aera.user_flows import _splits


class DimensionPostingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Dimensions.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic dimensions")
        self.company_id = CompanyStore(self.path).read().metadata["company_id"]

    def _command(self, project, amount):
        return PostingCommand(str(uuid4()), self.company_id, "2026-03-01", "USD", "Synthetic " + project,
                              (SplitInput(DemoEngine.BANK, amount, "", {"project": project}),
                               SplitInput(DemoEngine.INCOME, "-" + amount, "", {"project": project})))

    def test_dimensions_are_saved_reopened_and_filtered(self):
        post_and_record(self.service, self.path, self._command("A", "10.00"), actor="synthetic")
        post_and_record(self.service, self.path, self._command("B", "25.00"), actor="synthetic")
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(postings[0]["splits"][0][2], {"project": "A"})
        self.assertEqual(postings[1]["splits"][1][2], {"project": "B"})
        splits = splits_from_postings(postings)
        pnl = reports.profit_and_loss(splits, {DemoEngine.BANK: "BANK", DemoEngine.INCOME: "INCOME"},
                                      "2026-01-01", "2026-12-31", 2, filters={"project": "A"})
        self.assertEqual(pnl.income[DemoEngine.INCOME].amount, D("10.00"))
        flow_splits = _splits(postings)
        self.assertEqual([s.dimensions for s in flow_splits],
                         [{"project": "A"}, {"project": "A"}, {"project": "B"}, {"project": "B"}])

    def test_command_json_round_trip_keeps_dimensions_and_refuses_bad_ones(self):
        command = self._command("A", "10.00")
        data = {"command_id": command.command_id, "company_id": command.company_id,
                "posted_on": command.posted_on, "currency": "USD", "description": command.description,
                "splits": [{"account_id": s.account_id, "value": s.value, "memo": s.memo,
                            "dimensions": dict(s.dimensions)} for s in command.splits]}
        parsed = command_from_dict(data)
        self.assertEqual(parsed.splits[0].dimensions, (("project", "A"),))
        for bad in ({"project": ""}, {"project": 5}, {"": "A"}, {"project": "A", "class": "B" * 201}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                SplitInput(DemoEngine.BANK, "1.00", "", bad)


class ForecastStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Forecast.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic bytes")

    def test_versions_persist_and_reload(self):
        first = forecast_versions.save_forecast_version(
            self.store, "plan", {("Customer A", "2026-01"): D("100.00")}, created_by="alice")
        self.assertEqual(first.version, 1)
        reopened = CompanyStore(self.path)
        book = forecast_versions.load_forecast_book(reopened)
        self.assertEqual(book.latest("plan"), first)
        second = forecast_versions.save_forecast_version(
            reopened, "plan", {("Customer A", "2026-01"): D("120.00")}, created_by="bob",
            reason="new contract")
        self.assertEqual(second.version, 2)
        again = forecast_versions.load_forecast_book(CompanyStore(self.path))
        self.assertEqual([v.version for v in again.history("plan")], [1, 2])
        self.assertEqual(again.latest("plan").lines[("Customer A", "2026-01")], D("120.00"))
        with self.assertRaises(forecast_versions.ForecastVersionError):
            forecast_versions.save_forecast_version(
                reopened, "plan", {("Customer A", "2026-01"): D("130.00")}, created_by="bob")
        self.assertEqual(len(forecast_versions.load_forecast_book(CompanyStore(self.path)).versions), 2)

    def test_identical_save_does_not_add_a_version(self):
        forecast_versions.save_forecast_version(
            self.store, "plan", {("Customer A", "2026-01"): D("100.00")}, created_by="alice")
        same = forecast_versions.save_forecast_version(
            CompanyStore(self.path), "plan", {("Customer A", "2026-01"): D("100.00")}, created_by="alice")
        self.assertEqual(same.version, 1)
        self.assertEqual(len(forecast_versions.load_forecast_book(CompanyStore(self.path)).versions), 1)


if __name__ == "__main__":
    unittest.main()
