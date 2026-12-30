"""Optional local LLM adapter for Ollama.

Aera is local-first: the LLM is optional. This module provides a thin HTTP client
that turns an Ollama model into the callable expected by ``aera.bank_categorization.Categorizer``.

Nothing here is required for categorisation to work; when Ollama is unavailable the
deterministic keyword matcher is used instead.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
import urllib.error
from typing import Any, Callable, List, Optional


def _open(request, timeout):
    """Like urlopen, but a model server on this computer is never reached through a system proxy, which
    would leave the screen waiting for the whole timeout when nothing is listening."""
    url = request if isinstance(request, str) else request.full_url
    if urllib.parse.urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


class OllamaUnavailable(RuntimeError):
    pass


def make_categorizer_llm(
    *, base_url: str = "http://127.0.0.1:11434", model: str = "llama3.2",
    timeout: float = 30.0,
) -> Callable[[str, List[dict]], Any]:
    """Return a callable suitable for ``Categorizer(llm=...)``.

    The callable sends the transaction list to Ollama and parses a JSON array of
    ``{index, account_id, confidence, reason, question}`` records. On any failure
    it returns ``None`` so the caller falls back to the deterministic matcher.
    """

    def llm(prompt: str, lines: List[dict]) -> Optional[List[dict]]:
        body = {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(lines)},
            ],
        }
        try:
            request = urllib.request.Request(
                base_url.rstrip("/") + "/api/chat",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _open(request, timeout=timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None
        content = (raw.get("message") or {}).get("content") if isinstance(raw, dict) else None
        if not isinstance(content, str):
            return None
        try:
            parsed = json.loads(content)
        except ValueError:
            return None
        if isinstance(parsed, dict):
            # Accept {"suggestions": [...]} or {"results": [...]} wrappers.
            for key in ("suggestions", "results", "items", "lines"):
                if isinstance(parsed.get(key), list):
                    parsed = parsed[key]
                    break
        if not isinstance(parsed, list):
            return None
        return parsed

    return llm


def make_chat_llm(*, base_url: str = "http://127.0.0.1:11434", model: str = "llama3.2",
                  timeout: float = 30.0) -> Callable[[str, List[dict]], Optional[str]]:
    """Return a chat callable (system prompt, messages) -> reply text, or None on any failure."""
    def llm(prompt: str, messages: List[dict]) -> Optional[str]:
        body = {"model": model, "stream": False,
                "messages": [{"role": "system", "content": prompt}]}
        if isinstance(messages, list):
            for item in messages:
                if isinstance(item, dict):
                    body["messages"].append({"role": "user", "content": json.dumps(item, default=str)})
        try:
            request = urllib.request.Request(
                base_url.rstrip("/") + "/api/chat", data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with _open(request, timeout=timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None
        content = (raw.get("message") or {}).get("content") if isinstance(raw, dict) else None
        return content.strip() if isinstance(content, str) and content.strip() else None

    return llm


def ollama_available(base_url: str = "http://127.0.0.1:11434", timeout: float = 3.0) -> bool:
    try:
        with _open(base_url.rstrip("/") + "/api/tags", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def installed_models(base_url: str = "http://127.0.0.1:11434", timeout: float = 5.0, opener=None) -> List[str]:
    """Names of the models the Ollama server has (its /api/tags list). Raises ValueError when it can't be reached."""
    import json
    opener = opener or _open
    try:
        with opener(base_url.rstrip("/") + "/api/tags", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as error:
        raise ValueError(f"The model server at {base_url} can't be reached ({error.__class__.__name__}).") from None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise ValueError("The server answered, but not with a list of models; is it an Ollama server?")
    return sorted(str(m.get("name", "")) for m in models if isinstance(m, dict) and m.get("name"))


def check_setup(base_url: str, model: str, *, opener=None) -> str:
    """One sentence on whether the server answers and has the chosen model."""
    names = installed_models(base_url, opener=opener)
    if not names:
        return f"The server answers but has no models. Install one there, for example: ollama pull {model}"
    if model in names or f"{model}:latest" in names:
        return f"Ready: the server has {model}."
    return (f"The server doesn't have {model}. It has: {', '.join(names)}. Choose one of those, or install it "
            f"there with: ollama pull {model}")
