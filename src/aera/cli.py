"""Small JSON command-line workflow for synthetic foundation companies."""
import argparse
from dataclasses import asdict
from datetime import date
import getpass
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from .company import CompanyService, command_from_dict, company_path, list_companies
from .engine import GnuCashEngine, NativeEngineError, NativeRuntimeUnavailable
from .storage import CompanyStore
from .templates import TEMPLATES
from .validation import ValidationError
from .imports import ImportInbox
from .backup_security import BackupRotator, backup_context, decrypt_backup
from .agent_tools import create_aera_mcp_server
from .permissions import Role, UserPermissions

def _reject_nonfinite(value):
    raise ValueError("Nonfinite JSON values are unsupported.")

def _json_file(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_constant=_reject_nonfinite)

def _print(value, stream=None):
    print(json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2), file=stream or sys.stdout)

def _write_new_private(path, content):
    target = Path(path).absolute()
    if target.exists():
        raise FileExistsError(target)
    if not target.parent.is_dir():
        raise FileNotFoundError(target.parent)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    descriptor = os.open(target, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        if descriptor is not None:
            os.close(descriptor)
    return target

def _engine(args):
    return GnuCashEngine(Path(args.gnucash_python), Path(args.stage_root),
                         module_paths=args.module_path, dll_paths=args.dll_path)

def parser():
    command = argparse.ArgumentParser(
        prog="aera", description="Aera foundation: plaintext synthetic companies; native GnuCash required for ledger work.")
    default_runtime = (Path(__file__).resolve().parents[2] / ".runtime" / "native-clean" /
                       "toolchains" / "msys64" / "ucrt64" / "bin" / "python.exe")
    command.add_argument("--gnucash-python", default=os.environ.get("AERA_GNUCASH_PYTHON", default_runtime))
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        profile = os.environ.get("USERPROFILE")
        local_app_data = str(Path(profile) / "AppData" / "Local") if profile else str(
            Path(__file__).resolve().parents[2] / ".runtime" / "local-app-data")
    default_stage = Path(local_app_data) / "Aera" / "native"
    command.add_argument("--stage-root", default=str(default_stage))
    command.add_argument("--module-path", action="append",
                         default=[p for p in os.environ.get("AERA_GNUCASH_MODULE_PATH", "").split(os.pathsep) if p])
    command.add_argument("--dll-path", action="append",
                         default=[p for p in os.environ.get("AERA_GNUCASH_DLL_PATH", "").split(os.pathsep) if p])
    actions = command.add_subparsers(dest="action", required=True)
    actions.add_parser("templates", help="Show empty starter account charts.")
    create = actions.add_parser("create", help="Create a new native-backed company without opening balances.")
    create.add_argument("path")
    create.add_argument("--name", required=True)
    create.add_argument("--template", choices=tuple(TEMPLATES), default="business")
    create.add_argument("--currency", default="USD")
    create.add_argument("--fiscal-start-month", type=int, default=1)
    create.add_argument("--encryption-password", help="Encrypt the company file with this password.")
    listing = actions.add_parser("list", help="List .aera company metadata in a directory.")
    listing.add_argument("directory")
    listing.add_argument("--encryption-password")
    backup_create = actions.add_parser("backup-create", help="Create an encrypted company backup.")
    backup_create.add_argument("path")
    backup_create.add_argument("backup_path")
    backup_create.add_argument("password")
    backup_restore = actions.add_parser("backup-restore", help="Restore an encrypted company backup without overwriting.")
    backup_restore.add_argument("path")
    backup_restore.add_argument("backup_path")
    backup_restore.add_argument("password")
    backup_restore.add_argument("--encryption-password")
    backup_rotate = actions.add_parser("backup-rotate", help="Rotate an encrypted backup key without exposing plaintext.")
    backup_rotate.add_argument("backup_path")
    backup_rotate.add_argument("rotated_path")
    backup_rotate.add_argument("old_password")
    backup_rotate.add_argument("new_password")
    backup_rotating = actions.add_parser("backup-save-rotating", help="Create a retained rotating encrypted company backup.")
    backup_rotating.add_argument("path")
    backup_rotating.add_argument("directory")
    backup_rotating.add_argument("password")
    backup_rotating.add_argument("keep", type=int)
    backup_verify = actions.add_parser("backup-verify", help="Authenticate every retained company backup.")
    backup_verify.add_argument("path")
    backup_verify.add_argument("directory")
    backup_verify.add_argument("password")
    backup_verify.add_argument("keep", type=int)
    backup_latest = actions.add_parser("backup-restore-latest", help="Restore the newest verified rotating backup.")
    backup_latest.add_argument("path")
    backup_latest.add_argument("directory")
    backup_latest.add_argument("password")
    backup_latest.add_argument("keep", type=int)
    backup_latest.add_argument("--encryption-password")
    encrypt_rotate = actions.add_parser("encrypt-rotate", help="Rotate an encrypted company-file password atomically.")
    encrypt_rotate.add_argument("path")
    encrypt_rotate.add_argument("old_password")
    encrypt_rotate.add_argument("new_password")
    info = actions.add_parser("info", help="Read a company manifest and optionally native accounts.")
    info.add_argument("path")
    info.add_argument("--native", action="store_true")
    info.add_argument("--encryption-password")
    mcp_serve = actions.add_parser("mcp-serve", help="Serve one company to local MCP clients with viewer access.")
    mcp_serve.add_argument("path")
    mcp_serve.add_argument("--password-env", default="AERA_ENCRYPTION_PASSWORD",
                           help="Environment variable containing the company password.")
    import_preview = actions.add_parser("import-preview", help="Parse an import source into review-only rows.")
    import_preview.add_argument("source")
    import_preview.add_argument("--format", choices=("auto", "csv", "clipboard", "xlsx", "qif", "ofx", "qfx", "qbo", "iif", "pdf"), required=True)
    rename = actions.add_parser("rename", help="Rename a company without changing its native payload.")
    rename.add_argument("path")
    rename.add_argument("name")
    rename.add_argument("--expected-generation", type=int, required=True)
    rename.add_argument("--actor", required=True)
    rename.add_argument("--encryption-password")
    taxora = actions.add_parser("taxora-export", help="Export the current company snapshot to Taxora draft v1 JSON.")
    taxora.add_argument("path")
    taxora.add_argument("--package-id", required=True)
    taxora.add_argument("--tax-year", type=int, required=True)
    taxora.add_argument("--period-start", required=True)
    taxora.add_argument("--period-end", required=True)
    taxora.add_argument("--generated-at", required=True)
    taxora.add_argument("--accounting-basis", choices=("cash", "accrual", "tax"), default="accrual")
    taxora.add_argument("--encryption-password")
    for action in ("validate", "post"):
        posting = actions.add_parser(action, help="Validate or approve one ordinary same-currency journal.")
        posting.add_argument("path")
        posting.add_argument("posting_json")
        posting.add_argument("--encryption-password")
        if action == "post":
            posting.add_argument("--expected-generation", type=int, required=True)
            posting.add_argument("--actor", required=True)
            posting.add_argument("--approve", action="store_true")
            posting.add_argument("--draft-id")
            posting.add_argument("--draft-revision", type=int)
    draft_save = actions.add_parser("draft-save", help="Autosave incomplete JSON without affecting the ledger.")
    draft_save.add_argument("path")
    draft_save.add_argument("draft_id")
    draft_save.add_argument("draft_json")
    draft_save.add_argument("--expected-revision", type=int, required=True)
    draft_save.add_argument("--encryption-password")
    draft_list = actions.add_parser("draft-list", help="Find saved drafts to resume after restarting.")
    draft_list.add_argument("path")
    draft_list.add_argument("--limit", type=int, default=100, help="Maximum drafts to return (1-1000; default 100).")
    draft_list.add_argument("--offset", type=int, default=0, help="Drafts to skip in the current ordering (default 0).")
    draft_list.add_argument("--encryption-password")
    draft_show = actions.add_parser("draft-show", help="Read an autosaved draft.")
    draft_show.add_argument("path")
    draft_show.add_argument("draft_id")
    draft_show.add_argument("--encryption-password")
    close = actions.add_parser("close-period", help="Close posting dates through an inclusive date.")
    close.add_argument("path")
    close.add_argument("closed_through")
    close.add_argument("--expected-generation", type=int, required=True)
    close.add_argument("--actor", required=True)
    close.add_argument("--approve", action="store_true")
    close.add_argument("--encryption-password")
    return command

def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action == "templates":
            result = {name: [asdict(a) for a in accounts] for name, accounts in TEMPLATES.items()}
        elif args.action == "list":
            result = list_companies(args.directory, encryption_password=args.encryption_password)
        elif args.action == "backup-create":
            source = CompanyStore(company_path(args.path))
            envelope = source.create_backup(args.password, record_audit=False)
            target = _write_new_private(args.backup_path, envelope)
            result = {"backup_path": str(target), "bytes": len(envelope)}
        elif args.action == "backup-restore":
            target = company_path(args.path)
            envelope = Path(args.backup_path).read_bytes()
            CompanyStore.restore_backup(target, envelope, args.password,
                                        encryption_password=args.encryption_password)
            snapshot = CompanyStore(target, args.encryption_password).read()
            result = {"path": str(target), "company_id": snapshot.metadata["company_id"],
                      "generation": snapshot.generation}
        elif args.action == "backup-rotate":
            envelope = Path(args.backup_path).read_bytes()
            rotated = CompanyStore.rotate_backup(envelope, args.old_password, args.new_password)
            target = _write_new_private(args.rotated_path, rotated)
            result = {"backup_path": str(target), "bytes": len(rotated)}
        elif args.action == "backup-save-rotating":
            source = CompanyStore(company_path(args.path))
            envelope = source.create_backup(args.password, record_audit=False)
            context = backup_context(envelope)
            payload = decrypt_backup(envelope, args.password, context)
            rotator = BackupRotator(args.directory, keep=args.keep)
            target = rotator.save(payload, args.password, context)
            result = {"backup_path": str(target), "retained": len(rotator.list())}
        elif args.action == "backup-verify":
            source = CompanyStore(company_path(args.path))
            snapshot = source.read()
            rotator = BackupRotator(args.directory, keep=args.keep)
            verified = rotator.verify(args.password, snapshot.metadata["company_id"].encode("ascii"))
            result = {"verified": [str(path) for path in verified], "count": len(verified)}
        elif args.action == "backup-restore-latest":
            rotator = BackupRotator(args.directory, keep=args.keep)
            candidates = rotator.list()
            if not candidates:
                raise ValueError("No retained backup is available for restore.")
            context = backup_context(candidates[0].read_bytes())
            verified = rotator.verify(args.password, context)
            target = company_path(args.path)
            CompanyStore.restore_backup(target, verified[0].read_bytes(), args.password,
                                        encryption_password=args.encryption_password)
            snapshot = CompanyStore(target, args.encryption_password).read()
            result = {"path": str(target), "company_id": snapshot.metadata["company_id"],
                      "generation": snapshot.generation}
        elif args.action == "encrypt-rotate":
            store = CompanyStore(company_path(args.path), args.old_password)
            store.rotate_encryption_key(args.new_password)
            snapshot = store.read()
            result = {"path": str(store.path), "company_id": snapshot.metadata["company_id"],
                      "generation": snapshot.generation}
        elif args.action == "create":
            store = CompanyService(_engine(args)).create(
                args.path, name=args.name, template=args.template, currency=args.currency,
                fiscal_year_start_month=args.fiscal_start_month,
                encryption_password=args.encryption_password)
            snapshot = store.read()
            result = {"path": str(store.path), "metadata": snapshot.metadata,
                      "generation": snapshot.generation, "payload_hash": snapshot.payload_hash}
        elif args.action == "info":
            snapshot = CompanyStore(company_path(args.path), args.encryption_password).read()
            result = {"metadata": snapshot.metadata, "generation": snapshot.generation,
                      "payload_hash": snapshot.payload_hash,
                      "closed_through": snapshot.closed_through.isoformat() if snapshot.closed_through else None}
            if args.native:
                result["native"] = _engine(args).inspect(snapshot.native_payload, snapshot.metadata).details
        elif args.action == "mcp-serve":
            if not isinstance(args.password_env, str) or not re.fullmatch(
                    r"[A-Za-z_][A-Za-z0-9_]*", args.password_env):
                raise ValueError("Password environment variable name is invalid.")
            password = os.environ.get(args.password_env)
            if password == "":
                raise ValueError("Password environment variable is set but empty.")
            path = company_path(args.path)
            snapshot = CompanyStore(path, password).read()
            permissions = UserPermissions(
                getpass.getuser(), Role.VIEWER, (snapshot.metadata["company_id"],))
            server = create_aera_mcp_server(
                company_service=CompanyService(_engine(args)), company_path=path,
                permissions=permissions, encryption_password=password)
            server.run("stdio")
            return 0
        elif args.action == "import-preview":
            content = Path(args.source).read_bytes()
            inbox = ImportInbox()
            detected_format = inbox.recognize_format(args.source, content) if args.format == "auto" else args.format
            method = getattr(inbox, f"import_{detected_format}")
            batch = method(args.source, content if detected_format in {"xlsx", "pdf"} else content.decode("utf-8-sig"))
            result = {"status": batch.status.value,
                      "source": {"name": batch.source.source_id,
                                 "type": batch.source.source_type,
                                 "detected_format": detected_format,
                                 "content_hash": batch.source.content_hash},
                      "rows": [{"row_number": row.row_number,
                                "values": dict(row.values), "row_hash": row.row_hash}
                               for row in batch.rows]}
        elif args.action == "taxora-export":
            result = CompanyService(_engine(args)).export_taxora(
                args.path, package_id=args.package_id, tax_year=args.tax_year,
                period=(date.fromisoformat(args.period_start), date.fromisoformat(args.period_end)),
                generated_at=args.generated_at, accounting_basis=args.accounting_basis,
                encryption_password=args.encryption_password)
        elif args.action == "rename":
            generation = CompanyService(_engine(args)).rename(
                args.path, args.name, actor=args.actor,
                expected_generation=args.expected_generation,
                encryption_password=args.encryption_password)
            result = {"generation": generation, "name": args.name.strip()}
        elif args.action in ("validate", "post"):
            posting = command_from_dict(_json_file(args.posting_json))
            service = CompanyService(_engine(args))
            if args.action == "validate":
                checked = service.validate(args.path, posting,
                                           encryption_password=args.encryption_password)
                result = {**checked.as_dict(), "request_hash": checked.request_hash}
            else:
                receipt = service.post(args.path, posting, expected_generation=args.expected_generation,
                                       actor=args.actor, approved=args.approve,
                                       draft_id=args.draft_id, draft_revision=args.draft_revision,
                                       encryption_password=args.encryption_password)
                result = asdict(receipt)
        elif args.action == "draft-save":
            revision = CompanyStore(company_path(args.path), args.encryption_password).save_draft(
                args.draft_id, _json_file(args.draft_json), args.expected_revision)
            result = {"draft_id": args.draft_id, "revision": revision}
        elif args.action == "draft-list":
            result = CompanyStore(company_path(args.path), args.encryption_password).list_drafts(limit=args.limit, offset=args.offset)
        elif args.action == "draft-show":
            result = CompanyStore(company_path(args.path), args.encryption_password).get_draft(args.draft_id)
            if result is None:
                raise ValueError("Draft was not found.")
        elif args.action == "close-period":
            if not args.approve:
                raise PermissionError("Closing a period requires explicit approval.")
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", args.closed_through):
                raise ValueError("Use a YYYY-MM-DD close date.")
            generation = CompanyStore(company_path(args.path), args.encryption_password).close_period(
                date.fromisoformat(args.closed_through), actor=args.actor,
                expected_generation=args.expected_generation)
            result = {"generation": generation, "closed_through": args.closed_through}
        else:
            raise ValueError("Unsupported command.")
        _print(result)
        return 0
    except ValidationError as error:
        _print({"error": "validation", "issues": [asdict(issue) for issue in error.issues]}, sys.stderr)
        return 2
    except NativeRuntimeUnavailable as error:
        _print({"error": "native_runtime_unavailable", "message": str(error)}, sys.stderr)
        return 3
    except NativeEngineError as error:
        _print({"error": "native_failure", "message": str(error)}, sys.stderr)
        return 4
    except (OSError, ValueError, PermissionError, sqlite3.Error) as error:
        _print({"error": type(error).__name__, "message": str(error)}, sys.stderr)
        return 2
