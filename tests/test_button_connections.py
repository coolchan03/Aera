"""A button's clicked signal passes True/False to a slot that has an optional argument, which then arrives as
data (a file name, a form's values). Every such connection must go through a lambda."""
import ast
import pathlib
import unittest

UI = pathlib.Path(__file__).resolve().parents[1] / "src" / "aera" / "ui"


class Tests(unittest.TestCase):
    def test_no_button_is_connected_straight_to_a_slot_with_an_optional_argument(self):
        found = []
        for path in UI.rglob("*.py"):
            for cls in [n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.ClassDef)]:
                optional = {f.name for f in cls.body
                            if isinstance(f, ast.FunctionDef) and len(f.args.args) > 1 and f.args.defaults}
                for call in ast.walk(cls):
                    if (isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "connect" and call.args
                            and getattr(call.func.value, "attr", "") in ("clicked", "triggered")):
                        target = call.args[0]
                        if (isinstance(target, ast.Attribute) and getattr(target.value, "id", "") == "self"
                                and target.attr in optional):
                            found.append(f"{path.name}:{call.lineno} {target.attr}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
