"""Release metadata checks: deterministic SBOM, feature registry, manifest/verifier, signing workflow.

These tests use synthetic files only. They run the generators, validate the committed JSON files and
parse the release workflow; they do not run GitHub Actions, sign anything or build an installer.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"aera_release_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_sbom = _load("make_sbom")
feature_registry = _load("feature_registry")
release_manifest = _load("release_manifest")
verify_release = _load("verify_release")

try:
    import yaml
except ImportError:  # the optional PyYAML package is not in every test environment
    yaml = None


def _quiet(function, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        code = function(*args, **kwargs)
    return code, err.getvalue()


class SbomTests(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / "docs" / "release" / "sbom.cdx.json"
        self.bom = json.loads(self.path.read_text(encoding="utf-8"))

    def test_committed_sbom_is_current_and_deterministic(self):
        code, err = _quiet(make_sbom.main, ["--check"])
        self.assertEqual(code, 0, err)
        first = make_sbom.render(make_sbom.build_sbom(ROOT))
        second = make_sbom.render(make_sbom.build_sbom(ROOT))
        self.assertEqual(first, second, "SBOM output must be deterministic")
        self.assertEqual(first, self.path.read_text(encoding="utf-8"))

    def test_sbom_structure_and_components(self):
        bom = self.bom
        self.assertEqual(bom["bomFormat"], "CycloneDX")
        self.assertEqual(bom["specVersion"], "1.6")
        self.assertEqual(bom["version"], 1)
        self.assertRegex(bom["serialNumber"], r"^urn:uuid:[0-9a-f-]{36}$")
        self.assertEqual(bom["metadata"]["component"]["name"], "Aera")
        self.assertEqual(bom["metadata"]["component"]["version"], feature_registry.app_version(ROOT))
        self.assertNotIn("timestamp", bom["metadata"])
        self.assertGreaterEqual(len(bom["components"]), 25)
        refs = [component["bom-ref"] for component in bom["components"]]
        self.assertEqual(len(refs), len(set(refs)), "bom-ref values must be unique")
        for component in bom["components"]:
            self.assertIn(component["type"], {"application", "framework", "library"})
            self.assertIn(component["scope"], {"required", "optional", "excluded"})
            for key in ("name", "version", "purl", "licenses"):
                self.assertTrue(component.get(key), f"{component.get('name')} has no {key}")
            self.assertTrue(component["licenses"])
            license_entry = component["licenses"][0]
            self.assertTrue(any(key in license_entry for key in ("license", "expression")),
                            f"bad licence entry for {component['name']}: {license_entry}")

    def test_sbom_has_runtime_ocr_excluded_and_android_components(self):
        by_name = {component["name"]: component for component in self.bom["components"]}
        self.assertEqual(by_name["PySide6"]["version"], "6.12.1")
        self.assertEqual(by_name["PySide6"]["scope"], "required")
        self.assertEqual(by_name["cryptography"]["version"], "51.0.1")
        self.assertEqual(by_name["pypdf"]["version"], "6.17.0")
        self.assertEqual(by_name["openpyxl"]["version"], "3.1.5")
        self.assertEqual(by_name["reportlab"]["version"], "5.0.1")
        self.assertEqual(by_name["pypdfium2"]["version"], "5.15.2")
        self.assertEqual(by_name["pypdfium2"]["scope"], "optional")
        self.assertEqual(by_name["pillow"]["version"], "11.3.0")
        self.assertEqual(by_name["Tesseract OCR"]["version"], "5.5.6")
        self.assertEqual(by_name["GnuCash"]["version"], "5.17")
        self.assertEqual(by_name["Leptonica"]["version"], "unknown")
        self.assertEqual(by_name["PDFium"]["version"], "unknown")
        for name in ("pytest", "pytest-qt", "pyinstaller"):
            self.assertEqual(by_name[name]["scope"], "excluded", name)
        android = [component for component in self.bom["components"]
                   if component["properties"][0]["value"] in ("android-gradle-dependency", "android-gradle-plugin")]
        self.assertGreaterEqual(len(android), 8)
        names = {component["name"] for component in android}
        self.assertIn("com.android.application:com.android.application.gradle.plugin", names)
        self.assertIn("org.jetbrains.kotlin.android:org.jetbrains.kotlin.android.gradle.plugin", names)
        self.assertIn("androidx.core:core-ktx", names)
        props = {item["name"]: item["value"] for item in self.bom["metadata"]["properties"]}
        self.assertEqual(props["aera:android-compileSdk"], "34")
        self.assertEqual(props["aera:android-minSdk"], "26")
        self.assertEqual(props["aera:android-targetSdk"], "34")
        self.assertEqual(props["aera:android-versionCode"], "71")
        self.assertEqual(props["aera:android-versionName"], "0.71.0")

    def test_sbom_check_fails_when_file_differs_or_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "sbom.cdx.json"
            code, err = _quiet(make_sbom.main, ["--output", str(target)])
            self.assertEqual(code, 0, err)
            code, err = _quiet(make_sbom.main, ["--output", str(target), "--check"])
            self.assertEqual(code, 0, err)
            target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            code, err = _quiet(make_sbom.main, ["--output", str(target), "--check"])
            self.assertEqual(code, 1)
            self.assertIn("out of date", err)
            target.unlink()
            code, err = _quiet(make_sbom.main, ["--output", str(target), "--check"])
            self.assertEqual(code, 1)
            self.assertIn("does not exist", err)


class FeatureRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = feature_registry.load_registry()

    def test_registry_is_valid_and_covers_core_areas(self):
        self.assertEqual(feature_registry.validate_registry(self.registry), [])
        code, err = _quiet(feature_registry.main, ["--check"])
        self.assertEqual(code, 0, err)
        features = {feature["id"]: feature for feature in self.registry["features"]}
        self.assertGreaterEqual(len(features), 18)
        required = {
            "ledger-and-journal", "accounts-and-register", "banking-import-and-review", "simplefin",
            "itemized-invoices-and-bills", "inventory-posting", "loans", "leases-assets-tax-property",
            "payroll-core", "state-returns-tx-ms", "ocr-and-statement-viewer", "reports-and-exports",
            "roles-and-permissions", "browser-edition", "web-edition", "android-app",
            "backup-and-encryption", "ai-optional", "windows-packaging", "sbom-and-release-manifest",
            "signed-release-artifacts", "security-review",
        }
        self.assertTrue(required.issubset(features), sorted(required - set(features)))
        self.assertEqual(set(self.registry["status_legend"]), set(feature_registry.STATUSES))
        used = {feature["status"] for feature in self.registry["features"]}
        self.assertEqual(used, set(feature_registry.STATUSES))
        self.assertEqual(features["simplefin"]["status"], "partial")
        self.assertTrue(any("Live provider acceptance was not run" in gap for gap in features["simplefin"]["gaps"]))
        self.assertEqual(features["windows-packaging"]["status"], "not_verified")
        self.assertEqual(features["signed-release-artifacts"]["status"], "blocked")
        self.assertEqual(features["security-review"]["status"], "partial")
        self.assertTrue(any("No real outside human or security firm review" in gap
                            for gap in features["security-review"]["gaps"]))

    def test_registry_versions_match_android_gradle(self):
        app_gradle = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
        code = re.search(r"versionCode\s*=\s*(\d+)", app_gradle).group(1)
        name = re.search(r'versionName\s*=\s*"([^"]+)"', app_gradle).group(1)
        self.assertEqual(self.registry["android_version"], f"{name} (versionCode {code})")
        self.assertEqual(self.registry["app_version"], feature_registry.app_version(ROOT))

    def test_validator_rejects_missing_evidence_duplicate_ids_and_bad_status(self):
        registry = copy.deepcopy(self.registry)
        registry["features"][0]["evidence"].append("docs/release/does-not-exist.txt")
        registry["features"][1]["id"] = registry["features"][0]["id"]
        registry["features"][2]["status"] = "probably-done"
        errors = feature_registry.validate_registry(registry)
        text = "\n".join(errors)
        self.assertIn("does not exist", text)
        self.assertIn("duplicate id", text)
        self.assertIn("status must be one of", text)

    def test_validator_rejects_version_mismatch_traversal_and_missing_keys(self):
        registry = copy.deepcopy(self.registry)
        registry["app_version"] = "0.0.0-wrong"
        registry["features"][0]["evidence"] = ["../README.md"]
        del registry["features"][1]["name"]
        registry["features"][2]["gaps"] = "not a list"
        errors = feature_registry.validate_registry(registry)
        text = "\n".join(errors)
        self.assertIn("does not match", text)
        self.assertIn("relative to the repository", text)
        self.assertIn("missing keys", text)
        self.assertIn("gaps must be a list", text)

    def test_validator_rejects_unknown_feature_key(self):
        registry = copy.deepcopy(self.registry)
        registry["features"][0]["statuss"] = "typo"
        errors = feature_registry.validate_registry(registry)
        self.assertTrue(any("unknown keys" in error for error in errors), errors)


class ReleaseManifestTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name)
        self.apk = self.dir / "aera-android-release-signed.apk"
        self.exe = self.dir / "Aera-setup-1.0.0-pre7.exe"
        self.sbom = self.dir / "sbom.cdx.json"
        self.apk.write_bytes(b"synthetic apk bytes")
        self.exe.write_bytes(b"synthetic installer bytes" * 10)
        self.sbom.write_bytes(b'{"bomFormat":"CycloneDX"}\n')
        self.manifest_path = self.dir / "release-manifest.json"

    def _write_manifest(self):
        manifest = release_manifest.build_manifest(
            [self.exe, self.apk], root=ROOT, version="1.0.0-pre7", commit="abc123",
            sbom=self.sbom, created="2026-12-25T00:00:00Z")
        self.manifest_path.write_text(release_manifest.render_manifest(manifest), encoding="utf-8")
        return manifest

    def test_manifest_round_trip_and_hash_fields(self):
        manifest = self._write_manifest()
        self.assertEqual(manifest["manifest_version"], 1)
        self.assertEqual(manifest["application"], "Aera")
        self.assertEqual(manifest["version"], "1.0.0-pre7")
        self.assertEqual(manifest["commit"], "abc123")
        self.assertEqual(manifest["created_utc"], "2026-12-25T00:00:00Z")
        self.assertEqual([item["filename"] for item in manifest["artifacts"]],
                         ["Aera-setup-1.0.0-pre7.exe", "aera-android-release-signed.apk"])
        for item in manifest["artifacts"]:
            path = self.dir / item["filename"]
            self.assertEqual(item["size"], path.stat().st_size)
            self.assertEqual(item["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(manifest["sbom"]["filename"], "sbom.cdx.json")
        self.assertEqual(manifest["sbom"]["sha256"], hashlib.sha256(self.sbom.read_bytes()).hexdigest())
        self.assertEqual(verify_release.verify_manifest(self.manifest_path), [])
        code, err = _quiet(verify_release.main, ["--manifest", str(self.manifest_path), "--directory", str(self.dir)])
        self.assertEqual(code, 0, err)

    def test_manifest_and_verify_cli(self):
        code, err = _quiet(release_manifest.main, [
            "--output", str(self.manifest_path), "--sbom", str(self.sbom), "--commit", "abc123",
            "--created", "2026-12-25T00:00:00Z", str(self.apk), str(self.exe)])
        self.assertEqual(code, 0, err)
        written = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(written["created_utc"], "2026-12-25T00:00:00Z")
        self.assertEqual([item["filename"] for item in written["artifacts"]],
                         ["Aera-setup-1.0.0-pre7.exe", "aera-android-release-signed.apk"])
        code, err = _quiet(verify_release.main, ["--manifest", str(self.manifest_path), "--directory", str(self.dir)])
        self.assertEqual(code, 0, err)

    def test_tampered_and_missing_files_fail_verification(self):
        self._write_manifest()
        self.apk.write_bytes(b"tampered")
        errors = verify_release.verify_manifest(self.manifest_path)
        self.assertTrue(any("SHA-256 mismatch" in error and "aera-android-release-signed.apk" in error
                            for error in errors), errors)
        self.exe.unlink()
        errors = verify_release.verify_manifest(self.manifest_path)
        self.assertTrue(any("missing" in error and "Aera-setup-1.0.0-pre7.exe" in error for error in errors), errors)
        code, err = _quiet(verify_release.main, ["--manifest", str(self.manifest_path), "--directory", str(self.dir)])
        self.assertEqual(code, 1)
        self.assertIn("release verification failed", err)

    def test_tampered_sbom_and_path_traversal_fail(self):
        self._write_manifest()
        self.sbom.write_bytes(b'{"tampered": true}\n')
        errors = verify_release.verify_manifest(self.manifest_path)
        self.assertTrue(any("sbom (sbom.cdx.json)" in error for error in errors), errors)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["artifacts"][0]["filename"] = "../README.md"
        manifest["sbom"] = None
        self.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        errors = verify_release.verify_manifest(self.manifest_path)
        self.assertTrue(any("invalid filename" in error for error in errors), errors)

    def test_builder_rejects_duplicates_empty_and_missing_files(self):
        with self.assertRaises(ValueError):
            release_manifest.build_manifest([], root=ROOT)
        other = self.dir / "sub" / "aera-android-release-signed.apk"
        other.parent.mkdir()
        other.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "Duplicate artifact"):
            release_manifest.build_manifest([self.apk, other], root=ROOT)
        with self.assertRaisesRegex(ValueError, "not a file"):
            release_manifest.build_manifest([self.dir / "missing.apk"], root=ROOT)

    def test_default_version_comes_from_repository(self):
        manifest = release_manifest.build_manifest([self.apk], root=ROOT, created="2026-12-25T00:00:00Z")
        self.assertEqual(manifest["version"], feature_registry.app_version(ROOT))
        self.assertIsNone(manifest["sbom"])
        self.assertEqual(manifest["commit"], "")


class ReleaseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / ".github" / "workflows" / "release.yml"
        self.text = self.path.read_text(encoding="utf-8")

    def _parsed(self):
        data = yaml.safe_load(self.text)
        self.assertIsInstance(data, dict)
        return data

    def test_workflow_yaml_and_structure(self):
        if yaml is None:
            # Careful text checks when PyYAML is not installed in the test environment.
            for marker in ("name: release", "workflow_dispatch:", "require_signed:", "verify-and-sbom:",
                           "android-apk:", "windows-bundle:", "release-manifest:", "signtool",
                           "apksigner", "release_manifest.py", "verify_release.py"):
                self.assertIn(marker, self.text)
            return
        data = self._parsed()
        self.assertEqual(data["name"], "release")
        on = data.get("on", data.get(True))
        self.assertIn("workflow_dispatch", on)
        inputs = on["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["require_signed"]["type"], "boolean")
        self.assertFalse(inputs["require_signed"]["default"])
        self.assertEqual(inputs["engine_run_id"]["type"], "string")
        jobs = data["jobs"]
        self.assertEqual(set(jobs), {"verify-and-sbom", "android-apk", "windows-bundle", "release-manifest", "publish"})
        self.assertEqual(jobs["publish"]["needs"], ["release-manifest"])  # publishing waits for the checked manifest
        self.assertEqual(set(jobs["release-manifest"]["needs"]), {"verify-and-sbom", "android-apk", "windows-bundle"})
        steps_text = "\n".join(json.dumps(job) for job in jobs.values())
        self.assertIn("require_signed=true but secret", steps_text)
        self.assertIn("signtool", steps_text)
        self.assertIn("apksigner", steps_text)
        self.assertIn("zipalign", steps_text)
        self.assertIn("windows-release-logs", steps_text)
        self.assertNotIn("release-windows-logs", steps_text)
        android_steps = [step.get("name", "") for step in jobs["android-apk"]["steps"]]
        windows_steps = [step.get("name", "") for step in jobs["windows-bundle"]["steps"]]
        self.assertIn("Collect the debug APK (debug-signed only)", android_steps)
        self.assertIn("Build and sign the release APK when a signing key is configured", android_steps)
        self.assertIn("Sign Aera.exe when signatures are required", windows_steps)
        self.assertIn("Collect release files and sign the installer when signatures are required", windows_steps)
        # The debug APK is always built; the release-signed APK is conditional.
        android = jobs["android-apk"]["steps"]
        sign_step = next(step for step in android
                         if step.get("name") == "Build and sign the release APK when a signing key is configured")
        self.assertEqual(sign_step.get("if"), "${{ inputs.require_signed || env.HAS_ANDROID_KEY == 'true' }}")
        debug_step = next(step for step in android if step.get("name") == "Collect the debug APK (debug-signed only)")
        self.assertNotIn("if", debug_step)
        # Only the manual trigger exists: pushing a branch never signs or publishes.
        self.assertEqual(set(on), {"workflow_dispatch"})
        self.assertEqual(data.get("permissions"), {"contents": "read"})
        # Only the publish job may write, and only when publish is ticked.
        self.assertEqual(jobs["publish"].get("permissions"), {"contents": "write"})
        self.assertEqual(jobs["publish"].get("if"), "${{ inputs.publish }}")

    def test_workflow_secrets_are_referenced_only_through_secrets_context(self):
        names = ("WINDOWS_CERT_PFX_BASE64", "WINDOWS_CERT_PASSWORD", "ANDROID_KEYSTORE_BASE64",
                 "ANDROID_KEYSTORE_PASSWORD", "ANDROID_KEY_ALIAS", "ANDROID_KEY_PASSWORD")
        for name in names:
            self.assertIn(f"secrets.{name}", self.text)
        # Secret names may appear only in secrets.* references, env: key names, shell variable names
        # and error messages; no literal secret-looking values or key material.
        self.assertNotRegex(self.text, r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
        self.assertNotRegex(self.text, r"-----BEGIN CERTIFICATE-----")
        self.assertNotRegex(self.text, r"secrets\.[A-Z_]+[A-Za-z0-9+/=]{20,}")
        for line in self.text.splitlines():
            if re.search(r"WINDOWS_CERT_PASSWORD|ANDROID_KEYSTORE_PASSWORD|ANDROID_KEY_PASSWORD", line):
                stripped = line.strip()
                self.assertTrue(
                    "secrets." in stripped or "$env:" in stripped or "env:" in stripped
                    or stripped.startswith(("ANDROID_KEY", "WINDOWS_CERT", "for name", "if [ -z",
                                            "if ([string]", "$missing +=")),
                    f"unexpected secret use on line: {line}")
            self.assertNotRegex(line, r"(WINDOWS_CERT_PASSWORD|ANDROID_KEYSTORE_PASSWORD|ANDROID_KEY_PASSWORD)"
                                      r"\s*[:=]\s*['\"]?[A-Za-z0-9+/=]{12,}")
        # Signing is required to fail when secrets are missing, not degrade silently.
        self.assertIn('missing=0', self.text)
        self.assertIn('exit "$missing"', self.text)
        self.assertIn("exit 1", self.text)

    def test_release_docs_state_no_signed_artifact_or_outside_review_exists(self):
        signing = (ROOT / "docs" / "release" / "SIGNING.md").read_text(encoding="utf-8")
        self.assertIn("no signed Windows installer and no release-signed Android APK have been produced", signing)
        self.assertIn("has not been run from", signing)
        self.assertIn("debug APK", signing)
        checklist = (ROOT / "docs" / "release" / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
        self.assertIn("no signed release\nartifact exists", checklist)
        package = (ROOT / "docs" / "security" / "external-review-package.md").read_text(encoding="utf-8")
        self.assertIn("preparation only", package)
        self.assertIn("No outside human or security firm has been engaged", package)
        self.assertIn("not a substitute for an independent third-party assessment", package)
        sbom_doc = " ".join((ROOT / "docs" / "release" / "SBOM.md").read_text(encoding="utf-8").split())
        self.assertIn("not a complete OS-level SBOM", sbom_doc)
        self.assertIn("Leptonica and PDFium versions are recorded as `unknown`", sbom_doc)

    def test_release_scripts_exist_and_help_commands_are_documented(self):
        for rel in ("scripts/make_sbom.py", "scripts/feature_registry.py", "scripts/release_manifest.py",
                    "scripts/verify_release.py", "docs/release/sbom.cdx.json", "docs/feature-registry.json"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        # The release workflow runs the registry check, SBOM generation and manifest verification.
        for command in ("scripts/feature_registry.py --check", "scripts/make_sbom.py --output release/sbom.cdx.json",
                        "scripts/release_manifest.py --output release-artifacts/release-manifest.json",
                        "scripts/verify_release.py --manifest release-artifacts/release-manifest.json"):
            self.assertIn(command, self.text)


if __name__ == "__main__":
    unittest.main()
