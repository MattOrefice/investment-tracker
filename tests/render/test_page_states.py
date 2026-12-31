"""What a page shows when it is not in the state it opens in: a sleeve outside its band, no
cash to deploy, a price missing, an account gone (December 2026).

tests/render/test_page_layout.py holds how each page is built as it opens. These hold that the
other states keep to the same parts, and that what each state adds is where it belongs.
"""
from __future__ import annotations

import json
import shutil
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import (
    ROOT, figures, heading, rendered, rows, sections, tables, within)
from tests.test_rollover_pages import GONE, HOUSEHOLD, _render, _rolled
from tests.test_sell_plan import bootstrapped_book  # noqa: F401  (a fixture)

FROZEN = pytest.mark.usefixtures("frozen_book_module")


def _page(name: str, **state) -> AppTest:
    import streamlit as st
    st.cache_data.clear()
    at = AppTest.from_file(str(ROOT / "pages" / f"{name}.py"), default_timeout=300)
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


# ── Capital Deployment ───────────────────────────────────────────────────────

@pytest.fixture
def narrow_bands(frozen_book_module, tmp_path, monkeypatch):
    """The frozen book with every band cut to a hundredth of a percent, so its sleeves sit
    outside them."""
    import src.db
    import src.prices
    copy = tmp_path / "book.db"
    shutil.copyfile(frozen_book_module, copy)
    con = sqlite3.connect(copy)
    with con:
        assert con.execute("UPDATE asset_classes SET tolerance_band = 0.0001 "
                           "WHERE parent_id IS NOT NULL").rowcount > 0
    con.close()
    monkeypatch.setattr(src.db, "DB_PATH", copy)
    monkeypatch.setattr(src.db, "_migrated_paths", set())
    src.prices._reset_trailing_memo()


@FROZEN
def test_with_no_amount_the_check_still_shows_and_no_split_does():
    at = _page("11_Capital_Deployment", contrib_cash=0.0)
    assert [i.value for i in at.info] == [
        "Enter a cash amount above to see contribution suggestions."]
    assert set(tables(at)) == {"deployment-tiers", "deployment-bands"}
    assert "fs-row-thirds-deployment-split" not in rows(at)
    assert len(rows(at)["fs-row-thirds-deployment-check"]) == 3


def test_a_sleeve_outside_its_band_asks_for_cash_and_says_what_to_buy(narrow_bands):
    at = _page("11_Capital_Deployment", contrib_cash=0.0, rebal_cash=50.0)
    shown = figures(at)
    assert shown["Sleeves in band"] == "0 of 12"
    assert "Past its band" in shown and "Room before the next breach" not in shown
    assert set(tables(at)["deployment-bands"]["Status"]) == {"▲ Over", "▼ Under"}
    assert set(tables(at)["deployment-bands"]["Band"]) == {"±0.01%"}, "as set, not rounded"

    asked = at.number_input(key="rebal_cash")
    assert asked.label == "Cash for corrective rebalancing ($)"
    assert asked.help.endswith(". Routine contributions go in Deploy New Cash."), asked.help

    buys, total = (tables(at)[key] for key in ("deployment-corrective",
                                               "deployment-corrective-total"))
    under = tables(at)["deployment-bands"]
    assert set(buys["Sleeve"]) <= set(under.index[under["Status"] == "▼ Under"]), (
        "buy-only: a sleeve over its band is not bought")
    assert total.loc["Cash input", "Amount"] == "$50.00"
    check = [key for _e, inside in rendered(at) for key in inside
             if key == "fs-panel-deployment-check-verdict"]
    assert check, "in the check's own panel, beside its table and its chart"


@FROZEN
def test_a_difference_between_two_weights_is_in_percentage_points():
    """A percent sign read as a share of the book (December 2026)."""
    at = _page("11_Capital_Deployment", contrib_cash=1000.0)
    for key, column in (("deployment-bands", "Drift, pp"), ("deployment-after", "Change, pp")):
        cells = tables(at)[key][column]
        assert not [cell for cell in cells if "%" in cell] and cells.str.match(r"[+-]\d").all()
    said = [c.value for c in at.caption if "share counts" in c.value]
    assert len(said) == 1 and "above" not in said[0] and "below" not in said[0], (
        "the counts are under it, beside it or on another line, by the window's width")


# ── Benchmark Attribution ────────────────────────────────────────────────────

@FROZEN
def test_a_missing_price_is_said_before_the_interpretation(ledger_alone_module):
    """Without the simulated years the page reads the Brinson-Fachler cross-reference; what
    that lacks is said under the section's name, before the reading that rests on it. Over the
    name it would push this section's rule below its neighbors'."""
    import src.attribution as attribution
    real = attribution.brinson_fachler_period

    def with_gaps(*args, **kwargs):
        df = real(*args, **kwargs)
        df.attrs["price_gaps"] = [("XYZ", "2026-03-02")]
        df.attrs["benchmark_gaps"] = [("US Large Core", "VOO", "2026-03-02")]
        return df

    for reader, warnings in ((real, 0), (with_gaps, 2)):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(attribution, "brinson_fachler_period", reader)
            at = _page("6_Benchmark_Attribution")
        first, *shown = within(at, "fs-panel-benchmark-regression-interpretation")
        assert heading(first) == "Interpretation"
        assert [e.type for e in shown[:warnings + 1]] == ["warning"] * warnings + ["markdown"]
        assert "warning" not in [e.type for e in shown[warnings:]]


# ── Correlations ─────────────────────────────────────────────────────────────

