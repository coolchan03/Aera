"""Provision or rebuild an unchanged, pinned GnuCash 5.17 native engine."""
from __future__ import annotations
import argparse
import atexit
import hashlib
import importlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

SOURCE_SHA = "bb5a2196a6ac3a3947ad2213d3e60678a8823dd93acb9ca96b41e20168c56052"
SOURCE_REV = "0e302675fff4bf6dccf62ba876c7d306b7152d0e"
REPO_URL = "https://github.com/Gnucash/gnucash-windows-deps-repo/releases/download/gnc-ucrt64-repo/"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN_ROOT = PROJECT_ROOT / ".runtime" / "toolchains"


def confined(value):
    path = Path(value).resolve()
    allowed = (PROJECT_ROOT, TOOLCHAIN_ROOT)
    if os.name != "nt" or not any(path.is_relative_to(base) for base in allowed):
        raise ValueError("Mutable paths must remain in the assigned project/worktree/toolchain roots")
    return path

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def repair_package_hardlinks(msys, cache, evidence):
    """Materialize package hard links as regular files for exFAT staging."""
    repaired = []
    tar = shutil.which("tar") or "tar"
    for archive in sorted(cache.iterdir()):
        if not archive.name.endswith((".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz")):
            continue
        archive_arg = str(archive)
        listing = subprocess.run([str(tar), "-tvf", archive_arg], capture_output=True,
                                 text=True, check=True).stdout.splitlines()
        hardlinks = {}
        for line in listing:
            if " link to " not in line:
                continue
            left, target = line.split(" link to ", 1)
            name = left.rsplit(None, 1)[-1]
            hardlinks[name] = target.strip()
        for name in sorted(hardlinks):
            resolved = name
            seen = set()
            while resolved in hardlinks:
                if resolved in seen:
                    raise RuntimeError("Cyclic package hard-link entry: " + name)
                seen.add(resolved)
                resolved = hardlinks[resolved]
            destination = msys / name
            if destination.exists() and destination.stat().st_size:
                continue
            source = msys / resolved
            if not source.parent.exists():
                source.parent.mkdir(parents=True, exist_ok=True)
            destination.parent.mkdir(parents=True, exist_ok=True)
            content = subprocess.run([str(tar), "-xOf", archive_arg, resolved],
                                     capture_output=True, check=True).stdout
            if not content:
                raise RuntimeError("Package hard-link target has no content: " + resolved)
            destination.write_bytes(content)
            repaired.append(str(destination))
    (evidence / "05b-hardlink-repair.json").write_text(
        json.dumps({"repaired": repaired, "count": len(repaired)}, indent=2) + "\n",
        encoding="utf-8")
    return repaired

