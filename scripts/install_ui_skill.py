"""Install pinned UI UX Pro Max assets locally in the Aera project, on P: only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import zipfile

def p_path(value):
    path = Path(os.path.abspath(value))
    if os.name != "nt" or path.drive.upper() != "P:":
        raise ValueError("All project outputs must remain on P:")
    return path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=p_path)
    parser.add_argument("--source-root", required=True, type=p_path)
    args = parser.parse_args()
    lock = json.loads((args.project / "evidence/upstream/upstream-lock.json").read_text())
    entry = next(r for r in lock["repositories"] if r["id"] == "nextlevelbuilder--ui-ux-pro-max-skill")
    archive = p_path(args.source_root / entry["archive_path"])
    if hashlib.sha256(archive.read_bytes()).hexdigest() != entry["archive_sha256"]:
        raise ValueError("Pinned UI source archive hash mismatch")
    installed = args.project / ".agents/skills/ui-ux-pro-max"
    mapped = {}
    origin = {}
    with zipfile.ZipFile(archive) as zipped:
        prefix = "ui-ux-pro-max-skill-" + entry["revision"] + "/"
        names = zipped.namelist()
        for info in zipped.infolist():
            name = info.filename
            if not name.startswith(prefix) or info.is_dir():
                continue
            relative = name[len(prefix):]
            base = "src/ui-ux-pro-max/"
            destination = None
            if relative.startswith(base + "data/"):
                destination = relative[len(base):]
            elif relative.startswith(base + "scripts/") and relative.count("/") == 3 and relative.endswith(".py"):
                destination = relative[len(base):]
            elif relative == ".claude/skills/ui-ux-pro-max/SKILL.md":
                destination = "SKILL.md"
            elif relative == "LICENSE":
                destination = "LICENSE"
            elif relative.startswith(".claude/skills/ui-ux-pro-max/references/") and relative.endswith(".md"):
                destination = "references/" + relative.rsplit("/", 1)[-1]
            elif relative == "src/ui-ux-pro-max/templates/base/quick-reference.md":
                destination = "references/quick-reference.md"
            if destination:
                parts = PurePosixPath(destination).parts
                if any(p in (".", "..") or ":" in p for p in parts) or "\\" in destination:
                    raise ValueError("Unsafe source member")
                if ((info.external_attr >> 16) & 0o170000) == stat.S_IFLNK:
                    raise ValueError("Selected source is a symlink; explicit review required: " + relative)
                mapped[destination] = zipped.read(info)
                origin[destination] = relative
        for required in ("SKILL.md", "LICENSE", "scripts/search.py", "scripts/core.py",
                         "scripts/design_system.py", "references/quick-reference.md", "references/pro-rules.md"):
            if required not in mapped:
                raise ValueError("Required installed asset absent: " + required)
    for directory in sorted({str((installed / name).parent) for name in mapped}):
        p_path(directory).mkdir(parents=True, exist_ok=True)
    def write(item):
        name, raw = item
        target = p_path(installed / name)
        if target.exists():
            if target.read_bytes() != raw:
                raise ValueError("Refusing to overwrite modified installed asset: " + name)
        else:
            target.write_bytes(raw)
        return {"destination": str(target.relative_to(args.project)).replace("\\", "/"),
            "upstream_path": origin[name], "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(write, sorted(mapped.items())))
    evidence = {"upstream_url": entry["url"], "revision": entry["revision"],
        "archive_sha256": entry["archive_sha256"], "license": "MIT",
        "installation": "Project-local universal skill layout; source copy from the pinned archive.",
        "global_settings_changed": False, "dependencies_installed": False,
        "source_files_modified": False, "files": results}
    (args.project / "evidence/upstream/ui-skill-files.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print("Installed and hashed", len(results), "project-local UI UX Pro Max files.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
