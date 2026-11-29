"""Word (.docx) loader based on python-docx.

Besides paragraph text it recovers things python-docx does not give directly:

* **Automatic numbering.** Clause numbers such as "7.2" or "(b)" are usually Word list numbering,
  not text, so ``paragraph.text`` omits them. They are rendered from numbering.xml and put back
  in front of the paragraph text.
* **Content controls** (``w:sdt``) at body level are walked into, so text inside them is not lost.
* **Tracked insertions, hyperlinks, fields** are included; tracked deletions are not.
* **Indentation** (first-line start position) is resolved from the paragraph, numbering level or
  style, so continuation paragraphs can be attached to the right sub-paragraph.
* **Footnotes and endnotes** are read from their parts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from ..models import TextBlock

_HEADING_RE = re.compile(r"heading\s*(\d)", re.I)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_FOOTNOTE_RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
_ENDNOTE_RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/endnotes"


# --------------------------------------------------------------------------------------
# Text of a paragraph element, including insertions / hyperlinks / fields / content controls
# --------------------------------------------------------------------------------------

def _p_text(p_el) -> str:
    out: list[str] = []
    for el in p_el.iter():
        tag = el.tag
        if tag == _W + "t":
            out.append(el.text or "")
        elif tag in (_W + "tab", _W + "ptab"):
            out.append(" ")
        elif tag in (_W + "br", _W + "cr"):
            out.append(" ")
        elif tag == _W + "noBreakHyphen":
            out.append("-")
        elif tag == _W + "sym":
            out.append(" ")
    return re.sub(r"\s+", " ", "".join(out)).strip()


# --------------------------------------------------------------------------------------
# Numbering
# --------------------------------------------------------------------------------------

def _to_roman(n: int) -> str:
    vals = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
            (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
    out = ""
    for v, s in vals:
        while n >= v:
            out += s
            n -= v
    return out


def _to_letter(n: int) -> str:
    if n <= 0:
        return ""
    return chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1)


def _fmt(n: int, fmt: str) -> str:
    if fmt == "lowerLetter":
        return _to_letter(n)
    if fmt == "upperLetter":
        return _to_letter(n).upper()
    if fmt == "lowerRoman":
        return _to_roman(n)
    if fmt == "upperRoman":
        return _to_roman(n).upper()
    if fmt in ("bullet", "none"):
        return ""
    if fmt == "decimalZero":
        return f"{n:02d}"
    return str(n)


@dataclass
class _Level:
    start: int = 1
    fmt: str = "decimal"
    text: str = "%1."
    is_lgl: bool = False
    indent: float | None = None  # first-line start, points
    pstyle: str | None = None


@dataclass
class _Numbering:
    abstract: dict[str, dict[int, _Level]] = field(default_factory=dict)
    nums: dict[str, str] = field(default_factory=dict)  # numId -> abstractNumId
    overrides: dict[tuple[str, int], int] = field(default_factory=dict)  # (numId, ilvl) -> start
    counters: dict[str, dict[int, int]] = field(default_factory=dict)
    style_levels: dict[str, tuple[str, int]] = field(default_factory=dict)  # styleId -> (abstractId, ilvl)

    @classmethod
    def from_document(cls, document) -> "_Numbering":
        n = cls()
        try:
            root = document.part.numbering_part.element
        except Exception:  # no numbering part
            return n
        for an in root.findall(_W + "abstractNum"):
            aid = an.get(_W + "abstractNumId")
            levels: dict[int, _Level] = {}
            for lvl in an.findall(_W + "lvl"):
                il = int(lvl.get(_W + "ilvl", "0"))
                L = _Level()
                if (e := lvl.find(_W + "start")) is not None:
                    L.start = int(e.get(_W + "val", "1"))
                if (e := lvl.find(_W + "numFmt")) is not None:
                    L.fmt = e.get(_W + "val", "decimal")
                if (e := lvl.find(_W + "lvlText")) is not None:
                    L.text = e.get(_W + "val", "")
                L.is_lgl = lvl.find(_W + "isLgl") is not None
                if (e := lvl.find(_W + "pStyle")) is not None:
                    L.pstyle = e.get(_W + "val")
                L.indent = _ind_start(lvl.find(_W + "pPr"))
                levels[il] = L
                if L.pstyle:
                    n.style_levels[L.pstyle] = (aid, il)
            n.abstract[aid] = levels
        for num in root.findall(_W + "num"):
            nid = num.get(_W + "numId")
            if (e := num.find(_W + "abstractNumId")) is not None:
                n.nums[nid] = e.get(_W + "val")
            for ov in num.findall(_W + "lvlOverride"):
                il = int(ov.get(_W + "ilvl", "0"))
                if (s := ov.find(_W + "startOverride")) is not None:
                    n.overrides[(nid, il)] = int(s.get(_W + "val", "1"))
        return n

    def label(self, num_id: str, ilvl: int) -> tuple[str, float | None]:
        aid = self.nums.get(num_id)
        levels = self.abstract.get(aid or "", {})
        if ilvl not in levels:
            return "", None
        # Counters are kept per abstract list so that lists split across numIds keep counting.
        ctr = self.counters.setdefault(aid, {})
        L = levels[ilvl]
        start = self.overrides.get((num_id, ilvl), L.start)
        ctr[ilvl] = ctr[ilvl] + 1 if ilvl in ctr else start
        for deeper in [k for k in ctr if k > ilvl]:
            del ctr[deeper]

        def sub(m: re.Match) -> str:
            k = int(m.group(1)) - 1
            lv = levels.get(k, _Level())
            val = ctr.get(k, self.overrides.get((num_id, k), lv.start))
            return _fmt(val, "decimal" if (L.is_lgl and lv.fmt != "bullet") else lv.fmt)

        text = re.sub(r"%(\d)", sub, L.text).strip()
        return ("" if L.fmt == "bullet" else text), L.indent


def _twips(v: str | None) -> float | None:
    try:
        return int(v) / 20.0 if v is not None else None
    except ValueError:
        return None


def _ind_start(ppr) -> float | None:
    """First-line start of a w:pPr/w:ind, in points."""
    if ppr is None:
        return None
    ind = ppr.find(_W + "ind")
    if ind is None:
        return None
    left = _twips(ind.get(_W + "left") or ind.get(_W + "start"))
    if left is None:
        return None
    hanging = _twips(ind.get(_W + "hanging")) or 0.0
    first = _twips(ind.get(_W + "firstLine")) or 0.0
    return left - hanging + first


class _Styles:
    def __init__(self, document) -> None:
        self.by_id = {}
        try:
            for s in document.styles.element.findall(_W + "style"):
                self.by_id[s.get(_W + "styleId")] = s
        except Exception:
            pass

    def chain(self, style_id: str | None):
        seen = set()
        while style_id and style_id not in seen and style_id in self.by_id:
            seen.add(style_id)
            s = self.by_id[style_id]
            yield style_id, s
            based = s.find(_W + "basedOn")
            style_id = based.get(_W + "val") if based is not None else None

    def num_pr(self, style_id: str | None) -> tuple[str | None, int | None]:
        for _, s in self.chain(style_id):
            ppr = s.find(_W + "pPr")
            if ppr is not None and (np := ppr.find(_W + "numPr")) is not None:
                nid = np.find(_W + "numId")
                il = np.find(_W + "ilvl")
                return (nid.get(_W + "val") if nid is not None else None,
                        int(il.get(_W + "val")) if il is not None else None)
        return None, None

    def indent(self, style_id: str | None) -> float | None:
        for _, s in self.chain(style_id):
            v = _ind_start(s.find(_W + "pPr"))
            if v is not None:
                return v
        return None


def _paragraph_numbering(p_el, styles: _Styles, numbering: _Numbering) -> tuple[str, float | None]:
    ppr = p_el.find(_W + "pPr")
    style_id = None
    num_id, ilvl = None, None
    if ppr is not None:
        if (ps := ppr.find(_W + "pStyle")) is not None:
            style_id = ps.get(_W + "val")
        if (np := ppr.find(_W + "numPr")) is not None:
            if (e := np.find(_W + "numId")) is not None:
                num_id = e.get(_W + "val")
            if (e := np.find(_W + "ilvl")) is not None:
                ilvl = int(e.get(_W + "val"))
    if num_id is None:
        num_id, s_ilvl = styles.num_pr(style_id)
        if ilvl is None:
            ilvl = s_ilvl
    if num_id is None or num_id == "0":
        return "", None
    if ilvl is None:
        aid = numbering.nums.get(num_id)
        found = next((il for sid, (a, il) in numbering.style_levels.items() if a == aid and sid == style_id), None)
        ilvl = found if found is not None else 0
    return numbering.label(num_id, ilvl)


# --------------------------------------------------------------------------------------
# Body walk
# --------------------------------------------------------------------------------------

def _iter_body(parent_el, document):
    """Yield paragraphs and tables in document order, descending into content controls."""
    for child in parent_el.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, document)
        elif child.tag == qn("w:tbl"):
            yield Table(child, document)
        elif child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is not None:
                yield from _iter_body(content, document)


def _heading_level(par: Paragraph) -> int | None:
    name = (par.style.name if par.style is not None else "") or ""
    if name.lower() == "title":
        return 0
    m = _HEADING_RE.search(name)
    return int(m.group(1)) if m else None


def _is_bold(par: Paragraph) -> bool:
    runs = [r for r in par.runs if r.text.strip()]
    if not runs:
        return False
    style_bold = bool(par.style is not None and par.style.font is not None and par.style.font.bold)
    bold_chars = sum(len(r.text) for r in runs if r.bold or (r.bold is None and style_bold))
    return bold_chars / sum(len(r.text) for r in runs) > 0.6


def _style_id(p_el) -> str | None:
    ppr = p_el.find(_W + "pPr")
    if ppr is not None and (ps := ppr.find(_W + "pStyle")) is not None:
        return ps.get(_W + "val")
    return None


def _notes(document, reltype: str, tag: str) -> list[str]:
    from lxml import etree

    out = []
    for rel in document.part.rels.values():
        if rel.reltype != reltype or rel.is_external:
            continue
        root = etree.fromstring(rel.target_part.blob)
        for note in root.findall(_W + tag):
            if note.get(_W + "type") in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            text = " ".join(t for t in (_p_text(p) for p in note.iter(_W + "p")) if t)
            if text:
                out.append(f"[{note.get(_W + 'id')}] {text}")
    return out


def load_docx_document(path: Path):
    from . import LoadedDocument

    document = docx.Document(str(path))
    numbering = _Numbering.from_document(document)
    styles = _Styles(document)
    blocks: list[TextBlock] = []
    para_no = 0

    def para_block(par: Paragraph) -> TextBlock | None:
        nonlocal para_no
        para_no += 1
        p_el = par._p
        text = _p_text(p_el)
        label, num_indent = _paragraph_numbering(p_el, styles, numbering)
        if not text and not label:
            return None
        if label:
            text = f"{label} {text}".strip()
        style = par.style.name if par.style is not None else None
        sid = _style_id(p_el)
        indent = _ind_start(p_el.find(_W + "pPr"))
        if indent is None:
            indent = num_indent if num_indent is not None else styles.indent(sid)
        if indent is None:
            indent = 0.0  # no indent anywhere in the chain means the left margin
        role = "toc" if style and style.lower().startswith("toc") else "body"
        return TextBlock(
            text=text, index=len(blocks), paragraph=para_no, style=style, heading_level=_heading_level(par),
            bold=_is_bold(par), indent=indent, role=role,
        )

    for item in _iter_body(document.element.body, document):
        if isinstance(item, Paragraph):
            b = para_block(item)
            if b is not None:
                blocks.append(b)
            continue
        rows: list[list[str]] = []
        first_para = para_no + 1
        for row in item.rows:
            cells: list[str] = []
            seen = set()
            for cell in row.cells:
                if id(cell._tc) in seen:  # a merged cell is returned once per grid column
                    continue
                seen.add(id(cell._tc))
                parts = []
                for p in cell.paragraphs:
                    label, _ = _paragraph_numbering(p._p, styles, numbering)
                    t = _p_text(p._p)
                    parts.append(f"{label} {t}".strip() if label else t)
                cells.append(" ".join(x for x in parts if x))
            para_no += 1
            if any(cells):
                rows.append(cells)
        if rows:
            blocks.append(
                TextBlock(
                    text="\n".join(" | ".join(r) for r in rows), index=len(blocks), paragraph=first_para,
                    in_table=True, table_rows=rows, table_source="docx",
                )
            )

    for text in _notes(document, _FOOTNOTE_RT, "footnote") + _notes(document, _ENDNOTE_RT, "endnote"):
        blocks.append(TextBlock(text=text, index=len(blocks), role="footnote"))
    return LoadedDocument("docx", blocks, para_no)


def load_docx(path: Path) -> list[TextBlock]:
    """Backward-compatible helper: blocks only."""
    return load_docx_document(path).blocks
