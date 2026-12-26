"""Robert Shiller's CAPE, from the data file he publishes.

Source: https://shillerdata.com/, where the data he kept at Yale moved. The page links
ie_data.xls, which he updates about once a month: a row a month since January 1871 with
the S&P 500's price (the month's average close), its trailing four quarters' earnings and
the CPI, and CAPE from January 1881, the first month with ten years of earnings behind it.
src/trailing_pe.py takes the trailing P/E from the same file.

There is no fallback. multpl.com's monthly table of the same series was the source until
December 2026, when it had stopped answering, and Yale's copy of the file, which ends in
September 2023, was its fallback. A copy that can only take the committed file backwards
is no fallback: a fetch that fails leaves the file as it is.

data/shiller_cape.csv is a COMMITTED INPUT: get_cape_series() reads it and
never fetches or writes; tools/refresh_market_data.py is the only writer
(fetch_cape_dataframe() below is its fetch half). Staleness is surfaced via
cape_frontier() + asof.staleness_note, never silently repaired at read time.

EVERY READING IS DATED (#478 I06). A row holds the month it describes, the value, a date
(read_on) and the source it came from. For Shiller's file that date is the file's own, the
day he published it, whenever it was fetched: until a month ends he prices it at one close
("Dec price is Dec 3rd close", in the file of December 4, 2026), and that file still holds
December's reading so far when it is fetched in January. A reading from multpl.com holds
the day it was read there; the quarters locked before the change hold those. A quarter
lock takes its last month only from a reading dated after that month's last NYSE session
(read_after_month_end, used by cache._capture_inputs), and every printed CAPE figure
states its date (read_clause).
"""
import functools
import html
import io
import re
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple, Optional
from zoneinfo import ZoneInfo

import pandas as pd
import requests

_ROOT      = Path(__file__).resolve().parent.parent
_CACHE_CSV = _ROOT / "data" / "shiller_cape.csv"

SITE = "shillerdata.com"
_PAGE_URL = f"https://{SITE}/"
# The file's address on that page. Its path and its version change with an upload, so the
# address is read off the page each time.
_FILE_LINK = re.compile(r"""(?:https?:)?//[^\s"'<>\\]+/ie_data\.xls(?:\?[^\s"'<>\\]*)?""")
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; investment-tracker/1.0)"}

# Which source a reading came from, as the file's ``source`` column stores it. multpl.com
# is the source of the readings the quarters locked before December 2026 hold.
SHILLER, MULTPL = "shiller", "multpl"
# How a printed figure names its source.
SOURCE_NAMES = {
    SHILLER: "Robert Shiller's data file",
    MULTPL: "multpl.com",
}
# The credit wherever CAPE's source is named, on the pages and in the PDF.
CREDIT = f"{SOURCE_NAMES[SHILLER]} ({SITE})"
# The file's columns, in order.
COLUMNS = ["date", "cape", "read_on", "source"]


class CapeReading(NamedTuple):
    """One CAPE reading: the month it describes, its value, its date and the source it
    came from. ``read_on`` is the date of Shiller's file, or the day a reading was taken
    from multpl.com. ``read_on`` and ``source`` are None where neither was recorded: a
    quarter lock taken before readings were dated holds the series alone."""

    month: date
    value: float
    read_on: "date | None"
    source: "str | None"


class DataFile(NamedTuple):
    """Shiller's ie_data.xls as fetched: its bytes, and the day he published it."""

    content: bytes
    published: date


# ── date parsing (Shiller fractional-year format) ─────────────────────────────

def _parse_shiller_date(val) -> Optional[pd.Timestamp]:
    """Convert Shiller fractional-year date (e.g. 1881.01) to Timestamp. October reads
    1881.1, a tenth of a year in the file and month ten here."""
    try:
        val_f = round(float(val), 2)
        year  = int(val_f)
        frac  = round(val_f - year, 2)   # 0.01 … 0.12
        month = max(1, min(12, round(frac * 100)))
        return pd.Timestamp(year=year, month=month, day=1)
    except Exception:
        return None


