"""Optional local LLM adapter for Ollama (and OpenAI-compatible gateways via llm_client).

Aera is local-first: the LLM is optional.  ``make_categorizer_llm`` and
``make_chat_llm`` keep their original Ollama signatures, while
``aera.llm_client`` adds OpenAI/Atlas-compatible endpoints and key handling.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Callable, List, Optional

from aera import llm_client
from aera.llm_client import LLMConfig, LLMProviderError


class OllamaUnavailable(RuntimeError):
    pass


def _provider_is_openai(base_url: str) -> bool:
    environ = dict(os.environ)
    configured = str(environ.get("AERA_LLM_PROVIDER", "") or "").strip()
    if configured:
        try:
            return llm_client.normalize_provider(configured) == "openai"
        except LLMProviderError:
            return False
    return llm_client.infer_provider(base_url, "auto") == "openai"


def _request_opener(url_opener):
    if url_opener is None:
        return None

    def request_opener(request, timeout=None):
        return url_opener(request.full_url, timeout)
    return request_opener


def make_categorizer_llm(
    *, base_url: str = llm_client.DEFAULT_OLLAMA_URL, model: str = llm_client.DEFAULT_MODEL,
    timeout: float = 30.0,
) -> Callable[[str, List[dict]], Any]:
    """Return a callable suitable for ``Categorizer(llm=...)``.

    Sends the transaction list to the configured model and parses a JSON array
    of ``{index, account_id, confidence, reason, question}`` records.  On any
    failure it returns ``None`` so the caller falls back to deterministic rules.
    """
    if _provider_is_openai(base_url):
        try:
            config = llm_client.provider_config({"url": base_url, "model": model}, timeout=timeout)
        except LLMProviderError:
            return lambda _prompt, _lines: None
        return llm_client.make_json_llm(config)
    config = LLMConfig(provider="ollama", url=base_url, model=model, timeout=timeout)
    return llm_client.make_json_llm(config)


def make_chat_llm(*, base_url: str = llm_client.DEFAULT_OLLAMA_URL, model: str = llm_client.DEFAULT_MODEL,
                  timeout: float = 30.0) -> Callable[[str, List[dict]], Optional[str]]:
    """Return a chat callable ``(system prompt, messages) -> reply text`` or None on any failure."""
    if _provider_is_openai(base_url):
        try:
            config = llm_client.provider_config({"url": base_url, "model": model}, timeout=timeout)
        except LLMProviderError:
            return lambda _prompt, _messages: None
        return llm_client.make_chat_llm(config)
    config = LLMConfig(provider="ollama", url=base_url, model=model, timeout=timeout)
    return llm_client.make_chat_llm(config)


def ollama_available(base_url: str = llm_client.DEFAULT_OLLAMA_URL, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/tags", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def installed_models(base_url: str = llm_client.DEFAULT_OLLAMA_URL, timeout: float = 5.0, opener=None) -> List[str]:
    """Names of the models the server has (Ollama's /api/tags or OpenAI's /v1/models).

    Raises ValueError when it can't be reached or does not answer with a model list.
    """
    if _provider_is_openai(base_url):
        try:
            config = llm_client.provider_config({"url": base_url, "model": llm_client.DEFAULT_MODEL}, timeout=timeout)
            return llm_client.list_models(config, opener=_request_opener(opener))
        except LLMProviderError as error:
            raise ValueError(str(error)) from None
    try:
        with (opener or urllib.request.urlopen)(base_url.rstrip("/") + "/api/tags", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as error:
        raise ValueError(f"The model server at {base_url} can't be reached ({error.__class__.__name__}).") from None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise ValueError("The server answered, but not with a list of models; is it an Ollama server?")
    return sorted(str(m.get("name", "")) for m in models if isinstance(m, dict) and m.get("name"))


def check_setup(base_url: str, model: str, *, opener=None) -> str:
    """One sentence on whether the server answers and has the chosen model."""
    if _provider_is_openai(base_url):
        try:
            config = llm_client.provider_config({"url": base_url, "model": model})
            return llm_client.check_setup(config, opener=_request_opener(opener))
        except LLMProviderError as error:
            raise ValueError(str(error)) from None
    names = installed_models(base_url, opener=opener)
    if not names:
        return f"The server answers but has no models. Install one there, for example: ollama pull {model}"
    if model in names or f"{model}:latest" in names:
        return f"Ready: the server has {model}."
    return (f"The server doesn't have {model}. It has: {', '.join(names)}. Choose one of those, or install it "
            f"there with: ollama pull {model}")
