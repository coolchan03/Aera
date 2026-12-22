"""Bookkeeper assistant conversation loop.

A thin, pluggable assistant: given a user question and a company context snapshot, it
returns a helpful reply. The LLM is optional (Ollama or any callable); when it is
unavailable a deterministic rule-based responder answers common bookkeeping questions
so the assistant never silently fails.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional


class BookkeeperAssistant:
    def __init__(self, llm: Optional[Callable[[str, List[dict]], Any]] = None):
        self.llm = llm

    def reply(self, question: str, context: Optional[Dict[str, Any]] = None) -> str:
        context = context or {}
        if self.llm is not None:
            try:
                result = self.llm(
                    "You are a bookkeeper assistant. Answer the user's question about their company "
                    "using the provided context. Be concise and never invent balances.",
                    [{"question": question, "context": context}],
                )
                if isinstance(result, str) and result.strip():
                    return result.strip()
                if isinstance(result, list) and result:
                    first = result[0]
                    if isinstance(first, dict):
                        for key in ("reply", "answer", "text", "message"):
                            if isinstance(first.get(key), str) and first[key].strip():
                                return first[key].strip()
            except Exception:
                pass
        return self._fallback(question, context)

    def _fallback(self, question: str, context: Dict[str, Any]) -> str:
        q = (question or "").lower()
        if "profit" in q or "loss" in q or "p&l" in q:
            return ("Profit and loss is available on the Reports screen. "
                    "Postings must be recorded before figures appear.")
        if "balance sheet" in q or "balance" in q:
            return ("The balance sheet reads saved postings by account type. "
                    "Make sure the chart of accounts is saved in the company file.")
        if "reconcile" in q:
            return ("Reconciliation ties the statement beginning/ending to cleared splits. "
                    "Use the Banking screen to reconcile natively.")
        if "categor" in q or "account" in q:
            return ("Upload or sync a bank feed, then categorise each line into a chart account. "
                    "Nothing is posted until you approve.")
        return ("I can help with profit and loss, the balance sheet, reconciliation, and "
                "categorising bank transactions. Ask about one of those.")
