import unittest

from aera.permissions import PermissionBook, PermissionDenied, Role, UserPermissions


class PermissionTests(unittest.TestCase):
    def test_accountant_can_post_but_viewer_cannot(self):
        accountant = UserPermissions("alice", Role.ACCOUNTANT, ("company-1",))
        viewer = UserPermissions("bob", Role.VIEWER)
        self.assertTrue(accountant.authorize("post_journal", company_id="company-1"))
        with self.assertRaises(PermissionDenied):
            viewer.authorize("post_journal")

    def test_viewer_can_prepare_company_scoped_nonmutating_proposals(self):
        viewer = UserPermissions("agent", Role.VIEWER, ("company-1",))
        self.assertTrue(viewer.authorize("prepare_proposals", company_id="company-1"))
        with self.assertRaises(PermissionDenied):
            viewer.authorize("prepare_proposals")
        with self.assertRaises(PermissionDenied):
            viewer.authorize("prepare_proposals", company_id="company-2")

    def test_non_admin_sensitive_actions_require_company_scope(self):
        accountant = UserPermissions("alice", Role.ACCOUNTANT)
        with self.assertRaises(PermissionDenied):
            accountant.authorize("post_journal")
        with self.assertRaises(PermissionDenied):
            accountant.authorize("create_backup")
        with self.assertRaises(PermissionDenied):
            accountant.authorize("view_bank_feed")

    def test_company_owned_feed_and_attachment_actions_require_scope(self):
        accountant = UserPermissions("alice", Role.ACCOUNTANT)
        for action in ("manage_bank_feed",):
            with self.subTest(action=action), self.assertRaises(PermissionDenied):
                accountant.authorize(action)
        scoped = UserPermissions("alice", Role.ACCOUNTANT, ("company-1",))
        for action in ("manage_bank_feed",):
            with self.subTest(action=action):
                self.assertTrue(scoped.authorize(action, company_id="company-1"))

    def test_restore_requires_admin(self):
        with self.assertRaises(PermissionDenied):
            UserPermissions("alice", Role.ACCOUNTANT).authorize("restore_backup")

    def test_malformed_or_whitespace_actions_fail_closed(self):
        permissions = UserPermissions("alice", Role.ACCOUNTANT)
        with self.assertRaises(PermissionDenied):
            permissions.authorize(["post_journal"])
        self.assertTrue(permissions.authorize(" view "))

    def test_company_scope_is_required_for_non_admin_sensitive_access(self):
        accountant = UserPermissions("alice", Role.ACCOUNTANT, ("company-1",))
        self.assertTrue(accountant.authorize("post_journal", company_id="company-1"))
        with self.assertRaises(PermissionDenied):
            accountant.authorize("post_journal", company_id="company-2")
        with self.assertRaises(PermissionDenied):
            accountant.authorize("post_journal", company_id=" ")

    def test_admin_can_access_a_company_without_an_explicit_scope(self):
        self.assertTrue(UserPermissions("root", Role.ADMIN).authorize(
            "restore_backup", company_id="company-1"))

    def test_permission_book_requires_admin_and_retains_user_history(self):
        book = PermissionBook()
        admin = UserPermissions("root", Role.ADMIN)
        viewer = book.add(admin, "alice", Role.VIEWER, ("company-1",))
        self.assertTrue(viewer.authorize("view", company_id="company-1"))
        self.assertIs(book.authorize_user("alice", "view", company_id="company-1"), viewer)
        with self.assertRaises(PermissionDenied):
            book.authorize_user("alice", "post_journal", company_id="company-1")
        updated = book.update(admin, " alice ", Role.ACCOUNTANT, ("company-1", "company-2"))
        self.assertEqual(updated.role, Role.ACCOUNTANT)
        removed = book.remove(admin, "alice")
        self.assertEqual(removed.user_id, "alice")
        self.assertEqual([event["action"] for event in book.history],
                         ["added", "updated", "removed"])
        with self.assertRaises(TypeError):
            book.history[0]["action"] = "changed"
        with self.assertRaises(PermissionDenied):
            book.add(UserPermissions("viewer", Role.VIEWER), "bob", Role.VIEWER)

    def test_permission_book_preserves_a_last_admin(self):
        book = PermissionBook()
        admin = UserPermissions("root", Role.ADMIN)
        book.add(admin, "root", Role.ADMIN)
        with self.assertRaises(PermissionDenied):
            book.update(admin, "root", Role.ACCOUNTANT)
        with self.assertRaises(PermissionDenied):
            book.remove(admin, "root")


if __name__ == "__main__":
    unittest.main()
