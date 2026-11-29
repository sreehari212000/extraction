"""Deterministic analysis of the document tree.

Everything here is rule-based (no LLM), so it is repeatable and works offline:

* definitions      - every defined term with its full text (sub-paragraphs included) and its usages
* cross_references - "Clause 7.2(b)", "paragraph (a) above", "Part A of Schedule 2", resolved to node ids
* quantities       - percentages, basis points, ratios, multiples, amounts, dates and periods,
                     each with the comparator found in front of it (exceeds, not less than, ...)
* conditions       - provisos, exceptions, conditions, "subject to", "notwithstanding", "to the extent"
* formulas         - formula lines and the variables defined under them
* topics           - provision topics (interest, prepayment, events of default, tax, ...) from headings
* coverage         - letters and digits in the input vs in the tree, so a loss can't go unnoticed
"""

from __future__ import annotations

import re
from datetime import date

from .loaders import LoadedDocument
from .models import (
    Condition,
    ContractDocument,
    Coverage,
    CrossReference,
    Definition,
    Formula,
    FormulaVariable,
    Node,
    Quantity,
)
from .segmenter import _HEADING_KINDS, Tree

# --------------------------------------------------------------------------------------
# Topics
# --------------------------------------------------------------------------------------

TOPICS: dict[str, str] = {
    "definitions": r"\bdefinitions?\b|\binterpretation\b|\bconstruction\b|defined terms",
    "facility": r"\bthe facilit(?:y|ies)\b|\bcommitments?\b|\bfacility\b",
    "purpose": r"\bpurpose\b",
    "conditions_precedent": r"conditions?\s+(?:precedent|of\s+utili[sz]ation|subsequent)",
    "utilisation": r"utili[sz]ation|drawdown|borrowing request",
    "repayment": r"\brepayment\b|\brepay\b|amorti[sz]ation",
    "prepayment_cancellation": r"prepayment|cancellation|illegality|redemption|make[- ]whole",
    "interest": r"\binterest\b",
    "interest_periods": r"interest periods?|terms?\b.*\bperiods?",
    "margin": r"\bmargin\b|pricing|ratchet|sustainability|\besg\b|\bkpi\b",
    "benchmark": r"benchmark|screen rate|reference rate|term rate|compounded|\bsofr\b|\bsonia\b|€str|\bestr\b|"
                 r"euribor|libor|rate switch|replacement of|fallback",
    "market_disruption": r"market disruption|cost of funds|changes to the calculation",
    "fees": r"\bfees?\b|commission",
    "tax": r"\btax|gross[- ]?up|stamp|\bvat\b|fatca",
    "increased_costs": r"increased costs?",
    "indemnities": r"indemnit|mitigation",
    "costs_expenses": r"costs and expenses|\bexpenses\b",
    "guarantee_security": r"guarantee|security|collateral",
    "representations": r"representations?|warrant(?:y|ies)",
    "information_undertakings": r"information undertakings?|reporting|financial statements|compliance certificate",
    "financial_covenants": r"financial covenants?|financial condition|leverage|interest cover|debt service|gearing|"
                           r"net worth|loan to value|\bltv\b",
    "general_undertakings": r"undertakings?|covenants?|negative pledge|disposals?|mergers?",
    "events_of_default": r"events? of default|acceleration",
    "changes_to_parties": r"changes? to the (?:lenders|obligors|parties|borrowers?)|assignments?|transfers?",
    "agency": r"\bagent\b|\barranger\b|role of",
    "payment_mechanics": r"payment mechanics|\bpayments?\b|set[- ]off|sharing among",
    "currency": r"currenc|exchange rate|denomination",
    "hedging": r"hedg|swap|derivative",
    "conversion_equity": r"conver(?:sion|tible)|warrants?|\bequity\b|shares?",
    "notices": r"notices?|communications",
    "calculations": r"calculations?|day count|certificates and determinations",
    "amendments_waivers": r"amendments?|waivers?|consents?",
    "governing_law": r"governing law|jurisdiction|enforcement|service of process",
    "execution": r"signator|execution|signature",
}
_TOPIC_RE = {k: re.compile(v, re.I) for k, v in TOPICS.items()}


