"""Optional AI features wired to the services layer.

Aera stays complete with no AI.  The LLM is optional and local-first (Ollama),
with optional OpenAI-compatible gateways (Atlas/OpenAI/LM Studio/OpenRouter)
through ``aera.llm_client``.  Every output is a proposal for human review;
nothing here posts to the ledger.  When no model is configured, or it fails,
deterministic fallbacks answer instead.
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from aera import llm_client
from aera.bank_categorization import BankLine, Categorizer
from aera.bookkeeper import BookkeeperAssistant
from aera.llm_client import LLMConfig, LLMProviderError


def _legacy_ollama(server=None, environ=None) -> bool:
    """True when the old (url, model) Ollama path should be used unchanged.

    This keeps existing callers and tests that patch ``ollama_client.make_chat_llm``
    working.  Any explicit provider choice, ``/v1`` URL or Atlas alias uses the
    newer provider layer.
    """
    env = os.environ if environ is None else environ
    saved = server if isinstance(server, dict) else {}
    if str(saved.get("provider", "") or "").strip() or str(env.get("AERA_LLM_PROVIDER", "") or "").strip():
        return False
    url = str(saved.get("url", "") or env.get("AERA_LLM_URL", "") or env.get("AERA_OLLAMA_URL", "") or "").strip()
    if not url:
        return True
    return llm_client.infer_provider(url, "auto") == "ollama"


def model_server(server=None):
    """(url, model) to use: the company's saved setting when there is one, else the environment
    (``AERA_LLM_URL``/``AERA_LLM_MODEL``, or the older ``AERA_OLLAMA_*`` / ``AERA_OPENAI_*`` names)."""
    if server and server.get("url"):
        return server["url"], server.get("model") or llm_client.DEFAULT_MODEL
    base_url = (os.environ.get("AERA_LLM_URL", "") or os.environ.get("AERA_OLLAMA_URL", "")
                or os.environ.get("AERA_OPENAI_BASE_URL", "") or os.environ.get("AERA_ATLAS_URL", "")).strip()
    if not base_url:
        return None, None
    model = (os.environ.get("AERA_LLM_MODEL", "") or os.environ.get("AERA_OLLAMA_MODEL", "")
             or os.environ.get("AERA_OPENAI_MODEL", "") or os.environ.get("AERA_ATLAS_MODEL", "")
             or llm_client.DEFAULT_MODEL).strip()
    return base_url, model


def provider_config(server=None, *, environ=None, store_path=None, timeout=None) -> LLMConfig:
    """Resolved provider settings for screens and callers; never exposes the key in ``public()``."""
    return llm_client.provider_config(server, environ=environ, store_path=store_path, timeout=timeout)


def provider_status(server=None) -> Dict[str, Any]:
    """Safe provider status for an API/UI; includes ``api_key_set`` but never the key."""
    try:
        config = provider_config(server)
        return config.public()
    except LLMProviderError as error:
        url, model = model_server(server)
        return {"provider": None, "url": url or "", "model": model or "",
                "api_key_set": False, "configured": bool(url), "error": str(error)}


def check_provider(server=None) -> str:
    """Check the configured provider (Ollama or OpenAI-compatible) and return one sentence."""
    config = provider_config(server)
    if not config.configured:
        return "No model server is set."
    try:
        return llm_client.check_setup(config)
    except (LLMProviderError, ValueError) as error:
        return str(error)


def _llm_from_environment(server=None):
    if _legacy_ollama(server):
        base_url, model = model_server(server)
        if not base_url:
            return None
        from aera.ollama_client import make_categorizer_llm
        return make_categorizer_llm(base_url=base_url, model=model)
    try:
        config = provider_config(server)
    except LLMProviderError:
        return None
    if not config.configured:
        return None
    return llm_client.make_json_llm(config)


def _proposal_dict(proposal):
    return {
        "lines": [
            {"index": s.index, "date": s.line.date, "description": s.line.description,
             "amount": str(s.line.amount), "suggested_account_id": s.suggested_account_id,
             "confidence": s.confidence, "reason": s.reason, "question": s.question,
             "source": getattr(s, "source", "fallback")}
            for s in proposal.lines
        ],
        "questions": list(proposal.questions),
        "requires_approval": True,
        "approved": False,
        "posts_nothing": True,
    }


def categorize_bank_lines(lines, accounts, *, llm=None, use_llm=True, server=None):
    """Suggest accounts for bank lines. `lines`: [{date, description, amount}]; `accounts`:
    [{account_id, name}]. Returns a reviewable proposal; nothing is posted.

    Unknown accounts or invalid confidence values from a model become explicit
    questions, never a fabricated suggestion.
    """
    if not isinstance(lines, list) or not lines:
        raise ValueError("At least one bank line is required.")
    if not isinstance(accounts, list) or not accounts:
        raise ValueError("The chart of accounts has no accounts to suggest.")
    bank_lines = []
    for item in lines:
        if not isinstance(item, dict):
            raise ValueError("Each bank line must be an object with date, description and amount.")
        try:
            amount = Decimal(str(item.get("amount", "")))
        except InvalidOperation:
            raise ValueError(f"Bank line amount {item.get('amount')!r} is not a number.") from None
        if not amount.is_finite():
            raise ValueError("Bank line amount must be finite.")
        bank_lines.append(BankLine(str(item.get("date", "")), str(item.get("description", "")), amount))
    selected_llm = _llm_from_environment(server) if use_llm else None
    if llm is not None:
        selected_llm = llm
    proposal = Categorizer(llm=selected_llm).propose(bank_lines, accounts)
    out = _proposal_dict(proposal)
    if selected_llm is not None:
        used = any(line.get("source") == "llm" for line in out["lines"])
        out["used_ai"] = used
        out["provider"] = (provider_status(server).get("provider") if used else None)
    else:
        out["used_ai"] = False
    out["fallback_reason"] = None if out.get("used_ai") else "no model reply; deterministic keyword rules used"
    return out


def ask_bookkeeper(question, context=None, *, llm=None, use_llm=True, server=None):
    """Answer a bookkeeping question. Returns {answer, used_ai, posts_nothing}. Never invents balances."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("A question is required.")
    selected_llm = None
    config: Optional[LLMConfig] = None
    if llm is not None:
        selected_llm = llm
    elif use_llm and _legacy_ollama(server):
        base_url, model = model_server(server)
        if base_url:
            # Keep the original legacy path (and its tests) for Ollama screens.
            from aera.ollama_client import make_chat_llm
            selected_llm = make_chat_llm(base_url=base_url, model=model)
    elif use_llm:
        try:
            config = provider_config(server)
        except LLMProviderError:
            config = None
        if config is not None and config.configured:
            selected_llm = llm_client.make_chat_llm(config)

    used_ai = False
    reply = None
    if selected_llm is not None:
        def tracked(system, messages):
            nonlocal used_ai
            value = selected_llm(system, messages)
            if isinstance(value, str) and value.strip():
                used_ai = True
            return value

        reply = BookkeeperAssistant(llm=tracked).reply(question, context or {})
    else:
        reply = BookkeeperAssistant().reply(question, context or {})
    status = provider_status(server) if config is None and use_llm and llm is None else (
        config.public() if config is not None else None)
    out = {"answer": reply, "used_ai": used_ai, "posts_nothing": True}
    if status:
        out["provider"] = status.get("provider")
        out["model"] = status.get("model")
    return out
