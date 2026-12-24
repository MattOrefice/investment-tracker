"""The Household View as it renders on synthetic positions (December 2026).

It is a personal-mode page, so the suite had never rendered it, and nothing noticed that
it printed the made-up sample returns of data/seed/ under "Returns as reported by
Fidelity", counted "six of seven" accounts beside a tile that said six, and showed the
database's own codes ("no_exposure", "workplace_plan") to its reader.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.test_sell_plan import (  # noqa: F401  (bootstrapped_book is a fixture)
    SYNTHETIC_RESIDENCE, _personal_page, bootstrapped_book,
)

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "seed"


def _page(monkeypatch, tmp_path, book, returns: Path):
    from streamlit.testing.v1 import AppTest
    import src.household as household
    _personal_page(monkeypatch, book, tmp_path, SYNTHETIC_RESIDENCE)
    monkeypatch.setattr(household, "RETURNS_DIR", returns)
    at = AppTest.from_file(str(ROOT / "pages" / "13_Household_View.py"), default_timeout=120)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _said(at) -> str:
    return " ".join(str(e.value) for kind in (at.caption, at.markdown, at.info) for e in kind)


def test_without_a_returns_file_it_says_so_and_prints_no_made_up_figure(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    at = _page(monkeypatch, tmp_path, bootstrapped_book, tmp_path / "nothing_here")
    said = _said(at)
    assert "No returns are on file." in said
    assert "Fidelity reported" not in said and "The household returned" not in said
    assert not [d for d in at.dataframe if "1Y" in d.value.columns
                or "1Y Return" in d.value.columns]


def test_with_one_it_prints_that_files_figures_with_their_signs(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    returns = tmp_path / "private"
    returns.mkdir()
    for name in ("household_performance.csv", "household_benchmarks.csv"):
        shutil.copyfile(SAMPLES / name, returns / name)
    perf = returns / "household_performance.csv"
    text = perf.read_text(encoding="utf-8")
    assert "acct_01,TWR,1M,1.00," in text
    perf.write_text(text.replace("acct_01,TWR,1M,1.00,", "acct_01,TWR,1M,-3.10,"),
                    encoding="utf-8")
    at = _page(monkeypatch, tmp_path, bootstrapped_book, returns)
    table = next(d.value for d in at.dataframe if "1Y" in d.value.columns).set_index("Account")
    assert table.loc["Individual Taxable (Self-Directed)", "1M"] == "-3.10%"
    said = _said(at)
    assert "None on file for Traditional IRA." in said       # the one present and unreported
    assert "one year (2025-06-01 to 2026-05-31)" in said
    assert "The household returned +12.00% over the year: it trailed S&P 500" in said


def test_its_counts_are_counted_and_its_codes_are_words(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    at = _page(monkeypatch, tmp_path, bootstrapped_book, tmp_path / "nothing_here")
    accounts = next(m.value for m in at.metric if m.label == "Accounts")
    assert str(accounts) == "5"
    said = _said(at)
    assert "Advisor-managed: 4 of 5 accounts." in said and "of seven" not in said
    shown = " ".join(d.value.to_string() for d in at.dataframe)
    for code in ("no_exposure", "workplace_plan", "roth_ira", "traditional_ira", "external"):
        assert code not in shown, code
    for word in ("none held", "underweight", "Workplace plan", "Roth IRA", "Advisor", "Self"):
        assert word in shown, word


@pytest.mark.parametrize("name", ["household_performance.csv", "household_benchmarks.csv"])
def test_the_sample_files_say_they_are_samples(name):
    head = (SAMPLES / name).read_text(encoding="utf-8")[:700]
    assert "NOT real returns" in head.replace("\n# ", " ") and f"private/{name}" in head
