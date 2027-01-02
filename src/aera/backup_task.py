"""Backups that run while Aera is closed: one daily job in the system's own scheduler (Windows Task Scheduler, or
the user's crontab elsewhere) that runs "aera run-backups" for the listed company files.

Each company keeps its own schedule (aera.backup_schedule: folder, how many to keep, every how many days); the job
only asks each company whether its backup is due, so it may run daily. A company file with a password cannot be
opened without it, so it is reported and skipped. The list of companies is kept in the user's Aera config folder.
Nothing here is installed until the user asks for it, and remove() takes it out again.
"""
import json
import platform
import subprocess
import sys
from pathlib import Path

TASK_NAME = "Aera backups"
MARKER = "# aera-backups"


class TaskError(ValueError):
    pass


def companies_file(config_dir):
    return Path(config_dir) / "backup-task.json"


def listed(config_dir):
    try:
        data = json.loads(companies_file(config_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [str(p) for p in data.get("companies", []) if isinstance(p, str)]


def _save(config_dir, companies, hour):
    path = companies_file(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"companies": companies, "hour": hour}, indent=2), encoding="utf-8")


def command(config_dir):
    """The program and arguments the scheduler runs."""
    if getattr(sys, "frozen", False):  # the bundled Aera.exe
        return [sys.executable, "run-backups", "--list", str(companies_file(config_dir))]
    return [sys.executable, "-m", "aera", "run-backups", "--list", str(companies_file(config_dir))]


def _quoted(parts):
    return " ".join(f'"{p}"' if any(c in p for c in ' "') else p for p in parts)


def install(config_dir, company, hour=2, *, run=subprocess.run, system=None):
    """Add company to the list and (re)create the daily job at hour:00. Returns the companies now listed."""
    if type(hour) is not int or not 0 <= hour <= 23:
        raise TaskError("Choose an hour from 0 to 23.")
    company = str(Path(company).resolve())
    companies = [c for c in listed(config_dir) if c != company] + [company]
    _save(config_dir, companies, hour)
    system = system or platform.system()
    if system == "Windows":
        done = run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", f"{hour:02d}:00", "/TN", TASK_NAME,
                    "/TR", _quoted(command(config_dir))], capture_output=True, text=True)
        if done.returncode != 0:
            raise TaskError("Windows Task Scheduler refused the job: " + (done.stderr or done.stdout).strip()[:200])
    else:
        lines = [line for line in _crontab(run) if MARKER not in line]
        lines.append(f"0 {hour} * * * {_quoted(command(config_dir))} {MARKER}")
        done = run(["crontab", "-"], input="\n".join(lines) + "\n", capture_output=True, text=True)
        if done.returncode != 0:
            raise TaskError("The crontab could not be changed: " + (done.stderr or done.stdout).strip()[:200])
    return companies


def remove(config_dir, company=None, *, run=subprocess.run, system=None):
    """Take company off the list, or every company when none is given; the job goes when the list is empty."""
    companies = [] if company is None else [c for c in listed(config_dir) if c != str(Path(company).resolve())]
    hour = 2
    try:
        hour = int(json.loads(companies_file(config_dir).read_text(encoding="utf-8")).get("hour", 2))
    except (OSError, ValueError):
        pass
    _save(config_dir, companies, hour)
    if companies:
        return companies
    system = system or platform.system()
    if system == "Windows":
        run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME], capture_output=True, text=True)
    else:
        lines = [line for line in _crontab(run) if MARKER not in line]
        run(["crontab", "-"], input="\n".join(lines) + ("\n" if lines else ""), capture_output=True, text=True)
    return []


def _crontab(run):
    done = run(["crontab", "-l"], capture_output=True, text=True)
    return done.stdout.splitlines() if done.returncode == 0 else []


def run_listed(list_file, *, now=None):
    """What the scheduler calls: each listed company's due backup. One company's problem doesn't stop the others."""
    from aera import encryption
    from aera.backup_schedule import ScheduleError, run_due_backup
    from aera.storage import CompanyStore
    try:
        companies = json.loads(Path(list_file).read_text(encoding="utf-8")).get("companies", [])
    except (OSError, ValueError) as error:
        raise TaskError(f"The list of companies can't be read: {error}") from None
    results = []
    for company in companies:
        path = Path(company)
        if not path.is_file():
            results.append({"company": company, "ran": False, "reason": "the file is not there"})
            continue
        try:
            if encryption.is_encrypted(path):
                results.append({"company": company, "ran": False,
                                "reason": "the company has a password, so it is backed up only while Aera is open"})
                continue
            result = run_due_backup(CompanyStore(path), now=now)
            results.append({"company": company, "ran": result["ran"], "reason": result.get("reason", ""),
                            "last_backup": result.get("last_backup")})
        except (ScheduleError, OSError, ValueError) as error:
            results.append({"company": company, "ran": False, "reason": str(error)})
    return results
