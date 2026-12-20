"""Package an installed GnuCash build into a relocatable gnucash-runtime folder.

The folder holds a copy of the install prefix, the Python interpreter that runs the SWIG
bindings, every shared library from the system that GnuCash and the bindings need, and a
runtime.json manifest. The native gate workflow builds and installs GnuCash 5.17 on Ubuntu
24.04, then calls this script to make a runtime bundle that can be downloaded from GitHub and
used without rebuilding GnuCash.

    python scripts/package-runtime.py --prefix /path/to/gnucash-install \\
        --python /usr/bin/python3 --out /tmp/gnucash-runtime \\
        --tar /tmp/gnucash-runtime-linux-x64-5.17.tar.gz

The script checks the folder by importing gnucash in a fresh subprocess with only the bundle
paths, and exits non-zero if that import or the pinned version check fails.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aera.bundled_runtime import MANIFEST_NAME, RUNTIME_FOLDER, find_runtime
from aera.engine import SUPPORTED_REVISION, SUPPORTED_VERSION

# Core system libraries that must come from the host, never from the bundle.
EXCLUDED_PREFIXES = ("linux-vdso", "ld-linux", "ld-musl", "libc.so", "libm.so", "libpthread.so",
                     "libdl.so", "librt.so", "libutil.so", "libresolv.so", "libnsl.so", "libanl.so")
PROBE = (
    "import os\n"
    "from gnucash import _sw_core_utils as core\n"
    "import gnucash\n"
    "print(gnucash.__file__)\n"
    "print(core.gnc_version())\n"
    "print(core.gnc_vcs_rev())\n"
    "print(core.gnc_build_id())\n"
    "book = os.path.join(os.environ['TMPDIR'], 'probe.gnucash')\n"
    "session = gnucash.Session('xml://' + book, gnucash.SessionOpenMode.SESSION_NEW_STORE)\n"
    "session.end()\n"
    "session.destroy()\n"
    "print('session_ok')\n"
)
# The manifest points build_dir at the runtime folder. GnuCash then resolves lib/gnucash
# from GNC_BUILDDIR instead of the absolute install prefix compiled into the libraries.


def is_elf(path):
    try:
        with Path(path).open("rb") as stream:
            return stream.read(4) == b"\x7fELF"
    except OSError:
        return False


def ldd_paths(path, *, env):
    """Absolute shared-library paths that ldd reports for one ELF file, or an empty set."""
    result = subprocess.run(["ldd", str(path)], capture_output=True, text=True, env=env, check=False)
    if result.returncode != 0 and "not a dynamic executable" in (result.stdout + result.stderr):
        return set()
    if result.returncode != 0:
        raise RuntimeError("ldd failed for " + str(path) + ": " + result.stderr.strip())
    found = set()
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if "=>" in line:
            right = line.split("=>", 1)[1].strip()
            if right.startswith("not found"):
                raise RuntimeError("Missing shared library for " + str(path) + ": " + line)
            candidate = right.split(" (", 1)[0].strip()
        else:
            candidate = line.split(" (", 1)[0].strip()
        if candidate.startswith("/"):
            found.add(Path(candidate))
    return found


def python_version_ok(python):
    result = subprocess.run(
        [str(python), "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
        capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError("The selected Python interpreter does not run: " + result.stderr.strip())
    return result.stdout.strip()


def collect_libraries(out, library_dir, *, env):
    """Copy every non-core shared library dependency of the bundle into out/lib."""
    copied = {}
    queue = [path for path in out.rglob("*") if path.is_file() and is_elf(path)]
    queued = {path.resolve() for path in queue}
    library_dir.mkdir(parents=True, exist_ok=True)
    while queue:
        path = queue.pop()
        for dependency in ldd_paths(path, env=env):
            name = dependency.name
            if name.startswith(EXCLUDED_PREFIXES):
                continue
            resolved = dependency.resolve()
            if resolved.is_relative_to(out.resolve()):
                continue
            target = library_dir / name
            if name in copied:
                if copied[name] != resolved:
                    raise RuntimeError(f"Two shared libraries share the name {name}: "
                                       f"{copied[name]} and {resolved}")
                continue
            shutil.copyfile(resolved, target)
            copied[name] = resolved
            if resolved not in queued:
                queued.add(resolved)
                queue.append(target)
    return copied


def write_manifest(out, module_paths, dll_paths):
    manifest = {
        "version": SUPPORTED_VERSION,
        "python": "bin/python3",
        "module_paths": module_paths,
        "dll_paths": dll_paths,
        "build_dir": ".",
    }
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                     encoding="utf-8")


def probe_bundle(out, *, python_version):
    """Import gnucash from the bundle in a fresh process with only bundle paths set."""
    with tempfile.TemporaryDirectory(prefix="aera-runtime-probe-") as temp:
        home = Path(temp)
        env = {
            "PATH": os.pathsep.join((str(out / "bin"), "/usr/bin", "/bin")),
            "HOME": str(home),
            "TMPDIR": str(home),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
            "GSETTINGS_BACKEND": "memory",
            "GUILE_AUTO_COMPILE": "0",
        }
        for name in ("TEMP", "TMP", "GNC_DATA_HOME", "GNC_CONFIG_HOME", "XDG_DATA_HOME",
                     "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            folder = home / name.lower()
            folder.mkdir(exist_ok=True)
            env[name] = str(folder)
        bundle = find_runtime(env={"AERA_GNUCASH_BUNDLED_DIR": str(out)})
        env["PYTHONPATH"] = os.pathsep.join(str(path) for path in bundle.module_paths)
        search = [str(path) for path in bundle.dll_paths]
        env["DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"] = os.pathsep.join(search)
        if bundle.build_dir is not None:
            env["GNC_UNINSTALLED"] = "1"
            env["GNC_BUILDDIR"] = str(bundle.build_dir)
        result = subprocess.run([str(bundle.python), "-B", "-c", PROBE], cwd=home, env=env,
                                capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError("The packaged runtime did not open a GnuCash session:\n" + result.stderr.strip())
        lines = result.stdout.splitlines()
        if len(lines) < 5 or lines[1] != SUPPORTED_VERSION or lines[4] != "session_ok":
            raise RuntimeError("The packaged runtime reported an unexpected result: " + result.stdout.strip())
        from aera._gnucash_worker import revision_matches
        if not revision_matches(lines[2], SUPPORTED_VERSION, SUPPORTED_REVISION):
            raise RuntimeError("The packaged runtime revision does not match the pinned engine: "
                               + lines[2] + " (" + lines[3] + ")")
        if not Path(lines[0]).resolve().is_relative_to(out.resolve()):
            raise RuntimeError("gnucash was imported from outside the bundle: " + lines[0])
        return {"module": lines[0], "version": lines[1], "revision": lines[2], "build_id": lines[3],
                "session": "xml backend loaded"}


def package(prefix, python, out, tar_path=None, bindings=None):
    prefix, python, out = Path(prefix).resolve(), Path(python).resolve(), Path(out).resolve()
    if not prefix.is_dir():
        raise RuntimeError("Installed GnuCash prefix not found: " + str(prefix))
    if out.exists() and any(out.iterdir()):
        raise RuntimeError("Output folder exists and is not empty: " + str(out))
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(prefix, out, dirs_exist_ok=True, symlinks=False)
    python_version = python_version_ok(python)
    (out / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(python, out / "bin" / "python3")
    (out / "bin" / "python3").chmod(0o755)
    if bindings is None:
        candidates = sorted(out.glob("lib/python*/site-packages"))
        if len(candidates) != 1 or not (candidates[0] / "gnucash").is_dir():
            raise RuntimeError("Could not find one installed gnucash Python package under lib/python*/site-packages")
        bindings_dir = candidates[0]
    else:
        bindings_dir = (out / bindings).resolve()
        if not bindings_dir.is_relative_to(out) or not (bindings_dir / "gnucash").is_dir():
            raise RuntimeError("The bindings folder must hold the gnucash package inside the runtime folder")
    clean_env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    libraries = collect_libraries(out, out / "lib", env=clean_env)
    module_path = bindings_dir.relative_to(out).as_posix()
    write_manifest(out, [module_path], ["lib", "lib/gnucash"])
    probe = probe_bundle(out, python_version=python_version)
    if tar_path is not None:
        tar_path = Path(tar_path).resolve()
        tar_path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tar_path, "w:gz") as archive:
            archive.add(out, arcname=RUNTIME_FOLDER)
    return {"runtime": str(out), "python_version": python_version, "module_paths": [module_path],
            "libraries_copied": len(libraries), "probe": probe,
            "tar": str(tar_path) if tar_path is not None else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"Package an installed GnuCash {SUPPORTED_VERSION} build "
                                                 f"as a relocatable {RUNTIME_FOLDER} folder.")
    parser.add_argument("--prefix", required=True, help="Installed GnuCash prefix (cmake --install output).")
    parser.add_argument("--python", required=True, help="Python executable whose ABI matches the bindings.")
    parser.add_argument("--out", required=True, help=f"New {RUNTIME_FOLDER} folder to write.")
    parser.add_argument("--tar", default=None, help="Optional .tar.gz path to write (folder named gnucash-runtime).")
    parser.add_argument("--bindings", default=None,
                        help="Optional bindings folder relative to --out when it is not lib/python*/site-packages.")
    args = parser.parse_args(argv)
    try:
        summary = package(args.prefix, args.python, args.out, args.tar, args.bindings)
    except Exception as error:
        print("Runtime packaging failed: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
