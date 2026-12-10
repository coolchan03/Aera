"""Create a verified packed checkpoint for explicitly owned Aera files on D:.

No push, global Git setting, credential environment, hook/signing bypass,
worktree file replacement, or unrelated index/ref update is performed.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
import uuid

class CheckpointError(Exception):
    pass

def runtime_environment(source, temp):
    """A narrow child environment; never log input values."""
    upper = {key.upper(): value for key, value in source.items()}
    forbidden = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                 "GIT_CONFIG_PARAMETERS")
    if any(upper.get(key) for key in forbidden) or upper.get("GIT_CONFIG_COUNT", "0") != "0":
        raise CheckpointError("Inherited Git redirection or dynamic configuration requires explicit review")
    allowed = {
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH",
        "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
        "XDG_CONFIG_HOME", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
        "GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM",
        "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE",
    }
    result = {key: value for key, value in upper.items() if key in allowed}
    result.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
                  PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                  GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    return result

def relative_path(value):
    if not isinstance(value, str) or not value or any(c in value for c in ("\0", "\n", "\r", "\\", ":")):
        raise CheckpointError("Invalid checkpoint path")
    if value.startswith("/") or any(p in ("", ".", "..") for p in value.split("/")):
        raise CheckpointError("Checkpoint paths must be explicit relative files")
    if value == ".git" or value.startswith((".git/", ".tmp/")) or "company-ready" in value.split("/"):
        raise CheckpointError("Internal or excluded paths cannot enter a checkpoint")
    return value

def blob_id(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()

def clean_bytes(raw, expected, protected=None):
    if protected and hashlib.sha256(raw).hexdigest() != protected:
        raise CheckpointError("Protected source bytes changed")
    for candidate in (raw, raw.replace(b"\r\n", b"\n")):
        if blob_id(candidate) == expected:
            if protected and candidate != raw:
                raise CheckpointError("Git would transform protected source bytes")
            return candidate
    raise CheckpointError("Git requires a transform beyond reviewed raw/LF handling")

def tree_records(raw):
    result = {}
    for record in raw.split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            mode, kind, object_id = meta.split()
            result[name.decode("utf-8")] = (mode.decode(), kind.decode(), object_id.decode())
    return result

def require_equal_tree(actual, expected):
    if actual != expected:
        raise CheckpointError("Imported tree differs from the exact approved path/mode/blob set")

def json_value(value, path):
    for key in path.split("."):
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value

class Git:
    def __init__(self, root, env):
        executable = shutil.which("git", path=env.get("PATH", ""))
        if not executable:
            raise CheckpointError("Git is unavailable in the narrow runtime environment")
        self.root, self.env = root, env
        self.base = [executable, "-c", "safe.directory=" + root.as_posix(), "-C", str(root)]

    def run(self, *args, data=None, ok=(0,), timeout=180):
        try:
            result = subprocess.run(self.base + list(args), input=data,
                capture_output=True, cwd=self.root, env=self.env, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise CheckpointError("Git operation timed out; no environment or output values logged") from None
        if result.returncode not in ok:
            raise CheckpointError("Git operation failed with exit code " + str(result.returncode))
        return result.stdout

    def policy(self):
        hooks_setting = self.run("config", "--get", "core.hooksPath", ok=(0, 1)).strip()
        if hooks_setting:
            raise CheckpointError("Custom hooks paths require normal Git; no policy was bypassed")
        common = Path(self.run("rev-parse", "--git-common-dir").decode().strip())
        if not common.is_absolute():
            common = self.root / common
        hooks = Path(hooks_setting.decode()) if hooks_setting else common / "hooks"
        if not hooks.is_absolute():
            hooks = self.root / hooks
        hook_names = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit",
                      "reference-transaction", "post-index-change")
        active = [name for name in hook_names for suffix in ("", ".exe", ".cmd", ".bat", ".ps1")
                  if (hooks / (name + suffix)).is_file()]
        signing = self.run("config", "--bool", "--get", "commit.gpgsign", ok=(0, 1)).strip()
        if signing not in (b"", b"false", b"true"):
            raise CheckpointError("Unsupported signing policy")
        eol = self.run("config", "--get", "core.autocrlf", ok=(0, 1)).strip()
        if eol not in (b"", b"false", b"true", b"input"):
            raise CheckpointError("Unsupported line-ending policy")
        if active or signing == b"true":
            raise CheckpointError("Active commit/ref/index hooks or signing require normal Git; no policy was bypassed")
        return {"custom_hook_path": bool(hooks_setting), "active_hooks": [],
                "commit_signing": False, "autocrlf": eol.decode() or "unset"}

    def import_pack(self, payloads, modes, parent, message, temporary_ref):
        author = self.run("var", "GIT_AUTHOR_IDENT").strip()
        committer = self.run("var", "GIT_COMMITTER_IDENT").strip()
        if any(b"\n" in value or b"\r" in value for value in (author, committer)):
            raise CheckpointError("Invalid Git identity format")
        process = subprocess.Popen(self.base + ["-c", "fastimport.unpackLimit=0",
            "fast-import", "--quiet", "--done"], cwd=self.root, env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for mark, (name, raw) in enumerate(payloads.items(), 1):
                process.stdin.write(b"blob\nmark :" + str(mark).encode() + b"\ndata " +
                                    str(len(raw)).encode() + b"\n" + raw + b"\n")
            body = message.encode("utf-8")
            process.stdin.write(b"commit " + temporary_ref.encode() + b"\nauthor " + author +
                b"\ncommitter " + committer + b"\ndata " + str(len(body)).encode() + b"\n" +
                body + b"\nfrom " + parent.encode() + b"\n")
            for mark, name in enumerate(payloads, 1):
                quoted = json.dumps(name, ensure_ascii=False).encode("utf-8")
                process.stdin.write(b"M " + modes[name].encode() + b" :" + str(mark).encode() +
                                    b" " + quoted + b"\n")
            process.stdin.write(b"\ndone\n")
            process.stdin.close()
            process.stdin = None
            process.communicate(timeout=1800)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            if process.poll() is None:
                taskkill = Path(self.env.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
                subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True, env=self.env, cwd=self.root, timeout=30)
            process.communicate(timeout=30)
            raise CheckpointError("Packed import did not complete; target branch was not advanced") from None
        if process.returncode:
            raise CheckpointError("Packed import failed; target branch was not advanced")

def checkpoint(recipe_path):
    temp = Path(r"D:\AI Projects\_Scratch\Aera-Codex\main")
    temp.mkdir(parents=True, exist_ok=True)
    env = runtime_environment(os.environ, temp)
    os.environ.clear()
    os.environ.update(env)
    if os.name != "nt" or recipe_path.drive.upper() != "D:":
        raise CheckpointError("The recipe must remain on D:")
    recipe = json.loads(recipe_path.read_text(encoding="utf-8-sig"))
    root = Path(recipe["worktree"]).absolute()
    if os.name != "nt" or root.drive.upper() != "D:" or recipe_path.drive.upper() != "D:":
        raise CheckpointError("Checkpoint inputs and writes must remain on D:")
    branch, parent = recipe["branch"], recipe["expected_parent"]
    if not re.fullmatch("[0-9a-f]{40}", parent):
        raise CheckpointError("An exact SHA1 parent is required")
    paths = [relative_path(p) for p in recipe["paths"]]
    if not paths or len(paths) != len(set(paths)):
        raise CheckpointError("Checkpoint file scope is empty or duplicated")
    allowed = {relative_path(p) for p in recipe.get("allowed_unstaged_paths", [])}
    protected = {relative_path(k): v for k, v in recipe.get("protected_sha256", {}).items()}
    if any(not re.fullmatch("[0-9a-f]{64}", value) for value in protected.values()):
        raise CheckpointError("Invalid protected SHA256")
    expected_raw = {relative_path(k): v for k, v in recipe.get("expected_sha256", {}).items()}
    if any(not re.fullmatch("[0-9a-f]{64}", value) for value in expected_raw.values()):
        raise CheckpointError("Invalid expected SHA256")
    record_path = relative_path(recipe["record_path"]) if recipe.get("record_path") else None
    if record_path and record_path not in paths:
        paths.append(record_path)
    if allowed.intersection(paths) or not set(protected).issubset(paths) or not set(expected_raw).issubset(set(paths) | allowed):
        raise CheckpointError("Excluded dependencies overlap scope, or hash guards are outside it")
    if any(name in expected_raw and expected_raw[name] != digest for name, digest in protected.items()):
        raise CheckpointError("Raw hash guards disagree")
    git = Git(root, env)
    ref = "refs/heads/" + branch
    git.run("check-ref-format", ref)
    if git.run("symbolic-ref", "HEAD").decode().strip() != ref or git.run("rev-parse", "HEAD").decode().strip() != parent:
        raise CheckpointError("Worktree branch or parent changed")
    index_path = Path(git.run("rev-parse", "--git-path", "index").decode().strip())
    if not index_path.is_absolute():
        index_path = root / index_path
    if index_path.drive.upper() != "D:" or index_path.with_name(index_path.name + ".lock").exists():
        raise CheckpointError("Worktree index has an active lock or lies outside D:")
    if git.run("ls-files", "--unmerged"):
        raise CheckpointError("Unmerged entries must be resolved before checkpointing")
    policy = git.policy()
    staged = set(git.run("diff", "--cached", "--name-only", "-z").decode().split("\0")) - {""}
    if staged - set(paths):
        raise CheckpointError("Existing staged files outside the approved scope must be preserved")
    for check in recipe.get("checks", []):
        check_path = root / relative_path(check["path"])
        value = json.loads(check_path.read_text(encoding="utf-8-sig"))
        for key, wanted in check["expect"].items():
            if json_value(value, key) != wanted:
                raise CheckpointError("Required verification evidence did not pass")
    base_tree = tree_records(git.run("ls-tree", "-rz", parent))
    unexpected = set(git.run("diff", "--name-only", "-z", parent).decode().split("\0")) - {""} - set(paths) - allowed
    if unexpected:
        raise CheckpointError("Unapproved tracked changes exist outside checkpoint scope")
    root_resolved = root.resolve()
    if len(root_resolved.drive) == 2 and root_resolved.drive.upper() != "D:":
        raise CheckpointError("The D: worktree resolves to another drive")
    snapshots = {}
    for name in paths:
        if name == record_path:
            continue
        path = root / name
        if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
            raise CheckpointError("Only regular owned files may enter the checkpoint")
        try:
            path.resolve().relative_to(root_resolved)
        except ValueError:
            raise CheckpointError("An owned path resolves outside its worktree") from None
        raw = path.read_bytes()
        if len(raw) > 32 * 1024 * 1024:
            raise CheckpointError("A selected file exceeds the checkpoint size limit")
        if name in expected_raw and hashlib.sha256(raw).hexdigest() != expected_raw[name]:
            raise CheckpointError("Expected working-file bytes changed")
        if name in protected and hashlib.sha256(raw).hexdigest() != protected[name]:
            raise CheckpointError("Protected working-tree bytes changed")
        snapshots[name] = raw
    dependencies = {name: digest for name, digest in expected_raw.items() if name in allowed}
    for name, digest in dependencies.items():
        path = root / name
        if path.is_symlink():
            raise CheckpointError("Excluded dependency cannot be a symlink")
        try:
            path.resolve().relative_to(root_resolved)
        except ValueError:
            raise CheckpointError("Excluded dependency resolves outside the worktree") from None
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise CheckpointError("An excluded dependency differs from its reviewed bytes")
    record = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "mechanism": "Packed temporary ref; Git-clean blob comparison; exact tree/parent/raw-byte gates; guarded branch update; native index synchronization",
        "parent": parent, "git_policy": policy, "file_count": len(protected),
        "files": [{"path": name, "sha256": digest} for name, digest in sorted(protected.items())],
        "environment": "Narrow Windows/Git allowlist; D: scratch TEMP/TMP; no credential variables forwarded",
        "scope": "Proof published only when the helper verifies all selected bytes and the exact imported tree."}
    if record_path:
        record_file = root / record_path
        try:
            record_file.parent.resolve().relative_to(root_resolved)
        except ValueError:
            raise CheckpointError("Evidence output resolves outside its worktree") from None
        if record_file.is_symlink() or record_path in expected_raw or record_path in protected:
            raise CheckpointError("Generated mechanics evidence cannot replace a frozen/protected file")
        record_file.parent.mkdir(parents=True, exist_ok=True)
        record_file.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
        snapshots[record_path] = record_file.read_bytes()
    snapshots = dict(sorted(snapshots.items()))
    if sum(map(len, snapshots.values())) > 64 * 1024 * 1024:
        raise CheckpointError("Checkpoint scope exceeds the memory/stream size limit")
    names_input = "".join(name + "\n" for name in snapshots).encode("utf-8")
    ignored = git.run("check-ignore", "--stdin", data=names_input, ok=(0, 1)).decode().splitlines()
    approved_ignored = {relative_path(p) for p in recipe.get("approved_ignored_paths", [])}
    if not approved_ignored.issubset(paths):
        raise CheckpointError("Ignored-path approval must be within the exact checkpoint scope")
    if set(ignored) - approved_ignored:
        raise CheckpointError("An ignored path lacks explicit approval in the recipe")
    attr_data = "".join(name + "\0" for name in snapshots).encode("utf-8")
    attributes = git.run("check-attr", "-z", "--stdin", "filter", "working-tree-encoding", data=attr_data).split(b"\0")
    for offset in range(0, len(attributes) - 1, 3):
        if attributes[offset + 2] not in (b"unspecified", b"unset"):
            raise CheckpointError("Custom filters or encodings require normal Git; no policy was bypassed")
    expected_blobs = git.run("hash-object", "--stdin-paths", data=names_input, timeout=900).decode().splitlines()
    if len(expected_blobs) != len(snapshots):
        raise CheckpointError("Git returned an incomplete clean-blob inventory")
    payloads, modes = {}, {}
    filemode = git.run("config", "--bool", "--get", "core.filemode", ok=(0, 1)).strip() == b"true"
    expected_tree = dict(base_tree)
    for (name, raw), expected in zip(snapshots.items(), expected_blobs):
        if not re.fullmatch("[0-9a-f]{40}", expected):
            raise CheckpointError("Invalid Git clean blob ID")
        payloads[name] = clean_bytes(raw, expected, protected.get(name))
        if name in base_tree and base_tree[name][1] != "blob":
            raise CheckpointError("Submodule or non-blob replacement is unsupported")
        mode = base_tree[name][0] if name in base_tree else ("100755" if filemode and (root / name).stat().st_mode & 0o111 else "100644")
        modes[name] = mode
        expected_tree[name] = (mode, "blob", expected)
    temporary_ref = "refs/heads/_aera_checkpoint/" + uuid.uuid4().hex
    if git.run("rev-parse", "--verify", "--quiet", temporary_ref, ok=(0, 1)).strip():
        raise CheckpointError("Temporary checkpoint ref already exists")
    print("PACKED_CHECKPOINT_IMPORT", len(payloads), flush=True)
    if git.policy() != policy:
        raise CheckpointError("Git policy changed during preparation")
    git.import_pack(payloads, modes, parent, recipe["message"], temporary_ref)
    commit = git.run("rev-parse", temporary_ref).decode().strip()
    ancestry = git.run("rev-list", "--parents", "-n", "1", commit).decode().split()
    if ancestry != [commit, parent]:
        raise CheckpointError("Imported commit has an unexpected parent")
    require_equal_tree(tree_records(git.run("ls-tree", "-rz", commit)), expected_tree)
    selected_by_id = {blob_id(raw): raw for raw in payloads.values()}
    raw_objects = git.run("cat-file", "--batch", data="".join(oid + "\n" for oid in selected_by_id).encode(), timeout=900)
    position = 0
    for object_id, expected_raw in selected_by_id.items():
        end = raw_objects.index(b"\n", position)
        header = raw_objects[position:end].split()
        if len(header) != 3 or header[0].decode() != object_id or header[1] != b"blob":
            raise CheckpointError("Packed object identity/type mismatch")
        size = int(header[2]); position = end + 1
        if raw_objects[position:position + size] != expected_raw:
            raise CheckpointError("Packed object bytes differ from the approved snapshot")
        position += size + 1
    for name, original in snapshots.items():
        if (root / name).read_bytes() != original:
            raise CheckpointError("An owned working file changed during checkpointing")
    for name, digest in dependencies.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise CheckpointError("An excluded dependency changed during checkpointing")
    if git.policy() != policy or git.run("symbolic-ref", "HEAD").decode().strip() != ref:
        raise CheckpointError("Branch or Git policy changed before publication")
    git.run("update-ref", ref, commit, parent)
    if git.run("symbolic-ref", "HEAD").decode().strip() != ref or git.run("rev-parse", ref).decode().strip() != commit:
        raise CheckpointError("Branch changed before index synchronization")
    git.run("read-tree", commit, timeout=900)
    if git.run("symbolic-ref", "HEAD").decode().strip() != ref or git.run("rev-parse", "HEAD").decode().strip() != commit:
        raise CheckpointError("Branch changed after index synchronization")
    if tree_records(git.run("ls-tree", "-rz", "HEAD")) != expected_tree:
        raise CheckpointError("Published tree did not match the verified import")
    if git.run("diff", "--cached", "--name-only", "-z"):
        raise CheckpointError("Index synchronization did not complete")
    changed = set(git.run("diff", "--name-only", "-z", "HEAD").decode().split("\0")) - {""}
    if changed - allowed:
        raise CheckpointError("Unexpected working-tree changes remain after synchronization")
    git.run("update-ref", "-d", temporary_ref, commit)
    result = {"commit": commit, "parent": parent, "selected_files": len(payloads),
        "protected_files_verified": len(protected), "excluded_dependencies_verified": len(dependencies), "index_synchronized": True,
        "allowed_unstaged_paths": sorted(changed), "policy_bypassed": False}
    receipt = temp / ("packed-checkpoint-" + commit + ".json")
    receipt.write_text(json.dumps({"verification": record, "result": result}, indent=2) + "\n", encoding="utf-8")
    result["receipt"] = str(receipt)
    print(json.dumps(result), flush=True)
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", required=True, type=Path)
    args = parser.parse_args()
    try:
        checkpoint(args.recipe.absolute())
    except CheckpointError as exc:
        print("CHECKPOINT_REFUSED:", str(exc), flush=True)
        return 1
    except Exception as exc:
        # Never print arbitrary subprocess output, recipes, environment values, or tracebacks.
        print("CHECKPOINT_FAILED:", type(exc).__name__, flush=True)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
