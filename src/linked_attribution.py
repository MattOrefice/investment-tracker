"""Attribution over years: Brinson-Fachler and SAA-design effects, linked quarter by quarter.

attribution.brinson_fachler_period holds the weights at its window's start for the whole
window. Over a quarter that is what the portfolio held. Over five years it is not, and the
effects it gives do not sum to the return the portfolio made.

So a long window is cut at every date on which either side trades: each calendar
quarter-end, where the blended benchmark goes back to target (#383); each reset of the
simulated years, and the day the paper portfolio takes over from them (simulated_history);
and each day with a deposit or withdrawal. Between two cuts both sides are baskets that are
only held, so within one piece Brinson-Fachler is exact.

The pieces are then linked by Carino's method (D. Carino, "Combining Attribution Effects Over
Time", Journal of Performance Measurement, summer 1999). Compound returns do not add, so
neither do the pieces' effects; the method scales each piece's by the log return it is worth
per unit of active return. The linked effects sum exactly to the difference between the two
compound returns, or, per year, to the difference between the two annualized ones.

Read by the Performance page alone. No report section reads it: a locked quarter is one
piece, and is attributed by brinson_fachler_period as it always was.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

import pandas as pd

from src.attribution import brinson_fachler, brinson_fachler_period
from src.benchmarks import (_next_quarter_end, _quarter_anchor, blended_basket,
                            get_sleeve_benchmark_returns)
from src.prices import read_once
from src.simulated_history import SimulatedYears


@dataclass(frozen=True)
class Piece:
    """One stretch in which neither side trades: each sleeve's weight at the close of
    ``start`` and its return to the close of ``end``, for the portfolio without its cash
    (p) and the blended benchmark (b), and what the cash did to the portfolio's return."""

    start: str
    end: str
    w_p: "dict[str, float]"
    r_p: "dict[str, float]"
    w_b: "dict[str, float]"
    r_b: "dict[str, float]"
    cash_drag: float = 0.0

    @property
    def days(self) -> int:
        return (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days

    @property
    def benchmark(self) -> float:
        return sum(w * self.r_b[s] for s, w in self.w_b.items())

    @property
    def portfolio(self) -> float:
        return sum(w * self.r_p[s] for s, w in self.w_p.items()) + self.cash_drag


@dataclass(frozen=True)
class Pieces:
    """A window's pieces in order, with every price or benchmark that could not be read in
    any of them, as brinson_fachler_period records them."""

    pieces: "tuple[Piece, ...]"
    price_gaps: "tuple[tuple[str, str], ...]" = ()
    benchmark_gaps: "tuple[tuple[str, str, str], ...]" = ()
    no_benchmark_sleeves: "tuple[str, ...]" = ()

    @property
    def years(self) -> float:
        return sum(p.days for p in self.pieces) / 365.0


def _carino(r_a: float, r_b: float) -> float:
    """The log return one unit of active return is worth between ``r_a`` and ``r_b``."""
    if abs(r_a - r_b) < 1e-12:
        return 1.0 / (1.0 + r_a)
    return (math.log1p(r_a) - math.log1p(r_b)) / (r_a - r_b)


def link(effects: pd.DataFrame, r_a: "list[float]", r_b: "list[float]", years: float) -> pd.Series:
    """Each column of ``effects``, one row per piece, as one annual figure.

    Each row must sum to that piece's ``r_a`` less its ``r_b``. The result then sums to the
    annualized compound return of ``r_a`` less that of ``r_b``."""
    scaled = effects.mul([_carino(a, b) for a, b in zip(r_a, r_b)], axis=0).sum()
    annual = [math.prod(1.0 + r for r in side) ** (1.0 / years) - 1.0 for side in (r_a, r_b)]
    return scaled / (_carino(*annual) * years)


def _plus(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def cuts(start: str, end: str, years: "Optional[SimulatedYears]", flow_days: "list[str]") -> "list[str]":
    """The window's bounds and every date between them on which either side trades."""
    inside = {d for d in flow_days}
    if years is not None:
        inside |= {years.joins, *years.resets}
    quarter = _next_quarter_end(_quarter_anchor(date.fromisoformat(start)))
    while quarter.isoformat() < end:
        inside.add(quarter.isoformat())
        quarter = _next_quarter_end(quarter)
    return [start, *sorted(d for d in inside if start < d < end), end]


def attribution_pieces(start: str, end: str, *, account_id: int,
                       years: "Optional[SimulatedYears]" = None,
                       flow_days: "Optional[list[str]]" = None) -> Pieces:
    """``start`` to ``end`` cut into pieces, the portfolio's side of each from the simulated
    years up to the day the ledger starts and from the ledger after it."""
    targets = {sleeve: weight for sleeve, weight, _legs in blended_basket() if weight}
    bounds = cuts(start, end, years, flow_days or [])
    pieces, price_gaps, benchmark_gaps, without = [], [], [], set()

    def note(gaps: list) -> None:
        benchmark_gaps.extend(g for g in gaps if g not in benchmark_gaps and targets.get(g[0]))

    anchor, growth = None, pd.DataFrame()
    # The same funds are priced in every piece, so each is read once for them all.
    with read_once(_plus(bounds[0], -100), _plus(end, 10)):
        for a, b in zip(bounds, bounds[1:]):
            if _quarter_anchor(date.fromisoformat(a)) != anchor:
                anchor = _quarter_anchor(date.fromisoformat(a))
                stop = min(_next_quarter_end(anchor).isoformat(), end)
                growth = get_sleeve_benchmark_returns(anchor.isoformat(), stop)
                note(growth.attrs.get("benchmark_gaps", []))
            cash_drag = 0.0
            if years is not None and b <= years.joins:
                w_p, r_p = years.sleeves_over(a, b)
            else:
                held = brinson_fachler_period(a, b, account_id=account_id)
                note(held.attrs.get("benchmark_gaps", []))
                price_gaps += [g for g in held.attrs.get("price_gaps", []) if g not in price_gaps]
                without |= set(held.attrs.get("no_benchmark_sleeves", []))
                if held.empty:
                    continue
                w_p, r_p = (dict(zip(held["sleeve"], held[c])) for c in ("w_p", "r_p"))
                cash_drag = float(held.attrs.get("cash_drag", 0.0))
            # The benchmark has been held since its quarter began, so by a piece that starts
            # later its weights have drifted from target.
            at_start, at_end = (1.0 + growth.loc[pd.Timestamp(d)] for d in (a, b))
            priced = [s for s in targets if s in at_start and pd.notna(at_start[s]) and pd.notna(at_end[s])]
            lost = set(targets) - set(priced)
            w_p = {s: w for s, w in w_p.items() if s not in lost}
            measured = [s for s in priced if s in w_p]
            w_b = {s: targets[s] * float(at_start[s]) for s in measured}
            total_p, total_b = sum(w_p.values()), sum(w_b.values())
            pieces.append(Piece(
                a, b, {s: w / total_p for s, w in w_p.items()}, {s: r_p[s] for s in w_p},
                {s: w / total_b for s, w in w_b.items()},
                {s: float(at_end[s] / at_start[s] - 1.0) for s in measured}, cash_drag))
    return Pieces(tuple(pieces), tuple(price_gaps), tuple(benchmark_gaps), tuple(sorted(without)))


def _sleeves(pieces: Pieces) -> "list[str]":
    return list(dict.fromkeys(s for p in pieces.pieces for s in (*p.w_b, *p.w_p)))


def _annual(returns: "list[float]", years: float) -> float:
    return math.prod(1.0 + r for r in returns) ** (1.0 / years) - 1.0


def linked_brinson(pieces: Pieces, years: "Optional[float]" = None) -> pd.DataFrame:
    """The window's Brinson-Fachler effects, one row per sleeve, in brinson_fachler_period's
    columns: weights averaged over the window's days, returns and effects per year. The
    effects and ``attrs["cash_drag"]`` sum to ``attrs["r_p"]`` less ``attrs["r_b"]``, the two
    sides' returns. ``years`` is the window's own length unless given; 1 leaves its returns
    and effects cumulative, as a window of a year or less is reported."""
    rows, r_p, r_b = [], [], []
    for p in pieces.pieces:
        names = list(dict.fromkeys((*p.w_b, *p.w_p)))
        bf = brinson_fachler(p.w_p, p.w_b, {s: p.r_p.get(s, 0.0) for s in names},
                             {s: p.r_b.get(s, 0.0) for s in names}).set_index("sleeve")
        rows.append({**{("allocation_effect", s): v for s, v in bf["allocation_effect"].items()},
                     **{("selection_effect", s): v for s, v in bf["selection_effect"].items()},
                     ("cash_drag", ""): p.cash_drag})
        r_p.append(p.portfolio)
        r_b.append(p.benchmark)
    years = years or pieces.years
    linked = link(pd.DataFrame(rows).fillna(0.0), r_p, r_b, years)
    days = sum(p.days for p in pieces.pieces)
    out = []
    for s in _sleeves(pieces):
        allocation = float(linked.get(("allocation_effect", s), 0.0))
        selection = float(linked.get(("selection_effect", s), 0.0))
        out.append({
            "sleeve": s,
            "w_p": sum(p.w_p.get(s, 0.0) * p.days for p in pieces.pieces) / days,
            "w_b": sum(p.w_b.get(s, 0.0) * p.days for p in pieces.pieces) / days,
            "r_p": _annual([p.r_p.get(s, 0.0) for p in pieces.pieces], years),
            "r_b": _annual([p.r_b.get(s, 0.0) for p in pieces.pieces], years),
            "allocation_effect": allocation, "selection_effect": selection,
            "total_effect": allocation + selection})
    frame = pd.DataFrame(out)
    frame.attrs.update(
        cash_drag=float(linked[("cash_drag", "")]), r_p=_annual(r_p, years), r_b=_annual(r_b, years),
        price_gaps=list(pieces.price_gaps), benchmark_gaps=list(pieces.benchmark_gaps),
        no_benchmark_sleeves=list(pieces.no_benchmark_sleeves), pieces=len(pieces.pieces))
    return frame


def linked_design(pieces: Pieces, baseline: pd.Series,
                  years: "Optional[float]" = None) -> "dict[str, float]":
    """What each sleeve's place in the policy added over ``baseline``, a daily value series:
    in each piece its benchmark weight times its benchmark's return less the baseline's,
    linked. They sum to the blended benchmark's return less the baseline's. ``years`` is
    linked_brinson's."""
    r_n = [float(baseline.loc[pd.Timestamp(p.end)] / baseline.loc[pd.Timestamp(p.start)] - 1.0)
           for p in pieces.pieces]
    rows = [{s: w * (p.r_b[s] - n) for s, w in p.w_b.items()} for p, n in zip(pieces.pieces, r_n)]
    linked = link(pd.DataFrame(rows).fillna(0.0), [p.benchmark for p in pieces.pieces], r_n,
                  years or pieces.years)
    return {s: float(v) for s, v in linked.items()}


__all__ = ["Piece", "Pieces", "attribution_pieces", "cuts", "link", "linked_brinson",
           "linked_design"]
