"""Email invoices, bills and statements through SMTP.

Settings (host, port, security, username, sender) live in the user config folder in email.json,
never in a company file. The SMTP password is never written to email.json: it is read from the
AERA_SMTP_PASSWORD environment variable first, else from the protected local secret store
(Windows DPAPI). Saving a password on other platforms is refused; use the environment variable.

The transport can be replaced for tests by passing transport= or by patching default_transport.
Error messages never include the password.
"""
import json
import mimetypes
import os
import re
from dataclasses import asdict, dataclass
from email.message import EmailMessage
from pathlib import Path

from aera import document_pdf, party_book, secret_store
from aera.storage import CompanyStore

SETTINGS_FILE = "email.json"
PASSWORD_NAME = "smtp-password"
PASSWORD_ENV = "AERA_SMTP_PASSWORD"
SECURITY = ("starttls", "ssl", "none")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailError(ValueError):
    """Refused with a reason. Nothing was sent or saved when this is raised."""


@dataclass(frozen=True)
class EmailSettings:
    host: str = ""
    port: int = 587
    security: str = "starttls"
    username: str = ""
    sender: str = ""


def validate_settings(settings):
    """Check one EmailSettings. Returns it unchanged when valid; raises EmailError otherwise."""
    if not isinstance(settings, EmailSettings):
        raise EmailError("Email settings are not valid.")
    host = settings.host.strip() if isinstance(settings.host, str) else ""
    if not host or len(host) > 255 or any(ch.isspace() for ch in host):
        raise EmailError("SMTP host is required and cannot contain spaces.")
    if type(settings.port) is not int or isinstance(settings.port, bool) or not 1 <= settings.port <= 65535:
        raise EmailError("SMTP port must be a whole number from 1 to 65535.")
    if settings.security not in SECURITY:
        raise EmailError("SMTP security must be starttls, ssl or none.")
    if not isinstance(settings.username, str) or len(settings.username) > 200:
        raise EmailError("SMTP username must be text.")
    sender = settings.sender.strip() if isinstance(settings.sender, str) else ""
    if not _EMAIL.match(sender):
        raise EmailError("Sender email address is missing or not valid.")
    return EmailSettings(host=host, port=settings.port, security=settings.security,
                         username=settings.username.strip(), sender=sender)


def load_email_settings(config_folder):
    """Saved email settings, or defaults when none were saved. A damaged file is refused."""
    path = Path(config_folder) / SETTINGS_FILE
    if not path.is_file():
        return EmailSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise EmailError("email settings file is not readable JSON.") from None
    if not isinstance(data, dict) or set(data) != set(asdict(EmailSettings())):
        raise EmailError("email settings file has missing or unknown fields.")
    try:
        return EmailSettings(**data)
    except TypeError:
        raise EmailError("email settings file has invalid values.") from None


