"""Render-aware regression tests for the Correlations page (pages/9_Correlations.py).

Pinned at Phase 45 — protects highest-leverage prose from accidental reversion.

The page fetches live price data. Tests that check data-driven prose are guarded
with skip conditions when data is unavailable. Structural/prose pins below check
strings that appear regardless of the specific correlation values.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture(scope="module")
def corr_app() -> AppTest:
    """Run the Correlations page in default heatmap view."""
    at = AppTest.from_file("pages/9_Correlations.py", default_timeout=120)
    at.run()
    return at


@pytest.fixture(scope="module")
def corr_pair_app() -> AppTest:
    """Run the Correlations page switched to pair time-series view."""
    at = AppTest.from_file("pages/9_Correlations.py", default_timeout=120)
    at.run()
    at.radio[1].set_value("Pair time-series")
    at.run()
    return at


def test_correlations_runs_without_exception(corr_app: AppTest) -> None:
    """Page must complete render without raising an unhandled exception."""
    assert not corr_app.exception, f"Correlations page raised: {corr_app.exception}"


def test_how_to_read_expander_present(corr_app: AppTest) -> None:
    """'How to read this page' expander must be present (collapsed by default).
    Pinned: Phase 45A Item A1."""
    expander_labels = [e.label for e in corr_app.expander]
    assert any("How to read this page" in lbl for lbl in expander_labels), (
        "'How to read this page' expander not found — Phase 45A Item A1 regression. "
        f"Expander labels found: {expander_labels}"
    )


def test_stationarity_caveat_present(corr_app: AppTest) -> None:
    """Stationarity caveat must appear below the heatmap as a caption.
    Pinned: Phase 45A Item A2."""
    all_text = " ".join(
        c.value for c in corr_app.caption
        if hasattr(c, "value") and c.value
    )
    assert "Rolling correlations are not stationary" in all_text, (
        "Stationarity caveat caption not found — Phase 45A Item A2 regression: "
        "'Rolling correlations are not stationary: during equity drawdowns...' "
        "must appear below the heatmap."
    )


def test_notable_pairs_high_sentence(corr_app: AppTest) -> None:
    """Notable pairs prose opens with the intra-equity conclusion when the pairs it names
    are all equity. Pinned: Phase 45B Item B5, unconditionally.

    MIGRATED at #609 (#427, decided by the owner on October 15, 2026): "intra-equity" is
    said only when both sleeves of every top pair sit in equity sleeves. The demo book's
    top three pairs are all equity, so CI kept passing; on a book whose top three include
    a pair of non-equity sleeves the conclusion is withheld, and the old pin failed there.
    The top pairs are read off the page's own "Most correlated" table, and the book's
    equity sleeves from asset_evaluation, as the page passes them."""
    from src import asset_evaluation as ae
    if corr_app.exception:
        pytest.skip("Page raised an exception — data-dependent test skipped.")
    all_md = " ".join(m.value for m in corr_app.markdown)
    tables = [df.value for df in corr_app.dataframe
              if list(df.value.columns) == ["Sleeve A", "Sleeve B", "Correlation"]]
    assert len(tables) == 2, "premise: the lowest and highest tables render"
    highest = max(tables, key=lambda t: t["Correlation"].max())
    equity = set(ae.equity_sleeve_names())
    named = [(a, b) for a, b, r in highest.itertuples(index=False) if 0 < r < 0.999]
    assert named, "premise: the page names a positive top pair"
    if all(a in equity and b in equity for a, b in named):
        # MIGRATED again at #608: "High" and its reading went; the sentence names the
        # pairs as intra-equity and states their correlations.
        assert "The top intra-equity pairs are " in all_md, (
            "Notable pairs high sentence not found — Phase 45B Item B5 regression.")
        assert "High intra-equity" not in all_md and "global market beta" not in all_md
    else:
        assert "intra-equity" not in all_md, named
        assert "The top pairs are " in all_md or "The top pair is " in all_md


def test_bond_equity_regime_lead(corr_app: AppTest) -> None:
    """The bond-equity block leads with its two figures. Pinned: Phase 45B Item B3b, as
    "Bond–equity correlations have shifted materially since 2020".

    MIGRATED at #427 (decided by the owner on October 15, 2026): that lead and "This is
    a regime, not a permanent structural change" printed whatever the two averages were.
    What the pin protected, the block's place and its figures, is held here."""
    import re
    if corr_app.exception:
        pytest.skip("Page raised an exception — data-dependent test skipped.")
    all_md = " ".join(m.value for m in corr_app.markdown)
    assert re.search(r"Core Fixed Income's average pairwise correlation with the equity "
                     r"sleeves was ρ ≈ -?\d\.\d\d before 2020", all_md), (
        "Bond-equity block not found — Phase 45B Item B3b regression.")
    for gone in ("shifted materially", "This is a regime"):
        assert gone not in all_md, gone


def test_asset_evaluation_cross_reference(corr_app: AppTest) -> None:
    """Page must contain a cross-reference to the Asset Evaluation page.
    Pinned: Phase 45B Item B4."""
    if corr_app.exception:
        pytest.skip("Page raised an exception — data-dependent test skipped.")
    all_text = " ".join(
        c.value for c in corr_app.caption
        if hasattr(c, "value") and c.value
    )
    assert "Asset Evaluation page" in all_text, (
        "Asset Evaluation cross-reference not found — Phase 45B Item B4 regression: "
        "'The same rolling-window methodology underlies the correlation analysis "
        "in the Asset Evaluation page...' must be present."
    )


