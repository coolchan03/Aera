"""LLM-assisted bank-statement categorisation (foundation).

A user uploads a bank statement (a list of transactions). This module turns it
into a *proposal*: a suggested account and confidence for each line, plus any
questions the categoriser cannot answer on its own. Nothing is posted. A human
must approve the proposal (and may override any line) before anything reaches
the ledger.

The LLM is optional and pluggable: pass a callable ``llm`` to ``Categorizer``.
When no LLM is available (or it fails) the deterministic keyword matcher is
used, so categorisation always produces a reviewable proposal rather than
failing silently.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import math
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class BankLine:
    date: str
    description: str
    amount: Decimal  # debit positive, credit negative (ledger sign)
    currency: str = "USD"


@dataclass
class LineSuggestion:
    index: int
    line: BankLine
    suggested_account_id: Optional[str]
    confidence: float  # 0.0 .. 1.0
    reason: str
    question: Optional[str] = None
    source: str = "fallback"  # "llm" or "fallback"


@dataclass
class CategorizationProposal:
    lines: List[LineSuggestion]
    questions: List[str] = field(default_factory=list)
    requires_approval: bool = True
    approved: bool = False
    decisions: Dict[int, str] = field(default_factory=dict)  # index -> account id

    def unresolved(self) -> List[int]:
        return [s.index for s in self.lines
                if s.suggested_account_id is None and s.index not in self.decisions]

    def final_account(self, index: int) -> Optional[str]:
        if index in self.decisions:
            return self.decisions[index]
        for s in self.lines:
            if s.index == index:
                return s.suggested_account_id
        return None


KEYWORD_RULES: List[Tuple[str, str]] = [
    ("salary", "Payroll expense"),
    ("payroll", "Payroll expense"),
    ("rent", "Rent expense"),
    ("office", "Office expense"),
    ("supplies", "Office supplies"),
    ("insurance", "Insurance expense"),
    ("utility", "Utilities"),
    ("electric", "Utilities"),
    ("internet", "Utilities"),
    ("software", "Software expense"),
    ("subscription", "Software expense"),
    ("sale", "Sales"),
    ("revenue", "Sales"),
    ("customer", "Accounts receivable"),
    ("invoice", "Accounts receivable"),
    ("tax", "Taxes payable"),
    ("interest", "Interest expense"),
    ("loan", "Loan payable"),
    ("equipment", "Equipment"),
    ("vehicle", "Vehicle expense"),
    ("fuel", "Vehicle expense"),
    ("gas", "Vehicle expense"),
    ("mileage", "Vehicle expense"),
]


def _keyword_match(description: str) -> Optional[str]:
    text = (description or "").lower()
    for keyword, account in KEYWORD_RULES:
        if keyword in text:
            return account
    return None


class Categorizer:
    def __init__(self, llm: Optional[Callable[[str, List[Dict[str, Any]]], Any]] = None):
        self.llm = llm

    def propose(self, lines: List[BankLine], accounts: List[Dict[str, Any]]) -> CategorizationProposal:
        account_ids = {a.get("account_id") for a in accounts}
        account_names = {a.get("account_id"): a.get("name") for a in accounts}

        suggestions: List[LineSuggestion] = []
        questions: List[str] = []

        # Try the LLM first if provided.
        llm_results: Optional[List[Dict[str, Any]]] = None
        if self.llm is not None:
            try:
                llm_results = self.llm(
                    "Categorise each bank transaction into one of the provided accounts. "
                    "Return a JSON list with keys index, account_id, confidence, reason, question.",
                    [{"index": i, "date": ln.date, "description": ln.description,
                      "amount": str(ln.amount)} for i, ln in enumerate(lines)],
                )
            except Exception:
                llm_results = None

        for i, line in enumerate(lines):
            suggested = None
            confidence = 0.0
            reason = ""
            question = None

            r = None
            source = "fallback"
            if llm_results:
                # Accept either a positional list or a list of {index: ...} records.
                if isinstance(llm_results, dict):
                    r = llm_results.get(i) or llm_results.get(str(i))
                elif isinstance(llm_results, list):
                    for item in llm_results:
                        if isinstance(item, dict) and item.get("index") == i:
                            r = item
                            break
                    if r is None and i < len(llm_results):
                        r = llm_results[i]
            if isinstance(r, dict):
                cand = r.get("account_id")
                if cand in account_ids:
                    suggested = cand
                    source = "llm"
                    try:
                        confidence = float(r.get("confidence", 0.5))
                    except (TypeError, ValueError):
                        confidence = 0.0
                    if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                        confidence = 0.0
                        question = "The model gave an invalid confidence; please review this suggestion."
                    reason = str(r.get("reason", "LLM suggestion"))[:500]
                    q = r.get("question")
                    if q and question is None:
                        question = str(q)[:500]
                else:
                    question = f"LLM suggested unknown account {cand!r}; please choose."
            elif r is not None:
                question = "The model returned an invalid suggestion; please choose an account."

            if suggested is None:
                # deterministic fallback
                match_name = _keyword_match(line.description)
                if match_name is not None:
                    # map a friendly name to an actual account id if possible
                    for aid, name in account_names.items():
                        if name and match_name.lower() in str(name).lower():
                            suggested = aid
                            break
                    if suggested is None:
                        # fall back to first account whose name contains the keyword
                        for aid, name in account_names.items():
                            if name and any(k in str(name).lower() for k in match_name.lower().split()):
                                suggested = aid
                                break
                    if suggested is not None:
                        confidence = 0.6
                        reason = f"Keyword match: {match_name}"
                    else:
                        confidence = 0.0
                        reason = "No matching account found"
                        question = (f"Which account should '{line.description}' ({line.amount}) be posted to?")
                else:
                    confidence = 0.0
                    reason = "No keyword match"
                    if question is None:
                        question = (f"Which account should '{line.description}' ({line.amount}) be posted to?")

            if question is not None and suggested is None:
                questions.append(question)

            suggestions.append(LineSuggestion(
                index=i, line=line, suggested_account_id=suggested,
                confidence=confidence, reason=reason, question=question, source=source,
            ))

        return CategorizationProposal(lines=suggestions, questions=questions)


def apply_decisions(proposal: CategorizationProposal, decisions: Dict[int, str]) -> List[Tuple[int, str]]:
    """Record human decisions and return the resolved (index, account_id) pairs."""
    for idx, account in decisions.items():
        proposal.decisions[int(idx)] = account
    resolved: List[Tuple[int, str]] = []
    for s in proposal.lines:
        acct = proposal.final_account(s.index)
        if acct is not None:
            resolved.append((s.index, acct))
    proposal.approved = len(proposal.unresolved()) == 0
    return resolved
