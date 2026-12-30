"""Sections two to a row from 2,200px, on every page that asks: app.py's rules (December 2026).

Macro was first: each "####" panel in a container of its own, a section's panels in a
grid. The rules read any page's keys now (tests/section_grids.py says how a page writes
them), and two more kinds of container join them: a list of expanders, two to a row, and
long text in two columns. Below 2,200px nothing lays them out, so a page stacks as it did.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.section_grids import COLUMNS, GRID, LIST, PANEL, ROOT, source_keys, stretched_charts
from tests.stylesheets import rules, stylesheet

RULES = rules(stylesheet("_inject_global_styles"))
BIG = "@media (min-width: 2200px)"
GRIDS = f'[class*="st-key-{GRID}"]'
PANELS = f'[class*="st-key-{PANEL}"]'
LISTS = f'[class*="st-key-{LIST}"]'
TEXT = f'[class*="st-key-{COLUMNS}"]'
ODD_ONE_OUT = f"{GRIDS} > :last-child:nth-child(odd)"
PAGES = sorted((ROOT / "pages").glob("*.py"))


def test_from_2200px_a_grid_is_two_columns_and_the_odd_panel_out_takes_both():
    """A grid of one, three or five panels leaves its last panel alone on a row, and that
    panel takes both columns rather than leave half the row empty. Streamlit's container
    sets align-items to start, so the grid sets stretch: the two panels of a row are as
    tall as each other."""
    assert RULES[BIG, GRIDS] == {
        "display": "grid",
        "grid-template-columns": "repeat(2, minmax(0, 1fr))",
        "column-gap": "3.5rem",
        "align-items": "stretch",
    }
    assert RULES[BIG, ODD_ONE_OUT] == {"grid-column": "1 / -1"}


def test_from_2200px_the_dividers_under_a_rows_panels_line_up():
    """A panel that ends in a divider puts it at the panel's foot, so in a panel shorter
    than its neighbour the two dividers under a row sit at one height."""
    assert RULES[BIG, f"{PANELS} > :last-child:has(hr)"] == {"margin-top": "auto"}


def test_from_2200px_a_panel_with_both_columns_keeps_its_text_readable():
    text = ':is([data-testid="stMarkdown"], [data-testid="stCaptionContainer"]) p'
    assert RULES[BIG, f"{ODD_ONE_OUT} {text}"] == {"max-width": "62rem"}


def test_from_2200px_a_list_of_expanders_sits_two_to_a_row_each_as_tall_as_itself():
    """Opening one expander makes its own cell taller, not its neighbour's."""
    assert RULES[BIG, LISTS] == {
        "display": "grid",
        "grid-template-columns": "repeat(2, minmax(0, 1fr))",
        "column-gap": "3.5rem",
        "align-items": "start",
    }


def test_from_2200px_long_text_runs_in_two_columns_a_rem_apart_as_it_stacked():
    """A container stacks its elements a rem apart with a flex gap, which a block of
    columns does not have: the margin keeps the space."""
    assert RULES[BIG, TEXT] == {"display": "block", "columns": "2", "column-gap": "3.5rem"}
    assert RULES[BIG, f"{TEXT} > * + *"] == {"margin-top": "1rem"}


def test_below_2200px_nothing_lays_them_out():
    assert [key for key in RULES if key[0] != BIG and any(
        f"st-key-{kind}" in key[1] for kind in (GRID, PANEL, LIST, COLUMNS))] == []


def test_the_rules_read_every_pages_keys_and_name_no_page():
    """Macro's rules named Macro's keys. Each page writes its own, and one set of rules
    reads them all. A rule of a page's own is for what no other page has: Policy
    Backtest's order is the one."""
    assert not [key for key in RULES if "-macro-" in key[1]]


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_a_panel_is_made_in_a_grid_and_a_grid_holds_only_panels(path: Path):
    """A panel outside a grid stays full width, and anything else written into a grid
    takes a panel's place in it: each a mistake the page would show only from 2,200px."""
    found = source_keys(path)
    for _, inside in found:
        for outer, inner in zip(("",) + inside, inside):
            assert inner.startswith(PANEL) == outer.startswith(GRID), (path.name, inside)
    written = [ast.unparse(node)[:60] for node, inside in found
               if isinstance(node, ast.Expr) and inside and inside[-1].startswith(GRID)]
    assert not written, (path.name, written)


def _page(tmp_path: Path, source: str) -> Path:
    page = tmp_path / "page.py"
    page.write_text(source, encoding="utf-8")
    return page


def test_a_panel_keyed_by_an_f_string_is_read(tmp_path):
    """Factor Profile makes a panel for each sleeve in a loop. Read as literals only, its
    panels were in no container, and the check above passed on nothing."""
    page = _page(tmp_path, (
        'grid = st.container(key="endow-grid-x")\n'
        "for k in keys:\n"
        '    with grid.container(key=f"endow-panel-x-{k}"):\n'
        '        st.plotly_chart(fig, height="stretch")\n'))
    assert stretched_charts(page) == [("endow-grid-x", "endow-panel-x-{}")]


def test_a_name_bound_again_follows_its_new_value(tmp_path):
    """SAA and Asset Evaluation write `col = st.container()` after a panel was `col`, and
    Asset Evaluation's sections 8 and 9 are `col = _drawdowns`. Kept bound, every later
    section read as inside the panel before it."""
    page = _page(tmp_path, (
        'grid = st.container(key="endow-grid-y")\n'
        'col = grid.container(key="endow-panel-y-a")\n'
        'shared = grid.container(key="endow-panel-y-b")\n'
        "col = shared\n"
        "with col:\n"
        '    st.plotly_chart(b, height="stretch")\n'
        "col = st.container()\n"
        "with col:\n"
        '    st.plotly_chart(c, height="stretch")\n'))
    assert stretched_charts(page) == [("endow-grid-y", "endow-panel-y-b"), ()]
