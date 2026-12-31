"""Render-aware regression tests for the Tax Lots page (pages/12_Tax_Lots.py).

Pinned at Phase 49 — protects the framing additions (subtitle, How to read
expander, Methodology expander, Sleeve Summary subtitle) from accidental reversion.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import tables


@pytest.fixture(scope="module")
def tax_lots_app() -> AppTest:
    """Run the Tax Lots page."""
    at = AppTest.from_file("pages/12_Tax_Lots.py", default_timeout=60)
    at.run()
    return at


def _has_lot_data(app: AppTest) -> bool:
    """Return False if the page stopped early due to no lot data."""
    for info_el in app.info:
        if hasattr(info_el, "value") and "No lots yet" in (info_el.value or ""):
            return False
    return True


def test_tax_lots_runs_without_exception(tax_lots_app: AppTest) -> None:
    """Page must complete render without raising an unhandled exception."""
    assert not tax_lots_app.exception, (
        f"Tax Lots page raised: {tax_lots_app.exception}"
    )


def test_the_page_says_what_it_is_under_its_name(tax_lots_app: AppTest) -> None:
    """One line directly under the title. Pinned: Phase 49 Item A1, as a caption."""
    lede = next(m.value for m in tax_lots_app.markdown if 'class="fs-lede"' in m.value)
    assert "What each lot cost, what it is worth" in lede, lede


def test_how_to_read_expander_present(tax_lots_app: AppTest) -> None:
    """'How to read this page' expander must be present, collapsed by default.
    Pinned: Phase 49 Item A2."""
    labels = [e.label for e in tax_lots_app.expander]
    assert any("How to read this page" in lbl for lbl in labels), (
        "'How to read this page' expander not found — Phase 49 Item A2 regression. "
        f"Expander labels found: {labels}"
    )


def test_how_to_read_drip_bullet(tax_lots_app: AppTest) -> None:
    """How to read expander must describe DRIP lot cost basis convention.
    Pinned: Phase 49 Item A2."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("No lot data available — data-dependent test skipped.")
    all_md = " ".join(m.value for m in tax_lots_app.markdown if hasattr(m, "value") and m.value)
    assert "payment-date closing price as cost basis" in all_md, (
        "DRIP bullet not found — Phase 49 Item A2 regression: "
        "'payment-date closing price as cost basis' must appear in How to read expander."
    )


def test_methodology_expander_present(tax_lots_app: AppTest) -> None:
    """'Methodology' expander must be present at the bottom of the page.
    Pinned: Phase 49 Item B1."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("No lot data available — data-dependent test skipped.")
    labels = [e.label for e in tax_lots_app.expander]
    assert any(lbl == "Methodology" for lbl in labels), (
        "'Methodology' expander not found — Phase 49 Item B1 regression. "
        f"Expander labels found: {labels}"
    )


def test_methodology_marginal_rate(tax_lots_app: AppTest) -> None:
    """Methodology expander must state the tax rates the estimate prices with.
    Pinned: Phase 49 Item B1. Since #727 they are the federal profile's, read in the
    mode the page renders in, with their tax year: so the expected text is computed
    from load_federal_tax, never typed."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("No lot data available — data-dependent test skipped.")
    from src.config import IS_DEMO
    from src.harvest import harvest_rates
    from src.personal_profile import load_federal_tax, load_tax_residence
    residence = load_tax_residence(IS_DEMO)
    r = harvest_rates(load_federal_tax(IS_DEMO), residence)
    all_md = " ".join(m.value for m in tax_lots_app.markdown if hasattr(m, "value") and m.value)
    if r["problem"]:
        assert "the estimated tax benefit is not priced" in all_md
        return
    assert f"**Tax rates** (tax year {r['tax_year']}): a short-term loss" in all_md, (
        "The federal rates' tax year must appear in the Methodology expander.")
    plus = " plus the net investment income tax" if r["niit"] else ""
    local = f" plus {r['where']}'s state and local ordinary rates" if r["where"] else ""
    assert (f"federal ordinary rate{plus}{local}, **{r['st_rate']:.1%}**, and a "
            "long-term") in all_md
    assert f", **{r['lt_rate']:.1%}**. " in all_md
    if r["where"]:
        assert ("The state and local rates are the tax residence's, read from the same "
                "profile as Liquidity and Asset Location: ") in all_md
        for j in residence["jurisdictions"]:
            assert f"{j['name']} {j['ordinary_rate'] * 100:g}% ordinary and " in all_md
    else:
        assert "No state or local tax is included: " in all_md
    if IS_DEMO:
        assert "the demo's synthetic rates" in all_md


def test_methodology_wash_sale(tax_lots_app: AppTest) -> None:
    """Methodology expander must state the wash sale rule.
    Pinned: Phase 49 Item B1."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("No lot data available — data-dependent test skipped.")
    all_md = " ".join(m.value for m in tax_lots_app.markdown if hasattr(m, "value") and m.value)
    assert "within 30 days before or after the loss sale" in all_md, (
        "Wash sale rule not found — Phase 49 Item B1 regression: "
        "'within 30 days before or after the loss sale' must appear in the Methodology expander."
    )


def test_sleeve_summary_subtitle(tax_lots_app: AppTest) -> None:
    """Sleeve Summary section must have a descriptive subtitle caption.
    Pinned: Phase 49 Item C1."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("No lot data available — data-dependent test skipped.")
    all_captions = " ".join(
        c.value for c in tax_lots_app.caption
        if hasattr(c, "value") and c.value
    )
    assert "The lots above by SAA sleeve" in all_captions, (
        "Sleeve Summary subtitle not found — Phase 49 Item C1 regression: "
        "'The lots above by SAA sleeve' must appear as a caption "
        "under the Sleeve Summary subheader."
    )


