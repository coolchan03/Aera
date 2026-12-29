"""An employee starts with one state; more states or employers are added later and picked per pay run."""
import unittest

from aera.ui.worksheet_logic import for_state

SAVED = {"employee_id": "E-1", "name": "Sam", "state": "TX", "suta_rate": "2.7", "state_extra": "5",
         "other_states": [["E-1", "ms", "Example Two LLC", "2026-07-01", "1.2", "6000"]]}


class ForStateTests(unittest.TestCase):
    def test_home_state_is_unchanged(self):
        self.assertIs(for_state(SAVED, "tx"), SAVED)
        self.assertIs(for_state(SAVED, ""), SAVED)

    def test_another_state_takes_its_own_answers(self):
        row = for_state(SAVED, "MS", "2026-08-01")
        self.assertEqual((row["state"], row["suta_rate"], row["state_extra"]), ("MS", "1.2", ""))

    def test_a_state_not_set_up_or_not_started_is_refused(self):
        for state, day in (("CA", "2026-08-01"), ("MS", "2026-06-30")):
            with self.assertRaises(ValueError):
                for_state(SAVED, state, day)


if __name__ == "__main__":
    unittest.main()
