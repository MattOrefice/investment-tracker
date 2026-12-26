"""The policy page says when a condition its own rationale sets has been met (December 2026).

The TIPS rationale says the target would rise "if real yields rise above 2.5%". The 10-year
real yield crossed that on September 10, 2026, and the page went on printing the condition as
if it lay ahead (decided by the owner on December 25, 2026: the level stays, and the page
says it is met and that the year-end review decides).
"""
from __future__ import annotations

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.prose_helpers import real_yield_condition_note

RATIONALE = "Some prose.\n\n**Would increase if** real yields rise above 2.5%.\n**Would reduce if** x."


def _yields(*values: float) -> pd.Series:
    return pd.Series(values, index=pd.bdate_range("2026-09-07", periods=len(values)))


def _note(*values: float) -> "str | None":
    return real_yield_condition_note(RATIONALE, lambda: _yields(*values))


def test_it_dates_the_run_of_readings_above_the_level() -> None:
    assert _note(2.4, 2.46, 2.5, 2.51, 2.93, 2.86) == (
        "**The condition for an increase is met.** The 10-year real yield (FRED DFII10) has "
        "been above 2.5% since September 10, 2026, and was 2.86% on September 14, 2026. The "
        "target is decided at the year-end policy review.")
    assert "since September 11, 2026" in _note(2.6, 2.7, 2.8, 2.49, 2.6), "a dip starts it again"
    assert "since September 7, 2026" in _note(2.6, 2.7), "above it from the first reading"


def test_it_says_nothing_until_then() -> None:
    assert _note(2.9, 2.5) is None, "at the level is not above it"
    assert _note(float("nan")) is None
    assert real_yield_condition_note(RATIONALE, lambda: None) is None, "nothing is stored yet"


def test_a_rationale_with_no_such_condition_reads_no_series() -> None:
    def never() -> pd.Series:
        raise AssertionError("read a series nothing asked for")
    assert real_yield_condition_note("**Would increase if** the horizon lengthens.", never) is None


@pytest.fixture
def saa(frozen_book_module, monkeypatch):
    """The page over a planted real-yield series, or a FRED that fails."""
    import src.macro
    import streamlit as st

    def render(series) -> "tuple[AppTest, list]":
        asked = []

        def read(series_id, *_a, **_k):
            asked.append(series_id)
            if series is None:
                raise OSError("FRED is down")
            return series

        monkeypatch.setattr(src.macro, "series_without_waiting", read)
        st.cache_data.clear()
        at = AppTest.from_file("pages/1_SAA.py", default_timeout=120).run()
        assert not at.exception, [e.message for e in at.exception]
        return at, asked

    yield render
    st.cache_data.clear()


def test_the_page_says_it_once_under_the_tips_rationale(saa) -> None:
    at, asked = saa(_yields(2.4, 2.6, 2.86))
    tips = next(e for e in at.expander if e.label.startswith("TIPS"))
    said = [c.value for c in at.caption if "condition for an increase is met" in str(c.value)]
    assert len(said) == 1 and said == [c.value for c in tips.caption if "met" in str(c.value)]
    assert "above 2.5% since September 8, 2026, and was 2.86%" in said[0]
    assert asked == ["DFII10"]


@pytest.mark.parametrize("series", [_yields(2.6, 2.4), None], ids=["below the level", "no FRED"])
def test_the_page_says_nothing_when_it_is_not_met_or_cannot_be_read(saa, series) -> None:
    at, asked = saa(series)
    assert not any("condition for an increase is met" in str(c.value) for c in at.caption)
    assert asked == ["DFII10"], "asked once, not once per sleeve"


# ── the read behind it ───────────────────────────────────────────────────────

def test_on_the_demo_the_read_neither_fetches_nor_waits_nor_gives_up_on_the_warm(monkeypatch):
    """A reader that stops waiting marks the warm as stalled, and no later reader waits for
    it: a page that only mentions one series must not do that to the Macro page's 22."""
    from src import macro

    def never(*_a, **_k):
        raise AssertionError("fetched, or waited for the warm")

    stored = _yields(2.4, 2.6)
    monkeypatch.setattr(macro, "warm_enabled", lambda: True)
    monkeypatch.setattr(macro, "_read_stored", lambda sid, start: (stored, "2026-09-08"))
    monkeypatch.setattr(macro, "_wait_for_warm", never)
    monkeypatch.setattr(macro, "_get_series_now", never)
    before = macro._STALLED_WARM
    assert macro.series_without_waiting("DFII10", "2003-01-01") is stored
    assert macro._STALLED_WARM is before


def test_with_no_warm_the_read_is_the_ordinary_one(monkeypatch):
    from src import macro
    monkeypatch.setattr(macro, "warm_enabled", lambda: False)
    monkeypatch.setattr(macro, "get_series", lambda sid, start: (sid, start))
    assert macro.series_without_waiting("DFII10", "2003-01-01") == ("DFII10", "2003-01-01")