@FROZEN
def test_the_heatmap_names_every_sleeve():
    """On a phone plotly's own steps labelled every other one."""
    [chart] = within(_page("9_Correlations"), "fs-chart-correlations-heatmap")
    spec = json.loads(chart.proto.spec)
    assert spec["layout"]["xaxis"]["dtick"] == 1 and len(spec["data"][0]["y"]) == 12


# ── SAA ──────────────────────────────────────────────────────────────────────

@FROZEN
def test_each_sleeve_has_one_rationale_in_the_tables_order():
    at = _page("1_SAA")
    named = [e.label for e in within(at, "fs-list-saa-rationale") if e.type == "expander"]
    policy = tables(at)["saa-allocation"]
    assert [label.split(", ")[0] for label in named] == list(policy.index)
    assert [label.split(", ")[1] for label in named] == list(policy["Target"])


# ── the private pages, on synthetic positions ────────────────────────────────

def _private(book, tmp_path_factory, page: str, positions=HOUSEHOLD, groups=None) -> AppTest:
    import src.household as household
    import src.location_actions as location_actions
    with pytest.MonkeyPatch.context() as mp:
        # Not the owner's own returns file, where there is one.
        mp.setattr(household, "RETURNS_DIR", tmp_path_factory.mktemp("no_returns"))
        if groups is not None:
            mp.setattr(location_actions, "ACTION_GROUPS", groups)
        at = _render(mp, tmp_path_factory.mktemp("states"), book, page, positions)
    assert not at.exception, [str(e.value)[:300] for e in at.exception]
    return at


def _decisions(at) -> "dict[str, list[str]]":
    """Each decision's key under its status's name, in the page's order."""
    from src.location_actions import STATUS_LABEL
    out, status = {}, None
    for element, inside in rendered(at):
        if element.type == "subheader" and element.value in STATUS_LABEL.values():
            status = element.value
            out[status] = []
        for key in inside:
            name = key.removeprefix("fs-decision-")
            if name != key and name not in out[status]:
                out[status].append(name)
    return out


def test_each_decision_is_a_row_under_its_status_and_each_status_counts_them(
        bootstrapped_book, tmp_path_factory):  # noqa: F811
    from src.location_actions import ACTION_GROUPS, STATUS_LABEL, STATUS_ORDER
    at = _private(bootstrapped_book, tmp_path_factory, "14_Asset_Location")
    decisions = _decisions(at)
    assert list(decisions) == [STATUS_LABEL[s] for s in STATUS_ORDER] == sections(at)
    assert sorted(key for keys in decisions.values() for key in keys) == sorted(
        group["key"] for group in ACTION_GROUPS), "one row a decision"
    for key in (key for keys in decisions.values() for key in keys):
        do, reasons, against = rows(at)[f"fs-row-thirds-location-{key}"]
        assert heading(within(at, do)[0]), key
        assert str(within(at, reasons)[0].value).startswith("**For.** "), key
        assert all(str(e.value).startswith("**Against.** ") for e in within(at, against)[:1]), key
    counted = [e.value.split(". ")[0] for e, inside in rendered(at)
               if e.type == "caption" and inside and inside[-1].startswith("fs-panel-head-")]
    assert counted == [f"{len(keys)} decision{'s' if len(keys) > 1 else ''}"
                       for keys in decisions.values()]


def test_a_decision_whose_account_is_gone_gives_no_reasons(
        bootstrapped_book, tmp_path_factory):  # noqa: F811
    at = _private(bootstrapped_book, tmp_path_factory, "14_Asset_Location",
                  _rolled(GONE["both gone"]))
    silent = [key for keys in _decisions(at).values() for key in keys
              if not within(at, f"fs-panel-location-{key}-for")]
    assert len(silent) == 4
    for key in silent:
        assert any("It needs a new decision." in str(e.value)
                   for e in within(at, f"fs-panel-location-{key}-do")), key


def test_the_deploy_decision_moves_with_its_status(
        bootstrapped_book, tmp_path_factory):  # noqa: F811
    """Under the floor its idle cash is too small to act on: it is the last thing on the page
    and has no score."""
    roth_cash = (HOUSEHOLD["pseudonym"] == "acct_roth_01") & (HOUSEHOLD["symbol"] == "SPAXX")
    small = HOUSEHOLD.assign(current_value=HOUSEHOLD["current_value"].mask(roth_cash, 5.0))
    for positions, status, scored in ((HOUSEHOLD, "Evaluate", True), (small, "Accepted", False)):
        at = _private(bootstrapped_book, tmp_path_factory, "14_Asset_Location", positions)
        keys = _decisions(at)[status]
        assert "deploy_roth_cash" in keys, status
        assert (keys[-1] == "deploy_roth_cash") is not scored
        card = within(at, "fs-panel-location-deploy_roth_cash-do")
        assert bool([e for e in card if e.type == "metric"]) is scored


def test_every_holding_outside_the_policy_is_listed_once(
        bootstrapped_book, tmp_path_factory):  # noqa: F811
    """Three tables side by side share the list, so a sleeve could be in two or in none."""
    at = _private(bootstrapped_book, tmp_path_factory, "13_Household_View")
    parts = [frame for key, frame in tables(at).items() if key.startswith("household-off-saa-")]
    assert 1 < len(parts) <= 3
    names = [name for part in parts for name in part.index]
    assert len(names) == len(set(names)) and "Cash" in names
    held = [float(v.strip("$").replace(",", "")) for part in parts for v in part["Held"]]
    assert held == sorted(held, reverse=True), "the largest first, down one table and on to the next"
    outside = float(figures(at)["Outside the SAA"].rstrip("%"))
    shares = [float(v.rstrip("%")) for part in parts for v in part["Actual"]]
    assert sum(shares) == pytest.approx(outside, abs=0.05 * len(shares) + 0.05)
