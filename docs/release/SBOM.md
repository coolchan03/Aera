# Software bill of materials (SBOM)

The committed SBOM is [`sbom.cdx.json`](sbom.cdx.json). It is a CycloneDX 1.6 JSON document generated
by [`scripts/make_sbom.py`](../../scripts/make_sbom.py).

This is a component inventory for the application source and its declared runtime inputs. It is not
a complete OS-level SBOM, not a vulnerability scan, and not a legal licence opinion. See "Limits"
below for what it does not include.

## Regenerate and check

Use the project runtime environment so installed package metadata can be read:

```bash
.runtime/venv/bin/python scripts/make_sbom.py
.runtime/venv/bin/python scripts/make_sbom.py --check
python scripts/feature_registry.py --check
```

`make_sbom.py --check` regenerates the document in memory and fails when the saved file differs. It is
deterministic on the same environment: components are sorted by package URL, there is no timestamp,
and the serial number is a UUID derived from the content.

The committed file was generated on 2026-12-28 in the Linux verification environment
(CPython 3.12.3, x86_64, `.runtime/venv`) from the repository version 1.0.0-pre8. It lists 31
components. `--check` passes in that environment.

## What is included

- **Python runtime packages** (`scope: required`): the direct entries of `requirements-ui.txt`
  (PySide6, openpyxl, pypdf, reportlab, cryptography), except `pytest-qt` which is test-only, plus
  their installed transitive runtime dependencies (for example shiboken6, PySide6_Essentials,
  PySide6_Addons, PySide6_WebEngine, PySide6_Pdf, cffi, pycparser, et_xmlfile, charset-normalizer,
  pillow).
- **OCR Python packages** (`scope: optional`): `pypdfium2` and `pillow` from
  `packaging/requirements-ocr.txt`; `pillow` is already required by `reportlab`, so it is listed under
  `python-runtime`.
- **Test and build packages** (`scope: excluded`): `pytest-qt` (from `requirements-ui.txt`),
  `pytest` and `pyinstaller`. They are marked `excluded` because they are not part of the shipped
  application runtime. A pinned excluded package uses its requirement pin (for example
  `pyinstaller` 6.22.3); an unpinned one (for example `pytest-qt`) records the version as `unpinned`
  so the SBOM does not change between developer machines.
- **Bundled OCR and engine components** (`scope: optional`):
  - Tesseract OCR 5.5.6 (Apache-2.0), Windows installer version 5.5.6.20261219 and installer SHA-256
    from `packaging/stage-tesseract.ps1`;
  - Leptonica (BSD-2-Clause): **version unknown** — it is bundled inside the Tesseract installer and
    no version is pinned in this repository;
  - PDFium (BSD-3-Clause AND Apache-2.0): **version unknown** — it is bundled inside pypdfium2 5.15.2
    and its build revision is not recorded in the repository or pypdfium2 package metadata;
  - GnuCash 5.17 (GPL-2.0-or-later), upstream commit
    `0e302675fff4bf6dccf62ba876c7d306b7152d0e`, as the Windows bundled engine.
- **Android Gradle declarations** (`scope: required`): direct `implementation(...)` dependencies from
  `android/app/build.gradle.kts`, the plugin IDs and versions from `android/build.gradle.kts`
  (`com.android.application` 8.5.2, `org.jetbrains.kotlin.android` 1.9.24) as Maven plugin marker
  artifacts, and the Compose compiler extension 1.5.14. SDK levels, versionCode/versionName and Java
  target are recorded as metadata properties.
- **Application component**: Aera `<version>` (GPL-3.0-only per the repository `LICENSE`).

## How versions and licences are resolved

- Direct Python requirements are read from the four requirement files. Pinned versions must match the
  installed distribution; a mismatch stops generation instead of guessing.
- Transitive Python dependencies come from installed distribution `Requires-Dist` metadata for the
  current interpreter. Environment markers are evaluated with no extra; extras are not pulled in.
- Licences come from installed metadata (`License-Expression`, then a short `License` field, then a
  `License ::` classifier). Four manual overrides replace long or composite metadata with usable
  values: reportlab (`BSD-3-Clause`), pypdfium2 (composite name string from its metadata), Pillow
  (`MIT-CMU`) and the test-only `pytest-qt` (`MIT`, since it is not installed in the verification
  environment). A licence that is still unknown is recorded as `NOASSERTION`; `pyinstaller` is one
  example because it is not installed in the Linux environment.
- Android licences come from the project's `ANDROID_LICENSES` map in `scripts/make_sbom.py`
  (Apache-2.0 for AndroidX, Kotlin, kotlinx and the Android Gradle Plugin). Unknown groups would be
  recorded as `NOASSERTION`.

## Limits

- It does not list OS libraries, Windows runtime DLLs, MSVC runtime files, Qt plugins, fonts, or
  files inside the GnuCash Windows engine folder (MSYS2 libraries, Guile, SQLite and others).
- It lists only direct Android Gradle declarations. The full resolved transitive Maven graph is not
  computed here; Gradle (or a Maven SBOM plugin) must produce that during a real build.
- Leptonica and PDFium versions are recorded as `unknown` with a note; do not treat them as pinned.
- Transitive Python versions come from the installed environment. The committed file matches the
  pinned Linux verification environment; on a different environment, regenerate the SBOM if a
  transitive version differs rather than relying on `--check`.
- The SBOM does not cover the PyInstaller bootloader, the Inno Setup runtime, GitHub Actions runner
  tools or base operating system packages.
- No vulnerability database lookup, signature or attestation is attached. The release manifest
  records this SBOM's SHA-256 next to the artifacts; see [SIGNING.md](SIGNING.md).
