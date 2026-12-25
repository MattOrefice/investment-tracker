"""The portfolio's headline figures, for the landing page.

Computed by the functions the Performance page computes them with, over the same window
(inception to the last settled close), so the two pages print the same numbers.
"""
from __future__ import annotations

import math
from typing import NamedTuple, Optional

import pandas as pd


class Headline(NamedTuple):
    since: str              # the portfolio's first day, ISO
    through: str            # the last settled close, ISO
    total_return: float     # cumulative, time-weighted
    vs_blended: float       # total_return less the custom blended benchmark's
    vs_sp500: float         # total_return less the S&P 500's
    sleeves: int
    in_band: int            # of them, within their SAA tolerance bands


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
    from src.returns import period_return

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

    total = period_return("daily", values, flows, "SI")
    benchmarks = [s[s.index <= pd.Timestamp(through)] for s in (
        get_custom_blended_series(since, through), get_sp500_series(since, through))]
    blended, sp500 = (float(s.iloc[-1] / s.iloc[0] - 1) for s in benchmarks)
    if any(math.isnan(v) for v in (total, blended, sp500)):
        return None

    weights, weight_coverage = sleeve_weights_with_coverage(today)
    if weights.empty or unresolved_in_weights(weight_coverage):
        return None
    with get_connection() as conn:
        policy = conn.execute("SELECT name, target_weight, tolerance_band FROM asset_classes "
                              "WHERE parent_id IS NOT NULL").fetchall()
    drift = compute_drift(weights["Actual Weight"].to_dict(),
                          {r["name"]: r["target_weight"] for r in policy},
                          {r["name"]: r["tolerance_band"] for r in policy})
    return Headline(since, through, total, total - blended, total - sp500,
                    len(drift), int(drift["In Band"].sum()))
