"""SimpleFIN bank-feed adapter over the public SimpleFIN Bridge protocol, plus a Plaid stub.

Protocol references (read 2026-12-25):
- https://www.simplefin.org/protocol.html (version 2.0.0-draft)
- https://www.simplefin.org/protocol-v1.html (version 1.0.7)
- https://beta-bridge.simplefin.org/info/developers

Security rules:
- The access URL embeds HTTP Basic credentials. It is sent only to its own host, only over HTTPS
  (plain HTTP is refused except for loopback hosts when a test explicitly enables it), and never
  appears in logs, errors, repr or the company file.
- The setup token is one-time. Claiming it is a POST with an empty body and is never retried.
- GET /accounts is retried a bounded number of times on 429, 5xx and network errors.
"""
import base64
import binascii
import json
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit, urlunsplit

from aera.feeds import FeedError, FeedTransaction

_LOOPBACK = frozenset({"127.0.0.1", "localhost"})
_TIMEOUT_SECONDS = 20
_MAX_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = 0.25
_MAX_RETRY_WAIT_SECONDS = 30.0
_MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_MAX_WINDOW_DAYS = 90
_MAX_ERROR_TEXT = 400
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_URL_USERINFO = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s@]+@")


class SimpleFinNetworkError(FeedError):
    """The service could not be reached (DNS, connection, timeout)."""


class SimpleFinAuthError(FeedError):
    """The access URL's credentials were rejected (HTTP 401 or 403) or reported as an auth error."""
    needs_relink = True


class SimpleFinRateLimitError(FeedError):
    """The service refused for rate limiting (HTTP 429). Try again later."""


class SimpleFinMalformedError(FeedError):
    """The service answered, but the response was not the documented SimpleFIN shape."""


class SimpleFinProviderError(FeedError):
    """The service answered with a provider error or an unexpected HTTP status."""


class SimpleFinClaimError(FeedError):
    """A setup token could not be claimed (bad token, already used, or unsafe claim URL)."""


def sanitize_text(text, *secrets, limit=_MAX_ERROR_TEXT):
    """One-line printable provider text with credential fragments removed and a length cap."""
    out = "" if text is None else str(text)
    for secret in secrets:
        if secret:
            out = out.replace(str(secret), "[hidden]")
    out = _URL_USERINFO.sub(r"\1[hidden]@", out)
    out = _CONTROL.sub(" ", out)
    out = " ".join(out.split())
    return out[:limit]


def redaction_values(access_url):
    """Text fragments from an access URL that must never appear in a stored or shown message."""
    if not isinstance(access_url, str) or not access_url:
        return ()
    values = [access_url]
    try:
        parts = urlsplit(access_url)
    except ValueError:
        parts = None
    if parts is not None:
        if parts.password:
            values.append(parts.password)
        if parts.username and parts.password:
            values.append(f"{parts.username}:{parts.password}")
    return tuple(dict.fromkeys(values))


def _is_local(parts, allow_local_http):
    return bool(allow_local_http) and parts.hostname in _LOOPBACK


def _validated_parts(access_url, allow_local_http=False):
    """(trimmed URL, urlsplit parts) after checking scheme, host, credentials and port."""
    if not isinstance(access_url, str):
        raise FeedError("access URL must be a string")
    value = access_url.strip()
    if not value or any(character.isspace() for character in value):
        raise FeedError("access URL must be a single URL without spaces")
    try:
        parts = urlsplit(value)
        parts.port  # raises ValueError for an invalid port
    except ValueError:
        raise FeedError("access URL has an invalid port") from None
    if parts.scheme != "https" and not (parts.scheme == "http" and _is_local(parts, allow_local_http)):
        raise FeedError("SimpleFIN access URLs must use https")
    if not parts.hostname:
        raise FeedError("access URL must include the consented credentials and host")
    if not parts.username or parts.password is None or not parts.password:
        raise FeedError("access URL must include the consented credentials and host")
    if parts.query or parts.fragment:
        raise FeedError("access URL must not have a query or fragment")
    return value, parts


