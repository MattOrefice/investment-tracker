"""S&P 500 trailing-twelve-month P/E, from Robert Shiller's data file.

Source: ie_data.xls on shillerdata.com, the file src/shiller.py takes CAPE from, so the
two valuation lenses divide the same price: the month's average close, over the S&P 500's
as-reported earnings for the trailing four quarters. The file runs from January 1871.

The file leaves earnings blank for the months after the last reported quarter. Such a
month is divided by the newest earnings the file holds, which is what a trailing multiple
is until the next quarter is reported, and ``earnings_through`` says which month those
earnings run to, so the page can say it too. Shiller interpolates between quarter-ends,
so a settled month's earnings are its own.

multpl.com's table of the same ratio was the source until December 2026, when it had
stopped answering. It divided the recent months by earnings it estimated.

data/trailing_pe.csv is a COMMITTED INPUT (the shiller_cape.csv pattern):
get_trailing_pe() reads it and never fetches or writes;
tools/refresh_market_data.py is the only writer (fetch_trailing_pe_dataframe()
is its fetch half). A fetch that fails raises and the committed file stays
as-is. Staleness is surfaced via trailing_pe_frontier() +
asof.staleness_note, never silently repaired at read time.
"""
from datetime import date
from pathlib import Path

import pandas as pd

from src import shiller

_ROOT      = Path(__file__).resolve().parent.parent
_CACHE_CSV = _ROOT / "data" / "trailing_pe.csv"


def trailing_pe_of(data: pd.DataFrame, published: date) -> pd.DataFrame:
    """The trailing P/E of shiller.parse_data_file's rows, one row a month.

    Returns DataFrame with columns:
      date             — the month's first day
      pe               — price over trailing-four-quarter earnings, two decimals
      obs_date         — ``date``, and for the newest month ``published``, the day of the
                         file: its price is that file's latest, so the page can show a
                         precise as-of instead of a month
      earnings_through — the month the earnings run to: ``date`` itself, or the last
                         month the file has earnings for
    A month before the first earnings has no ratio and is left out."""
    own = data["earnings"].where(data["earnings"] > 0)
    out = pd.DataFrame({
        "date": data["date"],
        "pe": (data["price"] / own.ffill()).round(2),
        "obs_date": data["date"],
        "earnings_through": data["date"].where(own.notna()).ffill(),
    })
    out = out.dropna(subset=["pe"]).reset_index(drop=True)
    if out.empty:
        raise RuntimeError("ie_data.xls holds no month with a price and earnings.")
    out.loc[out.index[-1], "obs_date"] = pd.Timestamp(published)
    return out


def fetch_trailing_pe_dataframe() -> pd.DataFrame:
    """The trailing P/E from Shiller's file. TOOL-ONLY — never writes.

    Raises on failure; tools/refresh_market_data.py owns the write and reports
    fetch and write outcomes separately, so a blocked write can never
    masquerade as a network failure (the old combined path did exactly that).
    """
    file = shiller.fetch_data_file()
    return trailing_pe_of(shiller.parse_data_file(file.content), file.published)


def get_trailing_pe() -> pd.DataFrame:
    """Full-history trailing P/E DataFrame (date, pe, obs_date, earnings_through),
    ascending.

    Reads the COMMITTED CSV only — never fetches, never writes (same policy as
    get_cape_series in src/shiller.py; tools/refresh_market_data.py is the
    only writer).
    """
    if not _CACHE_CSV.exists():
        raise FileNotFoundError(
            f"Committed trailing-P/E data missing: {_CACHE_CSV}. Restore it "
            "from git, or regenerate it with tools/refresh_market_data.py."
        )
    df = pd.read_csv(_CACHE_CSV, parse_dates=["date", "obs_date", "earnings_through"])
    df = df.dropna(subset=["pe"])
    return df.sort_values("date").reset_index(drop=True)


def trailing_pe_frontier() -> "date | None":
    """Last committed P/E month (the ``date`` column's max — month-start basis,
    matching cape_frontier so the two valuation lenses read alike; the fresher
    intra-month ``obs_date`` is still shown on the panel itself). None if
    unreadable."""
    try:
        df = get_trailing_pe()
        return pd.Timestamp(df["date"].iloc[-1]).date() if len(df) else None
    except Exception:
        return None


# clear_trailing_pe_cache was removed with the auto-refresh: deleting a
# COMMITTED input so "the next load re-downloads" is exactly the write-from-
# runtime pattern this module no longer permits.
