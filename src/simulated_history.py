"""The demo portfolio's history before its ledger: today's policy simulated from October
2021 to the paper-trade portfolio's first day, May 1, 2025, and joined to it there.

Decided by the owner on December 25, 2026: twenty months was too short a record to
analyze, and five years is what every page that measures return or risk now opens on. It
changes #667's decision of October 18, 2026, which kept simulated history on the Policy
Backtest page alone. What that decision protected still holds. Nothing here writes to the
ledger, and no report section reads this module, so the paper portfolio's trades and every
locked quarter stay as they are.

The rules are the Policy Backtest's (#667), on daily prices:
  * it starts at today's targets, at the close of the first day on which every fund the
    policy holds and every leg of its benchmark is priced (base_day). The day is found,
    not chosen: AVIV was the last of them to trade;
  * each fund earns its own total return from close to close, dividends included;
  * at each month's last close, when any sleeve is outside its band, every sleeve goes
    back to target. policy_backtest.simulate finds those months, so both run one rule;
  * Real Assets is 60% VNQ and 40% PDBC, reset only when the portfolio is;
  * no contributions, trading costs or taxes.
It runs through the close of the paper portfolio's first day, the prices that portfolio was
bought at.

HINDSIGHT. The policy took its present form on POLICY_SET. Every return before that day was
known when it was written: the simulated years', and the paper portfolio's first fourteen
months too. disclosure() says so, and the pages print it with these years.

The public demo only: the personal book's history is its ledger's.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple, Optional

import pandas as pd

from src.asof import format_long_date
from src.policy_backtest import (PolicyBacktestError, Rebalance, Sleeve, book_sleeves,
                                 simulate)

# The day the demo's policy became the one it shows: twelve sleeves with these targets,
# bands and funds (commit 947635f, which split the international sleeve). A change to any of
# them is a new policy, and moves this date with it: tests/test_simulated_history.py holds
# the two together.
POLICY_SET = date(2026, 7, 19)


class SimulatedHistoryError(ValueError):
    """The simulated years cannot be computed from the prices on file."""


@dataclass(frozen=True)
class SimulatedYears:
    """The simulated portfolio, from $1 at the close of ``base`` through the close of
    ``joins``, the paper portfolio's first day. ``growth`` holds a value for every calendar
    day, weekends at the last close, as the portfolio's own value series does. ``holds`` has
    one frame per stretch between resets: each sleeve's value on every day of it, from the
    reset it starts at to the close of the next, before that one's trades."""

    base: str
    first_day: str
    joins: str
    growth: pd.Series
    rebalances: "tuple[Rebalance, ...]"
    holds: "tuple[pd.DataFrame, ...]" = field(repr=False, default=())

    @property
    def since(self) -> str:
        """'October 2021', the month of the first simulated return."""
        return date.fromisoformat(self.first_day).strftime("%B %Y")

    @property
    def resets(self) -> "tuple[str, ...]":
        """The days every sleeve was set to its target: the base, then each rebalance."""
        return tuple(h.index[0].date().isoformat() for h in self.holds)

    def in_front_of(self, values: pd.Series, flows: pd.Series) -> "tuple[pd.Series, pd.Series]":
        """The paper portfolio's daily values and external flows with these years in front.

        The simulated values are scaled to end at the paper portfolio's first value, so no
        return is made at the join: its first day's return is the simulated portfolio's, and
        every later one its own. The purchases of its first day are its starting value, not
        a deposit into the portfolio that ran before it, so that day carries no flow."""
        joins = pd.Timestamp(self.joins)
        if values.empty or values.index[0] != joins:
            raise SimulatedHistoryError(
                f"the paper portfolio's values start {values.index[0].date() if len(values) else 'nowhere'}, "
                f"not on {self.joins}, where the simulated years end")
        front = self.growth.iloc[:-1] / float(self.growth.iloc[-1]) * float(values.iloc[0])
        joined = pd.concat([front, values.astype(float)])
        flows = flows.reindex(joined.index).fillna(0.0).astype(float)
        flows.loc[joins] = 0.0
        return joined, flows

    def sleeves_over(self, start: str, end: str) -> "tuple[dict[str, float], dict[str, float]]":
        """Each sleeve's weight at the close of ``start`` and its return to the close of
        ``end``. The two must lie in one stretch between resets, where nothing trades."""
        a, b = pd.Timestamp(start), pd.Timestamp(end)
        for held in self.holds:
            if held.index[0] <= a and b <= held.index[-1] and a < held.index[-1]:
                first, last = held.loc[a], held.loc[b]
                return ((first / first.sum()).to_dict(), (last / first - 1.0).to_dict())
        raise SimulatedHistoryError(f"{start} to {end} crosses a reset, or leaves the "
                                    f"simulated years ({self.base} to {self.joins})")