def test_pair_reference_line_phrasing(corr_pair_app: AppTest) -> None:
    """Pair time-series caption must use 'reference line' framing, not 'threshold'.
    Pinned: Phase 45A Item A3."""
    if corr_pair_app.exception:
        pytest.skip("Page raised an exception — data-dependent test skipped.")
    all_text = " ".join(
        c.value for c in corr_pair_app.caption
        if hasattr(c, "value") and c.value
    )
    assert "diversification threshold" not in all_text, (
        "Old 'diversification threshold' phrasing still present — Phase 45A Item A3 "
        "regression. Should be 'ρ = 0 is a reference; values above zero co-move, "
        "values below offset.'"
    )
    assert "values above zero co-move" in all_text, (
        "'values above zero co-move' reference-line phrasing not found — "
        "Phase 45A Item A3 regression."
    )


@pytest.fixture(scope="module")
def corr_avg_app() -> AppTest:
    """Run the Correlations page switched to the Average-over-time view."""
    at = AppTest.from_file("pages/9_Correlations.py", default_timeout=180)
    at.run()
    at.radio[1].set_value("Average over time")
    at.run()
    return at


def test_history_constraint_caption_is_derived(corr_avg_app: AppTest) -> None:
    """History caption must carry the derived window start, not '~2013 (QUAL)'.

    Derived: sleeve count, common-window start date, and constraining
    benchmark all come from the per-benchmark price histories (QUAL 2013-07-18
    pins the personal book; IQLT 2015-01-21 pins the demo book).
    """
    if corr_avg_app.exception:
        pytest.skip("Page raised an exception — data-dependent test skipped.")
    all_text = " ".join(
        c.value for c in corr_avg_app.caption
        if hasattr(c, "value") and c.value
    )
    # A rendered '9-sleeve' can be the CORRECT derived count on the personal
    # book, so the hardcoded-literal guard lives in test_prose_consistency
    # (source text). Here: the caption must carry the derived phrasing — an
    # ISO start date plus the constraining benchmark's series-start credit —
    # and must not resurrect the frozen '~2013 (QUAL inception)' form.
    assert "~2013 (QUAL inception)" not in all_text, (
        "Frozen '~2013 (QUAL inception)' caption returned."
    )
    if "History constraint:" in all_text:
        assert "benchmark series start" in all_text, (
            "History caption present but missing the derived constraining-"
            "benchmark phrasing."
        )
        import re
        assert re.search(r"window starts \d{4}-\d{2}-\d{2}", all_text), (
            "History caption missing a derived ISO window-start date."
        )


def _disclosed_vs_plotted(at: AppTest):
    """(start the History caption discloses, first plotted date in the chart caption)."""
    import re
    text = " ".join(str(c.value) for c in at.caption)
    disclosed = re.search(r"The line above starts \*\*(\d{4}-\d{2}-\d{2})\*\*", text)
    plotted = re.search(r"sleeves[^·]*· (\d{4}-\d{2}-\d{2}) to \d{4}-\d{2}-\d{2}", text)
    return (disclosed.group(1) if disclosed else None,
            plotted.group(1) if plotted else None, text)


@pytest.mark.parametrize("extended", [False, True])
def test_history_caption_discloses_the_first_plotted_date(extended: bool) -> None:
    """#258: the disclosed start is the first PLOTTED point, derived from the rendered
    series, not the returns intersection (which precedes a rolling window's burn-in).
    Both views, since the gap scales with the window and the sleeve set."""
    at = AppTest.from_file("pages/9_Correlations.py", default_timeout=120).run()
    # The History caption belongs to the "Average over time" view, not the default.
    [v for v in at.radio if v.key == "corr_view"][0].set_value("Average over time").run()
    if extended:
        boxes = [b for b in at.checkbox if b.key == "corr_avg_extended"]
        if not boxes:
            pytest.skip("this book offers no Extended-history option")
        boxes[0].check().run()
    assert not at.exception, f"page raised: {at.exception}"
    disclosed, plotted, text = _disclosed_vs_plotted(at)
    if "History constraint:" not in text:
        pytest.skip("no history-constraint caption on this book")
    assert plotted, "chart caption start date not found"
    assert disclosed == plotted, (
        f"History caption discloses {disclosed}, the chart plots from {plotted}")
    assert "2008 crisis visible" not in text and "becomes visible" not in text


def test_the_heatmap_draws_zero_in_white(corr_app: AppTest) -> None:
    """The scale ran from -0.3 to 1.0 with a mid-point Plotly ignores once both ends are
    given, so an uncorrelated pair was drawn red and a pair at 0.35 white."""
    import json
    heat = next(t for c in corr_app.get("plotly_chart") for t in json.loads(c.proto.spec)["data"]
                if t["type"] == "heatmap")
    assert heat["zmin"] == -heat["zmax"], (heat["zmin"], heat["zmax"])
    assert dict(map(tuple, heat["colorscale"]))[0.5].upper() == "#FFFFFF"
    assert "size" not in heat.get("textfont", {}), "a fixed size overlaps on a phone"


def test_the_pair_view_opens_on_stocks_against_bonds(corr_pair_app: AppTest) -> None:
    """It opened on the seventh sleeve, which is Core Fixed Income on a book with six
    equity sleeves and International Large Value on the demo's eleven."""
    picked = {s.key: s.value for s in corr_pair_app.selectbox}
    assert picked["pair_b"] == "Core Fixed Income", picked
