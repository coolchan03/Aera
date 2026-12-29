"""Static checks for the Android full-edition WebView client and its release wiring.

No Android SDK or device is used here. These checks make sure the full-edition client keeps the
WebView capabilities the web screens depend on and that release signing stays wired to secrets.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FULL_APP = ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "aera" / "app" / "FullAppActivity.kt"
MANIFEST = ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
GRADLE = ROOT / "android" / "app" / "build.gradle.kts"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
README = ROOT / "docs" / "android" / "README.md"


class AndroidFullEditionTests(unittest.TestCase):
    def setUp(self):
        self.app = FULL_APP.read_text(encoding="utf-8")
        self.manifest = MANIFEST.read_text(encoding="utf-8")
        self.gradle = GRADLE.read_text(encoding="utf-8")

    def test_full_app_activity_is_the_launcher_and_webview_is_locked_down(self):
        self.assertIn('android:name=".FullAppActivity"', self.manifest)
        launcher = re.search(r"<activity[^>]*FullAppActivity.*?</activity>", self.manifest, re.S).group(0)
        self.assertIn("android.intent.action.MAIN", launcher)
        self.assertIn("android.intent.category.LAUNCHER", launcher)
        self.assertIn("android:name=\".MainActivity\" android:exported=\"false\"", self.manifest)
        self.assertIn("android.permission.INTERNET", self.manifest)
        for setting in ("javaScriptEnabled = true", "domStorageEnabled = true", "allowFileAccess = false",
                        "allowContentAccess = false", "allowFileAccessFromFileURLs = false",
                        "allowUniversalAccessFromFileURLs = false",
                        "mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW"):
            self.assertIn(setting, self.app)

    def test_full_app_keeps_file_upload_download_back_and_state_restore(self):
        for capability in ("onShowFileChooser", "params.createIntent()", "WebChromeClient.FileChooserParams.parseResult",
                           "onActivityResult", 'addJavascriptInterface(Saver(), "AeraAndroid")',
                           "MediaStore.Downloads.EXTERNAL_CONTENT_URI", "fun save(name: String, base64: String)",
                           "onSaveInstanceState", "restoreState(restored)", "onRenderProcessGone",
                           "shouldOverrideUrlLoading", "onReceivedSslError", "handler.cancel()",
                           "Leave this company? You will need to sign in again.", "textZoom = zoomFor"):
            self.assertIn(capability, self.app)

    def test_docs_and_gradle_advertise_the_full_edition_and_current_version(self):
        readme = README.read_text(encoding="utf-8")
        self.assertIn("opens Aera's web interface inside the app, so it has every screen", readme)
        self.assertIn("Exports are saved to Downloads", readme)
        code = re.search(r"versionCode\s*=\s*(\d+)", self.gradle).group(1)
        name = re.search(r'versionName\s*=\s*"([^"]+)"', self.gradle).group(1)
        self.assertEqual((name, code), ("0.5.0", "5"))
        self.assertIn("full edition", readme.lower())

    def test_release_signing_still_uses_secrets_and_never_commits_key_material(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        for marker in ("ANDROID_KEYSTORE_BASE64", "ANDROID_KEYSTORE_PASSWORD", "ANDROID_KEY_ALIAS",
                       "ANDROID_KEY_PASSWORD", "apksigner", "zipalign", "secrets."):
            self.assertIn(marker, workflow)
        self.assertNotRegex(workflow, r"-----BEGIN [A-Z ]*PRIVATE KEY-----")


if __name__ == "__main__":
    unittest.main()
