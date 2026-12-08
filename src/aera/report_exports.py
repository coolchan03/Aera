"""Deterministic text exports for verified report snapshots."""
import csv
from html import escape
import io


def export_csv(report):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("basis", report.basis))
    writer.writerow(("generation", report.generation))
    writer.writerow(("book_hash", report.book_hash))
    writer.writerow(())
    writer.writerow(("account_id", "trial_balance"))
    for account_id in sorted(report.trial_balance):
        writer.writerow((account_id, report.trial_balance[account_id]))
    return output.getvalue()


def export_html(report):
    rows = "".join(
        f"<tr><td>{escape(str(account_id))}</td><td>{escape(str(amount))}</td></tr>"
        for account_id, amount in sorted(report.trial_balance.items())
    )
    return (
        "<!doctype html><meta charset=\"utf-8\">"
        f"<p>Basis: {escape(report.basis)}; generation: {report.generation}; "
        f"book: {escape(report.book_hash)}</p>"
        "<table><thead><tr><th>Account</th><th>Trial balance</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )
