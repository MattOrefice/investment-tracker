"""Factor Profile's two comparisons are each one table (December 2026).

The page had nine regressions in nine tables: a tilt fund and the control it is read
against sat two screens apart, and no view held every sleeve. And AVIV's three paragraphs
were printed again under AVDV with one figure changed.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import tables

pytestmark = pytest.mark.usefixtures("frozen_book_module")
FACTORS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA"]


@pytest.fixture(scope="module")
def page(frozen_book_module) -> AppTest:
    at = AppTest.from_file("pages/4_Factor_Profile.py", default_timeout=300).run()
    assert not at.exception, at.exception
    return at


@pytest.fixture(scope="module")
def tilts(frozen_book_module) -> dict:
    """The regressions over the page's own span: from the start of the portfolio's history,
    simulated years included where the book has them."""
    from src.asof import today_et
    from src.factors import run_intl_tilt_regressions
    from src.holdings import get_portfolio_account_id
    from src.simulated_history import portfolio_history
    today = today_et().isoformat()
    start = portfolio_history(today, account_id=get_portfolio_account_id()).start
    return run_intl_tilt_regressions(start, today)


def test_the_summary_holds_every_equity_regression(page, tilts):
    from src.factors import sig_marker
    from src.prose_helpers import signed
    table = tables(page)["factor-loadings"]
    assert list(table.index) == [
        "US Equity", "International Core", *(f"{e['sleeve']} ({e['fund']})" for e in tilts.values())]
    for entry in tilts.values():
        row, r = table.loc[f"{entry['sleeve']} ({entry['fund']})"], entry["fund_result"]
        for f in FACTORS:
            assert row[f] == f"{r['betas'][f]:+.2f}{sig_marker(r['p_values'][f])}"
        assert row["Residual, bps a year"] == (
            f"{signed(r['alpha_annual_bps'])}{sig_marker(r['p_alpha'])}")


def test_a_fund_and_its_control_share_a_table(page, tilts):
    from src.factors import alpha_ci_str, sig_marker
    from src.prose_helpers import signed
    assert len(tilts) == 3, "premise: the tilted book"
    captions = " ".join(c.value for c in page.caption)
    for entry in tilts.values():
        fund, control = entry["fund"], entry["control"]
        table = tables(page)[f"factor-tilt-{fund.lower()}"]
        assert list(table.index) == ["Residual", *FACTORS]
        assert list(table.columns) == [fund, f"{fund} t", control, f"{control} t"]
        for name, r in ((fund, entry["fund_result"]), (control, entry["control_result"])):
            assert table.loc["Residual", name] == f"{signed(r['alpha_annual_bps'])} bps"
            assert f"{name} {alpha_ci_str(r)}" in captions, "with its interval, under the table"
            assert table.loc["HML", name] == f"{r['betas']['HML']:.3f}"
            assert table.loc["HML", f"{name} t"] == (
                f"{r['t_stats']['HML']:.2f}{sig_marker(r['p_values']['HML'])}")
    text = " ".join(m.value for m in page.markdown)
    assert "(fund)" not in text, "a separate table for the fund"


def test_the_second_avantis_fund_does_not_repeat_the_first(page):
    text = [m.value for m in page.markdown]
    assert sum("The Korea explanation does not apply to" in t for t in text) == 1
    second = next(t for t in text if t.startswith("**AVDV's residual is read as AVIV's is.**"))
    assert "roughly 4.5% of this fund" in second and "no South Korea position" in second
