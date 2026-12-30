"""Asset Location two to a row from 2,200px (December 2026).

Each status heading keeps the full width, with its caption and, under Act now, its
figures, and its cards sit under it in a grid of their own, endow-grid-location-<status>,
one panel per card, endow-panel-location-<key>, each ending in its divider. The odd last
card of a status takes both columns, so its For and Against go in a container keyed
endow-columns-location-<key> and run in two columns; a card that shares its row has no
such container, and neither has a card that prints a notice in place of its For and
Against. The deploy card follows the same rule. Every tier today's authored scores give
it leaves it sharing its row, so one case moves its authored score to put it last. Below
its floor it is the fourth Accepted card, the one case with an even count.

Rendered on the synthetic personal book with tests/test_rollover_pages.py's household
file: no personal figure.
"""
from __future__ import annotations

import pytest

from tests.section_grids import heading, rendered, rendered_grids
from tests.test_rollover_pages import GONE, HOUSEHOLD, _render, _rolled
from tests.test_sell_plan import bootstrapped_book  # noqa: F401  (fixture)

G, P, C = "endow-grid-location-", "endow-panel-location-", "endow-columns-location-"
REASONS = ("**For.**", "**Against.**")


def _page(book, tmp_path_factory, positions, groups=None):
    import src.location_actions as location_actions
    with pytest.MonkeyPatch.context() as mp:
        if groups is not None:
            mp.setattr(location_actions, "ACTION_GROUPS", groups)
        at = _render(mp, tmp_path_factory.mktemp("location_grid"), book, "14_Asset_Location",
                     positions)
    assert not at.exception, [str(e.value)[:300] for e in at.exception]
    return at


@pytest.fixture(scope="module")
def page(bootstrapped_book, tmp_path_factory):  # noqa: F811
    return _page(bootstrapped_book, tmp_path_factory, HOUSEHOLD)


@pytest.fixture(scope="module")
def gone(bootstrapped_book, tmp_path_factory):  # noqa: F811
    """The Traditional IRA and the 401(k) gone: four cards print a notice."""
    return _page(bootstrapped_book, tmp_path_factory, _rolled(GONE["both gone"]))


@pytest.fixture(scope="module")
def below_floor(bootstrapped_book, tmp_path_factory):  # noqa: F811
    """Five dollars of idle Roth cash: the deploy card is Accepted, the last of four."""
    roth_cash = (HOUSEHOLD["pseudonym"] == "acct_roth_01") & (HOUSEHOLD["symbol"] == "SPAXX")
    assert roth_cash.sum() == 1
    return _page(bootstrapped_book, tmp_path_factory,
                 HOUSEHOLD.assign(current_value=HOUSEHOLD["current_value"].mask(roth_cash, 5.0)))


@pytest.fixture(scope="module")
def deploy_last(bootstrapped_book, tmp_path_factory):  # noqa: F811
    """The deploy card's tier scored below every other Evaluate card: last of five."""
    from src.location_actions import ACTION_GROUPS
    groups = [{**g, "floor_tiers": {**g["floor_tiers"], "under_one_band": {
                  **g["floor_tiers"]["under_one_band"], "score": 0}}}
              if g["key"] == "deploy_roth_cash" else g for g in ACTION_GROUPS]
    return _page(bootstrapped_book, tmp_path_factory, HOUSEHOLD, groups)


def _panel(elements, panel):
    return [(e, inside) for e, inside in elements if panel in inside]


def _alone(panels, panel) -> bool:
    return panel == panels[-1] and len(panels) % 2 == 1