def _apply_topics(tree: Tree) -> None:
    for n in tree.nodes:  # document order: parents come before children
        own = []
        label = " ".join(p for p in (n.title, n.term and "definitions") if p)
        if n.kind in ("schedule", "appendix"):
            own.append("schedules")
        if label:
            own += [k for k, rx in _TOPIC_RE.items() if rx.search(label)]
        inherited = tree.by_id[n.parent_id].topics if n.parent_id else []
        n.topics = list(dict.fromkeys(inherited + own))


# --------------------------------------------------------------------------------------
# Definitions
# --------------------------------------------------------------------------------------

_INLINE_RE = re.compile(
    r"\((?:the|each|each,\s*an?|an?|together,?\s*the|collectively,?\s*the|hereinafter|referred to as)?"
    r"(?:\s*(?:the|an?))?\s*[“\"‘](?P<term>[^”\"’]{2,60})[”\"’]\)",
    re.I,
)


def _sentence(text: str, start: int, end: int) -> str:
    dot = text.rfind(". ", 0, start)
    s = max(dot + 2 if dot != -1 else 0, text.rfind("\n", 0, start) + 1)
    e = text.find(". ", end)
    nl = text.find("\n", end)
    candidates = [x for x in (e, nl) if x != -1]
    e = min(candidates) if candidates else len(text)
    return text[s: e + 1].strip()


def _definitions(tree: Tree, legacy_of: dict[str, str]) -> list[Definition]:
    defs: dict[str, Definition] = {}
    for n in tree.nodes:
        if n.term and n.kind in ("definition", "subclause"):
            body = tree.render(n) if n.kind == "definition" else f"{tree.render(n)}"
            if n.kind == "subclause" and n.number:
                body = body[len(n.number):].strip() if body.startswith(n.number) else body
            defs.setdefault(n.term, Definition(term=n.term, text=body, node_id=n.id, clause_id=legacy_of.get(n.id)))
    for n in tree.nodes:
        for m in _INLINE_RE.finditer(n.text):
            term = m.group("term").strip()
            if term in defs:
                continue
            defs[term] = Definition(
                term=term, text=_sentence(n.text, m.start(), m.end()), node_id=n.id,
                clause_id=legacy_of.get(n.id), kind="inline",
            )
    _usages(tree, defs)
    return list(defs.values())


def _usages(tree: Tree, defs: dict[str, Definition]) -> None:
    if not defs:
        return
    terms = sorted(defs, key=len, reverse=True)
    rx = re.compile(r"(?<!\w)(" + "|".join(re.escape(t) for t in terms) + r")(?:s|es)?(?!\w)")
    for n in tree.nodes:
        if n.kind == "table_of_contents":
            continue
        hay = " ".join(p for p in (n.title, n.text) if p)
        seen = set()
        for m in rx.finditer(hay):
            seen.add(m.group(1))
        for t in seen:
            d = defs[t]
            if d.node_id == n.id and d.kind == "block":
                continue
            d.used_in.append(n.id)


# --------------------------------------------------------------------------------------
# Cross-references
# --------------------------------------------------------------------------------------

_REF = r"(?:\d{1,3}(?:\.\d{1,3})*(?:\s?\([a-zA-Z0-9]{1,5}\))*|\([a-zA-Z0-9]{1,5}\)(?:\s?\([a-zA-Z0-9]{1,5}\))*|[IVXLC]{1,6}\b|[A-Z]\b)"
_XREF_RE = re.compile(
    r"(?<![\w-])(?P<kw>(?i:clauses?|sections?|articles?|sub-?paragraphs?|paragraphs?|sub-?clauses?|schedules?|"
    r"parts?|appendi(?:x|ces)|annex(?:es)?|exhibits?))\s+"
    rf"(?P<refs>{_REF}(?:\s*(?:,|and/or|and|or|to|through|-|–)\s*(?:(?i:clauses?|sections?|paragraphs?)\s+)?{_REF})*)"
    r"(?P<scopes>(?:\s+(?:of|in|to)\s+(?:this\s+|the\s+)?(?i:clause|section|schedule|part|article|appendix|annex|exhibit)"
    rf"\s+{_REF})*)"
)
_EXTERNAL_RE = re.compile(
    r"^\s*(?:\([^)]*\)\s*)?(?:of|under|to)\s+(?:the\s+)?(?:[A-Z][\w.'’&-]*\s+){0,8}"
    r"(?:Act|Code|Regulations?|Directive|Rules?|Convention|Treaty|Agreement|Deed|Letter|Instrument|Order)\b"
)
_SINGLE_REF_RE = re.compile(_REF)
_SCOPE_RE = re.compile(
    rf"(?:of|in|to)\s+(?:this\s+|the\s+)?(?P<kw>(?i:clause|section|schedule|part|article|appendix|annex|exhibit))\s+(?P<ref>{_REF})"
)


