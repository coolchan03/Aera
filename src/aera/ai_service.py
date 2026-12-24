"""Optional local AI features wired to the services layer.

Aera stays complete with no AI. The LLM is optional and local-first (Ollama). Every output is a
proposal for human review; nothing here posts to the ledger. When Ollama is not configured or not
reachable, deterministic fallbacks answer instead.
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from aera.bank_categorization import BankLine, Categorizer
from aera.bookkeeper import BookkeeperAssistant
from aera.ollama_client import make_categorizer_llm


def model_server(server=None):
    """(url, model) to use: the company's saved setting when there is one, else AERA_OLLAMA_URL and
    AERA_OLLAMA_MODEL, else (None, None)."""
    if server and server.get("url"):
        return server["url"], server.get("model") or "llama3.2"
    base_url = os.environ.get("AERA_OLLAMA_URL", "").strip()
    if not base_url:
        return None, None
    return base_url, os.environ.get("AERA_OLLAMA_MODEL", "llama3.2").strip() or "llama3.2"


def _llm_from_environment(server=None):
    base_url, model = model_server(server)
    if not base_url:
        return None
    return make_categorizer_llm(base_url=base_url, model=model)


def _proposal_dict(proposal):
    return {
        "lines": [
            {"index": s.index, "date": s.line.date, "description": s.line.description,
             "amount": str(s.line.amount), "suggested_account_id": s.suggested_account_id,
             "confidence": s.confidence, "reason": s.reason, "question": s.question}
            for s in proposal.lines
        ],
        "questions": list(proposal.questions),
        "requires_approval": True,
        "approved": False,
        "posts_nothing": True,
    }


def categorize_bank_lines(lines, accounts, *, llm=None, use_llm=True, server=None):
    """Suggest accounts for bank lines. `lines`: [{date, description, amount}]; `accounts`:
    [{account_id, name}]. Returns a reviewable proposal; nothing is posted."""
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
    return _proposal_dict(proposal)


def ask_bookkeeper(question, context=None, *, llm=None, use_llm=True, server=None):
    """Answer a bookkeeping question. Returns {answer, used_ai}. Never invents balances."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("A question is required.")
    selected_llm = None
    if llm is not None:
        selected_llm = llm
    elif use_llm and model_server(server)[0]:
        base_url, model = model_server(server)

        def selected_llm(system, messages):
            from aera.ollama_client import make_chat_llm
            return make_chat_llm(base_url=base_url, model=model)(system, messages)

    used_ai = selected_llm is not None
    answer = BookkeeperAssistant(llm=selected_llm).reply(question, context or {})
    return {"answer": answer, "used_ai": used_ai, "posts_nothing": True}
