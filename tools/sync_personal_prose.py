"""Bring the personal book's sleeve and fund texts to the seed's, in one step (December 2026).

The personal book's texts come from the seed (src/seed_securities.py, src/seed_saa.py), and
the app has no way to edit them. The seed writes a row only when it creates it, so a text
the seed changed later stays as it was in a book that already held the row: data/tracker.db,
which is gitignored and never travels with the repo. Seven steps used to patch sentences in
place, one change at a time, and kept missing some. This replaces them:

  * each fund in the seed that the book holds gets the seed's holding_rationale, unless a
    placeholder in the seed's text names what the book does not hold: an asset class, or a
    fund whose expense ratio is not on file. src/prose_figures.py raises on either, and
    Research renders every fund's text when it loads. Such a fund keeps the text it has, the
    run says which fund and what is missing, and goes on. A later run gives it the seed's
    text once the book holds the missing row (decided by the owner on December 28, 2026).
    The seed's IDHQ and AVIV texts print the fees of their benchmarks, IQLT and EFV, which
    a book without the four international sleeves has no row for;
  * each sleeve whose name is in the seed gets the seed's rationale;
  * a sleeve keeps its own text when the seed has no such sleeve, or when a placeholder in
    the seed's text names an asset class the book does not hold, which the text could not
    render (src/prose_figures.py raises on it). The seed's Emerging Markets text sizes the
    four international sleeves of a book that splits its developed region into four.
    In a kept text only the sleeve's own typed weight is replaced, with {{w:<sleeve name>}}:
    the one percentage in the text within two points of the sleeve's target, not part of a
    range ("10-15%") or an approximate or open figure ("~40%", "50%+"). A kept text that
    carries no such figure, or more than one, is refused, and nothing is written. One that
    already carries {{w:<sleeve name>}} is left as it is;
  * theses are not touched.

A sleeve's seed text that names a fee the book has no record of is refused, and nothing is
written: the page that renders it would raise, and no rule says what such a sleeve keeps.

It prints every text it changes and every fund and sleeve that keeps its own, and a second run
changes nothing. The writes are one transaction, and each UPDATE must match exactly one row
or the whole run is rolled back.

    python tools/sync_personal_prose.py                 # data/tracker.db
    python tools/sync_personal_prose.py <book.db>       # a scratch copy

It refuses the committed books, data/demo.db and the frozen test book. It is not a
bootstrap migration: bootstrap auto-runs a tools/migrate_*.py that exposes migrate_db,
before the seed has written the rows this reads. A fresh book needs none of it, since the
seed writes its current texts.
"""
from __future__ import annotations

import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(_TOOLS.parent))  # repo root, so `from src...` resolves

TRACKER_DB = _TOOLS.parent / "data" / "tracker.db"
# Books this refuses whatever it is handed: the committed ones.
_NEVER = (_TOOLS.parent / "data" / "demo.db",
          _TOOLS.parent / "tests" / "fixtures" / "frozen_book.db")

TOKEN = re.compile(r"\{\{(\w+)(?::([^}]*))?\}\}")
# The tokens that name asset classes (src/prose_figures.py), and how their names part.
_NAMING = ("w", "sum", "share", "scaled")
# A typed percentage: not the end of a range ("10-15%"), not approximate ("~40%"), not
# open ("50%+").
_FIGURE = re.compile(r"(?<![\d.~\-–])(\d+(?:\.\d+)?)%(?![\d+\-–])")
_WITHIN = 2.0     # points from the sleeve's target


class Refused(Exception):
    """The book cannot be brought to the seed as the rules say; nothing is written."""


def classes_named(text: str) -> "set[str]":
    """Every asset class a placeholder in ``text`` names."""
    names: "set[str]" = set()
    for kind, arg in TOKEN.findall(text or ""):
        if kind in _NAMING:
            names.update(n.strip() for n in re.split(r"[|+]", arg))
    return names


def fees_named(text: str) -> "set[str]":
    """Every fund whose expense ratio a placeholder in ``text`` prints ({{er:TICKER}})."""
    return {arg.strip() for kind, arg in TOKEN.findall(text or "") if kind == "er"}


def own_weight(name: str, text: str, target: float) -> "tuple[str, str] | None":
    """``text`` with the sleeve's own typed weight replaced by {{w:<name>}}, and the figure
    it replaced; None when the text already carries {{w:<name>}}. Refused when no typed
    percentage lies within two points of the target, or more than one does."""
    token = "{{w:%s}}" % name
    if token in text:
        return None
    near = [m for m in _FIGURE.finditer(text)
            if abs(float(m.group(1)) - target * 100) <= _WITHIN]
    if len(near) != 1:
        found = ", ".join(m.group(0) for m in near) or "none"
        raise Refused(f"{name} keeps its own text, and its own typed weight cannot be told: "
                      f"the percentages within {_WITHIN:g} points of its "
                      f"{target * 100:.1f}% target are {found}")
    m = near[0]
    return text[:m.start()] + token + text[m.end():], m.group(0)