def base_day(sleeves: "tuple[Sleeve, ...]") -> "tuple[str, str]":
    """The first day every fund in ``sleeves`` and every leg of the blended benchmark has a
    stored close, and the last of them to have one: (day, ticker)."""
    from src.benchmarks import blended_basket
    from src.prices import stored_span
    tickers = {f for s in sleeves for f, _w in s.mix}
    tickers |= {t for _s, weight, legs in blended_basket() if weight for t, _w in legs}
    spans = {t: stored_span(t) for t in sorted(tickers)}
    unpriced = [t for t, span in spans.items() if span is None]
    if unpriced:
        raise SimulatedHistoryError(f"no close is stored for {', '.join(unpriced)}")
    return max((span[0], t) for t, span in spans.items())


def _levels(sleeves: "tuple[Sleeve, ...]", start: str, end: str) -> pd.DataFrame:
    """Each fund's total-return level at every close from ``start`` to ``end``."""
    from src.prices import gap_fetch_cause, get_prices, total_return_series
    columns = {}
    for fund in dict.fromkeys(f for s in sleeves for f, _w in s.mix):
        try:
            level = total_return_series(get_prices(fund, start, end))
        except Exception as exc:                                 # noqa: BLE001
            cause = gap_fetch_cause(exc)       # the read's own failure; a code error raises
            if cause is None:
                raise
            raise SimulatedHistoryError(f"the price read failed for {fund}: {cause}") from exc
        level.index = pd.to_datetime(level.index)
        columns[fund] = level
    levels = pd.DataFrame(columns).sort_index()
    if levels.empty or levels.isna().any().any() or levels.index[0] != pd.Timestamp(start):
        lacking = sorted(levels.columns[levels.isna().any()]) if len(levels) else sorted(columns)
        raise SimulatedHistoryError(f"{', '.join(lacking) or 'every fund'} lacks a close "
                                    f"between {start} and {end}")
    return levels


def run(sleeves: "tuple[Sleeve, ...]", base: str, joins: str) -> SimulatedYears:
    """``sleeves`` simulated from the close of ``base`` to the close of ``joins``."""
    levels = _levels(sleeves, base, joins)
    month = levels.index.strftime("%Y-%m")
    # The month-end checks: each month's last close, up to the month before the paper
    # portfolio's first, which starts at target itself.
    closes = levels.groupby(month).tail(1)
    checks = closes[(closes.index > levels.index[0]) & (closes.index.strftime("%Y-%m") < joins[:7])]
    points = pd.concat([levels.iloc[:1], checks])
    monthly = points.pct_change().iloc[1:]
    monthly.index = monthly.index.strftime("%Y-%m")
    rebalances = simulate(monthly, sleeves).rebalances if len(monthly) else ()

    day_of = dict(zip(checks.index.strftime("%Y-%m"), checks.index))
    bounds = [levels.index[0], *(day_of[r.month] for r in rebalances), levels.index[-1]]
    value, parts, holds = 1.0, [], []
    for start, stop in zip(bounds, bounds[1:]):
        stretch = levels.loc[start:stop]
        # Computed at the closes and carried over the days between, so a weekend repeats
        # Friday's value to the last bit and is never counted as a trading day.
        held = pd.DataFrame({
            s.name: value * s.target * sum(w * stretch[f] / stretch[f].iloc[0] for f, w in s.mix)
            for s in sleeves})
        held = held.reindex(pd.date_range(start, stop, freq="D")).ffill()
        # Measured from its own first day, so a reset's rounding is no return on the next.
        total = held.sum(axis=1)
        total = total / total.iloc[0] * value
        parts.append(total if not parts else total.iloc[1:])
        holds.append(held)
        value = float(total.iloc[-1])
    growth = pd.concat(parts)
    return SimulatedYears(base=base, first_day=levels.index[1].date().isoformat(), joins=joins,
                          growth=growth, rebalances=tuple(rebalances), holds=tuple(holds))


