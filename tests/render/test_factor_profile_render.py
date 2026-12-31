"""Render-aware tests for the Factor Profile page.

These tests assert on rendered widget content using streamlit.testing.v1.AppTest.
Regression pins document which Phase introduced each invariant so that future
regressions surface a clear attribution in the failure message.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import tables


# Rendered against the FROZEN TEST BOOK (#302 test half, #187): a copy of
# tests/fixtures/frozen_book.db, offline, in every mode. These tests anchor authored
# content and page branches; against the owner's real book they failed in personal
# mode (#187) because that book takes different branches, and they skipped nothing
# in CI only because demo.db happened to be the configured book there.
pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def factor_profile_app(frozen_book_module) -> AppTest:
    """Run the Factor Profile page once and return the rendered AppTest object."""
    at = AppTest.from_file("pages/4_Factor_Profile.py", default_timeout=120)
    at.run()
    return at


def test_factor_profile_runs_without_exception(factor_profile_app: AppTest) -> None:
    """Page must complete render without raising an unhandled exception."""
    assert not factor_profile_app.exception, (
        f"Factor Profile page raised: {factor_profile_app.exception}"
    )


def test_global_factors_discontinued_in_methodology(factor_profile_app: AppTest) -> None:
    """Global factor discontinuation disclosure must appear in the Methodology expander.

    Regression pin: Phase 8q (original), updated Phase 41. Root cause — Ken French ceased
    publication of daily Global 5-factor data in June 2019. The portfolio started May 2025;
    there is no data overlap and the regression cannot run. Phase 41 dropped the Global
    Factors tab; the disclosure moved to the Methodology & Disclosure expander.

    If this test fails:
    - disclosure is absent: the methodology note was removed or the dead-code fix was reverted
    - 'temporarily unavailable' in warnings: old warning message restored — Phase 8q regression
    """
    warning_text = " ".join(w.value for w in factor_profile_app.warning)
    all_markdown  = " ".join(m.value for m in factor_profile_app.markdown)

    assert "temporarily unavailable" not in warning_text.lower() or "global" not in warning_text.lower(), (
        "Old 'temporarily unavailable' warning still present for Global Factors. "
        "Ken French daily Global FF5 data ended June 2019 — this is a permanent "
        "discontinuation, not a transient failure. Phase 8q regression."
    )
    assert "discontinued" in all_markdown.lower() or "2019" in all_markdown, (
        "Global factor discontinuation disclosure not found in methodology markdown. "
        "Phase 41: the disclosure moved from the (dropped) Global Factors tab to "
        "the Methodology & Disclosure expander."
    )


def test_us_sleeve_regression_renders(factor_profile_app: AppTest) -> None:
    """US equity sleeve regression table must render with R²/T in caption. Pinned: Phase 8g; updated Phase 41."""
    if not factor_profile_app.table:
        pytest.skip("No regression data — skipped in local/empty-DB mode")
    captions = [c.value for c in factor_profile_app.caption]
    assert any("R²" in c for c in captions), (
        f"R² not found in any caption — regression table caption may be missing. "
        f"Phase 41: R²/T moved from metric cards to the table caption row."
    )


def test_factor_profile_has_its_tables(factor_profile_app: AppTest) -> None:
    """Each regression prints its table, and one table holds every equity sleeve's. Pinned:
    Phase 8g."""
    if not factor_profile_app.table:
        pytest.skip("No tables — skipped in local/empty-DB mode")
    assert {"factor-loadings", "factor-us", "factor-developed-exus", "factor-fi"} <= set(
        tables(factor_profile_app))


def test_build_caption_suppressed_without_env(factor_profile_app: AppTest) -> None:
    """Build caption must be absent when SHOW_BUILD_HASH env var is not set (Phase 15.1)."""
    import os
    if os.environ.get("SHOW_BUILD_HASH"):
        pytest.skip("SHOW_BUILD_HASH is set — caption gating not active in this environment")
    captions = [c.value for c in factor_profile_app.caption]
    assert not any("Build" in c for c in captions), (
        f"Build caption should be suppressed but found: {[c for c in captions if 'Build' in c]}"
    )


def test_institutional_prose_for_intl_developed(factor_profile_app: AppTest) -> None:
    """Intl Developed sleeve must show Korea universe-mismatch prose. Pinned: Phase 41 Item 1."""
    if not factor_profile_app.table:
        pytest.skip("No regression data — skipped in local/empty-DB mode")
    all_md = " ".join(str(m.value) for m in factor_profile_app.markdown)
    assert "korea" in all_md.lower() or "universe mismatch" in all_md.lower(), (
        "Korea universe-mismatch explanation not found in page prose — "
        "Phase 41 Item 1: Intl Developed sleeve should use build_factor_prose institutional output."
    )


def test_carhart_caption_uses_dynamic_mom_loading(factor_profile_app: AppTest) -> None:
    """Carhart expander caption must reference 'Mom loading' dynamically. Pinned: Phase 41 Item 3."""
    if not factor_profile_app.table:
        pytest.skip("No regression data — skipped in local/empty-DB mode")
    captions = [c.value for c in factor_profile_app.caption]
    assert any("Mom loading" in c for c in captions), (
        "Dynamic 'Mom loading' caption not found — Phase 41 Item 3: "
        "Carhart expander caption should show the actual Mom β and t-stat from live data."
    )


def _carhart_captions_with_their_funds(at: AppTest) -> "list[tuple[str, list[str]]]":
    """Each "Mom loading" caption, with the funds the page printed for its sleeve: the
    nearest "Tickers: " caption above it."""
    pairs, funds = [], None
    for c in at.caption:
        value = c.value if isinstance(c.value, str) else ""
        if value.startswith("Tickers: "):
            funds = value[len("Tickers: "):].split(". FF5: ")[0].split(", ")
        elif value.startswith("Mom loading of "):
            pairs.append((value, funds))
    return pairs


def test_each_carhart_caption_reads_its_t_by_the_significance_label(
        factor_profile_app: AppTest) -> None:
    """#551, as rendered on the frozen book: each "Mom loading" caption is
    factors.momentum_caption for the loading and t it prints, so it reads the t by the
    significance label's levels and states no size it does not read."""
    import re

    from src.factors import momentum_caption
    from src.prose_helpers import significance_level
    pairs = _carhart_captions_with_their_funds(factor_profile_app)
    assert len(pairs) == 2, pairs
    levels = set()
    for caption, _funds in pairs:
        b, t = re.match(r"Mom loading of ([+\-][\d.]+) \(t = (-?[\d.]+)\)", caption).groups()
        assert caption == momentum_caption(float(b), float(t)), caption
        assert "economically small" not in caption
        levels.add(significance_level(float(t)))
    assert levels, "premise: the book's two momentum regressions are read"


