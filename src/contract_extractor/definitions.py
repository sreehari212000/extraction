"""Find defined terms in a contract and link them to the clauses that use them."""

from __future__ import annotations

import re

from .models import Clause, Definition

_Q_OPEN = "\"“‘'"
_Q_CLOSE = "\"”’'"

# '"Conversion Price" means ...', '“Maturity Date” shall mean ...'
_DEF_LINE_RE = re.compile(
    rf"^\s*(?:\([a-z0-9]+\)\s*)?[{_Q_OPEN}](?P<term>[^{_Q_CLOSE}]{{2,80}})[{_Q_CLOSE}]\s*"
    r"(?:or\s+[\"“‘'][^\"”’']+[\"”’']\s*)?"
    r"(?:means|shall\s+mean|has\s+the\s+meaning|includes|refers\s+to|is\s+defined)",
    re.I,
)
# inline: '(the "Conversion Price")', '(each, a "Conversion Date")'
_INLINE_RE = re.compile(
    rf"\((?:the|each|each,\s*an?|an?|together,?\s*the|collectively,?\s*the)?\s*[{_Q_OPEN}](?P<term>[^{_Q_CLOSE}]{{2,60}})[{_Q_CLOSE}]\)",
    re.I,
)

MAX_DEFS_PER_CLAUSE = 15
_DEFS_TITLE_RE = re.compile(r"\b(definitions?|interpretation|defined\s+terms)\b", re.I)


def is_definitions_clause(clause: Clause) -> bool:
    """True for a definitions / interpretation section (its terms are linked, not flagged)."""
    if clause.title and _DEFS_TITLE_RE.search(clause.title):
        return True
    lines = [l for l in clause.text.split("\n") if l.strip()]
    return len(lines) >= 3 and sum(1 for l in lines if _DEF_LINE_RE.match(l)) / len(lines) >= 0.6


def find_definitions(clauses: list[Clause]) -> dict[str, Definition]:
    defs: dict[str, Definition] = {}
    for clause in clauses:
        for line in clause.text.split("\n"):
            m = _DEF_LINE_RE.match(line)
            if m:
                term = m.group("term").strip()
                defs.setdefault(term, Definition(term=term, text=line.strip(), clause_id=clause.clause_id))
        for m in _INLINE_RE.finditer(clause.full_text):
            term = m.group("term").strip()
            if term in defs:
                continue
            # Use the sentence that contains the inline definition.
            text = clause.full_text
            start = max(text.rfind(". ", 0, m.start()) + 2, 0)
            end = text.find(". ", m.end())
            sentence = text[start : end + 1 if end != -1 else len(text)].strip()
            defs[term] = Definition(term=term, text=sentence, clause_id=clause.clause_id)
    return defs


def related_definitions(clause: Clause, defs: dict[str, Definition]) -> list[Definition]:
    text = clause.full_text
    found = []
    for term, d in defs.items():
        if d.clause_id == clause.clause_id and d.text in text:
            continue  # defined in the clause itself
        if re.search(rf"(?<!\w){re.escape(term)}(?:s|es)?(?!\w)", text):
            found.append(d)
    found.sort(key=lambda d: text.find(d.term))
    return found[:MAX_DEFS_PER_CLAUSE]
