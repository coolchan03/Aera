"""Exercise the real banking UI against an isolated synthetic company.

Run with a Python that has Playwright and httpx; --app-python selects the
application's existing virtual environment. No production company is opened.
The application, its migrations, HTTP API, SQLite and browser scripts all run.
All runtime files stay inside --evidence; the server is stopped on exit.
"""

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import httpx
from cryptography.fernet import Fernet

SOURCE = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-python", required=True)
    parser.add_argument("--browser-executable")
    parser.add_argument(
        "--api-only",
        action="store_true",
        help="Run the live HTTP/SQLite workflow without claiming browser acceptance",
    )
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    out = args.evidence.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = {
        "passed": False,
        "browser_exercised": False,
        "browser_validation_passed": False,
        "checks": [],
        "http": [],
        "source_hashes": {},
    }
    for name in (
        "app/routes/banking.py",
        "app/services/bank_matching.py",
        "app/services/loan_payments.py",
        "app/schemas/loan_payments.py",
        "app/static/js/banking.js",
        "app/static/js/api.js",
    ):
        report["source_hashes"][name] = hashlib.sha256(
            (SOURCE / name).read_bytes()
        ).hexdigest()

    def check(name, condition):
        report["checks"].append({"name": name, "passed": bool(condition)})
        assert condition, name

    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        with tempfile.TemporaryDirectory(
            prefix="synthetic-company-", dir=out
        ) as location:
            runtime = Path(location)
            (runtime / "data").mkdir()
            (runtime / "empty.env").touch()
            env = {
                k: v
                for k, v in os.environ.items()
                if k
                in ("PATH", "LANG", "LC_ALL", "HOME", "LD_LIBRARY_PATH", "SYSTEMROOT")
            }
            env.update(
                PYTHONDONTWRITEBYTECODE="1",
                TMPDIR=str(runtime),
                SLOWBOOKS_DATA_DIR=str(runtime / "data"),
                SLOWBOOKS_ENV_FILE=str(runtime / "empty.env"),
                DATABASE_URL="sqlite:///:memory:",
                APP_DEBUG="true",
                APP_HOST="127.0.0.1",
                APP_PORT=str(port),
                SLOWBOOKS_UPDATE_CHECK="0",
                SLOWBOOKS_AUTO_ENTER="0",
                RATE_LIMIT_ENABLED="0",
                SESSION_SECRET_KEY=secrets.token_urlsafe(48),
                PAYROLL_ENCRYPTION_SECRET=secrets.token_urlsafe(48),
                SETTINGS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
                ALLOWED_ORIGINS=origin,
                CORS_ALLOW_ORIGINS=origin,
            )
            init = (
                "from app.services.company_service import manifest_create_company; "
                "import json; result=manifest_create_company('Aera Loan Validation'); "
                "assert result['success']; print(json.dumps(result))"
            )
            made = subprocess.run(
                [args.app_python, "-B", "-c", init],
                cwd=SOURCE,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            (out / "company-create.log").write_text(made.stderr, encoding="utf-8")
            check("company created through existing migrations", made.returncode == 0)
            company = json.loads(made.stdout.splitlines()[-1])
            database = runtime / "data" / "companies" / company["file"]
            check("company SQLite file exists", database.is_file())
            env["DATABASE_URL"] = "sqlite:///" + database.as_posix()
            with (out / "server.log").open("wb") as log:
                server = subprocess.Popen(
                    [
                        args.app_python,
                        "-B",
                        "-m",
                        "uvicorn",
                        "app.main:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(port),
                    ],
                    cwd=SOURCE,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
                try:
                    with httpx.Client(
                        base_url=origin, timeout=30, trust_env=False
                    ) as client:
                        deadline = time.monotonic() + 60
                        while time.monotonic() < deadline:
                            if server.poll() is not None:
                                raise RuntimeError("Application exited during startup")
                            try:
                                if client.get("/health").status_code == 200:
                                    break
                            except httpx.TransportError:
                                pass
                            time.sleep(0.2)
                        else:
                            raise RuntimeError("Application did not become ready")

                        def api(method, path, expected=200, **kw):
                            r = client.request(method, path, **kw)
                            report["http"].append(
                                {
                                    "method": method,
                                    "path": path,
                                    "status": r.status_code,
                                }
                            )
                            assert (
                                r.status_code == expected
                            ), f"{path}: {r.status_code}: {r.text}"
                            return r.json()

                        api(
                            "POST",
                            "/api/auth/setup",
                            json={
                                "password": secrets.token_urlsafe(30),
                                "company_name": "Aera Loan Validation",
                                "entity_type": "sole_proprietor",
                            },
                        )
                        chart = api("GET", "/api/accounts")
                        bank = next(a for a in chart if a["account_number"] == "1000")
                        accounts = {}
                        for role, name, kind in (
                            ("principal", "Equipment loan", "liability"),
                            ("interest", "Loan interest", "expense"),
                            ("fee", "Loan servicing fees", "expense"),
                            ("escrow", "Lender escrow", "asset"),
                        ):
                            accounts[role] = api(
                                "POST",
                                "/api/accounts",
                                201,
                                json={"name": name, "account_type": kind},
                            )["id"]
                        feed = api(
                            "POST",
                            "/api/banking/accounts",
                            201,
                            json={
                                "name": "Synthetic checking feed",
                                "account_id": bank["id"],
                            },
                        )
                        api(
                            "POST",
                            "/api/journal",
                            201,
                            json={
                                "date": "2026-09-01",
                                "description": "Synthetic loan proceeds",
                                "lines": [
                                    {
                                        "account_id": bank["id"],
                                        "debit": "10000.00",
                                        "credit": "0",
                                    },
                                    {
                                        "account_id": accounts["principal"],
                                        "debit": "0",
                                        "credit": "10000.00",
                                    },
                                ],
                            },
                        )
                        api(
                            "POST",
                            f"/api/bank-import/import-csv/{feed['id']}",
                            files={
                                "file": (
                                    "loan.csv",
                                    b"Date,Description,Amount\n09/15/2026,SYNTHETIC LENDER,-600.00\n",
                                    "text/csv",
                                )
                            },
                        )
                        line = api(
                            "GET",
                            f"/api/banking/transactions?bank_account_id={feed['id']}",
                        )[0]
                        check(
                            "CSV withdrawal awaits review",
                            line["match_status"] == "unmatched",
                        )

                        if args.api_only:
                            body = {
                                "account_id": bank["id"],
                                "statement_date": "2026-09-15",
                                "payment_amount": "600.00",
                                "principal_account_id": accounts["principal"],
                                "interest_account_id": accounts["interest"],
                                "interest_amount": "60.00",
                                "fee_account_id": accounts["fee"],
                                "fee_amount": "10.00",
                                "escrow_account_id": accounts["escrow"],
                                "escrow_amount": "40.00",
                            }
                            path = (
                                f"/api/banking/transactions/{line['id']}/loan-payment"
                            )
                            choices = api("GET", "/api/banking/loan-payment-accounts")
                            check(
                                "principal account offered as liability",
                                accounts["principal"]
                                in {a["id"] for a in choices["principal_accounts"]},
                            )
                            preview = api("POST", path + "/preview", json=body)
                            check(
                                "live preview has exact principal remainder",
                                preview["principal_amount"] == "490.00",
                            )
                            check(
                                "live preview leaves statement unposted",
                                api(
                                    "GET",
                                    f"/api/banking/transactions?bank_account_id={feed['id']}",
                                )[0]["match_status"]
                                == "unmatched",
                            )
                            headers = {"Idempotency-Key": "synthetic-live-loan"}
                            first = api("POST", path, json=body, headers=headers)
                            again = api("POST", path, json=body, headers=headers)
                            check(
                                "live response retry returns same linked entry",
                                first == again,
                            )
                        else:
                            from playwright.sync_api import sync_playwright

                            with sync_playwright() as pw:
                                options = {"headless": True}
                                if args.browser_executable:
                                    options["executable_path"] = args.browser_executable
                                browser = pw.chromium.launch(**options)
                                context = browser.new_context(
                                    viewport={"width": 1280, "height": 900},
                                    bypass_csp=True,
                                )
                                context.add_cookies(
                                    [
                                        {"name": k, "value": v, "url": origin}
                                        for k, v in client.cookies.items()
                                    ]
                                )
                                page = context.new_page()
                                errors = []
                                page.on(
                                    "pageerror", lambda error: errors.append(str(error))
                                )
                                page.route(
                                    "**/*",
                                    lambda route: (
                                        route.continue_()
                                        if route.request.url.startswith(origin + "/")
                                        else route.abort()
                                    ),
                                )
                                page.goto(
                                    origin
                                    + f"/#/banking/{bank['id']}?start_date=2026-09-01&end_date=2026-09-30"
                                )
                                report["browser_exercised"] = True
                                page.wait_for_function("window.App && App._navSeq > 0")
                                # Match upstream browser harness: first-run notices are
                                # outside the allocation workflow being tested here.
                                page.evaluate(
                                    "document.getElementById('splash')?.classList.add('hidden')"
                                )
                                row = page.locator(
                                    f"tr[data-review-line='{line['id']}']"
                                )
                                button = row.get_by_role(
                                    "button", name="Loan payment…", exact=True
                                )
                                button.wait_for()
                                button.focus()
                                page.keyboard.press("Enter")
                                page.wait_for_function(
                                    "!document.getElementById('loan-payment-preview').disabled"
                                )
                                check(
                                    "keyboard focus enters the dialog",
                                    page.evaluate(
                                        "document.getElementById('modal').contains(document.activeElement)"
                                    ),
                                )
                                check(
                                    "record is disabled until preview",
                                    page.locator("#loan-payment-record").is_disabled(),
                                )
                                page.locator("#loan-payment-preview").click()
                                check(
                                    "missing principal account has a persistent error",
                                    bool(
                                        page.locator(
                                            "#loan-payment-principal-account-error"
                                        ).inner_text()
                                    ),
                                )
                                page.select_option(
                                    "#loan-payment-principal-account",
                                    str(accounts["principal"]),
                                )
                                page.fill("#loan-payment-interest-amount", "60.00")
                                page.select_option(
                                    "#loan-payment-interest-account",
                                    str(accounts["interest"]),
                                )
                                page.fill("#loan-payment-escrow-amount", "40.00")
                                page.select_option(
                                    "#loan-payment-escrow-account",
                                    str(accounts["escrow"]),
                                )
                                page.click("#loan-payment-preview")
                                page.wait_for_function(
                                    "!document.getElementById('loan-payment-record').disabled"
                                )
                                preview = page.locator(
                                    "#loan-payment-allocation"
                                ).inner_text()
                                check(
                                    "preview shows independent principal/interest/escrow amounts",
                                    all(
                                        value in preview
                                        for value in ("500.00", "60.00", "40.00")
                                    ),
                                )
                                check(
                                    "preview has not posted",
                                    api(
                                        "GET",
                                        f"/api/banking/transactions?bank_account_id={feed['id']}",
                                    )[0]["match_status"]
                                    == "unmatched",
                                )
                                page.fill("#loan-payment-fee-amount", "10.00")
                                check(
                                    "edited values invalidate preview",
                                    page.locator("#loan-payment-record").is_disabled(),
                                )
                                page.select_option(
                                    "#loan-payment-fee-account", str(accounts["fee"])
                                )
                                page.click("#loan-payment-preview")
                                page.wait_for_function(
                                    "!document.getElementById('loan-payment-record').disabled"
                                )
                                check(
                                    "fee reduces principal to 490",
                                    "490.00"
                                    in page.locator(
                                        "#loan-payment-allocation"
                                    ).inner_text(),
                                )
                                for theme in ("light", "dark"):
                                    page.evaluate(
                                        "t => document.documentElement.setAttribute('data-theme', t)",
                                        theme,
                                    )
                                    page.screenshot(
                                        path=str(out / f"loan-payment-{theme}.png"),
                                        full_page=True,
                                    )
                                    check(
                                        f"dialog content fits in {theme} theme",
                                        page.evaluate(
                                            "() => { const f=document.getElementById('loan-payment-form'); return f.scrollWidth <= f.clientWidth + 1; }"
                                        ),
                                    )
                                page.set_viewport_size({"width": 540, "height": 900})
                                page.screenshot(
                                    path=str(out / "loan-payment-narrow.png"),
                                    full_page=True,
                                )
                                check(
                                    "narrow dialog content fits",
                                    page.evaluate(
                                        "() => { const f=document.getElementById('loan-payment-form'); return f.scrollWidth <= f.clientWidth + 1; }"
                                    ),
                                )
                                page.set_viewport_size({"width": 1280, "height": 900})
                                page.click("#loan-payment-record")
                                row.wait_for(state="detached")
                                check(
                                    "success leaves review queue",
                                    page.locator("#modal-overlay").evaluate(
                                        "e => e.classList.contains('hidden')"
                                    ),
                                )
                                check("no browser JavaScript errors", not errors)
                                report["browser_errors"] = errors
                                report["browser_validation_passed"] = True
                                browser.close()

                        posted = api(
                            "GET",
                            f"/api/banking/transactions?bank_account_id={feed['id']}",
                        )[0]
                        check(
                            "source links one added entry",
                            posted["match_status"] == "added"
                            and bool(posted["transaction_id"]),
                        )
                        detail = api(
                            "GET", f"/api/banking/entries/{posted['transaction_id']}"
                        )
                        amounts = {
                            s["category_account_id"]: s["amount"]
                            for s in detail["splits"]
                        }
                        check(
                            "persisted exact four-part allocation",
                            amounts
                            == {
                                accounts["principal"]: "-490.00",
                                accounts["interest"]: "-60.00",
                                accounts["fee"]: "-10.00",
                                accounts["escrow"]: "-40.00",
                            },
                        )
                        balances = {
                            a["id"]: Decimal(a["balance"])
                            for a in api("GET", "/api/accounts")
                        }
                        check(
                            "bank and principal balances independently agree",
                            balances[bank["id"]] == Decimal("9400")
                            and balances[accounts["principal"]] == Decimal("9510"),
                        )
                        for basis in ("cash", "accrual"):
                            result = api(
                                "GET",
                                "/api/reports/profit-loss",
                                params={
                                    "start_date": "2026-09-01",
                                    "end_date": "2026-09-30",
                                    "basis": basis,
                                },
                            )
                            check(
                                f"{basis} expenses exclude principal and escrow",
                                Decimal(str(result["total_expenses"])) == Decimal("70"),
                            )
                finally:
                    if server.poll() is None:
                        server.terminate()
                        try:
                            server.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            server.kill()
                            server.wait()
                    report["server_stopped"] = server.poll() is not None
        report["passed"] = True
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        (out / "receipt.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "passed": report["passed"],
                    "checks": len(report["checks"]),
                    "evidence": str(out),
                }
            )
        )


if __name__ == "__main__":
    main()
