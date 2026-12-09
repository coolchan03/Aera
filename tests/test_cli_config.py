import unittest
from pathlib import Path

from aera.cli import parser


class CliConfigTests(unittest.TestCase):
    def test_default_gnucash_interpreter_comes_from_the_checkout(self):
        args = parser().parse_args(["templates"])
        expected = (Path(__file__).resolve().parents[1] / ".runtime" / "native-clean" /
                    "toolchains" / "msys64" / "ucrt64" / "bin" / "python.exe")
        self.assertEqual(Path(args.gnucash_python), expected)


if __name__ == "__main__":
    unittest.main()
