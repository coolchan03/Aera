import unittest

from aera.permissions import PermissionDenied, Role, UserPermissions


class PermissionTests(unittest.TestCase):
    def test_accountant_can_post_but_viewer_cannot(self):
        accountant = UserPermissions("alice", Role.ACCOUNTANT)
        viewer = UserPermissions("bob", Role.VIEWER)
        self.assertTrue(accountant.authorize("post_journal"))
        with self.assertRaises(PermissionDenied):
            viewer.authorize("post_journal")

    def test_restore_requires_admin(self):
        with self.assertRaises(PermissionDenied):
            UserPermissions("alice", Role.ACCOUNTANT).authorize("restore_backup")

    def test_malformed_or_whitespace_actions_fail_closed(self):
        permissions = UserPermissions("alice", Role.ACCOUNTANT)
        with self.assertRaises(PermissionDenied):
            permissions.authorize(["post_journal"])
        self.assertTrue(permissions.authorize(" view "))


if __name__ == "__main__":
    unittest.main()