def _kw_norm(kw: str) -> str:
    k = kw.lower().replace("-", "")
    for base in ("subparagraph", "paragraph", "subclause", "clause", "section", "article", "schedule", "part",
                 "appendi", "annex", "exhibit"):
        if k.startswith(base):
            return {"appendi": "appendix"}.get(base, base)
    return k


def _norm_ref(ref: str) -> str:
    return re.sub(r"\s+", "", ref).lower()


def _container_key(kw: str, ref: str) -> str:
    return f"{kw} {ref.strip().lower()}"


def _cross_references(tree: Tree) -> list[CrossReference]:
    out: list[CrossReference] = []
    keys_by_local: dict[str, list[str]] = {}
    for nid, (scope, local) in tree.keys.items():
        keys_by_local.setdefault(local, []).append(nid)

    for n in tree.nodes:
        if n.kind == "table_of_contents" or not n.text:
            continue
        src_scope = tree.keys.get(n.id, (None, None))[0]
        if src_scope is None:
            anc = n
            while anc.parent_id and anc.id not in tree.keys:
                anc = tree.by_id[anc.parent_id]
            src_scope = tree.keys.get(anc.id, ((), ""))[0]
        for m in _XREF_RE.finditer(n.text):
            kw = _kw_norm(m.group("kw"))
            raw = m.group(0).strip()
            external = bool(_EXTERNAL_RE.match(n.text[m.end():]))
            scopes = [(_kw_norm(s.group("kw")), s.group("ref")) for s in _SCOPE_RE.finditer(m.group("scopes") or "")]
            for ref in _SINGLE_REF_RE.findall(m.group("refs")):
                target, node_id = _resolve(tree, n, kw, ref, scopes, src_scope, keys_by_local, external)
                out.append(CrossReference(
                    source_node_id=n.id, raw=raw, target=target, target_node_id=node_id,
                    resolved=node_id is not None, external=external,
                ))
    return out


def _resolve(tree, src: Node, kw: str, ref: str, scopes, src_scope, keys_by_local, external):
    ref_n = _norm_ref(ref)
    scope: tuple[str, ...] = ()
    for skw, sref in reversed(scopes):  # "paragraph 3 of Part A of Schedule 2" -> (schedule 2, part a)
        if skw in ("schedule", "appendix", "annex", "exhibit", "part"):
            scope = scope + (_container_key("appendix" if skw in ("annex", "exhibit") else skw, sref),)
    parent_clause = next((_norm_ref(sref) for skw, sref in scopes if skw in ("clause", "section", "article")), None)
    label = f"{kw} {ref.strip()}" + "".join(f" of {k} {r}" for k, r in scopes)
    if external:
        return label.lower(), None

    if kw in ("schedule", "appendix", "annex", "exhibit", "part"):
        k = _container_key("appendix" if kw in ("annex", "exhibit") else kw, ref)
        if kw == "part" and not scope:
            scope = tuple(s for s in src_scope if s.startswith(("schedule", "appendix")))[:1]
        nid = tree.index.get((scope, k))
        if nid is None and kw == "part":
            nid = next((i for i in keys_by_local.get(k, [])), None)
        return label.lower(), nid

    if kw == "article":
        return label.lower(), tree.index.get(((), f"article {ref.strip().lower()}"))

    if ref_n.startswith("("):
        if parent_clause:
            nid = tree.index.get((scope, parent_clause + ref_n)) or tree.index.get(((), parent_clause + ref_n))
            return label.lower(), nid
        return label.lower(), _relative(tree, src, ref_n)

    # decimal reference: clause / section / paragraph N
    if kw in ("paragraph", "subparagraph") and not scope:
        scope = src_scope
    nid = tree.index.get((scope, ref_n))
    if nid is None and kw in ("clause", "section"):
        nid = tree.index.get(((), ref_n))
        if nid is None and kw == "section":
            nid = tree.index.get(((), f"section {ref_n}"))
    if nid is None and not scope:
        cands = keys_by_local.get(ref_n, [])
        nid = cands[0] if len(cands) == 1 else None
    return label.lower(), nid


