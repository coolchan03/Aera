"""Acquire and verify isolated Aera upstream references without installing them.

All disk writes must remain on P:. Snapshot is an explicit new pin operation;
fetch/verify consume recorded exact commits and never silently advance a pin.
Sources are retained as complete GitHub ZIP archives. Nested license/notice
texts remain in those archives and are individually hashed in the lock.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import urllib.error
import urllib.request
import zipfile

SCHEMA_VERSION = 1
EXCLUDED = {"Gnucash/gnucash", "Gnucash/gnucash-on-windows", "Gnucash/gnucash-docs"}
UI_SLUG = "nextlevelbuilder/ui-ux-pro-max-skill"
LICENSE_NAME = re.compile(r"^(licen[cs]e|copying|notice|copyright|authors|attributions?|third.party.notices?)([._-].*)?$", re.I)
REVISION = re.compile(r"^[0-9a-f]{40}$")
USER_AGENT = "Aera-upstream-source-audit/1"

def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def p_path(value):
    path = Path(os.path.abspath(value))
    if os.name != "nt" or path.drive.upper() != "P:":
        raise ValueError(f"Project artifacts must stay on P:, refused {path}")
    resolved_drive = path.resolve().drive.upper()
    if len(resolved_drive) == 2 and resolved_drive != "P:":
        raise ValueError(f"P: path resolves to a different drive: {path}")
    return path

def digest_file(path):
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()

def write_json(path, value):
    path = p_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)

def github_slug(url):
    prefix = "https://github.com/"
    if not url.startswith(prefix):
        raise ValueError(f"Only explicit HTTPS GitHub repository URLs are supported: {url}")
    slug = url[len(prefix):].removesuffix(".git").rstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", slug):
        raise ValueError(f"Invalid repository URL: {url}")
    if any(part in (".", "..") for part in slug.split("/")):
        raise ValueError(f"Invalid repository URL: {url}")
    return slug

def source_id(slug):
    return slug.replace("/", "--").lower()

def request(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=120)

def pin_head(slug):
    with request(f"https://api.github.com/repos/{slug}/commits/HEAD") as response:
        payload = json.load(response)
    sha = payload["sha"]
    if not REVISION.fullmatch(sha):
        raise ValueError(f"Invalid GitHub commit response for {slug}")
    return sha, payload["commit"]["committer"]["date"]

def download(url, target, expected=None):
    target = p_path(target)
    if target.exists():
        current = digest_file(target)
        if expected and current != expected:
            raise ValueError(f"Existing archive hash mismatch: {target}")
        return current
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    try:
        with request(url) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out, 1024 * 1024)
        actual = digest_file(partial)
        if expected and actual != expected:
            raise ValueError(f"Downloaded archive hash mismatch: {url}")
        partial.replace(target)
        return actual
    finally:
        if partial.exists():
            partial.unlink()

def member_path(name, root):
    if "\\" in name:
        raise ValueError(f"Unsafe archive member: {name}")
    parts = PurePosixPath(name).parts
    if not parts or parts[0] != root or any(part in (".", "..") or ":" in part for part in parts):
        raise ValueError(f"Unsafe archive member: {name}")
    if len(parts) < 2:
        return None
    return PurePosixPath(*parts[1:])

def archive_inventory(archive, entry, licenses_dir=None):
    licenses = []
    metadata = {}
    links = []
    count = 0
    with zipfile.ZipFile(archive) as zipped:
        infos = zipped.infolist()
        roots = {PurePosixPath(info.filename).parts[0] for info in infos if info.filename}
        if len(roots) != 1:
            raise ValueError("Source archive must have one repository root")
        root = roots.pop()
        expected_root = f"{github_slug(entry['url']).split('/')[1]}-{entry['revision']}"
        if root != expected_root:
            raise ValueError("Archive root does not identify the expected exact commit")
        for info in infos:
            relative = member_path(info.filename, root)
            if relative is None or info.is_dir():
                continue
            count += 1
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                links.append(str(relative))
                continue
            if LICENSE_NAME.match(relative.name) or any(part.lower() in ("licenses", "licences") for part in relative.parts[:-1]):
                raw = zipped.read(info)
                item = {"path": str(relative), "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw), "archive_member": info.filename}
                if len(relative.parts) == 1 and licenses_dir is not None:
                    target = p_path(licenses_dir / entry["id"] / relative.name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.exists() or target.read_bytes() != raw:
                        target.write_bytes(raw)
                    item["retained_license_path"] = f"licenses/{entry['id']}/{relative.name}"
                licenses.append(item)
            if str(relative) in (".gitmodules", ".gitattributes"):
                metadata[str(relative)] = zipped.read(info).decode("utf-8", errors="replace")
    return {"license_files": sorted(licenses, key=lambda item: item["path"]),
        "archive_file_count": count, "symlink_members": links,
        "gitmodules": metadata.get(".gitmodules"),
        "lfs_attributes": metadata.get(".gitattributes") if "filter=lfs" in metadata.get(".gitattributes", "") else None}

def validate_entry(entry):
    slug = github_slug(entry["url"])
    revision = entry.get("revision") or ""
    if not REVISION.fullmatch(revision):
        raise ValueError("Repository has no exact commit pin")
    identity = source_id(slug)
    expected_path = f"archives/{identity}/{revision}.zip"
    expected_url = f"https://codeload.github.com/{slug}/zip/{revision}"
    if entry.get("id") != identity or entry.get("archive_path") != expected_path or entry.get("archive_url") != expected_url:
        raise ValueError("Lock source identity, path, or URL does not match the pinned repository")
    expected_hash = entry.get("archive_sha256")
    if expected_hash is not None and not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise ValueError("Invalid archive SHA256")
    return slug

def archive_path(root, entry):
    validate_entry(entry)
    return p_path(root / entry["archive_path"])

def acquire_entry(root, entry, licenses_dir, verify_only=False):
    archive = archive_path(root, entry)
    expected = entry.get("archive_sha256")
    if verify_only:
        if not expected or digest_file(archive) != expected:
            raise ValueError(f"Archive hash mismatch or absent pin for {entry['id']}")
    else:
        actual = download(entry["archive_url"], archive, expected)
        entry["archive_sha256"] = actual
    inventory = archive_inventory(archive, entry, None if verify_only else licenses_dir)
    if verify_only:
        wanted = [(item["path"], item["sha256"], item["bytes"]) for item in entry["license_files"]]
        actual = [(item["path"], item["sha256"], item["bytes"]) for item in inventory["license_files"]]
        if wanted != actual:
            raise ValueError(f"License inventory mismatch for {entry['id']}")
        for item in entry["license_files"]:
            retained = item.get("retained_license_path")
            if retained and digest_file(licenses_dir.parent / retained) != item["sha256"]:
                raise ValueError(f"Retained license hash mismatch for {entry['id']}: {item['path']}")
        return
    entry.update(inventory)
    entry["archive_bytes"] = archive.stat().st_size
    entry["acquisition_status"] = "acquired"
    entry["verified_at_utc"] = utc_now()

def new_entry(url):
    slug = github_slug(url)
    revision, committed_at = pin_head(slug)
    identity = source_id(slug)
    return {"id": identity, "url": url, "revision": revision,
        "commit_url": f"https://github.com/{slug}/commit/{revision}",
        "commit_date_utc": committed_at, "selection": "default-branch HEAD snapshot",
        "archive_url": f"https://codeload.github.com/{slug}/zip/{revision}",
        "archive_path": f"archives/{identity}/{revision}.zip",
        "archive_sha256": None, "acquisition_status": "pending",
        "usage": "isolated reference; no runtime integration",
        "license_review": "pending source review",
        "compatibility": "pending integration decision and component-specific review",
        "runtime_installed": False, "binaries_executed": False}

def validate_lock(lock):
    expected = lock.get("expected_repository_urls")
    actual = [entry["url"] for entry in lock["repositories"]]
    if not expected or len(actual) != len(set(actual)) or set(actual) != set(expected):
        raise ValueError("Lock is incomplete or contains duplicate/unexpected repositories")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["snapshot", "fetch", "verify"])
    parser.add_argument("--source-root", required=True, type=p_path)
    parser.add_argument("--lock", required=True, type=p_path)
    parser.add_argument("--manifest", type=p_path)
    args = parser.parse_args()
    temp = p_path(args.source_root.parent / ".tmp" / "upstream-audit")
    temp.mkdir(parents=True, exist_ok=True)
    for key in ("TEMP", "TMP", "TMPDIR"):
        os.environ[key] = str(temp)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    licenses_dir = args.lock.parent / "licenses"
    if args.lock.exists():
        lock = json.loads(args.lock.read_text(encoding="utf-8-sig"))
        if lock.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported lock schema")
    else:
        if args.command != "snapshot":
            raise ValueError("fetch/verify require an existing reviewed lock")
        lock = {"schema_version": SCHEMA_VERSION, "scope": "18 supplemental candidate repositories",
            "created_at_utc": utc_now(), "storage_policy": "P: only",
            "source_storage": "complete pinned source archives; root licenses retained separately",
            "submodules_and_lfs": "Archives do not include submodule contents or LFS payloads; review recorded metadata before use.",
            "repositories": []}
    failures = []
    if args.command == "snapshot":
        if args.manifest is None:
            raise ValueError("snapshot requires --manifest")
        manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
        urls = [item["url"] for item in manifest["repositories"] if github_slug(item["url"]) not in EXCLUDED]
        urls.sort(key=lambda url: (github_slug(url) != UI_SLUG, url.lower()))
        lock["expected_repository_urls"] = urls
        existing = {item["url"]: item for item in lock["repositories"]}
        for url in urls:
            try:
                entry = existing.get(url)
                if entry is None or not entry.get("revision"):
                    entry = new_entry(url)
                    lock["repositories"] = [item for item in lock["repositories"] if item["url"] != url]
                    lock["repositories"].append(entry)
                    write_json(args.lock, lock)
                print(f"ACQUIRE {entry['id']} {entry['revision']}", flush=True)
                acquire_entry(args.source_root, entry, licenses_dir)
                write_json(args.lock, lock)
                print(f"OK {entry['id']} {entry['archive_bytes']} bytes {len(entry['license_files'])} license/notice files", flush=True)
            except Exception as exc:
                failures.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
                print(f"FAIL {url}: {exc}", flush=True)
                if url not in {item["url"] for item in lock["repositories"]}:
                    lock["repositories"].append({"id": source_id(github_slug(url)),
                        "url": url, "revision": None, "acquisition_status": "unavailable",
                        "license_review": "pending; source unavailable", "error": str(exc)})
                write_json(args.lock, lock)
        lock["last_snapshot_at_utc"] = utc_now()
    else:
        validate_lock(lock)
        for entry in lock["repositories"]:
            try:
                if not REVISION.fullmatch(entry.get("revision") or ""):
                    raise ValueError("Repository has no exact commit pin")
                print(f"{args.command.upper()} {entry['id']} {entry['revision']}", flush=True)
                acquire_entry(args.source_root, entry, licenses_dir, args.command == "verify")
            except Exception as exc:
                failures.append({"url": entry["url"], "error": f"{type(exc).__name__}: {exc}"})
                print(f"FAIL {entry['id']}: {exc}", flush=True)
        if args.command == "fetch":
            write_json(args.lock, lock)
    result = {"command": args.command, "completed_at_utc": utc_now(),
        "repositories": len(lock["repositories"]), "failures": failures,
        "success": not failures}
    if args.command != "verify":
        lock["last_operation"] = result
        write_json(args.lock, lock)
    write_json(args.lock.parent / f"{args.command}-result.json", result)
    print(json.dumps(result), flush=True)
    return 1 if failures else 0

if __name__ == "__main__":
    sys.exit(main())
