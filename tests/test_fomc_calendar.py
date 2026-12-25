"""The FOMC meeting dates, and what the Macro page says of them (src/fomc.py).

The page typed the December 2026 meeting a week late, under a heading that named the year
the table would run out in.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

from src import fomc

ROOT = Path(__file__).resolve().parent.parent
D = dt.date


def test_each_meeting_is_a_tuesday_and_wednesday_in_date_order() -> None:
    for m in fomc.MEETINGS:
        assert (m.start.weekday(), m.end.weekday()) == (1, 2), m
        assert m.end - m.start == dt.timedelta(days=1) and m.start.month == m.end.month, m
        assert not (m.projections and m.strategy), m
    ends = [m.end for m in fomc.MEETINGS]
    assert ends == sorted(set(ends))


@pytest.mark.parametrize("year, projections", [
    (2026, [D(2026, 3, 18), D(2026, 6, 17), D(2026, 9, 16), D(2026, 12, 9)]),
    (2027, [D(2027, 3, 17), D(2027, 6, 9), D(2027, 9, 15), D(2027, 11, 17)]),
])
def test_a_year_has_eight_meetings_and_four_sets_of_projections(year, projections) -> None:
    held = [m for m in fomc.MEETINGS if m.end.year == year]
    assert len(held) == 8
    assert [m.end for m in held if m.projections] == projections


def test_the_december_2026_meeting_is_the_eighth_and_ninth() -> None:
    december = [m for m in fomc.MEETINGS if (m.end.year, m.end.month) == (2026, 12)]
    assert [fomc.date_range(m) for m in december] == ["December 8–9, 2026"]


def test_a_meeting_under_way_is_still_ahead_and_a_finished_one_is_not() -> None:
    assert fomc.upcoming(D(2027, 1, 26))[0].start == D(2027, 1, 26)
    assert fomc.upcoming(D(2027, 1, 27))[0].start == D(2027, 1, 26)
    assert fomc.upcoming(D(2027, 1, 28))[0].start == D(2027, 3, 16)


@pytest.mark.parametrize("today, line", [
    (D(2026, 12, 24), "Next rate decision: **January 27, 2027**, in 34 days."),
    (D(2027, 1, 26), "Next rate decision: **January 27, 2027**, tomorrow."),
    (D(2027, 1, 27), "Next rate decision: **January 27, 2027**, today."),
    # October 2027 is the strategy meeting: the next decision is November's.
    (D(2027, 10, 1), "Next rate decision: **November 17, 2027**, in 47 days."),
])
def test_the_next_decision_skips_the_strategy_meeting(today, line) -> None:
    assert fomc.next_meeting_line(today) == line


def test_once_every_date_has_passed_the_page_says_so() -> None:
    late = fomc.MEETINGS[-1].end + dt.timedelta(days=1)
    assert fomc.upcoming(late) == []
    line = fomc.next_meeting_line(late)
    assert line.startswith("Every meeting date held here has passed (read ")
    assert fomc.CALENDAR_URL in line


def test_the_calendar_reaches_past_the_day_it_was_read() -> None:
    """Six meetings ahead of READ_ON, so the page has at least half a year to show."""
    assert len(fomc.upcoming(fomc.READ_ON)) >= 6


from tests.render.test_macro_accuracy import macro_page  # noqa: E402,F401  (fixture)


def test_the_macro_page_shows_the_meetings_still_ahead(macro_page) -> None:  # noqa: F811
    at, texts = macro_page
    from src.asof import today_et

    assert any(t == "#### FOMC Meeting Calendar" for t in texts)
    ahead = fomc.upcoming(today_et())
    assert fomc.next_meeting_line(today_et()) in texts
    if ahead:
        shown = next(d.value for d in at.dataframe if "Ends with" in d.value.columns)
        assert list(shown["Meeting"]) == [fomc.date_range(m) for m in ahead]
        assert isinstance(shown, pd.DataFrame)
