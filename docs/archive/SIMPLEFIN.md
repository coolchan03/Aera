# SimpleFIN bank feed: credential lifecycle, hardening and acceptance

> **ARCHIVED 2026-12-28.** SimpleFIN work is archived indefinitely by owner decision. This document is kept
> for reference only; no further development, live-provider testing or release requirement is planned.
> Existing local-fixture code and tests remain in the tree.

Status: implementation and local-fixture tests are complete. **Live-provider acceptance has not been
run**: no SimpleFIN Bridge token was available on 2026-12-25. The live acceptance test is skipped
unless a real credential is set.

Sources (read 2026-12-25):

- SimpleFIN Protocol v2.0.0-draft: <https://www.simplefin.org/protocol.html>
- SimpleFIN Protocol v1.0.7: <https://www.simplefin.org/protocol-v1.html>
- SimpleFIN Bridge Developer Guide: <https://beta-bridge.simplefin.org/info/developers>
- SimpleFIN Bridge token creation: <https://bridge.simplefin.org/simplefin/create>

## Protocol flow

1. The user creates a SimpleFIN setup token in SimpleFIN Bridge (or at their bank's SimpleFIN server).
2. The setup token is Base64 text. Decoding it gives a one-time **claim URL**. Aera sends one `POST`
   with an empty body to that URL. The response is an **access URL** of the form
   `https://user:secret@host/path`. The secret is the long-lived HTTP Basic credential.
3. Aera calls `GET {access-url}/accounts?version=2` with Basic Auth. `start-date` is inclusive and
   `end-date` is exclusive; the Bridge limits the date range to 90 days per request and expects at
   most 24 requests per day. Overlap requests by about 5 days to avoid missing transactions.
4. Amounts are numeric strings. Positive means money into the account. `posted` is a Unix epoch
   timestamp. In protocol version 2, errors are in `errlist` (structured `code`/`msg`); older servers
   and fixtures use `errors` (list of strings). Pending transactions may change and are not imported.

## What Aera now does

### Claiming a setup token

- `aera.simplefin.SimpleFinAdapter.claim(setup_token)` and `claim_setup_token(setup_token)` decode the
  token, require an HTTPS claim URL (plain HTTP is allowed only for loopback with
  `allow_local_http=True` in tests), POST once and validate the returned access URL.
- A claim is **never retried**: a setup token can be used only once. A `403` raises
  `SimpleFinClaimError` and tells the user the token may already be used or compromised, to disable
  it in SimpleFIN Bridge and create a new token. Redirects are refused. A `429` raises
  `SimpleFinRateLimitError`; a `5xx` or network failure says the token may have been used.
- `aera.simplefin_store.connect(store, setup_token, adapter=...)` claims the token and saves the
  access URL in the machine-local store. It returns public status only (never the secret).
- `aera.simplefin_store.link_access_url(store, access_url)` saves an access URL obtained elsewhere.

### Fetching and syncing

- `SimpleFinAdapter.fetch(credential, since, until=None)` requests `version=2`. When `until` is
  given, the date range is split into windows of at most 90 days and identical transactions returned
  in more than one window are de-duplicated. Without `until`, one request is made with `start-date`.
- `401`/`403` raise `SimpleFinAuthError` with re-link guidance and are not retried. `402` raises
  `SimpleFinProviderError`. Other `4xx` responses and malformed JSON are not retried.
- `429`, `5xx` and network errors are retried up to 3 attempts in total with exponential backoff
  (0.25 s, 0.5 s). `Retry-After` (seconds or HTTP date) is honored and capped at 30 seconds. The
  adapter accepts injected `sleep`, `attempts`, `backoff` and `timeout` for tests.
- Redirects are followed only to the same scheme, host and port; a cross-host or insecure redirect
  is refused so the Basic credential is never sent elsewhere. Response size is capped at 32 MiB.
- Every `errlist`/`errors` entry fails the whole fetch; nothing partial is returned. Messages are
  made single-line, length-capped, and stripped of the access URL, password, `user:password`, Basic
  token and URL userinfo before they are shown or stored.
- Transaction ids are unique only within an account in the SimpleFIN protocol. If two accounts in
  one fetch use the same transaction id, both provider ids are prefixed with `account_id:` (for
  example `acct-A:same-1`). A duplicate id inside one account, a duplicate account id, a
  non-finite amount or a non-integer date is refused as malformed.
- Dates are converted from the epoch in UTC. Pending transactions are skipped, including pending
  rows with `posted: 0` or no `posted` value. Descriptions are reduced to single-line text.

### Machine-local credential store

`aera.simplefin_store.SimpleFinCredentialStore` stores the access URL outside the company file.

- Default base path: `%APPDATA%\Aera\simplefin.json` on Windows, `~/Library/Application Support/Aera/`
  `simplefin.json` on macOS, and `${XDG_DATA_HOME:-~/.local/share}/aera/simplefin.json` on Linux.
  In the app, the file is **per company file**: a 16-hex-character hash of the company file's resolved
  path is added before the extension (`simplefin-<hash>.json`), so one company's link cannot read or
  replace another company's link (`simplefin_store.for_company`). `AERA_SIMPLEFIN_STORE` overrides the
  path (one shared file, mainly for tests and managed setups).
- `AERA_SIMPLEFIN_ACCESS_URL` overrides the saved credential for that process. Resolution order in
  `resolve_access_url`: environment, then saved credential, then none.
- The file is written atomically through a temporary file in the same directory. On POSIX it is mode
  `0600`, and a directory created by Aera is mode `0700`. A file readable by group or others is
  refused with a message to fix permissions or re-link.
- `status()` returns `connected`, `source` (`environment` or `store`), `host` (no credentials),
  `needs_relink`, `error`, `stored_at` and `path`. It never returns the access URL.
- `revoke()` overwrites the file bytes and deletes it. `mark_needs_relink(reason)` records a
  sanitized message after an auth failure from the saved credential; `mark_ok()` clears it after a
  later success. Re-linking replaces the saved access URL.
- Limit: the file is **not encrypted at rest**. Its protection is operating-system file permissions.
  Keep it out of backups, shares and support bundles. A future OS credential-store backend can sit
  behind the same class.

### Sync status in the company file

`aera.bank_review.sync_simplefin(store, access_url=None, ..., credential_store=None)` resolves the
credential when `access_url` is `None`; an explicit URL is used for that call only and is not saved.
The company file keeps `feeds.known` (fingerprints) and `feeds.last_sync`:

```json
{
  "provider": "simplefin",
  "ok": true,
  "last_attempt_at": "2026-12-25T12:00:00+00:00",
  "last_success_at": "2026-12-25T12:00:00+00:00",
  "last_success": {"fetched": 2, "added": 2, "duplicates": 0,
                   "changed_needs_review": 0, "unmatched": 2},
  "error": null,
  "since": "2026-01-01",
  "bank_account_id": "..."
}
```

- A failed fetch leaves saved bank lines, their statuses (categorised, matched, posted) and known
  fingerprints unchanged. It records `ok: false` and a sanitized `error`, and keeps the previous
  `last_success_at` and `last_success` counts.
- `bank_review.simplefin_last_sync(store)` returns that record.
- `bank_review.simplefin_connection_status(store, credential_store=None)` returns
  `{"credential": <store status>, "last_sync": <last sync or null>}` for a screen. Neither value
  contains a secret.
- An auth failure when the credential came from the saved store also sets `needs_relink` on the
  store. Only auth failures set that flag. Repeated syncs add no duplicate lines.
- No access URL, setup token or password is written to the company file. Reading the company file
  and its sidecars shows only sanitized status text.

### Tests

`tests/test_simplefin_acceptance.py` covers, against a local HTTP fixture and synthetic data:

- claim POST shape, Base64 tolerance, 403 compromised warning, 429/5xx no-retry, bad response and
  redirect refusal, network failure wording;
- store permissions (`0600`/`0700`), refusal of too-open or damaged files, revoke, re-link markers,
  environment override and default paths;
- saved-credential sync without an explicit URL, repeat sync, auth failure retaining state and
  setting re-link, later success clearing it, network failure retaining a categorised line and known
  fingerprints, first-sync failure writing no lines, explicit URL not touching the store,
  environment override, missing/damaged credential refusal, sanitized failure text and no secret in
  the company file;
- version 2 payload handling, `Retry-After` honored and capped, exponential retries, auth not
  retried, UTC date edges, pending skip, cross-account id prefixing, duplicate/invalid row refusal,
  90-day windows with cross-window de-duplication, cross-host redirect refusal, same-host redirect
  with auth header;
- a real-provider test that is **skipped** unless `AERA_SIMPLEFIN_ACCESS_URL` or
  `AERA_SIMPLEFIN_SETUP_TOKEN` is set.

## Live acceptance (not yet run)

Set a real Bridge credential and run only the live test:

```bash
AERA_SIMPLEFIN_ACCESS_URL='https://user:secret@bridge.simplefin.org/simplefin' \
  PYTHONPATH=src:tests .runtime/venv/bin/python -m pytest -q tests/test_simplefin_acceptance.py -k live -rs
```

Or provide a fresh setup token with `AERA_SIMPLEFIN_SETUP_TOKEN` instead. The live test claims the
token (when given), authenticates, fetches `/accounts` from the first day of the current UTC month
and checks that the response parses. It is read-only and never touches a company file.

That test does **not** replace acceptance of: a real bank connection through Bridge, real auth
revocation on the Bridge site, a full sync into a company followed by bank review and
reconciliation, or a production token-storage review. Those remain open until someone runs them
with a real account.

## UI and API hooks (added 2026-12-25)

- Desktop `BankingPage` (`src/aera/ui/banking.py`): **Link SimpleFIN...** claims a one-time setup
  token with `services.simplefin_connect`; **Sync SimpleFIN...** uses the server environment variable
  or this company's saved credential without a prompt (the masked one-sync URL prompt remains when
  neither exists); the link and sync path use `services.simplefin_connect` / `bank_review.sync_simplefin`
  with the company-scoped store. A signed-in desktop user needs `reconcile` to link/revoke or to sync
  with a typed URL; a saved-credential sync needs `records`. There is no desktop "remove saved
  credential" button yet; removal is available on the web page and through `simplefin_store.revoke`.
