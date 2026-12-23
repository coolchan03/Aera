import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import security
from aera.company import CompanyService
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.shell import MainWindow
from tests.test_company import WorkflowOnlyEngine

APP = QApplication.instance() or QApplication([])
PASSWORD = "synthetic-pass-1"


class SignInTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(security.sign_out_all)
        self.path = Path(folder.name) / "Users.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.service.create(self.path, name="Synthetic")
        self.window = MainWindow(Path(folder.name) / "config")
        self.addCleanup(self.window.close)

    def add_users(self):
        store = CompanyStore(self.path)
        security.create_user(store, "boss", PASSWORD, role="admin")
        security.create_user(store, "clerk", PASSWORD, role="user")

    def open_as(self, answer):
        with mock.patch.object(MainWindow, "ask_sign_in", return_value=answer) as asked:
            opened = self.window._open_path_or_report(self.path)
        return opened, asked

    def test_a_company_without_users_opens_without_asking(self):
        opened, asked = self.open_as(None)
        self.assertTrue(opened)
        asked.assert_not_called()

    def test_wrong_password_or_cancel_keeps_the_company_closed(self):
        self.add_users()
        for answer in (None, ("boss", "wrong-password")):
            opened, _ = self.open_as(answer)
            self.assertFalse(opened)
            self.assertIsNone(self.window.workspace)
        self.assertEqual(self.window.settings.recent_companies, ())

    def test_signed_in_name_and_role_are_applied(self):
        self.add_users()
        opened, _ = self.open_as(("clerk", PASSWORD))
        self.assertTrue(opened)
        self.assertEqual(security.permit(self.path, "post"), "clerk")
        for action in ("edit", "delete", "accounts", "reconcile", "payroll"):
            with self.assertRaises(security.AccessDenied):
                security.permit(self.path, action)

    def test_the_company_service_refuses_what_the_role_may_not_do(self):
        self.add_users()
        self.open_as(("clerk", PASSWORD))
        before = CompanyStore(self.path).read().generation
        with self.assertRaises(security.AccessDenied):
            self.service.create_account(self.path, command_id=str(uuid4()), name="X", account_type="EXPENSE",
                                        parent_id="0" * 32, expected_generation=before, actor="ui",
                                        approved=True)
        with self.assertRaises(security.AccessDenied):
            self.service.delete_transaction(self.path, command_id=str(uuid4()), transaction_id="a" * 32,
                                            reason="synthetic", expected_generation=before, actor="ui",
                                            approved=True)
        self.assertEqual(CompanyStore(self.path).read().generation, before)

    def test_services_refuse_payroll_backup_and_password_changes_for_the_user_role(self):
        self.add_users()
        self.open_as(("clerk", PASSWORD))
        workspace = self.window.workspace
        for call in (lambda: services.approve_pay_run(workspace, "run", "clerk"),
                     lambda: services.clear_payroll_account(workspace, "net_pay", "why"),
                     lambda: services.create_backup(workspace, str(self.path.parent / "b")),
                     lambda: services.change_company_password(workspace, "another-pass-1"),
                     lambda: services.save_backup_schedule(workspace, str(self.path.parent)),
                     lambda: services.run_backup_schedule(workspace, force=True)):
            with self.assertRaises(security.AccessDenied):
                call()

    def test_refusal_is_also_a_value_error_so_screens_show_it(self):
        self.assertTrue(issubclass(security.AccessDenied, ValueError))
        self.assertTrue(issubclass(security.AccessDenied, PermissionError))

    def test_closing_the_company_signs_out(self):
        self.add_users()
        self.open_as(("clerk", PASSWORD))
        self.window.close_company()
        self.assertIsNone(security.permit(self.path, "delete"))