def save_email_settings(config_folder, settings):
    """Validate and save email settings (never the password) in the user config folder."""
    clean = validate_settings(settings)
    folder = Path(config_folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / SETTINGS_FILE
    path.write_text(json.dumps(asdict(clean), sort_keys=True, indent=2), encoding="utf-8")
    return path


def password_from_environment(environ=None):
    source = os.environ if environ is None else environ
    value = source.get(PASSWORD_ENV, "")
    return value.strip() or None


def smtp_password(config_folder, environ=None):
    """The SMTP password from AERA_SMTP_PASSWORD, else the protected local store. None when absent."""
    from_env = password_from_environment(environ)
    if from_env is not None:
        return from_env
    try:
        saved = secret_store.load_secret(config_folder, PASSWORD_NAME)
    except secret_store.SecretStoreError as error:
        raise EmailError(f"The saved SMTP password cannot be read here ({error}). "
                         f"Use the {PASSWORD_ENV} environment variable.") from None
    return saved.strip() if saved and saved.strip() else None


def save_password(config_folder, value, *, protect=None):
    """Save the SMTP password in the protected local store (Windows DPAPI). Other platforms refuse."""
    if not isinstance(value, str) or not value.strip():
        raise EmailError("Enter an SMTP password first. Nothing was saved.")
    if protect is None and not secret_store.supported():
        raise EmailError(f"Protected password storage is available on Windows only. Use the "
                         f"{PASSWORD_ENV} environment variable on this computer. Nothing was saved.")
    try:
        return secret_store.save_secret(config_folder, PASSWORD_NAME, value, protect=protect)
    except secret_store.SecretStoreError as error:
        raise EmailError(str(error)) from None


def clear_password(config_folder):
    try:
        return secret_store.clear_secret(config_folder, PASSWORD_NAME)
    except secret_store.SecretStoreError as error:
        raise EmailError(str(error)) from None


def default_transport(settings, password, message):
    """Send one EmailMessage with smtplib. Patched out in tests."""
    import smtplib
    if settings.security == "ssl":
        client = smtplib.SMTP_SSL(settings.host, settings.port, timeout=30)
    else:
        client = smtplib.SMTP(settings.host, settings.port, timeout=30)
    try:
        client.ehlo()
        if settings.security == "starttls":
            client.starttls()
            client.ehlo()
        if settings.username:
            client.login(settings.username, password or "")
        client.send_message(message)
    finally:
        try:
            client.quit()
        except Exception:
            pass


def _clean_attachments(attachments):
    out = []
    for item in attachments or ():
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise EmailError("Each attachment needs a file name and bytes. Nothing was sent.")
        filename, data = item
        if not isinstance(filename, str) or not filename.strip() or "/" in filename or "\\" in filename:
            raise EmailError("Attachment file name is not valid. Nothing was sent.")
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise EmailError(f"Attachment {filename!r} has no bytes. Nothing was sent.")
        out.append((filename.strip(), bytes(data)))
    return out


def send_email(config_folder, settings, *, to, subject, body, attachments=(), transport=None, environ=None):
    """Send an email with optional attachments. Returns a short result dict; raises EmailError on refusal."""
    clean = validate_settings(settings)
    recipient = str(to or "").strip()
    if not _EMAIL.match(recipient):
        raise EmailError("The recipient email address is missing or not valid. Nothing was sent.")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 300:
        raise EmailError("The subject must be 1 to 300 characters. Nothing was sent.")
    if not isinstance(body, str):
        raise EmailError("The email body must be text. Nothing was sent.")
    parts = _clean_attachments(attachments)
    password = smtp_password(config_folder, environ)
    if clean.username and not password:
        raise EmailError(f"No SMTP password was found. Set {PASSWORD_ENV}, or save one in Settings on "
                         "Windows. Nothing was sent.")
    message = EmailMessage()
    message["From"] = clean.sender
    message["To"] = recipient
    message["Subject"] = subject.strip()
    message.set_content(body)
    for filename, data in parts:
        guessed, _encoding = mimetypes.guess_type(filename)
        if guessed and "/" in guessed:
            maintype, subtype = guessed.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    sender = transport or default_transport
    try:
        sender(clean, password, message)
    except Exception as error:
        detail = str(error) or type(error).__name__
        if password:
            detail = detail.replace(password, "***")
        raise EmailError(f"Email could not be sent: {detail}") from None
    return {"to": recipient, "subject": subject.strip(), "attachments": [name for name, _data in parts]}


# --- building and sending saved documents ------------------------------------

def _company_name(store):
    try:
        return CompanyStore(store.path).read().metadata.get("name", "") or ""
    except Exception:
        return ""


def build_invoice_email(company_name, document, party, payments=()):
    """(subject, body, attachments) for one invoice or bill with its PDF."""
    label = "Bill" if document.get("kind") == "AP" else "Invoice"
    number = document.get("number") or document.get("id", "")
    name = str(party.get("name", "") or "")
    subject = f"{label} {number} from {company_name or 'Aera'}"
    lines = [f"Hello {name}," if name else "Hello,",
             "",
             f"Please find {label.lower()} {number} attached.",
             f"Date: {document.get('posted_on', '')}",
             f"Total: {document.get('total', '')}"]
    if document.get("due_on"):
        lines.append(f"Due date: {document['due_on']}")
    if document.get("balance") not in (None, ""):
        lines.append(f"Balance due: {document['balance']}")
    lines += ["", f"{company_name}" if company_name else ""]
    body = "\n".join(lines).rstrip() + "\n"
    pdf = document_pdf.invoice_pdf(company_name, document, party, payments)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in number) or "document"
    return subject, body, [(f"{safe}.pdf", pdf)]


def build_statement_email(company_name, party, documents, as_of):
    """(subject, body, attachments) for one customer or vendor statement with its PDF."""
    name = str(party.get("name", "") or "")
    subject = f"Statement from {company_name or 'Aera'}"
    body = (f"Hello {name},\n\nPlease find your statement as of {as_of} attached.\n\n"
            f"{company_name}\n") if name else (f"Hello,\n\nPlease find the statement as of {as_of} attached.\n\n"
                                                 f"{company_name}\n")
    pdf = document_pdf.statement_pdf(company_name, party, documents, as_of)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name).strip("-") or "statement"
    return subject, body, [(f"statement-{safe}.pdf", pdf)]


def _party_email(party):
    email = str(party.get("email", "") or "").strip()
    if not email:
        raise EmailError("Add an email address on the customer or vendor record first. Nothing was sent.")
    return email


def email_document(config_folder, store, doc_id, *, transport=None, environ=None):
    """Email one saved invoice or bill to the party's saved address. Returns the send result."""
    if config_folder is None:
        raise EmailError("Email settings folder is not available. Nothing was sent.")
    history_docs = party_book.list_documents(store)
    document = next((d for d in history_docs if d["id"] == doc_id), None)
    if document is None:
        raise EmailError(f"No document {doc_id} was found. Nothing was sent.")
    party = next((p for p in party_book.list_parties(store) if p["id"] == document["party_id"]), None)
    if party is None:
        raise EmailError("The customer or vendor record was not found. Nothing was sent.")
    to = _party_email(party)
    history = party_book.party_history(store, party["id"])
    payments = [p for p in history["payments"] if p["doc_id"] == doc_id]
    company_name = _company_name(store)
    subject, body, attachments = build_invoice_email(company_name, document, party, payments)
    settings = load_email_settings(config_folder)
    return send_email(config_folder, settings, to=to, subject=subject, body=body, attachments=attachments,
                      transport=transport, environ=environ)


def email_statement(config_folder, store, party_id, *, as_of=None, transport=None, environ=None):
    """Email a statement for one customer or vendor to the party's saved address."""
    if config_folder is None:
        raise EmailError("Email settings folder is not available. Nothing was sent.")
    history = party_book.party_history(store, party_id)
    party = history["party"]
    to = _party_email(party)
    from datetime import date as _date
    day = as_of or _date.today().isoformat()
    company_name = _company_name(store)
    subject, body, attachments = build_statement_email(company_name, party, history["documents"], day)
    settings = load_email_settings(config_folder)
    return send_email(config_folder, settings, to=to, subject=subject, body=body, attachments=attachments,
                      transport=transport, environ=environ)
