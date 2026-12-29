"""Optional LLM provider layer for Aera.

Aera works without AI.  When a model is configured, this module talks to either:

* **ollama** - a local Ollama server (``/api/chat`` and ``/api/tags``); or
* **openai** - an OpenAI-compatible chat-completions gateway (``/v1/chat/completions``
  and ``/v1/models``).  This covers OpenAI, LM Studio, OpenRouter, vLLM and an
  Atlas/Atlantis-compatible gateway.  Set ``AERA_LLM_PROVIDER=openai`` (or
  ``atlas``) when the URL does not itself end in ``/v1``.

Configuration order for a company screen is: the company's saved
``{url, model}`` setting, then environment variables.  Environment variables:

``AERA_LLM_PROVIDER``
    ``ollama``, ``openai`` (aliases: ``atlas``, ``openai-compatible``,
    ``lmstudio``, ``openrouter``) or ``auto``.
``AERA_LLM_URL`` / ``AERA_LLM_MODEL``
    Model server base URL and model name.  Older names ``AERA_OLLAMA_URL`` /
    ``AERA_OLLAMA_MODEL`` and ``AERA_OPENAI_BASE_URL`` / ``AERA_OPENAI_MODEL``
    are also read.  ``AERA_ATLAS_URL`` / ``AERA_ATLAS_MODEL`` are aliases.
``AERA_LLM_API_KEY``
    API key for an OpenAI-compatible gateway.  ``AERA_OPENAI_API_KEY`` and
    ``AERA_ATLAS_API_KEY`` are aliases.  Keys are never written to the company
    file or to logs.
``AERA_LLM_CREDENTIALS``
    Path of the separate owner-only credential file used when no environment
    key is set.  The default is ``%APPDATA%/Aera/llm-credentials.json`` on
    Windows, ``~/Library/Application Support/Aera/llm-credentials.json`` on
    macOS, and ``${XDG_CONFIG_HOME:-~/.config}/aera/llm-credentials.json`` on
    Linux.

Every call has a timeout and returns only text or parsed JSON.  The LLM is
never allowed to post or approve anything; callers turn its output into review
proposals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import urlparse
import urllib.error
import urllib.request

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "llama3.2"
DEFAULT_TIMEOUT = 30.0
MAX_RESPONSE_BYTES = 16 * 1024 * 1024

PROVIDER_ALIASES = {
    "ollama": "ollama",
    "openai": "openai",
    "openai-compatible": "openai",
    "openai_compatible": "openai",
    "openai-compatible-gateway": "openai",
    "atlas": "openai",
    "atlantis": "openai",
    "lmstudio": "openai",
    "lm-studio": "openai",
    "openrouter": "openai",
    "auto": "auto",
}
_OPENAI_HOSTS = frozenset({
    "api.openai.com", "openrouter.ai", "api.openrouter.ai", "api.groq.com",
    "api.together.xyz", "api.mistral.ai", "api.deepseek.com",
})


class LLMProviderError(RuntimeError):
    """A model-server call failed.  The message never contains a secret."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class LLMConfig:
    """Resolved non-secret settings plus a key kept out of repr/str."""

    provider: str = "auto"
    url: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)
    timeout: float = DEFAULT_TIMEOUT
    json_mode: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.url.strip() and self.model.strip())

    def public(self) -> Dict[str, Any]:
        """Safe to show in a screen or API response; never includes the key."""
        provider = normalize_provider(self.provider)
        if provider == "auto" and self.url:
            provider = _provider_hint(self.url) or "auto"
        return {
            "provider": provider,
            "url": self.url,
            "model": self.model,
            "api_key_set": bool(self.api_key),
            "configured": self.configured,
        }


# ---------------------------------------------------------------------------
# Configuration and credentials


def normalize_provider(value: Any) -> str:
    text = str(value or "auto").strip().lower()
    if text not in PROVIDER_ALIASES:
        raise LLMProviderError(
            f"Unknown LLM provider {value!r}. Use ollama, openai (or atlas) or auto."
        )
    return PROVIDER_ALIASES[text]