def validate_access_url(access_url, allow_local_http=False):
    """Return the trimmed access URL after checking scheme, host and credentials."""
    return _validated_parts(access_url, allow_local_http)[0]


def access_url_host(access_url, allow_local_http=False):
    """The host of a valid access URL, without credentials, for status display."""
    _, parts = _validated_parts(access_url, allow_local_http)
    return parts.hostname + (f":{parts.port}" if parts.port else "")


def _epoch_day(value, name):
    if not isinstance(value, str):
        raise FeedError(f"{name} must be an ISO date")
    try:
        day = date.fromisoformat(value.strip())
    except ValueError:
        raise FeedError(f"{name} must be an ISO date") from None
    return day


def _epoch_start(since):
    day = _epoch_day(since, "since")
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def _date_windows(since, until):
    """[(start ISO, end ISO or None)] covering [since, until) in windows of at most 90 days."""
    first = _epoch_day(since, "since")
    if until is None:
        return [(first.isoformat(), None)]
    last = _epoch_day(until, "until")
    if last <= first:
        raise FeedError("until must be after since")
    windows = []
    cursor = first
    while cursor < last:
        stop = min(cursor + timedelta(days=_MAX_WINDOW_DAYS), last)
        windows.append((cursor.isoformat(), stop.isoformat()))
        cursor = stop
    return windows