def plan(con: sqlite3.Connection) -> "tuple[list[tuple], list[str]]":
    """(the writes, as (table, key, new text, what to print)), and the lines for what is
    left as it is."""
    from src.seed_saa import SUB_CLASSES
    from src.seed_securities import HOLDINGS

    writes: "list[tuple]" = []
    kept: "list[str]" = []
    problems: "list[str]" = []
    held = {r[0] for r in con.execute("SELECT name FROM asset_classes")}
    funds, fees = {}, set()
    for ticker, rationale, fee in con.execute(
            "SELECT ticker, holding_rationale, expense_ratio FROM securities"):
        funds[ticker] = rationale
        if fee is not None:
            fees.add(ticker)

    def lacking(text: str) -> "list[str]":
        """What ``text`` names that this book does not hold, so that the page could not
        render it: src/prose_figures.py raises on an asset class the book does not hold
        and on a fee it has no record of, and the page with it."""
        return (sorted(classes_named(text) - held)
                + [f"the expense ratio of {t}" for t in sorted(fees_named(text) - fees)])

    def renders(owner: str, text: str) -> bool:
        """Whether the page could render ``text``. A sleeve text it could not is a
        problem, refused below."""
        missing = lacking(text)
        if missing:
            problems.append(f"{owner}: the seed's text names {', '.join(missing)}, which "
                            "this book does not hold, so its page could not render it")
        return not missing

    for h in HOLDINGS:
        ticker, text = h["ticker"], h["holding_rationale"]
        if ticker not in funds:
            kept.append(f"fund {ticker}: not in this book")
        elif funds[ticker] == text:
            kept.append(f"fund {ticker}: the seed's text already")
        elif missing := lacking(text):
            kept.append(f"fund {ticker}: keeps its own text; the seed's names "
                        f"{', '.join(missing)}, which this book does not hold")
        else:
            writes.append(("securities", ticker, text, f"fund {ticker}: the seed's text"))

    sleeves = {name: (rationale or "", float(target or 0.0)) for name, rationale, target in
               con.execute("SELECT name, rationale, target_weight FROM asset_classes "
                           "WHERE parent_id IS NOT NULL")}
    seed = {s["name"]: s["rationale"] for s in SUB_CLASSES}
    for name, (text, target) in sleeves.items():
        if name in seed:
            missing = sorted(classes_named(seed[name]) - held)
            if not missing:
                if text == seed[name]:
                    kept.append(f"sleeve {name}: the seed's text already")
                elif renders(f"sleeve {name}", seed[name]):
                    writes.append(("asset_classes", name, seed[name],
                                   f"sleeve {name}: the seed's text"))
                continue
            why = ("the seed's text names " + ", ".join(missing)
                   + ", which this book does not hold")
        else:
            why = "the seed has no such sleeve"
        try:
            swapped = own_weight(name, text, target)
        except Refused as exc:
            problems.append(str(exc))
            continue
        if swapped is None:
            kept.append(f"sleeve {name}: keeps its own text ({why}); it carries "
                        "{{w:%s}} already" % name)
        else:
            new, figure = swapped
            writes.append(("asset_classes", name, new,
                           f"sleeve {name}: keeps its own text ({why}); its typed weight "
                           f"{figure} is now " + "{{w:%s}}" % name))
    if problems:
        raise Refused("; ".join(problems))
    return writes, kept


_UPDATE = {
    "securities": "UPDATE securities SET holding_rationale = ? WHERE ticker = ?",
    "asset_classes": "UPDATE asset_classes SET rationale = ? WHERE name = ? "
                     "AND parent_id IS NOT NULL",
}


def run(db_path: Path) -> int:
    """The sync against ``db_path``. 0 when the book is the seed's (written or already), 1
    when it is refused and nothing was written."""
    db_path = Path(db_path)
    if any(db_path.resolve() == p.resolve() for p in _NEVER):
        print(f"REFUSED: {db_path} is a committed book; this writes the personal one.")
        return 1
    if not db_path.is_file():
        print(f"REFUSED: {db_path} is not a file.")
        return 1
    print(f"Personal prose sync against {db_path.name}: the seed's sleeve and fund texts.")
    with closing(sqlite3.connect(db_path)) as con:
        try:
            writes, kept = plan(con)
        except Refused as exc:
            print(f"REFUSED: {exc}. Nothing was written.")
            return 1
        with con:
            for table, key, text, _said in writes:
                n = con.execute(_UPDATE[table], (text, key)).rowcount
                if n != 1:
                    raise RuntimeError(f"{table} {key!r}: the update matched {n} rows, "
                                       "not 1; nothing was written")
    for *_w, said in writes:
        print(f"  changed  {said}")
    for said in kept:
        print(f"  as it is {said}")
    funds = sum(1 for w in writes if w[0] == "securities")
    own = [k.split(":")[0].removeprefix("fund ") for k in kept
           if k.startswith("fund ") and "keeps its own text" in k]
    done = (f"{funds} fund text(s) and {len(writes) - funds} sleeve text(s) changed"
            if writes else "nothing changed")
    print(f"Done: {done}." + (f" Funds keeping their own text: {', '.join(own)}." if own else ""))
    return 0


def main(argv: "list[str] | None" = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 1:
        print("usage: python tools/sync_personal_prose.py [book.db]")
        return 2
    return run(Path(args[0]) if args else TRACKER_DB)


if __name__ == "__main__":
    raise SystemExit(main())
