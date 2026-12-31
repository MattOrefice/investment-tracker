"""A sum or a difference printed with its parts adds up as printed (December 2026).

Rounded one by one, the Performance page's attribution line read "+100 + 109 = +208 bps a
year": the figures were 99.69, 108.75 and 208.44. The Factor Profile page printed +107 beside
+382 − +274, the Policy Backtest page +0.3% beside 8.5% against 8.1%, and the Bitcoin study a
change of +0.093 from 0.589 to 0.683. Each was right, and each read as a mistake. Those
sentences now take as many decimals as it needs (prose_helpers.places_that_add). The figures
are read back off the pages here and added up.
"""
from __future__ import annotations

import random
import re
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.prose_helpers import places_that_add


def _adds(parts, total, places) -> bool:
    return sum(Decimal(f"{p:.{places}f}") for p in parts) == Decimal(f"{total:.{places}f}")


@pytest.mark.parametrize("parts, total, least, places", [
    ([99.69, 108.752], 208.442, 0, 2),       # +100 + 109 = +208, then +99.7 + 108.8 = +208.4
    ([99.6, 108.7], 208.3, 0, 1),
    ([100.2, 108.7], 208.9, 0, 0),
    ([381.7, -274.3], 107.4, 0, 1),          # +107 (382 − 274)
    ([8.4576, -8.1173], 0.3403, 1, 2),       # +0.3% (8.5% against 8.1%)
    ([1.0, 2.0], 3.0, 2, 2),
    ([-0.4, 0.3], -0.1, 0, 0),
])
def test_it_takes_the_fewest_decimals_that_add_up(parts, total, least, places) -> None:
    assert places_that_add(parts, total, least) == places


def test_every_sum_it_answers_for_adds_up_and_with_no_more_decimals_than_it_needs() -> None:
    rng, missed = random.Random(754), 0
    for _ in range(4_000):
        parts = [rng.uniform(-500, 500), rng.uniform(-500, 500)]
        places = places_that_add(parts, sum(parts))
        assert not any(_adds(parts, sum(parts), n) for n in range(places))
        missed += not _adds(parts, sum(parts), places)
    assert missed <= 12, "one in a thousand still misses at four decimals"


def test_a_sum_that_is_not_one_and_a_missing_figure_keep_the_least() -> None:
    assert places_that_add([1.0, 2.0], 5.0) == 0
    assert places_that_add([float("nan"), 2.0], float("nan"), least=2) == 2


# ── read back off the pages ──────────────────────────────────────────────────

_N = r"([+-]?\d+(?:\.\d+)?)"
RECONCILIATION = rf"Reconciliation: {_N} ([+-]) {_N} = {_N} bps"
BF = rf"Strategic active \(ex-cash\): {_N}%.*?cash drag: {_N}%.*?SAA blend: {_N}%"


def _texts(at: AppTest) -> "list[str]":
    assert not at.exception, [e.message for e in at.exception]
    return [str(e.value) for e in (*at.caption, *at.markdown)]


def _found(pattern: str, texts: "list[str]") -> "list[tuple[str, ...]]":
    return [m for t in texts for m in re.findall(pattern, t, flags=re.S)]


def test_the_attribution_lines_add_up_in_every_window(frozen_book_module) -> None:
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=300).run()
    decimals = 0
    for baseline in at.selectbox(key="naive_benchmark").options:
        at.selectbox(key="naive_benchmark").set_value(baseline.removeprefix("against "))
        for window in at.selectbox(key="bf_period").options:
            label = {"1 Month": "1M", "3 Months": "3M", "1 Year": "1Y", "3 Years": "3Y"}.get(
                window, "SI" if window.startswith("Since") else window)
            texts = _texts(at.selectbox(key="bf_period").set_value(label).run())
            (one, sign, two, whole), = _found(RECONCILIATION, texts)
            assert Decimal(one) + Decimal(sign + two) == Decimal(whole), (window, baseline)
            decimals += "." in whole
            (active, cash, total), = _found(BF, texts)
            assert Decimal(active) + Decimal(cash) == Decimal(total), (window, baseline)
    assert decimals, "premise: in some window whole basis points miss"


def test_the_other_pages_differences_add_up(frozen_book_module) -> None:
    factors = _found(rf"Fund-minus-control residual: {_N} bps/yr\*\* \(\w+ {_N} − \w+ {_N}\)",
                     _texts(AppTest.from_file("pages/4_Factor_Profile.py", default_timeout=300).run()))
    assert len(factors) == 3
    for gap, ours, theirs in factors:
        assert Decimal(ours) - Decimal(theirs) == Decimal(gap)

    backtest = _found(rf"active return was {_N}% a year \({_N}% against {_N}%\)",
                      _texts(AppTest.from_file("pages/16_Policy_Backtest.py", default_timeout=300).run()))
    assert len(backtest) == 2
    for gap, ours, theirs in backtest:
        assert Decimal(ours) - Decimal(theirs) == Decimal(gap)


def test_the_bitcoin_study_and_its_report_section_add_up(frozen_book_module, monkeypatch) -> None:
    from src import reports
    texts = _texts(AppTest.from_file("pages/5_Asset_Evaluation.py", default_timeout=600).run())
    (without, with_btc, change), = _found(
        rf"constrained Sharpe is {_N} \(without BTC\) and {_N} \(with BTC\), a change of {_N}\.", texts)
    assert Decimal(with_btc) - Decimal(without) == Decimal(change)

    monkeypatch.setattr(reports, "_render_chart_to_png", lambda *a, **k: None)
    section = reports._build_asset_eval_section()
    assert (section["sharpe_con_no"], section["sharpe_con_with"], section["delta_sharpe_con"]) == (
        without, with_btc, change), "the page and the report print one sentence"
    for start, best, gain in _found(rf"\({_N} at 0% → {_N}, {_N} over the full sample",
                                    [*texts, *section["args_for"]]):
        assert Decimal(best) - Decimal(start) == Decimal(gain)