def _relative(tree: Tree, src: Node, ref_n: str) -> str | None:
    """'paragraph (b) above': look in the enclosing clause first, then further out."""
    markers = re.findall(r"\([a-z0-9]+\)", ref_n)
    if not markers:
        return None
    n: Node | None = src
    while n is not None:
        hit = _find_path(tree, n, markers)
        if hit:
            return hit
        if n.kind in _HEADING_KINDS and n.kind != "heading":
            break
        n = tree.by_id.get(n.parent_id) if n.parent_id else None
    return None


def _find_path(tree: Tree, root: Node, markers: list[str]) -> str | None:
    frontier = [root]
    while frontier:  # breadth first, so the shallowest match wins
        nxt = []
        for node in frontier:
            for cid in node.children:
                c = tree.by_id[cid]
                if c.kind in _HEADING_KINDS:
                    continue
                if c.kind == "subclause" and (c.number or "").lower() == markers[0]:
                    if len(markers) == 1:
                        return c.id
                    deeper = _find_path(tree, c, markers[1:])
                    if deeper:
                        return deeper
                nxt.append(c)
        frontier = nxt
    return None


# --------------------------------------------------------------------------------------
# Quantities
# --------------------------------------------------------------------------------------

_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_WORDNUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "forty-five": 45, "sixty": 60, "ninety": 90, "hundred": 100,
}
_WN = "|".join(sorted(_WORDNUM, key=len, reverse=True))
_CCY_CODES = r"USD|EUR|GBP|JPY|CHF|CAD|AUD|NZD|SEK|NOK|DKK|HKD|SGD|CNY|RMB|INR|ZAR|AED|SAR|BRL|MXN"
_CCY = rf"(?:{_CCY_CODES}|US\$|U\.S\.\s?\$|\$|€|£|¥|₹|(?i:euros?|dollars?|sterling|pounds?\s+sterling))"
_SCALE = r"(?:\s?(?:million|billion|thousand|mn|bn|m|k)\b)?"
_MONTHS = ("january february march april may june july august september october november december").split()
_MON = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|" \
       r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?"

