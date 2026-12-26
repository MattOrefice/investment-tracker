"""Tests for src/shiller.py: Shiller's data file, from the page's link to the series.

tests/fixtures/ie_data_1880_1881.xls and ie_data_2025_2026.xls are two slices of the
ie_data.xls he published on December 4, 2026, cell for cell under its own header: the
first months that have a CAPE, and the file's last fifteen months with its notes row. They
lock the parser to the layout, so a file laid out another way fails here or in the live
test below, and never as a wrong number on the page.
"""
import io
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src import shiller
from src.shiller import _parse_shiller_date, current_cape, get_cape_series, parse_data_file

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIRST = (FIXTURES / "ie_data_1880_1881.xls").read_bytes()
LAST = (FIXTURES / "ie_data_2025_2026.xls").read_bytes()
PUBLISHED = date(2026, 12, 4)


# ── Fractional-year date parser ───────────────────────────────────────────────

def test_parse_shiller_date_january():
    ts = _parse_shiller_date(1881.01)
    assert ts == pd.Timestamp("1881-01-01")


def test_parse_shiller_date_december():
    ts = _parse_shiller_date(2023.12)
    assert ts == pd.Timestamp("2023-12-01")


def test_parse_shiller_date_midyear():
    ts = _parse_shiller_date(2000.06)
    assert ts == pd.Timestamp("2000-06-01")


def test_parse_shiller_date_october_is_a_tenth():
    """October is written 2026.1, the number January would be with one digit dropped."""
    assert _parse_shiller_date(2026.1) == pd.Timestamp("2026-10-01")
    assert _parse_shiller_date(2026.01) == pd.Timestamp("2026-01-01")


def test_parse_shiller_date_invalid():
    assert _parse_shiller_date("not-a-date") is None
    assert _parse_shiller_date(None) is None
    assert _parse_shiller_date(float("nan")) is None


# ── the file's rows ───────────────────────────────────────────────────────────

def test_the_last_months_read_as_the_file_has_them():
    df = parse_data_file(LAST)
    assert list(df.columns) == ["date", "price", "earnings", "cape"]
    assert [d.date().isoformat() for d in df["date"].iloc[[0, 12, -1]]] == [
        "2025-10-01", "2026-10-01", "2026-12-01"]
    assert len(df) == 15, "the notes row under the months is not a month"
    last = df.iloc[-1]
    assert (last["price"], round(last["cape"], 4)) == (7405.98, 38.3314)
    assert df["earnings"].notna().tolist() == [True] * 12 + [False] * 3, (
        "the file has no earnings after September 2026")
    assert df["earnings"].iloc[11] == pytest.approx(295.5184)


def test_the_cape_column_is_the_plain_one():
    """The sheet has a total-return CAPE two columns along, 40.8 for December 2026."""
    assert parse_data_file(LAST)["cape"].iloc[-1] < 39


def test_a_month_before_ten_years_of_earnings_has_no_cape():
    df = parse_data_file(FIRST).set_index("date")["cape"]
    assert df.loc[:"1880-12-01"].isna().all() and len(df.loc[:"1880-12-01"]) == 4
    assert df.loc["1881-01-01"] == pytest.approx(18.474, abs=0.001)


def _sheet(monkeypatch, change):
    """The last slice, its sheet changed by ``change`` before the parser reads it."""
    raw = pd.read_excel(io.BytesIO(LAST), sheet_name="Data", header=None, engine="calamine")
    monkeypatch.setattr(shiller.pd, "read_excel", lambda *a, **k: change(raw.copy()))


def test_a_renamed_column_is_refused_by_name(monkeypatch):
    _sheet(monkeypatch, lambda raw: raw.replace({"CAPE": "PE10"}))
    with pytest.raises(RuntimeError, match="has no column CAPE"):
        parse_data_file(LAST)


def test_a_sheet_with_no_date_column_is_refused(monkeypatch):
    _sheet(monkeypatch, lambda raw: raw.replace({"Date": "Month"}))
    with pytest.raises(RuntimeError, match="no Date column"):
        parse_data_file(LAST)


@pytest.mark.parametrize("change", [
    lambda raw: raw.drop(index=12),                                   # a month missing
    lambda raw: raw.replace({2026.1: 2026.01}),                       # October as January
    lambda raw: raw.iloc[:8],                                         # no month at all
], ids=["gap", "misread October", "empty"])
def test_months_that_do_not_follow_one_another_are_refused(monkeypatch, change):
    _sheet(monkeypatch, change)
    with pytest.raises(RuntimeError, match="do not follow one another"):
        parse_data_file(LAST)


# ── finding and dating the file ───────────────────────────────────────────────

LINK = ("//img1.wsimg.com/blobby/go/e5e77e0b/downloads/0d0587e6-7cac/ie_data.xls"
        "?ver=1796408277969")


