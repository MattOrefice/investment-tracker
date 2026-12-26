"""Attribution over years (src/linked_attribution.py): cut where anything trades, linked by
Carino's method, and equal to the return the pages print.

One set of starting weights held for five years does not describe a portfolio that is
rebalanced, and its effects do not sum to the return that portfolio made. These hold the
linked figures to the series themselves: each piece to both sides' returns over it, the
effects to the annualized gap, and a window that is one quarter to Brinson-Fachler as the
quarterly report runs it.
"""
from __future__ import annotations

import math

import pandas as pd
import pytest

from src import linked_attribution as la
from src.attribution import brinson_fachler_period
from src.benchmarks import get_custom_blended_series, get_naive_series
from src.returns import annualize

END = "2026-09-30"


@pytest.fixture(scope="module")
def series():
    from src import config
    from src.holdings import get_portfolio_account_id
    from src.simulated_history import portfolio_history
    if not config.IS_DEMO:
        pytest.skip("the simulated years are the public demo's (run with TRACKER_MODE=demo)")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("src.prices._GAP_FETCH", False)
        account = get_portfolio_account_id()
        history = portfolio_history(END, account_id=account)
        return {"account": account, "history": history,
                "blended": get_custom_blended_series(history.start, END),
                "sixty_forty": get_naive_series("60_40", history.start, END)}


@pytest.fixture
def demo(series, monkeypatch):
    """The demo's committed book, read as it stands: no fetch."""
    monkeypatch.setattr("src.prices._GAP_FETCH", False)
    return series


def _pieces(demo, start, end=END):
    return la.attribution_pieces(start, end, account_id=demo["account"],
                                 years=demo["history"].years)


def _between(series, start, end):
    return float(series[pd.Timestamp(end)] / series[pd.Timestamp(start)] - 1)


def _yearly(series, start, end=END):
    return annualize(_between(series, start, end),
                     (pd.Timestamp(end) - pd.Timestamp(start)).days)


# ── the arithmetic ───────────────────────────────────────────────────────────

def test_linked_effects_sum_to_the_difference_of_the_compound_returns() -> None:
    effects = pd.DataFrame({"x": [0.010, -0.004, 0.006], "y": [0.002, 0.001, -0.009]})
    b = [0.03, -0.08, 0.05]
    a = [r + e for r, e in zip(b, effects.sum(axis=1))]
    whole = math.prod(1 + r for r in a) - math.prod(1 + r for r in b)
    assert la.link(effects, a, b, 1.0).sum() == pytest.approx(whole, abs=1e-15)
    yearly = [math.prod(1 + r for r in s) ** (1 / 3) - 1 for s in (a, b)]
    assert la.link(effects, a, b, 3.0).sum() == pytest.approx(yearly[0] - yearly[1], abs=1e-15)


def test_one_piece_is_left_as_it_is() -> None:
    effects = pd.DataFrame({"x": [0.010], "y": [-0.003]})
    linked = la.link(effects, [0.047], [0.040], 1.0)
    assert linked.to_dict() == pytest.approx({"x": 0.010, "y": -0.003}, abs=1e-15)


def test_equal_returns_do_not_divide_by_zero() -> None:
    effects = pd.DataFrame({"x": [0.01, 0.0], "y": [-0.01, 0.0]})
    linked = la.link(effects, [0.02, 0.0], [0.02, 0.0], 1.0)
    assert linked.sum() == pytest.approx(0.0, abs=1e-15) and linked["x"] > 0


# ── the cuts ─────────────────────────────────────────────────────────────────

def test_a_window_is_cut_wherever_either_side_trades(demo) -> None:
    years = demo["history"].years
    bounds = la.cuts(years.base, END, years, ["2025-08-15", "2020-01-01"])
    assert bounds[0] == years.base and bounds[-1] == END and bounds == sorted(set(bounds))
    assert {"2021-12-31", "2023-06-30", "2026-06-30"} <= set(bounds), "quarter-ends"
    assert {years.joins, *years.resets, "2025-08-15"} <= set(bounds)
    assert "2020-01-01" not in bounds, "a flow outside the window cuts nothing"


@pytest.mark.parametrize("start", ["2021-09-30", "2023-11-15", "2025-05-01"])
def test_each_piece_is_what_both_sides_returned_over_it(demo, start) -> None:
    pieces = _pieces(demo, start)
    assert not pieces.price_gaps and not pieces.benchmark_gaps
    assert pieces.pieces[0].start == start and pieces.pieces[-1].end == END
    for p in pieces.pieces:
        assert p.portfolio == pytest.approx(_between(demo["history"].values, p.start, p.end), abs=1e-12)
        assert p.benchmark == pytest.approx(_between(demo["blended"], p.start, p.end), abs=1e-12)
        assert sum(p.w_p.values()) == pytest.approx(1) and sum(p.w_b.values()) == pytest.approx(1)