- Web (`src/aera/web.py`): `GET /api/banking/simplefin` returns the connection status and last sync
  (needs `records`, company-scoped); `POST /api/banking/simplefin/connect` (needs `reconcile`) claims
  a setup token or saves an access URL; `POST /api/banking/simplefin/revoke` (needs `reconcile`)
  removes the saved credential; `POST /api/banking/sync` with a blank `access_url` uses the saved
  credential or the server environment (needs `records`), and with an explicit `access_url` needs
  `reconcile`. The banking page shows the connection state, last sync result and error text, and
  clears the setup-token input after linking. No access URL is accepted in a query string or
  written to logs. The Android app opens the same web page, so it gets the same panels when it
  connects to this server.
- SimpleFIN store scope change: `bank_review.sync_simplefin(store, credential_store=None)` and
  `simplefin_connection_status(store, credential_store=None)` now default to the company-scoped
  store for `store.path`. Existing tests that inject a credential store are unchanged.
- No Plaid support was added; `PlaidFeed` still fails closed.
- Tests for these hooks: `tests/test_web_simplefin.py` and `tests/ui/test_simplefin_link_ui.py`;
  role tests are in `tests/test_role_enforcement.py`.
- Remaining: live-provider acceptance still needs an owner token; the credential file is protected by
  file permissions (`0600`), not encrypted at rest; Windows ACL checks are not implemented.