def test_the_files_address_is_read_off_the_page():
    page = (f'<li>File is ie_data.xls below:</li><a href="//img1.wsimg.com/x/Fig3-1%20(1).xls'
            f'?ver=1">DOWNLOAD</a><a target="_blank" href="{LINK}">DOWNLOAD</a>')
    assert shiller._file_url(page) == f"https:{LINK}"
    assert shiller._file_url(f"<a href='https:{LINK}&amp;x=1'>") == f"https:{LINK}&x=1"


def test_a_page_without_the_link_is_refused():
    with pytest.raises(RuntimeError, match="does not link ie_data.xls"):
        shiller._file_url("<li>File is ie_data.xls below:</li>")


def test_the_file_is_dated_by_the_day_it_was_published_in_eastern_time():
    assert shiller._published_on("Fri, 04 Dec 2026 18:17:47 GMT") == PUBLISHED
    assert shiller._published_on("Sat, 05 Dec 2026 03:30:00 GMT") == PUBLISHED, (
        "10:30 pm on the 4th, Eastern time")
    with pytest.raises(RuntimeError, match="no Last-Modified date"):
        shiller._published_on(None)


class _Resp:
    def __init__(self, text="", content=b"", headers=None):
        self.text, self.content, self.headers = text, content, headers or {}

    def raise_for_status(self):
        pass


@pytest.fixture
def served(monkeypatch):
    """shillerdata.com's page and the last slice behind its link. Yields the addresses
    asked for, in order."""
    asked: list = []

    def get(url, **_k):
        asked.append(url)
        if url == "https://shillerdata.com/":
            return _Resp(text=f'<a href="{LINK}">DOWNLOAD</a>')
        assert url == f"https:{LINK}", url
        return _Resp(content=LAST, headers={"Last-Modified": "Fri, 04 Dec 2026 18:17:47 GMT"})

    monkeypatch.setattr(shiller.requests, "get", get)
    shiller.fetch_data_file.cache_clear()
    yield asked
    shiller.fetch_data_file.cache_clear()


def test_the_fetch_gives_each_month_its_cape_the_files_date_and_the_source(served):
    df = shiller.fetch_cape_dataframe()
    assert list(df.columns) == ["date", "cape", "read_on", "source"]
    assert df["cape"].iloc[-3:].tolist() == [40.27, 38.37, 38.33], "two decimals, as stored"
    assert set(df["read_on"]) == {PUBLISHED} and set(df["source"]) == {"shiller"}


def test_cape_and_trailing_pe_refreshed_together_read_one_file(served):
    from src import trailing_pe
    shiller.fetch_cape_dataframe()
    trailing_pe.fetch_trailing_pe_dataframe()
    assert served == ["https://shillerdata.com/", f"https:{LINK}"], "the file is fetched once"


def test_a_site_that_does_not_answer_raises_and_nothing_stands_in_for_it(monkeypatch):
    """multpl.com's table had Yale's old copy behind it, which ends in September 2023."""
    asked = []

    def down(url, **_k):
        asked.append(url)
        raise OSError("unreachable")

    monkeypatch.setattr(shiller.requests, "get", down)
    shiller.fetch_data_file.cache_clear()
    with pytest.raises(OSError):
        shiller.fetch_cape_dataframe()
    assert asked == ["https://shillerdata.com/"]


# ── the committed series ──────────────────────────────────────────────────────

def test_current_cape_is_positive():
    """Smoke test: current CAPE must be positive (data must have loaded)."""
    assert current_cape() > 0


def test_the_committed_series_runs_from_january_1881_without_a_gap():
    s = get_cape_series()
    assert s.index[0] == pd.Timestamp("1881-01-01")
    assert list(s.index) == list(pd.date_range("1881-01-01", periods=len(s), freq="MS"))
    assert s.index[-1] >= pd.Timestamp("2026-12-01"), "the file never goes back"


def test_the_committed_series_is_the_one_he_publishes():
    """Months a reader can check against his file: its first, the 1999 peak, and a trough."""
    s = get_cape_series()
    assert s.loc["1881-01-01"] == 18.47
    assert s.loc[:"2020-01-01"].idxmax() == pd.Timestamp("1999-12-01")
    assert s.loc["1999-12-01"] == 44.2
    assert s.idxmin() == pd.Timestamp("1920-12-01") and s.min() == 4.78


# ── live fetch (excluded from the default suite via pytest.ini) ───────────────

@pytest.mark.live_data
def test_live_shiller_file_is_current():
    shiller.fetch_data_file.cache_clear()
    file = shiller.fetch_data_file()
    df = shiller.fetch_cape_dataframe()
    assert len(df) > 1700 and 5.0 < float(df["cape"].iloc[-1]) < 100.0
    age = (pd.Timestamp.today().date() - file.published).days
    assert age < 65, f"Shiller's file is {age} days old"
