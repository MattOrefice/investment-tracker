"""The landing page (app.py): the pages it lists, what it says of each, and the look it
shares with every other page.

Phase 27 gave it the look of an endowment's letter by rules and a font of its own in app.py.
Since December 2026 the whole site is set like a fund's factsheet: the font and the colors
are the theme's (.streamlit/config.toml), the rules are assets/site.css, and Home is laid
out by the helpers every page uses.
"""
from __future__ import annotations

import ast
import pathlib
import tomllib

from tests.stylesheets import rules, stylesheet

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_PY = ROOT / "app.py"
THEME = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]


def _app_text() -> str:
    return APP_PY.read_text(encoding="utf-8")


# ── one look ──────────────────────────────────────────────────────────────────

def test_the_theme_the_stylesheet_and_the_charts_share_one_navy():
    from src.charts import NAVY
    navy = rules(stylesheet())["", ":root"]["--navy"]
    assert navy == NAVY == THEME["primaryColor"] == THEME["sidebar"]["backgroundColor"]


def test_headings_and_figures_are_set_in_one_serif():
    name, _, source = THEME["headingFont"].partition(":")
    assert name.strip("'") == "EB Garamond" and source.startswith("https://fonts.googleapis.com/")
    assert rules(stylesheet())["", ":root"]["--serif"].startswith("'EB Garamond', ")


def test_a_dark_device_gets_the_same_page():
    """The charts and the stylesheet's colors are for white paper."""
    assert THEME["base"] == "light" and "dark" not in THEME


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
    assert "line-clamp" not in stylesheet() + _app_text()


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
    """The SAA card must not hardcode a sleeve count.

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


def test_positions_follow_the_policy_and_not_the_macro_page():
    """Pinned: Phase 36 as 'policy-driven, not view-driven', in Home's introduction. The
    introduction is one line now, so the SAA's card says it, and so does the Macro page of
    itself (December 2026)."""
    text = {script: text for cards in _literal("_CARDS").values() for script, _name, text in cards}
    assert "positions follow the targets." in text["pages/1_SAA.py"]
    macro = (ROOT / "pages" / "3_Macro.py").read_text(encoding="utf-8")
    assert "positions follow the SAA." in " ".join(macro.split())
    assert "warrant any tactical tilt" not in _app_text(), "a tactical view of the macro page"
