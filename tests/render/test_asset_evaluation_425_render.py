"""The Asset Evaluation page as it renders on a copy of the demo book, offline, after
#425 and #601 (decided by the owner on October 15, 2026). The helpers' zero and missing
cases are in tests/test_asset_evaluation_425.py; the 2022 paragraph's figures are pinned in
tests/render/test_typed_figures_render.py.
"""
from __future__ import annotations

import re

import pytest

from tests.page_layout import sections, tables
from tests.render.test_typed_in_figures import _render


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    at, _ = _render("5_Asset_Evaluation.py", tmp_path_factory)
    return at, [str(e.value) for e in at.markdown], [str(e.value) for e in at.caption]


def test_the_sections_are_numbered_in_the_order_the_page_renders_them(page):
    """MIGRATED in December 2026: they were 5a to 5j, after the page's own fifth heading
    in a layout long gone, and a sentence listed them in order. Each number now comes from
    one list, which the links under the title read too."""
    at, markdown, captions = page
    named = sections(at)
    assert named[:2] == ["Candidate Correlation Screen", "Case Study: Bitcoin"]
    rendered = named[2:]
    assert [int(h.split(".")[0]) for h in rendered] == list(range(1, 11)), rendered
    jump = next(c for c in captions if c.startswith("Jump to: ")).replace("\u00a0", " ")
    assert all(f"[{h}](#" in jump for h in named), jump
    assert not re.search(r"\b5[a-j]\b", " ".join(markdown + captions)), "an old number is left"


def test_a_reference_to_a_section_names_the_right_one(page):
    at, markdown, captions = page
    title = {int(h.split(".")[0]): h for h in sections(at)[2:]}
    text = " ".join(markdown + captions)
    assert "Section 7's SAA-anchored marginal contribution analysis" in text
    assert "Marginal Sharpe" in title[7]
    assert ("The decision framework in Section 10 weighs the first three; it does not "
            "model shrinkage.") in text
    assert "Decision Framework" in title[10]
    assert "This result is driven by BTC's high sample return." in text
    for gone in ("two frequencies", "surfaces tradeoffs", "not a single recommendation",
                 "addresses all of them", "high expected return"):
        assert gone not in text, gone


def test_the_case_study_opens_with_its_verdict(page):
    """The same sentence the conclusion ends on, dated alike."""
    _, markdown, _ = page
    said = [m for t in markdown for m in re.findall(
        r"\*\*As of [A-Z][a-z]+ \d+, \d{4}, Bitcoin does not belong in this portfolio's SAA\.\*\*", t)]
    assert len(said) == 2 and said[0] == said[1], said


def test_the_correlations_are_bars_with_their_values(page):
    """Section 2 was a one-row heatmap whose labels were cut off, in a scale that drew a
    high correlation, the thing a diversifier should not have, in green."""
    import json
    at, _, _ = page
    charts = [json.loads(c.proto.spec) for c in at.get("plotly_chart")]
    assert not [t for c in charts for t in c["data"] if t["type"] == "heatmap"]
    bars = [t for c in charts for t in c["data"] if t["type"] == "bar"]
    assert bars and all(len(b["text"]) == 12 for b in bars)


def test_the_page_ends_with_its_conclusion(page):
    """The conclusion is 5j's last markdown, after the arguments and the allocator-side
    considerations; only the methodology expander follows it."""
    _, markdown, _ = page
    conclusion = next(i for i, t in enumerate(markdown) if t.startswith("**Conclusion:**"))
    allocator = next(i for i, t in enumerate(markdown)
                     if t.startswith("**Allocator-side considerations:**"))
    assert allocator < conclusion
    assert all(t.startswith("**") and ":**" in t[:40] for t in markdown[conclusion + 1:]), (
        markdown[conclusion + 1:conclusion + 3])


def test_5b_states_the_bond_correlation_without_a_reading(page):
    at, markdown, _ = page
    text = " ".join(markdown)
    paragraph = next(t for t in markdown if "correlation with US Large Core since 2018" in t)
    assert ("A full-sample correlation says nothing about behavior during equity stress, "
            "which sections 8 and 9 read.") in paragraph
    headings = [h.value for h in at.subheader]
    assert "8. Drawdown Sensitivity" in headings
    assert "9. Regime-Conditional Correlation" in headings
    # Named once, whether it is the lowest or has a sentence of its own: it had both.
    assert paragraph.count("Core Fixed Income") == 1, paragraph
    assert "which is consistent with Bitcoin offering some diversification" not in text


def test_5c_and_the_conclusion_print_the_same_two_averages(page):
    _, markdown, _ = page
    text = " ".join(markdown)
    stated = re.search(r"Before 2020, BTC's rolling 60-day correlation with SPY averaged "
                       r"(-?\d\.\d\d)\. From 2020 on, it has averaged (-?\d\.\d\d)\.", text)
    cited = re.search(r"- The rolling 60-day correlation with SPY, on average from 2020 on, "
                      r"falls to its pre-2020 average: it averaged (-?\d\.\d\d) before 2020 "
                      r"and (-?\d\.\d\d) from 2020 through", text)
    assert stated and cited
    assert stated.groups() == cited.groups()
    paragraph = next(t for t in markdown if t.startswith("Before 2020, BTC's rolling"))
    assert paragraph == stated.group(0), "the averages and nothing after them"


def test_5d_names_the_only_positive_difference_the_table_shows(page):
    at, markdown, _ = page
    printed = tables(at)["evaluation-weekly"]["Difference"]
    positive = printed.index[printed.astype(float) > 0].tolist()
    sentences = [t for t in markdown if "daily-to-weekly difference" in t]
    if len(positive) == 1:
        assert sentences == [f"{positive[0]} shows the only positive daily-to-weekly "
                             f"difference ({printed[positive[0]]})."]
    else:
        assert sentences == []
    assert len(positive) == 1, "premise: the demo book has one positive difference"


def test_5j_states_one_tax_treatment_and_no_2022_figure_of_bitcoins_own(page):
    _, markdown, _ = page
    text = " ".join(markdown)
    # Since #625 the Notice carries its bulletin's date.
    assert text.count("the IRS treats bitcoin as property (Notice 2014-21, ") == 1
    assert "commodity classification" not in text
    assert "Its 2022 drawdown of" not in text
    assert "Bitcoin's own maximum drawdown is" in text, "premise: the bullet renders"