def test_each_carhart_caption_names_no_fund(factor_profile_app: AppTest) -> None:
    """#584, as rendered on the frozen book, where both momentum loadings are significant:
    neither caption names a fund, the US sleeve's included, though its regression holds
    SPHQ, the fund #560 let it name."""
    import re
    pairs = _carhart_captions_with_their_funds(factor_profile_app)
    assert [funds for _caption, funds in pairs] == [["VOO", "VTV", "SPHQ", "AVUV"], ["VEA"]]
    named = [re.findall(r"\b[A-Z]{3,5}\b", caption) for caption, _funds in pairs]
    assert named == [[], []], named


def test_the_momentum_note_names_the_two_sleeves_it_tests(
        factor_profile_app: AppTest) -> None:
    """#584, as rendered on the frozen book, whose developed-international sleeve is
    International Core: the methodology note named "the portfolio" for a test run per
    sleeve."""
    notes = [m.value for m in factor_profile_app.markdown
             if m.value.startswith("- Carhart Momentum supplement")]
    assert len(notes) == 1, notes
    assert ("to test whether the US Equity and International Core sleeves each load "
            "systematically on the momentum premium. ") in notes[0], notes[0]
    assert "portfolio" not in notes[0], notes[0]


def test_fi_sleeve_carhart_note_present(factor_profile_app: AppTest) -> None:
    """FI sleeve must show Carhart-not-applicable caption. Pinned: Phase 41 Item 8."""
    captions = [c.value for c in factor_profile_app.caption]
    assert any("duration-driven" in c.lower() for c in captions), (
        "FI Carhart note ('duration-driven sleeve') not found in captions — "
        "Phase 41 Item 8 regression."
    )


def test_regression_window_lag_caption_present(factor_profile_app: AppTest) -> None:
    """A caption must explain regression windows end at the FF publication lag,
    NOT a locked quarter-end. Pinned: Phase 41 Item 10; corrected 2026-07 (windows
    are called with end_date=date.today() — see src/factors.py — and bounded by
    the last date with published Fama-French factor data, not any quarter lock).
    """
    captions = [c.value for c in factor_profile_app.caption]
    # The 2026-09-25 audit (item 4): the window ends with the factor data, and its
    # end is this app's last refresh. "A publication lag" was false while French
    # had published two months the committed copy lacked.
    assert any("end with the factor data" in c or "ends with the factor data" in c
               for c in captions), (
        "Regression window caption not found — it must say the window ends with "
        "the factor data, not a fictitious quarter-end lock."
    )
    assert any("as of this app's last refresh" in c for c in captions)
    assert not any("publication lag" in c.lower() for c in captions)
    assert not any("locked quarter-end" in c.lower() or "quarter lock" in c.lower() or "quarter-end lock" in c.lower()
                   for c in captions), (
        "Caption falsely claims a 'locked quarter-end' — the regression is called "
        "with end_date=date.today() (see src/factors.py); there is no quarter lock."
    )


def test_no_global_factors_tab(factor_profile_app: AppTest) -> None:
    """Global Factors tab must not appear in the page. Pinned: Phase 41 Item 7."""
    tab_content = " ".join(str(getattr(t, 'label', '')) for t in getattr(factor_profile_app, 'tabs', []))
    assert "Global Factors" not in tab_content, (
        "Global Factors tab found — Phase 41 Item 7: tab was dropped; "
        "disclosure moved to Methodology expander."
    )
