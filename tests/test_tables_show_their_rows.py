"""Every table says how tall it is, so none hides rows without saying so (December 2026).

st.dataframe shows ten rows when it is given no height, and marks nothing: the twelve-
sleeve tables on Performance, Risk, Capital Deployment and Asset Evaluation ended at the
tenth sleeve. Asset Evaluation's text gave Bitcoin's optimizer weight and named TIPS's
correlation gap, and both rows were among the hidden ones. A table of figures shows every row
now (ui_helpers.figures_table), and st.dataframe is kept for the few that scroll or are typed
into.
"""
from __future__ import annotations

import ast
from pathlib import Path

from src.ui_helpers import TABLE_ROWS_SHOWN, table_height

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "pages").glob("*.py"))


def _tables():
    """Every st.dataframe and st.data_editor the site draws, by whatever container."""
    for path in [*PAGES, ROOT / "app.py", *sorted((ROOT / "src").rglob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("dataframe", "data_editor")):
                yield path, node


def test_every_table_states_its_height() -> None:
    assert sum(1 for _ in _tables()) >= 6, "the scan found the tables"
    unstated = [f"{path.name}:{n.lineno}" for path, n in _tables()
                if not any(k.arg == "height" for k in n.keywords)]
    assert not unstated, (
        f"{unstated} give no height, so st.dataframe shows ten rows and hides the rest. Pass "
        f'height="content", or table_height(rows) for a table that can run long.')


def test_no_table_counts_its_height_in_pixels() -> None:
    """SAA's sleeve table was 35px a row. From 2,200px the type grows and the rows with it,
    so at 3,408px it showed 10 of its 12 sleeves (December 2026). A table of a fixed length
    takes height="content"; table_height(rows) gives a long one a frame that scrolls."""
    pixels = [f"{path.name}:{n.lineno}" for path, n in _tables() for k in n.keywords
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


def test_dollars_puts_the_minus_before_the_sign_and_none_on_nothing() -> None:
    from src.prose_helpers import dollars
    assert [dollars(v) for v in (1250.4, -40, -0.4, 0)] == ["$1,250", "-$40", "$0", "$0"]
    assert [dollars(v, 2) for v in (5, -0.004, -0.75)] == ["$5.00", "$0.00", "-$0.75"]


def test_signed_puts_no_minus_on_a_figure_that_rounds_to_nothing() -> None:
    from src.prose_helpers import signed
    assert [signed(v, 1) for v in (-0.04, 0.04, 0, -0.05, 12.34)] == [
        "+0.0", "+0.0", "+0.0", "-0.1", "+12.3"]
    assert [signed(v) for v in (-0.4, 1250, -646.2)] == ["+0", "+1,250", "-646"]
