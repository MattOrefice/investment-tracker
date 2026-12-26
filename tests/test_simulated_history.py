"""The demo's history before its ledger (src/simulated_history.py): the rules it follows, the
join to the paper portfolio's record, and what it must leave alone.

Twenty months was too short a record to analyze, so today's policy is simulated from October
2021 and joined to the paper portfolio's own returns on its first day. The simulation runs
the Policy Backtest's rules on daily prices. The checks here run them again by a second route,
a day at a time, and hold every window inside the ledger to what the ledger alone gives.
"""
from __future__ import annotations

import ast
import hashlib
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src import policy_backtest as pb
from src import simulated_history as sh
from src.returns import calendar_years, flow_netted_daily_returns, period_return, twr_index

ROOT = Path(__file__).resolve().parent.parent
JOINS = "2025-05-01"


def _demo_only() -> None:
    from src import config
    if not config.IS_DEMO:
        pytest.skip("the simulated years are the public demo's (run with TRACKER_MODE=demo)")


@pytest.fixture
def committed(monkeypatch):
    """The demo's committed book, read as it stands: no fetch."""
    _demo_only()
    monkeypatch.setattr("src.prices._GAP_FETCH", False)


@pytest.fixture(scope="module")
def book():
    """(the simulated years, the ledger's values and flows), read once, with no fetch."""
    _demo_only()
    from src.holdings import (get_external_cashflow_series, get_portfolio_account_id,
                              get_portfolio_value_series)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("src.prices._GAP_FETCH", False)
        account = get_portfolio_account_id()
        return (sh.simulated_years(JOINS), (
            get_portfolio_value_series(JOINS, "2026-09-30", account_id=account),
            get_external_cashflow_series(JOINS, "2026-09-30", account_id=account)))


@pytest.fixture
def years(book, committed) -> sh.SimulatedYears:
    return book[0]


@pytest.fixture
def ledger(book) -> "tuple[pd.Series, pd.Series]":
    return book[1]


# ── the start is found, not chosen ───────────────────────────────────────────

def test_the_start_is_the_first_day_everything_has_a_close(years) -> None:
    from src.benchmarks import blended_basket
    from src.prices import stored_span
    funds = {f for s in pb.book_sleeves() for f, _w in s.mix}
    legs = {t for _s, weight, parts in blended_basket() if weight for t, _w in parts}
    firsts = {t: stored_span(t)[0] for t in funds | legs}
    assert years.base == max(firsts.values()) == "2021-09-30"
    assert [t for t, d in firsts.items() if d == years.base] == ["AVIV"]
    assert sh.start_month() == years.since
    assert (years.first_day, years.joins, years.since) == ("2021-10-01", JOINS, "October 2021")


# ── the rules ────────────────────────────────────────────────────────────────

def _day_by_day(start: str, end: str) -> "tuple[pd.Series, list[str]]":
    """The same portfolio by a second route: one day at a time from daily returns, with the
    band check written out here."""
    sleeves = pb.book_sleeves()
    returns = sh._levels(sleeves, start, end).pct_change().iloc[1:]
    held = {(s.name, f): s.target * w for s in sleeves for f, w in s.mix}
    wealth, traded = {pd.Timestamp(start): 1.0}, []
    days = list(returns.index)
    for i, day in enumerate(days):
        held = {k: v * (1 + returns.at[day, k[1]]) for k, v in held.items()}
        total = sum(held.values())
        wealth[day] = total
        month_end = i + 1 < len(days) and days[i + 1].month != day.month
        weight = {s.name: sum(held[(s.name, f)] for f, _w in s.mix) / total for s in sleeves}
        if month_end and any(abs(weight[s.name] - s.target) > s.band for s in sleeves):
            held = {(s.name, f): total * s.target * w for s in sleeves for f, w in s.mix}
            traded.append(day.strftime("%Y-%m"))
    return pd.Series(wealth), traded


def test_it_is_the_policys_rules_run_a_day_at_a_time(years) -> None:
    wealth, traded = _day_by_day(years.base, years.joins)
    gap = (years.growth.reindex(wealth.index) / wealth - 1).abs().max()
    assert gap < 1e-12
    assert [r.month for r in years.rebalances] == traded
    assert len(traded) >= 2, "premise: the band check trades in these years"


