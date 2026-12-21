"""Controlled tests for the packaged self-check entry point. No GnuCash and no Qt needed."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from aera.ui import __main__ as entry
from aera.ui import selfcheck


class SelfCheckEntryTests(unittest.TestCase):
    def test_native_selfcheck_flag_dispatches_before_qt(self):
        with mock.patch("aera.ui.selfcheck.main", return_value=0) as handler:
            self.assertEqual(entry.main(["--native-selfcheck", "out.json", "work"]), 0)
        handler.assert_called_once_with(["out.json", "work"])

    def test_usage_without_result_path_is_refused(self):
        self.assertEqual(selfcheck.main([]), 2)

    def test_selfcheck_without_engine_fails_closed_and_writes_result(self):
        with tempfile.TemporaryDirectory() as folder:
            result = Path(folder) / "result.json"
            work = Path(folder) / "work"
            work.mkdir()
            env = {key: value for key, value in os.environ.items() if not key.startswith("AERA_GNUCASH_")}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "frozen", False, create=True):
                code = selfcheck.main([str(result), str(work)])
            self.assertEqual(code, 1)
            record = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual(record["result"], "failed")
            self.assertEqual(record["checks_passed"], 0)
            self.assertEqual(record["checks"][0]["name"], "bundled_engine")
            self.assertIn("bundled_engine", record["error"])
            self.assertEqual(record["company_path"], "")
            self.assertFalse(any(work.rglob("*.aera")))
            self.assertFalse((Path(folder) / "result.json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
