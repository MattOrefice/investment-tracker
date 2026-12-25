"""Every page sits in one frame, drawn once by app.py's stylesheet (December 2026).

Each page drew its own, by putting its content in the middle of three columns inside
Streamlit's wide padding. The header and the demo banner ran past the content on both
sides, and on a laptop the content had a little over half the window: a table beside a
chart on Performance was cut off before its last columns.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "pages").glob("*.py"))
APP = (ROOT / "app.py").read_text(encoding="utf-8")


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


def test_the_stylesheet_draws_the_frame_and_the_wide_one():
    assert re.search(r"\.block-container \{\s*max-width: \d+rem;\s*margin: 0 auto;", APP)
    assert ".block-container:has(.st-key-endow-wide-page)" in APP
    source = (ROOT / "src" / "ui_helpers.py").read_text(encoding="utf-8")
    assert 'st.container(key="endow-wide-page")' in source, "wide_page() sets the mark it reads"
