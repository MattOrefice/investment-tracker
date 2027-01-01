"""The year-to-date figure is labeled with the year it measures, on both pages.

The year's return runs from January 1 of the year of the portfolio's last close
(returns.period_return). On a day in a new year with no close stored yet, that is the old
year, and the figure is the old year's return. Performance took the label's year from the
calendar: on January 1, 2027, with prices through December 31, it printed "2027 to date"
over 2026's return, while the landing page, which reads the year off the last close, printed
"2026 to date".

Rendered on copies of the frozen book, with every ticker's closes staged through the session
named and today pinned:
  * Friday, January 1, 2027, closes through Thursday, December 31, 2026: both pages name
    2026;
  * Monday, January 4, 2027, the year's first session, with its close: both name 2027.
"""
from __future__ import annotations

from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from src.prose_helpers import signed
from tests.conftest import pin_today, point_at_frozen_book, unpin_leftovers
from tests.page_layout import figures as key_figures
from tests.render.test_ytd_risk_in_january import _stage_sessions

NEW_YEARS_DAY = date(2027, 1, 1)
FIRST_SESSION = date(2027, 1, 4)
# day rendered -> (the last session with a close, the year both pages must name)
DAYS = {NEW_YEARS_DAY: (date(2026, 12, 31), "2026"),
        FIRST_SESSION: (FIRST_SESSION, "2027")}
PAGES = {"Performance": "pages/2_Performance.py", "Home": "app.py"}
CASES = [pytest.param(day, page, id=f"{day.isoformat()}-{page}")
         for day in DAYS for page in PAGES]


@pytest.fixture(scope="module")
def new_year(tmp_path_factory):
    """{day: (the headline figures as of that day, {page: (its exceptions, its key
    figures)})} for the two days."""
    import streamlit as st
    from src import headline
    rendered = {}
    for day, (last_close, _year) in DAYS.items():
        with pytest.MonkeyPatch.context() as mp:
            book = point_at_frozen_book(mp, tmp_path_factory.mktemp(f"year-{day.isoformat()}"))
            _stage_sessions(book, last_close)
            pin_today(mp, day)
            st.cache_data.clear()
            h = headline.since_inception(day.isoformat())
            pages = {}
            for name, script in PAGES.items():
                at = AppTest.from_file(script, default_timeout=300).run()
                pages[name] = (list(at.exception), key_figures(at))
            rendered[day] = (h, pages)
            st.cache_data.clear()
        unpin_leftovers()
    return rendered


def _to_date(shown: "dict[str, str]") -> "dict[str, str]":
    return {label: value for label, value in shown.items() if label.endswith(" to date")}


@pytest.mark.parametrize("day", list(DAYS), ids=[day.isoformat() for day in DAYS])
def test_the_premise_the_last_close_is_the_one_staged(new_year, day):
    """On New Year's Day the calendar's year and the last close's differ, which is the case
    the label got wrong. On the first session they are the same year again."""
    h, _pages = new_year[day]
    last_close, year = DAYS[day]
    assert h is not None, "the staged book has a headline"
    assert h.through == last_close.isoformat()
    assert h.through[:4] == year
    assert (str(day.year) != year) == (day == NEW_YEARS_DAY)


@pytest.mark.parametrize("day, page", CASES)
def test_the_label_names_the_year_of_the_last_close(new_year, day, page):
    _h, pages = new_year[day]
    exceptions, shown = pages[page]
    assert not exceptions, exceptions
    assert list(_to_date(shown)) == [f"{DAYS[day][1]} to date"], shown


@pytest.mark.parametrize("day, page", CASES)
def test_the_figure_under_it_is_that_years_return(new_year, day, page):
    """The return the headline computes from January 1 of the last close's year: the label
    and the figure describe the same year."""
    h, pages = new_year[day]
    _exceptions, shown = pages[page]
    ours = {"Performance": f"{h.ytd * 100:.2f}%", "Home": f"{signed(h.ytd * 100, 1)}%"}[page]
    assert _to_date(shown) == {f"{DAYS[day][1]} to date": ours}
