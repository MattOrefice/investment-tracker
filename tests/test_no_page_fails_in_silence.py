"""A page that catches an error says so, on the page or in the log (December 2026).

``except Exception: pass`` around a section made it vanish: the Macro page's historical
backtest and Asset Evaluation's correlation by regime were each missing without a word when
they failed, and a report WeasyPrint could not set ended as "No PDF renderer available"
with the cause nowhere.
"""
from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Handlers that only skip, and what the reader still sees.
SKIPS = {
    ("10_Trade_Log.py", 4): "a malformed date or sleeve list in one thesis: that line is left "
                            "out and the thesis is shown",
    ("12_Tax_Lots.py", 1): "a replacement fund with no close: the sentence names the fund and "
                           "leaves out the share count and price",
    ("3_Macro.py", 1): "a sector fund with no price: the panel names it (missing_sectors_note)",
}


def _silent(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(isinstance(n, ast.ExceptHandler) and len(n.body) == 1
               and isinstance(n.body[0], (ast.Pass, ast.Continue)) for n in ast.walk(tree))


def test_every_handler_that_says_nothing_is_one_of_these():
    found = {(p.name, _silent(p)) for p in sorted((ROOT / "pages").glob("*.py")) if _silent(p)}
    assert found == set(SKIPS), (
        "a page swallows an error without a word. Log it with logging.exception and say on "
        "the page what is missing, or list it above with what the reader still sees")


def test_a_report_weasyprint_cannot_set_is_logged(monkeypatch, caplog):
    import src.reports as reports
    try:
        import weasyprint
    except (ImportError, OSError):
        pytest.skip("WeasyPrint's libraries are not on this machine")

    def _fails(self, *a, **k):
        raise ValueError("a rule it cannot set")

    monkeypatch.setattr(weasyprint.HTML, "write_pdf", _fails)
    with caplog.at_level(logging.ERROR):
        try:
            reports._render_pdf("<p>x</p>")          # xhtml2pdf, where it is installed
        except RuntimeError as exc:
            assert "No PDF renderer available" in str(exc)
    assert "a rule it cannot set" in caplog.text
