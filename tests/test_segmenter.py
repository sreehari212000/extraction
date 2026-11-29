from contract_extractor.models import TextBlock
from contract_extractor.segmenter import segment


def _blocks(*texts, **kw):
    return [TextBlock(text=t, index=i, paragraph=i + 1, **kw) for i, t in enumerate(texts)]


def test_numbered_hierarchy_and_inline_titles():
    clauses = segment(
        _blocks(
            "Preamble text between the parties.",
            "5. CONVERSION",
            "5.1 Conversion Right. The Holder may convert the Notes.",
            "(a) by notice; and",
            "5.2 Settlement. Shares are delivered.",
            "6. Notices",
            "Notices must be in writing.",
        )
    )
    by_num = {c.number: c for c in clauses}
    assert clauses[0].title == "Preamble"
    assert by_num["5"].title == "CONVERSION"
    c51 = by_num["5.1"]
    assert c51.title == "Conversion Right"
    assert c51.text.startswith("The Holder may convert") and "(a) by notice" in c51.text
    assert c51.parent_id == by_num["5"].clause_id and c51.level == 2
    assert by_num["6"].parent_id is None
    assert by_num["5.2"].location.paragraph_start == 5


def test_article_heading_merges_separate_title_line():
    clauses = segment(
        _blocks("ARTICLE IV", "REDEMPTION", "The Issuer may redeem.", "ARTICLE V", "MISC", "x.", "Section 5.1 Other", "y.")
    )
    art4 = next(c for c in clauses if c.number == "Article IV")
    assert art4.title == "REDEMPTION" and art4.text == "The Issuer may redeem."


def test_no_structure_falls_back_to_paragraphs():
    clauses = segment(_blocks("first paragraph.", "second paragraph.", "third paragraph."))
    assert [c.text for c in clauses] == ["first paragraph.", "second paragraph.", "third paragraph."]


def test_amounts_are_not_headings():
    clauses = segment(
        _blocks("1. Fees", "The fee is", "100 Dollars payable monthly.", "2. Term", "a.", "3. Law", "b.")
    )
    fees = next(c for c in clauses if c.number == "1")
    assert "100 Dollars" in fees.text