def _provider_hint(url: str) -> Optional[str]:
    """Provider clearly implied by a URL, or None when the URL is ambiguous."""
    if not url:
        return None
    parsed = urlparse(url)
    path = parsed.path.rstrip("/").lower()
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        port = None
    if (path.endswith("/v1") or "/v1/" in path or path.endswith("/chat/completions")
            or path.endswith("/models")):
        return "openai"
    if host in _OPENAI_HOSTS or host.endswith(".openai.azure.com"):
        return "openai"
    if host in ("localhost", "127.0.0.1", "::1") and port == 1234:
        return "openai"
    if port == 11434:
        return "ollama"
    return None


def infer_provider(url: str, provider: str = "auto") -> str:
    """Choose a provider.  Explicit values win; otherwise common URL shapes decide."""
    chosen = normalize_provider(provider)
    if chosen != "auto":
        return chosen
    return _provider_hint(url) or "ollama"


def validate_url(url: str) -> str:
    text = str(url or "").strip().rstrip("/")
    parsed = urlparse(text)
    if parsed.username is not None or parsed.password is not None:
        raise LLMProviderError("Put credentials in the API key field, not in the server address.")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise LLMProviderError("Enter an http or https model-server address.")
    return text


def credential_path(environ: Optional[Dict[str, str]] = None) -> Path:
    env = os.environ if environ is None else environ
    explicit = (env.get("AERA_LLM_CREDENTIALS") or env.get("AERA_AI_CREDENTIALS") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    if os.name == "nt":
        base = Path(env.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(env.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "aera" / "llm-credentials.json"


def _credential_key(url: str) -> str:
    return hashlib.sha256(validate_url(url).encode("utf-8")).hexdigest()


def _check_private_file(path: Path) -> None:
    """Refuse a POSIX credential file other users can read.  Windows ACLs are not checked."""
    if os.name == "nt" or not path.exists():
        return
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise LLMProviderError(
            "The LLM credential file is readable by other users. Set its permissions to 0600 or remove it."
        )


def _read_credentials(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"version": 1, "keys": {}}
    _check_private_file(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise LLMProviderError(f"The LLM credential file cannot be read ({error.__class__.__name__}).") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), dict):
        raise LLMProviderError("The LLM credential file has an unexpected layout.")
    return payload


def _write_credentials(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.name != "nt":
            os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, temporary = tempfile.mkstemp(prefix=".llm-credentials-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        if os.name != "nt":
            os.chmod(path, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_api_key(url: str, key: str, *, path: Optional[Path] = None,
                 environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Save one API key in the separate owner-only credential file.

    The key is stored under a hash of its server URL; the company file never
    receives it.  Returns public status only.
    """
    clean_url = validate_url(url)
    clean_key = str(key or "").strip()
    if not clean_key or any(ch.isspace() for ch in clean_key) or any(ord(ch) < 32 for ch in clean_key):
        raise LLMProviderError("The API key is empty or has invalid characters.")
    target = Path(path) if path is not None else credential_path(environ)
    payload = _read_credentials(target)
    file_key = _credential_key(clean_url)
    payload["keys"][file_key] = {
        "host": urlparse(clean_url).netloc.split("@")[-1],
        "key": clean_key,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    payload["version"] = 1
    _write_credentials(target, payload)
    return {"stored": True, "path": str(target), "host": urlparse(clean_url).hostname or ""}


def load_api_key(url: str, *, path: Optional[Path] = None,
                 environ: Optional[Dict[str, str]] = None) -> str:
    target = Path(path) if path is not None else credential_path(environ)
    payload = _read_credentials(target)
    entry = payload["keys"].get(_credential_key(url))
    if not isinstance(entry, dict) or not isinstance(entry.get("key"), str):
        return ""
    return entry["key"]


def delete_api_key(url: str, *, path: Optional[Path] = None,
                   environ: Optional[Dict[str, str]] = None) -> bool:
    target = Path(path) if path is not None else credential_path(environ)
    if not target.exists():
        return False
    payload = _read_credentials(target)
    removed = payload["keys"].pop(_credential_key(url), None) is not None
    if removed:
        _write_credentials(target, payload)
    return removed


def credential_status(url: str, *, path: Optional[Path] = None,
                      environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Whether a key is stored for this URL.  Never returns the key."""
    target = Path(path) if path is not None else credential_path(environ)
    try:
        key = load_api_key(url, path=target, environ=environ)
    except LLMProviderError:
        return {"stored": False, "path": str(target), "host": urlparse(str(url)).hostname or "",
                "error": "credential file unreadable or permissions too open"}
    return {"stored": bool(key), "path": str(target), "host": urlparse(str(url)).hostname or ""}


def _resolve_api_key(url: str, provider: str, environ: Dict[str, str],
                     store_path: Optional[Path] = None) -> str:
    if not url:
        return ""
    names = ["AERA_LLM_API_KEY"]
    if provider == "openai":
        names += ["AERA_OPENAI_API_KEY", "AERA_ATLAS_API_KEY", "ATLAS_API_KEY"]
    for name in names:
        value = str(environ.get(name, "") or "").strip()
        if value:
            return value
    return load_api_key(url, path=store_path, environ=environ)


def _first_env(environ: Dict[str, str], *names: str) -> str:
    for name in names:
        value = str(environ.get(name, "") or "").strip()
        if value:
            return value
    return ""


def provider_config(server: Optional[Dict[str, Any]] = None, *, environ: Optional[Dict[str, str]] = None,
                    store_path: Optional[Path] = None, timeout: Optional[float] = None) -> LLMConfig:
    """Resolve the company setting, then environment, into one config.

    ``server`` is the company's ``{url, model}`` (optional ``provider``).  The
    API key is read from the environment or the separate credential file; a
    value in ``server`` is ignored so a company file can never carry a key.
    """
    env = dict(os.environ if environ is None else environ)
    saved = server if isinstance(server, dict) else {}
    saved_url = str(saved.get("url", "") or "").strip()
    url = saved_url or _first_env(env, "AERA_LLM_URL", "AERA_OLLAMA_URL", "AERA_OPENAI_BASE_URL",
                                  "AERA_ATLAS_URL")
    model = str(saved.get("model", "") or "").strip()
    if not model:
        model = _first_env(env, "AERA_LLM_MODEL", "AERA_OLLAMA_MODEL", "AERA_OPENAI_MODEL",
                           "AERA_ATLAS_MODEL")
    saved_provider = str(saved.get("provider") or "").strip()
    env_provider = str(env.get("AERA_LLM_PROVIDER") or "").strip()
    if saved_provider:
        provider = normalize_provider(saved_provider)
    elif saved_url:
        # The saved company setting wins over the environment; the environment
        # provider only resolves an otherwise ambiguous saved URL.
        hint = _provider_hint(saved_url)
        provider = hint if hint is not None else normalize_provider(env_provider or "auto")
    else:
        provider = normalize_provider(env_provider or "auto")
    if url:
        url = validate_url(url)
        if not model:
            model = DEFAULT_MODEL
        if provider == "auto":
            provider = _provider_hint(url) or "auto"
        api_key = _resolve_api_key(url, provider, env, store_path)
    else:
        api_key = ""
    seconds = float(timeout if timeout is not None else env.get("AERA_LLM_TIMEOUT", DEFAULT_TIMEOUT))
    if not (1 <= seconds <= 600):
        raise LLMProviderError("The model-server timeout must be between 1 and 600 seconds.")
    return LLMConfig(provider=provider, url=url, model=model, api_key=api_key,
                     timeout=seconds, json_mode=env.get("AERA_LLM_JSON_MODE", "") == "1")


def server_from_provider_config(config: LLMConfig) -> tuple:
    """Compatibility helper for legacy (url, model) callers."""
    return (config.url or None, config.model or None)


# ---------------------------------------------------------------------------
# HTTP transport and redaction


def redact(text: Any, secrets: Iterable[str] = ()) -> str:
    """Remove API keys, URL passwords and bearer tokens from a message."""
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(str(secret), "***")
    result = re.sub(r"(https?://)[^/\s:@]+:[^/\s@]+@", r"\1***@", result)
    result = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1***", result)
    result = re.sub(r"(?i)(api[_-]?key[\"'\s:=]+)[^\s,\"'}]+", r"\1***", result)
    return result


def _error_detail(error: urllib.error.HTTPError, secrets: Iterable[str]) -> str:
    try:
        raw = error.read(4096)
    except Exception:
        return ""
    if not raw:
        return ""
    try:
        decoded = raw.decode("utf-8", "replace")
        data = json.loads(decoded)
    except ValueError:
        data = None
    if isinstance(data, dict):
        detail = data.get("error")
        if isinstance(detail, dict):
            detail = detail.get("message") or detail.get("code")
        detail = detail or data.get("message") or data.get("detail")
        if isinstance(detail, str) and detail.strip():
            return redact(detail.strip()[:240], secrets)
    return redact(" ".join(raw.decode("utf-8", "replace").split())[:200], secrets)


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to the same scheme, host and port; never forward a key off-origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urlparse(req.full_url)
        new = urlparse(newurl)
        try:
            old_port = old.port or {"https": 443, "http": 80}.get(old.scheme)
            new_port = new.port or {"https": 443, "http": 80}.get(new.scheme)
            same = ((new.scheme.lower(), (new.hostname or "").lower(), new_port)
                    == (old.scheme.lower(), (old.hostname or "").lower(), old_port))
        except ValueError:
            same = False
        if new.username is not None or new.password is not None:
            same = False
        if not same:
            raise LLMProviderError(
                "The model server redirected to another host or an insecure address. "
                "The redirect was not followed.", status=code)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_MODEL_OPENER = urllib.request.build_opener(_SameOriginRedirect())


def _request_json(method: str, url: str, *, payload: Optional[Dict[str, Any]] = None,
                  headers: Optional[Dict[str, str]] = None, timeout: float,
                  opener: Optional[Callable[..., Any]] = None,
                  secrets: Iterable[str] = ()) -> Any:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request_headers = {"Accept": "application/json"}
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    open_url = opener or _MODEL_OPENER.open
    secret_values = [s for s in secrets if s]
    try:
        with open_url(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            status = getattr(response, "status", None) or getattr(response, "getcode", lambda: None)()
    except urllib.error.HTTPError as error:
        detail = _error_detail(error, secret_values)
        suffix = f": {detail}" if detail else ""
        raise LLMProviderError(redact(f"Model server returned HTTP {error.code}{suffix}.",
                                     secret_values), status=error.code) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise LLMProviderError(
            f"Model server can't be reached ({error.__class__.__name__})."
        ) from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise LLMProviderError("The model server reply is too large.")
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, ValueError):
        raise LLMProviderError("The model server returned invalid JSON.") from None
    if status is not None and not (200 <= int(status) < 300):
        raise LLMProviderError(f"Model server returned HTTP {status}.", status=int(status))
    return parsed


# ---------------------------------------------------------------------------
# Provider endpoints


def _ollama_url(url: str, suffix: str) -> str:
    base = validate_url(url)
    if base.endswith("/api/chat") or base.endswith("/api/tags"):
        base = base.rsplit("/api/", 1)[0]
    elif base.endswith("/api"):
        base = base[:-4]
    return base + suffix


def _openai_root(url: str) -> str:
    base = validate_url(url)
    if base.lower().endswith("/chat/completions"):
        return base[:-len("/chat/completions")]
    if base.lower().endswith("/models"):
        return base[:-len("/models")]
    return base


def _openai_url(url: str, suffix: str) -> str:
    root = _openai_root(url)
    if root.lower().endswith("/v1"):
        return root + suffix
    return root + "/v1" + suffix


def _auth_headers(api_key: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _model_names(payload: Any, provider: str) -> List[str]:
    if provider == "ollama":
        models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            raise LLMProviderError("The server answered, but not with a list of models; is it an Ollama server?")
        return sorted(str(m.get("name", "")) for m in models if isinstance(m, dict) and m.get("name"))
    data = None
    if isinstance(payload, dict):
        data = payload.get("data")
        if data is None:
            data = payload.get("models")
    if not isinstance(data, list):
        raise LLMProviderError("The server answered, but not with a list of models.")
    names: List[str] = []
    for item in data:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if name:
                names.append(str(name))
        elif isinstance(item, str):
            names.append(item)
    return sorted(names)


def _list_models_one(config: LLMConfig, provider: str, opener=None) -> List[str]:
    if provider == "ollama":
        url = _ollama_url(config.url, "/api/tags")
        payload = _request_json("GET", url, timeout=config.timeout, opener=opener,
                                secrets=(config.api_key,))
    else:
        url = _openai_url(config.url, "/models")
        payload = _request_json("GET", url, headers=_auth_headers(config.api_key),
                                timeout=config.timeout, opener=opener, secrets=(config.api_key,))
    return _model_names(payload, provider)


def list_models(config: LLMConfig, *, opener=None) -> List[str]:
    """Names of models the configured server offers.  Raises LLMProviderError."""
    if not config.url:
        raise LLMProviderError("No model server is set.")
    providers = _candidates(config)
    last: Optional[LLMProviderError] = None
    for provider in providers:
        try:
            return _list_models_one(config, provider, opener)
        except LLMProviderError as error:
            last = error
    assert last is not None
    raise last


def check_setup(config: LLMConfig, *, opener=None) -> str:
    """One sentence on whether the server answers and has the chosen model."""
    if not config.url:
        raise ValueError("No model server is set.")
    try:
        names = list_models(config, opener=opener)
    except LLMProviderError as error:
        provider = infer_provider(config.url, config.provider)
        message = str(error)
        if "can't be reached" in message or "Invalid URL" in message:
            raise ValueError(f"The model server at {config.url} can't be reached. Check that it is running.") from None
        raise ValueError(message) from None
    if not names:
        return f"The server answers but has no models. Install one there, for example: ollama pull {config.model}"
    if config.model in names or f"{config.model}:latest" in names:
        return f"Ready: the server has {config.model}."
    return (f"The server doesn't have {config.model}. It has: {', '.join(names)}. Choose one of those, or install it "
            f"there with: ollama pull {config.model}")


def _candidates(config: LLMConfig) -> List[str]:
    chosen = normalize_provider(config.provider)
    if chosen != "auto":
        return [chosen]
    hint = _provider_hint(config.url)
    if hint is not None:
        return [hint]
    # An ambiguous URL is tried as local Ollama first, then as an
    # OpenAI-compatible gateway.  Set AERA_LLM_PROVIDER to skip the probe.
    return ["ollama", "openai"]


def _messages_for(prompt: str, messages: Optional[List[Any]]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if prompt:
        out.append({"role": "system", "content": str(prompt)})
    for item in messages or []:
        if isinstance(item, dict) and item.get("role") in ("system", "user", "assistant", "tool") \
                and isinstance(item.get("content"), (str, list, dict)):
            content = item["content"]
            if not isinstance(content, str):
                content = json.dumps(content, default=str)
            out.append({"role": str(item["role"]), "content": content})
        else:
            out.append({"role": "user", "content": json.dumps(item, default=str)})
    return out


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(parts).strip()
    return ""


def _chat_ollama(config: LLMConfig, prompt: str, messages: List[Any], *, json_mode: bool,
                 opener=None) -> str:
    body: Dict[str, Any] = {
        "model": config.model,
        "stream": False,
        "messages": _messages_for(prompt, messages),
    }
    if json_mode:
        body["format"] = "json"
    payload = _request_json("POST", _ollama_url(config.url, "/api/chat"), payload=body,
                            timeout=config.timeout, opener=opener, secrets=(config.api_key,))
    content = (payload.get("message") or {}).get("content") if isinstance(payload, dict) else None
    text = _text_from_content(content)
    if not text:
        raise LLMProviderError("Model server returned an empty reply.")
    return text


def _chat_openai(config: LLMConfig, prompt: str, messages: List[Any], *, json_mode: bool,
                 opener=None) -> str:
    body: Dict[str, Any] = {
        "model": config.model,
        "stream": False,
        "messages": _messages_for(prompt, messages),
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    url = _openai_url(config.url, "/chat/completions")
    headers = _auth_headers(config.api_key)
    try:
        payload = _request_json("POST", url, payload=body, headers=headers, timeout=config.timeout,
                                opener=opener, secrets=(config.api_key,))
    except LLMProviderError as error:
        # Some OpenAI-compatible gateways reject response_format; retry without it once.
        if json_mode and error.status == 400:
            body.pop("response_format", None)
            payload = _request_json("POST", url, payload=body, headers=headers, timeout=config.timeout,
                                    opener=opener, secrets=(config.api_key,))
        else:
            raise
    content = None
    if isinstance(payload, dict):
        choices = payload.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message") or {}
            if isinstance(message, dict):
                content = message.get("content")
            if content is None:
                content = choices[0].get("text")
    text = _text_from_content(content)
    if not text:
        raise LLMProviderError("Model server returned an empty reply.")
    return text


def chat(config: LLMConfig, system_prompt: str = "", messages: Optional[List[Any]] = None, *,
         json_mode: Optional[bool] = None, opener=None, timeout: Optional[float] = None) -> str:
    """Send one chat request and return the reply text.  Raises LLMProviderError."""
    if not config.configured:
        raise LLMProviderError("No model server is set.")
    effective = LLMConfig(provider=config.provider, url=config.url, model=config.model,
                          api_key=config.api_key, timeout=float(timeout if timeout is not None else config.timeout),
                          json_mode=config.json_mode)
    want_json = effective.json_mode if json_mode is None else bool(json_mode)
    last: Optional[LLMProviderError] = None
    for provider in _candidates(effective):
        try:
            if provider == "ollama":
                return _chat_ollama(effective, system_prompt, list(messages or []), json_mode=want_json,
                                    opener=opener)
            return _chat_openai(effective, system_prompt, list(messages or []), json_mode=want_json,
                                opener=opener)
        except LLMProviderError as error:
            last = error
    assert last is not None
    raise last


_JSON_WRAPPERS = ("suggestions", "results", "items", "lines", "proposals", "data")


def extract_json(text: Any) -> Any:
    """Parse JSON from plain text, a fenced block, or prose around one JSON value."""
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    candidates = [raw]
    for match in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", raw, re.DOTALL):
        candidates.append(match.group(1).strip())
    decoder = json.JSONDecoder()
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            return _unwrap_json(parsed)
        except ValueError:
            pass
        for index, ch in enumerate(candidate):
            if ch in "[{":
                try:
                    parsed, _end = decoder.raw_decode(candidate[index:])
                    return _unwrap_json(parsed)
                except ValueError:
                    continue
    return None


def _unwrap_json(parsed: Any) -> Any:
    if isinstance(parsed, dict):
        for key in _JSON_WRAPPERS:
            if isinstance(parsed.get(key), list):
                return parsed[key]
    return parsed


def make_chat_llm(config: Optional[LLMConfig] = None, *, opener=None,
                  timeout: Optional[float] = None) -> Callable[[str, List[dict]], Optional[str]]:
    """Return a ``(system_prompt, messages) -> reply text or None`` callable."""
    resolved = config or LLMConfig()

    def llm(system: str, messages: List[dict]) -> Optional[str]:
        try:
            texts = []
            for item in messages or []:
                if isinstance(item, dict) and item.get("role") in ("system", "user", "assistant") \
                        and "content" in item:
                    texts.append(item)
                else:
                    texts.append(item)
            return chat(resolved, system, texts, opener=opener,
                        timeout=timeout if timeout is not None else resolved.timeout)
        except Exception:
            return None

    return llm


def make_json_llm(config: Optional[LLMConfig] = None, *, opener=None,
                  timeout: Optional[float] = None) -> Callable[[str, List[dict]], Any]:
    """Return a ``(prompt, items) -> parsed JSON or None`` callable for proposals."""
    resolved = config or LLMConfig()

    def llm(prompt: str, items: List[dict]) -> Any:
        try:
            text = chat(resolved, prompt, [items], json_mode=True, opener=opener,
                        timeout=timeout if timeout is not None else resolved.timeout)
        except Exception:
            return None
        return extract_json(text)

    return llm
