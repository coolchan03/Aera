#!/usr/bin/env python3
"""Locked, headless Linux build of the pinned GnuCash 5.17 engine.

This is the Linux companion to scripts/gnucash-build-runner.py (Windows). It uses
only the package URLs and SHA-256 values in scripts/gnucash-linux-lock.json, the
pinned GnuCash git commit in third_party/gnucash, and the pinned libdbi sources.
No package is resolved from a moving channel and no patch is applied to GnuCash.

Usage:
    python scripts/gnucash-linux-build.py --check
    python scripts/gnucash-linux-build.py --verify --run-tests
    python scripts/gnucash-linux-build.py --build --root .runtime/gnucash-repro

--check validates the lock file only. --verify checks an existing environment,
build, install and Python bindings against the lock, and optionally runs ctest.
--build creates a fresh environment and builds, tests, installs and probes the
engine. It refuses to reuse a non-empty target directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = Path(__file__).with_name("gnucash-linux-lock.json")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")


def load_lock(path=LOCK_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def source_commit(source):
    """HEAD commit of a source checkout, without changing global git config."""
    source = Path(source)
    done = subprocess.run(["git", "-c", f"safe.directory={source.resolve()}", "-C", str(source),
                           "rev-parse", "HEAD"], capture_output=True, text=True)
    if done.returncode == 0:
        return done.stdout.strip()
    return ""


def validate_lock(lock):
    """Return a list of problems in the lock file; empty means valid."""
    errors = []
    if not isinstance(lock, dict):
        return ["lock must be a JSON object"]
    if lock.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    gnc = lock.get("gnucash")
    if not isinstance(gnc, dict):
        errors.append("gnucash must be an object")
    else:
        if gnc.get("version") != "5.17":
            errors.append("gnucash.version must be 5.17")
        if not isinstance(gnc.get("commit"), str) or not COMMIT.fullmatch(gnc["commit"]):
            errors.append("gnucash.commit must be a 40-character commit hash")
        archive = gnc.get("release_archive")
        if not isinstance(archive, dict) or not SHA256.fullmatch(str(archive.get("sha256", ""))):
            errors.append("gnucash.release_archive.sha256 must be a SHA-256 hash")
        elif not str(archive.get("url", "")).startswith("https://"):
            errors.append("gnucash.release_archive.url must be HTTPS")
    libraries = lock.get("native_libraries")
    if not isinstance(libraries, list) or not libraries:
        errors.append("native_libraries must be a non-empty list")
    else:
        for index, item in enumerate(libraries):
            if not isinstance(item, dict):
                errors.append(f"native_libraries[{index}] must be an object")
                continue
            for key in ("name", "version", "url"):
                if not isinstance(item.get(key), str) or not item[key].strip():
                    errors.append(f"native_libraries[{index}].{key} must be text")
            if not SHA256.fullmatch(str(item.get("sha256", ""))):
                errors.append(f"native_libraries[{index}].sha256 must be a SHA-256 hash")
            if not str(item.get("url", "")).startswith("https://"):
                errors.append(f"native_libraries[{index}].url must be HTTPS")
    packages = lock.get("conda_packages")
    if not isinstance(packages, list) or not packages:
        errors.append("conda_packages must be a non-empty list")
    else:
        seen = set()
        for index, item in enumerate(packages):
            if not isinstance(item, dict):
                errors.append(f"conda_packages[{index}] must be an object")
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                errors.append(f"conda_packages[{index}].name must be text")
            elif name in seen:
                errors.append(f"duplicate conda package {name}")
            else:
                seen.add(name)
            if not isinstance(item.get("version"), str) or not item["version"]:
                errors.append(f"conda_packages[{index}].version must be text")
            if not SHA256.fullmatch(str(item.get("sha256", ""))):
                errors.append(f"conda_packages[{index}].sha256 must be a SHA-256 hash")
            if not str(item.get("url", "")).startswith("https://"):
                errors.append(f"conda_packages[{index}].url must be HTTPS")
    build = lock.get("build")
    if not isinstance(build, dict):
        errors.append("build must be an object")
    else:
        if build.get("generator") != "Ninja":
            errors.append("build.generator must be Ninja")
        options = build.get("cmake_options", {})
        expected = {"WITH_GNUCASH": "OFF", "WITH_PYTHON": "ON", "WITH_SQL": "ON",
                    "WITH_AQBANKING": "OFF", "WITH_OFX": "OFF"}
        for key, value in expected.items():
            if options.get(key) != value:
                errors.append(f"build.cmake_options.{key} must be {value}")
        if not isinstance(build.get("expected_upstream_tests"), int) or build["expected_upstream_tests"] <= 0:
            errors.append("build.expected_upstream_tests must be a positive integer")
        if not build.get("required_locales"):
            errors.append("build.required_locales must not be empty")
    return errors


def explicit_environment(lock):
    """Conda explicit spec. Every line carries its own SHA-256."""
    lines = ["@EXPLICIT"]
    for item in lock["conda_packages"]:
        lines.append(f"{item['url']}#{item['sha256']}")
    return "\n".join(lines) + "\n"


def conda_inventory(env_path):
    """Installed package identity from conda-meta, keyed by name."""
    folder = Path(env_path) / "conda-meta"
    if not folder.is_dir():
        raise FileNotFoundError(f"no conda-meta directory in {env_path}")
    inventory = {}
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        inventory[data["name"]] = {
            "version": data.get("version", ""),
            "build": data.get("build", ""),
            "channel": data.get("channel", ""),
            "url": data.get("url", ""),
            "sha256": data.get("sha256", ""),
        }
    return inventory


def compare_inventory(env_path, lock):
    """Return package differences between an installed environment and the lock."""
    installed = conda_inventory(env_path)
    wanted = {item["name"]: item for item in lock["conda_packages"]}
    problems = []
    for name in sorted(set(wanted) - set(installed)):
        problems.append(f"missing package: {name}")
    for name in sorted(set(installed) - set(wanted)):
        problems.append(f"extra package: {name}")
    for name in sorted(set(wanted) & set(installed)):
        for key in ("version", "build", "sha256", "url"):
            if installed[name][key] != wanted[name][key]:
                problems.append(f"{name}: {key} differs from the lock")
    return problems


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(command, *, cwd=None, env=None, log=None, check=True):
    print("+", " ".join(str(part) for part in command), flush=True)
    if log is None:
        result = subprocess.run([str(part) for part in command], cwd=cwd, env=env)
        code = result.returncode
    else:
        log = Path(log)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as stream:
            stream.write(("\n$ " + " ".join(str(part) for part in command) + "\n").encode("utf-8"))
            stream.flush()
            result = subprocess.run([str(part) for part in command], cwd=cwd, env=env,
                                    stdout=stream, stderr=subprocess.STDOUT)
            code = result.returncode
        print(f"  exit={code} log={log}", flush=True)
    if check and code:
        raise SystemExit(code)
    return code


def build_env(env_dir, local_dir, locales, extra=None):
    env_dir, local_dir, locales = Path(env_dir), Path(local_dir), Path(locales)
    env = {
        "PATH": os.pathsep.join([str(env_dir / "bin"), "/usr/local/bin", "/usr/bin", "/bin"]),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "CONFIG_SHELL": "/bin/bash",
        "SHELL": "/bin/bash",
        "LOCPATH": str(locales),
        "GUILE_AUTO_COMPILE": "0",
        "GSETTINGS_BACKEND": "memory",
        "LD_LIBRARY_PATH": os.pathsep.join([str(env_dir / "lib"), str(local_dir / "lib")]),
        "PKG_CONFIG_PATH": os.pathsep.join([str(env_dir / "lib/pkgconfig"), str(local_dir / "lib/pkgconfig")]),
        "CC": str(env_dir / "bin/x86_64-conda-linux-gnu-cc"),
        "CXX": str(env_dir / "bin/x86_64-conda-linux-gnu-c++"),
    }
    if extra:
        env.update(extra)
    return env


def probe_bindings(env_dir, prefix):
    """Import the installed bindings in the conda interpreter and return version/revision."""
    env_dir, prefix = Path(env_dir), Path(prefix)
    python = env_dir / "bin/python"
    if not python.is_file():
        raise FileNotFoundError(f"missing interpreter {python}")
    query = subprocess.run(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('platlib', 'posix_prefix', {'platbase': " + repr(str(prefix)) + "}))"],
        capture_output=True, text=True, check=True,
        env={"PATH": str(env_dir / "bin") + os.pathsep + "/usr/bin:/bin"},
    )
    site = Path(query.stdout.strip())
    if not (site / "gnucash" / "__init__.py").is_file():
        raise RuntimeError(f"installed gnucash package not found under {site}")
    code = (
        "import json, importlib; from gnucash import _sw_core_utils; "
        "native = importlib.import_module('gnucash._gnucash_core_c'); "
        "print(json.dumps({'version': _sw_core_utils.gnc_version(), "
        "'revision': _sw_core_utils.gnc_vcs_rev(), 'module': native.__file__}))"
    )
    env = {
        "PATH": str(env_dir / "bin") + os.pathsep + "/usr/bin:/bin",
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": str(site),
        "LD_LIBRARY_PATH": os.pathsep.join([str(env_dir / "lib"), str(prefix / "lib"), str(prefix / "lib/gnucash")]),
        "GSETTINGS_BACKEND": "memory", "GUILE_AUTO_COMPILE": "0",
        "XDG_DATA_HOME": "/tmp/aera-gnc-probe/data", "XDG_CONFIG_HOME": "/tmp/aera-gnc-probe/config",
        "XDG_CACHE_HOME": "/tmp/aera-gnc-probe/cache",
    }
    done = subprocess.run([str(python), "-c", code], capture_output=True, text=True, env=env)
    if done.returncode:
        raise RuntimeError("GnuCash binding probe failed: " + done.stderr.strip()[-500:])
    line = next((row for row in reversed(done.stdout.splitlines()) if row.startswith("{")), "{}")
    return json.loads(line)


def make_locales(locale_dir, names):
    """Build the small locale set the GnuCash date tests require (en_US, en_GB, fr_FR)."""
    locale_dir = Path(locale_dir)
    locale_dir.mkdir(parents=True, exist_ok=True)
    tool = shutil.which("localedef")
    if not tool:
        if all((locale_dir / name).is_dir() for name in names):
            return
        raise RuntimeError("localedef is required to build the GnuCash test locales")
    for name in names:
        if (locale_dir / name).is_dir():
            continue
        language, _, encoding = name.partition(".")
        code = run([tool, "-i", language, "-f", encoding or "UTF-8", str(locale_dir / name)], check=False)
        if code:
            raise RuntimeError(f"localedef failed for {name}")
        alias = locale_dir / language
        if not alias.exists():
            try:
                alias.symlink_to(name, target_is_directory=True)
            except OSError:
                shutil.copytree(locale_dir / name, alias)
        short = locale_dir / (language + "." + (encoding or "UTF-8").lower())
        if short != locale_dir / name and not short.exists():
            try:
                short.symlink_to(name, target_is_directory=True)
            except OSError:
                shutil.copytree(locale_dir / name, short)


def download(url, target, expected):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        print("download", url, flush=True)
        request = urllib.request.Request(url, headers={"User-Agent": "Aera-GnuCash-build/1"})
        partial = target.with_name(target.name + ".partial")
        with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out, 1024 * 1024)
        partial.replace(target)
    actual = sha256_file(target)
    if actual != expected:
        raise RuntimeError(f"SHA-256 mismatch for {target}: {actual} != {expected}")
    return target


def extract(archive, destination):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite {destination}")
    with tarfile.open(archive) as bundle:
        members = bundle.getmembers()
        top = {Path(member.name).parts[0] for member in members if Path(member.name).parts}
        if len(top) != 1:
            raise RuntimeError("source archive must hold one root directory")
        for member in members:
            if member.name.startswith("/") or ".." in Path(member.name).parts:
                raise RuntimeError("unsafe archive entry: " + member.name)
        bundle.extractall(destination.parent)
    return destination.parent / next(iter(top))


def build_engine(lock, root, solver, jobs, evidence):
    root, evidence = Path(root).resolve(), Path(evidence)
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"{root} is not empty; choose a fresh --root for a reproducible build")
    root.mkdir(parents=True, exist_ok=True)
    env_dir, local_dir, locale_dir = root / "env", root / "local", root / "locales"
    source_tar_dir, build_dir, prefix = root / "sources", root / "build", root / "install"
    source_dir = ROOT / lock["gnucash"]["submodule_path"]
    if not (source_dir / "CMakeLists.txt").is_file():
        raise SystemExit("third_party/gnucash is not initialized; run git submodule update --init third_party/gnucash")
    actual_commit = source_commit(source_dir)
    if actual_commit != lock["gnucash"]["commit"]:
        raise SystemExit("third_party/gnucash is not at the locked commit")

    spec = root / "environment.lock.txt"
    spec.write_text(explicit_environment(lock), encoding="utf-8")
    run([solver, "create", "-y", "-p", env_dir, "--file", spec], log=evidence / "environment.log")
    problems = compare_inventory(env_dir, lock)
    if problems:
        raise SystemExit("environment differs from the lock: " + "; ".join(problems[:10]))

    make_locales(locale_dir, lock["build"]["required_locales"])
    env = build_env(env_dir, local_dir, locale_dir)
    # libdbi-drivers 0.9.0 asks the linker for -lsqlite while conda-forge ships libsqlite3.so.
    (local_dir / "lib").mkdir(parents=True, exist_ok=True)
    sqlite_alias = local_dir / "lib" / "libsqlite.so"
    if not sqlite_alias.exists():
        sqlite_alias.symlink_to((env_dir / "lib" / "libsqlite3.so").resolve())
    sources = []
    for item in lock["native_libraries"]:
        archive = download(item["url"], source_tar_dir / (Path(item["name"] + "-" + item["version"] + ".tar.gz")),
                           item["sha256"])
        extracted = extract(archive, source_tar_dir / f"{item['name']}-{item['version']}")
        sources.append((item, extracted))
        run(["bash", "./configure", *[part.format(env=env_dir, local=local_dir) for part in item["configure"]]],
            cwd=extracted, env=env, log=evidence / f"{item['name']}-configure.log")
        if item["name"] == "libdbi":
            run(["make", f"-j{jobs}"], cwd=extracted, env=env, log=evidence / "libdbi-build.log")
            run(["make", "install"], cwd=extracted, env=env, log=evidence / "libdbi-build.log")
        else:
            run(["make", f"-j{jobs}", "-C", "drivers/sqlite3"], cwd=extracted, env=env,
                log=evidence / "libdbi-drivers-build.log")
            code = run(["make", "-C", "drivers/sqlite3", "install"], cwd=extracted, env=env,
                       log=evidence / "libdbi-drivers-build.log", check=False)
            if code:
                built = extracted / "drivers/sqlite3/.libs/libdbdsqlite3.so"
                (local_dir / "lib/dbd").mkdir(parents=True, exist_ok=True)
                shutil.copy2(built, local_dir / "lib/dbd/libdbdsqlite3.so")

    configure = [
        str(env_dir / "bin/cmake"), "-S", str(source_dir), "-B", str(build_dir), "-G", "Ninja",
        f"-DCMAKE_BUILD_TYPE={lock['build']['build_type']}",
        *[f"-D{k}={v}" for k, v in lock["build"]["cmake_options"].items()],
        f"-DPython3_EXECUTABLE={env_dir / 'bin/python'}",
        f"-DCMAKE_INSTALL_PREFIX={prefix}",
        f"-DCMAKE_PREFIX_PATH={local_dir};{env_dir}",
        f"-DCMAKE_INCLUDE_PATH={local_dir}/include;{env_dir}/include",
        f"-DCMAKE_LIBRARY_PATH={local_dir}/lib;{env_dir}/lib",
        f"-DLIBDBI_INCLUDE_PATH={local_dir}/include",
        f"-DLIBDBI_LIBRARY={local_dir}/lib/libdbi.so",
        f"-DLIBDBI_DRIVERS={local_dir}/lib/dbd/libdbdsqlite3.so",
        f"-DLIBDBI_DRIVERS_DIR={local_dir}/lib/dbd",
        f"-DGNC_DBD_DIR={local_dir}/lib/dbd",
    ]
    configure_env = build_env(env_dir, local_dir, locale_dir, {
        "GUILE_AUTO_COMPILE": "0",
        # The CMake ChangeLog target runs git inside third_party/gnucash. Pass the safe
        # directory for this build process only; never edit global git configuration.
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "safe.directory",
        "GIT_CONFIG_VALUE_0": str(source_dir.resolve()),
    })
    run(configure, env=configure_env, log=evidence / "configure.log")
    run([env_dir / "bin/cmake", "--build", build_dir, "--parallel", str(jobs)], env=configure_env,
        log=evidence / "build.log")
    # The default target builds the library and bindings; the check target builds the
    # test executables (as the Windows runner does) and runs them once.
    run([env_dir / "bin/cmake", "--build", build_dir, "--target", "check", "--parallel", str(jobs)],
        env=configure_env, log=evidence / "build-check.log")
    junit = (evidence / "upstream-junit.xml").resolve()
    junit.parent.mkdir(parents=True, exist_ok=True)
    run([env_dir / "bin/ctest", "--test-dir", build_dir, "--output-on-failure", "--output-junit", junit],
        env=configure_env, log=evidence / "upstream-tests.log")
    run([env_dir / "bin/cmake", "--install", build_dir], env=configure_env, log=evidence / "install.log")
    probe = probe_bindings(env_dir, prefix)
    if probe.get("version") != "5.17" or not str(probe.get("revision", "")).startswith(lock["gnucash"]["commit"][:7]):
        raise SystemExit(f"binding probe does not match the pinned engine: {probe}")
    tests = ET.parse(junit).getroot().attrib
    if int(tests.get("failures", "0")) or int(tests.get("tests", "0")) != lock["build"]["expected_upstream_tests"]:
        raise SystemExit(f"unexpected upstream test result: {tests}")
    record = {"root": str(root), "commit": lock["gnucash"]["commit"], "environment_packages": len(lock["conda_packages"]),
              "upstream_tests": tests, "binding_probe": probe, "lock_schema": 1}
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "reproducible-build-result.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print("REPRODUCIBLE_BUILD_VERIFIED", json.dumps(record), flush=True)


def verify(lock, args):
    errors = validate_lock(lock)
    if errors:
        print("lock invalid: " + "; ".join(errors), file=sys.stderr)
        return 1
    problems = []
    source = Path(args.source)
    if source.is_dir():
        actual = source_commit(source)
        if actual and actual != lock["gnucash"]["commit"]:
            problems.append(f"source commit {actual} != locked {lock['gnucash']['commit']}")
        elif not actual and not (source / "CMakeLists.txt").is_file():
            print("source checkout not found; skipped source commit check", file=sys.stderr)
    else:
        print("source checkout not found; skipped source commit check", file=sys.stderr)
    env_dir = Path(args.env)
    if env_dir.is_dir():
        try:
            problems.extend(compare_inventory(env_dir, lock))
        except (OSError, KeyError, ValueError) as error:
            problems.append(f"environment inventory unreadable: {error}")
    else:
        print("environment not found; skipped package inventory check", file=sys.stderr)
    build = Path(args.build_dir)
    if build.is_dir():
        cache = build / "CMakeCache.txt"
        if not cache.is_file():
            problems.append("build directory has no CMakeCache.txt")
        else:
            text = cache.read_text(encoding="utf-8", errors="replace")
            for key, value in lock["build"]["cmake_options"].items():
                if f"{key}:BOOL={value}" not in text:
                    problems.append(f"CMakeCache does not have {key}={value}")
            if f"CMAKE_GENERATOR:INTERNAL={lock['build']['generator']}" not in text:
                problems.append("CMake generator differs from lock")
    else:
        print("build directory not found; skipped CMake cache check", file=sys.stderr)
    install = Path(args.install)
    if env_dir.is_dir() and install.is_dir():
        try:
            probe = probe_bindings(env_dir, install)
            if probe.get("version") != "5.17":
                problems.append(f"binding version {probe.get('version')} != 5.17")
            if not str(probe.get("revision", "")).startswith(lock["gnucash"]["commit"][:7]):
                problems.append(f"binding revision {probe.get('revision')} != locked commit")
            print("binding probe:", json.dumps(probe))
        except Exception as error:  # report, keep checking
            problems.append(f"binding probe failed: {error}")
    if args.run_tests:
        if not build.is_dir():
            problems.append("cannot run tests: build directory missing")
        else:
            env = build_env(env_dir, Path(args.local), Path(args.locales))
            junit = Path(args.junit).resolve()
            junit.parent.mkdir(parents=True, exist_ok=True)
            code = run([env_dir / "bin/ctest", "--test-dir", build, "--output-on-failure",
                        "--output-junit", junit], env=env, check=False)
            if code:
                problems.append(f"ctest exited {code}")
            elif junit.is_file():
                attributes = ET.parse(junit).getroot().attrib
                print("ctest:", json.dumps(attributes))
                if int(attributes.get("failures", "0")):
                    problems.append(f"ctest reported {attributes['failures']} failures")
                if int(attributes.get("tests", "0")) != lock["build"]["expected_upstream_tests"]:
                    problems.append(f"ctest ran {attributes.get('tests')} tests, lock expects {lock['build']['expected_upstream_tests']}")
    if problems:
        print("LOCK VERIFICATION FAILED:", file=sys.stderr)
        for problem in problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    print(f"LOCK VERIFIED: GnuCash {lock['gnucash']['version']} {lock['gnucash']['commit'][:12]}, "
          f"{len(lock['conda_packages'])} pinned packages")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Locked headless GnuCash 5.17 Linux build")
    parser.add_argument("--lock", default=str(LOCK_PATH))
    parser.add_argument("--check", action="store_true", help="validate the lock file only")
    parser.add_argument("--print-explicit", action="store_true", help="print the pinned conda explicit spec")
    parser.add_argument("--verify", action="store_true", help="verify source, env, build and bindings against the lock")
    parser.add_argument("--run-tests", action="store_true", help="with --verify, also run ctest and check the count")
    parser.add_argument("--build", action="store_true", help="create and build a fresh reproducible tree")
    parser.add_argument("--source", default=str(ROOT / "third_party/gnucash"))
    parser.add_argument("--env", default=str(ROOT / ".runtime/gnc-env"))
    parser.add_argument("--local", default=str(ROOT / ".runtime/gnc-local"))
    parser.add_argument("--build-dir", "--build-path", dest="build_dir", default=str(ROOT / ".runtime/gnc-build"))
    parser.add_argument("--install", default=str(ROOT / ".runtime/gnc-install"))
    parser.add_argument("--locales", default=str(ROOT / ".runtime/locales"))
    parser.add_argument("--junit", default=str(ROOT / ".runtime/gnc-junit.xml"))
    parser.add_argument("--root", default=str(ROOT / ".runtime/gnucash-linux-repro"))
    parser.add_argument("--solver", default=str(ROOT / ".runtime/mamba/bin/micromamba"))
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--evidence", default=str(ROOT / "evidence/upstream/gnucash-5.17-repro"))
    args = parser.parse_args(argv)
    lock = load_lock(args.lock)
    if args.print_explicit:
        errors = validate_lock(lock)
        if errors:
            print("lock invalid: " + "; ".join(errors), file=sys.stderr)
            return 1
        sys.stdout.write(explicit_environment(lock))
        return 0
    if args.build:
        errors = validate_lock(lock)
        if errors:
            print("lock invalid: " + "; ".join(errors), file=sys.stderr)
            return 1
        build_engine(lock, args.root, args.solver, args.jobs, Path(args.evidence))
        return 0
    if args.verify:
        return verify(lock, args)
    errors = validate_lock(lock)
    if errors:
        print("LOCK INVALID:", file=sys.stderr)
        for error in errors:
            print("  - " + error, file=sys.stderr)
        return 1
    print(f"LOCK OK: GnuCash {lock['gnucash']['version']}, {len(lock['conda_packages'])} pinned packages, "
          f"{len(lock['native_libraries'])} pinned native libraries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
