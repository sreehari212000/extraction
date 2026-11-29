"""A synthetic LMA-style facility agreement with the structures that broke the old segmenter.

It includes: a cover page with inline party definitions, a table of contents with dot leaders,
multi-line definitions with (a)/(b) items, nested (a)/(i) sub-clauses, a ruled margin grid, a
borderless table, a formula with variables, cross-references, thresholds, provisos, a footnote,
body lines that start with numbers or "Clause 4.1", schedules with parts, and a repayment table.

Run directly to write examples/sample_loan.pdf and examples/sample_loan.docx:
    python tests/sample_loan.py
"""

from __future__ import annotations

from pathlib import Path

# Each item: (kind, text, indent_level). kinds: title, heading, para, toc, grid, aligned, footnote
DOC: list[tuple[str, object, int]] = [
    ("title", "FACILITY AGREEMENT", 0),
    ("para", 'dated 1 March 2025 between ABC PLC (the "Borrower") and XYZ BANK LIMITED (the "Lender").', 0),
    ("heading", "CONTENTS", 0),
    ("toc", "1. Definitions and Interpretation ........................ 1", 0),
    ("toc", "2. The Facility ........................ 2", 0),
    ("toc", "3. Interest ........................ 2", 0),
    ("toc", "Schedule 1 Conditions Precedent ........................ 5", 0),
    ("heading", "1. DEFINITIONS AND INTERPRETATION", 0),
    ("heading", "1.1 Definitions", 0),
    ("para", "In this Agreement:", 0),
    ("para", '"Business Day" means a day (other than a Saturday or Sunday) on which banks are open for general '
             "business in London and New York.", 0),
    ("para", '"Event of Default" means any event or circumstance specified as such in Clause 8 (Events of Default).', 0),
    ("para", '"Margin" means 2.50 per cent. per annum, subject to adjustment in accordance with Clause 4 '
             "(Margin Adjustment).", 0),
    ("para", '"Permitted Prepayment" means a prepayment:', 0),
    ("para", "(a) made on the last day of an Interest Period; or", 1),
    ("para", "(b) funded from the proceeds of an equity issue,", 1),
    ("para", "provided that no Default is continuing.", 0),
    ("para", '"Termination Date" means 31 December 2030.', 0),
    ("heading", "1.2 Construction", 0),
    ("para", "Unless a contrary indication appears, a reference to a Clause or a Schedule is a reference to a clause "
             "of, or a schedule to, this Agreement.", 0),
    ("heading", "2. THE FACILITY", 0),
    ("para", "2.1 Facility. The Lender makes available to the Borrower a term loan facility in an aggregate amount "
             "of USD 100,000,000.", 0),
    ("heading", "3. INTEREST", 0),
    ("para", "3.1 Calculation of interest. The rate of interest on the Loan for each Interest Period is the "
             "percentage rate per annum which is the aggregate of the applicable:", 0),
    ("para", "(a) Margin; and", 1),
    ("para", "(b) Term SOFR.", 1),
    ("para", "3.2 Zero floor. If Term SOFR is less than zero, Term SOFR shall be deemed to be zero.", 0),
    ("para", "3.3 Default interest.", 0),
    ("para", "10 Business Days after the due date, interest shall accrue on the overdue amount at a rate which is "
             "2 per cent. per annum higher than the rate which would otherwise apply.", 0),
    ("heading", "4. MARGIN ADJUSTMENT", 0),
    ("para", "4.1 Margin ratchet. The Margin shall be the percentage per annum set out below opposite the Leverage "
             "ratio in the most recent Compliance Certificate:", 0),
    ("grid", [["Leverage", "Margin (% p.a.)"],
              ["Greater than 3.00:1", "3.00 per cent."],
              ["Less than or equal to 3.00:1 but greater than 2.00:1", "2.50 per cent."],
              ["Less than or equal to 2.00:1", "2.00 per cent."]], 0),
    ("para", "4.2 Commitment fee. The commitment fee is payable at the rates below:", 0),
    ("aligned", [["Utilisation", "Fee"], ["Below 50 per cent.", "35 per cent. of the Margin"],
                 ["50 per cent. or more", "25 per cent. of the Margin"]], 0),
    ("para", "4.3 Conditions to adjustment.", 0),
    ("para", "Clause 4.1 applies only if no Event of Default is continuing.", 0),
    ("heading", "5. BENCHMARK REPLACEMENT", 0),
    ("para", "5.1 Replacement of Screen Rate. If a Screen Rate Replacement Event occurs, any amendment or waiver "
             "which relates to providing for the use of a Replacement Benchmark may be made with the consent of "
             "the Lender and the Borrower.", 0),
    ("para", "5.2 Compounded Rate. The Compounded Rate shall be calculated as follows:", 0),
    ("para", "CR = (A x B) / C", 1),
    ("para", "where:", 1),
    ("para", "A is the aggregate of the daily rates in the Interest Period;", 1),
    ("para", "B is the number of days in the Interest Period; and", 1),
    ("para", "C is 360.", 1),
    ("heading", "6. PREPAYMENT AND CANCELLATION", 0),
    ("para", "6.1 Voluntary prepayment. The Borrower may, on not less than 5 Business Days' prior notice, prepay the "
             "Loan in a minimum amount of USD 5,000,000.", 0),
    ("para", "6.2 Prepayment fee. A fee of 1 per cent. of the amount prepaid is payable if the prepayment is made "
             "before the first anniversary of the date of this Agreement, except in the case of a Permitted "
             "Prepayment.", 0),
    ("para", "6.3 Mandatory prepayment. Subject to paragraph (b) below:", 0),
    ("para", "(a) if a Change of Control occurs, the Lender may cancel the Facility and declare the Loan due; and", 1),
    ("para", "(b) paragraph (a) above shall not apply if:", 1),
    ("para", "(i) the Lender has consented in writing; or", 2),
    ("para", "(ii) the Loan is repaid within 30 days.", 2),
    ("heading", "7. FINANCIAL COVENANTS", 0),
    ("para", "7.1 Leverage. The Borrower shall ensure that Leverage in respect of any Relevant Period shall not "
             "exceed 3.50:1.", 0),
    ("para", "7.2 Interest Cover. The Borrower shall ensure that Interest Cover shall not be less than 4.00:1.", 0),
    ("heading", "8. EVENTS OF DEFAULT", 0),
    ("para", "8.1 Non-payment. The Borrower does not pay on the due date any amount payable by it unless payment "
             "is made within 3 Business Days of its due date.", 0),
    ("para", "8.2 Cross default. Any Financial Indebtedness of the Borrower in excess of USD 10,000,000 is not "
             "paid when due.", 0),
    ("para", "8.3 Acceleration. On and at any time after the occurrence of an Event of Default which is "
             "continuing, the Lender may declare the Loan immediately due and payable.", 0),
    ("para", "Section 4.2 of the Insolvency Act shall not apply to any such declaration.", 0),
    ("heading", "9. TAX GROSS-UP", 0),
    ("para", "9.1 Tax gross-up. The Borrower shall make all payments without a Tax Deduction, unless a Tax "
             "Deduction is required by law.", 0),
    ("footnote", "1 Withholding tax rates are subject to the applicable double tax treaty.", 0),
    ("heading", "10. GOVERNING LAW", 0),
    ("para", "This Agreement is governed by English law.", 0),
    ("heading", "SCHEDULE 1", 0),
    ("heading", "CONDITIONS PRECEDENT", 0),
    ("heading", "PART A", 0),
    ("heading", "CORPORATE DOCUMENTS", 0),
    ("para", "1. A copy of the constitutional documents of the Borrower.", 0),
    ("para", "2. A copy of a resolution of the board of directors of the Borrower.", 0),
    ("heading", "PART B", 0),
    ("heading", "OTHER DOCUMENTS", 0),
    ("para", "1. A legal opinion of the legal advisers to the Lender, as referred to in paragraph 2 of Part A of "
             "Schedule 1.", 0),
    ("heading", "SCHEDULE 2", 0),
    ("heading", "REPAYMENT SCHEDULE", 0),
    ("grid", [["Repayment Date", "Repayment Instalment"], ["30 June 2026", "10 per cent."],
              ["31 December 2026", "10 per cent."], ["Termination Date", "80 per cent."]], 0),
]


