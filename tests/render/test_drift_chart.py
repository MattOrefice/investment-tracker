"""The Performance page's drift section prints the SAA's own targets (December 2026).

sleeve_weights rounds a target to four decimals and the table rounded that again, so
International Quality read 6.3% and International Large Value 3.8% where the SAA page reads
6.2% and 3.7%. And the chart drew the target as a bar behind the actual weight's, so no
overweight sleeve showed one: it is a line across the bar now.
"""
from __future__ import annotations

import base64
import json

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from src.db import get_connection
from tests.page_layout import tables

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def performance(frozen_book_module) -> AppTest:
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=180).run()
    assert not at.exception, at.exception
    return at


@pytest.fixture(scope="module")
def targets(frozen_book_module) -> "dict[str, float]":
    with get_connection() as conn:
        return {r["name"]: r["target_weight"] * 100 for r in conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NOT NULL")}


def _values(raw) -> "list[float]":
    if isinstance(raw, dict):            # plotly 6 typed array
        return np.frombuffer(base64.b64decode(raw["bdata"]), dtype=raw["dtype"]).tolist()
    return [float(v) for v in raw]


def test_the_table_prints_the_saas_targets(performance, targets):
    shown = tables(performance)["performance-drift"]["Target"].to_dict()
    assert shown == {s: f"{targets[s]:.1f}%" for s in shown}
    assert any(f"{targets[s]:.1f}" != f"{round(targets[s] / 100, 4) * 100 + 1e-9:.1f}"
               for s in shown), (
        "premise: a target that prints differently once rounded to four decimals")


def test_the_chart_draws_the_target_over_the_actual_weight(performance, targets):
    figure = next(json.loads(c.proto.spec) for c in performance.get("plotly_chart")
                  if "Tolerance band" in c.proto.spec)
    traces = {t["name"]: t for t in figure["data"]}
    assert list(traces) == ["Tolerance band", "Actual", "Target"], "the target is drawn last"
    target = traces["Target"]
    assert target["type"] == "scatter" and target["marker"]["symbol"] == "line-ns"
    assert _values(target["x"]) == pytest.approx([targets[s] for s in target["y"]])


def test_the_page_and_the_report_read_one_drift_rule(performance):
    """The tolerance band alone, in the page and in every report of a period ending on or
    after October 1, 2026. MIGRATED December 25, 2026 (decided by the owner): the report
    flagged a drift over 20% of a sleeve's own target too, and the page named the sleeves
    only the report flagged."""
    from src.reports import _drift_status
    table = tables(performance)["performance-drift"]
    read = {sleeve: [_drift_status(float(r["Drift, bps"]), float(r["Target"].rstrip("%")) * 100,
                                   float(r["Band, bps"][1:]), band_alone=rule)
                     for rule in (True, False)]
            for sleeve, r in table.iterrows()}
    page = {sleeve: "Within" if r["Status"] == "Within" else "Drift"
            for sleeve, r in table.iterrows()}
    assert {s: now for s, (now, _old) in read.items()} == page
    assert [s for s, (now, old) in read.items() if now != old], (
        "premise: a sleeve inside its band drifts more than 20% of its target")
    line = next(c.value for c in performance.caption if c.value.startswith("Rebalance candidates"))
    assert line.endswith("outside tolerance band."), line
