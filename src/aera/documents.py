"""Document attachments: receipts, statements, loan terms, titles and the like.

Documents are supporting evidence stored inside the .aera file. They never
change the ledger: attaching, detaching or reading a document posts nothing and
alters no balance. Stored files are immutable and deduplicated by SHA-256, so
attaching the same bytes twice keeps one file with two links. Each link has
its own kind and file name, so the same file can be a receipt on one link and
something else on another; the stored file's first name and kind are kept only
for the audit trail. Detaching only
soft-removes the link; the file and its link history stay in the company file.

``missing_documents`` only makes suggestions. It never blocks posting.
"""
from dataclasses import dataclass
from fractions import Fraction
import io
import re
from types import MappingProxyType
import zipfile

from .ledger import money, parse_money

DOCUMENT_KINDS = MappingProxyType({
    "receipt": "Receipt",
    "invoice": "Invoice",
    "bill": "Bill",
    "bank_statement": "Bank statement",
    "loan_terms": "Loan terms",
    "loan_statement": "Loan statement",
    "vehicle_purchase": "Vehicle purchase",
    "vehicle_title": "Vehicle title",
    "home_purchase": "Home purchase",
    "home_sale": "Home sale",
    "closing_statement": "Closing statement",
    "property_tax": "Property tax",
    "insurance": "Insurance",
    "contract": "Contract",
    "other": "Other document",
})

ENTITY_TYPES = MappingProxyType({
    "transaction": "Transaction",
    "account": "Account",
    "asset": "Asset",
    "loan": "Loan",
    "reconciliation": "Reconciliation",
    "inventory_item": "Inventory item",
    "company": "Company",
})

MEDIA_TYPES = MappingProxyType({
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".heic": "image/heic",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
})
SUPPORTED_MEDIA = frozenset(MEDIA_TYPES.values())

# Kinds that show what a transaction paid for. A bank or loan statement shows
# that money moved, not what it bought, so it does not count as a receipt.
RECEIPT_KINDS = frozenset({"receipt", "invoice", "bill", "vehicle_purchase", "home_purchase",
                           "home_sale", "closing_statement", "property_tax", "insurance", "contract"})
PURCHASE_KINDS = frozenset({"receipt", "invoice", "bill", "vehicle_purchase", "vehicle_title",
                            "home_purchase", "closing_statement", "contract"})
FIXED_ASSET_ROLES = frozenset({"land", "building", "vehicle", "equipment"})
LOAN_TYPES = frozenset({"LIABILITY", "CREDIT", "PAYABLE"})
LOAN_NAME = re.compile(r"\b(loans?|mortgages?|notes?)\b", re.IGNORECASE)
DEFAULT_RECEIPT_THRESHOLD = Fraction(75)

_HEIC_BRANDS = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"})
_BINARY_SIGNATURES = (b"%PDF-", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"PK\x03\x04",
                      b"II*\x00", b"MM\x00*", b"RIFF")


@dataclass(frozen=True)
class Document:
    attachment_id: str
    link_id: str
    filename: str
    kind: str
    sha256: str
    size: int
    media_type: str
    entity_type: str
    entity_id: str
    note: str = ""

    @property
    def kind_label(self):
        return DOCUMENT_KINDS.get(self.kind, self.kind)

    def as_dict(self):
        return {"attachment_id": self.attachment_id, "link_id": self.link_id, "filename": self.filename,
                "kind": self.kind, "kind_label": self.kind_label, "sha256": self.sha256, "size": self.size,
                "media_type": self.media_type,
                "linked_to": {"entity_type": self.entity_type, "entity_id": self.entity_id},
                "note": self.note}


def _document(row):
    return Document(row["attachment_id"], row["link_id"], row["filename"], row["kind"], row["sha256"],
                    row["size"], row["media_type"], row["entity_type"], row["entity_id"], row["note"])


def _check_kind(kind):
    if kind not in DOCUMENT_KINDS:
        raise ValueError("Unknown document kind. Use one of: " + ", ".join(DOCUMENT_KINDS) + ".")


