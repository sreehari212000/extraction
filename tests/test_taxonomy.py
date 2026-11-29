import pytest

from contract_extractor.models import Clause
from contract_extractor.taxonomy import default_taxonomy, score_clause


def _c(text, title=None):
    return Clause(clause_id="c1", title=title, text=text)


@pytest.mark.parametrize(
    "text,category",
    [
        ("The Holder has the right to convert the Notes into Ordinary Shares at the Conversion Price.", "conversion_equity"),
        ("The Borrower may prepay the Loan subject to a prepayment premium of 2%.", "issuer_call_prepayment"),
        ("Each Noteholder may require the Issuer to redeem its Notes on the Put Date.", "holder_put"),
        ("If SOFR is less than zero it shall be deemed to be zero.", "interest_cap_floor"),
        ("Rent shall be adjusted annually by reference to the Consumer Price Index.", "index_inflation_linked"),
        ("The price per tonne is the monthly average Brent price published by Platts.", "commodity_linked"),
        ("Amounts shall be converted into EUR at the spot rate of exchange.", "foreign_currency"),
        ("Upon a Credit Event in respect of the Reference Entity, the principal is written down.", "credit_linked"),
        ("The margin shall step-up by 0.25% following a rating downgrade.", "leverage_stepup"),
        ("The Borrower may extend the maturity; an option to extend applies once.", "term_extension"),
    ],
)
def test_category_detection(text, category):
    s = score_clause(_c(text))
    assert category in s.ed_categories[:2]
    assert s.ed_score >= 3


def test_boilerplate_scores_zero():
    s = score_clause(_c("This Agreement is governed by English law. Notices shall be in writing."))
    assert s.ed_score == 0


def test_repeats_are_capped():
    s = score_clause(_c("prepay " * 20))
    assert s.category_scores["issuer_call_prepayment"] == 2 * 3


def test_taxonomy_loads_all_kinds():
    t = default_taxonomy()
    kinds = {c.kind for c in t.categories.values()}
    assert kinds == {"embedded_derivative", "host"}
