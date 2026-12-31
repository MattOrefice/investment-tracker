"""Performance on a book without simulated years, as the personal book is (December 2026).

Its first figure is the return since inception, over the account's value, and the note under
the figures names the account. A figure labeled with the account's name was cut off at 2,560
and 3,408.

The cumulative return chart stepped its axis by 10%. A book that has moved less than 10%
showed one labeled line, 0%. Plotly's own steps are 2% there and 20% on the demo.

Rendered on the frozen book without the demo's simulated years (ledger_alone), so CI runs
the personal book's branch of the page; the mode decides only the note's wording.
"""
from __future__ import annotations

import json

import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import ROOT, within

pytestmark = pytest.mark.usefixtures("frozen_book_module")


def _render():
    at = AppTest.from_file(str(ROOT / "pages" / "2_Performance.py"), default_timeout=120).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.fixture(scope="module")
def ledger(frozen_book_module, ledger_alone_module):
    return _render()


def test_the_first_figure_stands_over_the_accounts_value(ledger):
    from src.holdings import get_portfolio_account
    first, under = within(ledger, "fs-figures-performance")[:2]
    assert (first.type, first.label) == ("metric", "Return since inception")
    assert str(under.value).startswith("Account value \\$"), under.value
    name = get_portfolio_account()["display_name"]
    assert not [m.label for m in ledger.metric if name in m.label]


def test_the_cumulative_return_takes_plotlys_own_steps(ledger):
    chart, = within(ledger, "fs-chart-performance-growth")
    y = json.loads(chart.proto.spec)["layout"]["yaxis"]
    assert "dtick" not in y and "tickvals" not in y, y
    assert y["ticksuffix"] == "%"
