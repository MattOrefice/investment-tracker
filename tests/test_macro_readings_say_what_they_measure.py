"""The Macro page's sentences claim what their own series show, and no more (December 2026).

On December 24 the page said an IG spread of 97 bps reflected "credit stress", from three
years of history; that a flat 2/10 curve implied "short rates to remain near current
levels", with the 2-year 71 bps above the fed funds rate; and that ECY stood at the "0th
percentile".
"""
from __future__ import annotations

import re

import pytest

from src import macro
from src.prose_helpers import percentile_ordinal
from tests.render.test_macro_accuracy import macro_page  # noqa: F401  (fixture)


@pytest.mark.parametrize("pct, text", [
    (0.0, "1st"), (0.4, "1st"), (1.0, "1st"), (2.6, "3rd"), (50.0, "50th"),
    (98.6, "99th"), (99.6, "99th"), (100.0, "99th"),
])
def test_a_percentile_runs_from_first_to_ninety_ninth(pct, text) -> None:
    assert percentile_ordinal(pct) == text


@pytest.mark.parametrize("two_year, fed_funds, text", [
    (4.85, 4.14, "The 2-year Treasury, at 4.85%, is 71 bps above it, which points to a market "
                 "expecting higher policy rates over the next two years."),
    (3.40, 4.14, "The 2-year Treasury, at 3.40%, is 74 bps below it, which points to a market "
                 "expecting lower policy rates over the next two years."),
    (4.30, 4.14, "The 2-year Treasury, at 4.30%, is within 16 bps of it, so the market is "
                 "pricing little change over the next two years on average."),
    (4.14, 4.14, "The 2-year Treasury, at 4.14%, is level with it, so the market is pricing "
                 "little change over the next two years on average."),
    (None, 4.14, ""),
])
def test_the_two_year_says_which_way_policy_is_priced(two_year, fed_funds, text) -> None:
    assert macro.policy_path_sentence(two_year, fed_funds) == text


@pytest.mark.parametrize("bps", [0.0, 17.0, 40.0])
def test_a_flat_curve_makes_no_claim_about_where_short_rates_stay(bps) -> None:
    text = macro.interpret_curve_spread(bps)
    assert "remain near current levels" not in text
    assert "thin term premium, lower policy rates expected further out, or both" in text


@pytest.mark.parametrize("series", ["IG", "CCC"])
@pytest.mark.parametrize("pctile", [10, 45, 90])
def test_a_credit_grade_names_no_cause(series, pctile) -> None:
    text = macro.credit_reading(series, 97.0, pctile, "Dec 2023")
    for claim in ("credit stress", "risk-off", "mid-cycle", "default risk", "leading indicator"):
        assert claim not in text, text


@pytest.mark.parametrize("pctile, level", [(85, "elevated"), (67, "moderate"), (12, "low")])
def test_rate_volatility_says_its_grade_and_a_months_move(pctile, level) -> None:
    text = macro.rate_vol_reading(86.0, pctile, "the 10Y window")
    assert text.startswith(f"Rate volatility at 86 bps (annualized) is {level}, at the ")
    assert text.endswith("a month's move in the 10-year yield is about 25 bps.")   # 86 / √12


def test_a_negative_ecy_says_equities_yield_less_than_tips() -> None:
    assert "equities yield less than TIPS on this measure" in macro.interpret_excess_cape(-0.44, 0.0)
    assert "at the 1st percentile" in macro.interpret_excess_cape(-0.44, 0.0)
    assert "essentially no real-yield premium" in macro.interpret_excess_cape(0.48, 0.05)


def test_the_page_prints_no_zeroth_or_hundredth_percentile(macro_page) -> None:  # noqa: F811
    at, texts = macro_page
    page = " ".join(texts)
    assert re.search(r"\d+(st|nd|rd|th) percentile", page), "premise: the page prints percentiles"
    for text in texts:
        assert not re.search(r"\b(0|100)th (percentile|pct)", text), text
