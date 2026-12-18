"""SimpleFIN bank-feed adapter over the public SimpleFIN Bridge protocol, plus a Plaid stub.

The credential holds an access URL of the form https://user:secret@host/path. The secret is sent
only in the HTTP Basic header to that host. It never appears in logs, errors or repr. Plain HTTP
is refused except for loopback hosts when a test explicitly enables it.
"""
import base64
import json
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit

from aera.feeds import FeedError, FeedTransaction

_LOOPBACK = frozenset({"127.0.0.1", "localhost"})
_TIMEOUT_SECONDS = 20


class SimpleFinNetworkError(FeedError):
    """The service could not be reached (DNS, connection, timeout)."""


class SimpleFinAuthError(FeedError):
    """The access URL's credentials were rejected (HTTP 401 or 403). Re-link the bank connection."""


class SimpleFinRateLimitError(FeedError):
    """The service refused for rate limiting (HTTP 429). Try again later."""


class SimpleFinMalformedError(FeedError):
    """The service answered, but the response was not the documented SimpleFIN shape."""


class SimpleFinProviderError(FeedError):
    """The service answered with a provider error or an unexpected HTTP status."""


def _epoch_start(since):
    try:
        day = date.fromisoformat(since)
    except (TypeError, ValueError):
        raise FeedError("since must be an ISO date") from None
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


class SimpleFinAdapter:
    name = "simplefin"

    def __init__(self, allow_local_http=False):
        self._allow_local_http = allow_local_http

    def __repr__(self):
        return "<SimpleFinAdapter secret=hidden>"

    __str__ = __repr__

    def _base(self, access_url):
        parts = urlsplit(access_url)
        if not parts.username or not parts.password or not parts.hostname:
            raise FeedError("access URL must include the consented credentials and host")
        local = parts.hostname in _LOOPBACK and self._allow_local_http
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            raise FeedError("SimpleFIN access URLs must use https")
        netloc = parts.hostname + (f":{parts.port}" if parts.port else "")
        base = urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))
        token = base64.b64encode(f"{parts.username}:{parts.password}".encode("utf-8")).decode("ascii")
        return base, token

    def fetch(self, credential, since):
        base, token = self._base(credential.reveal())
        url = f"{base}/accounts?start-date={_epoch_start(since)}"
        request = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise SimpleFinAuthError("SimpleFIN rejected the access URL (bad or revoked credentials, "
                                         f"HTTP {error.code}). Nothing was saved.") from None
            if error.code == 429:
                raise SimpleFinRateLimitError("SimpleFIN rate limit reached (HTTP 429). Try again later. "
                                              "Nothing was saved.") from None
            raise SimpleFinProviderError(f"SimpleFIN returned HTTP {error.code}. Nothing was saved.") from None
        except (urllib.error.URLError, OSError):
            raise SimpleFinNetworkError("Could not reach SimpleFIN. Check the connection and try again. "
                                        "Nothing was saved.") from None
        try:
            body = json.loads(raw)
        except ValueError:
            raise SimpleFinMalformedError("SimpleFIN response was not valid JSON. Nothing was saved.") from None
        if not isinstance(body, dict) or not isinstance(body.get("accounts", []), list):
            raise SimpleFinMalformedError("SimpleFIN response has an unexpected shape. Nothing was saved.")
        if body.get("errors"):
            raise SimpleFinProviderError("SimpleFIN reported: " + "; ".join(str(e) for e in body["errors"])
                                         + ". Nothing was saved.")
        out = []
        for account in body.get("accounts", []):
            if not isinstance(account, dict) or not isinstance(account.get("transactions", []), list):
                raise SimpleFinMalformedError("SimpleFIN account has an unexpected shape. Nothing was saved.")
            for tx in account.get("transactions", []):
                if not isinstance(tx, dict) or "id" not in tx or "posted" not in tx:
                    raise SimpleFinMalformedError("SimpleFIN transaction is missing id or date. Nothing was saved.")
                if tx.get("pending"):
                    continue  # pending items may still change; they are not imported
                try:
                    amount = Decimal(str(tx["amount"]))
                except (KeyError, InvalidOperation):
                    raise SimpleFinMalformedError("SimpleFIN transaction has no valid amount. "
                                                  "Nothing was saved.") from None
                try:
                    posted = datetime.fromtimestamp(int(tx["posted"]), tz=timezone.utc).date().isoformat()
                except (TypeError, ValueError, OverflowError, OSError):
                    raise SimpleFinMalformedError("SimpleFIN transaction has an invalid date. "
                                                  "Nothing was saved.") from None
                out.append(FeedTransaction(str(tx["id"]), posted, amount, str(tx.get("description", ""))))
        return tuple(out)


class PlaidFeed:
    """Plaid is not implemented. It fails closed rather than pretending to sync."""
    name = "plaid"

    def fetch(self, credential, since):
        raise NotImplementedError("Plaid sync is not implemented; pending live verification")
