"""Build the contract's structure tree from ordered TextBlocks.

The tree has these node kinds:

    schedule / appendix      SCHEDULE 2, APPENDIX A, ANNEX 1, EXHIBIT B
    part                     PART A, PART I (usually inside a schedule)
    article / section        ARTICLE IV, SECTION 1 (groupings of clauses)
    clause                   1.  1.1  4.2.1  2.01   (decimal numbering)
    heading                  an unnumbered heading (bold / larger / Word heading style)
    subclause                (a) (i) (A) (1) and nested combinations
    definition               "Margin" means ...  (with its own (a)/(b) children)
    paragraph                unnumbered text that follows sub-clauses (keeps document order)
    preamble                 text before the first heading (parties, recitals)
    table_of_contents        contents pages, kept but not parsed as headings

A numbered line is only treated as a heading when the numbering is plausible in sequence or the
line looks like a heading. "10 Business Days before ...", "30 June 2030 is ..." and "Clause 7.2
applies where ..." are body text, not headings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median

from .models import Clause, Footnote, Location, Node, Table, TextBlock
from .toc import TocTracker

# "ARTICLE 5 - CONVERSION", "Section 4.2 Redemption", "Clause 7", "SCHEDULE 2", "Part A"
_NAMED_RE = re.compile(
    r"^(?P<kind>(?i:article|section|clause|schedule|annex|appendix|exhibit|part))\s+"
    r"(?P<num>\d{1,3}(?:\.\d{1,3})*[A-Za-z]?|[IVXLC]{1,6}|[A-Z])(?=$|[\s.:)\-–—(])"
    r"[.:)]?\s*[\-–—:]?\s*(?P<rest>.*)$"
)
_DECIMAL_RE = re.compile(r"^(?P<num>\d{1,3}(?:\.\d{1,3}){0,4})(?P<punct>[.)])?(?:\s+(?P<rest>\S.*))?$")
_ROMAN_HEADING_RE = re.compile(r"^(?P<num>[IVXLC]{1,6})\.\s+(?P<rest>[A-Z].*)$")
_QTY_START_RE = re.compile(
    r"^(?:January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|Business|Banking|Calendar|Days?|Months?|Years?|"
    r"Weeks?|Hours?|Per|Percent|Basis|Million|Billion|Thousand|Dollars?|Euros?|Pounds?|Shares?|Times|"
    r"Lenders?|Banks?|Notes?|Units?)\b",
    re.I,
)
_UNIT_AFTER_DECIMAL_RE = re.compile(r"^(?:per\s?cent|percent|%|basis\s+points?|bps|times)\b", re.I)
_SUB_RE = re.compile(r"^\((?P<tok>[a-zA-Z]{1,4}|\d{1,3})\)\s*(?P<rest>.*)$", re.S)
_SUB_RE_B = re.compile(r"^(?P<tok>[a-z]{1,2}|[ivx]{1,5}|\d{1,2})\)\s+(?P<rest>.*)$", re.S)
_ROMAN_RE = re.compile(r"^(?=[ivxlc]+$)c{0,3}(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})$")

_DEF_START_RE = re.compile(
    r"^[“\"‘'](?P<term>[^“”\"’]{1,80}?)[”\"’']\s*"
    r"(?:\([^)]{0,80}\)\s*)?"
    r"(?:(?:or|and)\s+[“\"‘][^”\"’]{1,80}[”\"’]\s*)*"
    r",?\s*(?:means|mean|shall\s+mean|has\s+the\s+meaning|have\s+the\s+meaning|shall\s+have\s+the\s+meaning|"
    r"includes|include|shall\s+include|refers\s+to|is\s+defined|is\s+as\s+defined|:|–|—|-\s)",
    re.I,
)
_DEF_UNQUOTED_RE = re.compile(
    r"^(?P<term>[A-Z][\w&/’'.\-]*(?:\s+(?:[A-Z0-9][\w&/’'.\-]*|of|the|and|or|to|in|for|on|by|a|an|per)){0,9})"
    r"\s+(?:means|shall\s+mean|has\s+the\s+meaning|includes)\b"
)
_DEFS_TITLE_RE = re.compile(r"\b(definitions?|defined\s+terms)\b", re.I)

_VERB_RE = re.compile(
    r"\b(?:shall|will|may|must|is|are|was|were|be|been|has|have|had|does|do|did|can|could|should|would|"
    r"means|mean|applies|apply|pays?|paid|occurs?|accrues?|includes?|bears?)\b",
    re.I,
)
_TERMINAL_RE = re.compile(r"[.;:!?]\s*$|[.;:]\)\s*$")

_MAX_TITLE_LEN = 90
_HEADING_KINDS = {"preamble", "schedule", "appendix", "part", "article", "section", "clause", "heading"}


# --------------------------------------------------------------------------------------
# Heading detection
# --------------------------------------------------------------------------------------

@dataclass
class _Heading:
    kind: str
    number: str | None  # as printed
    key: tuple[int, ...] | None  # decimal numbering, for sequence checks
    title: str | None
    body: str
    rank: float
    local: str | None  # index key, e.g. "7.2", "schedule 1", "part a"


def _split_title(rest: str) -> tuple[str | None, str]:
    """'Conversion. The Holder may...' -> ('Conversion', 'The Holder may...')."""
    rest = rest.strip()
    if not rest:
        return None, ""
    if len(rest) <= _MAX_TITLE_LEN and not rest.endswith((".", ";", ":", ",")) or (
        rest.isupper() and len(rest) <= _MAX_TITLE_LEN
    ):
        return rest.rstrip(".:"), ""
    m = re.match(r"^([A-Z][^.:;]{1,%d})[.:]\s+(.*)$" % _MAX_TITLE_LEN, rest, re.S)
    if m and len(m.group(1).split()) <= 8:
        return m.group(1).strip(), m.group(2).strip()
    if (
        re.fullmatch(r"[A-Z][^.:;]{1,%d}[.:]" % _MAX_TITLE_LEN, rest)
        and len(rest.split()) <= 6
        and not _VERB_RE.search(rest)
    ):
        return rest.rstrip(".:"), ""  # "Default interest." is a title; "Interest is paid." is not
    return None, rest


def _title_like(text: str) -> bool:
    t = text.strip()
    return (
        0 < len(t) <= _MAX_TITLE_LEN
        and len(t.split()) <= 12
        and not t.endswith((".", ";", ","))
        and not _SUB_RE.match(t)
        and not t.startswith(("“", '"', "‘"))
        and any(c.isalpha() for c in t)
    )


def _continues_sentence(rest: str) -> bool:
    """'of this Agreement shall...' after 'Section 4.2' means it is a reference, not a heading."""
    r = re.sub(r"^\([^)]*\)\s*", "", rest.strip())
    return bool(r) and (r[0].islower() or r[0] in ",;")


def _plausible(prev: tuple[int, ...] | None, key: tuple[int, ...]) -> bool:
    if prev is None:
        return key[0] <= 3 and all(k <= 3 for k in key[1:])
    if len(key) == len(prev) + 1 and key[:-1] == prev and key[-1] <= 2:
        return True  # first child: 4 -> 4.1
    if len(key) > len(prev) + 1 and key[: len(prev)] == prev and all(k <= 1 for k in key[len(prev):]):
        return True
    for k in range(min(len(prev), len(key))):
        if key[:k] == prev[:k] and prev[k] < key[k] <= prev[k] + 3 and all(x <= 1 for x in key[k + 1:]):
            return True  # next sibling, or next sibling of an ancestor (4.3 -> 5, 4.3 -> 5.1)
    return False


class _HeadingDetector:
    def __init__(self, body_size: float | None) -> None:
        self.body_size = body_size
        self.last_key: tuple[int, ...] | None = None

    def reset_numbering(self) -> None:
        self.last_key = None

    def _cue(self, block: TextBlock, rest: str | None) -> bool:
        larger = bool(block.font_size and self.body_size and block.font_size >= self.body_size + 1.0)
        caps = bool(rest) and rest.isupper() and len(rest) > 3
        return block.bold or larger or block.heading_level is not None or caps

    def detect(self, block: TextBlock) -> _Heading | None:
        text = block.text.strip()
        if block.in_table or block.role != "body" or not text:
            return None

        m = _NAMED_RE.match(text)
        if m and not _continues_sentence(m.group("rest")):
            kind_word = m.group("kind").lower()
            num = m.group("num")
            printed = f"{kind_word.title()} {num}"
            title, body = _split_title(m.group("rest"))
            if kind_word in {"schedule", "annex", "appendix", "exhibit"}:
                kind = "schedule" if kind_word == "schedule" else "appendix"
                return _Heading(kind, printed, None, title, body, 0, printed.lower())
            if kind_word == "part":
                return _Heading("part", printed, None, title, body, 1, printed.lower())
            if "." in num or kind_word == "clause":
                if not num.split(".")[0].isdigit():
                    return _Heading("clause", printed, None, title, body, 2, printed.lower())
                key = tuple(int(x) for x in re.findall(r"\d+", num))
                self.last_key = key
                return _Heading("clause" if kind_word == "clause" else "section", printed, key, title, body,
                                1 + len(key), ".".join(str(k) for k in key) if kind_word == "clause" else num)
            kind = "article" if kind_word == "article" else "section"
            return _Heading(kind, printed, None, title, body, 1, printed.lower())

        m = _DECIMAL_RE.match(text)
        if m:
            num, punct, rest = m.group("num"), m.group("punct"), (m.group("rest") or "")
            key = tuple(int(x) for x in num.split("."))
            dotted = "." in num
            if rest and (rest[0].islower() or rest[0] in ",;:%"):
                return None
            if not punct and (_QTY_START_RE.match(rest) if not dotted else _UNIT_AFTER_DECIMAL_RE.match(rest)):
                return None
            if dotted and re.match(r"^\d{3,}", num.split(".")[-1]):
                return None  # 1.000, a number not a clause
            plausible = _plausible(self.last_key, key)
            cue = self._cue(block, rest)
            if not rest and not (punct or dotted):
                return None  # a bare number on its own line
            if punct or dotted:
                ok = plausible or cue
            else:
                ok = plausible and (cue or _title_like(rest))
            if not ok:
                return None
            self.last_key = key
            title, body = _split_title(rest)
            printed = ".".join(num.split("."))
            return _Heading("clause", printed, key, title, body, 1 + len(key), ".".join(str(k) for k in key))

        m = _ROMAN_HEADING_RE.match(text)
        if m and (block.bold or len(text) <= _MAX_TITLE_LEN):
            title, body = _split_title(m.group("rest"))
            return _Heading("article", m.group("num"), None, title, body, 1, f"article {m.group('num').lower()}")

        if _SUB_RE.match(text) or _DEF_START_RE.match(text):
            return None

        if block.heading_level is not None:
            rank = 2 if block.heading_level == 0 else 1 + block.heading_level
            return _Heading("heading", None, None, text.rstrip(".:"), "", rank, None)

        # Unnumbered typographic heading: short, bold or larger than body text, no sentence ending.
        looks_short = len(text) <= _MAX_TITLE_LEN and not text.endswith((".", ";", ",")) and len(text.split()) <= 12
        larger = bool(block.font_size and self.body_size and block.font_size >= self.body_size + 1.5)
        if looks_short and any(c.isalpha() for c in text) and (
            block.bold or larger or (text.isupper() and len(text) > 3)
        ):
            return _Heading("heading", None, None, text.rstrip(":"), "", 2, None)
        return None


# --------------------------------------------------------------------------------------
# Sub-clause markers: (a) (i) (A) (1)
# --------------------------------------------------------------------------------------

def _marker_types(tok: str) -> list[str]:
    if tok.isdigit():
        return ["num"]
    if not (tok.islower() or tok.isupper()):
        return []
    t = tok.lower()
    out = []
    if t.isalpha() and len(set(t)) == 1 and len(t) <= 3:
        out.append("alpha")
    if _ROMAN_RE.match(t):
        out.append("roman")
    return out if tok.islower() else [x.upper() for x in out]


def _roman_value(t: str) -> int:
    vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
    total = 0
    for i, ch in enumerate(t):
        v = vals[ch]
        total += -v if i + 1 < len(t) and vals[t[i + 1]] > v else v
    return total


def _ordinal(tok: str, typ: str) -> int:
    t = tok.lower()
    if typ == "num":
        return int(tok)
    if typ.lower() == "alpha":
        return (ord(t[0]) - 96) + 26 * (len(t) - 1)
    return _roman_value(t)


@dataclass
class _Level:
    typ: str
    last: int
    node: Node
    indent: float | None


def _choose_type(tok: str, types: list[str], stack: list[_Level]) -> str:
    if len(types) == 1:
        return types[0]
    for lvl in reversed(stack):  # the next item of an open list wins: (h) -> (i)
        if lvl.typ in types and _ordinal(tok, lvl.typ) == lvl.last + 1:
            return lvl.typ
    roman = next(t for t in types if t.lower() == "roman")
    alpha = next(t for t in types if t.lower() == "alpha")
    if tok.lower() == "i":
        return roman
    if any(lvl.typ == roman for lvl in stack):
        return roman
    return alpha


# --------------------------------------------------------------------------------------
# Tree building
# --------------------------------------------------------------------------------------

@dataclass
class Tree:
    nodes: list[Node]
    tables: list[Table]
    footnotes: list[Footnote]
    keys: dict[str, tuple[tuple[str, ...], str]]  # node id -> (scope, local key)
    index: dict[tuple[tuple[str, ...], str], str]  # (scope, local key) -> node id
    blocks_total: int
    blocks_assigned: int
    by_id: dict[str, Node] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_id = {n.id: n for n in self.nodes}

    @property
    def root_ids(self) -> list[str]:
        return [n.id for n in self.nodes if n.parent_id is None]

    def render(self, node: Node, include_headings: bool = False) -> str:
        """Node text with its sub-clauses / definitions (and, optionally, child headings)."""
        parts: list[str] = []
        head = node.text
        if node.kind == "subclause" and node.number:
            head = f"{node.number} {node.text}".strip()
        if head:
            parts.append(head)
        for cid in node.children:
            c = self.by_id[cid]
            if c.kind in _HEADING_KINDS and not include_headings:
                continue
            if c.kind in _HEADING_KINDS:
                hdr = " ".join(p for p in (c.number, c.title) if p)
                if hdr:
                    parts.append(hdr)
            parts.append(self.render(c, include_headings))
        return "\n".join(p for p in parts if p)

    def heading_ancestor(self, node: Node) -> Node:
        n = node
        while n.kind not in _HEADING_KINDS and n.parent_id:
            n = self.by_id[n.parent_id]
        return n

    def legacy_clauses(self) -> list[Clause]:
        """Flat clause list (heading + body + sub-clauses) used by scoring and the LLM."""
        out: list[Clause] = []
        for order, n in enumerate(x for x in self.nodes if x.kind in _HEADING_KINDS or x.kind == "paragraph"):
            if n.kind == "paragraph" and n.parent_id is not None:
                continue  # part of its parent's text
            text = self.render(n)
            if not text and not n.title:
                continue
            parent = None
            p = self.by_id.get(n.parent_id) if n.parent_id else None
            while p is not None and p.kind not in _HEADING_KINDS:
                p = self.by_id.get(p.parent_id) if p.parent_id else None
            if p is not None:
                parent = p.id
            depth = 0
            q = p
            while q is not None:
                depth += 1
                q = self.by_id.get(q.parent_id) if q.parent_id else None
            out.append(
                Clause(
                    clause_id=n.id,
                    number=n.number,
                    title=n.title if n.title or n.kind != "preamble" else "Preamble",
                    text=text,
                    level=depth + 1,
                    parent_id=parent,
                    location=self._span(n),
                    order=order,
                )
            )
        return out

    def _span(self, node: Node) -> Location:
        locs = [node.location]
        stack = [self.by_id[c] for c in node.children]
        while stack:
            c = stack.pop()
            if c.kind in _HEADING_KINDS:
                continue
            locs.append(c.location)
            stack.extend(self.by_id[x] for x in c.children)
        return _merge_locations(locs)


def _merge_locations(locs: list[Location]) -> Location:
    def pick(attr, fn):
        vals = [getattr(l, attr) for l in locs if getattr(l, attr) is not None]
        return fn(vals) if vals else None

    return Location(
        page_start=pick("page_start", min), page_end=pick("page_end", max),
        paragraph_start=pick("paragraph_start", min), paragraph_end=pick("paragraph_end", max),
    )


def _extend(loc: Location, block: TextBlock) -> None:
    if block.page is not None:
        loc.page_start = block.page if loc.page_start is None else min(loc.page_start, block.page)
        loc.page_end = block.page if loc.page_end is None else max(loc.page_end, block.page)
    if block.paragraph is not None:
        loc.paragraph_start = block.paragraph if loc.paragraph_start is None else min(loc.paragraph_start, block.paragraph)
        loc.paragraph_end = block.paragraph if loc.paragraph_end is None else max(loc.paragraph_end, block.paragraph)


class _Builder:
    def __init__(self, blocks: list[TextBlock]) -> None:
        self.blocks = blocks
        sizes = [b.font_size for b in blocks if b.font_size and not b.in_table]
        self.detector = _HeadingDetector(median(sizes) if sizes else None)
        self.nodes: list[Node] = []
        self.by_id: dict[str, Node] = {}
        self.tables: list[Table] = []
        self.footnotes: list[Footnote] = []
        self.keys: dict[str, tuple[tuple[str, ...], str]] = {}
        self.display: dict[str, str] = {}  # node id -> local display used for refs
        self.child_scope: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}  # id -> (scope keys, scope display)
        self.heading_stack: list[tuple[float, Node]] = []
        self.current: Node | None = None  # current heading-level node (base for body text)
        self.sub_stack: list[_Level] = []
        self.base: Node | None = None  # current heading or definition node
        self.toc: Node | None = None
        self.toc_tracker = TocTracker()
        self.last_text_node: Node | None = None  # node that received the previous body text
        self.prev_body: TextBlock | None = None
        self.assigned = 0
        self.heading_count = 0

    # ---- node helpers --------------------------------------------------------------

    def _new(self, kind: str, parent: Node | None, block: TextBlock | None, **kw) -> Node:
        node = Node(
            id=f"n{len(self.nodes) + 1}", kind=kind, parent_id=parent.id if parent else None,
            level=(parent.level + 1) if parent else 0, text=kw.pop("text", ""), **kw,
        )
        if block is not None:
            _extend(node.location, block)
        if parent is not None:
            parent.children.append(node.id)
        self.nodes.append(node)
        self.by_id[node.id] = node
        return node

    def _scope_of(self, parent: Node | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if parent is None:
            return (), ()
        return self.child_scope.get(parent.id, ((), ()))

    def _register(self, node: Node, local: str | None, display: str | None, scope_child: bool = False) -> None:
        parent = self.by_id.get(node.parent_id) if node.parent_id else None
        scope, scope_disp = self._scope_of(parent)
        self.child_scope[node.id] = (scope + (local,), scope_disp + (display,)) if scope_child and local else (
            scope, scope_disp)
        if local:
            self.keys[node.id] = (scope, local)
            if display:
                self.display[node.id] = display
                node.ref = " > ".join(scope_disp + (display,))

    def _append_text(self, node: Node, text: str, block: TextBlock) -> Node:
        """Add body text to a node, keeping document order when it already has children."""
        if node.children:
            para = self._new("paragraph", node, block, text=text)
            self.child_scope[para.id] = self.child_scope.get(node.id, ((), ()))
            return para
        node.text = f"{node.text}\n{text}" if node.text else text
        _extend(node.location, block)
        self.last_text_node = node
        return node

    def _page_continuation(self, text: str, block: TextBlock) -> bool:
        """A sentence that runs over a page break continues the same paragraph, whatever its indent."""
        prev, node = self.prev_body, self.last_text_node
        if (
            prev is None or node is None or prev.in_table or block.page is None or prev.page is None
            or block.page == prev.page or _TERMINAL_RE.search(prev.text)
            or _SUB_RE.match(text) or _DEF_START_RE.match(text)
        ):
            return False
        joined = node.text + ("" if node.text.endswith("-") and text[:1].islower() else " ") + text
        node.text = joined.strip()
        _extend(node.location, block)
        return True

    # ---- block handlers ------------------------------------------------------------

    def _ensure_base(self, block: TextBlock) -> Node:
        if self.base is None:
            self.current = self._new("preamble", None, block)
            self.base = self.current
        return self.base

    def _heading(self, h: _Heading, block: TextBlock) -> None:
        if h.kind in ("schedule", "appendix"):
            self.detector.reset_numbering()
        while self.heading_stack and self.heading_stack[-1][0] >= h.rank:
            self.heading_stack.pop()
        parent = self.heading_stack[-1][1] if self.heading_stack else None
        if h.kind == "part" and parent is not None and any(
            n.kind in ("schedule", "appendix") for _, n in self.heading_stack
        ):
            self.detector.reset_numbering()
        node = self._new(h.kind, parent, block, number=h.number, title=h.title, text=h.body)
        scope_child = h.kind in ("schedule", "appendix", "part")
        display = h.number if h.kind != "clause" or not h.local else h.local
        if h.kind == "section" and h.key:
            display = h.number
        self._register(node, h.local, display, scope_child=scope_child)
        self.heading_stack.append((h.rank, node))
        self.current = self.base = node
        self.sub_stack = []
        self.heading_count += 1
        self.last_text_node = node if h.body else None  # a bare heading never continues onto the next page

    def _in_definitions(self) -> bool:
        n = self.current
        while n is not None:
            if n.title and _DEFS_TITLE_RE.search(n.title):
                return True
            n = self.by_id.get(n.parent_id) if n.parent_id else None
        return False

    def _definition_term(self, text: str) -> str | None:
        m = _DEF_START_RE.match(text)
        if m:
            return m.group("term").strip()
        if self._in_definitions():
            m = _DEF_UNQUOTED_RE.match(text)
            if m:
                return m.group("term").strip()
        return None

    def _subclause(self, tok: str, rest: str, block: TextBlock) -> bool:
        types = _marker_types(tok)
        if not types:
            return False
        typ = _choose_type(tok, types, self.sub_stack)
        base = self._ensure_base(block)
        pos = next((i for i in range(len(self.sub_stack) - 1, -1, -1) if self.sub_stack[i].typ == typ), None)
        if pos is not None:
            del self.sub_stack[pos + 1:]
            parent = self.sub_stack[pos - 1].node if pos > 0 else base
            self.sub_stack.pop()
        else:
            parent = self.sub_stack[-1].node if self.sub_stack else base
        node = self._new("subclause", parent, block, number=f"({tok})", text=rest.strip())
        term = _DEF_START_RE.match(node.text)
        if term:
            node.term = term.group("term").strip()
        p_local = self.keys.get(parent.id, (None, None))[1]
        p_disp = self.display.get(parent.id)
        if p_local and parent.kind in ("clause", "section", "subclause"):
            self._register(node, f"{p_local}({tok})", f"{p_disp or p_local}({tok})")
        else:
            self._register(node, None, None)
            node.ref = f"{parent.ref} ({tok})" if parent.ref else None
        self.sub_stack.append(_Level(typ, _ordinal(tok, typ), node, block.indent))
        self.last_text_node = node
        return True

    def _body(self, block: TextBlock) -> None:
        text = block.text.strip()
        m = _SUB_RE.match(text) or _SUB_RE_B.match(text)
        if m and self._subclause(m.group("tok"), m.group("rest"), block):
            return
        term = self._definition_term(text)
        if term and self.current is not None:
            node = self._new("definition", self.current, block, term=term, text=text)
            self._register(node, None, None)
            self.base = node
            self.sub_stack = []
            self.last_text_node = node
            return
        self._continuation(text, block)

    def _target(self, block: TextBlock) -> Node:
        base = self._ensure_base(block)
        if self.sub_stack and block.indent is not None:
            while self.sub_stack and self.sub_stack[-1].indent is not None and block.indent <= self.sub_stack[-1].indent + 2:
                self.sub_stack.pop()
        return self.sub_stack[-1].node if self.sub_stack else base

    def _continuation(self, text: str, block: TextBlock) -> None:
        self._append_text(self._target(block), text, block)

    def _table(self, block: TextBlock) -> None:
        rows = block.table_rows or [[c.strip() for c in line.split(" | ")] for line in block.text.split("\n")]
        tid = f"t{len(self.tables) + 1}"
        rendered = f"[Table {tid}]\n" + "\n".join(" | ".join(r) for r in rows)
        holder = self._append_text(self._target(block), rendered, block)
        holder.table_ids.append(tid)
        loc = Location()
        _extend(loc, block)
        self.tables.append(
            Table(id=tid, node_id=holder.id, rows=rows, n_rows=len(rows), n_cols=max((len(r) for r in rows), default=0),
                  source=block.table_source or "docx", location=loc)
        )

    def _toc(self, block: TextBlock) -> None:
        if self.toc is None:
            self.toc = self._new("table_of_contents", None, block)
        self.toc.text = f"{self.toc.text}\n{block.text}" if self.toc.text else block.text
        _extend(self.toc.location, block)

    # ---- main loop -----------------------------------------------------------------

    def build(self, flat: bool = False) -> Tree:
        for block in self.blocks:
            self.assigned += 1
            if block.role == "toc" or (block.role == "body" and not block.in_table and self.toc_tracker(block.text)):
                self._toc(block)
                continue
            if block.role == "footnote":
                self.footnotes.append(
                    Footnote(node_id=(self.sub_stack[-1].node.id if self.sub_stack else (self.base.id if self.base else None)),
                             page=block.page, text=block.text)
                )
                continue
            if flat:
                node = self._new("paragraph", None, block)
                self.base = node
                if block.in_table:
                    self._table(block)
                else:
                    node.text = block.text.strip()
                self.base = None
                continue
            if block.in_table:
                self._table(block)
                self.prev_body = block
                continue
            h = self.detector.detect(block)
            if (h is None or (h.number is None and not block.bold and block.heading_level is None)) and (
                self._page_continuation(block.text.strip(), block)
            ):
                self.prev_body = block
                continue
            cur = self.current
            if (
                cur is not None and cur.kind != "preamble" and cur.number and not cur.title and not cur.text
                and not cur.children and (h is None or h.number is None) and _title_like(block.text)
            ):
                cur.title = block.text.strip().rstrip(".:")
                _extend(cur.location, block)
                self.prev_body = block
                continue
            if h is not None:
                self._heading(h, block)
                self.prev_body = block
                continue
            self._body(block)
            self.prev_body = block
        return Tree(self.nodes, self.tables, self.footnotes, self.keys,
                    {v: k for k, v in reversed(list(self.keys.items()))},
                    len(self.blocks), self.assigned)


def build_tree(blocks: list[TextBlock]) -> Tree:
    tree = _Builder(blocks).build()
    headings = sum(1 for n in tree.nodes if n.kind in _HEADING_KINDS and n.kind != "preamble")
    if headings < 3 and blocks:
        # Documents with almost no structure: one node per paragraph.
        tree = _Builder(blocks).build(flat=True)
    return tree


def segment(blocks: list[TextBlock]) -> list[Clause]:
    """Group blocks into clauses (flat view). Sub-paragraphs such as (a), (i) stay inside their clause."""
    if not blocks:
        return []
    return build_tree(blocks).legacy_clauses()
