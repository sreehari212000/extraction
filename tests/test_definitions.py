from contract_extractor.definitions import find_definitions, is_definitions_clause, related_definitions
from contract_extractor.models import Clause


def test_block_and_inline_definitions():
    defs_clause = Clause(
        clause_id="c1",
        title="Definitions",
        text='"Cap Rate" means 6% per annum.\n“Reset Date” shall mean each 1 March.\n(a) "Margin" means 2%.',
    )
    op = Clause(
        clause_id="c2",
        number="4",
        text='The rate shall not exceed the Cap Rate (the "Capped Rate"). It resets on each Reset Date.',
    )
    other = Clause(clause_id="c3", text="Interest is the Capped Rate plus the Margin.")
    defs = find_definitions([defs_clause, op, other])
    assert set(defs) == {"Cap Rate", "Reset Date", "Margin", "Capped Rate"}
    assert defs["Capped Rate"].clause_id == "c2"
    assert [d.term for d in related_definitions(op, defs)] == ["Cap Rate", "Reset Date"]
    assert [d.term for d in related_definitions(other, defs)] == ["Capped Rate", "Margin"]
    assert is_definitions_clause(defs_clause) and not is_definitions_clause(op)
