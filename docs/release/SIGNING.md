# Signing and release artifacts

Status: **no signed Windows installer and no release-signed Android APK have been produced from this
repository.** No code-signing certificate, Android release keystore or password is stored in the
repository or in these tools. The manual workflow
[`.github/workflows/release.yml`](../../.github/workflows/release.yml) wires the signing steps and
fails clearly when signatures are required and the secrets are missing. It has not been run from
this revision.

An unsigned **debug** APK is different: Gradle signs debug builds with its well-known debug key.
That key is not a release identity and the debug APK must not be distributed as a release.

## Required secrets (GitHub repository settings)

Add these under Settings → Secrets and variables → Actions. Values are used only through
`${{ secrets.NAME }}` and are never written to the repository.

| Secret | Used for | Notes |
|---|---|---|
| `WINDOWS_CERT_PFX_BASE64` | Windows Authenticode signing | Base64 of a code-signing `.pfx` exported from an OV/EV certificate issued to the owner. |
| `WINDOWS_CERT_PASSWORD` | Windows Authenticode signing | Password for that `.pfx`. |
| `ANDROID_KEYSTORE_BASE64` | Android release signing | Base64 of the owner's release keystore (`.jks`/`.keystore`). |
| `ANDROID_KEYSTORE_PASSWORD` | Android release signing | Store password. |
| `ANDROID_KEY_ALIAS` | Android release signing | Key alias inside the keystore. |
| `ANDROID_KEY_PASSWORD` | Android release signing | Key password. |

`GITHUB_TOKEN` is used automatically by the workflow to download the GnuCash engine artifact from a
previous workflow run in the same repository; it is not an owner-supplied secret.

Secrets must never be pasted into a chat, issue, commit or `.env` file inside the repository. Rotate
and revoke any certificate or keystore that is exposed. Keep a secure offline backup of the Android
keystore: losing it prevents updates to an already published app with the same application ID.

## Windows signing flow

On a manual run with `require_signed = true`, the `windows-bundle` job:

1. Fails before building if `WINDOWS_CERT_PFX_BASE64` or `WINDOWS_CERT_PASSWORD` is missing.
2. Stages Tesseract 5.5.6, downloads the GnuCash 5.17 Windows engine artifact from the run id given
   in `engine_run_id` (default `50820961354`, the run pinned by the existing bundled-build workflow),
   runs the full Windows test suite, builds `dist/Aera` with PyInstaller and checks the bundled
   OCR files.
3. Decodes the `.pfx` into `$RUNNER_TEMP`, signs `dist\Aera\Aera.exe` with `signtool sign /fd sha256
   /tr http://timestamp.digicert.com /td sha256`, and verifies it with `signtool verify /pa /v`.
4. Builds and verifies the Inno Setup installer (including the installed `--native-selfcheck`).
5. Copies the installer to `release\`, signs and verifies that installer the same way, and deletes the
   temporary `.pfx`.
6. Zips `dist\Aera` and uploads `release\*` as `release-windows`.

Limits: only the top-level `Aera.exe` and the installer are signed. DLLs and the GnuCash engine
inside the bundle are not individually signed. Hardware-token or cloud-signing services need a
different signing step (for example Azure Trusted Signing); that is not implemented here. The
workflow has not been tested with a real certificate.

## Android signing flow

On a manual run with `require_signed = true`, the `android-apk` job:

1. Fails before building if any of the four `ANDROID_*` secrets is missing.
2. Builds the debug APK (`app-debug.apk`, debug-signed only) as `aera-android-debug.apk`.
3. Builds `assembleRelease`, zipaligns the unsigned release APK, and signs it with
   `apksigner sign --ks ... --ks-key-alias ...` using environment-variable passwords.
4. Runs `apksigner verify --verbose --print-certs` on the result and uploads it as
   `aera-android-release-signed.apk`.

`android/app/build.gradle.kts` has no `signingConfigs`; the workflow signs the Gradle output
afterwards with the Android build-tools, so no keystore path or password is configured in Gradle.

If the owner creates a release keystore locally (outside the repository), a typical command is:

```bash
keytool -genkeypair -v -keystore aera-release.jks -alias aera -keyalg RSA -keysize 4096 \
  -validity 10000
base64 -w0 aera-release.jks   # save as ANDROID_KEYSTORE_BASE64 (do not commit the file)
```

## Release manifest and SBOM

The `release-manifest` job downloads `release-sbom`, `release-android` and `release-windows`, writes
`release-manifest.json` with `scripts/release_manifest.py` (file name, size, SHA-256 for each
artifact and for `sbom.cdx.json`, plus version and commit), and verifies it with
`scripts/verify_release.py`. The manifest is a hash record, **not** a signature. Check signatures
separately:

```powershell
signtool verify /pa /v Aera-setup-1.0.0-pre8.exe
signtool verify /pa /v dist\Aera\Aera.exe
```

```bash
apksigner verify --verbose --print-certs aera-android-release-signed.apk
python scripts/verify_release.py --manifest release-manifest.json --directory .
```

## If a secret is missing

Run the workflow with `require_signed = false` to build **unsigned** test artifacts and a manifest,
or add the missing secrets. The workflow deliberately fails the signing jobs when
`require_signed = true`; it never invents a certificate or silently produces an unsigned artifact
under a signed name. See [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) for the owner steps and current
blockers.
