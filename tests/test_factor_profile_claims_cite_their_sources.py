"""The Factor Profile's residual-reading note and its controls note cite each
classification and universe claim to its owner's own dated document, and the typed Canada
weight is gone (#623, decided by the owner on October 16, 2026, by #608's and #614's rule).

The reading-order note said South Korea is developed to S&P and to FTSE but emerging to Ken
French, and that Canada is in the factor universe but out of MSCI EAFE, citing nothing. The
controls box said the tilt funds hold Canada "at ~11-13%" and that IQLT, IVLU and ISVL each
match the factor universe on both counts, citing nothing. Each claim now names its source:
  * S&P DJI's July 14, 2026 consultation, FTSE's classification as at April 7, 2026 and
    French's emerging-markets page, as the IDHQ note and the Developed sleeve's note cite them;
  * French's developed-markets country table for Canada in the factors and Korea out;
  * MSCI's factsheets as of September 30, 2026: EAFE "excluding the US and Canada", and the
    22 DM countries of IQLT's and IVLU's indexes, Canada among them and Korea not;
  * FTSE's Focused Value ground rules (v2.4, August 2026) for ISVL's universe, the FTSE
    Developed ex US ex Korea Small Cap Index, with FTSE's classification for Canada.
No fund factsheet giving the tilt funds' Canada weight was found, so the weight went, and the
claim that the tilt funds hold Canada went with it.

MIGRATED December 2026: a claim carries its document's number, and the page lists the nine
documents once (factors.intl_sources_list). Each was printed in full at every claim, and the
section had more citation than sentence. The number after a claim still names that claim's
own document.
"""
from __future__ import annotations

import re

import pytest

from src import factors

_DATE = re.compile(r"(January|February|March|April|May|June|July|August|September|October|"
                   r"November|December)( \d{1,2},)? 20\d\d")

READING_ORDER = [
    ("South Korea is developed to S&P", "_SP_CLASSIFICATION"),
    ("and to FTSE, which provides VEA's index", "_FTSE_CLASSIFICATION"),
    ("but emerging to Ken French", "_FRENCH_EMERGING_LIST"),
    ("Canada is in the factor universe", "_FRENCH_COUNTRY_TABLE"),
    ("but out of MSCI EAFE", "_MSCI_EAFE_FACTSHEET"),
]
CONTROLS = [
    ("include Canada and leave Korea out", "_FRENCH_COUNTRY_TABLE"),
    ("MSCI EAFE, the universe EFV and SCZ draw on, excludes Canada", "_MSCI_EAFE_FACTSHEET"),
    ("Canada among them and Korea not", "_MSCI_CONTROLS_FACTSHEETS"),
    ("FTSE Developed ex US ex Korea Small Cap Index", "_FTSE_FOCUSED_VALUE_RULES"),
    ("FTSE classes Canada as Developed", "_FTSE_CLASSIFICATION"),
]


def _number(source: str) -> str:
    """The bracketed number the page's list gives a document."""
    # The list says "Ken French's" where the held text, written for a sentence naming
    # him, says "his".
    doc = getattr(factors, source).replace("his", "Ken French's", 1) if (
        "FRENCH" in source) else getattr(factors, source)
    return f"[{factors._TILT_SOURCES.index(doc) + 1}]"


@pytest.mark.parametrize("name", sorted({s for _, s in READING_ORDER + CONTROLS}))
def test_each_source_names_its_date(name):
    assert _DATE.search(getattr(factors, name)), name


@pytest.mark.parametrize("claim, source", READING_ORDER)
def test_each_reading_order_claim_is_followed_by_its_source(claim, source):
    text = factors.intl_residual_reading_order()
    assert f"{claim} {_number(source)}" in text, claim


@pytest.mark.parametrize("claim, source", CONTROLS)
def test_each_controls_claim_is_followed_by_its_source(claim, source):
    text = factors.intl_controls_note()
    assert f"{claim} {_number(source)}" in text, claim


def test_the_list_numbers_every_document_once_and_every_number_used_is_on_it():
    lines = factors.intl_sources_list().split("\n")
    assert [ln.split(". ", 1)[0] for ln in lines] == [str(n) for n in range(1, len(lines) + 1)]
    assert len(set(factors._TILT_SOURCES)) == len(factors._TILT_SOURCES) == len(lines)
    for line, doc in zip(lines, factors._TILT_SOURCES):
        assert doc[1:] in line and _DATE.search(line), line
        assert "his " not in line, "a list entry has no sentence to say whose"
    notes = [factors.intl_residual_reading_order(), factors.intl_controls_note()]
    notes += [p for s in factors._INTL_TILT_SLEEVES
              for p in factors.build_intl_tilt_disclosure(s)]
    used = {int(n) for t in notes for n in re.findall(r"\[(\d+)\]", t)}
    assert used == set(range(1, len(lines) + 1)), "each document is cited, each number listed"


def test_the_typed_canada_weight_and_the_holding_claim_are_gone():
    text = factors.intl_controls_note()
    for gone in ("11–13", "11-13", "tilt funds hold", "in the tilt funds",
                 "the tilt funds do not share", "on both counts (Canada in, Korea out)"):
        assert gone not in text, gone
    assert "%" not in text, "a weight is typed in the controls note"
