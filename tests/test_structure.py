"""Full-document structure: every clause, sub-clause, definition, table, reference and threshold."""

import copy

import pytest

from contract_extractor import extract
from contract_extractor.loaders import load_document
from contract_extractor.loaders.pdf_loader import _join
from contract_extractor.models import TextBlock
from contract_extractor.segmenter import build_tree


@pytest.fixture(scope="session")
def loan_pdf(tmp_path_factory):
    from sample_loan import build_pdf

    return build_pdf(tmp_path_factory.mktemp("loan") / "loan.pdf")


@pytest.fixture(scope="session")
def loan_docx(tmp_path_factory):
    from sample_loan import build_docx

    return build_docx(tmp_path_factory.mktemp("loan") / "loan.docx")


@pytest.fixture(scope="session", params=["loan_pdf", "loan_docx"])
def loan(request):
    return extract(request.getfixturevalue(request.param), mode="rules")


def _by_ref(doc):
    return {n.ref: n for n in doc.nodes if n.ref}


# ---------------------------------------------------------------- structure ----------

def test_every_clause_and_subclause_is_in_the_tree(loan):
    doc = loan.document
    refs = _by_ref(doc)
    for r in ["1", "1.1", "1.2", "2.1", "3.1", "3.1(a)", "3.1(b)", "3.2", "3.3", "4.1", "4.2", "4.3", "5.2",
              "6.3", "6.3(a)", "6.3(b)", "6.3(b)(i)", "6.3(b)(ii)", "7.1", "7.2", "8.1", "8.2", "8.3", "9.1", "10"]:
        assert r in refs, r
    assert refs["6.3(b)(ii)"].parent_id == refs["6.3(b)"].id
    assert refs["3.3"].title == "Default interest"
    assert refs["3.3"].text.startswith("10 Business Days after the due date")
    # nodes not flagged by the keyword scorer are still present (tax, governing law, events of default)
    assert "Tax Deduction" in refs["9.1"].text and "English law" in refs["10"].text
    assert doc.coverage.ratio == 1.0 and doc.coverage.blocks_assigned == doc.coverage.blocks_total


def test_schedules_and_parts_are_scoped(loan):
    refs = _by_ref(loan.document)
    assert refs["Schedule 1"].title == "CONDITIONS PRECEDENT"
    part_a = refs["Schedule 1 > Part A"]
    assert part_a.title == "CORPORATE DOCUMENTS"
    assert refs["Schedule 1 > Part A > 2"].parent_id == part_a.id
    assert refs["Schedule 1 > Part B > 1"].text.startswith("A legal opinion")
    assert refs["Schedule 2"].title == "REPAYMENT SCHEDULE"


def test_table_of_contents_is_not_parsed_as_headings(loan):
    doc = loan.document
    toc = [n for n in doc.nodes if n.kind == "table_of_contents"]
    assert len(toc) == 1 and "Schedule 1 Conditions Precedent" in toc[0].text
    assert sum(1 for n in doc.nodes if n.kind == "schedule") == 2


def test_body_lines_starting_with_numbers_or_references_are_not_headings(loan):
    refs = _by_ref(loan.document)
    assert "10" not in [n.number for n in loan.document.nodes if n.parent_id == refs["3"].id]
    assert refs["4.3"].text.startswith("Clause 4.1 applies only if")
    assert "Section 4.2 of the Insolvency Act" in loan.document.full_text(refs["8.3"].id)


# ---------------------------------------------------------------- definitions --------

def test_definitions_keep_sub_paragraphs_and_provisos(loan):
    defs = {d.term: d for d in loan.document.definitions}
    pp = defs["Permitted Prepayment"]
    assert "(a) made on the last day of an Interest Period; or" in pp.text
    assert "(b) funded from the proceeds of an equity issue" in pp.text
    assert "provided that no Default is continuing" in pp.text
    assert defs["Borrower"].kind == "inline" and defs["Borrower"].text.startswith("dated 1 March 2025")
    assert defs["Margin"].used_in  # usages are linked
    assert {"Business Day", "Event of Default", "Termination Date", "Lender"} <= set(defs)


# ---------------------------------------------------------------- tables -------------

