"""Synthetic safety-boundary tests; never inspect real credential environments."""
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))
import packed_checkpoint as packed

class PackedCheckpointTests(unittest.TestCase):
    def test_runtime_environment_excludes_credentials_and_unknown_values(self):
        env=packed.runtime_environment({"Path":"safe-program-path","SystemRoot":"C:/Windows",
            "CONTROL_PLANE_API_KEY":"synthetic-secret-only","OPENAI_API_KEY":"another-fake",
            "GH_TOKEN":"fake-token","UNRELATED":"ignored","HOME":"D:/synthetic-home"}, "D:/Aera/tmp")
        self.assertEqual(env["PATH"],"safe-program-path")
        self.assertEqual(env["TEMP"],"D:/Aera/tmp")
        self.assertEqual(env.get("HOME"),"D:/synthetic-home")
        for key in ("CONTROL_PLANE_API_KEY","OPENAI_API_KEY","GH_TOKEN","UNRELATED"):
            self.assertNotIn(key,env)
        self.assertNotIn("synthetic-secret-only",env.values())

    def test_inherited_git_redirection_is_refused(self):
        for key in ("GIT_DIR","git_index_file","GIT_CONFIG_PARAMETERS","GIT_CONFIG_COUNT"):
            with self.subTest(key=key),self.assertRaises(packed.CheckpointError):
                packed.runtime_environment({key:"unreviewed"},"D:/Aera/tmp")

    def test_explicit_static_git_config_paths_are_preserved(self):
        env=packed.runtime_environment({"GIT_CONFIG_GLOBAL":"D:/Aera/reviewed.gitconfig"},"D:/Aera/tmp")
        self.assertEqual(env["GIT_CONFIG_GLOBAL"],"D:/Aera/reviewed.gitconfig")
        for hook_path in (b"~/hooks",b"%(prefix)/hooks",b"D:/synthetic/hooks"):
            git=object.__new__(packed.Git)
            git.root=Path("D:/synthetic")
            def fake_run(*args,**kwargs):
                if args==("config","--get","core.hooksPath"):return hook_path
                if args==("rev-parse","--git-common-dir"):return b"D:/synthetic/.git"
                return b"false"
            git.run=fake_run
            with self.subTest(hook_path=hook_path),patch("packed_checkpoint.Path.is_file",return_value=False),self.assertRaises(packed.CheckpointError):
                git.policy()

    def test_paths_reject_escape_internal_and_excluded_locations(self):
        for name in ("../x","/x","C:/x","a\\x",".git/config",".tmp/x",
                     "company-ready/x","a/./x","a\nx","a//x"):
            with self.subTest(name=name),self.assertRaises(packed.CheckpointError):
                packed.relative_path(name)
        self.assertEqual(packed.relative_path("evidence/upstream/proof.json"),"evidence/upstream/proof.json")

    def test_git_clean_hash_selects_the_exact_lf_transform(self):
        raw=b"one\r\ntwo\r\n"
        clean=b"one\ntwo\n"
        self.assertEqual(packed.clean_bytes(raw,packed.blob_id(clean)),clean)

    def test_protected_bytes_cannot_be_normalized(self):
        raw=b"license\r\n"
        digest=hashlib.sha256(raw).hexdigest()
        with self.assertRaises(packed.CheckpointError):
            packed.clean_bytes(raw,packed.blob_id(b"license\n"),digest)
        self.assertEqual(packed.clean_bytes(raw,packed.blob_id(raw),digest),raw)

    def test_unreviewed_clean_filters_are_refused(self):
        with self.assertRaises(packed.CheckpointError):
            packed.clean_bytes(b"source",packed.blob_id(b"encrypted-content"))

    def test_exact_tree_gate_detects_extra_missing_and_changed_paths(self):
        expected={"a.py":("100644","blob","a"*40)}
        packed.require_equal_tree(dict(expected),expected)
        for actual in ({},{"a.py":("100644","blob","b"*40)},
                       {**expected,"extra.py":("100644","blob","a"*40)}):
            with self.subTest(actual=actual),self.assertRaises(packed.CheckpointError):
                packed.require_equal_tree(actual,expected)

if __name__=="__main__":
    unittest.main(verbosity=2)
