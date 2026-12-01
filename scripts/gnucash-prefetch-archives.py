"""Independently retain the three selected upstream source archives on P:."""
from pathlib import Path, PurePosixPath
import hashlib
import json
import os
import re
import shutil
import tarfile
import time
import urllib.request
import zipfile

ROOT = Path(r"P:\AI Projects\Aera\build\archive-prefetch-gnucash")
REPORT = Path(r"P:\AI Projects\Aera-workspaces\gnucash-baseline\evidence\gnucash\archive-prefetch.json")
SOURCES = [
    ("gnucash-on-windows", "Gnucash/gnucash-on-windows", "master",
     "9e7588894098355f432eac05e3aa8ea13df4d467",
     "https://codeload.github.com/Gnucash/gnucash-on-windows/zip/9e7588894098355f432eac05e3aa8ea13df4d467",
     None, ".zip"),
    ("gnucash", "Gnucash/gnucash", "5.17",
     "0e302675fff4bf6dccf62ba876c7d306b7152d0e",
     "https://github.com/Gnucash/gnucash/releases/download/5.17/gnucash-5.17.tar.gz",
     "bb5a2196a6ac3a3947ad2213d3e60678a8823dd93acb9ca96b41e20168c56052", ".tar.gz"),
    ("gnucash-docs", "Gnucash/gnucash-docs", "5.17",
     "6627658b6b47bef1e4e89afe2e2cb3af9db938cd",
     "https://github.com/Gnucash/gnucash/releases/download/5.17/gnucash-docs-5.17.tar.gz",
     "b02c3abb7e24379ad414c43257f45e7f54b527a3862ff896d03ee1ce02633699", ".tar.gz"),
]

def confined(path):
    path = path.resolve()
    allowed = (ROOT.resolve(), REPORT.parent.resolve())
    if os.name != "nt" or path.drive.upper() != "P:" or not any(path.is_relative_to(base) for base in allowed):
        raise ValueError("Prefetch output must stay in its assigned P namespaces")
    return path

def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()

def save(records):
    pending = confined(REPORT.with_suffix(".json.pending"))
    pending.write_text(json.dumps({"schema_version":1, "purpose":"independent archive-only prefetch",
        "repositories":records, "extraction":"not_attempted", "build_status":"not_attempted",
        "test_status":"not_attempted"}, indent=2) + "\n", encoding="utf-8")
    pending.replace(REPORT)

def license_inventory(path):
    rows, count = [], 0
    match = re.compile(r"^(copying|copyright|licen[sc]e|notice|authors)(?:[.\-_]|$)", re.I)
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as bundle:
            for item in bundle.infolist():
                if item.is_dir():
                    continue
                count += 1
                if match.match(PurePosixPath(item.filename).name):
                    with bundle.open(item) as stream:
                        rows.append({"path":item.filename, "size":item.file_size, "sha256":digest(stream)})
    else:
        with tarfile.open(path, "r:gz") as bundle:
            for item in bundle:
                if not item.isfile():
                    continue
                count += 1
                if match.match(PurePosixPath(item.name).name):
                    with bundle.extractfile(item) as stream:
                        rows.append({"path":item.name, "size":item.size, "sha256":digest(stream)})
    return {"regular_file_count":count, "license_files":sorted(rows, key=lambda row:row["path"]),
            "review_status":"inventory_only; no license compatibility conclusion"}

def main():
    print("START_INDEPENDENT_SOURCE_PREFETCH", flush=True)
    confined(ROOT).mkdir(parents=True, exist_ok=True)
    records = []
    for name, repo, ref, revision, url, published, extension in SOURCES:
        target = confined(ROOT / (name + "-" + revision + extension))
        record = {"name":name, "repository":"https://github.com/" + repo, "selected_ref":ref,
            "revision":revision, "archive_url":url, "archive_path":str(target),
            "published_sha256":published, "published_digest_source":
            "https://gnucash.org/news.phtml?lang=en_US" if published else None,
            "extraction":"archive_only", "build_status":"not_attempted", "test_status":"not_attempted"}
        print("PREFETCH_DOWNLOAD " + name, flush=True)
        try:
            if not target.exists():
                partial = confined(target.with_name(target.name + ".partial-" + str(time.time_ns())))
                request = urllib.request.Request(url, headers={"User-Agent":"Aera-source-prefetch/1"})
                with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as out:
                    shutil.copyfileobj(response, out, 1024 * 1024)
                partial.replace(target)
            with target.open("rb") as stream:
                observed = digest(stream)
            record.update(observed_sha256=observed, size_bytes=target.stat().st_size,
                          acquisition_status="downloaded", published_digest_matches=
                          observed == published if published else None)
            if published and observed != published:
                raise RuntimeError("Published archive SHA256 mismatch")
            record["license_inventory"] = license_inventory(target)
            record["acquisition_status"] = "downloaded_and_verified"
        except Exception as error:
            record.update(acquisition_status="failed", error_type=type(error).__name__,
                          error_message=str(error))
        records.append(record)
        print(json.dumps(record), flush=True)
        save(records)
    ok = all(row["acquisition_status"] == "downloaded_and_verified" for row in records)
    print("INDEPENDENT_SOURCE_PREFETCH_COMPLETE" if ok else "INDEPENDENT_SOURCE_PREFETCH_PARTIAL", flush=True)
    raise SystemExit(0 if ok else 1)

if __name__ == "__main__":
    main()
