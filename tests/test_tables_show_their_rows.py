"""Every table says how tall it is, so none hides rows without saying so (December 2026).

st.dataframe shows ten rows when it is given no height, and marks nothing: the twelve-
sleeve tables on Performance, Risk, Capital Deployment and Asset Evaluation ended at the
tenth sleeve. Asset Evaluation's text gave Bitcoin's optimizer weight and named TIPS's
correlation gap, and both rows were among the hidden ones.
"""
from __future__ import annotations

import ast
from pathlib import Path

from src.ui_helpers import TABLE_ROWS_SHOWN, figures_right, table_height

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "pages").glob("*.py"))


def _tables(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("dataframe", "data_editor")
                and ast.unparse(node.func.value) == "st"):
            yield node


def test_every_table_states_its_height() -> None:
    assert sum(1 for p in PAGES for _ in _tables(p)) > 40, "the scan found the tables"
    unstated = [f"{p.name}:{n.lineno}" for p in PAGES for n in _tables(p)
                if not any(k.arg == "height" for k in n.keywords)]
    assert not unstated, (
        f"{unstated} give no height, so st.dataframe shows ten rows and hides the rest. Pass "
        f'height="content", or table_height(rows) for a table that can run long.')


def _every_table():
    """Every st.dataframe and st.data_editor the site draws, by whatever container."""
    for path in [*PAGES, ROOT / "app.py", *sorted((ROOT / "src").rglob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("dataframe", "data_editor")):
                yield path, node


def test_no_table_counts_its_height_in_pixels() -> None:
    """SAA's sleeve table was 35px a row. From 2,200px the type grows and the rows with it,
    so at 3,408px it showed 10 of its 12 sleeves (December 2026). A table of a fixed length
    takes height="content"; table_height(rows) gives a long one a frame that scrolls."""
    assert sum(1 for _ in _every_table()) > sum(1 for p in PAGES for _ in _tables(p))
    pixels = [f"{path.name}:{n.lineno}" for path, n in _every_table() for k in n.keywords
              if k.arg == "height"
              and not (isinstance(k.value, ast.Constant) and k.value.value == "content")
              and not (isinstance(k.value, ast.Call)
                       and ast.unparse(k.value.func) == "table_height")]
    assert not pixels, pixels


def test_a_long_table_scrolls_and_a_short_one_does_not() -> None:
    assert table_height(12) == table_height(TABLE_ROWS_SHOWN) == "content"
    assert table_height(TABLE_ROWS_SHOWN + 1) == 35 * (TABLE_ROWS_SHOWN + 1) + 3


def test_no_dollar_column_is_formatted_with_printf() -> None:
    """A printf format puts the minus after the sign and leaves out the commas. "dollar" does
    neither, and WHOLE_DOLLARS drops the cents."""
    printf = [f"{p.name}:{n.lineno}" for p in PAGES
              for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
              if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("NumberColumn")
              for k in n.keywords
              if k.arg == "format" and isinstance(k.value, ast.Constant)
              and str(k.value.value).startswith("$%")]
    assert not printf, printf
    # A Styler's "${:,.0f}" does the same: the Liquidity page's losses read "$-" and the figure.
    styled = [f"{p.name}:{n.lineno}" for p in PAGES
              for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
              if isinstance(n, ast.Constant) and str(n.value).startswith("${:")]
    assert not styled, styled


def test_a_text_column_of_figures_is_set_flush_right_and_words_are_not() -> None:
    import pandas as pd
    import streamlit as st
    table = pd.DataFrame({
        "beta": ["+0.747", "-0.050", "—"], "usd": ["-$1", "$1.00", None],
        "p": ["0.000", "<0.001", "0.331"], "stars": ["***", "", "*"],
        "starred": ["+0.92***", "-0.05", "+0.21*"],
        "moves": ["Rates +100bps", "Equity -20%", "Credit"],
        "bought": ["2025-05-01", "2025-05-02", "2026-01-05"], "shares": [1.0, 2.0, 3.0]})
    given = {"p": st.column_config.TextColumn("P", width="small")}
    config = figures_right(table, given)
    assert set(config) == {"beta", "usd", "p"}
    assert config["beta"]["alignment"] == config["usd"]["alignment"] == "right"
    assert config["p"] is given["p"], "a column the caller configured is left as it is"
    assert set(figures_right(table.style)) == {"beta", "usd", "p"}
