"""tools/sync_personal_prose.py gives a personal book the seed's sleeve and fund texts, in one
step (December 2026).

It replaced seven steps that patched sentences one change at a time and kept missing some.
Every fund in the seed gets the seed's text, unless the page could not render it on the book:
then the fund keeps its own, the run says why and goes on, and a later run gives it the
seed's once the book holds what was missing. Every sleeve whose name is in the seed gets the
seed's, unless a placeholder in that text names an asset class the book does not hold. Such
a sleeve, and one the seed has no sleeve for, keeps its own text with its own typed weight
replaced by {{w:<sleeve>}}. Theses are not touched. A sleeve's seed text the page could not
render otherwise is refused, and nothing is written.

Every write here is to a synthetic book in a temporary directory. The sleeves are a book
whose developed region is one sleeve, as the seed's was before Phase 39 split it into four:
the seed has no International Developed, and its Emerging Markets text sizes the four.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import tools.sync_personal_prose as sync
from src.seed_saa import SUB_CLASSES
from src.seed_securities import HOLDINGS

ROOT = Path(__file__).resolve().parent.parent
SEED_FUND = {h["ticker"]: h["holding_rationale"] for h in HOLDINGS}
SEED_SLEEVE = {s["name"]: s["rationale"] for s in SUB_CLASSES}

# Its own weight, 8%, and figures the rule passes over: a range's end and an approximate
# figure near the 9.2% target (8-10%, ~9%), an open one (50%+), and one far from it (25%).
EM_OWN = ("The 8% weight respects the asymmetric risk: EM has had 50%+ drawdowns, China is "
          "25% of the index, and a reader might hold 8-10% or ~9% of the region.")
INTL_OWN = ("19% is overweight against home bias (10-15%) and under the global cap (~40%), "
            "a 30-50% discount notwithstanding.")
THESIS = "A thesis that types its weight, 16%, and is left as it is."
PARENTS = {"Equity": 0.80, "Income": 0.10, "Real Assets": 0.10, "Cash": 0.0}
SLEEVES = {  # name: (parent, target, the book's own text)
    "US Large Core": ("Equity", 0.17 / 0.98, "Core is the anchor at 16% of the book."),
    "Core Fixed Income": ("Income", 0.06 / 0.98, "6% in a growth book is thin."),
    "Emerging Markets": ("Equity", 0.09 / 0.98, EM_OWN),
    "International Developed": ("Equity", 0.20 / 0.98, INTL_OWN),
}
FUNDS = {  # ticker: (the book's own text, expense ratio)
    "VOO": ("VOO's own text.", 0.0003), "VGIT": ("VGIT's own text.", 0.0004),
    "SPY": (None, 0.000945), "IEF": (None, 0.0015), "OTHER": ("prose of its own", 0.001),
}


def _book(tmp_path: Path, funds=FUNDS, sleeves=SLEEVES, name: str = "book.db") -> Path:
    p = tmp_path / name
    with closing(sqlite3.connect(p)) as c:
        c.execute("CREATE TABLE securities (ticker TEXT PRIMARY KEY, holding_rationale TEXT, "
                  "expense_ratio REAL)")
        c.executemany("INSERT INTO securities VALUES (?, ?, ?)",
                      [(t, text, fee) for t, (text, fee) in funds.items()])
        c.execute("CREATE TABLE asset_classes (asset_class_id INTEGER PRIMARY KEY, name TEXT, "
                  "parent_id INTEGER, target_weight REAL, rationale TEXT)")
        ids = {}
        for name_, weight in PARENTS.items():
            ids[name_] = c.execute("INSERT INTO asset_classes (name, parent_id, target_weight, "
                                   "rationale) VALUES (?, NULL, ?, ?)",
                                   (name_, weight, f"{name_}, the parent")).lastrowid
        for name_, (parent, weight, text) in sleeves.items():
            c.execute("INSERT INTO asset_classes (name, parent_id, target_weight, rationale) "
                      "VALUES (?, ?, ?, ?)", (name_, ids[parent], weight, text))
        c.execute("CREATE TABLE theses (thesis_id INTEGER PRIMARY KEY, title TEXT, "
                  "macro_view TEXT, vehicle_rationale TEXT, view_summary TEXT)")
        c.execute("INSERT INTO theses VALUES (1, 'US Large Core — VOO', ?, ?, ?)",
                  (THESIS, THESIS, THESIS))
        c.commit()
    return p


def _texts(db: Path) -> "dict[str, str]":
    with closing(sqlite3.connect(db)) as c:
        out = {f"fund {t}": r for t, r in c.execute(
            "SELECT ticker, holding_rationale FROM securities")}
        out.update({f"sleeve {n}": r for n, r in c.execute(
            "SELECT name, rationale FROM asset_classes WHERE parent_id IS NOT NULL")})
        out.update({f"parent {n}": r for n, r in c.execute(
            "SELECT name, rationale FROM asset_classes WHERE parent_id IS NULL")})
        out.update({f"thesis {i} {col}": v for i, *cells in c.execute(
            "SELECT thesis_id, macro_view, vehicle_rationale, view_summary FROM theses")
            for col, v in zip(("macro_view", "vehicle_rationale", "view_summary"), cells)})
    return out


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_every_fund_and_sleeve_the_seed_has_gets_its_text(tmp_path, capsys):
    book = _book(tmp_path)
    before = _texts(book)
    assert sync.run(book) == 0
    out = capsys.readouterr().out
    after = _texts(book)

    assert after["fund VOO"] == SEED_FUND["VOO"] and after["fund VGIT"] == SEED_FUND["VGIT"]
    assert after["sleeve US Large Core"] == SEED_SLEEVE["US Large Core"]
    assert after["sleeve Core Fixed Income"] == SEED_SLEEVE["Core Fixed Income"]
    # The seed's Emerging Markets text names the four international sleeves: kept, with
    # only its own weight replaced. The seed has no International Developed: the same.
    assert after["sleeve Emerging Markets"] == EM_OWN.replace(
        "8%", "{{w:Emerging Markets}}", 1)
    assert after["sleeve International Developed"] == INTL_OWN.replace(
        "19%", "{{w:International Developed}}", 1)
    # Everything else is as it was: the funds the seed lacks, the parents, the theses.
    changed = {k for k in before if before[k] != after[k]}
    assert changed == {"fund VOO", "fund VGIT", "sleeve US Large Core",
                       "sleeve Core Fixed Income", "sleeve Emerging Markets",
                       "sleeve International Developed"}
    assert all(after[f"thesis 1 {c}"] == THESIS
               for c in ("macro_view", "vehicle_rationale", "view_summary"))

    assert "changed  fund VOO: the seed's text" in out
    assert ("changed  sleeve Emerging Markets: keeps its own text (the seed's text names "
            "International Core, International Large Value, International Quality, "
            "International Small Value, which this book does not hold); its typed weight 8% "
            "is now {{w:Emerging Markets}}") in out
    assert ("changed  sleeve International Developed: keeps its own text (the seed has no "
            "such sleeve); its typed weight 19% is now {{w:International Developed}}") in out
    assert "Done: 2 fund text(s) and 4 sleeve text(s) changed." in out


def test_a_second_run_changes_nothing(tmp_path, capsys):
    book = _book(tmp_path)
    assert sync.run(book) == 0
    once = _sha(book)
    capsys.readouterr()
    assert sync.run(book) == 0
    out = capsys.readouterr().out
    assert _sha(book) == once
    assert "Done: nothing changed." in out
    assert "carries {{w:Emerging Markets}} already" in out


def test_a_fund_whose_seed_text_could_not_render_keeps_its_own_and_the_run_goes_on(tmp_path,
                                                                                  capsys):
    """IDHQ's seed text prints IQLT's fee, and a book with no IQLT row could not render it:
    IDHQ keeps its own text, the run says why, and every other text is written (decided by
    the owner on December 28, 2026). It was refused, and nothing written."""
    funds = {**FUNDS, "IDHQ": ("IDHQ's own text.", 0.0029)}
    book = _book(tmp_path, funds)
    assert sync.run(book) == 0
    out = capsys.readouterr().out
    after = _texts(book)
    assert after["fund IDHQ"] == "IDHQ's own text."
    assert ("as it is fund IDHQ: keeps its own text; the seed's names the expense ratio of "
            "IQLT, which this book does not hold") in out
    assert "Funds keeping their own text: IDHQ." in out
    assert after["fund VOO"] == SEED_FUND["VOO"], "the run goes on"
    assert after["sleeve US Large Core"] == SEED_SLEEVE["US Large Core"]


def test_a_later_run_gives_the_fund_the_seeds_text_once_the_book_holds_the_row(tmp_path,
                                                                               capsys):
    funds = {**FUNDS, "IDHQ": ("IDHQ's own text.", 0.0029)}
    book = _book(tmp_path, funds)
    assert sync.run(book) == 0
    assert _texts(book)["fund IDHQ"] == "IDHQ's own text."
    with closing(sqlite3.connect(book)) as c:
        c.execute("INSERT INTO securities VALUES ('IQLT', NULL, 0.003)")
        c.commit()
    capsys.readouterr()
    assert sync.run(book) == 0
    assert _texts(book)["fund IDHQ"] == SEED_FUND["IDHQ"]
    assert "changed  fund IDHQ: the seed's text" in capsys.readouterr().out


def test_a_sleeve_whose_seed_text_names_a_fee_the_book_lacks_is_refused(tmp_path, capsys):
    """Sleeves have no such rule. International Quality's seed text prints IDHQ's fee, among
    others, and names only the US sleeves, which the book holds."""
    assert "{{er:IDHQ}}" in SEED_SLEEVE["International Quality"]
    us = {"US Large Quality": ("Equity", 0.15 / 0.98, "Quality's own text."),
          "US Large Value": ("Equity", 0.09 / 0.98, "Value's own text."),
          "US Small Cap": ("Equity", 0.08 / 0.98, "Small cap's own text."),
          "International Quality": ("Equity", 0.20 * 15 / 49 / 0.98, "Its own text, 6%.")}
    fees = {t: (None, 0.001) for t in ("VEA", "AVDV", "SPHQ", "AVUV")}
    book = _book(tmp_path, {**FUNDS, **fees}, {**SLEEVES, **us})
    sha = _sha(book)
    assert sync.run(book) == 1
    assert ("REFUSED: sleeve International Quality: the seed's text names the expense ratio of "
            "IDHQ, which this book does not hold, so its page could not render it. Nothing was "
            "written.") in capsys.readouterr().out
    assert _sha(book) == sha, "nothing is written, the funds' texts included"

    # The control: with IDHQ's fee on file, the sleeve takes the seed's text.
    ok = _book(tmp_path, {**FUNDS, **fees, "IDHQ": (None, 0.0029)}, {**SLEEVES, **us},
               name="ok.db")
    assert sync.run(ok) == 0
    assert _texts(ok)["sleeve International Quality"] == SEED_SLEEVE["International Quality"]


def test_the_premise_a_fee_the_book_lacks_raises_where_the_page_renders(tmp_path,
                                                                        monkeypatch):
    """Why such a fund keeps its own text, and such a sleeve is refused:
    src/prose_figures.py raises on it, and Research renders every fund's text when it loads."""
    from src.prose_figures import render
    from tests.conftest import point_at_frozen_book
    copy = point_at_frozen_book(monkeypatch, tmp_path)
    assert "{{er:IQLT}}" in SEED_FUND["IDHQ"]
    render(SEED_FUND["IDHQ"])            # the frozen book holds IQLT
    with closing(sqlite3.connect(copy)) as c:
        c.execute("DELETE FROM securities WHERE ticker = 'IQLT'")
        c.commit()
    with pytest.raises(KeyError, match="IQLT"):
        render(SEED_FUND["IDHQ"])


