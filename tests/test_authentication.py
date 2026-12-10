import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aera.authentication import AuthenticationError, AuthenticationStore
from aera.permissions import PermissionDenied, Role


class AuthenticationTests(unittest.TestCase):
    def test_bootstrap_login_scoped_session_and_logout_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "auth.sqlite"
            now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
            auth = AuthenticationStore(path)
            auth.bootstrap_admin("owner", "A long synthetic password 2026")
            owner = auth.login("owner", "A long synthetic password 2026", now=now)
            auth.add_user(owner.token, "reviewer", "Another long synthetic password 2026",
                          Role.VIEWER, ("company-1",), now=now)
            reviewer = AuthenticationStore(path).login(
                "reviewer", "Another long synthetic password 2026", now=now)
            self.assertEqual(reviewer.permissions.role, Role.VIEWER)
            self.assertTrue(reviewer.permissions.authorize("view", company_id="company-1"))
            with self.assertRaises(PermissionDenied):
                reviewer.permissions.authorize("post_journal", company_id="company-1")
            self.assertEqual(AuthenticationStore(path).authenticate(reviewer.token, now=now).user_id,
                             "reviewer")
            self.assertNotIn(reviewer.token.encode(), path.read_bytes())
            auth.logout(reviewer.token)
            with self.assertRaises(AuthenticationError):
                auth.authenticate(reviewer.token, now=now)

    def test_wrong_password_expired_and_idle_sessions_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            auth = AuthenticationStore(Path(directory) / "auth.sqlite", idle_timeout_seconds=60,
                                       session_lifetime_seconds=120)
            start = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
            auth.bootstrap_admin("owner", "A long synthetic password 2026")
            with self.assertRaises(AuthenticationError):
                auth.login("owner", "incorrect synthetic password", now=start)
            session = auth.login("owner", "A long synthetic password 2026", now=start)
            with self.assertRaises(AuthenticationError):
                auth.authenticate(session.token, now=start + timedelta(seconds=61))
            session = auth.login("owner", "A long synthetic password 2026", now=start)
            with self.assertRaises(AuthenticationError):
                auth.authenticate(session.token, now=start + timedelta(seconds=121))

    def test_password_rotation_and_admin_reset_revoke_existing_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            auth = AuthenticationStore(Path(directory) / "auth.sqlite")
            start = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
            auth.bootstrap_admin("owner", "Original synthetic password 2026")
            owner = auth.login("owner", "Original synthetic password 2026", now=start)
            auth.add_user(owner.token, "staff", "Staff synthetic password 2026", Role.BOOKKEEPER,
                          ("company-1",), now=start)
            staff = auth.login("staff", "Staff synthetic password 2026", now=start)
            auth.rotate_password(staff.token, "Staff synthetic password 2026",
                                 "Rotated synthetic password 2026", now=start)
            with self.assertRaises(AuthenticationError):
                auth.authenticate(staff.token, now=start)
            rotated_session = auth.login("staff", "Rotated synthetic password 2026", now=start)
            self.assertEqual(rotated_session.permissions.role, Role.BOOKKEEPER)
            auth.reset_password(owner.token, "staff", "Admin reset synthetic password 2026",
                                now=start + timedelta(seconds=1))
            with self.assertRaises(AuthenticationError):
                auth.authenticate(rotated_session.token, now=start + timedelta(seconds=1))
            self.assertEqual(auth.authenticate(owner.token, now=start + timedelta(seconds=1)).user_id,
                             "owner")
            self.assertEqual(auth.login("staff", "Admin reset synthetic password 2026",
                                        now=start + timedelta(seconds=1)).user_id, "staff")

    def test_non_admin_cannot_create_users_or_reset_passwords(self):
        with tempfile.TemporaryDirectory() as directory:
            auth = AuthenticationStore(Path(directory) / "auth.sqlite")
            now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
            auth.bootstrap_admin("owner", "A long synthetic password 2026")
            owner = auth.login("owner", "A long synthetic password 2026", now=now)
            auth.add_user(owner.token, "staff", "Staff synthetic password 2026", Role.BOOKKEEPER,
                          ("company-1",), now=now)
            staff = auth.login("staff", "Staff synthetic password 2026", now=now)
            with self.assertRaises(PermissionDenied):
                auth.add_user(staff.token, "intruder", "Intruder synthetic password 2026",
                              Role.ADMIN, now=now)
            with self.assertRaises(PermissionDenied):
                auth.reset_password(staff.token, "owner", "Changed synthetic password 2026",
                                   now=now)


if __name__ == "__main__":
    unittest.main()
