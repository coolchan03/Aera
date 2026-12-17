import asyncio
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest

from mcp import Client

from aera.agent_tools import create_aera_mcp_server
from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import AccountView, BookView
from aera.permissions import Role, UserPermissions
from aera.reports import ReportEngine


class AgentToolTests(unittest.TestCase):
    class Engine:
        @staticmethod
        def _book(company_id):
            return BookView(company_id, "USD", 100, (
                AccountView("a" * 32, company_id, "USD", 100, "ASSET"),
                AccountView("b" * 32, company_id, "USD", 100, "INCOME"),
            ))

        def create(self, profile, _template):
            return NativeResult(b"TEST-ONLY", self._book(profile.company_id), details={
                "accounts": [{"id": "a" * 32, "type": "BANK"},
                             {"id": "b" * 32, "type": "INCOME"}],
                "transactions": []})

        def inspect(self, payload, metadata):
            return NativeResult(payload, self._book(metadata["company_id"]), details={
                "accounts": [{"id": "a" * 32, "type": "BANK"},
                             {"id": "b" * 32, "type": "INCOME"}],
                "transactions": []})

    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="agent-tools-", dir=runtime)
        self.path = Path(self.folder.name) / "Agent.aera"
        self.service = CompanyService(self.Engine())
        self.service.create(self.path, name="Agent Test Company")
        snapshot, _ = self.service.inspect(self.path)
        self.company_id = snapshot.metadata["company_id"]

    def tearDown(self):
        self.folder.cleanup()

    @staticmethod
    def tool_data(result):
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(result.content[0].text)

    def test_mcp_server_exposes_scoped_reads_and_only_validated_proposals(self):
        permissions = UserPermissions("agent-user", Role.BOOKKEEPER, (self.company_id,))

        def report_provider(snapshot, native, _kind, start, end, basis):
            return ReportEngine().build((), basis=basis, generation=snapshot.generation,
                                        book_hash=snapshot.payload_hash,
                                        period_start=start, period_end=end)

        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path, permissions=permissions,
            report_provider=report_provider)

        async def exercise():
            async with Client(server, raise_exceptions=True) as client:
                tools = await client.list_tools()
                names = {tool.name for tool in tools.tools}
                self.assertEqual(names, {"get_company_overview", "get_financial_report",
                                         "validate_journal_proposal"})
                overview = await client.call_tool("get_company_overview", {})
                self.assertEqual(self.tool_data(overview)["company_id"], self.company_id)
                report = await client.call_tool("get_financial_report", {
                    "report_type": "trial_balance", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "accrual"})
                self.assertEqual(self.tool_data(report)["book_hash"], self.service.inspect(self.path)[0].payload_hash)
                proposal = await client.call_tool("validate_journal_proposal", {
                    "command": {"command_id": "33333333-3333-4333-8333-333333333333",
                                "company_id": self.company_id,
                                "posted_on": "2026-01-15", "currency": "USD",
                                "description": "AI prepared draft",
                                "splits": [{"account_id": "a" * 32, "value": "10.00"},
                                           {"account_id": "b" * 32, "value": "-10.00"}]},
                    "reason": "Categorize reviewed source transaction"})
                self.assertEqual(self.tool_data(proposal)["status"], "requires_human_approval")
                self.assertEqual(self.service.inspect(self.path)[0].generation, 0)

        asyncio.run(exercise())

    def test_viewer_can_prepare_a_nonmutating_proposal_without_post_permission(self):
        permissions = UserPermissions("read-only-agent", Role.VIEWER, (self.company_id,))
        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path, permissions=permissions,
            report_provider=lambda *_args: ReportEngine().build(
                (), basis="accrual", generation=0, book_hash=self.service.inspect(self.path)[0].payload_hash,
                period_start=date(2026, 1, 1), period_end=date(2026, 1, 31)))

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("validate_journal_proposal", {
                    "command": {"command_id": "33333333-3333-4333-8333-333333333333",
                                "company_id": self.company_id,
                                "posted_on": "2026-01-15", "currency": "USD",
                                "description": "AI prepared draft",
                                "splits": [{"account_id": "a" * 32, "value": "10.00"},
                                           {"account_id": "b" * 32, "value": "-10.00"}]},
                    "reason": "Review categorized source"})
                self.assertEqual(self.tool_data(result)["status"], "requires_human_approval")
                self.assertEqual(self.service.inspect(self.path)[0].generation, 0)

        asyncio.run(exercise())

    def test_default_native_report_provider_serves_accrual_reports(self):
        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path,
            permissions=UserPermissions("agent-user", Role.VIEWER, (self.company_id,)))

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("get_financial_report", {
                    "report_type": "trial_balance", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "accrual"})
                data = self.tool_data(result)
                self.assertEqual(data["report_type"], "trial_balance")
                self.assertEqual(data["book_hash"], self.service.inspect(self.path)[0].payload_hash)

        asyncio.run(exercise())

    def test_default_native_report_provider_uses_bound_durable_ar_ap_for_cash_reports(self):
        from aera.ar_ap import ArApBook, SQLiteArApStore
        ar_store = SQLiteArApStore(Path(self.folder.name) / "AgentArAp.sqlite")
        ar_book = ArApBook(store=ar_store, create=True)
        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path,
            permissions=UserPermissions("agent-user", Role.VIEWER, (self.company_id,)),
            ar_ap_book=ar_book)

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("get_financial_report", {
                    "report_type": "income_summary", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "cash"})
                data = self.tool_data(result)
                self.assertEqual(data["basis"], "cash")
                self.assertEqual(data["data"], {})

        asyncio.run(exercise())

    def test_default_native_report_provider_uses_bound_durable_schedule_books(self):
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.schedules import PrepaidSchedule, SQLitePrepaidScheduleStore
        ar_book = ArApBook(store=SQLiteArApStore(Path(self.folder.name) / "ScheduleArAp.sqlite"),
                           create=True)
        schedule = PrepaidSchedule(
            "prepaid", company_id=self.company_id,
            store=SQLitePrepaidScheduleStore(Path(self.folder.name) / "Schedules.sqlite"), create=True)
        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path,
            permissions=UserPermissions("agent-user", Role.VIEWER, (self.company_id,)),
            ar_ap_book=ar_book, schedule_books=(schedule,))

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("get_financial_report", {
                    "report_type": "income_summary", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "cash"})
                self.assertEqual(self.tool_data(result)["data"], {})

        asyncio.run(exercise())

    def test_default_native_report_provider_uses_bound_tax_overlay_book(self):
        from aera.tax_overlays import SQLiteTaxOverlayStore, TaxOverlayBook
        overlay_book = TaxOverlayBook(
            self.company_id,
            store=SQLiteTaxOverlayStore(Path(self.folder.name) / "TaxOverlays.sqlite"), create=True)
        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path,
            permissions=UserPermissions("agent-user", Role.VIEWER, (self.company_id,)),
            tax_overlay_book=overlay_book)

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("get_financial_report", {
                    "report_type": "income_summary", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "tax"})
                self.assertEqual(self.tool_data(result)["basis"], "tax")
                self.assertEqual(self.tool_data(result)["data"], {})

        asyncio.run(exercise())

    def test_stale_report_snapshot_is_not_exposed_to_the_agent(self):
        permissions = UserPermissions("agent-user", Role.VIEWER, (self.company_id,))
        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path, permissions=permissions,
            report_provider=lambda _snapshot, _native, _kind, start, end, basis:
                ReportEngine().build((), basis=basis, generation=0, book_hash="f" * 64,
                                     period_start=start, period_end=end))

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("get_financial_report", {
                    "report_type": "trial_balance", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "accrual"})
                self.assertTrue(result.is_error)
                self.assertIn("stale", result.content[0].text)

        asyncio.run(exercise())

    def test_a_library_error_message_is_not_shown_to_the_agent(self):
        permissions = UserPermissions("agent-user", Role.VIEWER, (self.company_id,))

        def failing_provider(*_args):
            raise ValueError("library detail /secret/path/company.aera")

        server = create_aera_mcp_server(
            company_service=self.service, company_path=self.path, permissions=permissions,
            report_provider=failing_provider)

        async def exercise():
            async with Client(server) as client:
                result = await client.call_tool("get_financial_report", {
                    "report_type": "trial_balance", "period_start": "2026-01-01",
                    "period_end": "2026-01-31", "basis": "accrual"})
                self.assertTrue(result.is_error)
                self.assertNotIn("/secret/path", result.content[0].text)
                invalid = await client.call_tool("get_financial_report", {
                    "report_type": "trial_balance", "period_start": "2026-02-01",
                    "period_end": "2026-01-31", "basis": "accrual"})
                self.assertTrue(invalid.is_error)
                self.assertIn("Report period is invalid", invalid.content[0].text)

        asyncio.run(exercise())
