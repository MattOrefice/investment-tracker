"""Liquidity two to a row from 2,200px (December 2026).

The sell plan, down to its skipped holdings, sits beside Allocation before and after the
plan, which is a subheader, where it was a bold line inside the plan; each ends in a
divider (endow-grid-liquidity). Every holding keeps the full width. Under Marginal cost the
chart sits beside its caption (endow-grid-liquidity-cost), and the section's divider keeps
the full width under both. Below 2,200px the page stacks in the order it had.

Rendered on tests/test_sell_plan.py's synthetic personal book: no personal figure.
"""
from __future__ import annotations

import pytest

from tests.section_grids import heading, rendered, rendered_grids
from tests.test_sell_plan import SYNTHETIC_RESIDENCE, _personal_page, bootstrapped_book  # noqa: F401

P = "endow-panel-liquidity-"


@pytest.fixture(params=[0, 4_000], ids=["no amount", "an amount"])
def page(request, monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    at, _ = _personal_page(monkeypatch, bootstrapped_book, tmp_path, SYNTHETIC_RESIDENCE)
    at.run()
    if request.param:
        at.number_input[0].set_value(request.param).run()
    assert not at.exception, at.exception
    return at, request.param


def _in(elements, panel):
    return [e for e, inside in elements if inside and inside[-1] == panel]


def _text(e) -> str:
    return heading(e) or str(getattr(e, "value", ""))


def test_the_plan_beside_its_allocation_and_the_chart_beside_its_caption(page):
    at, _ = page
    assert rendered_grids(at) == {
        "endow-grid-liquidity": [f"{P}plan", f"{P}allocation"],
        "endow-grid-liquidity-cost": [f"{P}cost-chart", f"{P}cost-caption"],
    }


def test_the_plan_runs_down_to_its_skipped_holdings_and_ends_in_its_divider(page):
    at, amount = page
    plan = _in(rendered(at), f"{P}plan")
    assert plan[0].type == "subheader" and _text(plan[0]).startswith("Sell plan")
    assert [e.type for e in plan].count("number_input") == 1
    kinds = [e.type for e in plan]
    assert kinds[-1] == "divider" and kinds.count("divider") == 1, kinds
    # The skipped holdings, the last of the plan: the wash-sale table and its caption.
    assert [e.type for e in plan][-4:] == ["markdown", "dataframe", "caption", "divider"]
    assert _text(plan[-4]).startswith("**Skipped rather than sold at a loss**")
    assert "Also held in" in plan[-3].value.columns
    assert _text(plan[-2]).startswith("A wash sale occurs")
    if amount:
        picks = [e for e in plan if e.type == "dataframe"
                 and "Est. realized gain/loss ($)" in e.value.columns]
        assert len(picks) == 1 and [e.type for e in plan].count("metric") == 2
    else:
        assert any(_text(e).startswith("Enter an amount") for e in plan)


def test_allocation_before_and_after_is_a_subheader_level_with_the_plan(page):
    at, _ = page
    allocation = _in(rendered(at), f"{P}allocation")
    assert [(e.type, _text(e)) for e in allocation][0] == (
        "subheader", "Allocation before and after the plan")
    assert [e.type for e in allocation] == ["subheader", "dataframe", "caption", "divider"]
    assert "After the plan" in allocation[1].value.columns
    assert not [e for e in at.markdown if "Allocation before and after" in e.value]


def test_every_holding_keeps_the_full_width_and_the_cost_divider_runs_under_both(page):
    at, _ = page
    elements = rendered(at)
    ladder = next(i for i, (e, _) in enumerate(elements)
                  if e.type == "subheader" and _text(e).startswith("Every holding"))
    cost = next(i for i, (e, _) in enumerate(elements)
                if e.type == "subheader" and _text(e).startswith("Marginal cost"))
    assert not [inside for _, inside in elements[ladder:cost + 1] if inside], (
        "the ladder and the cost heading at full width")
    assert [e.type for e, _ in elements[cost + 1:cost + 4]] == [
        "vega_lite_chart", "caption", "divider"]
    assert [inside[-1:] for _, inside in elements[cost + 1:cost + 4]] == [
        (f"{P}cost-chart",), (f"{P}cost-caption",), ()]
    assert _text(elements[cost + 2][0]).startswith("Cost ÷ gross of each block")