def test_a_weekend_repeats_fridays_value_exactly(years) -> None:
    """A rounding error on a day with no market would be counted as a trading day."""
    moved = years.growth.pct_change().iloc[1:]
    assert not (moved[moved.index.day_of_week >= 5] != 0).any()


def _levels(**columns) -> pd.DataFrame:
    days = pd.bdate_range("2024-01-31", periods=len(next(iter(columns.values()))))
    return pd.DataFrame(columns, index=days, dtype=float)


@pytest.fixture
def two_sleeves(monkeypatch):
    """A half-and-half policy with 5-point bands, on prices the test writes."""
    sleeves = (pb.Sleeve("A", 0.5, 0.05, (("AAA", 1.0),)),
               pb.Sleeve("B", 0.5, 0.05, (("BBB", 0.6), ("CCC", 0.4))))

    def run(levels: pd.DataFrame) -> sh.SimulatedYears:
        monkeypatch.setattr(sh, "_levels", lambda _s, a, b: levels.loc[a:b])
        return sh.run(sleeves, levels.index[0].date().isoformat(),
                      levels.index[-1].date().isoformat())

    return run


def test_only_a_month_end_outside_the_band_trades(two_sleeves) -> None:
    """A doubles mid-February and is back by the month's last close: no trade. In March it
    ends the month up: every sleeve is reset at that close, and B's two funds to 60/40."""
    n = 60                                             # January 31 to April 23
    a = [100.0] * n
    days = pd.bdate_range("2024-01-31", periods=n)
    for i, d in enumerate(days):
        if d == pd.Timestamp("2024-02-14"):
            a[i] = 200.0
        if d >= pd.Timestamp("2024-03-15"):
            a[i] = 150.0
    b = [100.0 + (1.0 if d >= pd.Timestamp("2024-03-15") else 0.0) for d in days]
    got = two_sleeves(_levels(AAA=a, BBB=b, CCC=[100.0] * n))
    assert [(r.month, r.triggers) for r in got.rebalances] == [("2024-03", ("A", "B"))]
    assert got.resets == ("2024-01-31", "2024-03-29")
    weights, _returns = got.sleeves_over("2024-03-29", "2024-04-05")
    assert weights == pytest.approx({"A": 0.5, "B": 0.5})
    before, _returns = got.sleeves_over("2024-03-28", "2024-03-29")
    assert before["A"] == pytest.approx(0.75 / (0.75 + 0.5 * (0.6 * 1.01 + 0.4)))


def test_nothing_later_changes_an_earlier_day(two_sleeves) -> None:
    n = 60
    base = _levels(AAA=[100 + i for i in range(n)], BBB=[100.0] * n, CCC=[90.0] * n)
    shocked = base.copy()
    shocked.iloc[40:] *= 3
    first, second = two_sleeves(base), two_sleeves(shocked)
    until = base.index[39]
    pd.testing.assert_series_equal(first.growth.loc[:until], second.growth.loc[:until])


def test_a_fund_with_a_missing_close_stops_it(monkeypatch, committed) -> None:
    import src.prices as prices
    real = prices.get_prices

    def holed(ticker, *a, **k):
        frame = real(ticker, *a, **k)
        return frame.drop(frame.index[5]) if ticker == "VTV" else frame

    monkeypatch.setattr(prices, "get_prices", holed)
    with pytest.raises(sh.SimulatedHistoryError, match="VTV lacks a close"):
        sh.simulated_years(JOINS)
    assert sh.years_or_reason(JOINS)[0] is None and "VTV" in sh.years_or_reason(JOINS)[1]


def test_a_failed_read_is_said_and_a_code_error_raises(monkeypatch, committed) -> None:
    import src.prices as prices

    def fails(exc):
        def read(*_a, **_k):
            raise exc
        return read

    monkeypatch.setattr(prices, "get_prices", fails(ConnectionError("down")))
    years, why = sh.years_or_reason(JOINS)
    assert years is None and why.startswith("the price read failed for ") and "network error" in why
    monkeypatch.setattr(prices, "get_prices", fails(KeyError("a bug")))
    with pytest.raises(KeyError):
        sh.years_or_reason(JOINS)


def test_a_fund_with_no_price_until_the_ledger_leaves_no_simulated_years(committed) -> None:
    """The page then opens on the ledger's first day and names the fund."""
    years, why = sh.years_or_reason("2021-09-30")
    assert years is None and why == "AVIV has no close before September 30, 2021"
    assert "are not shown: AVIV has no close" in sh.unavailable_note("2021-09-30", why)


