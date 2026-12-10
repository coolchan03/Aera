"""Process-isolated adapter to the pinned native GnuCash engine."""
import ctypes
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import tempfile


class _FrozenDict(dict):
    """Read-only dict that still supports ordinary deepcopy for test/workflow copies."""
    def _readonly(self, *args, **kwargs):
        raise TypeError("Native result details are immutable.")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = _readonly

    def __deepcopy__(self, memo):
        return {deepcopy(key, memo): deepcopy(value, memo) for key, value in self.items()}

from .models import AccountView, BookView, ValidatedPosting

SUPPORTED_VERSION = "5.17"
SUPPORTED_REVISION = "0e302675fff4bf6dccf62ba876c7d306b7152d0e"

class NativeRuntimeUnavailable(RuntimeError):
    """The supported interpreter/bindings are unavailable; no fallback ledger."""

class NativeEngineError(RuntimeError):
    """The native operation failed or did not satisfy its read-back invariants."""

def _has_encrypted_attribute(path: Path):
    get_attributes = ctypes.windll.kernel32.GetFileAttributesW
    get_attributes.argtypes = (ctypes.c_wchar_p,)
    get_attributes.restype = ctypes.c_uint32
    attributes = get_attributes(str(path))
    return _encrypted_attribute_is_set(attributes)

def _encrypted_attribute_is_set(attributes):
    return (type(attributes) is int and attributes != 0xFFFFFFFF
            and bool(attributes & 0x4000))

def _protect_stage_file(path: Path):
    """Enable Windows EFS on a staging file and confirm it is encrypted."""
    if os.name != "nt":
        raise NativeRuntimeUnavailable("Encrypted native staging requires Windows EFS.")
    encrypt = ctypes.WinDLL("Advapi32.dll").EncryptFileW
    encrypt.argtypes = (ctypes.c_wchar_p,)
    encrypt.restype = ctypes.c_int
    if not encrypt(str(path)):
        raise NativeRuntimeUnavailable("Native staging location does not support Windows file encryption.")
    if not _has_encrypted_attribute(path):
        raise NativeRuntimeUnavailable("Native staging file encryption could not be verified.")

def _protect_stage_directory(path: Path):
    """Enable EFS inheritance and prove newly created stage files are encrypted."""
    if os.name != "nt":
        raise NativeRuntimeUnavailable("Encrypted native staging requires Windows EFS.")
    encrypt = ctypes.WinDLL("Advapi32.dll").EncryptFileW
    encrypt.argtypes = (ctypes.c_wchar_p,)
    encrypt.restype = ctypes.c_int
    if not encrypt(str(path)):
        raise NativeRuntimeUnavailable("Native staging location does not support Windows file encryption.")
    probe = path / ".aera-efs-check"
    try:
        with probe.open("xb") as stream:
            stream.write(b"AERA-EFS-CHECK")
        if not _has_encrypted_attribute(probe):
            raise NativeRuntimeUnavailable("Native staging directory does not encrypt new files.")
    finally:
        probe.unlink(missing_ok=True)

def _write_stage_file(path: Path, content: bytes):
    # Create exclusively, encrypt the empty file before any company or request
    # bytes are written, then verify the EFS flag on the populated file.
    with path.open("xb"):
        pass
    _protect_stage_file(path)
    path.write_bytes(content)
    if not _has_encrypted_attribute(path):
        path.unlink(missing_ok=True)
        raise NativeRuntimeUnavailable("Native staging file lost its encryption attribute.")

@dataclass(frozen=True)
class NativeResult:
    native_payload: bytes
    book: BookView
    transaction_id: str | None = None
    details: dict = field(default_factory=dict)

    def __post_init__(self):
        # Worker responses are parsed into ordinary mutable dictionaries. Keep
        # the frozen result boundary isolated from the parser/caller so a later
        # mutation cannot rewrite the state used by publication or audit code.
        object.__setattr__(self, "native_payload", bytes(self.native_payload))
        object.__setattr__(self, "details", _freeze_details(self.details))