# ── the data file ─────────────────────────────────────────────────────────────

def _file_url(page: str) -> str:
    """The address of ie_data.xls on shillerdata.com's page."""
    m = _FILE_LINK.search(html.unescape(page))
    if m is None:
        raise RuntimeError(f"{SITE} does not link ie_data.xls.")
    url = m.group()
    return f"https:{url}" if url.startswith("//") else url


def _published_on(last_modified: "str | None") -> date:
    """The day the file was published, in Eastern time: its Last-Modified header."""
    if not last_modified:
        raise RuntimeError("ie_data.xls came with no Last-Modified date, so its readings "
                           "cannot be dated.")
    stamp = parsedate_to_datetime(last_modified)
    return stamp.astimezone(ZoneInfo("America/New_York")).date()


@functools.lru_cache(maxsize=1)
def fetch_data_file() -> DataFile:
    """Fetch ie_data.xls. TOOL-ONLY. Fetched once a run, so CAPE and the trailing P/E
    refreshed together come from one file."""
    page = requests.get(_PAGE_URL, timeout=20, headers=_HEADERS)
    page.raise_for_status()
    resp = requests.get(_file_url(page.text), timeout=60, headers=_HEADERS)
    resp.raise_for_status()
    return DataFile(resp.content, _published_on(resp.headers.get("Last-Modified")))


