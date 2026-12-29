#!/usr/bin/env python3
"""Generate a deterministic CycloneDX 1.6 JSON SBOM for Aera.

The SBOM lists:
- Python runtime packages from requirements-ui.txt (required) and packaging/requirements-ocr.txt
  (optional), plus their installed transitive runtime dependencies;
- test and build Python packages marked with scope "excluded";
- bundled OCR and engine components (Tesseract, Leptonica, PDFium, GnuCash);
- the Android Gradle dependencies and plugins declared in android/*.gradle.kts.

It does not list OS libraries, Windows runtime DLLs, the resolved transitive Maven graph, or
anything inside the GnuCash engine folder. See docs/release/SBOM.md for the method and limits.

Run with the project's runtime environment so importlib.metadata can resolve installed versions:

    .runtime/venv/bin/python scripts/make_sbom.py
    .runtime/venv/bin/python scripts/make_sbom.py --check

Without --check the SBOM is written to docs/release/sbom.cdx.json (or --output PATH).
--check regenerates it in memory and exits non-zero when the saved file is different.
"""
from __future__ import annotations

import argparse
from importlib import metadata
import json
import re
import sys
import uuid
from pathlib import Path

try:
    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.utils import canonicalize_name
except ImportError:  # pragma: no cover - the verified environment always has packaging
    print("make_sbom.py needs the 'packaging' Python package (installed with the test requirements).",
          file=sys.stderr)
    raise SystemExit(2)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "docs" / "release" / "sbom.cdx.json"
BOM_NAMESPACE = uuid.UUID("6f35f6c1-0f8e-4b7d-9a51-7f2f5a7c3e11")
SPEC_VERSION = "1.6"

# Each source is (path, scope, group, overrides). A package listed in overrides gets that scope/group.
REQUIREMENT_SOURCES = (
    ("requirements-ui.txt", "required", "python-runtime", {"pytest-qt": ("excluded", "python-test-excluded")}),
    ("packaging/requirements-ocr.txt", "optional", "python-ocr-optional", {}),
    ("packaging/requirements-test.txt", "excluded", "python-test-excluded", {}),
    ("packaging/requirements-build.txt", "excluded", "python-build-excluded", {}),
)
SCOPE_RANK = {"required": 3, "optional": 2, "excluded": 1}

# Installed metadata is the primary licence source. These overrides are used only where the
# installed metadata is a long notice or a composite that is not a usable SPDX value.
LICENSE_OVERRIDES = {
    "reportlab": "BSD-3-Clause",  # metadata classifier says BSD; the long Licence field is a notice
    "pypdfium2": "BSD-3-Clause, Apache-2.0, dependency licenses (see package metadata)",
    "pillow": "MIT-CMU",
    # Build tool, installed only where the Windows bundle is made; fixed here so the file is the same everywhere.
    "pyinstaller": "GPL-2.0-or-later WITH Bootloader-exception",
}

ANDROID_LICENSES = {
    "androidx.core": "Apache-2.0",
    "androidx.activity": "Apache-2.0",
    "androidx.compose.ui": "Apache-2.0",
    "androidx.compose.material3": "Apache-2.0",
    "androidx.compose.compiler": "Apache-2.0",
    "org.jetbrains.kotlinx": "Apache-2.0",
    "org.jetbrains.kotlin": "Apache-2.0",
    "com.android.application": "Apache-2.0",
    "com.android.tools.build": "Apache-2.0",
}

_SPDX_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]*$")


