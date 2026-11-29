"""PDF loader based on PyMuPDF (text-layer PDFs only, no OCR).

Per page:
1. Ruled tables are found with ``page.find_tables()`` and emitted as table blocks; the text
   inside them is not emitted a second time.
2. Each text line is split into *pieces* at large horizontal gaps (tab stops, table columns).
3. Lines that share a baseline are merged into one visual row (a table row, or a list marker
   that PyMuPDF put in its own block).
4. Two or more consecutive rows with several pieces become a borderless ("aligned_text") table.
5. Everything else becomes paragraphs. A paragraph is split where a new numbered item,
   sub-paragraph or definition starts, so (a)/(b)/(c) never get glued into one line.

Running headers/footers and page numbers are removed and reported, footnotes and table of
contents lines are tagged, and pages with images produce a warning (their text is not read).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import pymupdf

from ..models import RemovedText, TextBlock
from ..toc import TocTracker

_PAGE_NUM_RE = re.compile(r"^\s*(page\s+)?\d+(\s*(of|/)\s*\d+)?\s*$|^\s*-\s*\d+\s*-\s*$", re.I)
_MARGIN = 0.08  # fraction of the page height treated as header / footer zone

# A piece that is only a list marker or a number: "(a)", "a)", "1.1", "iv.", "•"
_MARKER_PIECE_RE = re.compile(r"^(?:\(?[a-zA-Z]{1,4}\)|\(?\d{1,3}\)|\d{1,3}(?:\.\d{1,3})*\.?|[ivxlcIVXLC]{1,6}\.|[A-Z]\.|[•·▪–-])$")
_QUOTED_TERM_RE = re.compile(r"^[“\"‘'][^“”\"]{1,80}[”\"’']:?$")
_NAMED_PIECE_RE = re.compile(r"^(?i:article|section|clause|schedule|annex|appendix|exhibit|part)\s+[\w.]{1,8}$")

# Start of a new item at the start of a line.
_NEW_ITEM_RE = re.compile(
    r"^(?:"
    r"\((?:[a-zA-Z]{1,4}|\d{1,3})\)\s"  # (a) (iv) (A) (1)
    r"|(?:[a-z]|\d{1,2})\)\s"  # a) 1)
    r"|\d{1,3}(?:\.\d{1,3}){0,4}\.?\s+[A-Z“\"(]"  # 1. Definitions / 4.2 The Borrower
    r"|(?i:article|section|clause|schedule|annex|appendix|exhibit|part)\s+[0-9IVXLCA-Z]"
    r"|[“\"‘][^”\"’]{1,80}[”\"’]\s*(?:means|shall|has|includes|:)"  # "Term" means
    r")"
)
_PARA_END_RE = re.compile(r"(?:[.;:]|\b(?:and|or|and/or|but|plus|minus))\s*$")
_FOOTNOTE_START_RE = re.compile(r"^\s*(?:\d{1,2}|[*†‡§])\s*\S")


@dataclass
class _Piece:
    x0: float
    x1: float
    text: str


@dataclass
class _Row:
    page: int
    block: int
    x0: float
    y0: float
    x1: float
    y1: float
    pieces: list[_Piece]
    size: float
    chars: int
    bold_chars: int
    role: str = "body"
    lines: int = 1

    @property
    def text(self) -> str:
        return " ".join(p.text for p in self.pieces)

    @property
    def bold(self) -> bool:
        return self.chars > 0 and self.bold_chars / self.chars > 0.6


@dataclass
class _PageItems:
    number: int
    height: float
    rows: list[_Row] = field(default_factory=list)
    tables: list[tuple[pymupdf.Rect, list[list[str]]]] = field(default_factory=list)
    images: int = 0


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("­", "")).strip()


def _pieces(spans: list[dict], size: float) -> list[_Piece]:
    pieces: list[_Piece] = []
    cur: _Piece | None = None
    for s in sorted(spans, key=lambda s: s["bbox"][0]):
        t = s.get("text", "")
        if not t.strip():
            continue
        x0, x1 = s["bbox"][0], s["bbox"][2]
        sz = s.get("size") or size or 10
        if cur is None:
            cur = _Piece(x0, x1, t)
            continue
        gap = x0 - cur.x1
        if gap > max(10.0, 1.5 * sz):
            pieces.append(cur)
            cur = _Piece(x0, x1, t)
        else:
            if gap > 0.15 * sz and not cur.text.endswith(" ") and not t.startswith(" "):
                cur.text += " "
            cur.text += t
            cur.x1 = x1
    if cur:
        pieces.append(cur)
    out = []
    for p in pieces:
        p.text = re.sub(r"\s+", " ", p.text).strip()
        if p.text:
            out.append(p)
    return _merge_leading_markers(out)


def _merge_leading_markers(pieces: list[_Piece]) -> list[_Piece]:
    """'(a)' <tab> 'text' and '"Agent"' <tab> 'means ...' are one line of text, not table cells."""
    while len(pieces) >= 2 and (
        _MARKER_PIECE_RE.match(pieces[0].text)
        or _QUOTED_TERM_RE.match(pieces[0].text)
        or _NAMED_PIECE_RE.match(pieces[0].text)
    ):
        first, second = pieces[0], pieces[1]
        pieces = [_Piece(first.x0, second.x1, f"{first.text} {second.text}")] + pieces[2:]
    return pieces


def _read_page(page: pymupdf.Page) -> _PageItems:
    items = _PageItems(page.number + 1, page.rect.height)
    items.tables = _ruled_tables(page)
    rects = [r for r, _ in items.tables]
    data = page.get_text("dict", sort=True)
    area = page.rect.width * page.rect.height
    lines: list[_Row] = []
    for b_no, block in enumerate(data.get("blocks", [])):
        if block.get("type") == 1:
            x0, y0, x1, y1 = block["bbox"]
            if (x1 - x0) * (y1 - y0) > 0.02 * area:
                items.images += 1
            continue
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            x0, y0, x1, y1 = line["bbox"]
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if any(r.contains(pymupdf.Point(cx, cy)) for r in rects):
                continue  # already captured by a ruled table
            sizes = [s.get("size", 0) for s in spans if s.get("text", "").strip()]
            size = max(sizes) if sizes else 0
            pieces = _pieces(spans, size)
            if not pieces:
                continue
            chars = bold = 0
            for s in spans:
                n = len(s.get("text", "").strip())
                chars += n
                if s.get("flags", 0) & 16 or "bold" in s.get("font", "").lower():
                    bold += n
            lines.append(_Row(items.number, b_no, x0, y0, x1, y1, pieces, size, chars, bold))
    items.rows = _visual_rows(lines)
    return items


def _visual_rows(lines: list[_Row]) -> list[_Row]:
    """Merge lines that sit on the same baseline (table cells, detached list markers)."""
    lines.sort(key=lambda r: ((r.y0 + r.y1) / 2, r.x0))
    rows: list[_Row] = []
    for ln in lines:
        if rows:
            r = rows[-1]
            overlap = min(r.y1, ln.y1) - max(r.y0, ln.y0)
            h = min(r.y1 - r.y0, ln.y1 - ln.y0) or 1
            disjoint = ln.x0 >= max(p.x1 for p in r.pieces) - 1 or ln.x1 <= min(p.x0 for p in r.pieces) + 1
            if overlap > 0.5 * h and disjoint:
                pieces = _merge_leading_markers(sorted(r.pieces + ln.pieces, key=lambda p: p.x0))
                longest = max((r, ln), key=lambda x: x.chars)
                rows[-1] = _Row(
                    r.page, longest.block, min(r.x0, ln.x0), min(r.y0, ln.y0), max(r.x1, ln.x1), max(r.y1, ln.y1),
                    pieces, max(r.size, ln.size), r.chars + ln.chars, r.bold_chars + ln.bold_chars,
                    lines=r.lines + ln.lines,
                )
                continue
        rows.append(ln)
    return rows


def _ruled_tables(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, list[list[str]]]]:
    try:
        if not page.get_drawings():
            return []
        try:
            # Plain ruling-line detection. With pymupdf_layout installed, the default gates tables
            # through an ML layout model: much slower, and a page it misreads loses its tables.
            found = page.find_tables(use_layout=False)
        except TypeError:  # PyMuPDF < 2.2 has no use_layout
            found = page.find_tables()
    except Exception:  # table detection is best effort; text extraction still runs
        return []
    out = []
    for t in found.tables:
        # Only cells inside the ruling. PyMuPDF's "external header" is text above the table,
        # which is emitted as ordinary text already.
        rows = [[_clean(c) for c in row] for row in t.extract()]
        rows = [r for r in rows if any(r)]
        if len(rows) < 2 or max(len(r) for r in rows) < 2:
            continue  # a boxed paragraph, not a table
        out.append((pymupdf.Rect(t.bbox), rows))
    return out


def _normalise_for_repeat(text: str) -> str:
    return re.sub(r"\d+", "#", text.strip().lower())


def _join(prev: str, nxt: str) -> str:
    if not prev:
        return nxt
    if prev.endswith("-") and nxt[:1].islower():
        return prev + nxt  # "non-" + "payment" -> "non-payment" (the hyphen is kept)
    return f"{prev} {nxt}"


def load_pdf_document(path: Path):
    from . import LoadedDocument

    doc = pymupdf.open(path)
    if doc.needs_pass:
        doc.close()
        raise ValueError("The PDF is password-protected; remove the password and upload it again.")
    try:
        pages = [_read_page(p) for p in doc]
        page_count = doc.page_count
    finally:
        doc.close()

    if page_count and not any(p.rows or p.tables for p in pages):
        raise ValueError(
            "No text layer found in the PDF. It is probably scanned; OCR is not supported in this component."
        )

    warnings: list[str] = []
    no_text = [p.number for p in pages if not p.rows and not p.tables]
    if no_text:
        warnings.append(
            f"Pages without a text layer (scanned or image-only), content NOT extracted: {_page_list(no_text)}"
        )
    with_images = [p.number for p in pages if p.images and p.number not in no_text]
    if with_images:
        warnings.append(
            "Pages containing images; any text inside the images (scanned schedules, formulas, signatures) "
            f"is not extracted: {_page_list(with_images)}"
        )

    # Running headers/footers: margin text that repeats on many pages.
    def in_margin(r: _Row, h: float) -> bool:
        return r.y1 < h * _MARGIN or r.y0 > h * (1 - _MARGIN)

    repeat = Counter(_normalise_for_repeat(r.text) for p in pages for r in p.rows if in_margin(r, p.height))
    threshold = max(2, int(page_count * 0.5))
    removed: list[RemovedText] = []
    for p in pages:
        kept = []
        for r in p.rows:
            if in_margin(r, p.height):
                if _PAGE_NUM_RE.match(r.text):
                    removed.append(RemovedText(page=p.number, text=r.text, reason="page_number"))
                    continue
                if repeat[_normalise_for_repeat(r.text)] >= threshold:
                    removed.append(RemovedText(page=p.number, text=r.text, reason="running_header_footer"))
                    continue
            kept.append(r)
        p.rows = kept

    sizes = [r.size for p in pages for r in p.rows if r.size and r.chars >= 20]
    body_size = median(sizes) if sizes else 10.0
    _tag_roles(pages, body_size)
    return LoadedDocument("pdf", _assemble(pages, body_size), page_count, removed, warnings)


def _page_list(nums: list[int]) -> str:
    return ", ".join(str(n) for n in nums[:30]) + (" ..." if len(nums) > 30 else "")


def _tag_roles(pages: list[_PageItems], body_size: float) -> None:
    toc = TocTracker()
    for p in pages:
        in_footnote = False
        for r in p.rows:
            text = r.text.strip()
            # Footnotes: small text at the bottom of the page, starting with a marker.
            if r.size and r.size <= body_size - 1.5 and r.y0 > p.height * 0.6:
                if in_footnote or _FOOTNOTE_START_RE.match(text):
                    r.role = "footnote"
                    in_footnote = True
                    continue
            in_footnote = False
            if toc(text):
                r.role = "toc"


def _assemble(pages: list[_PageItems], body_size: float) -> list[TextBlock]:
    blocks: list[TextBlock] = []

    def emit(**kw) -> None:
        blocks.append(TextBlock(index=len(blocks), **kw))

    for p in pages:
        items: list[tuple[float, str, object]] = [(r.y0, "row", r) for r in p.rows]
        items += [(rect.y0, "table", rows) for rect, rows in p.tables]
        items.sort(key=lambda it: it[0])

        para: list[_Row] = []

        def flush() -> None:
            if not para:
                return
            text = ""
            for r in para:
                text = _join(text, r.text)
            first = para[0]
            chars = sum(r.chars for r in para)
            bold = sum(r.bold_chars for r in para)
            emit(
                text=text, page=p.number, font_size=max(r.size for r in para) or None,
                bold=chars > 0 and bold / chars > 0.6, indent=round(first.x0, 1), role=first.role,
            )
            para.clear()

        i = 0
        while i < len(items):
            _, kind, obj = items[i]
            if kind == "table":
                flush()
                rows = obj  # type: ignore[assignment]
                prev = blocks[-1] if blocks else None
                # A ruled table continuing from the previous page: append its rows.
                if (
                    prev is not None and prev.table_source == "ruled" and prev.page == p.number - 1
                    and i == 0 and prev.table_rows and len(prev.table_rows[0]) == len(rows[0])
                ):
                    extra = rows[1:] if rows[0] == prev.table_rows[0] else rows
                    prev.table_rows.extend(extra)
                    prev.text = _table_text(prev.table_rows)
                else:
                    emit(text=_table_text(rows), page=p.number, in_table=True, table_rows=rows, table_source="ruled")
                i += 1
                continue
            row: _Row = obj  # type: ignore[assignment]
            # Borderless table: at least two consecutive body rows with several pieces.
            if row.role == "body" and len(row.pieces) >= 2:
                j = i
                group: list[_Row] = []
                while j < len(items) and items[j][1] == "row":
                    r2: _Row = items[j][2]  # type: ignore[assignment]
                    if r2.role != "body" or len(r2.pieces) < 2:
                        break
                    group.append(r2)
                    j += 1
                if len(group) >= 2:
                    flush()
                    rows = [[pc.text for pc in r2.pieces] for r2 in group]
                    emit(
                        text=_table_text(rows), page=p.number, in_table=True, table_rows=rows,
                        table_source="aligned_text", indent=round(group[0].x0, 1),
                    )
                    i = j
                    continue
            if para:
                prev_row = para[-1]
                gap = row.y0 - prev_row.y1
                widest = max(r.x1 - r.x0 for r in para)
                ended = _PARA_END_RE.search(prev_row.text) or (prev_row.x1 - prev_row.x0) < 0.75 * widest
                if (
                    row.role != prev_row.role
                    or row.block != prev_row.block
                    or gap > 0.8 * (row.size or body_size)
                    or (_NEW_ITEM_RE.match(row.text) and ended)
                    or (prev_row.bold != row.bold and ended)
                ):
                    flush()
            para.append(row)
            i += 1
        flush()
    return blocks


def _table_text(rows: list[list[str]]) -> str:
    return "\n".join(" | ".join(c for c in r) for r in rows)


def load_pdf(path: Path) -> tuple[list[TextBlock], int]:
    """Backward-compatible helper: (blocks, page_count)."""
    d = load_pdf_document(path)
    return d.blocks, d.count
