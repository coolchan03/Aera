import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aera.cli import main, parser
from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import AccountView, BookView


class CliConfigTests(unittest.TestCase):
    def test_default_gnucash_interpreter_comes_from_the_checkout(self):
        with patch.dict("os.environ", {}, clear=True):
            args = parser().parse_args(["templates"])
        expected = (Path(__file__).resolve().parents[1] / ".runtime" / "native-clean" /
                    "toolchains" / "msys64" / "ucrt64" / "bin" / "python.exe")
        self.assertEqual(Path(args.gnucash_python), expected)

    def test_default_native_stage_is_under_windows_local_app_data(self):
        with patch.dict("os.environ", {"LOCALAPPDATA": r"C:\Synthetic\LocalAppData"}):
            args = parser().parse_args(["templates"])
        self.assertEqual(Path(args.stage_root), Path(r"C:\Synthetic\LocalAppData") / "Aera" / "native")

    def test_cli_stage_fallback_works_with_a_stripped_child_environment(self):
        with patch.dict("os.environ", {}, clear=True):
            args = parser().parse_args(["templates"])
        self.assertTrue(Path(args.stage_root).is_absolute())
        self.assertEqual(Path(args.stage_root).name, "native")

    def test_local_mcp_command_binds_viewer_to_selected_company(self):
        class Engine:
            def create(self, profile, _template):
                book = BookView(profile.company_id, "USD", 100, ())
                return NativeResult(b"TEST-ONLY", book, details={"accounts": [], "transactions": []})

            def inspect(self, payload, metadata):
                book = BookView(metadata["company_id"], "USD", 100, ())
                return NativeResult(payload, book, details={"accounts": [], "transactions": []})

        with TemporaryDirectory() as folder:
            company = Path(folder) / "Company.aera"
            engine = Engine()
            CompanyService(engine).create(company, name="MCP Test Company")
            captured = {}

            class Server:
                def run(self, transport):
                    captured["transport"] = transport

            def create_server(**kwargs):
                captured.update(kwargs)
                return Server()

            with patch("aera.cli._engine", return_value=engine), \
                    patch("aera.cli.create_aera_mcp_server", side_effect=create_server), \
                    patch("aera.cli.getpass.getuser", return_value="local-user"):
                status = main(["mcp-serve", str(company)])

            self.assertEqual(status, 0)
            self.assertEqual(captured["transport"], "stdio")
            self.assertEqual(captured["permissions"].user_id, "local-user")
            self.assertEqual(captured["permissions"].role.value, "viewer")
            self.assertEqual(captured["permissions"].company_ids,
                             (CompanyService(engine).inspect(company)[0].metadata["company_id"],))


if __name__ == "__main__":
    unittest.main()