# ── the window ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("start", ["2021-09-30", "2023-10-01", "2023-11-15"])
def test_the_effects_sum_to_the_gap_the_page_prints(demo, start) -> None:
    pieces = _pieces(demo, start)
    bf = la.linked_brinson(pieces)
    portfolio, blended, naive = (_yearly(demo["history"].values, start),
                                 _yearly(demo["blended"], start), _yearly(demo["sixty_forty"], start))
    assert (bf.attrs["r_p"], bf.attrs["r_b"]) == pytest.approx((portfolio, blended), abs=1e-12)
    assert bf["total_effect"].sum() + bf.attrs["cash_drag"] == pytest.approx(portfolio - blended, abs=1e-12)
    design = la.linked_design(pieces, demo["sixty_forty"])
    assert set(design) == set(bf["sleeve"])
    assert sum(design.values()) == pytest.approx(blended - naive, abs=1e-12)


def test_a_fund_that_is_its_benchmark_by_another_name_adds_little(demo) -> None:
    """VOO and SPY track one index, and a sleeve's own returns are annualized with it."""
    bf = la.linked_brinson(_pieces(demo, demo["history"].start)).set_index("sleeve")
    core = bf.loc["US Large Core"]
    assert core["r_b"] == pytest.approx(_yearly(get_naive_series("spy", demo["history"].start, END),
                                                demo["history"].start), abs=1e-12)
    assert abs(core["selection_effect"]) < 0.0005 < bf.loc["US Small Cap", "selection_effect"]


def test_a_quarter_is_the_reports_own_attribution(demo) -> None:
    """One quarter of the ledger is one piece: the same rows brinson_fachler_period gives."""
    start, end = "2026-06-30", "2026-09-30"
    pieces = _pieces(demo, start, end)
    assert len(pieces.pieces) == 1
    ours = la.linked_brinson(pieces, years=1.0).set_index("sleeve").sort_index()
    report = brinson_fachler_period(start, end, account_id=demo["account"]).set_index("sleeve").sort_index()
    for column in ("w_p", "w_b", "r_p", "r_b", "allocation_effect", "selection_effect", "total_effect"):
        assert ours[column].to_dict() == pytest.approx(report[column].to_dict(), abs=1e-12), column
    assert ours.attrs["cash_drag"] == pytest.approx(report.attrs["cash_drag"], abs=1e-12)


def test_a_benchmark_with_no_price_leaves_its_sleeve_out_and_says_so(demo, monkeypatch) -> None:
    real = la.get_sleeve_benchmark_returns

    def gapped(start, end):
        frame = real(start, end)
        gaps = frame.attrs["benchmark_gaps"]
        frame = frame.assign(**{"US Small Cap": float("nan")})
        frame.attrs["benchmark_gaps"] = [*gaps, ("US Small Cap", "IWM", start)]
        return frame

    monkeypatch.setattr(la, "get_sleeve_benchmark_returns", gapped)
    pieces = _pieces(demo, "2024-06-30", "2025-03-31")
    assert ("US Small Cap", "IWM", "2024-06-30") in pieces.benchmark_gaps
    for p in pieces.pieces:
        assert "US Small Cap" not in p.w_p and "US Small Cap" not in p.w_b
        assert sum(p.w_p.values()) == pytest.approx(1) and sum(p.w_b.values()) == pytest.approx(1)


# ── each fund is read once ───────────────────────────────────────────────────

def test_reading_each_fund_once_changes_no_figure(demo, monkeypatch) -> None:
    """The blended benchmark is rebuilt every quarter; its funds are read once for them all
    (prices.read_once)."""
    import contextlib

    from src import benchmarks, prices
    reads = []
    real = prices.dividend_adjusted
    monkeypatch.setattr(prices, "dividend_adjusted", lambda t, *a, **k: (reads.append(t), real(t, *a, **k))[1])
    once = get_custom_blended_series(demo["history"].start, END)
    legs = {t for _s, _w, parts in benchmarks.blended_basket() for t, _x in parts}
    assert sorted(reads) == sorted(legs), "one read a fund"
    monkeypatch.setattr(benchmarks, "read_once", lambda *_a: contextlib.nullcontext())
    every_quarter = get_custom_blended_series(demo["history"].start, END)
    assert len(reads) > 10 * len(legs), "premise: it read each fund every quarter"
    assert (once / every_quarter - 1).abs().max() < 1e-14


def test_a_read_outside_the_block_is_its_own(demo) -> None:
    from src import prices
    with prices.read_once("2024-01-02", "2024-06-28"):
        inside = prices.get_prices("VOO", "2024-02-01", "2024-02-29")
        outside = prices.get_prices("VOO", "2023-12-01", "2024-02-29")
        inside.iloc[0, 0] = -1.0
        again = prices.get_prices("VOO", "2024-02-01", "2024-02-29")
    assert len(outside) > len(inside) and again.iloc[0, 0] > 0, "a caller's edit stays its own"
    assert prices._READ_ONCE.get() is None