@pytest.mark.parametrize("own, found", [
    ("The 8% weight, and 9% at the most, respects the risk.", "8%, 9%"),
    ("The weight respects the asymmetric risk.", "none"),
])
def test_a_kept_text_whose_own_weight_cannot_be_told_is_refused(tmp_path, capsys, own, found):
    sleeves = {**SLEEVES, "Emerging Markets": ("Equity", 0.09 / 0.98, own)}
    book = _book(tmp_path, sleeves=sleeves)
    sha = _sha(book)
    assert sync.run(book) == 1
    out = capsys.readouterr().out
    assert ("Emerging Markets keeps its own text, and its own typed weight cannot be told: "
            f"the percentages within 2 points of its 9.2% target are {found}") in out
    assert _sha(book) == sha, "nothing is written, the funds' texts included"


def test_a_book_on_the_never_list_is_refused(tmp_path, monkeypatch, capsys):
    book = _book(tmp_path)
    sha = _sha(book)
    monkeypatch.setattr(sync, "_NEVER", (*sync._NEVER, book))
    assert sync.run(book) == 1
    assert "is a committed book" in capsys.readouterr().out
    assert _sha(book) == sha
    assert {p.resolve() for p in sync._NEVER} >= {
        (ROOT / "data" / "demo.db").resolve(),
        (ROOT / "tests" / "fixtures" / "frozen_book.db").resolve()}