# ── the join ─────────────────────────────────────────────────────────────────

def test_every_window_inside_the_ledger_is_the_ledgers_own(years, ledger) -> None:
    values, flows = ledger
    joined, joined_flows = years.in_front_of(values, flows)
    for window in ("1M", "3M", "YTD", "1Y"):
        assert (period_return("daily", joined, joined_flows, window)
                == pytest.approx(period_return("daily", values, flows, window), abs=1e-15))
    pd.testing.assert_series_equal(joined.loc[JOINS:], values.astype(float), check_freq=False)


def test_the_whole_history_is_the_two_records_compounded(years, ledger) -> None:
    values, flows = ledger
    joined, joined_flows = years.in_front_of(values, flows)
    whole = 1 + period_return("daily", joined, joined_flows, "SI")
    alone = 1 + period_return("daily", values, flows, "SI")
    assert whole == pytest.approx(float(years.growth.iloc[-1]) * alone, rel=1e-12)


def test_the_first_days_purchases_are_not_a_deposit(years, ledger) -> None:
    """They are the paper portfolio's starting value. Counted as a flow, the join day would
    lose the whole portfolio."""
    values, flows = ledger
    assert flows[JOINS] == pytest.approx(values[JOINS], rel=1e-3), "premise"
    joined, joined_flows = years.in_front_of(values, flows)
    assert joined_flows[JOINS] == 0.0
    on_the_day = flow_netted_daily_returns(joined, joined_flows)[JOINS]
    assert on_the_day == pytest.approx(years.growth.pct_change().iloc[-1], rel=1e-9)
    later = flows.copy()
    later.loc["2025-06-02"] = 25.0
    assert years.in_front_of(values, later)[1]["2025-06-02"] == 25.0


def test_a_record_that_starts_elsewhere_is_refused(years, ledger) -> None:
    values, flows = ledger
    with pytest.raises(sh.SimulatedHistoryError, match="not on 2025-05-01"):
        years.in_front_of(values.iloc[3:], flows)


def test_calendar_years_compound_to_the_whole(years, ledger) -> None:
    joined, flows = years.in_front_of(*ledger)
    by_year = calendar_years(twr_index(joined, flows))
    assert list(by_year.index) == [2021, 2022, 2023, 2024, 2025, 2026]
    assert (1 + by_year).prod() == pytest.approx(1 + period_return("daily", joined, flows, "SI"))
    from_the_last_day = joined.loc["2021-12-31":]
    assert list(calendar_years(from_the_last_day).index) == [2022, 2023, 2024, 2025, 2026]


# ── where it does not reach ──────────────────────────────────────────────────

def test_the_personal_book_has_none(monkeypatch) -> None:
    from src import config
    monkeypatch.setattr(config, "IS_DEMO", False)
    assert sh.simulated_years("2026-06-09") is None
    assert sh.years_or_reason("2026-06-09") == (None, None)
    assert sh.start_month() is None


def test_no_report_or_lock_reads_it() -> None:
    """A locked quarter holds prices and policy and no method, so a report section that read
    these years would move every locked quarter."""
    reading = {}
    for path in sorted((ROOT / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        if names & {"src.simulated_history", "src.linked_attribution"}:
            reading[path.name] = True
    assert set(reading) == {"config.py", "headline.py", "linked_attribution.py"}


# ── the date the policy was set ──────────────────────────────────────────────

# The policy as POLICY_SET dates it. A different one is a new policy, set on another day.
THE_POLICY = "0c82a72c141e"


def test_the_policys_date_moves_when_the_policy_does(committed) -> None:
    """The pages mark POLICY_SET on their charts and call everything before it hindsight. If a
    target, a band or a fund changes, set POLICY_SET to that day and this to the new policy."""
    said = repr([(s.name, round(s.target, 6), round(s.band, 6), s.mix) for s in pb.book_sleeves()])
    assert hashlib.sha256(said.encode()).hexdigest()[:12] == THE_POLICY
    assert sh.POLICY_SET == date(2026, 7, 19)


def test_the_disclosure_says_what_is_simulated_and_when_the_policy_was_set(years) -> None:
    said = sh.disclosure(years)
    for fact in ("Simulated from October 1, 2021 to May 1, 2025", "July 19, 2026", "hindsight",
                 "No trading cost or tax", "no account earned these returns"):
        assert fact in said
