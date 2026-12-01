"""Security and reproducibility checks for source acquisition (no network)."""
import hashlib
import io
from pathlib import Path
import stat
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import upstream_sources as sources

SHA = "a" * 40

def entry():
    return {"id": "owner--repo", "url": "https://github.com/owner/repo",
        "revision": SHA, "archive_path": f"archives/owner--repo/{SHA}.zip",
        "archive_url": f"https://codeload.github.com/owner/repo/zip/{SHA}",
        "archive_sha256": "0" * 64}

def archive(files, root=None):
    result = io.BytesIO()
    prefix = root or f"repo-{SHA}"
    with zipfile.ZipFile(result, "w") as zipped:
        for name, content in files.items():
            if isinstance(content, zipfile.ZipInfo):
                content.filename = prefix + "/" + name
                zipped.writestr(content, b"../LICENSE")
            else:
                zipped.writestr(prefix + "/" + name, content)
    result.seek(0)
    return result

class AcquisitionTests(unittest.TestCase):
    def test_only_explicit_github_repository_urls(self):
        self.assertEqual(sources.github_slug("https://github.com/owner/repo.git"), "owner/repo")
        for url in ("http://github.com/a/b", "https://evil.example/a/b",
                    "https://github.com/a/../b", "https://github.com/../repo"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sources.github_slug(url)

    def test_exact_commit_identity_and_hash_shape(self):
        self.assertEqual(sources.validate_entry(entry()), "owner/repo")
        for key, value in (("revision", "main"), ("id", "other--repo"),
                           ("archive_path", "../../target.zip"),
                           ("archive_url", "https://evil.example/source.zip"),
                           ("archive_sha256", "not-a-digest")):
            item = entry()
            item[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                sources.validate_entry(item)

    def test_archive_paths_reject_escape_and_windows_separators(self):
        for name in ("root/../LICENSE", "root/a/../../LICENSE", "root/C:/LICENSE", "root\\LICENSE"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                sources.member_path(name, "root")

    def test_archive_must_match_pinned_commit(self):
        with self.assertRaises(ValueError):
            sources.archive_inventory(archive({"LICENSE": b"test"}, "repo-wrong"), entry())

    def test_preserves_complete_nested_notice_inventory(self):
        texts = {"LICENSE": b"root license\nfull terms\n",
            "THIRD_PARTY_NOTICES.md": b"third party notice\n",
            "licenses/MIT.txt": b"nested component terms\n",
            "attributions.md": b"source attribution\n"}
        actual = sources.archive_inventory(archive(texts), entry())["license_files"]
        self.assertEqual({item["path"] for item in actual}, set(texts))
        for item in actual:
            self.assertEqual(item["sha256"], hashlib.sha256(texts[item["path"]]).hexdigest())
            self.assertEqual(item["bytes"], len(texts[item["path"]]))

    def test_symlinks_are_recorded_without_following_targets(self):
        link = zipfile.ZipInfo()
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        result = sources.archive_inventory(archive({"LICENSE": b"terms", "linked/LICENSE": link}), entry())
        self.assertEqual(result["symlink_members"], ["linked/LICENSE"])
        self.assertEqual([item["path"] for item in result["license_files"]], ["LICENSE"])

    def test_submodule_requirement_is_explicit(self):
        data = b'[submodule "external"]\n path = external\n url = https://github.com/a/b\n'
        result = sources.archive_inventory(archive({".gitmodules": data}), entry())
        self.assertEqual(result["gitmodules"], data.decode())

    def test_hash_mismatch_refuses_download_without_network(self):
        class ExistingArchive:
            def exists(self): return True
            def open(self, mode): return io.BytesIO(b"changed archive bytes")
        with patch.object(sources, "p_path", return_value=ExistingArchive()):
            with patch.object(sources, "request") as network:
                with self.assertRaises(ValueError):
                    sources.download("https://unused.example", Path("unused"), "0" * 64)
                network.assert_not_called()

    def test_non_p_output_is_refused(self):
        with self.assertRaises(ValueError):
            sources.p_path("C:/forbidden-project-output")

    def test_incomplete_or_duplicate_lock_is_rejected(self):
        good = {"expected_repository_urls": ["a", "b"],
            "repositories": [{"url": "a"}, {"url": "b"}]}
        sources.validate_lock(good)
        for items in ([{"url": "a"}], [{"url": "a"}, {"url": "a"}],
                      [{"url": "a"}, {"url": "other"}], []):
            with self.subTest(items=items), self.assertRaises(ValueError):
                sources.validate_lock({**good, "repositories": items})

if __name__ == "__main__":
    unittest.main(verbosity=2)
