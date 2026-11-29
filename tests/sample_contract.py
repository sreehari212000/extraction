"""A synthetic convertible note used to build PDF and DOCX test fixtures.

Run directly to write examples/sample_note.pdf and examples/sample_note.docx:
    python tests/sample_contract.py
"""

from __future__ import annotations

from pathlib import Path

TITLE = "CONVERTIBLE LOAN NOTE INSTRUMENT"

# (heading, [paragraphs]); headings are numbered as they would appear in the contract.
SECTIONS: list[tuple[str, list[str]]] = [
    (
        "1. Definitions and Interpretation",
        [
            '"Conversion Price" means USD 2.50 per Ordinary Share, subject to adjustment under Clause 6.',
            '"Maturity Date" means 31 December 2030.',
            '"Principal Amount" means the aggregate principal amount of the Notes, being USD 50,000,000.',
            '"Index Ratio" means the ratio of the CPI for the relevant month to the CPI for the base month.',
            '"Business Day" means a day on which banks are open for general business in London and New York.',
        ],
    ),
    (
        "2. Issue and Principal",
        [
            "The Company shall issue Notes in an aggregate principal amount of USD 50,000,000. "
            "The Notes are denominated in US Dollars, which is the base currency of this Instrument."
        ],
    ),
    (
        "3. Interest",
        [
            "Each Note bears interest at a rate of 3 month SOFR plus a margin of 2.00 per cent per annum, "
            "payable quarterly in arrear on each Interest Payment Date.",
            "If the rate so determined is less than zero, it shall be deemed to be zero. "
            "The interest rate shall not exceed 8.00 per cent per annum.",
        ],
    ),
    (
        "4. Indexation of Principal",
        [
            "The amount of principal repayable on the Maturity Date shall be multiplied by the Index Ratio. "
            "For this purpose CPI means the US Consumer Price Index for All Urban Consumers.",
        ],
    ),
    (
        "5. Conversion",
        [
            "5.1 Conversion Right. Each Noteholder has the right to convert all or part of its Notes into "
            "Ordinary Shares at the Conversion Price at any time from the Issue Date until ten Business Days "
            "before the Maturity Date by delivering a Conversion Notice.",
            "5.2 The number of Ordinary Shares to be issued on conversion shall be the Principal Amount of the "
            "Notes converted divided by the Conversion Price.",
        ],
    ),
    (
        "6. Adjustment of Conversion Price",
        [
            "The Conversion Price shall be adjusted for share splits, consolidations, bonus issues and rights "
            "issues in accordance with the formula set out in Schedule 1.",
        ],
    ),
    (
        "7. Redemption and Prepayment",
        [
            "7.1 Optional Redemption. The Company may, at its option, redeem all but not some of the Notes at any "
            "time after the second anniversary of the Issue Date at their Principal Amount plus a make-whole "
            "premium calculated by reference to the yield on US Treasury securities plus 50 basis points.",
            "7.2 Put on Change of Control. Following a Change of Control, each Noteholder may require the Company "
            "to redeem its Notes at 101 per cent of their Principal Amount.",
        ],
    ),
    (
        "8. Payments",
        [
            "All payments shall be made in US Dollars. If a Noteholder so elects, payments shall be converted "
            "into EUR at the spot rate of exchange published by the European Central Bank two Business Days "
            "before the payment date.",
        ],
    ),
    (
        "9. Notices",
        [
            "Any notice under this Instrument shall be in writing and delivered by hand or sent by email to the "
            "address set out in the register.",
        ],
    ),
    (
        "10. Governing Law",
        [
            "This Instrument and any non-contractual obligations arising out of it are governed by English law.",
        ],
    ),
]


def build_docx(path: Path) -> Path:
    import docx

    d = docx.Document()
    d.add_heading(TITLE, level=0)
    for heading, paras in SECTIONS:
        d.add_heading(heading, level=1)
        for p in paras:
            d.add_paragraph(p)
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Signed for the Company"
    table.cell(0, 1).text = "Director"
    table.cell(1, 0).text = "Date"
    table.cell(1, 1).text = "1 January 2026"
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))
    return path


def build_pdf(path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    width, height = 595, 842
    margin, line_h = 60, 15
    page = None
    y = 0.0
    page_no = 0

    def new_page():
        nonlocal page, y, page_no
        page = doc.new_page(width=width, height=height)
        page_no += 1
        page.insert_text((margin, 30), "Convertible Loan Note Instrument - Confidential", fontsize=8)
        page.insert_text((width / 2, height - 25), f"Page {page_no}", fontsize=8)
        y = 80

    def write(text: str, size: float = 10, bold: bool = False, gap: float = 8):
        nonlocal y
        font = "hebo" if bold else "helv"
        box_h = max(line_h, (len(text) // 85 + 1) * line_h * size / 10) + 6
        if page is None or y + box_h > height - 70:
            new_page()
        rect = pymupdf.Rect(margin, y, width - margin, y + box_h)
        page.insert_textbox(rect, text, fontsize=size, fontname=font)
        y += box_h + gap

    new_page()
    write(TITLE, size=14, bold=True)
    for heading, paras in SECTIONS:
        write(heading, size=11, bold=True, gap=2)
        for p in paras:
            write(p)
        if heading.startswith("5."):
            new_page()  # force a page break so locations span pages
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    doc.close()
    return path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "examples"
    print(build_pdf(out / "sample_note.pdf"))
    print(build_docx(out / "sample_note.docx"))
