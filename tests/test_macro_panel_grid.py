"""Macro's panels two to a row from 2,200px (December 2026).

On a big monitor the page was one column of panels, each a chart the width of the
frame, and a section took several screens. Each "####" panel is in a container of its
own now, and each section's panels in one more, which the stylesheet makes a grid of two
columns from 2,200px. Section headings and their notes, the Credit expander, Sector
Leadership and the methodology expanders stay outside the grids, so they keep the full
width. Below 2,200px nothing lays a grid out, so the panels stack as they did.

A section of three or five panels left half a row empty under its last panel, and its
dividers sat at different heights (December 2026). The odd panel out takes both columns
now, the two panels of a row stretch to one height with their dividers at its foot, and
a panel with both columns keeps its text to a readable line.
"""
from __future__ import annotations

import ast
import os
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
MACRO = ROOT / "pages" / "3_Macro.py"
GRID, PANEL = "endow-grid-macro-", "endow-panel-macro-"


def _key(node: ast.AST) -> "str | None":
    """The key of a `with st.container(key=...)`."""
    if isinstance(node, ast.With) and len(node.items) == 1:
        call = node.items[0].context_expr
        if isinstance(call, ast.Call) and ast.unparse(call.func) == "st.container":
            return next((k.value.value for k in call.keywords if k.arg == "key"
                         and isinstance(k.value, ast.Constant)), None)
    return None


def _headings(node: ast.AST, level: str) -> "list[str]":
    """The text of every st.markdown heading of this level under node."""
    return [c.args[0].value for c in ast.walk(node) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == "st.markdown" and c.args
            and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str)
            and c.args[0].value.startswith(level + " ")]


PAGE = ast.parse(MACRO.read_text(encoding="utf-8"))
BODY = next(n for n in PAGE.body if isinstance(n, ast.With)
            and ast.unparse(n.items[0].context_expr) == "col").body
GRID_NODES = [n for n in BODY if (_key(n) or "").startswith(GRID)]


def test_every_panel_is_in_a_container_of_its_own_in_its_sections_grid():
    panels = [p for g in GRID_NODES for p in g.body]
    assert all((_key(p) or "").startswith(PANEL) for p in panels), (
        "a grid holds panels and nothing else")
    for panel in panels:
        assert len(_headings(panel, "####")) == 1, _key(panel)
    assert sum(len(_headings(p, "####")) for p in panels) == len(_headings(PAGE, "####")), (
        "a panel outside every grid")
    keys = [_key(n) for n in ast.walk(PAGE) if _key(n)]
    assert len(keys) == len(set(keys))


def test_each_section_with_panels_has_one_grid_after_its_heading():
    sections = [(i, _headings(s, "###")[0]) for i, s in enumerate(BODY) if _headings(s, "###")
                and isinstance(s, ast.Expr)]
    for (start, name), (end, _) in zip(sections, sections[1:] + [(len(BODY), None)]):
        grids = [n for n in BODY[start:end] if n in GRID_NODES]
        panels = _headings(ast.Module(body=BODY[start:end], type_ignores=[]), "####")
        assert len(grids) == (1 if panels else 0), name


def test_headings_notes_and_expanders_stay_outside_the_grids():
    for grid in GRID_NODES:
        assert _headings(grid, "###") == [], _key(grid)
        assert not any(isinstance(c, ast.Call) and ast.unparse(c.func) == "st.expander"
                       for c in ast.walk(grid)), _key(grid)
    assert not any("Sector Leadership" in h for g in GRID_NODES for h in _headings(g, "####"))


# The stylesheet's rules for the grids are every page's now, and are held by
# tests/test_section_grids.py (December 2026).


# ── rendered ─────────────────────────────────────────────────────────────────

@pytest.fixture
def macro_app(tmp_path, monkeypatch):
    """The page on a demo.db copy, offline, with FRED answering every series."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    import src.config as config
    import src.db as db
    import src.macro as macro
    import src.prices as prices

    copy = tmp_path / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    monkeypatch.setattr(config, "IS_DEMO", True)
    monkeypatch.setattr(db, "DB_PATH", copy)
    monkeypatch.setattr(db, "_migrated_paths", set())
    monkeypatch.setattr(db, "_RUNTIME_CACHE", None)
    monkeypatch.setattr(prices._SESSION, "get",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))

    def answered(series_id, start_date, end_date=None):
        idx = pd.date_range(max(pd.Timestamp(start_date), pd.Timestamp("1990-01-01")),
                            "2026-07-17", freq="W-FRI")
        return pd.Series(np.linspace(1.0, 3.0, len(idx)), index=idx, name=series_id)

    monkeypatch.setattr(macro, "fetch_fred_series", answered)
    st.cache_data.clear()
    at = AppTest.from_file(str(MACRO), default_timeout=600).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    yield at
    st.cache_data.clear()


def block_key(node) -> str:
    """The key a block was given (st.container(key=...)), or ""."""
    from streamlit.runtime.state.common import user_key_from_element_id
    from streamlit.testing.v1.element_tree import Block

    return isinstance(node, Block) and user_key_from_element_id(
        getattr(node.proto, "id", "") or "") or ""


@pytest.fixture
def rendered(macro_app):
    """Every element of the rendered page with its grid and panel, and every expander."""
    from streamlit.testing.v1.element_tree import Block

    at = macro_app
    key = block_key

    def walk(node, grid=None, panel=None):
        """Every element, with the grid and the panel it is in."""
        if key(node).startswith(GRID):
            grid = key(node)
        if key(node).startswith(PANEL):
            panel = key(node)
        if isinstance(node, Block):
            for child in node.children.values():
                yield from walk(child, grid, panel)
        else:
            yield node, grid, panel

    def walk_blocks(node, grid=None):
        """Every block, with the grid it is in."""
        if key(node).startswith(GRID):
            grid = key(node)
        if isinstance(node, Block):
            yield node, grid, None
            for child in node.children.values():
                yield from walk_blocks(child, grid)

    expanders = [(n.label, g) for n, g, _ in walk_blocks(at.main) if n.type == "expander"]
    return list(walk(at.main)), expanders


def test_on_the_page_every_panel_heading_is_in_a_panel_in_a_grid(rendered):
    elements, expanders = rendered
    headings = [(e.value, g, p) for e, g, p in elements
                if e.type == "markdown" and e.value.startswith("#### ")]
    assert len(headings) >= 20
    assert [h for h, g, p in headings if not (g and p)] == []
    assert len({p for _, _, p in headings}) == len(headings), "two headings in one panel"
    sections = [(e.value, g) for e, g, p in elements
                if e.type == "markdown" and e.value.startswith("### ")]
    assert len(sections) >= 9 and [s for s, g in sections if g] == []
    assert len(expanders) >= 4, expanders
    assert [label for label, g in expanders if g] == []
