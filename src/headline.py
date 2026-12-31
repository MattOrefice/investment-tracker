"""The portfolio's headline figures, for the landing page.

Computed by the functions the Performance page computes them with, over the same window (the
whole history, to the last settled close), so the two pages print the same numbers. The
public demo's history starts with its simulated years (src/simulated_history.py) and is read
as a yearly return; the personal book's starts with its first trade.
"""
from __future__ import annotations

import math
from typing import NamedTuple, Optional

import pandas as pd


class Headline(NamedTuple):
    since: str              # the first day measured, ISO
    through: str            # the last settled close, ISO
    total_return: float     # time-weighted: per year where joins is given, else cumulative
    vs_blended: float       # total_return less the custom blended benchmark's
    vs_sp500: float         # total_return less the S&P 500's
    sleeves: int
    in_band: int            # of them, within their SAA tolerance bands
    joins: Optional[str]    # ISO, where the simulated years end, if there are any
    ytd: float              # time-weighted, this calendar year
    drawdown: float         # the deepest fall from a high, as Performance's risk table has it
    growth: dict            # each line of the cumulative return chart, by name
    policy: pd.DataFrame    # by sleeve: Target, Actual and Drift, as weights


def since_inception(today: str) -> Optional[Headline]:
    """The figures as of ``today`` (ISO), or None when any one of them cannot be computed
    over the whole book: no portfolio yet, a holding or a benchmark with no price. The
    Performance page says which; a headline with a gap in it would only mislead."""
    from src.benchmarks import get_custom_blended_series, get_sp500_series
    from src.coverage import unresolved_in_weights
    from src.db import get_connection
    from src.holdings import (PortfolioAccountUnresolved, get_external_cashflow_series,
                              get_inception_date, get_portfolio_account_id,
                              last_settled_price_date, portfolio_value_series_with_coverage,
                              sleeve_weights_with_coverage)
    from src.rebalance import compute_drift
    from src.returns import annualize, period_return, twr_index
    from src.simulated_history import years_or_reason

    try:
        account = get_portfolio_account_id()
    except PortfolioAccountUnresolved:
        return None
    since = get_inception_date(account_id=account)
    values, coverage = portfolio_value_series_with_coverage(since, today, account_id=account)
    if values.empty or coverage.unresolved_tickers() or coverage.unpriced_held:
        return None
    flows = (get_external_cashflow_series(since, today, account_id=account)
             .reindex(values.index).fillna(0.0))
    through = last_settled_price_date(since, today)
    settled = values.index <= pd.Timestamp(through)
    values, flows = values[settled], flows[settled]
    if len(values) < 2:
        return None

    years, _why = years_or_reason(since)
    start = since if years is None else years.base
    if years is not None:
        values, flows = years.in_front_of(values, flows)
    returns = [period_return("daily", values, flows, "SI")]
    ytd = period_return("daily", values, flows, "YTD")
    growth = {"Portfolio": twr_index(values, flows)}
    drawdown = float((growth["Portfolio"] / growth["Portfolio"].cummax() - 1).min())
    for name, series in (("Custom Blended", get_custom_blended_series(start, through)),
                         ("S&P 500", get_sp500_series(start, through))):
        growth[name] = series = series[series.index <= pd.Timestamp(through)]
        returns.append(float(series.iloc[-1] / series.iloc[0] - 1))
    if any(math.isnan(r) for r in returns):
        return None
    if years is not None:
        days = (pd.Timestamp(through) - pd.Timestamp(start)).days
        returns = [annualize(r, days) for r in returns]
    total, blended, sp500 = returns

    weights, weight_coverage = sleeve_weights_with_coverage(today)
    if weights.empty or unresolved_in_weights(weight_coverage):
        return None
    with get_connection() as conn:
        policy = conn.execute("SELECT name, target_weight, tolerance_band FROM asset_classes "
                              "WHERE parent_id IS NOT NULL").fetchall()
    drift = compute_drift(weights["Actual Weight"].to_dict(),
                          {r["name"]: r["target_weight"] for r in policy},
                          {r["name"]: r["tolerance_band"] for r in policy})
    first, joins = (since, None) if years is None else (years.first_day, years.joins)
    return Headline(first, through, total, total - blended, total - sp500,
                    len(drift), int(drift["In Band"].sum()), joins, ytd, drawdown, growth,
                    drift.rename(columns={"Target Weight": "Target", "Actual Weight": "Actual"})
                    [["Target", "Actual", "Drift"]].sort_values("Target", ascending=False))