def _check_entity_type(entity_type):
    if entity_type not in ENTITY_TYPES:
        raise ValueError("Documents attach to: " + ", ".join(ENTITY_TYPES) + ".")


def base_name(filename):
    """Keep only the final path part of a name, from either path style."""
    if not isinstance(filename, str):
        raise ValueError("File name must be text.")
    name = re.split(r"[\\/]", filename)[-1].strip()
    if name in ("", ".", ".."):
        raise ValueError("File name is empty once any folder path is removed.")
    return name


def _suffix(name):
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def _zip_contains(content, member):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            return member in archive.namelist()
    except (zipfile.BadZipFile, ValueError, OSError):
        return False


def _matches(content, media_type):
    """Does the content start the way a file of this media type must?"""
    if media_type == "application/pdf":
        return content.startswith(b"%PDF-")
    if media_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")
    if media_type == "image/gif":
        return content[:6] in (b"GIF87a", b"GIF89a")
    if media_type == "image/webp":
        return content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    if media_type == "image/tiff":
        return content[:4] in (b"II*\x00", b"MM\x00*")
    if media_type == "image/heic":
        return content[4:8] == b"ftyp" and content[8:12] in _HEIC_BRANDS
    if media_type.endswith("spreadsheetml.sheet"):
        return content.startswith(b"PK\x03\x04") and _zip_contains(content, "xl/workbook.xml")
    if media_type.endswith("wordprocessingml.document"):
        return content.startswith(b"PK\x03\x04") and _zip_contains(content, "word/document.xml")
    if media_type in ("text/plain", "text/csv"):
        if b"\x00" in content or content.startswith(_BINARY_SIGNATURES):
            return False
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
        return True
    return False


