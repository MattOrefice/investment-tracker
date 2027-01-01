"""One stylesheet lays every page out on one grid: assets/site.css (December 2026).

Each page drew its own frame, then sections sat two to a row by rules of their own, and on a
big monitor nothing on one page lined up with anything on the next. A page is a head, a strip
of key figures, a row of notes and sections now, on a grid of three columns, two in a narrower
window and one on a laptop or a phone.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.stylesheets import px, rules, stylesheet

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "pages").glob("*.py"))
RULES = rules(stylesheet())
TWO, THREE = "@media (min-width: 1700px)", "@media (min-width: 2300px)"
THIRDS, EVEN, LEAD, TAIL, SPAN = (f'[class*="st-key-fs-row-{kind}"]'
                                  for kind in ("thirds", "even", "lead", "tail", "span"))
ONE_THIRD = "minmax(0, 1fr)"


def test_app_puts_it_on_every_page_before_the_page_runs():
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    writes = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and "site.css" in ast.unparse(n))
    called = next(n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
                  and ast.unparse(n.func) == writes.name)
    runs = next(n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
                and ast.unparse(n.func) == "nav.run")
    assert called < runs


def test_a_bigger_window_gets_bigger_type_from_1920px():
    """16px to 1,920px, 19.7px in a 3,408px window (a 2,560px monitor at 75%), 20px at most.
    Every size in the file is in rem, so all of them grow together."""
    size = RULES["@media (min-width: 1920px)", "html"]["font-size"]
    assert px(size, vw=1920) == 16
    assert px(size, vw=3408) == pytest.approx(19.72, abs=0.01)
    assert px(size, vw=3840) == 20 == px(size, vw=5120)
    assert ("", "html") not in RULES, "below 1,920px the type is the browser's"


def test_a_row_of_sections_is_one_column_then_two_then_three():
    row = f":is({THIRDS}, {EVEN}, {LEAD})"
    assert RULES[TWO, row]["display"] == "grid"
    assert RULES[TWO, row]["grid-template-columns"] == f"repeat(2, {ONE_THIRD})"
    assert RULES[THREE, f"{THIRDS}:has(> :nth-child(3))"] == {
        "grid-template-columns": f"repeat(3, {ONE_THIRD})"}
    laid_out = {media for (media, selector), declared in RULES.items()
                if "fs-row-" in selector and "grid-template-columns" in declared}
    assert laid_out == {TWO, THREE}, "below 1,700px a page's sections stack, in its order"


def test_a_wide_section_is_two_of_the_three_columns():
    """So whatever stands beside it starts where the third column of every other row does."""
    root = RULES["", ":root"]
    assert root["--two-cols"] == (
        "calc((100% - 2 * var(--col-gap)) / 3 * 2 + var(--col-gap))")
    wide_first = f"var(--two-cols) {ONE_THIRD}"
    assert RULES[TWO, LEAD]["grid-template-columns"] == wide_first
    assert RULES[THREE, SPAN]["grid-template-columns"] == wide_first
    assert RULES[THREE, TAIL]["grid-template-columns"] == f"{ONE_THIRD} var(--two-cols)"
    assert RULES["@media (min-width: 1300px)", ".st-key-fs-head"]["grid-template-columns"] == (
        wide_first), "the page's head ends where the third column starts"
    for media in (TWO, THREE):
        for (where, selector), declared in RULES.items():
            if where == media and "fs-row-" in selector and "column-gap" in declared:
                assert declared["column-gap"] == "var(--col-gap)", selector


def test_a_row_beside_a_pinned_name_is_a_whole_number_of_pixels_tall():
    """A table wider than a narrow window scrolls under its names, and a browser rounds a
    pinned cell's edge apart from the rest of its row. Rows of 34.5px lost the rule under a
    name and set the last one a pixel off (December 2026)."""
    narrow, table = "@media (max-width: 1299px)", '[class*="st-key-fs-table-"]'
    assert {media for (media, selector), declared in RULES.items()
            if "fs-table-" in selector and declared.get("position") == "sticky"} == {narrow}
    line = px(RULES[narrow, f"{table} table"]["line-height"])
    padding = px(RULES[narrow, f"{table} :is(th, td)"]["padding-block"])
    assert (line, padding) == (20, 7)


def test_a_narrow_columns_name_is_given_room_where_the_names_are_pinned():
    """At 390px Policy Backtest's "vs. S&P 500, pp" ran to four lines in a column no wider
    than its figures. Every column but the names is at least 4rem wide, in the narrow
    windows where a table may scroll, and only there (December 2026)."""
    narrow = "@media (max-width: 1299px)"
    column = '[class*="st-key-fs-table-"] thead th:not(:first-child)'
    assert RULES[narrow, column] == {"min-width": "4rem"}
    assert [media for (media, selector), declared in RULES.items()
            if selector == column and "min-width" in declared] == [narrow]


def test_a_charts_key_wraps_on_a_phone():
    """Policy Backtest's runs to 402px, and a line that cannot wrap made the page 12px wider
    than the phone."""
    assert RULES["@media (max-width: 640px)", ".fs-legend span"]["white-space"] == "normal"


def test_the_rules_find_a_page_by_what_streamlit_keeps():
    """A release renames every st-emotion-cache-* class, and the page would lose its layout."""
    assert "emotion-cache" not in re.sub(r"/\*.*?\*/", "", stylesheet(), flags=re.S)


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_no_page_frames_itself_or_carries_rules_of_its_own(path):
    """`_, col, _ = st.columns([1, 8, 1])`: the outer two hold nothing. And no page writes a
    <style>: a layout is asked for with a helper."""
    source = path.read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Tuple)
                and "st.columns" in ast.unparse(node.value)):
            names = [ast.unparse(t) for t in node.targets[0].elts]
            assert not (names[0] == names[-1] == "_"), f"{path.name}:{node.lineno}"
    assert "<style" not in source


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_every_page_opens_with_the_shared_head(path):
    calls = [ast.unparse(n.func) for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
             if isinstance(n, ast.Call)]
    assert calls.count("page_head") == 1
