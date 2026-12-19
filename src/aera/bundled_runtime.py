"""Locate and validate a GnuCash runtime bundled with Aera.

A bundled runtime is a folder named ``gnucash-runtime`` that holds a manifest named
``runtime.json`` and the files the manifest points to. All paths in the manifest are relative
to the runtime folder, so the folder can be moved or copied next to the packaged app. No file
is copied and no GnuCash library is loaded here; this module only finds the folder and checks
that it is complete. A missing runtime is not an error: the app runs as its own program without
the native ledger engine. A runtime folder that exists but is damaged raises
``BundledRuntimeError`` so the app can show the reason instead of silently ignoring it.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys

from aera.engine import SUPPORTED_VERSION

RUNTIME_FOLDER = "gnucash-runtime"
MANIFEST_NAME = "runtime.json"
ENV_OVERRIDE = "AERA_GNUCASH_BUNDLED_DIR"
_ALLOWED_KEYS = ("version", "python", "module_paths", "dll_paths", "build_dir")


class BundledRuntimeError(ValueError):
    """A bundled GnuCash runtime folder is present but cannot be used."""


@dataclass(frozen=True)
class RuntimeBundle:
    """A checked runtime folder. Every path is absolute and inside ``folder``."""
    folder: Path
    python: Path
    module_paths: tuple
    dll_paths: tuple
    build_dir: object  # Path or None
    version: str


def _resolve_inside(folder, raw, label):
    """A relative path from the manifest resolved inside the runtime folder."""
    if not isinstance(raw, str) or not raw.strip():
        raise BundledRuntimeError(f"{label} must be a non-empty text path in runtime.json.")
    text = raw.strip()
    relative = Path(text)
    if relative.is_absolute() or relative.drive or text.startswith(("/", "\\")):
        raise BundledRuntimeError(f"{label} must be a relative path inside the runtime folder, not {text!r}.")
    root = folder.resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise BundledRuntimeError(f"{label} {text!r} lies outside the runtime folder.")
    return candidate


def _path_list(folder, raw, label):
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise BundledRuntimeError(f"{label} in runtime.json must be a list of relative paths.")
    paths = []
    for item in raw:
        if not isinstance(item, str):
            raise BundledRuntimeError(f"{label} in runtime.json must contain text paths only.")
        candidate = _resolve_inside(folder, item, label)
        if not candidate.exists():
            raise BundledRuntimeError(f"{label} path {item!r} does not exist in the runtime folder.")
        paths.append(candidate)
    return tuple(paths)


def _load_manifest(folder):
    """Read and validate ``runtime.json`` in folder. Raises BundledRuntimeError on any problem."""
    root = Path(folder).resolve()
    manifest = root / MANIFEST_NAME
    if not manifest.is_file():
        raise BundledRuntimeError(f"The runtime folder {str(root)!r} has no {MANIFEST_NAME}.")
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BundledRuntimeError(f"{MANIFEST_NAME} in {str(root)!r} could not be read: {error}") from None
    if not isinstance(raw, dict):
        raise BundledRuntimeError(f"{MANIFEST_NAME} in {str(root)!r} must be a JSON object.")
    unknown = sorted(set(raw) - set(_ALLOWED_KEYS))
    if unknown:
        raise BundledRuntimeError(f"{MANIFEST_NAME} in {str(root)!r} has unknown keys: {', '.join(unknown)}.")
    version = raw.get("version")
    if version != SUPPORTED_VERSION:
        raise BundledRuntimeError(
            f"The bundled runtime in {str(root)!r} is version {version!r}; this Aera needs GnuCash "
            f"{SUPPORTED_VERSION}.")
    if "python" not in raw:
        raise BundledRuntimeError(f"{MANIFEST_NAME} in {str(root)!r} needs a python entry.")
    python = _resolve_inside(root, raw.get("python"), "python")
    if not python.is_file():
        raise BundledRuntimeError(
            f"The python entry {raw.get('python')!r} in {str(root)!r} is not a file.")
    module_paths = _path_list(root, raw.get("module_paths"), "module_paths")
    dll_paths = _path_list(root, raw.get("dll_paths"), "dll_paths")
    build_text = raw.get("build_dir", "")
    if build_text in (None, ""):
        build_dir = None
    else:
        build_dir = _resolve_inside(root, build_text, "build_dir")
        if not build_dir.is_dir():
            raise BundledRuntimeError(f"build_dir {build_text!r} in {str(root)!r} is not a folder.")
    return RuntimeBundle(folder=root, python=python, module_paths=module_paths, dll_paths=dll_paths,
                         build_dir=build_dir, version=version)


def find_runtime(*, env=None, executable=None, frozen=None, meipass=None, project_root=None):
    """Return the RuntimeBundle to use, or None when no runtime folder exists.

    Search order:
      1. env AERA_GNUCASH_BUNDLED_DIR (an explicit choice; a bad folder raises),
      2. ``gnucash-runtime`` next to the executable (sys.executable when not frozen),
      3. ``gnucash-runtime`` inside the PyInstaller folder (sys._MEIPASS) when frozen,
      4. ``.runtime/gnucash-runtime`` under the project root (development convenience).

    A folder that exists at the first candidate with a folder present is validated; a damaged
    manifest raises BundledRuntimeError instead of falling through to another candidate.
    """
    env = os.environ if env is None else env
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if executable is None:
        executable = Path(sys.executable)
    if meipass is None:
        meipass = getattr(sys, "_MEIPASS", None)
    if project_root is None:
        project_root = Path(__file__).resolve().parents[2]

    chosen = env.get(ENV_OVERRIDE, "")
    if chosen:
        folder = Path(chosen).expanduser()
        if not folder.is_dir():
            raise BundledRuntimeError(f"{ENV_OVERRIDE} points to {str(folder)!r}, which is not a folder.")
        return _load_manifest(folder)

    candidates = [Path(executable).resolve().parent / RUNTIME_FOLDER]
    if frozen and meipass:
        candidates.append(Path(meipass).resolve() / RUNTIME_FOLDER)
    if project_root:
        candidates.append((Path(project_root) / ".runtime" / RUNTIME_FOLDER).resolve())
    seen = set()
    for folder in candidates:
        key = str(folder.resolve())
        if key in seen:
            continue
        seen.add(key)
        if folder.is_dir():
            return _load_manifest(folder)
    return None


def environment_for(bundle):
    """The environment values the native engine reads, for one checked RuntimeBundle."""
    env = {
        "AERA_GNUCASH_PYTHON": str(bundle.python),
        "AERA_GNUCASH_MODULE_PATH": os.pathsep.join(str(p) for p in bundle.module_paths),
        "AERA_GNUCASH_DLL_PATH": os.pathsep.join(str(p) for p in bundle.dll_paths),
    }
    if bundle.build_dir is not None:
        env["AERA_GNUCASH_BUILD_DIR"] = str(bundle.build_dir)
    return env


def describe(bundle):
    """Short status text for logs and messages."""
    return f"GnuCash {bundle.version} bundled runtime in {bundle.folder}"
