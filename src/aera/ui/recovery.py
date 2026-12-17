"""Crash recovery for unsaved register and journal edits.

Unsaved drafts go to <company>.aera.autosave beside the company file, as JSON, written atomically.
Each autosave records the company revision (generation and payload hash) it was written against.
- When the company file still matches, a restore offer is made on open. Discard deletes the autosave.
- When the company file changed since the autosave was written, the conflict is reported and neither
  the autosave nor the company file is changed.
- A successful post removes that screen's draft; the file is deleted when no drafts remain.
This module holds no accounting rules. It only stores and reads what the screens hand it.
"""
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from aera.storage import CompanyStore

SUFFIX = ".autosave"
FORMAT = 1
KINDS = ("register", "journal")


class AutosaveConflict(RuntimeError):
    """The company file changed since the autosave was written; nothing was written or removed."""


@dataclass(frozen=True)
class Pending:
    status: str  # "none", "available", "conflict" or "unreadable"
    drafts: dict = field(default_factory=dict)
    message: str = ""


def autosave_path(company_path):
    path = Path(company_path)
    return path.with_name(path.name + SUFFIX)


def _revision(company_path):
    snapshot = CompanyStore(Path(company_path)).read()
    return {"generation": snapshot.generation, "payload_hash": snapshot.payload_hash}


def _read(company_path):
    """(data, status) where status is 'none', 'ok' or 'unreadable'."""
    path = autosave_path(company_path)
    if not path.exists():
        return None, "none"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "unreadable"
    if (not isinstance(data, dict) or data.get("format") != FORMAT
            or not isinstance(data.get("drafts"), dict) or not isinstance(data.get("company"), dict)):
        return None, "unreadable"
    return data, "ok"


def _write(company_path, drafts, current):
    path = autosave_path(company_path)
    temporary = path.with_name(path.name + ".tmp")
    payload = {"format": FORMAT, "company": current, "drafts": drafts,
               "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True, indent=1))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _changed_message(recorded, current):
    return ("The company file changed after this autosave was written "
            f"(autosave revision {recorded.get('generation')}, company revision {current.get('generation')}). "
            "Nothing was restored or overwritten. Keep or move the autosave file yourself.")


def pending(company_path):
    data, status = _read(company_path)
    if status == "none":
        return Pending("none")
    if status == "unreadable":
        return Pending("unreadable", message="The autosave file cannot be read. Nothing was restored or removed.")
    current = _revision(company_path)
    if data["company"] != current:
        return Pending("conflict", message=_changed_message(data["company"], current))
    drafts = {k: v for k, v in data["drafts"].items() if k in KINDS}
    if not drafts:
        return Pending("none")
    return Pending("available", drafts=drafts)


def save_draft(company_path, kind, draft):
    """Store one screen's unsaved draft. Refused with AutosaveConflict when the existing autosave is
    stale or unreadable; in that case nothing is written."""
    if kind not in KINDS:
        raise ValueError(f"unknown draft kind {kind!r}")
    current = _revision(company_path)
    data, status = _read(company_path)
    if status == "unreadable":
        raise AutosaveConflict("The existing autosave cannot be read; it was not overwritten.")
    if status == "ok" and data["company"] != current:
        raise AutosaveConflict(_changed_message(data["company"], current))
    drafts = dict(data["drafts"]) if status == "ok" else {}
    drafts[kind] = draft
    _write(company_path, drafts, current)


def clear_draft(company_path, kind):
    """Remove one screen's draft after it was emptied by the user. The company file must still match the
    autosave, otherwise AutosaveConflict is raised and nothing is removed."""
    data, status = _read(company_path)
    if status == "none":
        return
    if status == "unreadable":
        raise AutosaveConflict("The existing autosave cannot be read; it was not removed.")
    current = _revision(company_path)
    if data["company"] != current:
        raise AutosaveConflict(_changed_message(data["company"], current))
    drafts = {k: v for k, v in data["drafts"].items() if k != kind}
    if not drafts:
        autosave_path(company_path).unlink(missing_ok=True)
        return
    _write(company_path, drafts, current)


def after_post(company_path, generation_before, cleared_kind=None):
    """Call after this application's own successful post. generation_before is the company generation read
    just before the post. The post changes the revision, so the remaining drafts (if any) are re-tied to the
    new revision, provided they were written against generation_before. cleared_kind's draft is removed.
    The autosave is deleted when no drafts remain. A draft written against another revision is a conflict."""
    data, status = _read(company_path)
    if status == "none":
        return
    if status == "unreadable":
        raise AutosaveConflict("The existing autosave cannot be read; it was not changed.")
    if data["company"].get("generation") != generation_before:
        raise AutosaveConflict(_changed_message(data["company"], _revision(company_path)))
    drafts = {k: v for k, v in data["drafts"].items() if k != cleared_kind}
    if not drafts:
        autosave_path(company_path).unlink(missing_ok=True)
        return
    _write(company_path, drafts, _revision(company_path))


def discard(company_path):
    """Delete the autosave (the user chose Discard). The company file is not touched."""
    autosave_path(company_path).unlink(missing_ok=True)


def offer_on_open(window, workspace, ask=None):
    """Check for an autosave when a company opens. ask(window, kinds) returns 'restore' or 'discard'.
    Conflicts and unreadable files are reported in the status bar and nothing is changed."""
    if workspace is None:
        return Pending("none")
    found = pending(workspace.path)
    if found.status in ("conflict", "unreadable"):
        window.show_message(found.message)
        return found
    if found.status == "available":
        choice = (ask or getattr(window, "recovery_ask", None) or _ask_default)(window, sorted(found.drafts))
        if choice == "restore":
            restore(window, found.drafts)
        elif choice == "discard":
            discard(workspace.path)
    return found


def restore(window, drafts):
    from aera.ui.journal import open_journal
    from aera.ui.register import open_register
    if "register" in drafts:
        draft = drafts["register"]
        open_register(window, draft.get("account_id")).load_draft(draft)
    if "journal" in drafts:
        open_journal(window).load_draft(drafts["journal"])


def _ask_default(window, kinds):
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle("Unsaved entries found")
    box.setText("This company has unsaved " + " and ".join(kinds) + " entries from a previous session.")
    box.setInformativeText("Restore them, or discard them. The company file is not changed either way.")
    restore_button = box.addButton("Restore", QMessageBox.AcceptRole)
    discard_button = box.addButton("Discard", QMessageBox.DestructiveRole)
    box.setDefaultButton(restore_button)
    box.exec()
    return "discard" if box.clickedButton() is discard_button else "restore"
