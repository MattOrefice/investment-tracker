"""The SAA page's endowment comparison (src/endowment_benchmarks.py)."""
import pytest

from src import endowment_benchmarks as eb
from src.endowment_benchmarks import (
    CATEGORIES,
    PORTFOLIO_LABEL,
    PRINCETON,
    PRINCETON_TOTAL,
    YALE,
    YALE_TOTAL,
    alternatives_share,
    entities,
    source_line,
    this_portfolio_targets,
)

# The portfolio row reads asset_classes, so every test that reaches it is pinned
# to the demo book.
pytestmark = pytest.mark.usefixtures("use_demo_db")


@pytest.mark.parametrize("statement, total", [(YALE, YALE_TOTAL), (PRINCETON, PRINCETON_TOTAL)],
                         ids=["Yale", "Princeton"])
def test_an_endowments_lines_add_up_to_the_total_its_statements_print(statement, total):
    """Every line of the note is in a category once: a line left out, counted twice or
    mistyped breaks the sum."""
    lines = [v for group in statement.lines.values() for _, v in group]
    assert sum(lines) == pytest.approx(total, rel=1e-9)
    assert set(statement.lines) == set(CATEGORIES)


def test_the_shares_are_the_statements_not_typed_percentages():
    """The typed rows: Yale 9 / 35 / 22 / 25, Princeton 25 / 32 / 21 / 11."""
    assert {c: round(w) for c, w in YALE.weights().items()} == {
        "Public Equity": 21, "Private Equity / VC": 45, "Absolute Return / HF": 13,
        "Real Assets": 11, "Fixed Income": 4, "Cash and Other": 5}
    assert {c: round(w) for c, w in PRINCETON.weights().items()} == {
        "Public Equity": 18, "Private Equity / VC": 42, "Absolute Return / HF": 26,
        "Real Assets": 11, "Fixed Income": 0, "Cash and Other": 4}
    assert (round(alternatives_share(YALE)), round(alternatives_share(PRINCETON))) == (69, 78)


def test_every_row_sums_to_100_over_the_same_categories():
    for name, alloc in entities().items():
        assert set(alloc) == set(CATEGORIES), name
        assert sum(alloc.values()) == pytest.approx(100.0, abs=0.01), name
        assert all(w >= 0 for w in alloc.values()), name


def test_the_caption_names_each_document_its_note_and_when_it_was_read():
    line = source_line()
    assert "Yale University Financial Report 2023–2024, note 2" in line
    assert "Princeton University Consolidated Financial Statements, June 30, 2024 and 2023" in line
    assert eb.READ_ON in line


def test_this_portfolio_holds_no_private_equity_or_hedge_funds():
    row = this_portfolio_targets()
    assert row["Private Equity / VC"] == row["Absolute Return / HF"] == 0.0
    assert row["Public Equity"] > 60.0


def test_this_portfolio_is_the_saa_targets_not_a_typed_allocation():
    """The row was a typed-in 78 / 10 / 10 / 2-cash beside an SAA of 80 / 10 / 10."""
    from src.db import get_connection
    with get_connection() as conn:
        parents = {r["name"]: float(r["target_weight"]) * 100 for r in conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NULL")}
    row = this_portfolio_targets()
    assert row["Public Equity"] == pytest.approx(parents["Equity"])
    assert row["Fixed Income"] == pytest.approx(parents["Income"])
    assert row["Real Assets"] == pytest.approx(parents["Real Assets"])
    assert row["Cash and Other"] == pytest.approx(parents["Cash"]) == 0.0
    assert list(entities())[-1] == PORTFOLIO_LABEL == "This Portfolio (SAA targets)"


def test_an_unmapped_parent_with_a_target_raises(monkeypatch):
    monkeypatch.setattr(eb, "PARENT_TO_CATEGORY",
                        {k: v for k, v in eb.PARENT_TO_CATEGORY.items() if k != "Income"})
    with pytest.raises(ValueError, match="'Income'"):
        eb.this_portfolio_targets()
