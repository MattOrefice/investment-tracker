"""Performance on a book without simulated years, as the personal book is (December 2026).

The first tile was labeled with the account's name: "<name> value". The caption over the
tiles names the account already, and on a big monitor, where four tiles share half the
row, the label was cut off at 2,560 and 3,408. It reads "Account value".

The Cumulative Return chart stepped its axis by 10%. A book that has moved less than 10%
showed one labeled line, 0%. Plotly's own steps are 2% there and 20% on the demo.

Rendered on the frozen book without the demo's simulated years (ledger_alone), so CI runs
the personal book's branch of the page; the mode decides only the caption's wording.
"""
from __future__ import annotations

import json

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, rendered

pytestmark = pytest.mark.usefixtures("frozen_book_module")
PANEL = "endow-panel-performance-since"


def _render():
    at = AppTest.from_file(str(ROOT / "pages" / "2_Performance.py"), default_timeout=120).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.fixture(scope="module")
def ledger(frozen_book_module, ledger_alone_module):
    return _render()


def _cumulative(at) -> dict:
    for chart in at.get("plotly_chart"):
        layout = json.loads(chart.proto.spec)["layout"]
        if (layout.get("yaxis", {}).get("title") or {}).get("text") == "Cumulative Return (%)":
            return layout
    raise AssertionError("no Cumulative Return chart")


def test_the_first_tile_reads_account_value_under_a_caption_that_names_the_account(ledger):
    from src.holdings import get_portfolio_account
    elements = [e for e, inside in rendered(ledger) if PANEL in inside]
    tiles = [e for e in elements if e.type == "metric"]
    assert tiles[0].label == "Account value" and tiles[0].value.startswith("$"), tiles[0].label
    name = get_portfolio_account()["display_name"]
    first = elements.index(tiles[0])
    assert any(e.type == "caption" and f"**{name}**" in str(e.value) for e in elements[:first])
    assert not [t.label for t in tiles if name in t.label]


def test_the_cumulative_return_takes_plotlys_own_steps(ledger):
    y = _cumulative(ledger)["yaxis"]
    assert "dtick" not in y and "tickvals" not in y, y
    assert y["ticksuffix"] == "%"