def verify_source(archive, source):
    if digest(archive) != SOURCE_SHA:
        raise RuntimeError("Source archive differs from its published SHA256")
    expected, links = set(), 0
    with tarfile.open(archive) as bundle:
        for member in bundle:
            if member.isdir():
                continue
            rel = Path(*Path(member.name).parts[1:])
            if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                raise RuntimeError("Unsafe source archive entry")
            path = source / rel
            expected.add(rel.as_posix())
            if member.issym():
                if not path.is_symlink() or os.readlink(path) != member.linkname:
                    raise RuntimeError("Source symlink differs: " + str(rel))
                links += 1
            elif member.isfile() or member.islnk():
                if path.is_symlink():
                    raise RuntimeError("Source file was replaced by a symlink: " + str(rel))
                with bundle.extractfile(member) as stream:
                    wanted = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest(path) != wanted:
                    raise RuntimeError("Upstream source differs: " + str(rel))
            else:
                raise RuntimeError("Unsupported source archive entry: " + str(rel))
    actual = set()
    def inventory(directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                if entry.is_symlink() or entry.is_file(follow_symlinks=False):
                    actual.add(path.relative_to(source).as_posix())
                elif entry.is_dir(follow_symlinks=False):
                    inventory(path)
                else:
                    raise RuntimeError("Unexpected source filesystem entry: " + entry.path)
    inventory(source)
    actual.discard("po/LINGUAS")
    if actual != expected:
        raise RuntimeError("Source inventory differs: extras=" + repr(sorted(actual - expected)) +
                           " missing=" + repr(sorted(expected - actual)))
    return {"revision":SOURCE_REV, "archive_sha256":SOURCE_SHA, "entries_verified":len(expected), "symlinks":links}

RUNTIME_DIRECTORIES = {
    "TEMP": "tmp", "TMP": "tmp", "TMPDIR": "tmp",
    "APPDATA": "appdata", "LOCALAPPDATA": "local", "USERPROFILE": "profile",
    "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache",
    "GNC_DATA_HOME": "gnucash-data", "GNC_CONFIG_HOME": "gnucash-config",
    "PYTHONUSERBASE": "python",
}

def alias_path(path, root, alias_root):
    """Return the short-drive spelling for a path inside the project root."""
    return alias_root / Path(path).relative_to(root)

def attach_short_alias(root):
    """Map an unused drive letter to the workspace to avoid upstream space bugs."""
    import ctypes
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    subst = system_root / "System32/subst.exe"
    occupied = ctypes.windll.kernel32.GetLogicalDrives()
    for code in range(ord("Z"), ord("D") - 1, -1):
        if occupied & (1 << (code - ord("A"))):
            continue
        drive = chr(code) + ":"
        result = subprocess.run([str(subst), drive, str(root)], capture_output=True, text=True)
        if result.returncode:
            continue
        alias_root = Path(drive + "\\")
        atexit.register(subprocess.run, [str(subst), drive, "/d"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return alias_root
    raise RuntimeError("No unused drive letter is available for a space-free build path")

def build_environment(msys, runtime, parent, alias_root=None, project_root=PROJECT_ROOT):
    """Construct a child environment; inherit only Windows directory identity.

    Do not copy host PATH, credentials, build flags, shell startup hooks, or
    Python/Guile/native-module overrides. Callers confine every mutable path
    before invoking this pure constructor. Never log the parent environment.
    """
    windows_identity = {key.upper(): value for key, value in parent.items()
                        if key.upper() in ("SYSTEMROOT", "WINDIR")}
    system_root = windows_identity.get("SYSTEMROOT") or windows_identity.get("WINDIR")
    if not system_root or not Path(system_root).is_absolute():
        raise RuntimeError("A valid Windows system directory is required")
    windows = Path(system_root)
    path_text = (lambda path: str(alias_path(path, project_root, alias_root))) if alias_root else str
    msys_text = Path(path_text(msys))
    runtime_text = Path(path_text(runtime))
    env = {
        "SYSTEMROOT": str(windows),
        "WINDIR": str(windows),
        "COMSPEC": str(windows / "System32/cmd.exe"),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "PATH": os.pathsep.join(str(path) for path in (
            msys_text / "ucrt64/bin", msys_text / "usr/bin", windows / "System32", windows)),
    }
    env.update({key: str(runtime_text / suffix) for key, suffix in RUNTIME_DIRECTORIES.items()})
    msys_home = "/" + runtime_text.drive[0].lower() + str(runtime_text / "profile")[2:].replace("\\", "/")
    env.update(
        HOMEDRIVE=runtime_text.drive, HOMEPATH=str(runtime_text / "profile")[len(runtime_text.drive):],
        HOME=msys_home, CHERE_INVOKING="1",
        PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1",
        MSYSTEM="UCRT64", GUILE_AUTO_COMPILE="0", GSETTINGS_BACKEND="memory",
        GUILE_LOAD_PATH="/ucrt64/share/guile/site/3.0",
        GUILE_LOAD_COMPILED_PATH="/ucrt64/lib/guile/3.0/site-ccache",
        CTEST_OUTPUT_ON_FAILURE="1", CTEST_PARALLEL_LEVEL="2",
        GNC_SHELL=str(msys_text / "usr/bin/bash.exe"),
    )
    return env

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=PROJECT_ROOT)
    parser.add_argument("--evidence", default=Path(__file__).resolve().parents[1] / "evidence" / "gnucash")
    parser.add_argument("--msys-root", default=TOOLCHAIN_ROOT / "msys64")
    parser.add_argument("--prefix", default=TOOLCHAIN_ROOT / "gnucash-5.17")
    parser.add_argument("--provision", action="store_true", help="First-time rolling package provisioning; creates a lock")
    parser.add_argument("--wait", action="store_true", help="Wait up to four hours for acquisition")
    args = parser.parse_args()
    print("PREPARE_P_ONLY_RUNTIME", flush=True)
    root, evidence = confined(args.root), confined(args.evidence)
    msys, source = confined(args.msys_root), confined(root / "upstream/gnucash-5.17-baseline")
    build, prefix = confined(root / "build/gnucash-5.17-ucrt64"), confined(args.prefix)
    runtime, cache = confined(root / "build/gnucash-runtime-user"), confined(msys / "var/cache/pacman/pkg")
    for path in (evidence, build, prefix, runtime):
        path.mkdir(parents=True, exist_ok=True)
    for suffix in sorted(set(RUNTIME_DIRECTORIES.values())):
        confined(runtime / suffix).mkdir(exist_ok=True)
    alias_root = attach_short_alias(root)
    short_path = lambda path: alias_path(path, root, alias_root)
    env = build_environment(msys, runtime, os.environ, alias_root, root)
    stages = {}
    def save():
        confined(evidence / "build-stages.json").write_text(json.dumps(stages, indent=2) + "\n", encoding="utf-8")
    stages["workspace-alias"] = {"drive":str(alias_root), "target":str(root)}
    def run(label, command, allow_failure=False):
        print("START " + label, flush=True)
        started = time.monotonic()
        log_path = confined(evidence / (label + ".log"))
        with log_path.open("wb") as log:
            result = subprocess.run(command, cwd=short_path(build), env=env, stdout=log, stderr=subprocess.STDOUT)
        stages[label] = {"command":command, "exit_code":result.returncode,
                         "duration_seconds":round(time.monotonic() - started, 3)}
        save()
        print("END " + label + " exit=" + str(result.returncode), flush=True)
        if result.returncode and not allow_failure:
            raise subprocess.CalledProcessError(result.returncode, command)
        return result.returncode
    def shell(label, command, allow_failure=False):
        command = ("export PATH=/ucrt64/bin:/usr/bin; export MINGW_PREFIX=/ucrt64; "
                   "export HOME=" + shlex.quote(env["HOME"]) + "; " + command)
        return run(label, [str(msys / "usr/bin/bash.exe"), "--noprofile", "--norc", "-c", command], allow_failure)
    deadline = time.monotonic() + (14400 if args.wait else 0)
    def ready(path):
        while not path.exists():
            if time.monotonic() >= deadline:
                raise FileNotFoundError("Acquisition has not produced " + str(path))
            time.sleep(15)
    bootstrap_file = confined(evidence / "toolchain-bootstrap.json")
    ready(confined(root / "build/acquisition-state/msys64.json"))
    ready(bootstrap_file)
    bootstrap = json.loads(bootstrap_file.read_text(encoding="utf-8"))
    if digest(confined(bootstrap["archive_path"])) != bootstrap["sha256"]:
        raise RuntimeError("Portable toolchain bootstrap archive differs")
    ready(msys / "usr/bin/bash.exe")
    initialized = confined(root / "build/acquisition-state/msys64-initialized.json")
    if not initialized.exists():
        nsswitch = confined(msys / "etc/nsswitch.conf")
        lines = [line for line in nsswitch.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("db_home:")]
        nsswitch.write_text("\n".join(lines + ["db_home: /home/%U"]) + "\n", encoding="utf-8")
        run("00-msys-initialize", [str(msys / "usr/bin/bash.exe"), "--login", "-c", "true"])
        initialized.write_text(json.dumps({"bootstrap_sha256":bootstrap["sha256"]}) + "\n", encoding="utf-8")
    elif json.loads(initialized.read_text(encoding="utf-8"))["bootstrap_sha256"] != bootstrap["sha256"]:
        raise RuntimeError("MSYS initialization state differs from the locked bootstrap")
    lock_file = confined(evidence / "toolchain-lock.json")
    if args.provision:
        if lock_file.exists():
            raise RuntimeError("A toolchain lock already exists; omit --provision for a locked rebuild")
        shell("01-keyring-init", "pacman-key --init")
        shell("02-keyring-populate", "pacman-key --populate msys2")
        shell("03-core-update", "pacman -Syu --noconfirm", allow_failure=True)
        shell("04-system-update", "pacman -Syu --noconfirm")
        config = confined(msys / "etc/pacman.conf")
        text = config.read_text(encoding="utf-8")
        if "[gnc-ucrt64]" not in text:
            config.write_text(text + "\n[gnc-ucrt64]\nSigLevel = Optional TrustAll\nServer = " + REPO_URL + "\n", encoding="utf-8")
        native = "gcc cmake ninja pkgconf boost gettext-tools gtest libxml2 libxslt glib2 python zlib"
        packages = ["msys/perl"] + ["mingw-w64-ucrt-x86_64-" + name for name in native.split()]
        packages += ["gnc-ucrt64/mingw-w64-ucrt-x86_64-" + name for name in ("guile3", "libdbi-drivers", "swig")]
        shell("05-install-packages", shlex.join(["pacman", "-Syu", "--needed", "--noconfirm"] + packages))
    elif not lock_file.exists():
        raise RuntimeError("No toolchain lock exists; first provision requires --provision")
    shell("06-package-inventory", "pacman -Q")
    repair_package_hardlinks(msys, cache, evidence)
    inventory = dict(line.split(maxsplit=1) for line in (evidence / "06-package-inventory.log").read_text(encoding="utf-8").splitlines() if line.strip())
    if args.provision:
        files = [p for p in sorted(cache.iterdir()) if p.name.endswith((".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz"))]
        lock = {"bootstrap":bootstrap, "packages":inventory, "cache":[{"path":str(confined(p)), "sha256":digest(p)} for p in files]}
        lock_file.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    else:
        lock = json.loads(lock_file.read_text(encoding="utf-8"))
        if lock["packages"] != inventory or lock["bootstrap"]["sha256"] != bootstrap["sha256"]:
            raise RuntimeError("Installed packages or bootstrap differ from the recorded toolchain lock")
        for item in lock["cache"]:
            if digest(confined(item["path"])) != item["sha256"]:
                raise RuntimeError("Retained package archive differs: " + item["path"])
    ready(confined(root / "build/acquisition-state/gnucash-5.17-baseline.json"))
    ready(confined(evidence / "gnucash-source.json"))
    source_record = json.loads((evidence / "gnucash-source.json").read_text(encoding="utf-8"))
    archive = confined(source_record["archive_path"])
    stages["source-before"] = verify_source(archive, source)
    save()
    python = confined(msys / "ucrt64/bin/python.exe")
    def cmake(label, arguments):
        return shell(label, shlex.join(["cmake"] + [str(a) for a in arguments]))
    try:
        cmake("07-configure", ["-S",short_path(source), "-B",short_path(build), "-G","Ninja",
              "-DCMAKE_BUILD_TYPE=RelWithDebInfo", "-DWITH_GNUCASH=OFF", "-DWITH_PYTHON=ON",
              "-DWITH_SQL=ON", "-DWITH_AQBANKING=OFF", "-DWITH_OFX=OFF", "-DMINGW64=ON",
              "-DCMAKE_C_FLAGS=-fno-use-linker-plugin", "-DCMAKE_CXX_FLAGS=-fno-use-linker-plugin",
              "-DPython3_FIND_REGISTRY=NEVER", "-DPython3_EXECUTABLE=" + str(short_path(python)),
              "-DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF", "-DCMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY=OFF",
              "-DCMAKE_INSTALL_PREFIX=" + str(short_path(prefix))])
        python_artifacts = {}
        artifact_names = {"Python3_INCLUDE_DIR", "_Python3_INCLUDE_DIR", "Python3_INCLUDE_DIRS",
                          "Python3_LIBRARY", "Python3_LIBRARY_RELEASE", "Python3_LIBRARY_DEBUG",
                          "_Python3_LIBRARY_RELEASE", "_Python3_LIBRARY_DEBUG"}
        for line in (build / "CMakeCache.txt").read_text(encoding="utf-8").splitlines():
            if "=" not in line or ":" not in line:
                continue
            key, value = line.split("=", 1)
            name = key.split(":", 1)[0]
            if name in artifact_names and value and not value.endswith("-NOTFOUND"):
                for path in value.split(";"):
                    if not confined(path).is_relative_to(msys / "ucrt64"):
                        raise RuntimeError("CMake selected a non-UCRT64 Python artifact: " + path)
                python_artifacts[name] = value
        stages["python-configure-artifacts"] = python_artifacts
        if not any("INCLUDE" in name for name in python_artifacts) or not any("LIBRARY" in name for name in python_artifacts):
            raise RuntimeError("CMake did not expose both expected Python headers and import-library evidence")
        cmake("08-build", ["--build",short_path(build), "--parallel","2"])
        try:
            cmake("09-upstream-check", ["--build",short_path(build), "--target","check", "--parallel","2"])
        finally:
            last_test = build / "Testing/Temporary/LastTest.log"
            if last_test.exists():
                shutil.copyfile(last_test, confined(evidence / "LastTest.log"))
        shell("09-test-inventory", shlex.join(["ctest", "--test-dir", str(short_path(build)), "--show-only=json-v1"]))
        test_inventory = json.loads((evidence / "09-test-inventory.log").read_text(encoding="utf-8"))
        if not test_inventory.get("tests"):
            raise RuntimeError("Upstream check completed without discovering any tests")
        stages["test-count"] = len(test_inventory["tests"])
        cmake("10-install", ["--install",short_path(build)])
        query = "import sysconfig; print(sysconfig.get_path('platlib', 'posix_prefix', {'platbase':" + repr(str(short_path(prefix))) + "}))"
        run("11-binding-location", [str(python), "-c", query])
        binding_dir = confined((evidence / "11-binding-location.log").read_text(encoding="utf-8").strip())
        if not binding_dir.is_relative_to(prefix) or not (binding_dir / "gnucash").is_dir():
            raise RuntimeError("Expected installed Python binding directory was not found")
        env["PYTHONPATH"] = str(binding_dir)
        env["PATH"] = str(prefix / "bin") + os.pathsep + str(msys / "ucrt64/bin") + os.pathsep + env.get("PATH", "")
        probe = ("import importlib,os; from pathlib import Path; "
                 "dll_handles=[os.add_dll_directory(p) for p in " + repr([str(prefix / "bin"), str(msys / "ucrt64/bin")]) + "]; "
                 "import gnucash; from gnucash import Session,SessionOpenMode,Account,Transaction,Split,GncNumeric; "
                 "native=importlib.import_module('gnucash._gnucash_core_c'); expected=Path(" + repr(str(binding_dir)) + ").resolve(); "
                 "assert Path(gnucash.__file__).resolve().is_relative_to(expected); "
                 "assert Path(native.__file__).resolve().is_relative_to(expected); "
                 "print(gnucash.__file__); print(native.__file__); print(GncNumeric(12345,100))")
        run("12-python-import", [str(python), "-c", probe])
        stages["native-runtime"] = {"python":str(python), "prefix":str(prefix), "pythonpath":str(binding_dir), "source_revision":SOURCE_REV}
    finally:
        original_failure = sys.exc_info()[0] is not None
        try:
            stages["source-after"] = verify_source(archive, source)
        except Exception as integrity_error:
            stages["source-after"] = {"error":repr(integrity_error)}
            if not original_failure:
                raise
        finally:
            save()
    print("BASELINE_BUILD_CHECK_AND_IMPORT_VERIFIED", flush=True)

if __name__ == "__main__":
    main()
