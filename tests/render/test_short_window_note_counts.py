"""The Performance page's risk note prints a short window's own count (#512).

With the 1 Month or the 3 Months window chosen, the note under the risk table says how many
trading days the window holds, and that its ratios are directional. The count was once written
`n_days or 21` and `n_days or 63`: a window below the floor has no figures and so no n_days,
and the sentence printed 21 or 63 trading days for a window the page had not measured at that
length. It comes from performance.trading_days_in_window, the count the floor is held to,
whether or not the window has figures.

Rendered on copies of the frozen book, offline:
  * as the book stands, today pinned to its next day: both windows have figures;
  * with every close carried forward flat through August 14, 2026 and today pinned
    there: the 30 days to that date hold three sessions with a return (July 16, 17 and
    20), so the 1 Month window is below the floor. It printed 21. It prints 3.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src.demo_refresh import is_session
from src.performance import MIN_TRADING_DAYS
from tests.conftest import FROZEN_TODAY, pin_today, point_at_frozen_book, unpin_leftovers
from tests.test_cape_read_dates import _extend_prices_through

LAST_REAL_CLOSE = date(2026, 7, 20)          # the frozen book's frontier
FLAT_THROUGH = date(2026, 8, 14)
NOTE = re.compile(r"The window holds (\d+) trading days: read Sharpe and Sortino as directional")
SHORT = re.compile(r"it needs at least (\d+) trading days; it has (\d+)\.")
WINDOWS = {"1 Month": 30, "3 Months": 90}


def _sessions_with_a_return(anchor: date, days: int) -> int:
    """The sessions in the ``days`` days to ``anchor`` on which the book's closes moved:
    those after the window's first day and on or before the last real close."""
    first = anchor - timedelta(days=days)
    return sum(is_session(first + timedelta(days=k))
               for k in range(1, days + 1) if first + timedelta(days=k) <= LAST_REAL_CLOSE)


def _render(tmp_path_factory, name: str, today: date, flat_through: "date | None"):
    import streamlit as st
    with pytest.MonkeyPatch.context() as mp:
        book = point_at_frozen_book(mp, tmp_path_factory.mktemp(name))
        if flat_through is not None:
            _extend_prices_through(book, flat_through.isoformat())
        pin_today(mp, today)
        st.cache_data.clear()
        at = AppTest.from_file("pages/2_Performance.py", default_timeout=300).run()
        said = {}
        for window in (None, *WINDOWS):
            if window:
                at.selectbox(key="risk_metrics_window").set_value(window).run()
            assert not at.exception, at.exception
            captions = [str(c.value) for c in at.caption]
            said[window] = {kind: [m.groups() for c in captions for m in [found.search(c)] if m]
                            for kind, found in (("note", NOTE), ("short", SHORT))}
        st.cache_data.clear()
    unpin_leftovers()
    return said


@pytest.fixture(scope="module")
def as_it_stands(tmp_path_factory):
    return _render(tmp_path_factory, "note-plain", FROZEN_TODAY, None)


@pytest.fixture(scope="module")
def flat_into_august(tmp_path_factory):
    return _render(tmp_path_factory, "note-flat", FLAT_THROUGH, FLAT_THROUGH)


def test_with_figures_in_both_windows_each_prints_its_own_count(as_it_stands):
    expected = {w: _sessions_with_a_return(LAST_REAL_CLOSE, days) for w, days in WINDOWS.items()}
    assert min(expected.values()) >= MIN_TRADING_DAYS, "premise: both windows have figures"
    for window, n in expected.items():
        assert as_it_stands[window] == {"note": [(str(n),)], "short": []}, window
    assert as_it_stands[None]["note"] == [], "the whole history is no short window"


def test_a_window_below_the_floor_prints_its_own_count_not_twenty_one(flat_into_august):
    n = _sessions_with_a_return(FLAT_THROUGH, 30)
    assert n == 3, "July 16, 17 and 20: the only days in the window on which a close moved"
    assert n < MIN_TRADING_DAYS, "premise: the 1 Month window is below the floor"
    assert flat_into_august["1 Month"] == {"note": [], "short": [(str(MIN_TRADING_DAYS), "3")]}
    longer = _sessions_with_a_return(FLAT_THROUGH, 90)
    assert longer >= MIN_TRADING_DAYS
    assert flat_into_august["3 Months"] == {"note": [(str(longer),)], "short": []}