def parse_data_file(content: bytes) -> pd.DataFrame:
    """ie_data.xls's monthly rows, oldest first: date (the month's first day), price,
    earnings and cape, NaN where the file gives none. The file's notes, and its earnings
    for months after the last reported quarter, are such cells.

    Raises when the sheet is not laid out as it was, or when its months are not one after
    another: a misread date would shift the whole series and still look like one."""
    raw = pd.read_excel(io.BytesIO(content), sheet_name="Data", header=None, engine="calamine")
    first = raw.iloc[:, 0].astype(str).str.strip()
    head = next((i for i, v in enumerate(first) if v == "Date"), None)
    if head is None:
        raise RuntimeError("ie_data.xls's Data sheet has no Date column.")
    names = [str(v).strip() for v in raw.iloc[head]]
    wanted = {"Date": "date", "P": "price", "E": "earnings", "CAPE": "cape"}
    missing = [n for n in wanted if n not in names]
    if missing:
        raise RuntimeError(f"ie_data.xls's Data sheet has no column {', '.join(missing)}.")
    body = raw.iloc[head + 1:]
    out = pd.DataFrame({key: body.iloc[:, names.index(n)] for n, key in wanted.items()})
    out["date"] = [_parse_shiller_date(v) for v in out["date"]]
    out = out.dropna(subset=["date"]).reset_index(drop=True)
    out["date"] = pd.to_datetime(out["date"])
    for col in ("price", "earnings", "cape"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    months = pd.date_range(out["date"].iloc[0], periods=len(out), freq="MS") if len(out) else []
    if len(out) == 0 or list(out["date"]) != list(months):
        raise RuntimeError("ie_data.xls's months do not follow one another.")
    return out


# ── public API ────────────────────────────────────────────────────────────────

def fetch_cape_dataframe() -> pd.DataFrame:
    """Shiller's CAPE series from his file, January 1881 on. TOOL-ONLY — never writes.

    Columns date, cape (two decimals, as the committed file stores it), read_on (the day
    the file was published) and source. Raises on failure; tools/refresh_market_data.py
    owns the write and reports fetch and write outcomes separately, so a blocked write can
    never masquerade as a network failure (the old combined path did exactly that).
    """
    file = fetch_data_file()
    df = parse_data_file(file.content).dropna(subset=["cape"]).reset_index(drop=True)
    if df.empty:
        raise RuntimeError("ie_data.xls holds no CAPE reading.")
    return pd.DataFrame({"date": df["date"], "cape": df["cape"].round(2),
                         "read_on": file.published, "source": SHILLER})


def read_after_month_end(month, read_on: "date | None") -> bool:
    """Whether a reading is dated after the last NYSE session of the month it
    describes. Until then the figure for the month is its reading so far: Shiller prices
    the month at one close, and multpl's moved with every close. A reading with no date
    cannot be shown to be one."""
    if read_on is None:
        return False
    from src.cache import last_session_on_or_before
    month_end = (pd.Timestamp(month) + pd.offsets.MonthEnd(0)).date()
    return read_on > last_session_on_or_before(month_end)


def stamp_readings(fetched: pd.DataFrame, stored: "pd.DataFrame | None",
                   read_on: date) -> pd.DataFrame:
    """The frame the refresh writes: every fetched reading with its date, ``read_on``.

    A reading takes ``read_on``, unless the file already holds the same value from the
    same source, dated after its month's last NYSE session: that row is kept as it is.
    So a refresh's diff shows the months that are new, revised, or read again now that
    they have ended, and nothing else. Months the source no longer returns are dropped,
    as they were before readings were dated."""
    kept: dict = {}
    if stored is not None and len(stored):
        for month, row in stored.iterrows():
            if read_after_month_end(month, row["read_on"]):
                kept[pd.Timestamp(month)] = row
    rows = []
    for _, row in fetched.sort_values("date").iterrows():
        month = pd.Timestamp(row["date"])
        old = kept.get(month)
        same = (old is not None and float(old["cape"]) == float(row["cape"])
                and old["source"] == row["source"])
        rows.append({"date": month.date().isoformat(), "cape": float(row["cape"]),
                     "read_on": (old["read_on"] if same else read_on).isoformat(),
                     "source": row["source"]})
    return pd.DataFrame(rows, columns=COLUMNS)


def _committed_readings() -> pd.DataFrame:
    """The committed file as a frame indexed by month: cape, read_on (a date, or None
    where the file records none) and source."""
    if not _CACHE_CSV.exists():
        raise FileNotFoundError(
            f"Committed CAPE data missing: {_CACHE_CSV}. Restore it from git, "
            "or regenerate it with tools/refresh_market_data.py."
        )
    df = pd.read_csv(_CACHE_CSV, parse_dates=["date"], dtype={"read_on": str, "source": str})
    df = df.dropna(subset=["cape"]).sort_values("date")
    out = pd.DataFrame({"cape": df["cape"].values}, index=pd.DatetimeIndex(df["date"]))
    for col in ("read_on", "source"):
        cells = df[col].tolist() if col in df.columns else [None] * len(df)
        cells = [c if isinstance(c, str) and c else None for c in cells]
        if col == "read_on":
            cells = [date.fromisoformat(c) if c else None for c in cells]
        out[col] = pd.Series(cells, index=out.index, dtype=object)
    return out


def get_cape_readings() -> pd.DataFrame:
    """Every CAPE reading, indexed by the month it describes: cape, read_on, source.

    Inside a quarter lock, the readings the lock holds. A lock taken before readings
    were dated holds the series alone, so its read_on and source are None: no date is
    borrowed from today's file for a reading the lock recorded none for."""
    from src.input_lock import CAPE, locked
    held = locked(CAPE)
    if held is None:
        return _committed_readings()
    if isinstance(held, pd.DataFrame):
        return held.copy()
    out = pd.DataFrame({"cape": held.values}, index=held.index)
    for col in ("read_on", "source"):
        out[col] = pd.Series([None] * len(out), index=out.index, dtype=object)
    return out


def latest_reading() -> CapeReading:
    """The most recent reading, the one current_cape() returns, with the month it
    describes, its date and its source."""
    df = get_cape_readings().dropna(subset=["cape"])
    row = df.iloc[-1]
    return CapeReading(month=df.index[-1].date(), value=float(row["cape"]),
                       read_on=row["read_on"], source=row["source"])


def _long_date(d: date) -> str:
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def read_clause(reading: CapeReading) -> str:
    """Where a printed CAPE figure came from, and its date: "from Robert Shiller's data
    file of December 4, 2026", or "read October 4, 2026 from multpl.com". A reading with
    no recorded date says that, and claims none."""
    if reading.read_on is None:
        return "its read date and source were not recorded"
    if reading.source == SHILLER:
        return f"from {SOURCE_NAMES[SHILLER]} of {_long_date(reading.read_on)}"
    return (f"read {_long_date(reading.read_on)} from "
            f"{SOURCE_NAMES.get(reading.source, 'a source that was not recorded')}")


def reading_label(reading: CapeReading, note: str = "") -> str:
    """A printed figure's month and date: "December 2026, from Robert Shiller's data file
    of December 4, 2026", or "June 2026; its read date and source were not recorded".
    ``note`` sits between the two ("the quarter's last monthly reading")."""
    month = f"{reading.month.strftime('%B')} {reading.month.year}"
    head = f"{month}, {note}" if note else month
    return f"{head}{';' if reading.read_on is None else ','} {read_clause(reading)}"


def read_short(reading: CapeReading) -> str:
    """read_clause for a label or a chart annotation: "as of Dec 4, 2026" for Shiller's
    file of that day, "read Oct 4, 2026" for a reading taken from multpl.com then."""
    if reading.read_on is None:
        return "read date not recorded"
    d = reading.read_on
    return (f"{'as of' if reading.source == SHILLER else 'read'} "
            f"{d.strftime('%b')} {d.day}, {d.year}")


def get_cape_series() -> pd.Series:
    """
    Date-indexed Series of CAPE values from the committed file's first month through its
    frontier. The file begins in January 1881, as Shiller's CAPE does; multpl.com's table
    ran from February 1871, on fewer than ten years of earnings before 1881.

    Reads the COMMITTED CSV only — never fetches, never writes. The tracked
    file is an input, refreshed exclusively by tools/refresh_market_data.py;
    the old mtime-triggered auto-refresh rewrote a tracked file from ordinary
    renders, and its Force-refresh companion (clear_shiller_cache, removed)
    deleted it outright. Staleness is surfaced via cape_frontier() +
    asof.staleness_note on every consumer, not silently repaired here.
    """
    # A quarter lock serves the CAPE series it locked, through the quarter's last
    # month (#382): a locked report cites the quarter-end reading, not today's.
    from src.input_lock import CAPE, locked
    held = locked(CAPE)
    if isinstance(held, pd.DataFrame):
        # A lock that holds dated readings (#478 I06): the same series, from its frame.
        return pd.Series(held["cape"].values, index=held.index, name="CAPE", dtype=float)
    if held is not None:
        return held.copy()
    df = _committed_readings()
    return pd.Series(df["cape"].values, index=df.index, name="CAPE")


def cape_frontier() -> "date | None":
    """Last committed CAPE month (data frontier, never mtime). None if unreadable."""
    try:
        s = get_cape_series()
        return s.index[-1].date() if len(s) else None
    except Exception:
        return None


def current_cape() -> float:
    """Return the most recent CAPE value."""
    return float(get_cape_series().dropna().iloc[-1])


def earlier_years_at_or_above(series: pd.Series, level: float) -> list[int]:
    """Calendar years, before the current run, in which CAPE read at or above ``level``.

    The current run is the unbroken stretch of months at or above ``level`` that
    ends at the latest reading. It is left out so a sentence can say whether the
    market has been this high BEFORE. Empty when it has not.

    Derived rather than typed: the SAA thesis said "comparable only to the 1929 and
    1999 peaks" beside a reading of 41, when the 1929 peak was 32.6 and the only
    earlier months above 40 were January 1999 to September 2000.
    """
    s = series.dropna()
    below = s[s < level]
    if below.empty:
        return []
    earlier = s[s.index <= below.index[-1]]
    return sorted({int(y) for y in earlier[earlier >= level].index.year})
