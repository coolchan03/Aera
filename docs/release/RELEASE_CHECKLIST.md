# Release checklist

This checklist separates what can be done in the repository from what needs the owner, a Windows
machine, an Android device and an outside security reviewer. As of 2026-12-28 no signed release
artifact exists and the manual release workflow has not been run from this revision.

## Current blockers

- [ ] Windows code-signing certificate (OV/EV) and password stored as `WINDOWS_CERT_PFX_BASE64` and
      `WINDOWS_CERT_PASSWORD`. See [SIGNING.md](SIGNING.md).
- [ ] Android release keystore and passwords stored as `ANDROID_KEYSTORE_BASE64`,
      `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`.
- [ ] A successful `windows-gnucash-engine` workflow run whose `gnucash-engine-5.17-windows`
      artifact can be downloaded; record its run id for the `engine_run_id` input.
- [ ] A real outside human/firm security review. The internal review was an AI agent in the same
      workspace; it is not an outside review. Use [../security/external-review-package.md](../security/external-review-package.md).
- [x] SimpleFIN is archived indefinitely by owner decision (2026-12-28); no live token is needed and the
      feed is not part of release scope. Reference: [../archive/SIMPLEFIN.md](../archive/SIMPLEFIN.md).
- [x] Android debug APK build and emulator smoke on the final tree recorded (`evidence/android-0.4.0-2026-12-25.md`,
      `PROGRESS.md`). Debug-signed only; the home screen showed no server path after the rerun.
- [ ] Windows install/OCR verification from this revision recorded in `PROGRESS.md` (see the Windows
      build notes).

## 1. Before tagging or building

- [ ] Bump the version in `src/aera/__init__.py`; bump `versionCode` and `versionName` in
      `android/app/build.gradle.kts`; update the expected version in `tests/ui/test_settings_page.py`
      and `app_version`/`android_version` in `docs/feature-registry.json`.
- [ ] Update `docs/feature-registry.json` statuses and gaps to match verified evidence; do not mark
      `not_verified` or `blocked` items as verified without a run.
- [ ] Regenerate and check the SBOM and registry:

  ```bash
  .runtime/venv/bin/python scripts/make_sbom.py
  .runtime/venv/bin/python scripts/make_sbom.py --check
  .runtime/venv/bin/python scripts/feature_registry.py --check
  ```

- [ ] Run the full test suites in the Linux verification environment and record counts in
      `PROGRESS.md`:
  - non-UI: `pytest -q tests --ignore=tests/ui`
  - Qt UI (offscreen, with the test environment variables used by the repository; three shards are
    acceptable when the command limit requires it)
  - focused `tests/test_release_metadata.py`, `tests/test_browser.py`, `tests/test_role_enforcement.py`,
    `tests/test_domain_permissions.py`, `tests/test_web_flows.py`.
- [ ] Confirm `git status` contains only intended changes and no `.pfx`, keystore, password,
      company file or real client data.
- [ ] Stage/progress notes state that native GnuCash tests skip unless `AERA_RUN_NATIVE=1`; do not
      count them as passed.

## 2. Run the manual release workflow

1. Push the release commit to a branch (never put secrets in the repository).
2. In GitHub Actions, run **release** (`.github/workflows/release.yml`) on that branch with:
   - `require_signed`: `true` for a real release; `false` only for unsigned test builds;
   - `engine_run_id`: the run id holding `gnucash-engine-5.17-windows`.
3. The workflow fails on purpose if signing was required and a signing secret is missing. Fix the
   secret, not the workflow check.
4. Jobs and what to check:
   - `verify-and-sbom`: registry check, fresh SBOM, Linux release/browser/security/role tests.
   - `android-apk`: debug APK always; signed release APK plus `apksigner verify` when signatures
     are required.
   - `windows-bundle`: full Windows test suite, PyInstaller bundle with bundled OCR, bundled engine
     probe, Inno Setup installer install/uninstall self-check, `signtool verify` when signatures are
     required.
   - `release-manifest`: downloads `release-sbom`, `release-android`, `release-windows`, writes and
     verifies `release-manifest.json`, uploads `aera-release-bundle`.
5. Download `aera-release-bundle`. Check that it contains: `sbom.cdx.json`, `aera-android-debug.apk`,
   `aera-android-release-signed.apk` (when signing was required), `Aera-setup-<version>.exe`,
   `aera-windows-bundled-<version>.zip`, and `release-manifest.json`.

## 3. Verify the downloaded artifacts

- [ ] Hashes:

  ```bash
  python scripts/verify_release.py --manifest release-manifest.json --directory .
  ```

- [ ] Android signature (when signed):

  ```bash
  apksigner verify --verbose --print-certs aera-android-release-signed.apk
  ```

  Confirm the certificate subject is the owner's expected identity, not the debug key. Install the
  debug APK only for testing.

- [ ] Windows signatures (when signed):

  ```powershell
  signtool verify /pa /v Aera-setup-<version>.exe
  signtool verify /pa /v dist\Aera\Aera.exe
  ```

- [ ] Install the Windows installer on a clean Windows 10/11 machine. Start Aera, create a synthetic
      company, run a bank statement OCR import with the bundled Tesseract, and check the About/version.
- [ ] Run the Android APK on an emulator (scripts/android_smoke.py) and on a real phone: sign in to
      a synthetic server, open the new screens, rotate/recreate the activity, check font scaling.
- [ ] Compare the manifest version and commit with the release notes. Record the SBOM SHA-256 in the
      release notes.
- [ ] Test on a copy with a synthetic company and a non-admin user; do not use client data.

## 4. Publish

- [ ] Create the pre-release/release manually in GitHub (the workflow does not publish releases).
      Attach the manifest, SBOM, installer, bundle zip and APKs. Mention that the Android debug APK is
      debug-signed only.
- [ ] Write release notes with version, commit, known gaps (from `docs/feature-registry.json`),
      verification counts, and whether signed or unsigned.
- [ ] Record the final evidence in `PROGRESS.md` and commit it (or attach it to the release).
- [ ] If an outside security review was completed, link its report and confirm high/critical
      findings are closed before calling the release security-reviewed.

## 5. Not covered by this checklist

- Code-signing certificate purchase/renewal and HSM/cloud signing integration.
- Publishing to Google Play, the Microsoft Store or a package manager.
- Automated CVE scanning or attestations (for example SLSA provenance); the SBOM and manifest are
  inputs for those, not replacements.
- A real outside human/firm penetration test.
