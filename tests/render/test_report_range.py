"""The report's custom date range starts no earlier than the portfolio (December 2026).

The start date opened on January 1, 2025, four months before the first trade. The report
it produced compared the portfolio's life with a longer benchmark window, 37.22% for the
blended benchmark where the same life read 36.40%, and had no attribution to show. Both
dates now sit between the portfolio's first day and the last settled close, and the range
opens on that whole span.
"""
from __future__ import annotations

from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def custom_range(frozen_book_module) -> AppTest:
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=180).run()
    assert not at.exception, at.exception
    at.selectbox(key="report_period_choice").select("Custom date range").run()
    assert not at.exception, at.exception
    return at


def _bounds():
    from src.holdings import get_inception_date, get_portfolio_account_id, last_settled_price_date
    from src.asof import today_et
    first = get_inception_date(account_id=get_portfolio_account_id())
    return (date.fromisoformat(first),
            date.fromisoformat(last_settled_price_date(first, today_et().isoformat())))


def test_the_range_opens_on_the_portfolios_life_and_cannot_leave_it(custom_range):
    first, last = _bounds()
    start, end = custom_range.date_input(key="report_start"), custom_range.date_input(key="report_end")
    assert (start.value, end.value) == (first, last)
    for box in (start, end):
        assert (box.min, box.max) == (first, last), box.label


def test_an_end_date_on_or_before_the_start_says_so_and_offers_no_report(custom_range):
    first, _last = _bounds()
    assert [b for b in custom_range.button if b.label == "Generate Report"], "premise"
    custom_range.date_input(key="report_end").set_value(first).run()
    assert not custom_range.exception
    assert "Choose an end date after the start date." in [i.value for i in custom_range.info]
    assert not [b for b in custom_range.button if b.label == "Generate Report"]


@pytest.mark.parametrize("start, end, words", [
    ("2026-03-31", "2026-06-30", "% in Q2 2026, "),
    ("2025-05-01", "2026-06-30", "% from May 1, 2025 to Jun 30, 2026, "),
])
def test_the_summary_sentence_reads_for_a_quarter_and_for_a_range(custom_range, start, end, words):
    from src import reports
    first = reports._build_executive_summary(start, end)["narrative"][0]
    assert first.startswith("Portfolio returned ") and words in first, first