_Q_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("date", re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?(?P<mon>{_MON}),?\s+(?P<y>\d{{4}})\b")),
    ("date", re.compile(rf"\b(?P<mon>{_MON})\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})\b")),
    ("date", re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b")),
    ("date", re.compile(r"\b(?P<d>\d{1,2})[/.](?P<m>\d{1,2})[/.](?P<y>\d{4})\b")),
    ("amount", re.compile(rf"(?P<c>{_CCY})\s?(?P<n>{_NUM})(?P<s>{_SCALE})")),
    ("amount", re.compile(rf"(?<![\w.])(?P<n>{_NUM})(?P<s>{_SCALE})\s?(?P<c>{_CCY_CODES}|(?i:euros?|dollars?))\b")),
    ("percent", re.compile(rf"(?<![\w.])(?P<n>{_NUM})\s?(?:%|(?i:per\s?cent\.?|percent))")),
    ("basis_points", re.compile(rf"(?<![\w.])(?P<n>{_NUM})\s?(?i:basis\s+points?|bps|bp)\b")),
    ("ratio", re.compile(rf"(?<![\w.])(?P<n>{_NUM})\s?(?::|(?i:to))\s?(?P<d2>1(?:\.0+)?)(?![\d.]*\d)")),
    ("multiple", re.compile(rf"(?<![\w.])(?P<n>{_NUM})\s?(?:x|×|(?i:times))(?!\w)")),
    ("period", re.compile(
        rf"(?<![\w.])(?P<n>{_NUM}|(?i:{_WN}))(?:\s?\(\d+\))?[\s-]?(?P<u>(?i:business\s+days?|banking\s+days?|"
        r"calendar\s+days?|days?|weeks?|months?|years?))\b")),
]

_COMPARATORS: list[tuple[str, str]] = [
    ("greater than or equal to", ">="), ("equal to or greater than", ">="), ("equal to or more than", ">="),
    ("not less than", ">="), ("no less than", ">="), ("at least", ">="), ("minimum of", ">="), ("or more", ">="),
    ("less than or equal to", "<="), ("equal to or less than", "<="), ("not more than", "<="),
    ("no more than", "<="), ("not exceed", "<="), ("not to exceed", "<="), ("does not exceed", "<="),
    ("up to", "<="), ("maximum of", "<="), ("at most", "<="), ("or less", "<="), ("capped at", "<="),
    ("in excess of", ">"), ("greater than", ">"), ("more than", ">"), ("exceeds", ">"), ("exceed", ">"),
    ("above", ">"), ("higher than", ">"), ("over", ">"),
    ("less than", "<"), ("lower than", "<"), ("below", "<"), ("under", "<"), ("falls short of", "<"),
    ("equal to", "="), ("equals", "="), ("≥", ">="), ("≤", "<="), (">=", ">="), ("<=", "<="), (">", ">"), ("<", "<"),
]
_CMP_RE = re.compile(
    "|".join(
        (rf"\b{re.escape(p)}\b" if p[0].isalpha() else re.escape(p))
        for p, _ in sorted(_COMPARATORS, key=lambda x: -len(x[0]))
    ),
    re.I,
)
_NEGATED = {"<": ">=", ">": "<=", "<=": ">", ">=": "<"}
_CMP_MAP = {p.lower(): c for p, c in _COMPARATORS}


def _to_float(s: str) -> float | None:
    s = s.strip().lower()
    if s in _WORDNUM:
        return float(_WORDNUM[s])
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def _scale(s: str | None) -> float:
    s = (s or "").strip().lower()
    return {"million": 1e6, "mn": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "thousand": 1e3, "k": 1e3}.get(s, 1.0)


def _comparator(text: str, start: int, end: int) -> str | None:
    window = text[max(0, start - 60): start]
    best = None
    cut = max(window.rfind("|"), window.rfind("\n"))  # never look into the previous table cell / line
    if cut != -1:
        window = window[cut + 1:]
    for m in _CMP_RE.finditer(window):
        between = window[m.end():]
        if re.search(r"[.;]\s", between):
            continue
        best = m
    after = text[end: end + 12].lower()
    if best is None:
        if after.lstrip().startswith("or more") or after.lstrip().startswith("or greater"):
            return ">="
        if after.lstrip().startswith("or less"):
            return "<="
        return None
    word = best.group(0).lower()
    if word in ("or more", "or less"):
        return None  # belongs to an earlier number
    cmp = _CMP_MAP.get(word)
    if cmp in _NEGATED and not word.startswith(("not", "no ", "does not")) and re.search(
        r"\b(?:not|never)(?:\s+be)?\s*$", window[: best.start()], re.I
    ):
        cmp = _NEGATED[cmp]  # "shall not be less than" -> >=
    return cmp


def _context(text: str, start: int, end: int, width: int = 120) -> str:
    s = max(0, start - width)
    e = min(len(text), end + width)
    if s > 0:
        sp = text.find(" ", s, start)
        s = sp + 1 if sp != -1 else s
    if e < len(text):
        sp = text.rfind(" ", end, e)
        e = sp if sp != -1 else e
    return ("…" if s > 0 else "") + text[s:e].strip() + ("…" if e < len(text) else "")


def _quantities(tree: Tree) -> list[Quantity]:
    out: list[Quantity] = []
    for n in tree.nodes:
        if n.kind == "table_of_contents":
            continue
        text = n.text
        taken: list[tuple[int, int]] = []
        found: list[tuple[int, Quantity]] = []
        for typ, rx in _Q_PATTERNS:
            for m in rx.finditer(text):
                s, e = m.span()
                if any(s < te and e > ts for ts, te in taken):
                    continue
                q = _make_quantity(n, typ, m, text)
                if q is None:
                    continue
                taken.append((s, e))
                found.append((s, q))
        out.extend(q for _, q in sorted(found, key=lambda x: x[0]))
    return out


def _make_quantity(n: Node, typ: str, m: re.Match, text: str) -> Quantity | None:
    raw = m.group(0).strip()
    s, e = m.span()
    common = dict(node_id=n.id, raw=raw, context=_context(text, s, e), comparator=_comparator(text, s, e))
    gd = m.groupdict()
    if typ == "date":
        try:
            y = int(gd["y"])
            mon = gd.get("mon")
            month = (_MONTHS.index(next(x for x in _MONTHS if x.startswith(mon.lower().rstrip(".")[:3]))) + 1
                     if mon else int(gd["m"]))
            d = date(y, month, int(gd["d"]))
        except (ValueError, StopIteration, TypeError):
            return None
        return Quantity(type="date", date=d.isoformat(), **common)
    val = _to_float(gd.get("n") or "")
    if typ == "amount":
        ccy = (gd.get("c") or "").strip()
        ccy = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR"}.get(ccy, ccy.upper())
        if ccy.startswith("EURO"):
            ccy = "EUR"
        elif ccy.startswith("DOLLAR") or ccy.startswith("U.S."):
            ccy = "USD"
        elif "STERLING" in ccy or ccy.startswith("POUND"):
            ccy = "GBP"
        return Quantity(type="amount", value=val * _scale(gd.get("s")) if val is not None else None, currency=ccy,
                        **common)
    if typ == "percent":
        return Quantity(type="percent", value=val, unit="%", **common)
    if typ == "basis_points":
        return Quantity(type="basis_points", value=val, unit="bp", **common)
    if typ == "ratio":
        return Quantity(type="ratio", value=val, unit=":1", **common)
    if typ == "multiple":
        return Quantity(type="multiple", value=val, unit="x", **common)
    if typ == "period":
        unit = re.sub(r"\s+", " ", gd["u"].lower())
        unit = unit if unit.endswith("s") else unit + "s"
        return Quantity(type="period", value=val, unit=unit, **common)
    return None


# --------------------------------------------------------------------------------------
# Conditions / exceptions
# --------------------------------------------------------------------------------------

_COND_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("proviso", re.compile(r"\bprovided(?:,)?\s+(?:(?:however|further|always|also|that)\s*,?\s*)+(?:that\b)?", re.I)),
    ("exception", re.compile(
        r"\bexcept(?:\s+(?:that|as|for|where|to\s+the\s+extent))?\b|\bsave\s+(?:that|as|for|where|to\s+the\s+extent)\b|"
        r"\bother\s+than\b|\bexcluding\b|\bwith\s+the\s+exception\s+of\b|\bexcept\s+in\s+the\s+case\s+of\b", re.I)),
    ("condition", re.compile(
        r"\bunless\b|\bif\s+and\s+only\s+if\b|\bin\s+the\s+event\s+(?:that|of)\b|\bon\s+condition\s+that\b|"
        r"\bconditional\s+(?:up)?on\b|\bupon\s+the\s+occurrence\s+of\b|\bif\b|\bwhere\b(?!\s*(?:by|as|of|in))|"
        r"\bfollowing\s+the\s+occurrence\s+of\b|\bfor\s+so\s+long\s+as\b|\bonly\s+if\b", re.I)),
    ("subject_to", re.compile(r"\bsubject\s+to\b", re.I)),
    ("override", re.compile(r"\bnotwithstanding\b", re.I)),
    ("extent", re.compile(r"\bto\s+the\s+extent\s+(?:that|of)\b", re.I)),
]
_LIMB_END_RE = re.compile(r"[;.](?=\s+[A-Z(“\"]|\s*$)|\n")