def test_tables_keep_rows_and_cells(loan):
    refs = _by_ref(loan.document)
    tables = {t.node_id: t for t in loan.document.tables}
    grid = tables[refs["4.1"].id]
    assert grid.rows[0] == ["Leverage", "Margin (% p.a.)"]
    assert grid.rows[2] == ["Less than or equal to 3.00:1 but greater than 2.00:1", "2.50 per cent."]
    fee = tables[refs["4.2"].id]
    assert fee.rows[1] == ["Below 50 per cent.", "35 per cent. of the Margin"]
    repay = tables[refs["Schedule 2"].id]
    assert repay.rows[-1] == ["Termination Date", "80 per cent."]
    assert "[Table " in refs["4.1"].text and "3.00 per cent." in refs["4.1"].text


def test_pdf_table_sources(loan_pdf):
    doc = extract(loan_pdf, mode="rules").document
    assert [t.source for t in doc.tables] == ["ruled", "aligned_text", "ruled"]


# ---------------------------------------------------------------- references ---------

def test_cross_references_are_resolved(loan):
    doc = loan.document
    refs = _by_ref(doc)
    xr = [(x.raw, x.target_node_id, x.external) for x in doc.cross_references]
    assert ("Clause 8", refs["8"].id, False) in xr
    assert ("Clause 4.1", refs["4.1"].id, False) in xr
    assert ("paragraph (b)", refs["6.3(b)"].id, False) in xr  # "Subject to paragraph (b) below"
    assert ("paragraph (a)", refs["6.3(a)"].id, False) in xr  # relative, from inside (b)
    assert ("paragraph 2 of Part A of Schedule 1", refs["Schedule 1 > Part A > 2"].id, False) in xr
    ext = next(x for x in doc.cross_references if x.raw == "Section 4.2")
    assert ext.external and ext.target_node_id is None


# ---------------------------------------------------------------- quantities ---------

def _q(doc, node, typ):
    return [(q.raw, q.value, q.comparator) for q in doc.quantities if q.node_id == node.id and q.type == typ]


def test_thresholds_percentages_ratios_amounts_dates(loan):
    doc = loan.document
    refs = _by_ref(doc)
    assert _q(doc, refs["7.1"], "ratio") == [("3.50:1", 3.5, "<=")]  # shall not exceed
    assert _q(doc, refs["7.2"], "ratio") == [("4.00:1", 4.0, ">=")]  # shall not be less than
    assert _q(doc, refs["8.2"], "amount") == [("USD 10,000,000", 10_000_000.0, ">")]  # in excess of
    assert ("5 Business Days", 5.0, ">=") in _q(doc, refs["6.1"], "period")
    grid = _q(doc, refs["4.1"], "ratio")
    assert grid[:2] == [("3.00:1", 3.0, ">"), ("3.00:1", 3.0, "<=")]
    assert ("2.50 per cent.", 2.5, None) in _q(doc, refs["4.1"], "percent")  # no comparator leaks across cells
    dates = {q.date for q in doc.quantities if q.type == "date"}
    assert {"2025-03-01", "2030-12-31", "2026-06-30", "2026-12-31"} <= dates


# ---------------------------------------------------------------- conditions ---------

def test_conditions_and_exceptions(loan):
    doc = loan.document
    refs = _by_ref(doc)
    kinds = {(c.node_id, c.type) for c in doc.conditions}
    assert (refs["6.2"].id, "exception") in kinds
    assert (refs["6.3"].id, "subject_to") in kinds
    assert (refs["8.1"].id, "condition") in kinds  # unless payment is made within 3 Business Days
    assert any(c.type == "proviso" and c.text == "provided that no Default is continuing." for c in doc.conditions)


def test_formula_and_variables(loan):
    doc = loan.document
    f = doc.formulas[0]
    assert f.text == "CR = (A x B) / C" and f.node_id == _by_ref(doc)["5.2"].id
    assert [v.symbol for v in f.variables] == ["A", "B", "C"] and f.variables[2].meaning == "360."


def test_topics_are_inherited_from_headings(loan):
    refs = _by_ref(loan.document)
    assert "events_of_default" in refs["8.2"].topics
    assert "financial_covenants" in refs["7.1"].topics
    assert "benchmark" in refs["5.1"].topics
    assert "prepayment_cancellation" in refs["6.3(b)(i)"].topics
    assert "tax" in refs["9.1"].topics


def test_pdf_headers_footnotes_and_removed_text(loan_pdf):
    r = extract(loan_pdf, mode="rules")
    removed = {x.reason for x in r.document.coverage.removed}
    assert removed == {"page_number", "running_header_footer"}
    assert not any("Execution Version" in n.text for n in r.document.nodes)
    assert r.document.footnotes[0].text.startswith("1 Withholding tax rates")