def _freeze_details(value):
    if isinstance(value, dict):
        return _FrozenDict({key: _freeze_details(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_details(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze_details(item) for item in value)
    return value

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

class GnuCashEngine:
    def __init__(self, python_executable: Path, stage_root: Path, *,
                 module_paths=None, dll_paths=None, build_root=None, timeout=90):
        self.python_executable = Path(python_executable).absolute()
        self.stage_root = Path(stage_root).absolute()
        if module_paths is None:
            module_paths = [p for p in os.environ.get("AERA_GNUCASH_MODULE_PATH", "").split(os.pathsep) if p]
        if dll_paths is None:
            dll_paths = [p for p in os.environ.get("AERA_GNUCASH_DLL_PATH", "").split(os.pathsep) if p]
        self.module_paths = tuple(str(Path(p).absolute()) for p in module_paths)
        self.dll_paths = tuple(str(Path(p).absolute()) for p in dll_paths)
        configured_build = build_root or os.environ.get("AERA_GNUCASH_BUILD_ROOT")
        self.build_root = str(Path(configured_build).absolute()) if configured_build else None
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

    def post(self, payload, metadata, posting):
        if not isinstance(posting, ValidatedPosting):
            raise TypeError("Native posting requires a validated command.")
        candidate = self._run("post", metadata, payload, posting=posting.as_dict())
        return self._verify_saved(candidate, metadata)

    def _verify_saved(self, candidate, metadata):
        # _run starts a fresh subprocess for every invocation. Inspection opens
        # the exact serialized candidate in a second isolated native worker.
        reopened = self.inspect(candidate.native_payload, metadata)
        before = {"book": asdict(candidate.book), "details": deepcopy(dict(candidate.details))}
        after = {"book": asdict(reopened.book), "details": deepcopy(dict(reopened.details))}
        if (reopened.native_payload != candidate.native_payload
                or _snapshot_value(before) != _snapshot_value(after)):
            raise NativeEngineError("Saved native data changed on reopen; publication is refused.")
        return NativeResult(candidate.native_payload, reopened.book,
                            candidate.transaction_id, reopened.details)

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
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["GSETTINGS_BACKEND"] = "memory"
        env["GUILE_AUTO_COMPILE"] = "0"
        if self.build_root:
            env["GNC_UNINSTALLED"] = "1"
            env["GNC_BUILDDIR"] = self.build_root
            module_dir = Path(self.build_root) / "bin"
            if module_dir.is_dir():
                env["GNC_MODULE_PATH"] = str(module_dir)
            schema_dir = Path(self.build_root) / "share" / "glib-2.0" / "schemas"
            if schema_dir.is_dir():
                env["GSETTINGS_SCHEMA_DIR"] = str(schema_dir)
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
        if os.name != "nt":
            raise NativeRuntimeUnavailable("Encrypted native staging requires Windows EFS.")
        worker = Path(__file__).with_name("_gnucash_worker.py").resolve()
        with tempfile.TemporaryDirectory(prefix="aera-native-", dir=self.stage_root) as folder:
            stage = Path(folder)
            _protect_stage_directory(stage)
            book_path = stage / "book.gnucash"
            if payload is not None:
                _write_stage_file(book_path, payload)
            request = {"operation": operation, "metadata": metadata,
                       "book_path": str(book_path), "dll_paths": list(self.dll_paths),
                       "expected_version": SUPPORTED_VERSION,
                       "expected_revision": SUPPORTED_REVISION, **arguments}
            request_path, response_path = stage / "request.json", stage / "response.json"
            _write_stage_file(request_path, json.dumps(
                request, ensure_ascii=True, allow_nan=False).encode("utf-8"))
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
                                    response["details"])
            except (KeyError, TypeError, ValueError, OSError) as error:
                raise NativeEngineError("Native worker returned an invalid result.") from error