class DocumentLibrary:
    """Attach, list, read and detach supporting documents in a company file."""

    def __init__(self, store):
        self.store = store

    def attach(self, content, *, filename, kind, entity_type, entity_id, actor, note="",
               media_type=None):
        """Store a document (or reuse identical stored bytes) and link it.

        The media type is taken from the file name when not given and must
        agree with the file's opening bytes. Only the base file name is kept.
        Identical bytes are stored once, but the kind and file name given
        here belong to the new link, so they are what this document reports.
        """
        _check_kind(kind)
        _check_entity_type(entity_type)
        if not isinstance(content, bytes):
            raise ValueError("Document content must be bytes.")
        if not content:
            raise ValueError("The document is empty.")
        name = base_name(filename)
        guessed = MEDIA_TYPES.get(_suffix(name))
        if media_type is None:
            if guessed is None:
                raise ValueError("Unsupported file type. Use PDF, PNG, JPEG, HEIC, GIF, WebP, TIFF, "
                                 "text, CSV, XLSX or DOCX.")
            media_type = guessed
        elif media_type not in SUPPORTED_MEDIA:
            raise ValueError("Unsupported media type.")
        elif guessed is not None and guessed != media_type:
            raise ValueError("The file name's extension does not match the media type given.")
        if not _matches(content, media_type):
            raise ValueError(f"The file's contents do not look like {media_type}; it was not stored.")
        attachment_id, _ = self.store.add_attachment(content, filename=name, media_type=media_type,
                                                     kind=kind, actor=actor)
        link_id = self.store.link_attachment(attachment_id, entity_type, entity_id, kind=kind,
                                             filename=name, actor=actor, note=note)
        rows = self.store.attachment_links(attachment_id=attachment_id, entity_type=entity_type,
                                           entity_id=entity_id)
        return _document(next(row for row in rows if row["link_id"] == link_id))

    def documents_for(self, entity_type, entity_id):
        _check_entity_type(entity_type)
        return [_document(r) for r in self.store.attachment_links(entity_type=entity_type,
                                                                  entity_id=entity_id)]

    def documents_of_kind(self, kind):
        """Every active link to a stored document of this kind."""
        _check_kind(kind)
        return [_document(r) for r in self.store.attachment_links() if r["kind"] == kind]

    def read(self, attachment_id):
        found = self.store.get_attachment(attachment_id)
        if found is None:
            raise ValueError("Document was not found.")
        return found["content"]

    def detach(self, link_id, actor):
        """Soft-remove a link. The stored file and the link's history are kept."""
        self.store.unlink_attachment(link_id, actor=actor)

    def missing_documents(self, ledger, *, receipt_threshold=DEFAULT_RECEIPT_THRESHOLD,
                          start=None, end=None, assets=None):
        """Suggest documents worth adding. Suggestions only; nothing is blocked.

        - Transactions in the range whose spending (debits to expense, fixed
          asset or inventory accounts) is at or above ``receipt_threshold``
          with no receipt-like document linked to the transaction.
        - Fixed asset accounts with activity and no purchase document linked to
          the account, to any register asset whose ``account_id`` is that
          account, or to any transaction that bought into it. ``assets`` is an
          optional iterable of register assets (``assets.Asset`` or anything
          with ``asset_id`` and ``account_id``); documents attached to an asset
          are linked under its register id.
        - Loan accounts with activity and no loan_terms document linked to the
          account or loan. A loan account is one with the loan role, or a
          liability whose name contains loan, mortgage or note.
        """
        threshold = parse_money(receipt_threshold)
        if threshold < 0:
            raise ValueError("Receipt threshold cannot be negative.")
        kinds = {}
        for row in self.store.attachment_links():
            kinds.setdefault((row["entity_type"], row["entity_id"]), set()).add(row["kind"])

        def has(kind_set, *entities):
            return any(kinds.get(entity, set()) & kind_set for entity in entities)

        register = {}
        for asset in assets or ():
            register.setdefault(asset.account_id, []).append(("asset", asset.asset_id))
        accounts = ledger.accounts
        fixed = {a.account_id for a in accounts.values() if a.roles & FIXED_ASSET_ROLES}
        spend_ids = fixed | ledger.role_ids("inventory") | {
            a.account_id for a in accounts.values() if a.account_type == "EXPENSE"}
        found = []
        for transaction in ledger.transactions:
            if (start is not None and transaction.posted_on < start) or \
                    (end is not None and transaction.posted_on > end):
                continue
            spent = sum((s.value for s in transaction.splits
                         if s.account_id in spend_ids and s.value > 0), Fraction(0))
            if spent and spent >= threshold and \
                    not has(RECEIPT_KINDS, ("transaction", transaction.transaction_id)):
                found.append({"code": "receipt_missing",
                              "entity": {"entity_type": "transaction",
                                         "entity_id": transaction.transaction_id},
                              "message": f"{transaction.posted_on.isoformat()} "
                                         f"{transaction.description or 'Transaction'}: {money(spent)} "
                                         f"with no receipt or invoice attached.",
                              "amount": money(spent)})
        for account in sorted(accounts.values(), key=lambda a: (a.code, a.name)):
            pairs = ledger.splits(account.account_id)
            if not pairs:
                continue
            label = ledger.path(account.account_id) or account.name
            if account.account_id in fixed:
                buys = [("transaction", t.transaction_id) for t, s in pairs if s.value > 0]
                if not has(PURCHASE_KINDS, ("account", account.account_id),
                           *register.get(account.account_id, ()), *buys):
                    found.append({"code": "asset_purchase_document_missing",
                                  "entity": {"entity_type": "account", "entity_id": account.account_id},
                                  "message": f"{label} has no purchase document (receipt, invoice, "
                                             f"bill of sale or closing statement) attached."})
            is_loan = "loan" in account.roles or (account.account_type in LOAN_TYPES
                                                  and LOAN_NAME.search(account.name))
            if is_loan and not account.placeholder and \
                    not has({"loan_terms"}, ("account", account.account_id), ("loan", account.account_id)):
                found.append({"code": "loan_terms_missing",
                              "entity": {"entity_type": "account", "entity_id": account.account_id},
                              "message": f"{label} has no loan terms document attached."})
        return found