def test_each_status_heading_keeps_the_full_width_over_a_grid_of_its_cards(page):
    from src.location_actions import ACTION_GROUPS, STATUS_LABEL, STATUS_ORDER
    grids, elements = rendered_grids(page), rendered(page)
    statuses = [g[len(G):] for g in grids]
    assert [s for s in STATUS_ORDER if s in statuses] == statuses == STATUS_ORDER, (
        "premise: every status has a card on this book")
    assert [heading(e) for e, inside in elements if e.type == "header"] == [
        STATUS_LABEL[s] for s in statuses]
    assert not [e for e, inside in elements if e.type == "header" and inside]
    assert sorted(p for panels in grids.values() for p in panels) == sorted(
        P + g["key"] for g in ACTION_GROUPS), "one panel per card"
    # Each heading's caption counts the cards in the grid under it.
    captions = [elements[i + 1] for i, (e, _) in enumerate(elements) if e.type == "header"]
    assert not [inside for _, inside in captions if inside]
    assert [str(e.value).split(" ")[:2] for e, _ in captions] == [
        [str(len(p)), "decision" if len(p) == 1 else "decisions"] for p in grids.values()]
    assert [e for e, inside in elements if e.type == "markdown" and not inside
            and str(e.value).startswith(("Deploy", "Nothing to deploy"))], (
        "Act now's figures under its heading, at full width")
    assert {len(p) % 2 for p in grids.values()} == {1} and max(map(len, grids.values())) == 5, (
        "premise: on this book every status holds an odd number of cards, up to five")


def test_each_card_begins_with_its_subheader_and_ends_in_its_divider(page):
    elements = rendered(page)
    for panels in rendered_grids(page).values():
        for panel in panels:
            kinds = [e.type for e, _ in _panel(elements, panel)]
            assert kinds[0] == "subheader" and kinds[-1] == "divider", (panel, kinds)
            assert kinds.count("divider") == 1, (panel, kinds)


# How many cards are their status's odd last with a For and an Against, share a row, or
# print a notice in place of their reasons, in each case.
SEEN = {"page": {"alone": 4, "shares its row": 6, "notice": 0},
        "gone": {"alone": 1, "shares its row": 5, "notice": 4},
        "deploy_last": {"alone": 4, "shares its row": 6, "notice": 0},
        "below_floor": {"alone": 2, "shares its row": 8, "notice": 0}}


@pytest.mark.parametrize("case", list(SEEN))
def test_only_an_odd_last_card_runs_its_for_and_against_in_two_columns(case, request):
    at = request.getfixturevalue(case)
    elements, seen = rendered(at), {"alone": 0, "shares its row": 0, "notice": 0}
    for panels in rendered_grids(at).values():
        for panel in panels:
            shown = _panel(elements, panel)
            reasons = [(e, inside) for e, inside in shown
                       if e.type == "markdown" and str(e.value).startswith(REASONS)]
            columns = panel.replace(P, C)
            if _alone(panels, panel) and reasons:
                seen["alone"] += 1
                assert [inside[-1] for _, inside in reasons] == [columns] * len(reasons), panel
                assert [e for e, inside in shown if columns in inside] == [e for e, _ in reasons]
                assert str(reasons[0][0].value).startswith("**For.**"), panel
            else:
                seen["notice" if not reasons else "shares its row"] += 1
                assert not [inside for _, inside in shown if inside[-1] != panel], panel
    assert seen == SEEN[case], "premise: each kind of card is on the book"


def test_the_deploy_card_follows_the_same_rule(page, deploy_last, below_floor):
    deploy = P + "deploy_roth_cash"
    for at, status, place, alone, said in ((page, "evaluate", 0, False, 2),
                                           (deploy_last, "evaluate", 4, True, 2),
                                           (below_floor, "accepted", 3, False, 1)):
        panels = rendered_grids(at)[G + status]
        assert panels.index(deploy) == place and _alone(panels, deploy) is alone, panels
        reasons = [(str(e.value), inside[-1]) for e, inside in _panel(rendered(at), deploy)
                   if e.type == "markdown" and str(e.value).startswith(REASONS)]
        assert [inside for _, inside in reasons] == [C + "deploy_roth_cash" if alone
                                                     else deploy] * said, reasons
        assert reasons[0][0].startswith("**For.**")
