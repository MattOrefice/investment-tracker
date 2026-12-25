"""FOMC meeting dates, as the Federal Reserve Board publishes them.

The Macro page typed a table headed "2026 FOMC Meeting Calendar". It put the December
2026 meeting on December 15–16, a week after it was held (December 8–9), and with 2026
over it would have listed eight meetings that had all passed. The dates now sit here,
each year with the document it was read from, and the page shows the ones still ahead.

To extend it: read the Board's calendar page (CALENDAR_URL), add the year's rows, and
move READ_ON and SOURCE. tests/test_fomc_calendar.py holds the shape every row must have.
"""
from __future__ import annotations

from datetime import date
from typing import NamedTuple

from src.asof import format_long_date

CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
READ_ON = date(2026, 12, 24)
SOURCE = ("the Federal Reserve Board's FOMC meeting calendars (last updated December 9, 2026) "
          "and its revised schedule for 2027 (November 12, 2026)")


class Meeting(NamedTuple):
    start: date
    end: date
    projections: bool = False    # a Summary of Economic Projections comes with it
    strategy: bool = False       # a policy-strategy meeting: no rate decision is announced


MEETINGS: tuple[Meeting, ...] = (
    Meeting(date(2026, 1, 27), date(2026, 1, 28)),
    Meeting(date(2026, 3, 17), date(2026, 3, 18), projections=True),
    Meeting(date(2026, 4, 28), date(2026, 4, 29)),
    Meeting(date(2026, 6, 16), date(2026, 6, 17), projections=True),
    Meeting(date(2026, 7, 28), date(2026, 7, 29)),
    Meeting(date(2026, 9, 15), date(2026, 9, 16), projections=True),
    Meeting(date(2026, 10, 27), date(2026, 10, 28)),
    Meeting(date(2026, 12, 8), date(2026, 12, 9), projections=True),
    Meeting(date(2027, 1, 26), date(2027, 1, 27)),
    Meeting(date(2027, 3, 16), date(2027, 3, 17), projections=True),
    Meeting(date(2027, 4, 27), date(2027, 4, 28)),
    Meeting(date(2027, 6, 8), date(2027, 6, 9), projections=True),
    Meeting(date(2027, 7, 27), date(2027, 7, 28)),
    Meeting(date(2027, 9, 14), date(2027, 9, 15), projections=True),
    Meeting(date(2027, 10, 26), date(2027, 10, 27), strategy=True),
    Meeting(date(2027, 11, 16), date(2027, 11, 17), projections=True),
    Meeting(date(2028, 1, 25), date(2028, 1, 26)),
)


def upcoming(today: date) -> list[Meeting]:
    """The meetings that have not ended by ``today``, soonest first; one under way counts."""
    return [m for m in MEETINGS if m.end >= today]


def date_range(m: Meeting) -> str:
    """'January 26–27, 2027'. Every meeting held here falls inside one month."""
    return f"{m.start:%B} {m.start.day}–{m.end.day}, {m.end.year}"


def agenda(m: Meeting) -> str:
    """What the meeting ends with."""
    if m.strategy:
        return "Policy strategy; no rate decision"
    return "Rate decision and economic projections" if m.projections else "Rate decision"


def next_meeting_line(today: date) -> str:
    """When the next rate decision is due, or that every date held here has passed."""
    decisions = [m for m in upcoming(today) if not m.strategy]
    if not decisions:
        return (f"Every meeting date held here has passed (read {format_long_date(READ_ON)}). "
                f"The Board's [calendar]({CALENDAR_URL}) has the current ones.")
    days = (decisions[0].end - today).days
    when = {0: "today", 1: "tomorrow"}.get(days, f"in {days} days")
    return f"Next rate decision: **{format_long_date(decisions[0].end)}**, {when}."
