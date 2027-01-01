"""Scheduled external backups with rotation (records group "backup_schedule").

The schedule is saved in the company file: an external backup folder (must be a different folder
from the company file), how many backups to keep, and the interval in days. Running the schedule is
explicit (CLI, web, or a caller's timer); nothing runs in the background by itself.
"""
from datetime import datetime, timezone
from pathlib import Path

from aera import security
from aera.backup import backup_company, rotate_backups
from aera.company_records import load_state, update_group

GROUP = "backup_schedule"


class ScheduleError(ValueError):
    pass


def read_schedule(store):
    raw = load_state(store).get(GROUP) or {}
    if not isinstance(raw, dict):
        return {}
    return {key: raw.get(key) for key in ("external_folder", "keep", "interval_days", "last_backup")}


def save_schedule(store, external_folder, keep=30, interval_days=7):
    security.permit(store.path, "backup")
    folder = Path(str(external_folder)).expanduser().absolute()
    if not str(external_folder).strip():
        raise ScheduleError("An external backup folder is required.")
    if not folder.is_dir():
        raise ScheduleError(f"Backup folder does not exist: {folder}")
    if folder == store.path.parent or store.path.parent in folder.parents:
        raise ScheduleError("The backup folder must be outside the company file's folder.")
    if type(keep) is not int or not 1 <= keep <= 1000:
        raise ScheduleError("keep must be an integer from 1 to 1000.")
    if type(interval_days) is not int or not 1 <= interval_days <= 365:
        raise ScheduleError("interval_days must be an integer from 1 to 365.")
    previous = read_schedule(store)
    record = {"external_folder": str(folder), "keep": keep, "interval_days": interval_days,
              "last_backup": previous.get("last_backup")}
    return update_group(store, GROUP, lambda: {}, lambda _c: (record, record))


def is_due(schedule, now=None):
    if not schedule or not schedule.get("external_folder"):
        return False
    last = schedule.get("last_backup")
    if not last:
        return True
    try:
        stamp = datetime.fromisoformat(last)
    except (TypeError, ValueError):
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return (moment - stamp).total_seconds() >= int(schedule.get("interval_days", 7)) * 86400


def run_due_backup(store, *, now=None, force=False):
    """If a backup is due (or force=True), take one and keep only the newest `keep` backups."""
    security.permit(store.path, "backup")
    schedule = read_schedule(store)
    if not schedule.get("external_folder"):
        raise ScheduleError("No backup schedule is saved for this company.")
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if not force and not is_due(schedule, moment):
        return {"ran": False, "reason": "backup is not due yet", "last_backup": schedule.get("last_backup")}
    result = backup_company(store.path, schedule["external_folder"], now=moment)
    removed = rotate_backups(schedule["external_folder"], int(schedule["keep"]),
                             company_id=result["company_id"], file_name=result["file"])
    updated = dict(schedule, last_backup=moment.isoformat())
    update_group(store, GROUP, dict, lambda _c: (updated, updated))
    return {"ran": True, "backup": result, "removed": removed, "last_backup": updated["last_backup"]}