# ---------------------------------------------------------------- unit cases ---------

def _blocks(*texts, **kw):
    return [TextBlock(text=t, index=i, paragraph=i + 1, **kw) for i, t in enumerate(texts)]


@pytest.mark.parametrize(
    "line",
    [
        "10 Business Days before the Maturity Date, the Issuer shall notify the Holders.",
        "30 June 2030 is the Maturity Date.",
        "3 Month SOFR plus the Margin.",
        "Section 4.2 of this Agreement shall not apply if the Borrower is in default.",
        "Clause 7.2 applies where the Leverage Ratio exceeds 3.0:1.",
        "Part A of the Facility is repaid in full.",
        "2.50 per cent. per annum.",
    ],
)
def test_sentences_are_not_headings(line):
    tree = build_tree(_blocks("1. Interest", "1.1 Rate", "The rate is as follows.", line, "2. Payments", "x."))
    rate = next(n for n in tree.nodes if n.number == "1.1")
    assert line in tree.render(rate)
    assert [n.number for n in tree.nodes if n.kind == "clause"] == ["1", "1.1", "2"]


def test_alpha_roman_ambiguity():
    letters = [f"({c}) item {c};" for c in "abcdefgh"]
    tree = build_tree(_blocks("1. Undertakings", "1.1 General", "The Borrower shall:", *letters, "(i) item i;",
                              "(j) item j.", "1.2 Other", "(a) first:", "(i) roman one;", "(ii) roman two.",
                              "2. Law", "y."))
    by_ref = {n.ref: n for n in tree.nodes if n.ref}
    assert by_ref["1.1(i)"].text == "item i;" and "1.1(j)" in by_ref  # (h) -> (i) is the letter i
    assert by_ref["1.2(a)(ii)"].text == "roman two."  # (a) -> (i) is a roman numeral


def test_unquoted_and_numbered_definitions():
    tree = build_tree(_blocks(
        "1. Definitions", "1.1 Definitions", "In this Agreement:",
        "Business Day means a day on which banks are open in London.",
        '(a) "Base Rate" means SOFR;', '"Margin": 2 per cent. per annum.', "2. The Facility", "z.",
    ))
    terms = {n.term for n in tree.nodes if n.term}
    assert {"Business Day", "Base Rate", "Margin"} <= terms


def test_hyphenated_line_breaks_keep_the_hyphen():
    assert _join("the non-", "payment of floating-") == "the non-payment of floating-"
    assert _join("floating-", "rate interest") == "floating-rate interest"


# ---------------------------------------------------------------- DOCX numbering -----

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _numbered_docx(path):
    """Clauses numbered by Word list numbering (no numbers in the text), like real agreements."""
    import docx
    from docx.oxml import parse_xml

    d = docx.Document()
    numbering = d.part.numbering_part.element
    levels = [("decimal", "%1."), ("decimal", "%1.%2"), ("lowerLetter", "(%3)"), ("lowerRoman", "(%4)")]
    lvls = "".join(
        f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{f}"/><w:lvlText w:val="{t}"/>'
        f'<w:pPr><w:ind w:left="{720 * (i + 1)}" w:hanging="720"/></w:pPr></w:lvl>'
        for i, (f, t) in enumerate(levels)
    )
    numbering.insert(0, parse_xml(f'<w:abstractNum xmlns:w="{_W_NS}" w:abstractNumId="90">{lvls}</w:abstractNum>'))
    numbering.append(parse_xml(f'<w:num xmlns:w="{_W_NS}" w:numId="90"><w:abstractNumId w:val="90"/></w:num>'))

    def para(text, ilvl=None):
        p = d.add_paragraph(text)
        if ilvl is not None:
            ppr = p._p.get_or_add_pPr()
            ppr.append(parse_xml(
                f'<w:numPr xmlns:w="{_W_NS}"><w:ilvl w:val="{ilvl}"/><w:numId w:val="90"/></w:numPr>'))
        return p

    para("INTEREST", 0)
    para("Calculation of interest. The rate of interest is the aggregate of:", 1)
    para("the Margin; and", 2)
    para("Term SOFR, provided that if Term SOFR is:", 2)
    para("less than zero, it shall be deemed to be zero; or", 3)
    para("greater than 8 per cent., it shall be deemed to be 8 per cent.", 3)
    para("Payment of interest. Interest is payable on the last day of each Interest Period.", 1)
    para("PREPAYMENT", 0)
    p = para("Voluntary prepayment. The Borrower may prepay the Loan.", 1)
    # a tracked insertion and a content control must not be lost
    ins = parse_xml(f'<w:ins xmlns:w="{_W_NS}" w:id="1" w:author="x"><w:r><w:t xml:space="preserve"> On 5 Business '
                    f"Days' notice.</w:t></w:r></w:ins>")
    p._p.append(ins)
    sdt = parse_xml(
        f'<w:sdt xmlns:w="{_W_NS}"><w:sdtContent><w:p><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="90"/>'
        f"</w:numPr></w:pPr><w:r><w:t>Mandatory prepayment. Upon a Change of Control the Loan is due.</w:t></w:r>"
        f"</w:p></w:sdtContent></w:sdt>"
    )
    d.element.body.insert(len(d.element.body) - 1, sdt)
    d.save(str(path))
    return path


