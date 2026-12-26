"""Tests for src/trailing_pe.py: the S&P 500's trailing P/E from Shiller's data file."""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src.shiller import parse_data_file
from src.trailing_pe import get_trailing_pe, trailing_pe_of

LAST = (Path(__file__).resolve().parent / "fixtures" / "ie_data_2025_2026.xls").read_bytes()
PUBLISHED = date(2026, 12, 4)


def test_a_settled_month_divides_by_its_own_earnings():
    row = trailing_pe_of(parse_data_file(LAST), PUBLISHED).set_index("date").loc["2026-09-01"]
    assert row["pe"] == 25.95                                   # 7,669.41 over 295.52
    assert row["obs_date"] == row["earnings_through"] == pd.Timestamp("2026-09-01")


def test_a_month_after_the_last_reported_quarter_divides_by_that_quarters_earnings():
    """The file has no earnings for October to December 2026. Each is priced over the four
    quarters through September, and says so."""
    df = trailing_pe_of(parse_data_file(LAST), PUBLISHED).set_index("date")
    assert df.loc["2026-10-01":, "pe"].tolist() == [26.15, 25.01, 25.06]
    assert set(df.loc["2026-10-01":, "earnings_through"]) == {pd.Timestamp("2026-09-01")}


def test_only_the_newest_month_is_dated_by_the_file():
    df = trailing_pe_of(parse_data_file(LAST), PUBLISHED)
    assert df["obs_date"].iloc[-1] == pd.Timestamp(PUBLISHED)
    assert (df["obs_date"].iloc[:-1] == df["date"].iloc[:-1]).all()


def _rows(earnings) -> pd.DataFrame:
    months = pd.date_range("2008-10-01", periods=len(earnings), freq="MS")
    return pd.DataFrame({"date": months, "price": 900.0, "earnings": earnings})


def test_a_month_with_no_earnings_yet_is_left_out():
    df = trailing_pe_of(_rows([None, 45.0, None]), date(2008, 12, 4))
    assert df["date"].tolist() == [pd.Timestamp("2008-11-01"), pd.Timestamp("2008-12-01")]
    assert df["pe"].tolist() == [20.0, 20.0]


def test_a_loss_gives_no_negative_multiple():
    """Trailing earnings came close to zero in 2009 and have never been below it in this
    record. If they were, the month would keep the last positive year's and say which."""
    df = trailing_pe_of(_rows([45.0, -3.0]), date(2008, 11, 4))
    assert df["pe"].tolist() == [20.0, 20.0]
    assert df["earnings_through"].iloc[-1] == pd.Timestamp("2008-10-01")


def test_a_file_with_no_earnings_at_all_is_refused():
    with pytest.raises(RuntimeError, match="no month with a price and earnings"):
        trailing_pe_of(_rows([None, None]), date(2008, 11, 4))


def test_the_committed_series_is_whole_and_says_what_it_divides_by():
    df = get_trailing_pe()
    assert list(df.columns) == ["date", "pe", "obs_date", "earnings_through"]
    assert list(df["date"]) == list(pd.date_range("1871-01-01", periods=len(df), freq="MS"))
    assert (df["earnings_through"] <= df["date"]).all()
    lag = df["date"].iloc[-1].to_period("M") - df["earnings_through"].iloc[-1].to_period("M")
    assert lag.n <= 8, "the newest earnings are two reported quarters old at most"


# ── live fetch (excluded from the default suite via pytest.ini) ───────────────

@pytest.mark.live_data
def test_live_trailing_pe_fetch_is_current():
    from src.trailing_pe import fetch_trailing_pe_dataframe

    df = fetch_trailing_pe_dataframe()
    assert len(df) > 1500  # monthly since 1871
    last = df.iloc[-1]
    assert 5.0 < float(last["pe"]) < 100.0
    staleness = (pd.Timestamp.today() - pd.Timestamp(last["obs_date"])).days
    assert staleness < 65, f"trailing P/E series is {staleness} days stale"