def simulated_years(inception: str) -> Optional[SimulatedYears]:
    """The simulated years in front of a paper portfolio that starts on ``inception``, and
    None for the personal book. Raises SimulatedHistoryError when the prices on file cannot
    give the demo any."""
    from src import config
    if not config.IS_DEMO:
        return None
    sleeves = book_sleeves()
    base, last = base_day(sleeves)
    if base >= inception:
        raise SimulatedHistoryError(f"{last} has no close before {format_long_date(base)}")
    return run(sleeves, base, inception)


def years_or_reason(inception: str) -> "tuple[Optional[SimulatedYears], Optional[str]]":
    """simulated_years, and why there are none where the demo should have them: a fund with
    no price, or a policy the backtest's rules do not cover. The pages then measure the
    portfolio from its first trade and print unavailable_note, rather than failing."""
    try:
        return simulated_years(inception), None
    except (SimulatedHistoryError, PolicyBacktestError) as exc:
        return None, str(exc)


def unavailable_note(inception: str, reason: str) -> str:
    """What a page says in place of disclosure() when the simulated years are missing."""
    return (f"The simulated years before {format_long_date(inception)} are not shown: {reason}. "
            "The figures below start on that day, with the paper-trade portfolio's first trade.")


class PortfolioHistory(NamedTuple):
    """The portfolio as the pages measure it. ``start`` is the day whose close the first
    return is measured from, ``values`` and ``flows`` its daily value and external flows to
    the last settled close, and ``years`` the simulated years in front, or None."""

    start: str
    values: pd.Series
    flows: pd.Series
    years: Optional[SimulatedYears]


def portfolio_history(today: str, *, account_id: int) -> PortfolioHistory:
    """The whole history through the last close settled by ``today``: the simulated years,
    where the book has them, then the ledger's own. Raises holdings.UnpricedHoldingError
    when a holding has no price on a day it was held."""
    from src.holdings import (get_external_cashflow_series, get_inception_date,
                              get_portfolio_value_series, last_settled_price_date)
    inception = get_inception_date(account_id=account_id)
    values = get_portfolio_value_series(inception, today, account_id=account_id)
    values = values[values.index <= pd.Timestamp(last_settled_price_date(inception, today))]
    flows = (get_external_cashflow_series(inception, today, account_id=account_id)
             .reindex(values.index).fillna(0.0))
    years, _why = years_or_reason(inception)
    if years is None or values.empty or not float(values.iloc[0]) > 0:
        return PortfolioHistory(inception, values, flows, None)
    return PortfolioHistory(years.base, *years.in_front_of(values, flows), years)


def start_month() -> Optional[str]:
    """'October 2021' for the public demo, or None where there are no simulated years or
    the prices on file cannot say. Read by the banner on every demo page, so it finds the
    base day and simulates nothing."""
    from src import config
    from src.prices import get_prices
    if not config.IS_DEMO:
        return None
    try:
        base, _last = base_day(book_sleeves())
        later = [d for d in get_prices("SPY", base, _plus(base, 7)).index
                 if pd.Timestamp(d) > pd.Timestamp(base)]
        return pd.Timestamp(later[0]).strftime("%B %Y") if later else None
    except Exception:                                            # noqa: BLE001
        return None


def _plus(day: str, days: int) -> str:
    return (pd.Timestamp(day) + pd.Timedelta(days=days)).date().isoformat()


def disclosure(years: SimulatedYears) -> str:
    """What the years in front of the ledger are, and what the reader should make of them.
    Printed under the title of every page that measures the portfolio over them."""
    return (
        f"**Simulated from {format_long_date(years.first_day)} to "
        f"{format_long_date(years.joins)}:** today's policy, held in its own funds, with every "
        "sleeve returned to target at a month-end when one is outside its band. After that, "
        "the paper-trade portfolio. The policy took its present form on "
        f"{format_long_date(POLICY_SET)}, so every return before that date has the benefit of "
        "hindsight. No trading cost or tax is taken out, and no account earned these returns.")
