"""Every page sits in one frame, drawn once by app.py's stylesheet (December 2026).

Each page drew its own, by putting its content in the middle of three columns inside
Streamlit's wide padding. The header and the demo banner ran past the content on both
sides, and on a laptop the content had a little over half the window: a table beside a
chart on Performance was cut off before its last columns.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.stylesheets import px, rules, stylesheet

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "pages").glob("*.py"))


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_no_page_frames_itself_with_empty_side_columns(path):
    """`_, col, _ = st.columns([1, 8, 1])`: the outer two hold nothing."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Tuple)
                and "st.columns" in ast.unparse(node.value)):
            names = [ast.unparse(t) for t in node.targets[0].elts]
            assert not (names[0] == names[-1] == "_"), f"{path.name}:{node.lineno}"


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_every_page_names_itself_with_st_title(path):
    """Three pages used a Markdown "##", a size smaller than the other pages' titles."""
    assert "st.title(" in path.read_text(encoding="utf-8")


RULES = rules(stylesheet("_inject_global_styles"))
FRAME = RULES["", '[data-testid="stMain"] .block-container']
WIDE = RULES["", '[data-testid="stMain"] .block-container:has(.st-key-endow-wide-page)']
BIG = "@media (min-width: 2200px)"
SIDEBAR = '[data-testid="stSidebar"][aria-expanded="true"]'


def test_the_stylesheet_draws_the_frame_and_the_wide_one():
    """On a big monitor both take 92% of the main area, between the old width and a cap:
    at 68rem a 3,408px window, a 2,560px monitor at 75%, left two thirds of it empty, and
    at 82% up to 100rem it still left 40% (December 2026)."""
    assert FRAME["max-width"] == "min(132rem, max(68rem, 92%))"
    assert FRAME["margin"] == "0 auto"
    assert WIDE["max-width"] == "min(132rem, max(90rem, 92%))"
    source = (ROOT / "src" / "ui_helpers.py").read_text(encoding="utf-8")
    assert 'st.container(key="endow-wide-page")' in source, "wide_page() sets the mark it reads"


def test_from_2200px_the_type_and_the_open_sidebar_grow():
    assert RULES[BIG, "html"]["font-size"] == "clamp(16px, 5.9px + 0.472vw, 24px) !important"
    assert RULES[BIG, SIDEBAR]["min-width"] == "18.75rem", (
        "at 19px a 300px sidebar cuts off \"Policy Backtest (hypothetical)\"")


# Streamlit's open sidebar, and the main area beside it on a 1,440px laptop. Measured on
# main on December 28, 2026, at 1,440 and 3,408 wide.
SIDEBAR_PX = 300
LAPTOP_MAIN_PX = 1440 - SIDEBAR_PX


@pytest.mark.parametrize("main_px", [390, LAPTOP_MAIN_PX], ids=["phone", "laptop"])
def test_on_a_laptop_and_a_phone_the_frames_are_the_width_they_were(main_px):
    """The new widths reduce to the old 68rem and 90rem wherever the main area is no wider
    than a 1,440px laptop's: the rule changes only what is wider."""
    for width in range(main_px + 1):
        assert px(FRAME["max-width"], of=width) == px("68rem"), width
        assert px(WIDE["max-width"], of=width) == px("90rem"), width


def test_the_type_and_the_sidebar_barely_move_where_they_start_to_grow():
    """At 2,200px the rule gives about what the page had without it: 16.3px against the
    browser's 16px, and a 305px sidebar against 300. It grows from there, to 22px at
    3,408px, and stops at 24px, from about 3,835px."""
    font = RULES[BIG, "html"]["font-size"]
    assert 16 < px(font, vw=2200) < 16.3
    assert px(font, vw=2400) > px(font, vw=2200)
    assert px(font, vw=3408) == pytest.approx(22, abs=0.05)
    assert px(font, vw=3830) < 24 == px(font, vw=3840) == px(font, vw=5120)
    assert abs(px(RULES[BIG, SIDEBAR]["min-width"], rem=px(font, vw=2200)) - SIDEBAR_PX) < 6


def test_a_3408px_window_gives_the_frame_92_percent_of_its_main_area():
    """The case this was for: the frame was 1,088px of a 3,052px main area, then 1,900px.
    At 22px the sidebar is 412px, and the frame 92% of the 2,996px beside it, inside the
    132rem cap."""
    rem = px(RULES[BIG, "html"]["font-size"], vw=3408)
    main = 3408 - px(RULES[BIG, SIDEBAR]["min-width"], rem=rem)
    for frame in (FRAME, WIDE):
        assert px(frame["max-width"], rem=rem, of=main) == pytest.approx(0.92 * main)
        assert 0.92 * main < px("132rem", rem=rem)
    assert round(px(FRAME["max-width"], rem=rem, of=main)) == 2756
