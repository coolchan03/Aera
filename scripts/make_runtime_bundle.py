"""Write and check runtime.json for an assembled GnuCash runtime folder.

A bundled runtime is a folder named gnucash-runtime that holds a GnuCash 5.17 runtime plus a
manifest named runtime.json. This script does not download or copy GnuCash. Put the runtime
files in the folder first, then run, for example:

    python scripts/make_runtime_bundle.py --runtime-dir dist\\gnucash-runtime \\
        --python python/python.exe --module-path modules/gnucash --dll-path bin

Every path given is relative to --runtime-dir and must exist inside it. The script writes the
manifest, then checks the folder with aera.bundled_runtime.find_runtime and exits non-zero if
the folder would not load. It is a preparation helper only; it does not run GnuCash.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aera.bundled_runtime import (BundledRuntimeError, MANIFEST_NAME, RUNTIME_FOLDER,
                                  _resolve_inside, find_runtime)
from aera.engine import SUPPORTED_VERSION


def _check_relative(runtime_dir, raw, label, *, want_file):
    """Resolve one user path and check it exists inside runtime_dir. Returns the clean POSIX path."""
    try:
        candidate = _resolve_inside(runtime_dir, raw, label)
    except BundledRuntimeError as error:
        raise BundledRuntimeError(str(error)) from None
    if want_file and not candidate.is_file():
        raise BundledRuntimeError(f"{label} {raw!r} is not a file inside the runtime folder.")
    if not want_file and not candidate.exists():
        raise BundledRuntimeError(f"{label} {raw!r} does not exist inside the runtime folder.")
    return candidate.relative_to(runtime_dir.resolve()).as_posix()


def build_manifest(runtime_dir, python, module_paths=(), dll_paths=(), build_dir=""):
    """Return the manifest dict for checked relative paths inside runtime_dir."""
    runtime_dir = Path(runtime_dir)
    manifest = {
        "version": SUPPORTED_VERSION,
        "python": _check_relative(runtime_dir, python, "python", want_file=True),
        "module_paths": [_check_relative(runtime_dir, item, "module_paths", want_file=False)
                         for item in module_paths],
        "dll_paths": [_check_relative(runtime_dir, item, "dll_paths", want_file=False)
                      for item in dll_paths],
    }
    if build_dir:
        manifest["build_dir"] = _check_relative(runtime_dir, build_dir, "build_dir", want_file=False)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=f"Write {MANIFEST_NAME} for an assembled {RUNTIME_FOLDER} folder (GnuCash {SUPPORTED_VERSION}).")
    parser.add_argument("--runtime-dir", required=True, help=f"The folder that will be named {RUNTIME_FOLDER}.")
    parser.add_argument("--python", required=True, help="Path to the GnuCash Python executable, relative to --runtime-dir.")
    parser.add_argument("--module-path", action="append", default=[], help="GnuCash Python bindings path (repeatable).")
    parser.add_argument("--dll-path", action="append", default=[], help="DLL folder path (repeatable).")
    parser.add_argument("--build-dir", default="", help="Optional GnuCash build folder path.")
    parser.add_argument("--force", action="store_true", help="Replace an existing runtime.json.")
    args = parser.parse_args(argv)

    runtime_dir = Path(args.runtime_dir)
    if not runtime_dir.is_dir():
        print(f"Not written: runtime folder {str(runtime_dir)!r} does not exist. Create it and put the "
              "GnuCash runtime files inside first.", file=sys.stderr)
        return 1
    manifest_path = runtime_dir / MANIFEST_NAME
    if manifest_path.exists() and not args.force:
        print(f"Not written: {str(manifest_path)!r} already exists. Use --force to replace it.", file=sys.stderr)
        return 1
    try:
        manifest = build_manifest(runtime_dir, args.python, args.module_path, args.dll_path, args.build_dir)
    except BundledRuntimeError as error:
        print(f"Not written: {error}", file=sys.stderr)
        return 1
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        bundle = find_runtime(env={"AERA_GNUCASH_BUNDLED_DIR": str(runtime_dir)})
    except BundledRuntimeError as error:
        manifest_path.unlink(missing_ok=True)
        print(f"Not usable, so the manifest was removed: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {manifest_path} for GnuCash {bundle.version}. Checked: python {bundle.python}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
