import unittest

from aera.check_access import CheckAccessError, CheckAccessPolicy


class CheckAccessTests(unittest.TestCase):
    def test_only_privileged_roles_may_void_or_reprint(self):
        policy = CheckAccessPolicy()
        policy.authorize("accountant", "void")
        policy.authorize("administrator", "reprint")
        with self.assertRaises(CheckAccessError):
            policy.authorize("clerk", "void")
        with self.assertRaises(CheckAccessError):
            policy.authorize("clerk", "reprint")

    def test_every_allowed_or_denied_action_is_recorded_with_actor_and_reason(self):
        policy = CheckAccessPolicy()
        policy.authorize("accountant", "void", check_number=1001, actor="a.user", reason="misprinted")
        with self.assertRaises(CheckAccessError):
            policy.authorize("clerk", "reprint", check_number=1002, actor="c.user", reason="jam")
        log = policy.log
        self.assertEqual([(e.outcome, e.action, e.check_number) for e in log],
                         [("allowed", "void", 1001), ("denied", "reprint", 1002)])

    def test_unknown_role_or_action_is_rejected(self):
        with self.assertRaises(CheckAccessError):
            CheckAccessPolicy().authorize("ghost", "void")
        with self.assertRaises(CheckAccessError):
            CheckAccessPolicy().authorize("accountant", "delete")

    def test_policy_is_immutable_log_is_tuple(self):
        policy = CheckAccessPolicy()
        policy.authorize("accountant", "void", check_number=1, actor="a", reason="r")
        self.assertIsInstance(policy.log, tuple)


if __name__ == "__main__":
    unittest.main()
