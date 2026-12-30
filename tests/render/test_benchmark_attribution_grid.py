"""Benchmark Attribution two to a row from 2,200px (December 2026).

The regression table, its caption, the four fit tiles and the two window captions sit in
one panel; the Interpretation, with any warning over it, in the other. Each ends in a
divider: the one that stood between them, and the one before Factor Definitions. The
Factor Definitions box keeps the full width and sets its four definitions in four
columns, each name in bold over its definition, where a table of two columns filled a
third of the box. The Interpretation names the regression table without "above": from
2,200px the table sits beside it. Below 2,200px the page stacks in the order it had.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, heading, rendered, rendered_grids

PAGE = ROOT / "pages" / "6_Benchmark_Attribution.py"
P = "endow-panel-benchmark-"
DEFINED = ["Bench-RF", "HML", "SMB", "RMW"]

pytestmark = pytest.mark.usefixtures("frozen_book_module")


def _render():
    import streamlit as st
    st.cache_data.clear()
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.fixture(scope="module")
def page(frozen_book_module):
    return _render()


@pytest.fixture(scope="module")
def gapped(frozen_book_module, ledger_alone_module):
    """Without the simulated years the page reads the Brinson-Fachler cross-reference, and
    a warning it brings goes over the Interpretation: here a price gap and a benchmark gap."""
    import src.attribution as attribution
    real = attribution.brinson_fachler_period

    def with_gaps(*args, **kwargs):
        df = real(*args, **kwargs)
        df.attrs["price_gaps"] = [("XYZ", "2026-03-02")]
        df.attrs["benchmark_gaps"] = [("US Large Core", "VOO", "2026-03-02")]
        return df
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(attribution, "brinson_fachler_period", with_gaps)
        yield _render()


def _in(elements, panel):
    return [e for e, inside in elements if inside and inside[-1] == panel]


def test_the_regression_beside_its_interpretation(page):
    assert rendered_grids(page) == {
        "endow-grid-benchmark": [f"{P}regression", f"{P}interpretation"]}


def test_the_regression_panel_holds_the_table_its_fit_and_its_window(page):
    kinds = [e.type if e.type != "caption" else "caption: " + " ".join(str(e.value).split()[:2])
             for e in _in(rendered(page), f"{P}regression")]
    assert kinds == ["dataframe", "caption: \\* p", "metric", "metric", "metric",
                     "metric", "caption: Sample window:", "caption: The regression",
                     "divider"], kinds


@pytest.mark.parametrize("which, warnings", [("page", 0), ("gapped", 2)])
def test_the_interpretation_panel_has_its_warnings_over_it_and_ends_in_a_divider(
        which, warnings, request):
    at = request.getfixturevalue(which)
    shown = _in(rendered(at), f"{P}interpretation")
    first = next(i for i, e in enumerate(shown) if heading(e) == "Interpretation")
    assert [e.type for e in shown[:first]] == ["warning"] * warnings
    assert "warning" not in [e.type for e in shown[first:]]
    assert [e.type for e in shown].count("divider") == 1 and shown[-1].type == "divider"
    assert len(shown) - first >= 4, "the reading and its sentences"


def test_the_interpretation_names_the_table_without_above(page):
    text = " ".join(str(e.value) for e in _in(rendered(page), f"{P}interpretation"))
    assert "The regression table gives the loadings and their significance." in text
    assert "table above" not in text and "above gives" not in text


def test_the_factor_definitions_keep_the_width_four_columns_each_name_over_its_words(page):
    elements = rendered(page)
    box = next(i for i, (e, _) in enumerate(elements)
               if e.type == "markdown" and e.value == "**Factor Definitions**")
    assert not elements[box][1], "outside every grid"
    defined = [e for e, _ in elements[box + 1:box + 5]]
    assert [e.type for e in defined] == ["markdown"] * 4
    for e, name in zip(defined, DEFINED):
        assert e.value.startswith(f"**{name}**  \n") and len(e.value) > len(name) + 20, e.value
    assert "|" not in " ".join(e.value for e in defined), "no table"
    one_each = [[d.value] for d in defined]
    holders = [c for c in page.columns
               if [getattr(e, "value", None) for e in c.children.values()] in one_each]
    assert len(holders) == 4, "one definition to a column"
