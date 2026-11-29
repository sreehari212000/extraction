"""Table-of-contents detection shared by the loaders and the structure builder.

TOC lines look like headings ("7. Prepayment ....... 23", "Schedule 2 Conditions Precedent 45").
If they were parsed as headings they would corrupt the numbering sequence, and a TOC entry for a
schedule would swallow the whole agreement. They are kept as one table_of_contents node instead.
"""

from __future__ import annotations

import re

TITLE_RE = re.compile(r"^(?:table\s+of\s+)?contents$|^index$|^arrangement\s+of\s+clauses$", re.I)
LEADER_RE = re.compile(r"(?:\.{4,}|…{2,}|(?:\.\s){3,}|_{4,}|\t)\s*\d{1,3}$")
HEADER_RE = re.compile(r"^(?:clause|section|article|schedule|page|clause\s+page|section\s+page|no\.?|contents\s+page)$", re.I)
_TRAILING_PAGE_RE = re.compile(r"^(?P<head>.*\D)\s+\d{1,3}$")
_KIND_ONLY_RE = re.compile(r"^(?:article|section|clause|schedule|part|annex|appendix|exhibit)\s+[\w.]+$", re.I)


def is_entry(text: str) -> bool:
    """A contents line while inside the contents pages: a title followed by a page number."""
    text = text.strip()
    if LEADER_RE.search(text) or HEADER_RE.match(text):
        return True
    m = _TRAILING_PAGE_RE.match(text)
    if not m:
        return False
    head = m.group("head").strip(" .…")
    # "SECTION 1" is a heading, not "SECTION" on page 1.
    return any(c.isalpha() for c in head) and not re.fullmatch(r"(?i:article|section|clause|schedule|part|annex|appendix|exhibit)", head)


class TocTracker:
    """Feed lines in reading order; returns True for lines that belong to the table of contents."""

    def __init__(self) -> None:
        self.active = False

    def __call__(self, text: str) -> bool:
        t = text.strip()
        if TITLE_RE.match(t):
            self.active = True
            return True
        if self.active:
            if is_entry(t) and not _KIND_ONLY_RE.match(t):
                return True
            self.active = False
        return bool(LEADER_RE.search(t))