def test_the_estimate_is_priced_at_the_federal_profiles_rates(monkeypatch) -> None:
    """#727: the page hands compute_harvest_candidates the federal profile's rates, read
    in the mode it renders in, and no typed rate. Recorded at the call, because neither
    committed book holds a harvest candidate for a benefit to show."""
    import src.harvest as harvest
    from src.config import IS_DEMO
    from src.personal_profile import load_federal_tax, load_tax_residence
    calls = []

    def record(lots, *args, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(harvest, "compute_harvest_candidates", record)
    at = AppTest.from_file("pages/12_Tax_Lots.py", default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    if not calls:
        pytest.skip("No lot data available — the page stopped before the estimate.")
    want = harvest.harvest_rates(load_federal_tax(IS_DEMO), load_tax_residence(IS_DEMO))
    assert calls == [{"st_tax_rate": want["st_rate"], "lt_tax_rate": want["lt_rate"]}]


def _lot_detail(app: AppTest):
    """The scrolling table of every lot."""
    return next(d for d in app.dataframe if "Unrealized G/L %" in d.value.columns)


def _number(printed: str) -> float:
    """An amount in dollars or a percentage, as it is printed, as a number."""
    return float(printed.replace("$", "").replace(",", "").rstrip("%"))


def test_unrealized_gain_percentages_are_percentages(tax_lots_app: AppTest) -> None:
    """Both tables printed the fraction through a percent format, so a sleeve up 30% read
    0.3%, beside a tile that said +21.5% (December 2026)."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("no lots in this book")
    df = _lot_detail(tax_lots_app).value
    shown = df["Unrealized G/L %"].astype(float)
    cost = df["Cost Basis"].astype(float)
    want = df["Unrealized G/L"].astype(float) / cost * 100
    # The gain is to the cent in the grid since December 2026, and the percentage is of the
    # gain itself, so the two agree within half a cent of cost.
    assert ((shown - want).abs() <= 0.005 / cost * 100 + 1e-9).all(), (
        df[["Unrealized G/L", "Cost Basis", "Unrealized G/L %"]])
    for sleeve, row in tables(tax_lots_app)["taxlots-sleeves"].iterrows():
        gain, cost = _number(row["Unrealized G/L"]), _number(row["Cost Basis"])
        # Each is printed to the cent, so the ratio of the two is that close and no closer.
        assert abs(_number(row["On cost"]) - gain / cost * 100) <= 0.05 + 1 / cost, sleeve


def test_dollar_columns_put_the_minus_sign_first(tax_lots_app: AppTest) -> None:
    """The columns were formatted "$%.2f", which prints a loss as $-2.64."""
    if not _has_lot_data(tax_lots_app):
        pytest.skip("no lots in this book")
    import json

    config = json.loads(_lot_detail(tax_lots_app).proto.columns)
    for name in ("Cost Basis", "Market Value", "Unrealized G/L"):
        assert config[name]["type_config"]["format"] == "dollar", (name, config[name])
    cells = tables(tax_lots_app)["taxlots-sleeves"].to_numpy().ravel()
    assert not [cell for cell in cells if "$-" in str(cell) or "$+" in str(cell)]


def test_a_loss_under_half_a_cent_prints_no_sign(monkeypatch) -> None:
    """The lot grid printed "-$0.00" for a loss under half a cent: its Unrealized G/L was
    the unrounded figure, and the grid's dollar format rounds it and keeps the sign. It is to
    the cent now, with no sign on nothing (December 2026)."""
    import math

    import streamlit as st

    import src.tax_lots as tax_lots

    real = tax_lots.get_lot_inventory

    def with_a_loss_under_half_a_cent(*args, **kwargs):
        lots = real(*args, **kwargs).copy()
        if len(lots) > 1:
            lots.loc[lots.index[0], "unrealized_gl"] = -0.004
            lots.loc[lots.index[1], "unrealized_gl"] = 12.3456
        return lots

    monkeypatch.setattr(tax_lots, "get_lot_inventory", with_a_loss_under_half_a_cent)
    st.cache_data.clear()
    try:
        at = AppTest.from_file("pages/12_Tax_Lots.py", default_timeout=60).run()
    finally:
        st.cache_data.clear()
    assert not at.exception, at.exception
    if not _has_lot_data(at) or len(_lot_detail(at).value) < 2:
        pytest.skip("fewer than two lots in this book")
    shown = list(_lot_detail(at).value["Unrealized G/L"].astype(float))
    assert all(round(v, 2) == v for v in shown), shown
    assert 0.0 in shown and 12.35 in shown, shown
    assert not [v for v in shown if v == 0 and math.copysign(1, v) < 0], "a signed nothing"
