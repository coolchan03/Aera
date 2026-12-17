"""Permission-scoped MCP tools for reports and human-reviewed journal proposals."""
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from datetime import date
import functools

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .company import command_from_dict
from .permissions import UserPermissions
from .native_reports import build_native_report
from .reports import ReportEngine, ReportSnapshot
from .validation import validate_posting


_REPORTS = {
    "trial_balance": "trial_balance",
    "income_summary": "income_summary",
    "cash_flow_summary": "cash_flow_summary",
    "balance_sheet": "balance_sheet",
    "general_ledger": "general_ledger",
    "annual_columns": "annual_columns",
    "monthly_columns": "monthly_columns",
    "quarterly_columns": "quarterly_columns",
}


class _ToolInputError(ValueError):
    """A tool argument the agent sent that Aera refuses."""


def _is_aera_validation_error(error):
    kind = type(error)
    return isinstance(error, ValueError) and (kind.__module__ == "aera" or kind.__module__.startswith("aera."))


def _reported_errors(function):
    """Show the agent Aera's own validation messages.

    The MCP server hides the text of unexpected exceptions. Validation errors
    defined by Aera are expected and written for the user, so they are raised
    as tool errors the agent can read and act on. Any other exception, such as
    a library's ValueError that may carry a path or internal state, is left
    for the server to hide.
    """
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ValueError as error:
            if not _is_aera_validation_error(error):
                raise
            raise ToolError(str(error)) from error
    return wrapper


def _jsonable(value):
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, date):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError("MCP results must contain JSON-compatible report values.")


def _parse_date(value, label):
    if not isinstance(value, str):
        raise _ToolInputError(f"{label} must use YYYY-MM-DD.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise _ToolInputError(f"{label} must use YYYY-MM-DD.") from error
    if parsed.isoformat() != value:
        raise _ToolInputError(f"{label} must use YYYY-MM-DD.")
    return parsed


def create_aera_mcp_server(*, company_service, company_path, permissions,
                           report_provider=None, ar_ap_book=None, schedule_books=(),
                           tax_overlay_book=None,
                           encryption_password=None):
    """Build a local MCP server bound to one authorized company/user context.

    The server exposes scoped reads and validates proposed journals. It has no
    tool for publishing, filing, paying, or otherwise mutating financial state.
    The report provider must return a fresh ReportSnapshot from the given native
    company view and requested period.
    """
    if not callable(getattr(company_service, "inspect", None)):
        raise _ToolInputError("A company service is required.")
    if not isinstance(company_path, (str, bytes)) and not hasattr(company_path, "__fspath__"):
        raise _ToolInputError("A company file path is required.")
    if not isinstance(permissions, UserPermissions):
        raise _ToolInputError("An explicit bound user permission record is required.")
    if report_provider is None:
        def report_provider(snapshot, native, kind, start, end, basis):
            return build_native_report(snapshot, native, kind, start, end, basis,
                                       ar_ap_book=ar_ap_book, schedule_books=schedule_books,
                                       tax_overlay_book=tax_overlay_book)
    if not callable(report_provider):
        raise _ToolInputError("A source-backed report provider is required.")

    server = MCPServer(
        "Aera",
        instructions=("Read company data only within the configured user and company scope. "
                      "Journal proposals are validation-only; a human must review and post them in Aera."),
    )

    def load_company():
        snapshot, native = company_service.inspect(
            company_path, encryption_password=encryption_password, permissions=permissions)
        permissions.authorize("view", company_id=snapshot.metadata["company_id"])
        return snapshot, native

    @server.tool()
    @_reported_errors
    def get_company_overview() -> dict:
        """Read the configured company's identity, currency, and account types."""
        snapshot, native = load_company()
        metadata = snapshot.metadata
        return {
            "company_id": metadata["company_id"],
            "name": metadata.get("name", ""),
            "template": metadata.get("template", ""),
            "currency": metadata.get("currency", ""),
            "fiscal_year_start_month": metadata.get("fiscal_year_start_month"),
            "generation": snapshot.generation,
            "book_hash": snapshot.payload_hash,
            "accounts": [{"account_id": account.account_id,
                          "account_type": account.account_type,
                          "placeholder": account.placeholder,
                          "inactive": account.inactive}
                         for account in native.book.accounts],
        }

    @server.tool()
    @_reported_errors
    def get_financial_report(report_type: str, period_start: str, period_end: str,
                             basis: str) -> dict:
        """Read a fresh source-backed Aera report for an explicit period and basis."""
        if report_type not in _REPORTS:
            raise _ToolInputError("Unsupported report type.")
        start = _parse_date(period_start, "Period start")
        end = _parse_date(period_end, "Period end")
        if start > end:
            raise _ToolInputError("Report period is invalid.")
        if basis not in {"cash", "accrual", "tax"}:
            raise _ToolInputError("Unsupported reporting basis.")
        snapshot, native = load_company()
        report = report_provider(snapshot, native, report_type, start, end, basis)
        if not isinstance(report, ReportSnapshot):
            raise _ToolInputError("Report provider must return a source-backed report snapshot.")
        ReportEngine.validate_freshness(report, generation=snapshot.generation,
                                        book_hash=snapshot.payload_hash)
        if (report.basis != basis or report.period_start != start or report.period_end != end):
            raise _ToolInputError("Report snapshot must match the requested basis and period.")
        return {
            "report_type": report_type,
            "basis": report.basis,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "generation": report.generation,
            "book_hash": report.book_hash,
            "data": _jsonable(getattr(report, _REPORTS[report_type])),
            "source_ids": sorted({row["source_id"] for row in report.general_ledger}),
        }

    @server.tool()
    @_reported_errors
    def validate_journal_proposal(command: dict, reason: str) -> dict:
        """Validate a journal proposal without saving or posting it."""
        if not isinstance(reason, str) or not reason.strip():
            raise _ToolInputError("A proposal reason is required.")
        snapshot, native = load_company()
        company_id = snapshot.metadata["company_id"]
        permissions.authorize("prepare_proposals", company_id=company_id)
        parsed = command_from_dict(command)
        if parsed.company_id != company_id:
            raise _ToolInputError("Journal proposal company does not match the configured company.")
        validated = validate_posting(parsed, native.book, snapshot.closed_through)
        return {
            "status": "requires_human_approval",
            "reason": reason.strip(),
            "company_id": company_id,
            "source_generation": snapshot.generation,
            "source_book_hash": snapshot.payload_hash,
            "validated_journal": _jsonable(validated.as_dict()),
        }

    return server
