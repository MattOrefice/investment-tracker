"""Time-weighted return calculations: daily-linked and Modified Dietz."""
from datetime import date, timedelta
from typing import Literal

import pandas as pd

# The trailing windows counted in years, each year 365 calendar days, so a 3-year return
# annualizes to its exact cube root (annualize).
_TRAILING_YEARS = {"1Y": 365, "3Y": 3 * 365}


def period_bounds(
    period: str, anchor_end: "date | str", inception: "date | str"
) -> "tuple[str, str]":
    """Return ``(start_iso, end_iso)`` for a return/attribution window.

    Windows anchor on ``anchor_end`` — the last date for which prices exist (the
    value series' last data point), NOT the wall-clock ``date.today()``. This is
    what keeps an attribution window aligned with the price-series window it is
    reconciled against: both sides must slice from the same calendar anchor, or
    they diverge whenever the price cache lags the calendar (today > last_date),
    which on a short (1M) window is a 15-42 bps reconciliation gap. Trailing
    windows offset back from ``anchor_end``; SI uses ``inception``.
    """
    if isinstance(anchor_end, str):
        anchor_end = date.fromisoformat(anchor_end)
    end_iso = anchor_end.isoformat()
    if period == "SI":
        start_iso = inception if isinstance(inception, str) else inception.isoformat()
    elif period in _TRAILING_YEARS:
        start_iso = (anchor_end - timedelta(days=_TRAILING_YEARS[period])).isoformat()
    elif period == "YTD":
        start_iso = f"{anchor_end.year}-01-01"
    elif period == "3M":
        start_iso = (anchor_end - timedelta(days=90)).isoformat()
    elif period == "1M":
        start_iso = (anchor_end - timedelta(days=30)).isoformat()
    else:
        raise ValueError(f"unknown period: {period!r}")
    return start_iso, end_iso


def clamped_period_bounds(
    period: str, anchor_end: "date | str", inception: "date | str"
) -> "tuple[str, str, bool]":
    """``(start_iso, end_iso, clamped)``: period_bounds with the start clamped to
    inception, and whether it was (#334).

    For ATTRIBUTION, where a window starting before inception otherwise computes zero
    rows and renders nothing: the portfolio did not exist for the start of that window,
    and the price-series side of the reconciliation (the value series and the naive
    benchmark both begin at inception) already starts there. Clamping makes the
    attribution window agree with it; ``clamped`` is what the page discloses.

    Not for the returns TABLE: there, a pre-inception window is SUPPRESSED rather than
    clamped (period_window_predates_inception), because a "1 Year" return must not
    describe a months-old book.
    """
    start, end = period_bounds(period, anchor_end, inception)
    inc = inception if isinstance(inception, str) else inception.isoformat()
    if start < inc:                          # ISO strings compare lexicographically
        return inc, end, True
    return start, end, False


def period_window_predates_inception(
    period: str, anchor_end: "date | str", inception: "date | str"
) -> bool:
    """True when a trailing period's window starts BEFORE inception.

    Such a window cannot represent a true period of that length — the portfolio
    did not exist for all of it, so the return would clip to the available history
    and misrepresent (e.g.) a days-old portfolio as having a "1 Year" return.
    Callers suppress these rows.

    Always False for:
      - "SI": by definition the portfolio's actual life (always legitimate).
      - "YTD": "this year so far" is a real period even when the portfolio started
        mid-year — it never claims a full year.
    Uses period_bounds, so it shares the settled-frontier window logic.
    """
    if period in ("SI", "YTD"):
        return False
    start, _ = period_bounds(period, anchor_end, inception)
    inc = inception if isinstance(inception, str) else inception.isoformat()
    return start < inc  # ISO strings compare lexicographically


def twr_daily_linked(values: pd.Series, cashflows: pd.Series) -> float:
    """
    Chain-linked daily TWR.

    For each day t: r_t = (V_t - V_{t-1} - CF_t) / V_{t-1}
    Cash flows are assumed to occur at the END of day t (after the day's market
    move): the day's flow is netted from the value change but earns nothing that
    day, so the denominator is the bare prior value V_{t-1}. (Beginning-of-day
    timing would put the flow in the denominator, V_{t-1} + CF_t.)
    Returns cumulative product(1 + r_t) - 1.

    A flow on the series' first date is treated as the starting NAV, not a
    mid-period flow — the chain starts at the second observation.
    """
    if len(values) < 2:
        return 0.0

    cf = cashflows.reindex(values.index).fillna(0.0)
    cumulative = 1.0

    for i in range(1, len(values)):
        v_prev = float(values.iloc[i - 1])
        if v_prev == 0.0:
            continue
        v_curr  = float(values.iloc[i])
        cf_curr = float(cf.iloc[i])
        r = (v_curr - v_prev - cf_curr) / v_prev
        cumulative *= (1.0 + r)

    return cumulative - 1.0


def twr_index(values: pd.Series, cashflows: pd.Series) -> pd.Series:
    """Growth of $1 under the chain-linked daily TWR, one value per observation.

    twr_daily_linked's chain, kept as a series rather than collapsed to its end: the
    first observation is the starting NAV (1.0), a zero prior value contributes no
    return, and ``twr_index(v, cf).iloc[-1] - 1`` equals ``twr_daily_linked(v, cf)``.
    For plotting cumulative return on a book with deposits, where
    ``values / values.iloc[0]`` draws every deposit as a gain (#349).
    """
    v = values.astype(float)
    cf = cashflows.reindex(v.index).fillna(0.0).astype(float)
    prev = v.shift(1)
    r = ((v - prev - cf) / prev).where(prev != 0.0, 0.0).fillna(0.0)
    return (1.0 + r).cumprod()