def _conditions(tree: Tree) -> list[Condition]:
    out: list[Condition] = []
    for n in tree.nodes:
        if n.kind == "table_of_contents" or not n.text:
            continue
        text = n.text
        taken: list[tuple[int, int]] = []
        found = []
        for typ, rx in _COND_PATTERNS:
            for m in rx.finditer(text):
                s = m.start()
                if any(ts <= s < te for ts, te in taken):
                    continue
                end_m = _LIMB_END_RE.search(text, m.end())
                e = end_m.end() if end_m else len(text)
                e = min(e, m.end() + 600)
                taken.append((m.start(), m.end()))
                found.append((s, Condition(node_id=n.id, type=typ, trigger=m.group(0).strip(), text=text[s:e].strip())))
        out.extend(c for _, c in sorted(found, key=lambda x: x[0]))
    return out


# --------------------------------------------------------------------------------------
# Formulas
# --------------------------------------------------------------------------------------

_FORMULA_RE = re.compile(
    r"(?:\b[A-Z][A-Za-z0-9]{0,5}\b|\))\s*=\s*\S"  # X = ..., ) = ...
    r"|\b[A-Z][A-Za-z0-9]{0,3}\s*[×x*÷/]\s*\(?\s*[A-Z][A-Za-z0-9]{0,3}\b"  # A x B, A / B
    r"|\b[A-Z]{1,3}\s*[+−-]\s*[A-Z]{1,3}\b\s*[×x*÷/)]"
)
_VAR_RE = re.compile(
    r"^(?:where:?\s*)?[“\"]?(?P<sym>[A-Z][A-Za-z0-9]{0,5}|[A-Z]\s?\d)[”\"]?\s*(?:is|=|means|:|represents)\s+(?P<m>.{3,})",
)


