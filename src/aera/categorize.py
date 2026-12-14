"""Suggest a category for an imported line from lines already categorized.

The Categorizer learns from approved history and suggests a category account
and vendor with a confidence and a plain reason. Nothing here posts to the
ledger: a suggestion is a proposal, and a person approves it before it is
posted through the normal journal boundary.

Matching, in order:
- the same cleaned description as past lines (strongest evidence);
- otherwise word overlap (Jaccard on cleaned words of three letters or more).
  Each category's share of the overlap is its agreement, and the overlaps of
  its lines combine, so several similar lines count for more than one. A word
  match is never as confident as the same description.
Past lines with the same money direction count more. Closeness of amount only
breaks ties. Output is deterministic for the same history and line.
"""
from dataclasses import dataclass
from fractions import Fraction

from .rules import BankLine, direction_of, normalize_description

MIN_OVERLAP = 0.2            # word overlap below this is not evidence
OTHER_DIRECTION_WEIGHT = 0.5  # a past line with the opposite direction counts half
OTHER_DIRECTION_FACTOR = 0.7  # confidence when every supporting line went the other way
WORD_MATCH_CAP = 0.9          # a word match never reaches same-description confidence


STOP_WORDS = frozenset({"the", "and", "inc", "llc", "ltd", "corp", "www", "com"})


def tokens(text):
    """Cleaned words of three letters or more, without filler such as "the" or "inc"."""
    return frozenset(t for t in normalize_description(text).split() if len(t) > 2 and t not in STOP_WORDS)


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _evidence(count):
    """Grows toward 1 with more agreeing lines: 1 line 0.75, 4 lines 0.9."""
    return 1 - 0.5 / (count + 1)


@dataclass(frozen=True)
class _Past:
    line_id: str
    normalized: str
    words: frozenset
    direction: str
    size: Fraction
    category_account_id: str
    vendor: str


@dataclass(frozen=True)
class Alternative:
    category_account_id: str
    confidence: float
    evidence_count: int

    def as_dict(self):
        return {"category_account_id": self.category_account_id, "confidence": self.confidence,
                "evidence_count": self.evidence_count}


@dataclass(frozen=True)
class Suggestion:
    """A proposed category and vendor. A person approves it before posting."""
    category_account_id: str
    vendor: str
    confidence: float
    evidence_count: int
    reason: str
    alternatives: tuple = ()

    def as_dict(self):
        return {"category_account_id": self.category_account_id, "vendor": self.vendor,
                "confidence": self.confidence, "evidence_count": self.evidence_count,
                "reason": self.reason, "alternatives": [a.as_dict() for a in self.alternatives]}


class Categorizer:
    """Learns from categorized history; suggests for new lines."""

    def __init__(self, threshold=0.5):
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) \
                or not 0 < threshold <= 1:
            raise ValueError("The suggestion threshold must be above 0 and at most 1.")
        self.threshold = float(threshold)
        self._past = []

    def learn(self, history_lines):
        """Add categorized lines. Lines without a category are skipped. Returns how many were learned."""
        learned = 0
        for line in history_lines:
            if not isinstance(line, BankLine):
                raise ValueError("History must be BankLine values.")
            if not line.category_account_id:
                continue
            self._past.append(_Past(line.line_id, normalize_description(line.description),
                                    tokens(line.description), line.direction, abs(line.amount),
                                    line.category_account_id, line.vendor))
            learned += 1
        self._past.sort(key=lambda p: p.line_id)
        return learned

    def suggest(self, line):
        """Best suggestion for a line, or None when the evidence is too weak."""
        if not isinstance(line, BankLine):
            raise ValueError("Suggestions are made for a BankLine.")
        normalized = normalize_description(line.description)
        direction = direction_of(line.amount)
        exact = [p for p in self._past if normalized and p.normalized == normalized]
        if exact:
            scored = [(p, 1.0) for p in exact]
            how = "the same description"
        else:
            words = tokens(line.description)
            scored = [(p, s) for p in self._past if (s := _jaccard(words, p.words)) >= MIN_OVERLAP]
            how = "a similar description"
        if not scored:
            return None
        weights, groups = {}, {}
        for past, similarity in scored:
            weight = similarity * (1.0 if past.direction == direction else OTHER_DIRECTION_WEIGHT)
            weights[past.category_account_id] = weights.get(past.category_account_id, 0.0) + weight
            groups.setdefault(past.category_account_id, []).append((past, similarity))
        total = sum(weights.values())
        size = abs(line.amount)
        ranked = []
        for category, members in groups.items():
            agreement = weights[category] / total
            same_way = any(p.direction == direction for p, _ in members)
            if exact:
                confidence = agreement * _evidence(len(members))
            else:
                missing = 1.0
                for _, similarity in members:
                    missing *= 1 - similarity
                confidence = agreement * (1 - missing) * WORD_MATCH_CAP
            if not same_way:
                confidence *= OTHER_DIRECTION_FACTOR
            closeness = min(_distance(size, p.size) for p, _ in members)
            ranked.append((-round(confidence, 4), closeness, category, round(confidence, 4), members))
        ranked.sort(key=lambda r: r[:3])
        _, _, category, confidence, members = ranked[0]
        if confidence < self.threshold:
            return None
        vendor = _common_vendor(members)
        matched = len(scored)
        if how == "the same description":
            reason = (f"{len(members)} of {matched} past lines with the same description "
                      f"({normalized!r}) were categorized as {category}.")
        else:
            best = max(s for _, s in members)
            reason = (f"{len(members)} of {matched} past lines with a similar description "
                      f"(best word overlap {round(best * 100)}%) were categorized as {category}.")
        if not any(p.direction == direction for p, _ in members):
            reason += " Those lines moved money the other way, so confidence is lower."
        alternatives = tuple(Alternative(c, conf, len(m)) for _, _, c, conf, m in ranked[1:])
        return Suggestion(category, vendor, confidence, len(members), reason, alternatives)


def _distance(a, b):
    """Relative difference of two sizes, as a float for ordering only."""
    biggest = max(a, b)
    return 0.0 if biggest == 0 else float(abs(a - b) / biggest)


def _common_vendor(members):
    counts = {}
    for past, _ in members:
        if past.vendor:
            counts[past.vendor] = counts.get(past.vendor, 0) + 1
    if not counts:
        return ""
    return min(counts, key=lambda v: (-counts[v], v))