def test_docx_auto_numbering_tracked_changes_and_content_controls(tmp_path):
    path = _numbered_docx(tmp_path / "numbered.docx")
    texts = [b.text for b in load_document(path).blocks]
    assert texts[0] == "1. INTEREST" and texts[1].startswith("1.1 Calculation of interest")
    assert texts[2] == "(a) the Margin; and" and texts[4].startswith("(i) less than zero")
    assert texts[7] == "2. PREPAYMENT"
    r = extract(path, mode="rules")
    refs = _by_ref(r.document)
    assert refs["1.1(b)(ii)"].text.startswith("greater than 8 per cent.")
    assert refs["1.2"].title == "Payment of interest"
    assert refs["2.1"].text.endswith("On 5 Business Days' notice.")
    assert refs["2.2"].title == "Mandatory prepayment"
    assert any(q.raw == "8 per cent." and q.comparator == ">" for q in r.document.quantities)


# ---------------------------------------------------------------- output ------------

def test_full_text_renders_subtree(loan):
    doc = loan.document
    txt = doc.full_text(_by_ref(doc)["6.3"].id)
    assert txt.splitlines()[0].startswith("6.3 Mandatory prepayment")
    assert "(b) paragraph (a) above shall not apply if:" in txt and "(ii) the Loan is repaid within 30 days." in txt


def test_document_can_be_left_out(loan_pdf):
    r = extract(loan_pdf, mode="rules", include_document=False)
    assert r.document is None and r.embedded_derivative_candidates


def test_legacy_flat_view_is_unchanged(loan):
    nums = {c.number for c in loan.embedded_derivative_candidates}
    assert {"3.2", "4.1", "6.3"} <= nums
    assert copy.deepcopy(loan).model_dump_json()  # serialisable


# ---------------------------------------------------------------- page breaks --------

def _two_page_pdf(path, top_of_page_two):
    import pymupdf

    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    for y, x, t in [(70, 70, "1. INTEREST"), (90, 70, "1.1 Rate. The rate of interest is:"), (110, 98, "(a) the Margin; and")]:
        p.insert_text((x, y), t, fontsize=10)
    p.insert_text((98, 780), "(b) Term SOFR, provided that if Term SOFR is less than zero it shall be", fontsize=10)
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((98, 70), top_of_page_two, fontsize=10)
    for y, t in [(100, "2. PAYMENTS"), (120, "2.1 Interest is paid quarterly."), (140, "3. LAW"), (160, "z.")]:
        p2.insert_text((70, y), t, fontsize=10)
    doc.save(str(path))
    return path


def test_sentence_running_over_a_page_break_stays_in_its_subclause(tmp_path):
    r = extract(_two_page_pdf(tmp_path / "b.pdf", "deemed to be zero."), mode="rules")
    refs = _by_ref(r.document)
    b = refs["1.1(b)"]
    assert b.text.endswith("less than zero it shall be deemed to be zero.")
    assert (b.location.page_start, b.location.page_end) == (1, 2)
    assert refs["2.1"].text == "Interest is paid quarterly." and refs["2.1"].title is None


def test_page_break_does_not_swallow_a_heading(tmp_path):
    r = extract(_two_page_pdf(tmp_path / "h.pdf", "1.2 Payment Dates"), mode="rules")
    refs = _by_ref(r.document)
    assert refs["1.2"].title == "Payment Dates"
    assert refs["1.1(b)"].text.endswith("it shall be")
