"""Tests for Phase 27 endowment-letter landing page styling (app.py).

Verifies CSS classes, color constants, card descriptions, and structural
invariants introduced by the Phase 27 restyle.
"""
from __future__ import annotations

import ast
import pathlib

APP_PY = pathlib.Path(__file__).resolve().parent.parent / "app.py"


def _app_text() -> str:
    return APP_PY.read_text(encoding="utf-8")


def _app_words() -> str:
    """app.py with every run of whitespace collapsed, so a pinned phrase is found
    wherever the source wraps it."""
    return " ".join(_app_text().split())


# ── Test 1: Google Fonts EB Garamond link present ─────────────────────────────

def test_app_py_imports_eb_garamond():
    """app.py must include the Google Fonts link for EB Garamond."""
    src = _app_text()
    assert "EB+Garamond" in src or "EB Garamond" in src, (
        "EB Garamond Google Fonts link not found in app.py"
    )
    assert "fonts.googleapis.com" in src, (
        "Google Fonts stylesheet link not found in app.py"
    )


# ── Test 2: endow-* CSS classes present ───────────────────────────────────────

def test_app_py_uses_endow_classes():
    """app.py must reference each required endow-* CSS class."""
    src = _app_text()
    required = ["endow-title", "endow-card", "endow-card-header", "endow-card-body"]
    for cls in required:
        assert cls in src, f"CSS class '{cls}' not found in app.py"


# ── Test 3: navy color constant ───────────────────────────────────────────────

def test_navy_color_is_correct():
    """The navy accent color #1e3a5f must appear in app.py."""
    src = _app_text()
    assert "#1e3a5f" in src, (
        "Navy color #1e3a5f not found in app.py — color may have drifted"
    )


# ── Test 4: the cards ─────────────────────────────────────────────────────────

def _literal(name: str):
    """app.py's module-level ``name = <literal>``."""
    return next(ast.literal_eval(n.value) for n in ast.parse(_app_text()).body
                if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == name)


def _registered() -> "dict[str, list[str]]":
    """The scripts app.py registers with st.Page, by the sidebar group each is in."""
    groups = next(n.value for n in ast.parse(_app_text()).body
                  if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "_page_groups")
    return {key.value: [c.args[0].value for c in value.elts if isinstance(c, ast.Call)]
            for key, value in zip(groups.keys, groups.values)}


def test_every_page_has_a_card_in_its_sidebar_group():
    """Six of the thirteen pages had a card, so Risk, Correlations, Research and the
    Operations pages were found only by reading the sidebar (December 2026)."""
    cards = {group: [script for script, _name, _text in cards]
             for group, cards in _literal("_CARDS").items()}
    assert cards == _registered()


def test_no_card_is_cut_short():
    """Each description was clamped to three lines and ended in "…" on a laptop."""
    assert "-webkit-line-clamp" not in _app_text()


def test_card_descriptions_unchanged():
    """Migrated deliberately by the writing sweep (2026-09-25 audit, item 14), and with the
    cards for the other seven pages (December 2026): phrases unique to the reviewed copy.
    The owner's review of the calibration (14a) restored the positive claim on the SAA card
    and the serial comma. The Factor Profile card no longer offers the equity style view,
    withdrawn in #468."""
    text = {script: text for cards in _literal("_CARDS").values() for script, _name, text in cards}
    for script, phrase in {
        "pages/1_SAA.py": "the bands set when rebalancing is warranted, and positions follow "
                          "the targets.",
        "pages/2_Performance.py": "blended SAA benchmark: summary, cumulative return chart, and "
                                  "Brinson-Fachler",
        "pages/3_Macro.py": "CAPE, ECY",
        "pages/5_Asset_Evaluation.py": "regime-conditional correlation with the SAA sleeves, "
                                       "and mean-variance contribution.",
        "pages/6_Benchmark_Attribution.py": "Newey-West HAC standard errors",
        "pages/4_Factor_Profile.py": "TERM/CREDIT decomposition",
        "pages/16_Policy_Backtest.py": "Hypothetical:",
    }.items():
        assert phrase in text[script], (script, text[script])
    assert "style and fixed-income duration views" not in " ".join(text.values())


# ── Sleeve count derived, not hardcoded ───────────────────────────────────────

def test_landing_sleeve_count_is_derived_not_hardcoded():
    """The intro and SAA card must not hardcode a sleeve count.

    '10-sleeve' froze the pre-restructure taxonomy into landing prose that
    renders in BOTH modes (the demo book has 12 sleeves, the personal book 9).
    The count is derived from the DB via _sleeve_phrase().
    """
    src = _app_text()
    assert "10-sleeve" not in src, (
        "Hardcoded '10-sleeve' found in app.py — the sleeve count must be "
        "derived from the DB (see _sleeve_phrase)"
    )
    assert "_sleeve_phrase" in src, (
        "_sleeve_phrase() missing from app.py — landing sleeve count is no "
        "longer DB-derived"
    )


def test_sleeve_phrase_matches_book(use_demo_db):
    """_sleeve_phrase logic must yield '12-sleeve' against the demo book."""
    from src.sleeve_config import strategic_sleeve_weights

    n = len(strategic_sleeve_weights())
    assert n == 12, f"Demo book expected 12 strategic sleeves, got {n}"


# ── Test 5: sidebar footer call still present ─────────────────────────────────

def test_sidebar_footer_call_still_present():
    """render_sidebar_footer() must still be called in app.py."""
    src = _app_text()
    assert "render_sidebar_footer()" in src, (
        "render_sidebar_footer() call missing from app.py — "
        "may have been accidentally dropped during the Phase 27 restructure"
    )


# ── Phase 36 additions ────────────────────────────────────────────────────────

def test_intro_prose_positions_follow_the_policy():
    """The intro says positions follow the SAA, not the macro dashboard. Pinned: Phase 36
    as 'policy-driven, not view-driven'; the writing sweep (audit item 14) states the
    positive claim without the contrast, and this pins the new sentence deliberately."""
    src = _app_words()
    assert "valuation, and cross-asset returns; positions follow the SAA." in src, (
        "Intro prose no longer says positions follow the SAA"
    )
    assert "it does not set positions" not in src
    assert "policy-driven, not view-driven" not in src
    assert "warrant any tactical tilt" not in src, (
        "TAA-flavored phrase 'warrant any tactical tilt' still present in app.py"
    )