def build_pdf(path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    width, height = 595, 842
    left, right, line_h = 70, 525, 13
    state = {"page": None, "y": 0.0, "n": 0}

    def new_page():
        page = doc.new_page(width=width, height=height)
        state["n"] += 1
        page.insert_text((left, 30), "Facility Agreement - Execution Version", fontsize=8)
        page.insert_text((width / 2 - 10, height - 25), f"Page {state['n']}", fontsize=8)
        state["page"], state["y"] = page, 70.0
        return page

    def need(h):
        if state["page"] is None or state["y"] + h > height - 80:
            new_page()
        return state["page"]

    def text(t, size=10, bold=False, indent=0, gap=6):
        x0 = left + indent * 28
        lines = max(1, int(len(t) * size * 0.5 / (right - x0)) + 1)
        h = lines * line_h * size / 10 + 6
        page = need(h)
        rect = pymupdf.Rect(x0, state["y"], right, state["y"] + h + 4)
        rc = page.insert_textbox(rect, t, fontsize=size, fontname="hebo" if bold else "helv")
        used = h + 4 - rc if rc >= 0 else h
        state["y"] += used + gap

    def grid(rows, ruled=True):
        col_w = [(right - left) * 0.6, (right - left) * 0.4]
        row_h = 18
        page = need(row_h * len(rows) + 10)
        y = state["y"]
        for r in rows:
            x = left
            for c, w in zip(r, col_w):
                if ruled:
                    page.draw_rect(pymupdf.Rect(x, y, x + w, y + row_h), color=(0, 0, 0), width=0.5)
                page.insert_text((x + 4, y + 12), c, fontsize=9)
                x += w
            y += row_h
        state["y"] = y + 10

    for kind, t, ind in DOC:
        if kind == "title":
            text(t, size=16, bold=True, gap=12)
        elif kind == "heading":
            if t == "SCHEDULE 1" or t == "1. DEFINITIONS AND INTERPRETATION":
                new_page()
            text(t, size=11, bold=True, gap=4)
        elif kind == "toc":
            text(t, size=10)
        elif kind == "grid":
            grid(t, ruled=True)
        elif kind == "aligned":
            grid(t, ruled=False)
        elif kind == "footnote":
            page = state["page"]
            page.insert_text((left, height - 60), t, fontsize=7)
        else:
            text(t, indent=ind)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    doc.close()
    return path


def build_docx(path: Path) -> Path:
    import docx
    from docx.shared import Pt

    d = docx.Document()
    for kind, t, ind in DOC:
        if kind == "title":
            d.add_heading(t, level=0)
        elif kind == "heading":
            d.add_heading(t, level=1 if not t.startswith(("1.1", "1.2")) else 2)
        elif kind == "toc":
            d.add_paragraph(t)
        elif kind in ("grid", "aligned"):
            rows = t
            table = d.add_table(rows=len(rows), cols=len(rows[0]))
            for i, r in enumerate(rows):
                for j, c in enumerate(r):
                    table.cell(i, j).text = c
        elif kind == "footnote":
            continue
        else:
            p = d.add_paragraph(t)
            if ind:
                p.paragraph_format.left_indent = Pt(36 * ind)
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))
    return path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "examples"
    print(build_pdf(out / "sample_loan.pdf"))
    print(build_docx(out / "sample_loan.docx"))