def _retry_after_seconds(headers, backoff, attempt):
    raw = headers.get("Retry-After") if headers is not None else None
    delay = None
    if raw:
        text = str(raw).strip()
        try:
            if text.isdigit():
                delay = float(text)
            else:
                when = parsedate_to_datetime(text)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                delay = (when - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            delay = None
    if delay is None:
        delay = backoff * (2 ** (attempt - 1))
    return max(0.0, min(float(delay), _MAX_RETRY_WAIT_SECONDS))


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to the same scheme, host and port; refuse insecure or cross-host targets."""

    def __init__(self, allow_local_http=False):
        self._allow_local_http = allow_local_http

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urlsplit(req.full_url)
        new = urlsplit(newurl)
        secure = new.scheme == "https" or (new.scheme == "http" and _is_local(new, self._allow_local_http))
        try:
            old_port = old.port or {"https": 443, "http": 80}.get(old.scheme)
            new_port = new.port or {"https": 443, "http": 80}.get(new.scheme)
            same = (new.scheme, new.hostname, new_port) == (old.scheme, old.hostname, old_port)
        except ValueError:
            same = False
        if not secure or not same:
            raise SimpleFinProviderError("SimpleFIN redirected to another host or an insecure address. "
                                         "The redirect was not followed. Nothing was saved.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SimpleFinProviderError("The SimpleFIN claim URL redirected. Redirects are not followed for a "
                                     "one-time setup token. Nothing was saved.")


def _opener(allow_local_http=False, *, follow_redirects=True):
    handler = _SameOriginRedirect(allow_local_http) if follow_redirects else _NoRedirect()
    return urllib.request.build_opener(handler)


class SimpleFinAdapter:
    name = "simplefin"

    def __init__(self, allow_local_http=False, *, attempts=_MAX_ATTEMPTS, backoff=_RETRY_BACKOFF_SECONDS,
                 sleep=None, timeout=_TIMEOUT_SECONDS):
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
            raise ValueError("attempts must be a positive integer")
        if isinstance(backoff, bool) or not isinstance(backoff, (int, float)) or backoff < 0:
            raise ValueError("backoff must be a non-negative number")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number")
        self._allow_local_http = bool(allow_local_http)
        self._attempts = attempts
        self._backoff = float(backoff)
        self._sleep = sleep or time.sleep
        self._timeout = float(timeout)
        self._opener = _opener(self._allow_local_http)

    def __repr__(self):
        return "<SimpleFinAdapter secret=hidden>"

    __str__ = __repr__

    def _base(self, access_url):
        value, parts = _validated_parts(access_url, self._allow_local_http)
        hostport = parts.netloc.rsplit("@", 1)[-1]
        base = urlunsplit((parts.scheme, hostport, parts.path.rstrip("/"), "", ""))
        token = base64.b64encode(f"{parts.username}:{parts.password}".encode("utf-8")).decode("ascii")
        return value, parts, base, token

    def claim(self, setup_token):
        """Exchange a one-time setup token for a long-lived access URL. Nothing is saved here.

        The token is Base64 text that decodes to a claim URL. The claim is a single POST with an
        empty body; it is never retried because a setup token can be used only once.
        """
        raw_token = setup_token.strip() if isinstance(setup_token, str) else ""
        if not raw_token:
            raise SimpleFinClaimError("A SimpleFIN setup token is required to link a bank. Nothing was saved.")
        compact = "".join(raw_token.split())
        try:
            decoded = base64.b64decode(compact + "=" * (-len(compact) % 4), validate=True).decode("utf-8").strip()
        except (binascii.Error, ValueError, UnicodeDecodeError):
            raise SimpleFinClaimError("The SimpleFIN setup token is not valid Base64. Check the copied token. "
                                      "Nothing was saved.") from None
        try:
            parts = urlsplit(decoded)
            parts.port
        except ValueError:
            parts = None
        secure = parts is not None and (parts.scheme == "https"
                                        or (parts.scheme == "http" and _is_local(parts, self._allow_local_http)))
        if not parts or not parts.hostname or not secure or parts.query or parts.fragment \
                or parts.username is not None or any(character.isspace() for character in decoded):
            raise SimpleFinClaimError("The SimpleFIN setup token does not point to a valid https claim URL. "
                                      "Nothing was saved.")
        request = urllib.request.Request(decoded, data=b"", method="POST",
                                         headers={"Content-Length": "0", "Accept": "text/plain"})
        opener = _opener(self._allow_local_http, follow_redirects=False)
        try:
            with opener.open(request, timeout=self._timeout) as response:
                raw = response.read(8193)
        except SimpleFinProviderError:
            raise
        except urllib.error.HTTPError as error:
            code = error.code
            try:
                error.close()
            except Exception:
                pass
            if code == 403:
                raise SimpleFinClaimError(
                    "SimpleFIN rejected the setup token (HTTP 403). It may already be used or compromised; "
                    "disable it in SimpleFIN Bridge and create a new setup token. Nothing was saved.") from None
            if code == 429:
                raise SimpleFinRateLimitError(
                    "SimpleFIN rate limit reached while claiming the setup token (HTTP 429). "
                    "Try again later. Nothing was saved.") from None
            raise SimpleFinProviderError(
                f"SimpleFIN setup-token claim failed with HTTP {code}. The token may be used; create a new "
                "setup token if you need to try again. Nothing was saved.") from None
        except (urllib.error.URLError, OSError):
            raise SimpleFinNetworkError(
                "Could not reach SimpleFIN to claim the setup token. Check the connection. The token may be "
                "used; create a new setup token if you need to try again. Nothing was saved.") from None
        if len(raw) > 8192:
            raise SimpleFinMalformedError("SimpleFIN returned an oversized answer to the setup-token claim. "
                                          "Nothing was saved.")
        try:
            answer = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise SimpleFinMalformedError("SimpleFIN returned an unreadable answer to the setup-token claim. "
                                          "Nothing was saved.") from None
        try:
            return validate_access_url(answer, self._allow_local_http)
        except FeedError:
            raise SimpleFinMalformedError("SimpleFIN did not return a valid access URL for this setup token. "
                                          "The token may be used. Nothing was saved.") from None

    def _open_with_retries(self, request):
        for attempt in range(1, self._attempts + 1):
            try:
                with self._opener.open(request, timeout=self._timeout) as response:
                    raw = response.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw) > _MAX_RESPONSE_BYTES:
                    raise SimpleFinMalformedError("SimpleFIN response is too large. Nothing was saved.")
                return raw
            except SimpleFinProviderError:
                raise
            except urllib.error.HTTPError as error:
                code = error.code
                headers = error.headers
                try:
                    error.close()
                except Exception:
                    pass
                if code in (401, 403):
                    raise SimpleFinAuthError(
                        "SimpleFIN rejected the access URL (bad, expired or revoked credentials, "
                        f"HTTP {code}). Re-link the bank connection with a new setup token. "
                        "Nothing was saved.") from None
                if code == 402:
                    raise SimpleFinProviderError("SimpleFIN requires payment (HTTP 402). Check the SimpleFIN "
                                                 "Bridge subscription. Nothing was saved.") from None
                retryable = code == 429 or 500 <= code <= 599
                if not retryable:
                    raise SimpleFinProviderError(f"SimpleFIN returned HTTP {code}. Nothing was saved.") from None
                if attempt == self._attempts:
                    if code == 429:
                        raise SimpleFinRateLimitError("SimpleFIN rate limit reached (HTTP 429). Try again later. "
                                                      "Nothing was saved.") from None
                    raise SimpleFinProviderError(f"SimpleFIN returned HTTP {code}. Nothing was saved.") from None
                self._sleep(_retry_after_seconds(headers, self._backoff, attempt))
            except (urllib.error.URLError, OSError):
                if attempt == self._attempts:
                    raise SimpleFinNetworkError("Could not reach SimpleFIN. Check the connection and try again. "
                                                "Nothing was saved.") from None
                self._sleep(self._backoff * (2 ** (attempt - 1)))
        raise SimpleFinNetworkError("Could not reach SimpleFIN. Check the connection and try again. "
                                    "Nothing was saved.")

    def fetch(self, credential, since, until=None):
        """Return the posted FeedTransaction tuple for [since, until) (Until omitted: from since on).

        The request uses protocol version 2. With an until date the range is split into windows of at
        most 90 days, as the SimpleFIN Bridge requires. Provider error lists fail the whole fetch and
        nothing is returned. Pending transactions are skipped.
        """
        access_url = credential.reveal() if hasattr(credential, "reveal") else credential
        value, parts, base, token = self._base(access_url)
        redactions = [*redaction_values(value), *redaction_values(access_url), base, token]
        windows = _date_windows(since, until)
        keyed = {}
        for start_iso, end_iso in windows:
            params = {"version": "2", "start-date": _epoch_start(start_iso)}
            if end_iso is not None:
                params["end-date"] = _epoch_start(end_iso)
            url = f"{base}/accounts?{urlencode(params)}"
            request = urllib.request.Request(url, headers={
                "Authorization": f"Basic {token}", "Accept": "application/json", "User-Agent": "Aera"})
            raw = self._open_with_retries(request)
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise SimpleFinMalformedError("SimpleFIN response was not valid JSON. Nothing was saved.") from None
            self._check_errors(body, *redactions)
            for account_id, raw_id, tx in self._account_transactions(body, *redactions):
                key = (account_id, raw_id)
                if key in keyed:
                    if keyed[key] != tx:
                        raise SimpleFinMalformedError(
                            "SimpleFIN returned two different transactions with the same id. Nothing was saved.")
                    continue
                keyed[key] = tx
        counts = Counter(raw_id for (_account_id, raw_id) in keyed)
        used = set()
        out = []
        for (account_id, raw_id), tx in keyed.items():
            # Transaction ids are unique only within an account. Prefix both if two accounts share one.
            provider_id = f"{account_id}:{raw_id}" if counts[raw_id] > 1 else raw_id
            if provider_id in used:
                raise SimpleFinMalformedError("SimpleFIN returned conflicting transaction ids. Nothing was saved.")
            used.add(provider_id)
            out.append(FeedTransaction(provider_id, tx.date, tx.amount, tx.description))
        return tuple(out)

    def _check_errors(self, body, *redactions):
        if not isinstance(body, dict) or not isinstance(body.get("accounts", []), list):
            raise SimpleFinMalformedError("SimpleFIN response has an unexpected shape. Nothing was saved.")
        problems = []
        auth_problem = False
        errlist = body.get("errlist")
        if errlist is not None:
            if not isinstance(errlist, list):
                raise SimpleFinMalformedError("SimpleFIN response has an unexpected shape. Nothing was saved.")
            for item in errlist:
                if not isinstance(item, dict):
                    raise SimpleFinMalformedError("SimpleFIN response has an unexpected shape. Nothing was saved.")
                code = sanitize_text(item.get("code", ""), *redactions, limit=40)
                message = sanitize_text(item.get("msg", ""), *redactions)
                if code.split(".")[:2] in (["gen", "auth"], ["con", "auth"]):
                    auth_problem = True
                label = f"{code}: {message}" if code and message else (message or code)
                if label:
                    problems.append(label)
        legacy = body.get("errors")
        if legacy is not None:
            if not isinstance(legacy, list):
                raise SimpleFinMalformedError("SimpleFIN response has an unexpected shape. Nothing was saved.")
            for item in legacy:
                text = sanitize_text(item, *redactions)
                if text:
                    problems.append(text)
        if problems:
            displayed = "; ".join(problems)[:600]
            if auth_problem:
                raise SimpleFinAuthError("SimpleFIN reported: " + displayed + ". Re-link the bank connection "
                                         "with a new setup token. Nothing was saved.")
            raise SimpleFinProviderError("SimpleFIN reported: " + displayed + ". Nothing was saved.")

    def _account_transactions(self, body, *redactions):
        out = []
        seen_accounts = set()
        for account in body.get("accounts", []):
            if not isinstance(account, dict):
                raise SimpleFinMalformedError("SimpleFIN account has an unexpected shape. Nothing was saved.")
            raw_account = account.get("id")
            if raw_account is None or isinstance(raw_account, bool) or not str(raw_account).strip():
                raise SimpleFinMalformedError("SimpleFIN account is missing an id. Nothing was saved.")
            account_id = str(raw_account).strip()
            if account_id in seen_accounts:
                raise SimpleFinMalformedError("SimpleFIN returned a duplicate account id. Nothing was saved.")
            seen_accounts.add(account_id)
            transactions = account.get("transactions", [])
            if transactions is None:
                transactions = []
            if not isinstance(transactions, list):
                raise SimpleFinMalformedError("SimpleFIN account has an unexpected shape. Nothing was saved.")
            local_ids = set()
            for tx in transactions:
                if not isinstance(tx, dict) or tx.get("id") is None or isinstance(tx.get("id"), bool) \
                        or not str(tx["id"]).strip():
                    raise SimpleFinMalformedError("SimpleFIN transaction is missing id or date. Nothing was saved.")
                raw_id = str(tx["id"]).strip()
                if raw_id in local_ids:
                    raise SimpleFinMalformedError("SimpleFIN returned a duplicate transaction id. Nothing was saved.")
                local_ids.add(raw_id)
                if tx.get("pending"):
                    continue  # pending items may still change; they are not imported
                if "posted" not in tx:
                    raise SimpleFinMalformedError("SimpleFIN transaction is missing id or date. Nothing was saved.")
                try:
                    amount = Decimal(str(tx["amount"])) if "amount" in tx else None
                except InvalidOperation:
                    amount = None
                if amount is None or not amount.is_finite():
                    raise SimpleFinMalformedError("SimpleFIN transaction has no valid amount. "
                                                  "Nothing was saved.")
                posted = tx["posted"]
                if isinstance(posted, bool) or not isinstance(posted, (int, str)):
                    raise SimpleFinMalformedError("SimpleFIN transaction has an invalid date. "
                                                  "Nothing was saved.")
                try:
                    posted_day = datetime.fromtimestamp(int(posted), tz=timezone.utc).date().isoformat()
                except (TypeError, ValueError, OverflowError, OSError):
                    raise SimpleFinMalformedError("SimpleFIN transaction has an invalid date. "
                                                  "Nothing was saved.") from None
                description = sanitize_text(tx.get("description", ""), *redactions, limit=1000)
                out.append((account_id, raw_id, FeedTransaction(raw_id, posted_day, amount, description)))
        return out


def claim_setup_token(setup_token, *, adapter=None):
    """Claim a one-time SimpleFIN setup token and return the access URL without saving it."""
    return (adapter or SimpleFinAdapter()).claim(setup_token)


class PlaidFeed:
    """Plaid is not implemented. It fails closed rather than pretending to sync."""
    name = "plaid"

    def fetch(self, credential, since, until=None):
        raise NotImplementedError("Plaid sync is not implemented; pending live verification")
