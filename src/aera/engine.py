"""Process-isolated adapter to the pinned native GnuCash engine."""
from dataclasses import asdict, dataclass, field
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import shutil

from .models import AccountView, BookView, ValidatedPosting

SUPPORTED_VERSION = "5.17"
SUPPORTED_REVISION = "0e302675fff4bf6dccf62ba876c7d306b7152d0e"

class NativeRuntimeUnavailable(RuntimeError):
    """The supported interpreter/bindings are unavailable; no fallback ledger."""

class NativeEngineError(RuntimeError):
    """The native operation failed or did not satisfy its read-back invariants."""

@dataclass(frozen=True)
class NativeResult:
    native_payload: bytes
    book: BookView
    transaction_id: str | None = None
    details: dict = field(default_factory=dict)
    account_id: str | None = None  # set by account create and update only

@dataclass(frozen=True)
class _SnapshotNumber:
    numerator: int
    denominator: int

def _snapshot_value(value):
    """Compare exact native numeric values independently of fraction reduction."""
    if isinstance(value, dict):
        if set(value) == {"num", "denom"}:
            num, denom = value["num"], value["denom"]
            if type(num) is not int or type(denom) is not int or denom <= 0:
                raise NativeEngineError("Invalid exact numeric in native read-back.")
            exact = Fraction(num, denom)
            return _SnapshotNumber(exact.numerator, exact.denominator)
        return {key: _snapshot_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return tuple(_snapshot_value(item) for item in value)
    if value is None or type(value) in (str, int, bool):
        return (type(value).__name__, value)
    raise NativeEngineError("Unsupported value in native read-back.")

def _expect_account(result, account_id, expected):
    matches = [a for a in result.details.get("accounts", ()) if a["id"] == account_id]
    if len(matches) != 1:
        raise NativeEngineError("Native read-back does not contain the changed account.")
    actual = matches[0]
    for key, value in expected.items():
        if actual.get(key) != value:
            raise NativeEngineError("Native read-back differs from the requested account change.")

def bundled_engine(executable=None):
    """Return the engine directory that ships next to the frozen app, or None.

    A frozen build puts the engine at <exe folder>/engine with bin/python.exe.
    A source checkout has no bundled engine unless a path is given.
    """
    if executable is None:
        if not getattr(sys, "frozen", False):
            return None
        executable = sys.executable
    candidate = Path(executable).resolve().parent / "engine"
    if not (candidate / "bin" / "python.exe").is_file():
        return None
    return candidate


def _worker_script():
    """The worker source: packaged data when frozen, the sibling module otherwise."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return (Path(sys._MEIPASS) / "aera-worker" / "aera" / "_gnucash_worker.py").resolve()
    return Path(__file__).with_name("_gnucash_worker.py").resolve()

STALE_STAGE_SECONDS = 24 * 3600  # far longer than any native operation may run


def remove_stale_stages(stage_root):
    """Delete plain-text staging folders that a crash left behind."""
    cutoff = time.time() - STALE_STAGE_SECONDS
    for stage in Path(stage_root).glob("aera-native-*"):
        try:
            if stage.is_dir() and not stage.is_symlink() and stage.stat().st_mtime < cutoff:
                shutil.rmtree(stage, ignore_errors=True)
        except OSError:
            continue


class GnuCashEngine:
    def __init__(self, python_executable: Path, stage_root: Path, *,
                 module_paths=None, dll_paths=None, build_dir=None, timeout=90):
        self.python_executable = Path(python_executable).absolute()
        self.stage_root = Path(stage_root).absolute()
        if module_paths is None:
            module_paths = [p for p in os.environ.get("AERA_GNUCASH_MODULE_PATH", "").split(os.pathsep) if p]
        if dll_paths is None:
            dll_paths = [p for p in os.environ.get("AERA_GNUCASH_DLL_PATH", "").split(os.pathsep) if p]
        self.module_paths = tuple(str(Path(p).absolute()) for p in module_paths)
        self.dll_paths = tuple(str(Path(p).absolute()) for p in dll_paths)
        # An uninstalled GnuCash build (for example a source-tree build or the bundled
        # engine) needs GNC_UNINSTALLED and GNC_BUILDDIR to find its backends. They are
        # passed only when this is set explicitly through the argument or the environment.
        if build_dir is None:
            build_dir = os.environ.get("AERA_GNUCASH_BUILD_DIR", "")
        self.build_dir = str(Path(build_dir).absolute()) if build_dir else None
        if type(timeout) not in (int, float) or timeout <= 0:
            raise ValueError("Native worker timeout must be positive.")
        self.timeout = timeout

    def create(self, profile, template):
        metadata = asdict(profile)
        candidate = self._run("create", metadata, None,
                              template=[asdict(account) for account in template])
        return self._verify_saved(candidate, metadata)

    def inspect(self, payload, metadata):
        return self._run("inspect", metadata, payload)

    def create_account(self, payload, metadata, spec):
        """spec comes from aera.account_changes.create_spec. Read-back must show exactly the requested fields."""
        candidate = self._run("create_account", metadata, payload, account=spec)
        result = self._verify_saved(candidate, metadata)
        if result.account_id is None:
            raise NativeEngineError("Native account create returned no account identity.")
        _expect_account(result, result.account_id, {
            "name": spec["name"], "code": spec["code"], "description": spec["description"],
            "type": spec["account_type"], "parent_id": spec["parent_id"],
            "placeholder": spec["placeholder"]})
        return result

    def update_account(self, payload, metadata, account_id, changes):
        """changes comes from aera.account_changes.update_changes. Read-back must show the changed fields."""
        candidate = self._run("update_account", metadata, payload, account_id=account_id, changes=changes)
        result = self._verify_saved(candidate, metadata)
        expected = {("type" if key == "account_type" else key): value for key, value in changes.items()}
        _expect_account(result, account_id, expected)
        return result

    def delete_account(self, payload, metadata, account_id):
        """Delete one account that has no children and no splits. The worker refuses anything else."""
        candidate = self._run("delete_account", metadata, payload, account_id=account_id)
        result = self._verify_saved(candidate, metadata)
        if any(a["id"] == account_id for a in result.details.get("accounts", ())):
            raise NativeEngineError("Native read-back still contains the deleted account.")
        return result

    def merge_accounts(self, payload, metadata, source_id, target_id):
        """Move every split of source to target, then delete source. Dates, amounts, memos and reconcile flags
        stay as they are; the worker checks each one."""
        candidate = self._run("merge_accounts", metadata, payload, source_id=source_id, target_id=target_id)
        result = self._verify_saved(candidate, metadata)
        if any(a["id"] == source_id for a in result.details.get("accounts", ())):
            raise NativeEngineError("Native read-back still contains the merged account.")
        return result

    def import_accounts(self, payload, metadata, specs):
        """Create all accounts of a chart import in one native operation. specs come from
        aera.account_changes.validate_import_specs. Read-back must show every new account."""
        before = self.inspect(payload, metadata)
        old = {a["id"] for a in before.details.get("accounts", ())}
        candidate = self._run("import_accounts", metadata, payload, accounts=specs)
        result = self._verify_saved(candidate, metadata)
        new = {a["id"]: a for a in result.details.get("accounts", ()) if a["id"] not in old}
        if len(new) != len(specs) or len(result.details.get("accounts", ())) != len(old) + len(specs):
            raise NativeEngineError("Native read-back does not contain the imported accounts.")
        return result

    def reconcile(self, payload, metadata, *, account_id, split_ids, statement_date, beginning, ending):
        """Set the native reconcile flag ('y') and reconciled date on the named splits of one account.
        The worker refuses a statement that does not tie. Read-back must show every named split reconciled."""
        request = {"split_ids": list(split_ids), "statement_date": statement_date,
                   "beginning": beginning, "ending": ending}
        candidate = self._run("reconcile", metadata, payload, account_id=account_id, reconcile=request)
        result = self._verify_saved(candidate, metadata)
        wanted = set(split_ids)
        found = {}
        for transaction in result.details.get("transactions", ()):
            for split in transaction["splits"]:
                if split["id"] in wanted:
                    found[split["id"]] = split
        if set(found) != wanted or any(s["reconcile"] != "y" or not s["reconciled_at"].startswith(statement_date)
                                       for s in found.values()):
            raise NativeEngineError("Native read-back does not show the requested reconciliation.")
        return result

    def unreconcile(self, payload, metadata, *, account_id, split_ids):
        """Clear the native reconcile flag on the named splits of one account. Read-back must show it."""
        candidate = self._run("unreconcile", metadata, payload, account_id=account_id,
                              reconcile={"split_ids": list(split_ids)})
        result = self._verify_saved(candidate, metadata)
        wanted = set(split_ids)
        found = {split["id"]: split for transaction in result.details.get("transactions", ())
                 for split in transaction["splits"] if split["id"] in wanted}
        if set(found) != wanted or any(s["reconcile"] != "n" for s in found.values()):
            raise NativeEngineError("Native read-back does not show the reconciliation undone.")
        return result

    def post(self, payload, metadata, posting):
        if not isinstance(posting, ValidatedPosting):
            raise TypeError("Native posting requires a validated command.")
        candidate = self._run("post", metadata, payload, posting=posting.as_dict())
        return self._verify_saved(candidate, metadata)

    def edit_transaction(self, payload, metadata, transaction_id, posting, *, override_reconciled):
        """Replace the description, date and splits of one posted transaction (identity kept).
        posting is a ValidatedPosting. The worker refuses a reconciled transaction unless override_reconciled."""
        if not isinstance(posting, ValidatedPosting):
            raise TypeError("Native edit requires a validated command.")
        if type(override_reconciled) is not bool:
            raise TypeError("Override flag must be a boolean.")
        candidate = self._run("edit_transaction", metadata, payload, transaction_id=transaction_id,
                              posting=posting.as_dict(), override_reconciled=override_reconciled)
        result = self._verify_saved(candidate, metadata)
        if result.transaction_id != transaction_id:
            raise NativeEngineError("Native edit returned a different transaction identity.")
        return result

    def delete_transaction(self, payload, metadata, transaction_id, *, override_reconciled):
        """Delete one posted transaction. The worker refuses a reconciled transaction unless override_reconciled."""
        if type(override_reconciled) is not bool:
            raise TypeError("Override flag must be a boolean.")
        candidate = self._run("delete_transaction", metadata, payload, transaction_id=transaction_id,
                              override_reconciled=override_reconciled)
        result = self._verify_saved(candidate, metadata)
        if any(t["id"] == transaction_id for t in result.details.get("transactions", ())):
            raise NativeEngineError("Native delete left the transaction in the book.")
        return result

    def _verify_saved(self, candidate, metadata):
        # _run starts a fresh subprocess for every invocation. Inspection opens
        # the exact serialized candidate in a second isolated native worker.
        reopened = self.inspect(candidate.native_payload, metadata)
        before = {"book": asdict(candidate.book), "details": candidate.details}
        after = {"book": asdict(reopened.book), "details": reopened.details}
        if (reopened.native_payload != candidate.native_payload
                or _snapshot_value(before) != _snapshot_value(after)):
            raise NativeEngineError("Saved native data changed on reopen; publication is refused.")
        return NativeResult(candidate.native_payload, reopened.book,
                            candidate.transaction_id, reopened.details, candidate.account_id)

    def _environment(self, stage):
        # The worker is a native runtime, not a child of the tunnel/service
        # environment. Only Windows loader essentials may be inherited.
        env = {}
        for name in ("SYSTEMROOT", "WINDIR"):
            value = os.environ.get(name)
            if value:
                env[name] = value
        for name in ("TEMP", "TMP", "TMPDIR", "GNC_DATA_HOME", "GNC_CONFIG_HOME",
                     "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                     "APPDATA", "LOCALAPPDATA", "USERPROFILE"):
            folder = stage / name.lower()
            folder.mkdir()
            env[name] = str(folder)
        if self.build_dir:
            env["GNC_UNINSTALLED"] = "1"
            env["GNC_BUILDDIR"] = self.build_dir
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["GSETTINGS_BACKEND"] = "memory"
        env["GUILE_AUTO_COMPILE"] = "0"
        if self.module_paths:
            env["PYTHONPATH"] = os.pathsep.join(self.module_paths)
        native_path = [str(self.python_executable.parent), *self.dll_paths]
        windows_root = env.get("SYSTEMROOT") or env.get("WINDIR")
        if windows_root:
            native_path.extend((str(Path(windows_root) / "System32"), windows_root))
        env["PATH"] = os.pathsep.join(dict.fromkeys(native_path))
        return env

    def _run(self, operation, metadata, payload, **arguments):
        if not self.python_executable.is_file():
            raise NativeRuntimeUnavailable(
                "Supported GnuCash Python interpreter was not found. Configure AERA_GNUCASH_PYTHON.")
        if not isinstance(metadata, dict):
            raise ValueError("Native company metadata must be an object.")
        if operation != "create" and (not isinstance(payload, bytes) or not payload):
            raise ValueError("An existing native payload is required.")
        self.stage_root.mkdir(parents=True, exist_ok=True)
        remove_stale_stages(self.stage_root)
        worker = _worker_script()
        if not worker.is_file():
            raise NativeRuntimeUnavailable("The native worker script is missing from this build.")
        with tempfile.TemporaryDirectory(prefix="aera-native-", dir=self.stage_root) as folder:
            stage = Path(folder)
            book_path = stage / "book.gnucash"
            if payload is not None:
                book_path.write_bytes(payload)
            request = {"operation": operation, "metadata": metadata,
                       "book_path": str(book_path), "dll_paths": list(self.dll_paths),
                       "expected_version": SUPPORTED_VERSION,
                       "expected_revision": SUPPORTED_REVISION, **arguments}
            request_path, response_path = stage / "request.json", stage / "response.json"
            request_path.write_text(json.dumps(request, ensure_ascii=True, allow_nan=False),
                                    encoding="utf-8")
            try:
                completed = subprocess.run(
                    [str(self.python_executable), "-B", str(worker), str(request_path), str(response_path)],
                    cwd=stage, env=self._environment(stage),
                    capture_output=True, timeout=self.timeout, check=False,
                )
            except (FileNotFoundError, PermissionError, OSError) as error:
                raise NativeRuntimeUnavailable("Unable to start the configured GnuCash interpreter.") from error
            except subprocess.TimeoutExpired as error:
                raise NativeEngineError("Native worker timed out; the staged book was discarded.") from error
            if not response_path.is_file():
                raise NativeEngineError(
                    f"Native worker exited without a verified result (exit {completed.returncode}).")
            try:
                response = json.loads(response_path.read_text(encoding="utf-8"))
                if response.get("error") == "runtime_unavailable":
                    raise NativeRuntimeUnavailable(response.get("message", "Supported native runtime unavailable."))
                if completed.returncode != 0 or response.get("ok") is not True:
                    raise NativeEngineError(response.get("message", "Native operation failed; staged changes discarded."))
                raw_book = response["book"]
                accounts = tuple(AccountView(**a) for a in raw_book["accounts"])
                book = BookView(raw_book["company_id"], raw_book["currency"], raw_book["fraction"], accounts)
                if book.company_id != metadata["company_id"] or book.currency != metadata["currency"]:
                    raise NativeEngineError("Native response identity does not match the company.")
                result_payload = book_path.read_bytes() if operation != "inspect" else payload
                if not result_payload:
                    raise NativeEngineError("Native engine did not serialize a book.")
                return NativeResult(result_payload, book, response.get("transaction_id"),
                                    response["details"], response.get("account_id"))
            except (KeyError, TypeError, ValueError, OSError) as error:
                raise NativeEngineError("Native worker returned an invalid result.") from error
