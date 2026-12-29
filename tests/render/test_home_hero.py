"""Home's top: the name, the four figures and the text in one block (December 2026).

On a big monitor the three stood one under another in a narrow strip, and the figures
sat below the fold of a page that had room for them beside the name. From 1,800px the
stylesheet sets them in two columns: the name above the text on the left, the figures
two to a row on the right. Below 1,800px nothing sets the block's layout, so the three
stack as they did.

The stylesheet finds each of the three by what it holds, so the render is checked for
exactly that: each rule picks one block, and the three are the ones it names.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from streamlit.runtime.state.common import user_key_from_element_id
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.element_tree import Block

from tests.stylesheets import rules, stylesheet

ROOT = Path(__file__).resolve().parent.parent.parent
HERO = ".st-key-endow-hero"
WIDE = "@media (min-width: 1800px)"
RULES = rules(stylesheet("_landing_page_render"))


def _classes(node) -> "set[str]":
    """The classes a markdown element's HTML gives, as a selector reads them."""
    return {c for attr in re.findall(r'class="([^"]*)"', node.value) for c in attr.split()}


# Each of the three blocks, as the stylesheet picks it, and how the render shows it.
PICKS = {
    f"{HERO} > :has(.endow-title)": lambda n: n.type == "markdown" and "endow-title" in _classes(n),
    f"{HERO} > :has([data-testid=\"stMetric\"])": lambda n: isinstance(n, Block) and any(
        e.type == "metric" for e in n),
    f"{HERO} > :has(.endow-intro)": lambda n: n.type == "markdown" and "endow-intro" in _classes(n),
}


@pytest.fixture(scope="module")
def hero() -> "list":
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    found = [node for node in at.main if isinstance(node, Block)
             and user_key_from_element_id(getattr(node.proto, "id", "") or "") == "endow-hero"]
    assert len(found) == 1, f"{len(found)} blocks keyed endow-hero"
    return list(found[0].children.values())


def test_the_hero_holds_the_name_the_figures_and_the_text_in_that_order(hero):
    assert len(hero) == 3, [getattr(n, "type", n) for n in hero]
    for node, (selector, picks) in zip(hero, PICKS.items()):
        assert picks(node), selector
    assert [e.type for e in hero[1]].count("metric") == 4


def test_each_rule_picks_one_block_of_the_three(hero):
    """A block that held two of the marks would take two places in the grid."""
    for selector, picks in PICKS.items():
        assert [picks(n) for n in hero].count(True) == 1, selector


def test_from_1800px_the_hero_is_a_grid_of_two_columns():
    assert RULES[WIDE, HERO] == {
        "display": "grid",
        "grid-template-columns": "minmax(0, 13fr) minmax(0, 10fr)",
        "column-gap": "4rem",
        "row-gap": "1rem",
        "align-items": "start",
    }
    name, figures, text = PICKS
    assert RULES[WIDE, name]["grid-area"] == "1 / 1"
    assert RULES[WIDE, text]["grid-area"] == "2 / 1"
    assert RULES[WIDE, figures]["grid-area"] == "1 / 2 / span 2"


def test_from_1800px_the_texts_lines_run_to_the_figures():
    """Every page stops a paragraph at 100ch. In the hero the text has a column of its own
    beside the figures, and at 100ch it stopped short of them (December 2026)."""
    lines = f'{HERO} [data-testid="stMarkdownContainer"] > p'
    assert RULES[WIDE, lines] == {"max-width": "none"}
    assert ("", lines) not in RULES, "below 1,800px the hero's text keeps its measure"


def test_there_the_figures_sit_two_to_a_row_on_a_panel():
    figures = RULES[WIDE, list(PICKS)[1]]
    assert figures["background-color"] == "#f8fafb"
    assert figures["border-top"] == "3px solid #1e3a5f"
    assert figures["padding"] == "1.4rem 1.6rem 0.4rem"
    column = RULES[WIDE, f'{HERO} [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]']
    assert column["flex"].startswith("1 1 calc(50% - 0.5rem)")
    assert column["min-width"].startswith("calc(50% - 0.5rem)")
    assert RULES[WIDE, f'{HERO} [data-testid="stHorizontalBlock"]']["flex-wrap"] == "wrap"


def test_below_1800px_nothing_lays_the_hero_out():
    """So the three stack as they did before the block held them."""
    assert [key for key in RULES if HERO in key[1] and key[0] != WIDE] == []