def test_it_is_not_a_bootstrap_migration(capsys):
    """bootstrap.run_pending_migrations runs a tools/migrate_*.py that exposes migrate_db,
    before the seed writes the rows this reads."""
    assert not hasattr(sync, "migrate_db")
    assert not Path(sync.__file__).name.startswith("migrate_")
    assert sync.main(["a.db", "b.db"]) == 2
    assert "usage" in capsys.readouterr().out


def test_the_seven_steps_it_replaced_are_gone():
    left = [n for n in ("migrate_personal_vea_rationale", "migrate_personal_intl_rationales",
                        "migrate_personal_revisit_clause_bold",
                        "migrate_personal_missing_falsifiers",
                        "migrate_personal_vgit_jurisdiction", "migrate_vgit_state_exemption",
                        "migrate_outdated_claims")
            if (ROOT / "tools" / f"{n}.py").exists()]
    assert not left


def test_a_copy_is_written_and_not_its_source(tmp_path):
    """The scratch-copy run the owner makes before the real book: the source is untouched."""
    source = _book(tmp_path, name="source.db")
    sha = _sha(source)
    copy = tmp_path / "copy.db"
    shutil.copyfile(source, copy)
    assert sync.main([str(copy)]) == 0
    assert _sha(source) == sha and _sha(copy) != sha