def calendar_years(growth: pd.Series) -> pd.Series:
    """Each calendar year's return, by year, from a daily growth series (twr_index, or a
    benchmark's). A year is measured from the last value of the year before it, and the
    first from the series' first value, so the first and last years are partial unless the
    series covers them. A first year holding nothing but that value has no return."""
    last = growth.groupby(growth.index.year).last()
    base = last.shift(1)
    base.iloc[0] = growth.iloc[0]
    years = last / base - 1.0
    return years if growth.index[0] < growth.index[growth.index.year == last.index[0]][-1] else years.iloc[1:]


def flow_netted_daily_returns(values: pd.Series, cashflows: "pd.Series | None") -> pd.Series:
    """Each observation's return with that day's external flow taken out, one value per
    observation, the first NaN (#686).

    For each day t: r_t = (V_t - V_{t-1} - CF_t) / V_{t-1}, twr_daily_linked's step, so a
    contribution is not counted as return. The Performance page's risk windows, the
    benchmark attribution regression and the Risk page's factor regression take the
    portfolio's daily return from here. The two regressions used to take the value
    series' pct_change, which read a deposit as that day's return.

    Only days with a nonzero flow are touched: every other day keeps its exact
    pct_change value, so a series with no flows, or ``cashflows=None``, gives
    bit-identical returns. A flow on the first date is the starting NAV (pct_change's
    first row is NaN). A day whose prior value is zero keeps pct_change's value rather
    than dividing by zero.
    """
    returns = values.pct_change()
    if cashflows is None:
        return returns
    cf = cashflows.reindex(returns.index).fillna(0.0)
    v_prev = values.shift(1)
    flow_days = returns.index[returns.notna() & (cf != 0.0) & (v_prev != 0.0)]
    if len(flow_days):
        returns.loc[flow_days] = (
            values.loc[flow_days] - v_prev.loc[flow_days] - cf.loc[flow_days]
        ) / v_prev.loc[flow_days]
    return returns


def twr_modified_dietz(values: pd.Series, cashflows: pd.Series) -> float:
    """
    Modified Dietz approximation to TWR.

    Return = (V_end - V_start - sum(CF)) / (V_start + sum(w_i * CF_i))
    where w_i = (end_date - cf_date).days / total_days — the fraction of the
    period the flow was invested, with END-of-day timing (a flow on day t is
    not invested on day t itself), matching twr_daily_linked's convention.

    Cash flows on the first date are excluded (treated as the starting NAV).
    """
    if len(values) < 2:
        return 0.0

    v_start  = float(values.iloc[0])
    v_end    = float(values.iloc[-1])
    start_ts = pd.Timestamp(values.index[0])
    end_ts   = pd.Timestamp(values.index[-1])
    total_days = (end_ts - start_ts).days

    if total_days == 0:
        return (v_end - v_start) / v_start if v_start != 0.0 else 0.0

    # Exclude the first date — that's the starting NAV, not a mid-period flow
    cf = cashflows.reindex(values.index).fillna(0.0).iloc[1:]
    total_cf = float(cf.sum())

    weighted_cf = 0.0
    for dt, flow in cf.items():
        if flow == 0.0:
            continue
        days_remaining = (end_ts - pd.Timestamp(dt)).days
        w = days_remaining / total_days
        weighted_cf += w * float(flow)

    denominator = v_start + weighted_cf
    if denominator == 0.0:
        return 0.0

    return (v_end - v_start - total_cf) / denominator


def annualize(cumulative_return: float, days: int) -> float:
    """Annualize a cumulative return over a number of calendar days."""
    if days <= 0:
        return 0.0
    return (1.0 + cumulative_return) ** (365.0 / days) - 1.0


def period_return(
    method: Literal["daily", "modified_dietz"],
    values: pd.Series,
    cashflows: pd.Series,
    period: Literal["1M", "3M", "YTD", "1Y", "3Y", "SI"],
) -> float:
    """
    Compute TWR for the given period by slicing the full inception-to-date series.

    period:
      'SI'  — since inception (full series)
      '1Y'  — trailing 365 calendar days
      '3Y'  — trailing 1,095 calendar days (cumulative: annualize() makes it yearly)
      'YTD' — Jan 1 of the last date's year through last date
      '3M'  — trailing 90 calendar days
      '1M'  — trailing 30 calendar days
    """
    if len(values) < 2:
        return 0.0

    last_ts   = pd.Timestamp(values.index[-1])
    last_date = last_ts.date()

    if period == "SI":
        start_ts = pd.Timestamp(values.index[0])
    elif period in _TRAILING_YEARS:
        start_ts = pd.Timestamp(last_date - timedelta(days=_TRAILING_YEARS[period]))
    elif period == "YTD":
        start_ts = pd.Timestamp(date(last_date.year, 1, 1))
    elif period == "3M":
        start_ts = pd.Timestamp(last_date - timedelta(days=90))
    elif period == "1M":
        start_ts = pd.Timestamp(last_date - timedelta(days=30))
    else:
        return 0.0

    v_slice = values[values.index >= start_ts]
    if len(v_slice) < 2:
        return 0.0

    cf_slice = cashflows.reindex(v_slice.index).fillna(0.0)

    if method == "daily":
        return twr_daily_linked(v_slice, cf_slice)
    return twr_modified_dietz(v_slice, cf_slice)