def _formulas(tree: Tree) -> list[Formula]:
    out: list[Formula] = []
    for n in tree.nodes:
        if n.kind == "table_of_contents" or not n.text:
            continue
        lines = n.text.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("[Table ") or not _FORMULA_RE.search(line):
                continue
            variables = []
            follow = lines[i + 1:] + [tree.render(tree.by_id[c]) for c in n.children]
            for f in follow:
                for part in re.split(r"\n|;\s+(?=[A-Z]\b)", f):
                    vm = _VAR_RE.match(part.strip().removeprefix("where").strip(" :"))
                    if vm and vm.group("sym") not in {v.symbol for v in variables}:
                        variables.append(FormulaVariable(symbol=vm.group("sym"), meaning=vm.group("m").strip()))
            out.append(Formula(node_id=n.id, text=line.strip(), variables=variables))
    return out


# --------------------------------------------------------------------------------------
# Coverage
# --------------------------------------------------------------------------------------

_ALNUM_RE = re.compile(r"[^\W_]", re.UNICODE)
_TABLE_TAG_RE = re.compile(r"\[Table t\d+\]")


def _coverage(tree: Tree, loaded: LoadedDocument) -> Coverage:
    inp = sum(len(_ALNUM_RE.findall(b.text)) for b in loaded.blocks)
    outp = 0
    for n in tree.nodes:
        for part in (n.number, n.title, n.text):
            if part:
                outp += len(_ALNUM_RE.findall(_TABLE_TAG_RE.sub("", part)))
    outp += sum(len(_ALNUM_RE.findall(f.text)) for f in tree.footnotes)
    return Coverage(
        blocks_total=tree.blocks_total, blocks_assigned=tree.blocks_assigned, input_chars=inp, output_chars=outp,
        ratio=round(outp / inp, 4) if inp else 1.0, removed=loaded.removed,
    )


# --------------------------------------------------------------------------------------

def analyse(tree: Tree, loaded: LoadedDocument, legacy_of: dict[str, str]) -> ContractDocument:
    """Build the ContractDocument. legacy_of maps node id -> id of the flat clause that contains it."""
    _apply_topics(tree)
    return ContractDocument(
        nodes=tree.nodes,
        root_ids=tree.root_ids,
        tables=tree.tables,
        definitions=sorted(_definitions(tree, legacy_of), key=lambda d: d.term.lower()),
        cross_references=_cross_references(tree),
        quantities=_quantities(tree),
        conditions=_conditions(tree),
        formulas=_formulas(tree),
        footnotes=tree.footnotes,
        coverage=_coverage(tree, loaded),
    )
