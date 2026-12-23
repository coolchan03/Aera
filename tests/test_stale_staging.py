"""Plain-text staging folders left behind by a crash are removed."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from aera.engine import remove_stale_stages


class StaleStageTests(unittest.TestCase):
    def test_only_old_aera_stages_are_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("aera-native-old", "aera-native-new", "other-old"):
                (root / name).mkdir()
                (root / name / "book.gnucash").write_text("synthetic")
            past = time.time() - 2 * 86400
            for name in ("aera-native-old", "other-old"):
                os.utime(root / name, (past, past))
            remove_stale_stages(root)
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["aera-native-new", "other-old"])

    def test_a_missing_folder_is_fine(self):
        remove_stale_stages(Path("does-not-exist-aera"))