def app_version(root: Path = ROOT) -> str:
    text = (root / "src" / "aera" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("Could not read __version__ from src/aera/__init__.py")
    return match.group(1)


def _license_entry(value: str) -> list[dict]:
    text = (value or "").strip()
    if not text:
        return [{"license": {"name": "NOASSERTION"}}]
    if _SPDX_TOKEN.match(text):
        return [{"license": {"id": text}}]
    if " OR " in text or " AND " in text:
        tokens = [part for part in re.split(r"\s+(?:OR|AND)\s+|\(|\)", text) if part]
        # Expressions with lowercase words such as "dependency licenses" are names, not SPDX.
        if tokens and all(_SPDX_TOKEN.match(token) for token in tokens):
            return [{"expression": text}]
    return [{"license": {"name": text}}]


def _installed_license(dist) -> str:
    meta = dist.metadata
    name = canonicalize_name(meta.get("Name") or "")
    if name in LICENSE_OVERRIDES:
        return LICENSE_OVERRIDES[name]
    expression = meta.get("License-Expression")
    if expression:
        return expression
    license_text = (meta.get("License") or "").strip()
    if license_text and "\n" not in license_text and len(license_text) <= 120:
        return license_text
    for classifier in meta.get_all("Classifier") or []:
        if classifier.startswith("License ::"):
            return classifier.rsplit("::", 1)[-1].strip()
    return "NOASSERTION"


def _read_requirements(path: Path) -> list[tuple[str, str | None]]:
    """[(requirement name, pinned version or None)] from a simple requirements file."""
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        try:
            requirement = Requirement(line)
        except InvalidRequirement as error:
            raise SystemExit(f"{path}: cannot parse requirement {line!r}: {error}") from None
        pinned = None
        specs = list(requirement.specifier)
        if len(specs) == 1 and specs[0].operator == "==":
            pinned = specs[0].version
        out.append((requirement.name, pinned))
    return out


def _distribution(name: str, *, required_by: str, strict: bool):
    try:
        return metadata.distribution(name)
    except metadata.PackageNotFoundError:
        if strict:
            raise SystemExit(f"{required_by}: package {name!r} is not installed in this Python environment. "
                             "Install the project requirements before generating the SBOM.") from None
        return None


def _python_components(root: Path) -> dict[str, dict]:
    """Return canonical-name -> component for Python packages from the requirement files."""
    components: dict[str, dict] = {}

    def add(name: str, version: str, scope: str, group: str, source: str, license_text: str,
            comp_type: str = "library"):
        key = canonicalize_name(name)
        purl = f"pkg:pypi/{key}@{version}"
        existing = components.get(key)
        if existing is not None:
            old_rank = SCOPE_RANK.get(existing["scope"], 0)
            new_rank = SCOPE_RANK.get(scope, 0)
            if old_rank >= new_rank:
                return
        components[key] = {
            "type": comp_type,
            "bom-ref": purl,
            "name": name,
            "version": version,
            "purl": purl,
            "scope": scope,
            "licenses": _license_entry(license_text),
            "properties": [
                {"name": "aera:group", "value": group},
                {"name": "aera:source", "value": source},
            ],
        }

    # First add the direct requirements. Required and optional packages are resolved recursively.
    todo: list[tuple[str, str, str]] = []  # (name, scope, group)
    for rel, scope, group, overrides in REQUIREMENT_SOURCES:
        path = root / rel
        if not path.is_file():
            raise SystemExit(f"Missing requirement file: {rel}")
        for name, pinned in _read_requirements(path):
            key = canonicalize_name(name)
            if key in overrides:
                item_scope, item_group = overrides[key]
            else:
                item_scope, item_group = scope, group
            dist = _distribution(name, required_by=rel, strict=item_scope != "excluded")
            if dist is None:
                # Build/test dependencies are not installed in the Linux verification venv.
                # Use the pinned version when the file pins one; never guess an unpinned version.
                version = pinned or "unpinned"
                license_text = LICENSE_OVERRIDES.get(key, "NOASSERTION")
                add(name, version, item_scope, item_group, rel, license_text)
                continue
            actual = dist.version
            if pinned is not None and actual != pinned:
                raise SystemExit(f"{rel}: {name} is pinned to {pinned} but {actual} is installed. "
                                 "Use the pinned environment before generating the SBOM.")
            # An unpinned test/build package is recorded as "unpinned", not as whatever version this
            # environment happens to have, so the SBOM does not change between developer machines.
            recorded = "unpinned" if item_scope == "excluded" and pinned is None else actual
            add(dist.metadata.get("Name") or name, recorded, item_scope, item_group, rel, _installed_license(dist))
            if item_scope in ("required", "optional"):
                todo.append((dist.metadata.get("Name") or name, item_scope, item_group))

    # Resolve installed transitive runtime dependencies (never test/build-only ones).
    seen: set[str] = set()
    while todo:
        name, scope, group = todo.pop(0)
        key = canonicalize_name(name)
        if key in seen:
            continue
        seen.add(key)
        dist = _distribution(name, required_by="transitive dependencies", strict=True)
        for raw in dist.requires or ():
            try:
                requirement = Requirement(raw)
            except InvalidRequirement:
                continue
            marker = requirement.marker
            if marker is not None:
                try:
                    if not marker.evaluate({"extra": ""}):
                        continue
                except Exception:
                    continue
            dep_name = requirement.name
            dep_key = canonicalize_name(dep_name)
            if dep_key in components and SCOPE_RANK.get(components[dep_key]["scope"], 0) >= SCOPE_RANK[scope]:
                continue
            dep_dist = _distribution(dep_name, required_by=f"{name} requires {dep_name}", strict=True)
            add(dep_dist.metadata.get("Name") or dep_name, dep_dist.version, scope, group,
                f"transitive of {name}", _installed_license(dep_dist))
            todo.append((dep_dist.metadata.get("Name") or dep_name, scope, group))
    return components


def _non_python_components(root: Path) -> list[dict]:
    out = []

    def generic(name: str, version: str, purl: str, comp_type: str, license_text: str, group: str,
                source: str, note: str, extra_properties: list[dict] | None = None):
        properties = [
            {"name": "aera:group", "value": group},
            {"name": "aera:source", "value": source},
            {"name": "aera:note", "value": note},
        ] + (extra_properties or [])
        out.append({
            "type": comp_type,
            "bom-ref": purl,
            "name": name,
            "version": version,
            "purl": purl,
            "scope": "optional",
            "licenses": _license_entry(license_text),
            "properties": properties,
        })

    stage = root / "packaging" / "stage-tesseract.ps1"
    stage_text = stage.read_text(encoding="utf-8") if stage.is_file() else ""
    tesseract_version = re.search(r"\$Release\s*=\s*'([^']+)'", stage_text)
    installer_version = re.search(r"\$Version\s*=\s*'([^']+)'", stage_text)
    sha_match = re.search(r"\$Sha256\s*=\s*'([0-9a-f]{64})'", stage_text)
    generic("Tesseract OCR", tesseract_version.group(1) if tesseract_version else "unknown",
            f"pkg:generic/tesseract-ocr@{tesseract_version.group(1) if tesseract_version else 'unknown'}",
            "application", "Apache-2.0", "ocr-bundled-windows", "packaging/stage-tesseract.ps1",
            "Windows installer staged by packaging/stage-tesseract.ps1; not bundled in the Linux environment.",
            ([{"name": "aera:installer-version", "value": installer_version.group(1)}] if installer_version else []) +
            ([{"name": "aera:installer-sha256", "value": sha_match.group(1)}] if sha_match else []))

    generic("Leptonica", "unknown", "pkg:generic/leptonica@unknown", "library", "BSD-2-Clause",
            "ocr-bundled-windows", "packaging/stage-tesseract.ps1",
            "Version is not pinned in the repository; bundled inside the Tesseract 5.5.6 Windows installer.")
    ocr_pin = {}
    for name, pinned in _read_requirements(root / "packaging" / "requirements-ocr.txt"):
        ocr_pin[canonicalize_name(name)] = pinned or "unpinned"
    pypdfium_version = ocr_pin.get("pypdfium2", "unknown")
    generic("PDFium", "unknown", "pkg:generic/pdfium@unknown", "library", "BSD-3-Clause AND Apache-2.0",
            "ocr-bundled-windows", "packaging/requirements-ocr.txt",
            f"Bundled inside pypdfium2 {pypdfium_version}; the PDFium build revision is not recorded in the "
            "repository or pypdfium2 package metadata.")
    generic("GnuCash", "5.17", "pkg:generic/gnucash@5.17", "application", "GPL-2.0-or-later",
            "gnucash-engine", "docs/GNUCASH_BASELINE.md",
            "Bundled Windows engine (bin/python.exe, libraries and Python bindings) copied next to Aera.exe; "
            "not present in a source checkout or the Linux verification environment.",
            [{"name": "aera:upstream-commit",
              "value": "0e302675fff4bf6dccf62ba876c7d306b7152d0e"}])
    return out


def _android_components(root: Path) -> list[dict]:
    out = []
    app_gradle = (root / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    root_gradle = (root / "android" / "build.gradle.kts").read_text(encoding="utf-8")

    def add(group: str, artifact: str, version: str, kind: str, source: str):
        purl = f"pkg:maven/{group}/{artifact}@{version}"
        license_text = next((value for prefix, value in ANDROID_LICENSES.items()
                             if group == prefix or group.startswith(prefix + ".")), "NOASSERTION")
        out.append({
            "type": "library",
            "bom-ref": purl,
            "name": f"{group}:{artifact}",
            "version": version,
            "purl": purl,
            "scope": "required",
            "licenses": _license_entry(license_text),
            "properties": [
                {"name": "aera:group", "value": kind},
                {"name": "aera:source", "value": source},
                {"name": "aera:note", "value": "Direct Gradle declaration only; the resolved transitive Maven graph "
                                             "is produced by Gradle and is not listed here."},
            ],
        })

    for group, artifact, version in re.findall(r'implementation\("([^:"]+):([^:"]+):([^"]+)"\)', app_gradle):
        add(group, artifact, version, "android-gradle-dependency", "android/app/build.gradle.kts")
    for plugin_id, version in re.findall(r'id\("([^"]+)"\)\s+version\s+"([^"]+)"', root_gradle):
        add(plugin_id, f"{plugin_id}.gradle.plugin", version, "android-gradle-plugin", "android/build.gradle.kts")
    extension = re.search(r'kotlinCompilerExtensionVersion\s*=\s*"([^"]+)"', app_gradle)
    if extension:
        add("androidx.compose.compiler", "compiler", extension.group(1), "android-gradle-dependency",
            "android/app/build.gradle.kts (composeOptions.kotlinCompilerExtensionVersion)")
    return out


def _properties_from_gradle(root: Path) -> list[dict]:
    app_gradle = (root / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    props = []
    for key in ("compileSdk", "minSdk", "targetSdk", "versionCode"):
        match = re.search(rf"\b{key}\s*=\s*(\d+)", app_gradle)
        if match:
            props.append({"name": f"aera:android-{key}", "value": match.group(1)})
    match = re.search(r'versionName\s*=\s*"([^"]+)"', app_gradle)
    if match:
        props.append({"name": "aera:android-versionName", "value": match.group(1)})
    jvm = re.search(r"JavaVersion\.VERSION_(\d+)", app_gradle)
    if jvm:
        props.append({"name": "aera:android-jvm-target", "value": jvm.group(1)})
    return sorted(props, key=lambda item: item["name"])


def build_sbom(root: Path = ROOT) -> dict:
    root = Path(root)
    version = app_version(root)
    py = _python_components(root)
    python_components = sorted(py.values(), key=lambda c: (c["purl"],))
    others = sorted(_non_python_components(root) + _android_components(root), key=lambda c: (c["purl"],))
    component = {
        "type": "application",
        "bom-ref": f"pkg:generic/aera@{version}",
        "name": "Aera",
        "version": version,
        "purl": f"pkg:generic/aera@{version}",
        "licenses": [{"license": {"id": "GPL-3.0-only"}}],
        "properties": [
            {"name": "aera:license-file", "value": "LICENSE"},
            {"name": "aera:repository", "value": "https://github.com/coolchan03/Aera"},
        ],
    }
    metadata_properties = [
        {"name": "aera:generation-note", "value": "built from repository requirement files and installed "
                                                        "distribution metadata; no timestamp, host name or "
                                                        "Python version is recorded"},
        {"name": "aera:sbom-scope",
         "value": "Python runtime/optional packages with installed transitive runtime dependencies, test/build "
                  "packages marked excluded, bundled OCR/engine components, and declared Android Gradle "
                  "dependencies/plugins. Excludes OS libraries, Windows runtime DLLs, developer tools, the "
                  "resolved transitive Maven graph and files inside the GnuCash engine folder. See "
                  "docs/release/SBOM.md."},
        {"name": "aera:timestamp-omitted", "value": "true (output is deterministic; the build record is in the "
                                                    "release manifest and CI logs)"},
    ] + _properties_from_gradle(root)
    metadata_properties.sort(key=lambda item: item["name"])
    bom = {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "version": 1,
        "metadata": {
            "tools": {
                "components": [{
                    "type": "application",
                    "name": "aera-make-sbom",
                    "version": version,
                }]
            },
            "component": component,
            "properties": metadata_properties,
        },
        "components": sorted(python_components + others, key=lambda component: component["purl"],)
    }
    # Deterministic serial number from the contents (the serial itself is not part of the digest).
    digest = json.dumps(bom, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    bom["serialNumber"] = f"urn:uuid:{uuid.uuid5(BOM_NAMESPACE, digest.hex())}"
    return {
        "bomFormat": bom["bomFormat"],
        "specVersion": bom["specVersion"],
        "serialNumber": bom["serialNumber"],
        "version": bom["version"],
        "metadata": bom["metadata"],
        "components": bom["components"],
    }


def render(bom: dict) -> str:
    return json.dumps(bom, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or check Aera's deterministic CycloneDX SBOM.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="SBOM file to write (default: "
                                                                             "docs/release/sbom.cdx.json)")
    parser.add_argument("--check", action="store_true", help="compare with the saved file and do not write")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root (default: parent of scripts/)")
    args = parser.parse_args(argv)
    text = render(build_sbom(args.root))
    output = args.output if args.output.is_absolute() else Path(args.root) / args.output
    if args.check:
        if not output.is_file():
            print(f"SBOM check failed: {output} does not exist.", file=sys.stderr)
            return 1
        if output.read_text(encoding="utf-8") != text:
            print(f"SBOM check failed: {output} is out of date. Run scripts/make_sbom.py to regenerate it.",
                  file=sys.stderr)
            return 1
        print(f"SBOM is up to date: {output}")
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    bom = json.loads(text)
    print(f"Wrote {output} with {len(bom['components'])} components (Aera {app_version(args.root)}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
