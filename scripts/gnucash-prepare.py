"""Acquire pinned, unchanged upstream archives and extract them with native Windows tar."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import time
import urllib.request

MSYS_URL = "https://github.com/msys2/msys2-installer/releases/download/2026-11-20/msys2-base-x86_64-20261120.tar.xz"
MSYS_API = "https://api.github.com/repos/msys2/msys2-installer/releases/tags/2026-11-20"
MSYS_SHA = "bd267f65e3656706d5e3b27d4f7d6c498e8ee3a54fcc3be200b7079bfc01f74a"
SOURCES = [
    ("gnucash", "Gnucash/gnucash", "5.17", "0e302675fff4bf6dccf62ba876c7d306b7152d0e",
     "https://github.com/Gnucash/gnucash/releases/download/5.17/gnucash-5.17.tar.gz",
     "bb5a2196a6ac3a3947ad2213d3e60678a8823dd93acb9ca96b41e20168c56052", "release"),
    ("gnucash-on-windows", "Gnucash/gnucash-on-windows", "master", "9e7588894098355f432eac05e3aa8ea13df4d467", None, None, "commit"),
    ("gnucash-docs", "Gnucash/gnucash-docs", "5.17", "6627658b6b47bef1e4e89afe2e2cb3af9db938cd",
     "https://github.com/Gnucash/gnucash/releases/download/5.17/gnucash-docs-5.17.tar.gz",
     "b02c3abb7e24379ad414c43257f45e7f54b527a3862ff896d03ee1ce02633699", "release"),
    ("gnucash-on-windows-future", "Gnucash/gnucash-on-windows", "future", "45354b1233ee11847d3ddc1264bc05eebea324f8",
     None, "0812f860ca29d405a092d96f34cc95e52ef60ff38a08af1217ffae01c5e40645", "commit"),
]

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN_ROOT = PROJECT_ROOT / ".runtime" / "toolchains"


def confined(value):
    path = Path(value).resolve()
    allowed = (PROJECT_ROOT, TOOLCHAIN_ROOT)
    if os.name != "nt" or not any(path.is_relative_to(base) for base in allowed):
        raise ValueError("Mutable paths must remain in the assigned project/worktree/toolchain roots")
    return path

def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def download(url, target, expected=None):
    print("ACQUIRE_ARCHIVE " + target.name, flush=True)
    partial = confined(target.with_name(target.name + ".partial"))
    if not target.exists():
        request = urllib.request.Request(url, headers={"User-Agent": "Aera-baseline/1"})
        with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out, 1024 * 1024)
        partial.replace(target)
    actual = sha256(target)
    if expected and actual != expected:
        raise RuntimeError("Archive SHA256 mismatch: " + target.name)
    print(json.dumps({"archive": str(target), "sha256": actual}), flush=True)
    return actual

def unpack(archive, destination, staging, log_path):
    print("PREPARE_EXTRACTION " + destination.name, flush=True)
    if destination.exists():
        if any(p.name != ".git" for p in destination.iterdir()):
            raise FileExistsError("Refusing to overwrite an existing source/toolchain: " + str(destination))
        destination.rename(confined(staging / (destination.name + "-incomplete-" + str(time.time_ns()))))
    stage = confined(staging / (destination.name + "-native-extract-" + str(time.time_ns())))
    stage.mkdir()
    print("INSPECT_ARCHIVE_LINKS " + destination.name, flush=True)
    hardlinks = []
    with tarfile.open(archive) as bundle:
        for member in bundle:
            relative = Path(member.name)
            if relative.is_absolute() or relative.drive or ".." in relative.parts:
                raise RuntimeError("Unsafe archive entry: " + member.name)
            if member.issym():
                raise RuntimeError("Archive needs a symlink unsupported by the current exFAT extraction: " + member.name)
            if member.islnk():
                hardlinks.append(member.name)
            elif not (member.isfile() or member.isdir()):
                raise RuntimeError("Unsupported archive entry: " + member.name)
    command = [r"C:\Windows\System32\tar.exe", "-xf", str(archive), "-C", str(stage)]
    if hardlinks:
        exclude = confined(staging / (stage.name + ".hardlink-excludes"))
        exclude.write_text("\n".join(hardlinks) + "\n", encoding="utf-8", newline="\n")
        command += ["-X", str(exclude)]
    print("EXTRACT " + destination.name + " materialized_hardlinks=" + str(len(hardlinks)), flush=True)
    with log_path.open("wb") as log:
        subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)
    if hardlinks:
        with tarfile.open(archive) as bundle:
            for name in hardlinks:
                target = confined(stage / name)
                if not target.is_relative_to(stage):
                    raise RuntimeError("Archive hardlink escapes the extraction directory")
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(name) as content, target.open("xb") as out:
                    shutil.copyfileobj(content, out, 1024 * 1024)
    roots = list(stage.iterdir())
    if len(roots) != 1 or not roots[0].is_dir():
        raise RuntimeError("Archive does not contain one expected source root")
    roots[0].rename(destination)
    stage.rmdir()
    print("READY " + str(destination), flush=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=PROJECT_ROOT)
    parser.add_argument("--evidence", default=Path(__file__).resolve().parents[1] / "evidence" / "gnucash")
    parser.add_argument("--msys-root", default=TOOLCHAIN_ROOT / "msys64")
    parser.add_argument("--only", choices=("all", "toolchain", "sources"), default="all")
    args = parser.parse_args()
    print("START_PINNED_ACQUISITION", flush=True)
    root, evidence = confined(args.root), confined(args.evidence)
    msys = confined(args.msys_root)
    downloads, staging = confined(root / "build/downloads"), confined(root / "build/staging")
    state_dir = confined(root / "build/acquisition-state")
    for directory in (downloads, staging, state_dir, confined(root / "upstream"), confined(msys.parent), evidence):
        directory.mkdir(parents=True, exist_ok=True)
    if args.only != "sources":
        archive = confined(downloads / "msys2-base-x86_64-20261120.tar.xz")
        marker = confined(evidence / "toolchain-bootstrap.json")
        if marker.exists():
            previous = json.loads(marker.read_text(encoding="utf-8"))
            if previous["url"] != MSYS_URL or previous["sha256"] != MSYS_SHA:
                raise RuntimeError("Recorded bootstrap differs from the pinned release")
        actual = download(MSYS_URL, archive, MSYS_SHA)
        local_state = confined(state_dir / "msys64.json")
        if not local_state.exists():
            unpack(archive, msys, staging, confined(evidence / "extract-msys64.log"))
        else:
            prior = json.loads(local_state.read_text(encoding="utf-8"))
            if prior["sha256"] != actual or confined(prior["path"]) != msys:
                raise RuntimeError("Local toolchain state differs from the bootstrap lock")
            if not (msys / "usr/bin/bash.exe").is_file():
                raise RuntimeError("Local toolchain marker exists but Bash is missing")
        record = {"name":"msys2-base", "release":"2026-11-20", "url":MSYS_URL, "sha256":actual,
                  "archive_path":str(archive), "path":str(msys), "digest_source":MSYS_API}
        marker.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        local_state.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if args.only == "toolchain":
        return
    for name, repo, ref, revision, url, expected, form in SOURCES:
        url = url or f"https://codeload.github.com/{repo}/zip/{revision}"
        extension = ".tar.gz" if form == "release" else ".zip"
        archive = confined(downloads / f"{name}-{revision}{extension}")
        if name == "gnucash-on-windows-future":
            cached = downloads / "gnucash-on-windows-future.zip"
            if cached.exists():
                archive = confined(cached)
        actual = download(url, archive, expected)
        # Keep the verified release archive isolated from any pre-existing
        # upstream checkout or developer worktree named "gnucash".
        source_dir = "gnucash-5.17-baseline" if name == "gnucash" else name
        state_name = "gnucash-5.17-baseline" if name == "gnucash" else name
        target, marker = confined(root / "upstream" / source_dir), confined(evidence / (name + "-source.json"))
        local_state = confined(state_dir / (state_name + ".json"))
        if marker.exists():
            previous = json.loads(marker.read_text(encoding="utf-8"))
            if previous["revision"] != revision or previous["archive_sha256"] != actual:
                raise RuntimeError("Source archive differs from its recorded lock: " + name)
        extraction = "full" if name == "gnucash" else "archive_only"
        if name == "gnucash":
            if not local_state.exists():
                unpack(archive, target, staging, confined(evidence / ("extract-" + name + ".log")))
            elif not target.is_dir():
                raise RuntimeError("Source marker exists but extracted source is absent: " + name)
        else:
            target.mkdir(parents=True, exist_ok=True)
            canonical_archive = confined(target / (name + "-" + revision + extension))
            if not canonical_archive.exists():
                shutil.copyfile(archive, canonical_archive)
            if sha256(canonical_archive) != actual:
                raise RuntimeError("Canonical support archive differs: " + name)
            archive = canonical_archive
        if local_state.exists():
            prior = json.loads(local_state.read_text(encoding="utf-8"))
            if prior["revision"] != revision or prior["archive_sha256"] != actual or confined(prior["path"]) != target:
                raise RuntimeError("Local source state differs from the pinned acquisition: " + name)
        record = {"name":name, "url":"https://github.com/" + repo, "revision":revision, "ref":ref,
                  "archive_url":url, "archive_sha256":actual, "archive_path":str(archive),
                  "path":str(target), "source_form":form, "extraction":extraction,
                  "license_review":"tracked separately in upstream audit"}
        marker.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        local_state.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(evidence.glob("*-source.json"))]
        lock_path = confined(evidence / "upstream-lock.json")
        lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.exists() else {}
        lock["repositories"] = records
        lock["acquisition_status"] = "complete" if len(records) == len(SOURCES) else "partial"
        lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    print("PINNED_SOURCE_ACQUISITION_COMPLETE", flush=True)

if __name__ == "__main__":
    main()
