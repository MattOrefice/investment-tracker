"""The Bitcoin regime paragraph reads its table (asset_evaluation.regime_correlation_reading).

It was fixed text: the recession row was "consistent with ... the 2022 bear market", which
was no NBER recession, and late-cycle against mid-cycle meant a "fundamentally compromised"
diversifier whichever of the two was higher.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.asset_evaluation import regime_correlation_reading


def _table(**rows) -> pd.DataFrame:
    names = {"rec": "Recession", "early": "Early-cycle", "mid": "Mid-cycle", "late": "Late-cycle"}
    return pd.DataFrame([{"Regime": names[k], "Correlation": c, "N Obs": n}
                         for k, (c, n) in rows.items()])


LIVE = _table(rec=(0.53, 43), early=(0.31, 700), mid=(0.39, 900), late=(0.27, 600))


def test_the_live_table_reads_as_its_figures_do() -> None:
    assert regime_correlation_reading(LIVE) == (
        "In recession, BTC's correlation with SPY was 0.53, over 43 trading days: too few to "
        "lean on. It was 0.27 late in the cycle against 0.39 mid-cycle, so it moved less with "
        "equities as the cycle aged. It was positive in every regime shown: Bitcoin has moved "
        "with equities, not against them, in each phase since 2018.")


@pytest.mark.parametrize("late, mid, words", [
    (0.45, 0.30, "so it moved more with equities as the cycle aged"),
    (0.30, 0.45, "so it moved less with equities as the cycle aged"),
    (0.33, 0.30, "about the same"), (0.30, 0.33, "about the same"),
])
def test_late_against_mid_says_which_is_higher(late, mid, words) -> None:
    text = regime_correlation_reading(_table(mid=(mid, 900), late=(late, 600)))
    assert words in text, text


def test_no_cause_and_no_bear_market_is_named() -> None:
    text = regime_correlation_reading(LIVE)
    for claim in ("2022", "COVID", "compromised", "risk asset", "key comparison"):
        assert claim not in text


def test_a_long_recession_sample_is_not_called_small() -> None:
    text = regime_correlation_reading(_table(rec=(0.4, 400), mid=(0.3, 900)))
    assert "over 400 trading days." in text and "too few" not in text


def test_a_regime_that_is_not_positive_is_named() -> None:
    text = regime_correlation_reading(_table(rec=(0.5, 43), mid=(0.3, 900), late=(-0.1, 600)))
    assert "It was not positive in every regime: late-cycle is the exception." in text


def test_a_regime_with_no_figure_is_left_out() -> None:
    text = regime_correlation_reading(_table(rec=(np.nan, 0), mid=(0.3, 900), late=(0.3, 600)))
    assert "recession" not in text.lower() and "nan" not in text
    assert regime_correlation_reading(_table(rec=(np.nan, 0))) == ""
