"""
Quarterly PDF report generator.

Primary renderer: WeasyPrint (Linux / Streamlit Cloud).
Windows fallback: xhtml2pdf (no GTK required).
Charts: Plotly + kaleido 1.5.0, which drives an installed Chrome or Chromium (#567).
"""
import base64
import io
import json
import logging
import threading
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

from src.asof import (
    ET,
    format_long_date,
    most_recent_reportable_quarter,
    quarter_staleness_note,
    today_et,
)
from src.attribution import benchmark_gap_notice, brinson_fachler_period, price_gap_notice
from src.cache import (
    SECTION_INPUTS,
    benchmark_construction_note,
    capture_quarter_snapshot,
    complete_quarter_inputs,
    filled_closes_note,
    gap_corrections_note,
    get_quarter_snapshot,
    input_corrections_note,
    inputs_restatement_note,
    lock_holds_note,
    lot_rebuild_note,
    policy_recorded_note,
    price_data_lock_note,
    restatement_note,
    style_box_withdrawn_note,
    is_quarter_complete,
    undated_durations_note,
    label_to_quarter_id,
    snapshot_price_context,
)
from src.asset_evaluation import fmt_corr
from src.benchmarks import blended_rule_note, get_custom_blended_series, get_sp500_series
from src.charts import correlation_bars
from src.config import IS_DEMO
from src.db import get_connection
from src.drip import distribution_gaps_for_holdings, drip_distribution_gap_notice
from src.sleeve_config import sleeve_holdings as _sleeve_holdings
from src.factors import (
    build_benchmark_methodology, build_benchmark_prose,
    em_disclosure,
    build_factor_methodology_notes, build_factor_prose,
    regress_fi_sleeve, run_benchmark_attribution_regression,
    run_sleeve_regressions, sig_marker,
)
from src.holdings import (
    get_current_market_value,
    get_external_cashflow_series,
    get_inception_date,
    get_portfolio_account_id,
    get_portfolio_value_series,
    get_sleeve_weights_on_date,
    UnpricedHoldingError,
)
from src.macro import FREDStillFetching, get_series, percentile
from src.positioning import get_effective_duration
from src.input_lock import ETF_METADATA, FF5_DEVELOPED_EXUS, FF5_US, HYG, UMD
from src.returns import period_return, twr_daily_linked
from src.shiller import CREDIT as CAPE_CREDIT
from src.shiller import current_cape, get_cape_series

from jinja2 import Environment, FileSystemLoader

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
_REPORTS_DIR  = Path(__file__).parent.parent / "data" / "reports"

_PALETTE = {
    "portfolio": "#2E4057",
    "sp500":     "#8C9AA6",
    "blended":   "#5C7A5C",
    "alloc":     "#5B7FA6",
    "selection": "#A67B5B",
}

# Phase 39 — the developed-international book, as four sleeves. Public so the
# pages that need a combined international figure sum THESE rather than each
# hardcoding the list. Every consumer resolves each name through a _require_*
# helper that raises on an unknown sleeve, so a later rename fails loudly here
# instead of silently dropping a leg from the total.
# Holding / benchmark ticker per sleeve, DERIVED from the DB so the maps describe
# whatever book this process is pointed at (9 sleeves personal, 12 demo) rather
# than freezing a taxonomy. Benchmark comes straight from asset_classes.
# benchmark_ticker; holdings from the securities table.
def sleeve_holding_ticker() -> dict[str, str]:
    """{sleeve: its funds, "VNQ / PDBC"}, for a sentence about the sleeve's own return.

    sleeve_holdings() leaves out a fund that is also a leg of its sleeve's benchmark, since
    the securities table cannot say whether such a ticker is held. The portfolio's trades
    can: Real Assets holds VNQ beside PDBC, and the report and the Benchmark Attribution
    page printed the two funds' return as PDBC's alone.
    """
    from src import policy
    with get_connection() as conn:
        traded = {r["ticker"] for r in conn.execute(
            "SELECT DISTINCT ticker FROM trades WHERE account_id = ?",
            (get_portfolio_account_id(),))}
    holds = {sleeve: set(tickers) for sleeve, tickers in _sleeve_holdings().items()}
    out: dict[str, list[str]] = {}
    for ticker, sleeve in policy.sleeve_of_ticker().items():
        if ticker in traded or ticker in holds.get(sleeve, ()):
            out.setdefault(sleeve, []).append(ticker)
    return {sleeve: " / ".join(tickers) for sleeve, tickers in out.items()}


def sleeve_bench_ticker() -> dict[str, str]:
    from src import policy
    return {r["name"]: r["benchmark_ticker"] for r in policy.sleeves()
            if r["benchmark_ticker"] is not None}


def _sleeve_driver_tickers(
    sleeve: str, hold_map: dict[str, str], bench_map: dict[str, str]
) -> Optional[tuple[str, str]]:
    """Resolve (holding ticker, benchmark ticker) for a selection-driver sentence, or
    ``None`` when EITHER is unmapped — the caller then SUPPRESSES the driver rather than
    emitting a dash or the sleeve name where a ticker belongs (PDF #7: the in-domain
    default that renders a plausible-looking value instead of announcing absence).

    A sleeve is absent from ``sleeve_holding_ticker()`` when no security mapped to it is a
    holding: none is mapped, or each is one of its own benchmark legs that the portfolio
    has never traded. Logs a warning; because a
    server log is invisible in a Cloud render, callers ALSO surface the omission in the
    report so a driver never silently vanishes.
    """
    holding = hold_map.get(sleeve)
    bench = bench_map.get(sleeve)
    if holding is None or bench is None:
        missing = " and ".join(
            name for name, val in (("holding", holding), ("benchmark", bench)) if val is None
        )
        logging.warning(
            "Selection driver suppressed for sleeve %r: no %s ticker mapped — "
            "no per-holding return sentence emitted.", sleeve, missing,
        )
        return None
    return holding, bench


def build_bf_cross_reference(
    bf_df: pd.DataFrame, n: int = 3, *, suppressed: Optional[list] = None
) -> list[dict]:
    """Top-n Brinson-Fachler selection effects for prose cross-reference.

    Ranked by selection_effect (portfolio-weighted, w_p * (r_p - r_b)) but
    reported as raw_diff = r_p - r_b, so prose built from this list reads
    "AVUV outperformed IWM by 768 bps" — the actual return differential
    matching the port_ret/bench_ret columns on the Brinson-Fachler attribution
    table, not the weight-scaled selection effect. Single source for both the
    PDF report and the Benchmark Attribution page so the two can't diverge.
    """
    if bf_df.empty:
        return []
    df = bf_df.copy()
    _no_bm = set(bf_df.attrs.get("no_benchmark_sleeves", []))
    if _no_bm:
        df = df[~df["sleeve"].isin(_no_bm)]
    df["raw_diff"] = df["r_p"] - df["r_b"]
    top = df.nlargest(n, "selection_effect")
    _hold, _bench = sleeve_holding_ticker(), sleeve_bench_ticker()
    out = []
    for _, row in top.iterrows():
        sleeve = row["sleeve"]
        tickers = _sleeve_driver_tickers(sleeve, _hold, _bench)
        if tickers is None:
            # No mapped holding/benchmark ticker — suppress rather than echo the sleeve
            # name into the ticker slot. Record it so the caller can surface the omission.
            if suppressed is not None:
                suppressed.append(sleeve)
            continue
        holding, bench = tickers
        out.append({
            "holding": holding,
            "bench":   bench,
            "sel_bps": row["raw_diff"] * 10_000,
        })
    return out


_PERIODS = ["1M", "3M", "YTD", "1Y", "SI"]


def _window_starts(inception: str, end_date: str) -> dict:
    """Each performance-table window's first day, capped at inception so a benchmark
    never extends into pre-portfolio history."""
    end_d, incep_d = date.fromisoformat(end_date), date.fromisoformat(inception)
    return {
        "SI":  inception,
        "1Y":  max(end_d - timedelta(days=365),  incep_d).isoformat(),
        "YTD": max(date(end_d.year - 1, 12, 31), incep_d).isoformat(),
        "3M":  max(end_d - timedelta(days=90),   incep_d).isoformat(),
        "1M":  max(end_d - timedelta(days=30),   incep_d).isoformat(),
    }


# The day #391's correction took effect: a benchmark window starting on a day with no
# close is measured from the last close before it, not the next one.
WINDOW_BASE_FIX_SINCE = date(2026, 9, 26)
_WINDOW_WORDS = {"1M": "1-month", "3M": "3-month", "YTD": "year-to-date",
                 "1Y": "1-year", "SI": "since-inception"}


def window_base_note(snap, inception: str, end_date: str) -> Optional[str]:
    """The cover line for a quarter lock taken before the blended benchmarks'
    quarterly rule whose performance table moved under #391's correction, or None.

    Such a report measures each Custom Blended row with a basket bought at its window's
    first day. When that day had no close (a weekend or market holiday), the basket was
    bought at the NEXT close, and the window left out that day's move. The days are
    found in the lock's own SPY closes, not a calendar. A lock under the quarterly rule
    reads one chained series and was never affected."""
    if not benchmark_construction_note(snap):
        return None
    adj = getattr(snap, "adj_close", None)
    if adj is None or "SPY" not in adj.columns:
        return None
    closes = sorted(d for d, v in adj["SPY"].items() if v == v)
    have = set(closes)

    def _long(d: date) -> str:
        return f"{d.strftime('%B')} {d.day}, {d.year}"

    parts = []
    for key, start in _window_starts(inception, end_date).items():
        day = date.fromisoformat(start)
        if day in have:
            continue
        before = [d for d in closes if d < day]
        after = [d for d in closes if d > day]
        if not before or not after:
            continue
        parts.append(f"The {_WINDOW_WORDS[key]} Custom Blended period began on {_long(day)}, "
                     f"a day with no close; its return was measured from the next close, "
                     f"{_long(after[0])}, and left out that day's move. It is now measured "
                     f"from the last close before the period, {_long(before[-1])}.")
    if not parts:
        return None
    on = WINDOW_BASE_FIX_SINCE
    return f"Restated {_long(on)} to correct an error. " + " ".join(parts)
_PERIOD_LABELS = {
    "1M": "1 Month", "3M": "3 Months",
    "YTD": "YTD", "1Y": "1 Year", "SI": "Since Inception",
}

REPORT_DISCLAIMER = (
    "This report documents the author's personal investment portfolio "
    "and is provided for informational and educational purposes only. "
    "Nothing in this report constitutes investment advice, a "
    "recommendation to buy or sell any security, or an offer to provide "
    "advisory services. Past performance does not predict future "
    "results, and all return figures are time-weighted historical "
    "calculations subject to data and methodology limitations. No "
    "fiduciary, advisory, or client relationship is created by accessing "
    "this report or the underlying analytics system. Price data sourced "
    "from public market data feeds; macro data from FRED; valuation data "
    f"from {CAPE_CREDIT}. Calculations are best-effort "
    "and may contain methodological simplifications."
)

# Demo-mode variant of REPORT_DISCLAIMER — mirrors the app's demo-banner wording
# (src/config.py: get_demo_banner_text) so a report generated from the public
# demo cannot be read as documenting a real account.
DEMO_REPORT_DISCLAIMER = (
    "This report documents a simulated paper-trade demo portfolio, "
    "illustrating the methodology of the author's personal investment "
    "analytics system, and is provided for informational and educational "
    "purposes only. Positions and trades are illustrative, not real "
    "holdings. Nothing in this report constitutes investment advice, a "
    "recommendation to buy or sell any security, or an offer to provide "
    "advisory services. Past performance does not predict future "
    "results, and all return figures are time-weighted historical "
    "calculations subject to data and methodology limitations. No "
    "fiduciary, advisory, or client relationship is created by accessing "
    "this report or the underlying analytics system. Price data sourced "
    "from public market data feeds; macro data from FRED; valuation data "
    f"from {CAPE_CREDIT}. Calculations are best-effort "
    "and may contain methodological simplifications."
)

REAL_ACCOUNT_LABEL = "Personal Brokerage Account"
DEMO_ACCOUNT_LABEL = "Demo Mode: Simulated Paper-Trade Portfolio"


def _account_label(is_demo: bool) -> str:
    """Cover-page account-status label, branched on mode so a demo-generated
    report is never labeled as a real personal account."""
    return DEMO_ACCOUNT_LABEL if is_demo else REAL_ACCOUNT_LABEL


def _report_disclaimer(is_demo: bool) -> str:
    """Legal disclaimer text, branched on mode to match _account_label."""
    return DEMO_REPORT_DISCLAIMER if is_demo else REPORT_DISCLAIMER


# ── PDF rendering ─────────────────────────────────────────────────────────────

def _strip_page_margin_boxes(html: str) -> str:
    """Remove @page margin-box rules (e.g. @bottom-center) that xhtml2pdf can't parse."""
    import re
    return re.sub(
        r'@(?:top|bottom|left|right)-(?:center|left|right|middle)\s*\{[^}]*\}',
        '',
        html,
        flags=re.DOTALL,
    )


def _render_pdf(html_content: str) -> bytes:
    """Try WeasyPrint (Linux/Cloud — full CSS support), fall back to xhtml2pdf (Windows)."""
    try:
        from weasyprint import HTML
    except (ImportError, OSError):
        HTML = None                      # Windows, where its GTK libraries are not installed
    if HTML is not None:
        try:
            result = HTML(string=html_content).write_pdf()
            if result:
                return result
        except Exception:
            # Logged: without it a page WeasyPrint cannot set reached the reader as "No PDF
            # renderer available", with nothing anywhere to say why.
            logging.exception("WeasyPrint could not render the report")

    # xhtml2pdf doesn't support @page margin boxes — strip them first
    try:
        from xhtml2pdf import pisa
        buf = io.BytesIO()
        pisa_result = pisa.CreatePDF(_strip_page_margin_boxes(html_content), dest=buf)
        if pisa_result.err:
            raise RuntimeError(f"xhtml2pdf reported errors (code {pisa_result.err})")
        return buf.getvalue()
    except ImportError as exc:
        raise RuntimeError(
            "No PDF renderer available. "
            "On Linux: install weasyprint + packages.txt system libs. "
            "On Windows: pip install xhtml2pdf"
        ) from exc


# ── Chart helpers ─────────────────────────────────────────────────────────────

# How long a chart export may take before its chart prints the placeholder (decided by
# the owner on October 28, 2026, #698): 60 s for the first export a process makes, 25 s
# for every later one. On GitHub's runner each of three CI runs' slowest export, 9.03 to
# 12.17 s, was the first its worker process made.
FIRST_EXPORT_WAIT_SECONDS = 60
EXPORT_WAIT_SECONDS = 25
_first_export_made = False
_first_export_lock = threading.Lock()


def _export_wait_seconds() -> int:
    """60 s for the first export this process makes, 25 s for every later one, whatever
    became of the first (#698)."""
    global _first_export_made
    with _first_export_lock:
        first, _first_export_made = not _first_export_made, True
    return FIRST_EXPORT_WAIT_SECONDS if first else EXPORT_WAIT_SECONDS


def _render_chart_to_png(fig: go.Figure, width: int = 700, height: int = 310) -> Optional[bytes]:
    """
    Render Plotly figure to PNG bytes via kaleido, waiting up to 60 s for the first
    export a process makes and 25 s for every later one (_export_wait_seconds, #698).
    Uses a daemon thread so a hanging export does not block PDF generation: the chart
    renders as a placeholder instead. The guard was written for kaleido 0.2.1, which
    hung on the owner's Windows machine. It stays with kaleido 1.5.0 (#567), which
    launches an installed Chrome or Chromium for each export: one that cannot be found
    or does not answer costs a placeholder, not the report.
    """
    result: list = [None]

    def _render() -> None:
        try:
            result[0] = pio.to_image(fig, format="png", width=width, height=height, scale=1.5)
        except Exception:
            logging.exception("kaleido chart render failed (width=%d, height=%d)", width, height)

    wait = _export_wait_seconds()
    t = threading.Thread(target=_render, daemon=True)
    t.start()
    t.join(timeout=wait)
    return result[0]


def _chart_b64(fig: Optional[go.Figure], width: int = 700, height: int = 310) -> Optional[str]:
    """Return base64-encoded PNG string for HTML embedding, or None."""
    if fig is None:
        return None
    raw = _render_chart_to_png(fig, width, height)
    return base64.b64encode(raw).decode() if raw else None


# ── Period / filename helpers ─────────────────────────────────────────────────

def _format_period_label(start_date: str, end_date: str) -> str:
    """'Q1 2026' for standard quarters, else 'Jan 1 to Mar 31, 2026'.

    Recognises both conventions:
      - Prior-quarter-end: Dec-31/2025 → Mar-31/2026 = Q1 2026  (preferred)
      - First-of-quarter:  Jan-1/2026  → Mar-31/2026 = Q1 2026  (legacy)
    """
    s = date.fromisoformat(start_date)
    e = date.fromisoformat(end_date)
    # Prior-quarter-end start convention (Dec31→Mar31, Mar31→Jun30, etc.)
    for (sm, sd), (em, ed), qname in [
        ((12, 31), (3, 31),  "Q1"),  # Dec31 prior year → Mar31
        ((3, 31),  (6, 30),  "Q2"),
        ((6, 30),  (9, 30),  "Q3"),
        ((9, 30),  (12, 31), "Q4"),
    ]:
        if (s.month, s.day) == (sm, sd) and (e.month, e.day) == (em, ed):
            yr = e.year  # Q1 spans two calendar years; use end year as the label
            if qname == "Q1" and e.year != s.year + 1:
                continue  # Dec-31 same year as Mar-31 would be wrong
            if qname != "Q1" and s.year != e.year:
                continue
            return f"{qname} {yr}"
    # First-of-quarter start convention (Jan-1, Apr-1, Jul-1, Oct-1) — legacy
    for (sm, sd), (em, ed), qname in [
        ((1, 1),  (3, 31),  "Q1"), ((4, 1),  (6, 30),  "Q2"),
        ((7, 1),  (9, 30),  "Q3"), ((10, 1), (12, 31), "Q4"),
    ]:
        if (s.month, s.day) == (sm, sd) and (e.month, e.day) == (em, ed) and s.year == e.year:
            return f"{qname} {s.year}"
    if s.year == e.year:
        return f"{s.strftime('%b')} {s.day} to {e.strftime('%b')} {e.day}, {e.year}"
    return f"{s.strftime('%b')} {s.day}, {s.year} to {e.strftime('%b')} {e.day}, {e.year}"


def _measured_from(start_date: str, end_date: str) -> str:
    """The date a report's returns are measured from: ``start_date``'s close, or for a
    quarter picked by its first day the close before it, as every quarter's is.

    July 1 to September 30 is labelled Q3 and served from Q3's lock, but was measured from
    July 1's close: a report titled "Q3 2026" that read 0.20% where the quarter's own
    report, from June 30's close, reads -0.53%.
    """
    if not label_to_quarter_id(_format_period_label(start_date, end_date)):
        return start_date
    end = date.fromisoformat(end_date)
    return (date(end.year, end.month - 2, 1) - timedelta(days=1)).isoformat()


def _format_filename(start_date: str, end_date: str, period_label: str) -> str:
    """Orefice_Portfolio_2026Q1.pdf or Orefice_Portfolio_20260101_to_20260331.pdf"""
    if " " in period_label and period_label.split()[0].startswith("Q"):
        q, yr = period_label.split()
        return f"Orefice_Portfolio_{yr}{q}.pdf"
    s = start_date.replace("-", "")
    e = end_date.replace("-", "")
    return f"Orefice_Portfolio_{s}_to_{e}.pdf"


# From the fourth quarter of 2026 a sleeve's tolerance band alone decides its drift status
# (decided by the owner on December 25, 2026), as it always has on the site's pages. Until
# then the report flagged a drift over 20% of the sleeve's own target too, so it could flag
# a sleeve the pages called within. A report of an earlier period keeps that rule: its
# statuses are locked.
BAND_ALONE_FROM = date(2026, 10, 1)


def _band_alone(end_date: str) -> bool:
    """Whether the report of a period ending on ``end_date`` reads drift by the band alone."""
    return date.fromisoformat(end_date) >= BAND_ALONE_FROM


def _drift_status(drift_bps: float, target_bps: float, band_bps: float = 200,
                  *, band_alone: bool = True) -> str:
    """Return 'Within' or 'Drift'.

    Drift is outside the sleeve's band: abs(drift_bps) > band_bps. band_bps defaults to 200
    (±2%) for sleeves < 10% target; pass 300 for sleeves ≥ 10%. Without ``band_alone``, the
    rule of the periods before BAND_ALONE_FROM, so is a drift over 20% of the target.
    """
    if target_bps == 0:
        return "Drift"
    within = abs(drift_bps) <= band_bps and (band_alone or abs(drift_bps / target_bps) <= 0.20)
    return "Within" if within else "Drift"


# ── Benchmark period return helper ────────────────────────────────────────────

def _bm_period_return(series: pd.Series, period: str) -> float:
    if len(series) < 2:
        return 0.0
    last_d = series.index[-1].date() if hasattr(series.index[-1], "date") else series.index[-1]
    if period == "SI":
        start_ts = series.index[0]
    elif period == "1Y":
        start_ts = pd.Timestamp(last_d - timedelta(days=365))
    elif period == "YTD":
        start_ts = pd.Timestamp(date(last_d.year, 1, 1))
    elif period == "3M":
        start_ts = pd.Timestamp(last_d - timedelta(days=90))
    elif period == "1M":
        start_ts = pd.Timestamp(last_d - timedelta(days=30))
    else:
        return 0.0
    s = series[series.index >= start_ts]
    return float(s.iloc[-1] / s.iloc[0] - 1) if len(s) >= 2 else 0.0


# ── NaN-safe formatting sinks ─────────────────────────────────────────────────
# A reference-benchmark price gap (see src/benchmarks.py) can carry a NaN
# sentinel through to a return value here — these render "—", never the
# literal string "nan%"/"nan bps".

def _fmt_p(p: float) -> str:
    from src.factors import fmt_p
    return fmt_p(p)


def _fmt_pct(v: float, decimals: int = 2) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"{v * 100:.{decimals}f}%"


def _fmt_bps(v: float) -> str:
    """v is already in bps units (pre-multiplied by 10,000)."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    sign = "+" if v >= 0 else ""
    return f"{sign}{v:.0f} bps"


# ── CAPE valuation regime — the label, one source ─────────────────────────────
# The executive summary REPORTS the regime label, from this one function. The Macro
# Context section drew an allocation stance per band; every stance went (#625 the
# elevated one, #627 the rest, decided by the owner on October 16, 2026), and that
# section keeps only its policy sentence. The labels stay. (The pre-#244 bug this block
# once guarded: the exec asserted "supporting the diversification rationale"
# unconditionally while Macro said "increase US equity exposure" below the 40th
# percentile, a same-PDF contradiction. With no stance there is nothing to contradict.)

# The label for a CAPE no percentile ranks, defined ONCE so the two paths that need it
# cannot drift apart. Its stance, "suggest maintaining SAA diversification", went (#627).
_CAPE_UNKNOWN = "Uncertain"


def _cape_regime_class(pct_int: int) -> str:
    """The band a CAPE percentile rank (0-100, rounded) falls in: >=80 elevated, >=60
    above_average, >=40 moderate, else below_average."""
    if pct_int >= 80:
        return "elevated"
    if pct_int >= 60:
        return "above_average"
    if pct_int >= 40:
        return "moderate"
    return "below_average"


# Each band's regime label. Their allocation stances went: the elevated one, "support the
# SAA's diversification across non-US equity and real asset sleeves" (#625), and the
# others, "support modest diversification away from US large-cap", "are consistent with
# the long-run average; no strong tilt signal" and "support increased US equity exposure
# relative to SAA targets" (#627).
_CAPE_REGIME_WORDS = {
    "elevated": "Elevated",
    "above_average": "Above-average",
    "moderate": "Moderate",
    "below_average": "Below-average",
}


def _cape_regime(pct_int: int) -> str:
    """Map a CAPE percentile rank (0-100, rounded) to its regime label.

    Bands: >=80 Elevated, >=60 Above-average, >=40 Moderate, else Below-average
    (_cape_regime_class). The label reports what the reading IS ("Elevated versus
    history"). No band carries an allocation stance (#625, #627).
    """
    return _CAPE_REGIME_WORDS[_cape_regime_class(pct_int)]


def not_computed_sentence(subject: str, exc: "BaseException | None", consequence: str, *,
                          reason: "str | None" = None, where: str = "this report") -> str:
    """ONE disclosure pattern for a figure the report could not compute (#248).

    States what could not be computed, why (the exception's type, following the
    Coverage-checks precedent: the message is diagnostic detail for the log), and what
    was done instead. It never instructs the reader. It is appended exactly where the
    missing sentence would have gone, so silence can no longer read as "nothing to
    say" when the truth is "the computation failed".

    ``reason`` replaces the type where the exception carries one written for a reader:
    holdings.UnpricedHoldingError names the holdings and dates (#639, #643). A result
    that carries its own reason and no exception passes ``exc`` as None: a sleeve
    regression not computed because a leg's prices could not be read (#647). ``where``
    is "this page" on a page that prints it."""
    return (f"{subject} could not be computed for {where} "
            f"({reason or type(exc).__name__}), so {consequence}.")


def _cape_reading_sentence(cape_val: float, cape_pct: float) -> str:
    """Executive-summary CAPE line: reports the reading and the derived regime label and
    draws NO allocation conclusion — that stance belongs to the Macro Context section.
    Reads naturally at both extremes ("Elevated versus history" at the 99th, "Below-average
    versus history" at the 20th). Always names the month the reading describes and the
    date it was read (#478 I06), so the stance never reads as current when its input
    is months old, and a reading taken before its month ended can be told from the
    month's own. That replaced a "(CAPE data through ...)" clause shown only when the
    series was stale."""
    from src.prose_helpers import label, percentile_ordinal
    from src.shiller import latest_reading, reading_label
    band = _cape_regime_class(int(round(cape_pct)))
    regime = label("cape_regime", band, _CAPE_REGIME_WORDS[band])
    sentence = (
        f"CAPE stands at {cape_val:.1f}x, in the {percentile_ordinal(cape_pct)} percentile: "
        f"{regime} versus history"
    )
    # Inside a quarter lock the reading is the quarter's last monthly observation by
    # design (#382). A lock taken before readings were dated holds no read date, and
    # its sentence says so instead of borrowing today's.
    from src.input_lock import CAPE, locked
    note = "the quarter's last monthly reading" if locked(CAPE) is not None else ""
    return f"{sentence} ({reading_label(latest_reading(), note)})."


def _versus_benchmark(alpha_bps: float, benchmark: str) -> str:
    """The summary's comparison with a benchmark: "outperforming the S&P 500 by 12 bps".
    The gap prints as a magnitude, so the verb is what carries its sign. A gap that
    rounds to 0 bps has no sign to carry: it read "outperforming ... by 0 bps" (#426),
    and reads "in line with" instead, with no figure."""
    from src.prose_helpers import label
    if f"{abs(alpha_bps):.0f}" == "0":              # the figure it would print
        return f"{label('versus_benchmark', 'in_line', 'in line with')} {benchmark}"
    verb = (label("versus_benchmark", "out", "outperforming") if alpha_bps > 0
            else label("versus_benchmark", "under", "underperforming"))
    return f"{verb} {benchmark} by {abs(alpha_bps):.0f} bps"


# ── Section builders ──────────────────────────────────────────────────────────

def _build_executive_summary(start_date: str, end_date: str) -> dict:
    # Portfolio and S&P 500 are loaded from inception so that the value series
    # is continuous and daily-linked TWR can be computed correctly.  Each is then
    # sliced to the report period start.  The custom blended benchmark is computed
    # fresh from start_date so it uses SAA target weights as of the period start
    # (buy-and-hold from inception drifts weights and produces a different result).
    # start_date is always a trading day (Dec-31 for Q1, Mar-31 for Q2, etc.) so
    # no holiday-bfill risk exists for the fresh blended series.
    acct = get_portfolio_account_id()   # scope every trade-derived read to the portfolio account
    inception = get_inception_date(account_id=acct)

    # A holding with no price on a date it was held: the return is not computed, and
    # the sentence saying why stands where it would have been (#639, #643).
    _unpriced: Optional[UnpricedHoldingError] = None
    try:
        pv_since_inception = get_portfolio_value_series(inception, end_date, account_id=acct)
    except UnpricedHoldingError as exc:
        _unpriced = exc
    # Displayed dollar value = true current MV (all shares incl DRIP × raw close).
    # The total-return series (pv, adj_close × non-DRIP) is used only for the TWR
    # below — the dollar figure must not come from the return series, which omits
    # the real DRIP shares' market worth.
    current_val = get_current_market_value(end_date)

    if _unpriced is None:
        pv = pv_since_inception[pv_since_inception.index >= pd.Timestamp(start_date)]
        # Real external flows (contributions/withdrawals), aligned to the period
        # slice — flows before the slice drop out; one on its first date is the
        # starting NAV. End-of-day netting inside twr_daily_linked.
        cf = get_external_cashflow_series(inception, end_date, account_id=acct).reindex(pv.index).fillna(0.0)
        portfolio_twr = twr_daily_linked(pv, cf) if len(pv) >= 2 else 0.0
    else:
        portfolio_twr = float("nan")

    sp_full   = get_sp500_series(inception, end_date)
    # Captured immediately off .attrs, before any further slicing — pandas
    # doesn't reliably propagate .attrs through arithmetic/indexing.
    sp_gaps   = sp_full.attrs.get("benchmark_gaps", [])
    sp_period = sp_full[sp_full.index >= pd.Timestamp(start_date)]
    sp_return = float(sp_period.iloc[-1] / sp_period.iloc[0] - 1) if len(sp_period) >= 2 else 0.0

    bl = get_custom_blended_series(start_date, end_date)
    bl_gaps = bl.attrs.get("benchmark_gaps", [])
    bl_return = float(bl.iloc[-1] / bl.iloc[0] - 1) if len(bl) >= 2 else 0.0

    alpha_sp_bps = (portfolio_twr - sp_return) * 10_000
    alpha_bl_bps = (portfolio_twr - bl_return) * 10_000

    top_contributor = top_detractor = None
    _all_positive = False
    _bf_price_gap_note = None
    _bf_benchmark_gap_note = None
    _drip_gap_note = None
    # THESE TWO SWALLOWS WERE THE SEVERE ONES, and the reason is structural rather than a
    # matter of degree: both blocks compute the MARKER'S OWN INPUT. A swallowed failure
    # here does not degrade a figure — it empties the channel the disclosure reads, so the
    # absence of a gap notice stops meaning "no gaps found" and starts meaning "either no
    # gaps, or the check never ran". The reader cannot tell, and silence reads as all-clear.
    _gap_check_failures: list[str] = []
    try:
        _drip_gaps = distribution_gaps_for_holdings(inception, end_date, account_id=acct)
        if _drip_gaps:
            _drip_gap_note = drip_distribution_gap_notice(_drip_gaps)
    except Exception as exc:
        logging.exception("DRIP distribution-gap check failed")
        _gap_check_failures.append(
            f"the distribution-gap check for holdings ({type(exc).__name__})"
        )
    try:
        bf_df = brinson_fachler_period(start_date, end_date, account_id=acct)
        if bf_df.attrs.get("price_gaps"):
            _bf_price_gap_note = price_gap_notice(bf_df.attrs["price_gaps"])
        if bf_df.attrs.get("benchmark_gaps"):
            _bf_benchmark_gap_note = benchmark_gap_notice(bf_df.attrs["benchmark_gaps"])
        if not bf_df.empty:
            best  = bf_df.loc[bf_df["total_effect"].idxmax()]
            worst = bf_df.loc[bf_df["total_effect"].idxmin()]
            top_contributor = (best["sleeve"],  best["total_effect"]  * 10_000)
            top_detractor   = (worst["sleeve"], worst["total_effect"] * 10_000)
            # Suppress detractor narrative when all sleeves are within noise threshold
            _all_positive = worst["total_effect"] * 10_000 > -5
    except Exception as exc:
        logging.exception("Executive-summary attribution gap checks failed")
        _gap_check_failures.append(
            f"the price- and benchmark-gap checks for attribution ({type(exc).__name__})"
        )

    cape_val = cape_pct = None
    _cape_failure: Optional[str] = None
    from src.input_lock import InputPending
    try:
        cape_val = current_cape()
        cape_pct = percentile(get_cape_series(), cape_val)
    except InputPending as exc:
        cape_val = cape_pct = None
        # exc.through is the latest month with a reading made after it ended (#478
        # I06): the quarter's last month may be on file as a reading taken mid-month.
        _through = (f"the latest such reading on file is for "
                    f"{date.fromisoformat(exc.through).strftime('%B %Y')}"
                    if exc.through else "no such reading is on file")
        _cape_failure = (f"CAPE for the quarter's last month is not yet on file as a "
                         f"reading made after the month ended ({_through}); the reading "
                         f"locks when it is.")
    except Exception as exc:
        logging.exception("Executive-summary CAPE reading failed")
        cape_val = cape_pct = None
        _cape_failure = not_computed_sentence(
            "The CAPE valuation reading", exc,
            "this summary states no valuation regime")

    period_label = _format_period_label(start_date, end_date)
    # "in Q3 2026", but "from May 1, 2025 to Dec 22, 2026".
    when = f"in {period_label}" if label_to_quarter_id(period_label) else f"from {period_label}"

    # A reference-benchmark gap (see src/benchmarks.py) can NaN-sentinel
    # alpha_sp_bps/alpha_bl_bps — "outperforming/underperforming by nan bps"
    # is never a sentence to construct, so each half degrades independently
    # to an explicit unavailable clause instead.
    sp_phrase = (
        _versus_benchmark(alpha_sp_bps, "the S&P 500")
        if not np.isnan(alpha_sp_bps)
        else "the S&P 500 comparison unavailable this period (benchmark data gap)"
    )
    bl_phrase = (
        _versus_benchmark(alpha_bl_bps, "the custom blended benchmark")
        if not np.isnan(alpha_bl_bps)
        else "the custom blended benchmark comparison unavailable this period (benchmark data gap)"
    )

    if _unpriced is not None:
        narrative = [not_computed_sentence(
            f"The portfolio's return {when}", _unpriced,
            "this summary states no portfolio return and no comparison with a benchmark",
            reason=_unpriced.reason)]
    else:
        narrative = [
            f"Portfolio returned {portfolio_twr*100:.2f}% {when}, "
            f"{sp_phrase} and {bl_phrase}.",
        ]
    if sp_gaps or bl_gaps:
        narrative.append(benchmark_gap_notice(sp_gaps + bl_gaps))
    if top_contributor and top_contributor[1] >= 5:
        narrative.append(
            f"Top contributor: {top_contributor[0]} ({top_contributor[1]:+.0f} bps total effect)."
        )
    if _all_positive and top_contributor:
        narrative.append(
            "All sleeves contributed positively or were within ±5 bps of the neutral line."
        )
    elif top_detractor and (not top_contributor or top_detractor[0] != top_contributor[0]):
        narrative.append(
            f"Top detractor: {top_detractor[0]} ({top_detractor[1]:+.0f} bps total effect)."
        )
    if cape_val is not None and cape_pct is not None:
        # Reports the regime; the allocation stance is drawn once, in the Macro section.
        narrative.append(_cape_reading_sentence(cape_val, cape_pct))
    elif _cape_failure:
        narrative.append(_cape_failure)
    if _bf_price_gap_note:
        narrative.append(_bf_price_gap_note)
    if _bf_benchmark_gap_note:
        narrative.append(_bf_benchmark_gap_note)
    if _drip_gap_note:
        narrative.append(_drip_gap_note)
    if _gap_check_failures:
        # Stated where the notices it replaces would have appeared, and phrased as what
        # the reader must NOT conclude — the honest content of a check that did not run.
        # Plain text: the PDF's HTML is autoescaped, so markdown's "**" printed as
        # literal asterisks around the lead (#426).
        narrative.append(
            "Coverage checks incomplete: " + "; ".join(_gap_check_failures)
            + " did not complete. Any data gaps they would have listed are therefore not "
            "listed above, and the absence of a gap notice is not evidence that no gaps "
            "exist."
        )

    end = date.fromisoformat(end_date)
    formatted_end_date = f"{end.strftime('%B')} {end.day}, {end.year}"

    return {
        "period_label":         period_label,
        "portfolio_return_pct": _fmt_pct(portfolio_twr),
        "sp500_return_pct":     _fmt_pct(sp_return),
        "blended_return_pct":   _fmt_pct(bl_return),
        # Neutralized to 0.0 for the NaN case so the template's sign-based CSS
        # class (positive/negative) doesn't evaluate against a nan; the
        # displayed text itself is the NaN-safe alpha_*_str below.
        "alpha_sp_bps":         0.0 if np.isnan(alpha_sp_bps) else alpha_sp_bps,
        "alpha_bl_bps":         0.0 if np.isnan(alpha_bl_bps) else alpha_bl_bps,
        "alpha_sp_str":         _fmt_bps(alpha_sp_bps),
        "alpha_bl_str":         _fmt_bps(alpha_bl_bps),
        "current_value":        f"${current_val:,.0f}",
        "end_date":             formatted_end_date,
        "narrative":            narrative,
    }


def _build_holdings_chart(sleeves: list, actuals: list, targets: list) -> go.Figure:
    """Pure figure construction — no DB, no rendering. Testable in isolation."""
    fig = go.Figure()
    fig.add_trace(go.Bar(
        name="Actual", y=sleeves, x=actuals, orientation="h",
        marker_color=_PALETTE["portfolio"],
    ))
    fig.add_trace(go.Bar(
        name="Target", y=sleeves, x=targets, orientation="h",
        marker_color=_PALETTE["sp500"], opacity=0.65,
    ))
    fig.update_layout(
        barmode="overlay",
        xaxis_title="Weight (%)", yaxis_title=None,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(l=180, r=20, t=40, b=30), height=330,
        plot_bgcolor="white", paper_bgcolor="white",
        font=dict(family="sans-serif", size=9, color="#333"),
        xaxis=dict(gridcolor="#E8E8E8"),
        yaxis=dict(tickmode="array", tickvals=sleeves, ticktext=sleeves),
    )
    return fig


def _build_holdings_section(end_date: str) -> dict:
    sw = get_sleeve_weights_on_date(end_date)
    if sw.empty:
        return {"rows": [], "chart_b64": None}

    # The book's bands, or the lock's inside a quarter lock that holds them (#525).
    from src import policy
    band_map = {r["name"]: r["tolerance_band"] * 10_000 for r in policy.sleeves()}

    rows = []
    for sleeve, row in sw.iterrows():
        drift       = row["Drift"]
        drift_bps   = drift * 10_000
        target_bps  = row["Target Weight"] * 10_000
        band_bps    = band_map.get(sleeve, 200)
        status      = _drift_status(drift_bps, target_bps, band_bps,
                                    band_alone=_band_alone(end_date))
        rows.append({
            "sleeve":        sleeve,
            "market_value":  f"${row['Market Value']:,.0f}",
            "actual_weight": f"{row['Actual Weight']*100:.1f}%",
            "target_weight": f"{row['Target Weight']*100:.1f}%",
            "drift_bps":     f"{drift_bps:+.0f} bps",
            "status":        status,
            "status_class":  "status-within" if status == "Within" else "status-drift",
        })

    # Phase 38a — operational cash shown separately: untargeted SPAXX float,
    # weighted as a share of TOTAL (the strategic sleeves above are ex-cash).
    cash_mv = sw.attrs.get("cash_mv", 0.0)
    if cash_mv > 0:
        rows.append({
            "sleeve":        "Cash / SPAXX (operational)",
            "market_value":  f"${cash_mv:,.0f}",
            "actual_weight": f"{sw.attrs.get('cash_weight_of_total', 0.0)*100:.1f}% of total",
            "target_weight": "—",
            "drift_bps":     "—",
            "status":        "Operational",
            "status_class":  "status-within",
        })

    sleeves = sw.index.tolist()
    actuals = (sw["Actual Weight"] * 100).tolist()
    targets = (sw["Target Weight"] * 100).tolist()
    fig = _build_holdings_chart(sleeves, actuals, targets)
    return {"rows": rows, "chart_b64": _chart_b64(fig, 700, 330)}


def _build_cumulative_chart(
    pv_pct: pd.Series, sp_pct: pd.Series, bl_pct: pd.Series
) -> go.Figure:
    """Pure cumulative-return figure. Raises ValueError on empty input."""
    if pv_pct.empty:
        raise ValueError("pv_pct is empty — cannot build cumulative return chart")
    all_vals = np.concatenate([pv_pct.values, sp_pct.values, bl_pct.values])
    tick_min = int(np.nanmin(all_vals) // 10) * 10
    tick_max = int(np.nanmax(all_vals) // 10 + 1) * 10
    tick_vals = list(range(tick_min, tick_max + 1, 10))
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=pv_pct.index, y=pv_pct, name="Portfolio",
        line=dict(color=_PALETTE["portfolio"], width=2),
    ))
    fig.add_trace(go.Scatter(
        x=sp_pct.index, y=sp_pct, name="S&P 500",
        line=dict(color=_PALETTE["sp500"], width=1.5, dash="dot"),
    ))
    fig.add_trace(go.Scatter(
        x=bl_pct.index, y=bl_pct, name="Custom Blended",
        line=dict(color=_PALETTE["blended"], width=1.5, dash="dash"),
    ))
    fig.update_layout(
        yaxis_title="Cumulative Return (%)", xaxis_title=None,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        # The bottom margin holds the dates: at 0 the chart printed without any.
        margin=dict(l=60, r=16, t=40, b=30), height=290,
        plot_bgcolor="white", paper_bgcolor="white",
        font=dict(family="sans-serif", size=10, color="#333"),
        yaxis=dict(gridcolor="#E8E8E8", zeroline=True, zerolinecolor="#CCC",
                   tickmode="array", tickvals=tick_vals,
                   ticktext=[f"{v}%" for v in tick_vals]),
        xaxis=dict(gridcolor="#E8E8E8"),
    )
    return fig


def _build_performance_section(start_date: str, end_date: str) -> dict:
    inception = get_inception_date(account_id=get_portfolio_account_id())
    try:
        pv = get_portfolio_value_series(inception, end_date, account_id=get_portfolio_account_id())
    except UnpricedHoldingError as exc:
        # In place of the table and the chart (#639, #643).
        return {"period_rows": [], "chart_b64": None, "benchmark_gaps": [],
                "not_computed": not_computed_sentence(
                    "The portfolio's period returns and cumulative return", exc,
                    "no period return table or cumulative return chart is shown",
                    reason=exc.reason)}
    if pv.empty or float(pv.max()) == 0.0:
        return {"period_rows": [], "chart_b64": None, "benchmark_gaps": []}

    cf        = get_external_cashflow_series(inception, end_date, account_id=get_portfolio_account_id()).reindex(pv.index).fillna(0.0)
    start_val = float(pv.iloc[0])
    sp_raw = get_sp500_series(inception, end_date)
    bl_raw = get_custom_blended_series(inception, end_date)
    # Captured before the *start_val multiply — see _build_executive_summary.
    sp_gaps = sp_raw.attrs.get("benchmark_gaps", [])
    bl_gaps = bl_raw.attrs.get("benchmark_gaps", [])
    sp = sp_raw * start_val
    bl = bl_raw * start_val

    def _bl_period_return(period: str) -> float:
        # Fresh blended series per period so weights reset at the period start
        # (no 7-month inception drift). Capped at inception for 1Y/SI so we
        # never extend the benchmark into pre-portfolio history.
        ps = _window_starts(inception, end_date).get(period, inception)
        s = get_custom_blended_series(ps, end_date)
        return float(s.iloc[-1] / s.iloc[0] - 1) if len(s) >= 2 else 0.0

    period_rows = []
    for p in _PERIODS:
        pr = period_return("daily", pv, cf, p)
        sr = _bm_period_return(sp, p)
        br = _bl_period_return(p)
        period_rows.append({
            "period":    _PERIOD_LABELS[p],
            "portfolio": f"{pr*100:.2f}%",
            "sp500":     _fmt_pct(sr),
            "blended":   _fmt_pct(br),
            "vs_sp":     _fmt_bps((pr-sr)*10000),
            "vs_bl":     _fmt_bps((pr-br)*10000),
        })

    pv_norm = pv / float(pv.iloc[0])
    sp_norm = sp / float(sp.iloc[0])
    bl_norm = bl / float(bl.iloc[0])

    pv_pct = (pv_norm - 1) * 100
    sp_pct = (sp_norm - 1) * 100
    bl_pct = (bl_norm - 1) * 100

    fig = _build_cumulative_chart(pv_pct, sp_pct, bl_pct)
    _benchmark_gaps = [
        {"sleeve": s, "ticker": t, "date": d} for s, t, d in sp_gaps + bl_gaps
    ]
    return {
        "period_rows":     period_rows,
        "chart_b64":       _chart_b64(fig, 700, 290),
        "benchmark_gaps":  _benchmark_gaps,
    }


def _build_attribution_section(start_date: str, end_date: str) -> dict:
    # DISPOSITION, because one sentence covered two states. Both the failure exit and
    # the genuinely-empty exit end with rows == [], and the template gated on
    # `attr.rows`, so a reader met "No attribution data available for this period"
    # whether the quarter had no trades or the computation raised. Those are not the
    # same fact and a kept document cannot let the reader guess which.
    #
    # The totals below are DEAD on both non-computed exits — the template gates the
    # table body out, verified by an in-memory render — but they stay explicit rather
    # than becoming None so a future template change cannot interpolate a null.
    _empty = {
        "rows": [], "chart_b64": None,
        "total_alloc": "+0.0", "total_sel": "+0.0", "total_total": "+0.0",
        "sel_commentary": [], "alloc_commentary": None,
        "suppressed_drivers": [],
        "price_gaps": [],
        "benchmark_gaps": [],
        "disposition": "failed",       # the only exit that used this dict unmodified
        "failure_reason": None,
    }
    try:
        bf_df = brinson_fachler_period(start_date, end_date, account_id=get_portfolio_account_id())
    except Exception as exc:
        # The reason is what the disposition field exists to carry. Swallowing it here
        # left the section unable to say anything except that data was "unavailable".
        logging.exception("Attribution section failed")
        return {**_empty, "disposition": "failed",
                "failure_reason": f"{type(exc).__name__}: {exc}"}
    _price_gaps = [
        {"ticker": t, "date": d} for t, d in bf_df.attrs.get("price_gaps", [])
    ]
    _benchmark_gaps = [
        {"sleeve": s, "ticker": t, "date": d}
        for s, t, d in bf_df.attrs.get("benchmark_gaps", [])
    ]
    if bf_df.empty:
        # Computed successfully and found nothing to attribute — a fact about the
        # quarter, not about the software.
        return {
            **_empty,
            "disposition": "no_rows",
            "failure_reason": None,
            "price_gaps": _price_gaps,
            "benchmark_gaps": _benchmark_gaps,
        }

    bf_sorted = bf_df.sort_values("total_effect", ascending=True)
    sleeve_labels = bf_sorted["sleeve"].tolist()

    fig = go.Figure()
    fig.add_trace(go.Bar(
        name="Allocation",
        y=sleeve_labels,
        x=(bf_sorted["allocation_effect"] * 10_000).tolist(),
        orientation="h", marker_color=_PALETTE["alloc"],
    ))
    fig.add_trace(go.Bar(
        name="Selection",
        y=sleeve_labels,
        x=(bf_sorted["selection_effect"] * 10_000).tolist(),
        orientation="h", marker_color=_PALETTE["selection"],
    ))
    fig.update_layout(
        barmode="stack", xaxis_title="Basis Points", yaxis_title=None,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(l=180, r=20, t=40, b=30), height=320,
        plot_bgcolor="white", paper_bgcolor="white",
        font=dict(family="sans-serif", size=9, color="#333"),
        xaxis=dict(
            gridcolor="#E8E8E8", zeroline=True, zerolinecolor="#888",
            dtick=50, tickformat="+.0f",
        ),
        yaxis=dict(
            tickmode="array",
            tickvals=sleeve_labels,
            ticktext=sleeve_labels,
        ),
    )

    # Sleeves with no real benchmark (w_b == 0, e.g. an unmapped ticker's
    # "Unknown" bucket): the r_b value is a placeholder that cancels in the
    # math — print N/A, not a fake 0.00%.
    _no_bm = set(bf_df.attrs.get("no_benchmark_sleeves", []))
    rows = []
    for _, row in bf_df.sort_values("total_effect", ascending=False).iterrows():
        rows.append({
            "sleeve":    row["sleeve"],
            "port_wt":   f"{row['w_p']*100:.1f}%",
            "bench_wt":  f"{row['w_b']*100:.1f}%",
            "port_ret":  f"{row['r_p']*100:.2f}%",
            "bench_ret": "N/A" if row["sleeve"] in _no_bm else f"{row['r_b']*100:.2f}%",
            "alloc":     f"{row['allocation_effect']*10000:+.1f}",
            "sel":       f"{row['selection_effect']*10000:+.1f}",
            "total":     f"{row['total_effect']*10000:+.1f}",
        })

    # Sleeves with no real benchmark are excluded from the prose rankings below
    # (not just N/A-labeled like the table above): a comparative sentence
    # ("returned X% vs benchmark Y%") is unconstructible without a real r_b,
    # and the sleeve's selection effect is placeholder-derived (r_b == 0.0).
    _bf_ranked = bf_df[~bf_df["sleeve"].isin(_no_bm)] if _no_bm else bf_df

    # Top 3 selection effect drivers (by absolute value)
    sel_commentary = []
    sel_sorted = _bf_ranked.reindex(
        _bf_ranked["selection_effect"].abs().sort_values(ascending=False).index
    ).head(3)
    _hold_map, _bench_map = sleeve_holding_ticker(), sleeve_bench_ticker()
    _sel_suppressed: list[str] = []
    for _, r in sel_sorted.iterrows():
        sleeve  = r["sleeve"]
        tickers = _sleeve_driver_tickers(sleeve, _hold_map, _bench_map)
        if tickers is None:
            # No mapped ticker for the subject — suppress the sentence (a driver claim
            # about an unnamed holding is a sentence with no subject) and surface it below.
            _sel_suppressed.append(sleeve)
            continue
        port_t, bench_t = tickers
        sel_bps  = r["selection_effect"] * 10_000
        sel_commentary.append(
            f"{sleeve}: {port_t} returned {r['r_p']*100:.1f}% "
            f"vs {r['r_b']*100:.1f}% for its benchmark, {bench_t}: "
            f"{sel_bps:+.0f} bps of selection effect"
        )

    # Top allocation effect driver (only if >15 bps absolute)
    alloc_commentary = None
    top_alloc = (
        _bf_ranked.loc[_bf_ranked["allocation_effect"].abs().idxmax()]
        if not _bf_ranked.empty else None
    )
    if top_alloc is not None and abs(top_alloc["allocation_effect"]) * 10_000 > 15:
        from src.prose_helpers import label
        sleeve    = top_alloc["sleeve"]
        direction = "overweight" if top_alloc["w_p"] > top_alloc["w_b"] else "underweight"
        direction = label("allocation_weight", direction, direction)
        alloc_commentary = (
            f"{sleeve}: {direction} vs benchmark "
            f"({top_alloc['w_p']*100:.1f}% vs {top_alloc['w_b']*100:.1f}%), "
            f"contributing {top_alloc['allocation_effect']*10_000:+.0f} bps allocation effect"
        )

    return {
        "rows":             rows,
        "chart_b64":        _chart_b64(fig, 700, 320),
        "total_alloc":      f"{bf_df['allocation_effect'].sum()*10000:+.1f}",
        "total_sel":        f"{bf_df['selection_effect'].sum()*10000:+.1f}",
        "total_total":      f"{bf_df['total_effect'].sum()*10000:+.1f}",
        "sel_commentary":   sel_commentary,
        "alloc_commentary": alloc_commentary,
        "suppressed_drivers": _sel_suppressed,
        # Phase 38b-2 — operational cash drag, broken out so the ex-cash strategic
        # attribution reconciles to the actual (incl-cash) total active return.
        "cash_drag_bps":    f"{bf_df.attrs.get('cash_drag', 0.0)*10000:+.1f}",
        "price_gaps":       _price_gaps,
        "benchmark_gaps":   _benchmark_gaps,
        "disposition":      "computed",
        "failure_reason":   None,
    }


def _build_factor_section(end_date: str) -> Optional[dict]:
    """
    Run per-sleeve FF5 regressions from inception through end_date and format for
    the template.  Returns None only if both sleeves fail; partial results (one
    sleeve None) are still returned so the template can render what it has.
    """
    inception = get_inception_date(account_id=get_portfolio_account_id())
    try:
        results = run_sleeve_regressions(inception, end_date)
    except Exception:
        logging.exception("FF5 sleeve regressions failed — factor section omitted from PDF")
        return None

    if not any(v is not None for v in results.values()):
        return None

    fi_result: Optional[dict] = None
    _fi_failure: Optional[str] = None
    try:
        fi_result = regress_fi_sleeve(inception, end_date)
    except Exception as exc:
        logging.exception("Fixed-income sleeve factor regression failed")
        _fi_failure = not_computed_sentence(
            "The fixed-income sleeve's factor regression", exc,
            "this section carries no fixed-income note")
    if fi_result is not None and fi_result.get("not_computed"):
        # Not computed, and why (#651): the reason, where the fixed-income note goes.
        _fi_failure = not_computed_sentence(
            "The fixed-income sleeve's factor regression", None,
            "this section carries no fixed-income note", reason=fi_result["not_computed"])
        fi_result = None

    def _fmt_date_local(iso: str) -> str:
        d = date.fromisoformat(iso)
        return f"{d.strftime('%B')} {d.day}, {d.year}"

    def _format_sleeve(res: Optional[dict]) -> Optional[dict]:
        if res is None:
            return None
        if res.get("not_computed"):
            # A leg's prices could not be read (#647): the sentence, in place of the table.
            return {
                "label":        res["sleeve_label"],
                "tickers":      res["tickers"],
                "not_computed": not_computed_sentence(
                    f"The {res['sleeve_label']} factor regression", None,
                    "no loadings or fit statistics are shown for it",
                    reason=res["not_computed"]),
            }
        rows = []
        for factor in ["Mkt-RF", "SMB", "HML", "RMW", "CMA"]:
            p = res["p_values"][factor]
            rows.append({
                "factor":       factor,
                "beta":         f"{res['betas'][factor]:.3f}",
                "tstat":        f"{res['t_stats'][factor]:.2f}",
                "pvalue":       _fmt_p(p),
                "significance": sig_marker(p),
            })
        p_alpha = res["p_alpha"]
        return {
            "label":            res["sleeve_label"],
            "tickers":          res["tickers"],
            "rows":             rows,
            "alpha_annual_str": f"{res['alpha_annual_bps']:+.0f} bps/yr",
            "t_alpha_str":      f"{res['t_alpha']:.2f}",
            "p_alpha_str":      f"{p_alpha:.3f}",
            "sig_alpha":        sig_marker(p_alpha),
            "r_squared":        f"{res['r_squared']:.3f}",
            "adj_r_squared":    f"{res['adj_r_squared']:.3f}",
            "T":                res["T"],
            "nw_lags":          res["nw_lags"],
            "sample_window": (
                f"{_fmt_date_local(res['sample_start'])} to "
                f"{_fmt_date_local(res['sample_end'])}"
            ),
            "_raw": res,
        }

    sleeves = [
        s for s in [
            _format_sleeve(results.get("us")),
            _format_sleeve(results.get("developed_exus")),
        ]
        if s is not None
    ]

    return {
        "sleeves":           sleeves,
        "em_note":           em_disclosure(),
        "prose":             build_factor_prose(results, fi_result=fi_result,
                                                duration_line_location="in this report")
                             + ([_fi_failure] if _fi_failure else []),
        "methodology_notes": build_factor_methodology_notes(results, fi_result=fi_result),
    }


def _build_benchmark_section(start_date: str, end_date: str) -> Optional[dict]:
    """
    Run the benchmark-relative attribution regression from inception through end_date
    and format results for the template.  Returns None if insufficient data or on failure,
    and {"not_computed": <sentence>} when a holding has no price on a date it was held
    (holdings.UnpricedHoldingError, #643), which the template prints in place of the table.

    start_date is the report-period start (e.g. Dec-31 for Q1) and is used only
    for the Brinson-Fachler cross-reference window — the regression itself always covers the
    full inception-to-end_date window.  Cross-reference uses the raw return
    differential (r_p − r_b) so prose reads "AVUV outperformed IWM by 768 bps"
    rather than the portfolio-weighted selection effect.
    """
    inception = get_inception_date(account_id=get_portfolio_account_id())
    try:
        result = run_benchmark_attribution_regression(inception, end_date)
    except UnpricedHoldingError as exc:
        # In place of the table and the fit (#639, #643).
        return {"not_computed": not_computed_sentence(
            "The benchmark attribution regression", exc,
            "no alpha, loadings or fit statistics are shown", reason=exc.reason)}
    except Exception:
        logging.exception("Benchmark attribution regression failed — section omitted from PDF")
        return None

    if result is None:
        return None

    _BENCH_FACTORS = ["Bench-RF", "HML", "SMB", "RMW"]

    def _fmt_date_local(iso: str) -> str:
        d = date.fromisoformat(iso)
        return f"{d.strftime('%B')} {d.day}, {d.year}"

    rows = []
    p_alpha = result["p_alpha"]
    rows.append({
        "factor":       "Alpha (annualized)",
        "beta":         f"{result['alpha_annual_bps']:+.0f} bps/yr",
        "tstat":        f"{result['t_alpha']:.2f}",
        "pvalue":       _fmt_p(p_alpha),
        "significance": sig_marker(p_alpha),
    })
    for f in _BENCH_FACTORS:
        p = result["p_values"][f]
        rows.append({
            "factor":       f,
            "beta":         f"{result['betas'][f]:.3f}",
            "tstat":        f"{result['t_stats'][f]:.2f}",
            "pvalue":       _fmt_p(p),
            "significance": sig_marker(p),
        })

    # Top-3 Brinson-Fachler cross-reference — use report period (Q1) window.
    bhb_top = None
    _xref_suppressed: list[str] = []
    _xref_failure: Optional[str] = None
    try:
        bf_df = brinson_fachler_period(start_date, end_date, account_id=get_portfolio_account_id())
        bhb_top = build_bf_cross_reference(bf_df, suppressed=_xref_suppressed) or None
    except Exception as exc:
        logging.exception("Brinson-Fachler cross-reference failed")
        _xref_failure = not_computed_sentence(
            "The Brinson-Fachler attribution cross-reference", exc,
            "the intercept is shown without the attribution drivers behind it")

    return {
        "rows":              rows,
        "suppressed_drivers": _xref_suppressed,
        "r_squared":         f"{result['r_squared']:.3f}",
        "adj_r_squared":     f"{result['adj_r_squared']:.3f}",
        "T":                 result["T"],
        "nw_lags":           result["nw_lags"],
        "sample_window": (
            f"{_fmt_date_local(result['sample_start'])} to "
            f"{_fmt_date_local(result['sample_end'])}"
        ),
        "prose":             build_benchmark_prose(
            result, bhb_top_selection=bhb_top,
            bhb_period_label=_format_period_label(start_date, end_date),
            bhb_location="in this report")
                             + ([_xref_failure] if _xref_failure else []),
        "methodology_notes": build_benchmark_methodology(result),
        "_raw":              result,
    }


# Where the Macro Context percentiles start (#529). The 10Y-2Y spread and the fed funds
# rate are ranked within their history from MACRO_PERCENTILE_SINCE. The HY spread is
# asked for from _HY_ASKED_FROM and ranked within whatever series comes back: FRED
# serves it over a rolling window, so its first date is read from the series, never
# typed. CAPE is ranked within its whole committed record.
MACRO_PERCENTILE_SINCE = "1990-01-01"
_HY_ASKED_FROM = "2023-05-01"


def _first_date(series) -> "date | None":
    """A series' first observation date, or None when its index carries no date.
    NEVER RAISES, for _obs_date's reason: it runs inside an indicator's try block."""
    try:
        first = series.dropna().index[0]
        return first.date() if hasattr(first, "date") else date.fromisoformat(str(first))
    except Exception:                                    # noqa: BLE001
        return None


def macro_windows_sentence(cape_from: "date | None", cut: "list[str]",
                           hy_from: "date | None") -> "str | None":
    """The sentence that says what each Macro Context percentile is ranked within, or
    None when no reading has one (#529).

    The footnote said "Historical percentile computed over available data window. HY
    spread data available from May 2023 only due to FRED licensing restrictions", and
    the methodology "available May 2023+". Two of the four are cut at
    MACRO_PERCENTILE_SINCE, not ranked over the data available, and the HY series'
    start moves with each fetch. ``cape_from`` is the first month of the CAPE record,
    ``cut`` names the readings cut at the constant, ``hy_from`` is the first date of
    the HY series the section read. A reading that is unavailable is left out."""
    parts = []
    if cape_from is not None:
        parts.append(f"CAPE from {cape_from.strftime('%B')} {cape_from.year}, the start "
                     f"of its record")
    if cut:
        parts.append(f"{' and '.join(cut)} from "
                     f"{format_long_date(MACRO_PERCENTILE_SINCE)}, where this report cuts "
                     f"{'their' if len(cut) > 1 else 'its'} history")
    if hy_from is not None:
        parts.append(f"the HY spread from {format_long_date(hy_from)}, the first date in "
                     f"the series this report read")
    if not parts:
        return None
    return "Each percentile ranks a reading within its own series: " + "; ".join(parts) + "."


def _build_macro_section() -> dict:
    def _pct_str(series, val):
        try:
            from src.prose_helpers import percentile_ordinal
            return percentile_ordinal(percentile(series, val))
        except Exception:
            return "N/A"

    macro: dict = {}
    # Each reading's own latest observation, for the section's as-of line: the macro
    # context is live by design, not locked to the report's quarter (#368).
    observed: dict[str, str] = {}
    # Past FRED's wait (#435) a reading is taken from the stored copy; the as-of line
    # names each one and the date it was fetched.
    stored: dict[str, str] = {}
    # What each percentile is ranked within, for the footnote and the methodology (#529).
    cape_from: "date | None" = None
    hy_from: "date | None" = None
    cut: "list[str]" = []

    def _fred(label: str, series_id: str, start: str):
        try:
            return get_series(series_id, start)
        except FREDStillFetching as exc:
            if exc.stored is None:
                raise
            stored[label] = exc.stored_on
            return exc.stored

    # The CAPE reading's month and read date, stated beside the figure (#478 I06).
    cape_read: Optional[str] = None
    try:
        cape_val = current_cape()
        cape_s   = get_cape_series()
        observed["CAPE"] = _obs_date(cape_s)
        cape_from = _first_date(cape_s)
        cape_read = _cape_read_sentence()
        # HANDLE None, DO NOT CATCH ITS TypeError. percentile() returns None on an
        # empty series BY CONTRACT, and its docstring names this caller's obligation:
        # "those that can [receive an empty series] must handle None". The previous
        # code wrapped these three lines in `except Exception` — so `f"{None:.0f}th"`
        # raised TypeError, the catch-all swallowed it, and the honest None was
        # LAUNDERED BACK INTO 50, which _cape_regime maps to a confident "Moderate".
        # An upstream fix, made citing this very defect, silently reverted one layer
        # down by a broad except. Nothing reported that.
        _raw_pct = percentile(cape_s, cape_val)
        if _raw_pct is None:
            pct_str, pct_int = "N/A", None
            _regime = _CAPE_UNKNOWN
            _note = (f"{_regime}: no historical percentile is available to rank CAPE "
                     f"{cape_val:.1f}x against, so no valuation reading is drawn from it.")
        else:
            from src.prose_helpers import percentile_ordinal
            pct_str  = percentile_ordinal(_raw_pct)   # "{:.0f}th" printed "1th" (item 9)
            pct_int  = int(round(_raw_pct))
            _regime = _cape_regime(pct_int)
            _note = f"{_regime} vs. history ({pct_str})."
        # The implied 10-year real return went (#625): its formula, r = -0.070 x
        # ln(CAPE/16) + 0.066, was fitted here through two anchor points and cited no source.
        macro["cape"] = {
            "value":          f"{cape_val:.1f}x",
            "percentile":     pct_str,
            "pct_int":        pct_int,
            "regime":         _regime,
            "note":           _note,
        }
    except Exception:
        # Anything that RAISES (a missing committed CSV raises FileNotFoundError by
        # design) lands here and always did degrade honestly. pct_int was 50 here
        # too — inert, because this path never calls _cape_regime — but an inert
        # fabrication is one consumer away from a live one, which is #245's whole
        # lesson. None instead.
        macro["cape"] = {
            "value":          "N/A",
            "percentile":     "N/A",
            "pct_int":        None,
            "regime":         _CAPE_UNKNOWN,
            "note":           "Data unavailable.",
        }

    try:
        yc     = _fred("10Y-2Y", "T10Y2Y", MACRO_PERCENTILE_SINCE)
        yc_val = float(yc.dropna().iloc[-1])
        observed["10Y-2Y"] = _obs_date(yc)
        cut.append("the 10Y-2Y spread")
        note   = ("Positive slope — normalized rate environment."
                  if yc_val > 0 else
                  "Inverted — historically precedes recession; supports duration exposure.")
        macro["yield_curve"] = {
            "value": f"{yc_val:.2f}%", "percentile": _pct_str(yc, yc_val), "note": note,
        }
    except Exception:
        macro["yield_curve"] = {"value": "N/A", "percentile": "N/A", "note": "Data unavailable."}

    try:
        ff     = _fred("Fed funds", "DFF", MACRO_PERCENTILE_SINCE)
        ff_val = float(ff.dropna().iloc[-1])
        observed["Fed funds"] = _obs_date(ff)
        cut.append("the fed funds rate")
        macro["fed_funds"] = {
            "value": f"{ff_val:.2f}%", "percentile": _pct_str(ff, ff_val),
            "note":  ("Current rate level relative to its history from "
                      f"{format_long_date(MACRO_PERCENTILE_SINCE)}."),
        }
    except Exception:
        macro["fed_funds"] = {"value": "N/A", "percentile": "N/A", "note": "Data unavailable."}

    try:
        hy     = _fred("HY OAS", "BAMLH0A0HYM2", _HY_ASKED_FROM)
        hy_val = float(hy.dropna().iloc[-1])
        observed["HY OAS"] = _obs_date(hy)
        hy_from = _first_date(hy)
        macro["hy_spread"] = {
            "value": f"{hy_val:.2f}%", "percentile": _pct_str(hy, hy_val),
            "note":  ("ICE BofA HY OAS; percentile within the series read"
                      + (f", from {format_long_date(hy_from)}." if hy_from else ".")),
        }
    except Exception:
        macro["hy_spread"] = {"value": "N/A", "percentile": "N/A", "note": "Data unavailable."}

    macro["as_of"] = (
        "Live, not locked to the report's quarter: each reading is its latest "
        "observation when this report was generated ("
        + (", ".join(f"{k} {v}" for k, v in observed.items() if v) or "none available")
        + ")."
        + (f" {cape_read}" if cape_read else "")
        + ("" if not stored else
           " FRED did not answer in time, so these are stored copies, with the date each "
           "was fetched: " + ", ".join(f"{k} {v}" for k, v in stored.items()) + ".")
    )
    # One sentence, printed under the table and again in the methodology (#529).
    macro["windows"] = macro_windows_sentence(cape_from, cut, hy_from)
    return macro


def _cape_read_sentence() -> "str | None":
    """The Macro Context line that dates its CAPE figure: the month the reading
    describes, the date it was read and its source. None when it cannot be read.

    NEVER RAISES, for _obs_date's reason: it runs inside the CAPE try block."""
    try:
        from src.shiller import latest_reading, reading_label
        return f"The CAPE reading is for {reading_label(latest_reading())}."
    except Exception:                                    # noqa: BLE001
        return None


def _obs_date(series) -> "str | None":
    """A series' latest observation date, ISO, or None when its index carries no date.

    NEVER RAISES. It runs inside each indicator's try block, whose broad except turns
    any exception into "Data unavailable": an as-of line that failed would silently
    knock out the very reading it describes (caught by
    test_exec_and_macro_cape_stances_never_contradict, whose stub has an integer index)."""
    try:
        last = series.dropna().index[-1]
        return (last.date() if hasattr(last, "date") else last).isoformat()
    except Exception:                                    # noqa: BLE001
        return None


# The first quarter-end whose trade table prints a share count as the ledger holds it. The
# table printed every count to the whole share, so a $170 purchase of VOO read "0" shares
# at $513.35. The reports of quarters locked before this keep the counts their locks'
# figures were recorded with (CLAUDE.md, "Locked figures"); a custom range has no lock.
FRACTIONAL_SHARES_FROM = date(2026, 12, 31)


def _shares_str(shares: float, start_date: str, end_date: str) -> str:
    """A trade's share count, to four decimals with trailing zeros dropped."""
    quarter = label_to_quarter_id(_format_period_label(start_date, end_date))
    if quarter and date.fromisoformat(end_date) < FRACTIONAL_SHARES_FROM:
        return f"{shares:.0f}"
    return f"{shares:,.4f}".rstrip("0").rstrip(".")


def _build_thesis_section(start_date: str, end_date: str, *, account_id: int) -> dict:
    """Theses (portfolio-wide) plus the period's Trades During Period.

    The trade log is scoped to ``account_id`` — the same self-directed portfolio
    account the Holdings/Performance sections report — not because of uniformity but
    because the report documents one owned book: a differently-managed account's
    trades (an advisor-placed Roth) would report trades the owner did not make beside
    holdings the owner does own. A cross-account trade log is a separate, explicitly
    labelled section, not this query loosened.
    """
    with get_connection() as conn:
        th_rows = conn.execute(
            """SELECT title, conviction, horizon_months, target_sleeves
               FROM theses
               WHERE level = 'investment' AND status = 'active'
                 AND title NOT LIKE 'system:%'
               ORDER BY conviction DESC""",
        ).fetchall()
        tr_rows = conn.execute(
            """SELECT trade_date, ticker, action, shares, price, lot_source
               FROM trades
               WHERE account_id = ?
                 AND trade_date BETWEEN ? AND ?
               ORDER BY trade_date""",
            (account_id, start_date, end_date),
        ).fetchall()

    theses = []
    for t in th_rows:
        sleeves = ""
        if t["target_sleeves"]:
            try:
                sleeves = ", ".join(json.loads(t["target_sleeves"]))
            except Exception:
                sleeves = str(t["target_sleeves"])
        theses.append({
            "title":          t["title"],
            "conviction_int": int(t["conviction"] or 0),
            "horizon":        f"{t['horizon_months']} mo" if t["horizon_months"] else "N/A",
            "sleeves":        sleeves,
        })

    trades = []
    drip_count = 0
    drip_total = 0.0
    for t in tr_rows:
        price = float(t["price"]) if t["price"] else 0.0
        if t["lot_source"] == "drip":
            drip_count += 1
            drip_total += float(t["shares"]) * price
            continue
        td = date.fromisoformat(t["trade_date"])
        trades.append({
            "date":   f"{td.strftime('%b')} {td.day}, {td.year}",
            "ticker": t["ticker"],
            "action": t["action"].title(),
            "shares": _shares_str(float(t["shares"]), start_date, end_date),
            "price":  f"${price:.2f}" if price else "N/A",
            "cost":   f"${float(t['shares']) * price:,.0f}",
        })

    drip_summary = (
        {"count": drip_count, "total": f"${drip_total:,.2f}"}
        if drip_count > 0 else None
    )
    return {"theses": theses, "trades": trades, "drip_summary": drip_summary}


def _build_positioning_section(end_date: str,
                               duration_pending: Optional[str] = None) -> dict:
    """Build the positioning section (the FI duration line) from live portfolio state.

    ``duration_pending`` is the pending line for a quarter whose ETF metadata (the fund
    durations, since #455) did not cover it (#386): the duration line renders it instead
    of a figure. The equity style box this section also built was withdrawn (#468)."""
    if duration_pending:
        duration_line = duration_pending
    else:
        dur       = get_effective_duration(end_date)
        fi_dur    = dur["fi_sleeve_duration"]
        agg_dur   = dur["agg_benchmark"]
        agg_name  = dur["agg_name"]
        fi_wt     = dur["fi_weight_pct"]
        cash_wt   = dur["cash_weight_pct"]
        from src.prose_helpers import label
        dur_diff  = abs(fi_dur - agg_dur)
        if dur_diff < 0.05:
            dur_vs = label("duration_vs_benchmark", "in_line", "in line with benchmark")
        else:
            vs_agg = "below" if fi_dur < agg_dur else "above"
            dur_vs = (label("duration_vs_benchmark", vs_agg, f"{vs_agg} benchmark")
                      + f" by {dur_diff:.1f} yrs")
        duration_line = (
            f"Fixed Income sleeve (Core FI + TIPS) effective duration: {fi_dur} yrs "
            f"vs {agg_dur} yrs for {agg_name} ({dur_vs}). "
            f"FI weight: {fi_wt}% of portfolio. "
            f"Cash/SPAXX ({cash_wt}%) is excluded: it is not a duration-bearing asset, and the "
            f"Bloomberg Agg excludes it."
        )
    return {"duration_line": duration_line}


# Moved to src/asset_evaluation.py so the Asset Evaluation page can share them
# without importing this module (audit item 9); the names stay here for callers.
from src.asset_evaluation import drawdown_argument as _drawdown_argument  # noqa: E402
from src.asset_evaluation import max_drawdown as _max_drawdown  # noqa: E402


def _bold_runs(line: str) -> "list[tuple[bool, str]]":
    """A line's runs, (bold, text) in order, split on markdown's "**"."""
    parts = line.split("**")
    if len(parts) % 2 == 0:
        raise ValueError(f"unbalanced ** in {line!r}")
    return [(i % 2 == 1, p) for i, p in enumerate(parts) if p]


def markdown_blocks(text: str) -> "list[dict]":
    """Light markdown as blocks the PDF template prints as HTML: paragraphs of runs
    ({"kind": "p", "runs": [...]}) and bulleted lists ({"kind": "ul", "items": [runs,
    ...]}), each run (bold, text). The template escapes every run.

    The Asset Evaluation conclusion is markdown, written for the page, and the PDF printed
    it inside one autoescaped <p>: its bold printed as literal "**", its list as " - ", and
    its line breaks collapsed (#625). A blank line ends a paragraph; a line starting "- "
    is a list item; other lines join into the paragraph they are in."""
    blocks: "list[dict]" = []
    for para in text.split("\n\n"):
        prose: "list[str]" = []
        items: "list[list[tuple[bool, str]]]" = []
        for line in para.split("\n"):
            if not line.strip():
                continue
            if line.startswith("- "):
                if prose:
                    blocks.append({"kind": "p", "runs": _bold_runs(" ".join(prose))})
                    prose = []
                items.append(_bold_runs(line[2:]))
            else:
                if items:
                    blocks.append({"kind": "ul", "items": items})
                    items = []
                prose.append(line.strip())
        if prose:
            blocks.append({"kind": "p", "runs": _bold_runs(" ".join(prose))})
        if items:
            blocks.append({"kind": "ul", "items": items})
    return blocks


def _ratio_cell(value: float) -> str:
    """A Sharpe, skewness or kurtosis cell of the univariate table: "—" where it is
    undefined, as the page prints it, and never_moves_note says why (#678, #690). A
    skewness or kurtosis cell printed 0.00 under pandas 3.0.6 and "nan" under 3.1.0."""
    return "—" if pd.isna(value) else f"{value:.2f}"


def _correlation_prose(corr: pd.Series) -> str:
    """The highest and the lowest sleeve, and the two a reader looks for, each named once.
    It read "lowest: Core Fixed Income (-0.00). Core Fixed Income: -0.00."."""
    top, low = corr.idxmax(), corr.idxmin()
    text = (f"Highest: {top} ({fmt_corr(corr[top])}); "
            f"lowest: {low} ({fmt_corr(corr[low])}).")
    rest = [f"{s} {fmt_corr(corr[s])}" for s in ("US Large Core", "Core Fixed Income")
            if s not in (top, low) and pd.notna(corr.get(s))]
    return text + (f" {' and '.join(rest)}." if rest else "")


def _build_asset_eval_section() -> dict:
    """Build the Asset Evaluation section — same source as pages/5_Asset_Evaluation.py.

    THREE STATES REACH THE TEMPLATE AND THEY ARE NOT THE SAME CLAIM (#250). Before
    this, all three rendered one sentence — "Asset evaluation data unavailable —
    requires market data access" — measured by rendering each in memory:

      no_data   the input return series are empty. An absence of input.
      failed    a loader raised. A failure to compute, and the exception is the
                only thing that says which.
      partial   the loads succeeded and the UNIVARIATE TABLE did not. This was the
                worst of the three: the correlation, rolling-correlation and
                mean-variance analyses were all computed and then DISCARDED,
                because the template gated the whole section on ``uni_rows``.
                Coarse gating throwing away successful work — distinct from #249,
                which is coarse disclosure over fine-grained failures.

    DISPOSITION IS DERIVED HERE, NOT PLUMBED UP FROM asset_evaluation, and that is
    a deliberate layer choice. The test is the one src/coverage.py's two-layer
    docstring settles: is the distinguishing fact knowable ONLY upstream? There it
    was — only the price layer can consult the cache before a fetch and tell
    ``no_cached_rows`` from ``fetch_failed``. Here it is not, on three counts:
    this function holds the empty frame itself; it catches the exception object
    itself; and an empty return series is a CORRECT answer from
    asset_evaluation's standpoint (get_candidate_returns returns an empty Series
    by design), so a producer status would mean inventing an error concept for a
    non-error. #251 made the same call for attribution — its disposition lives
    here, not in src/attribution.py.
    """
    import src.asset_evaluation as ae

    _empty: dict = {
        # "failed" is the value the UNMODIFIED dict carries, so an exit that
        # returns _empty as-is cannot accidentally claim a gentler state.
        "disposition":      "failed",
        "failure_reason":   None,
        # Which SUB-ANALYSES could not be computed (#249). One list, not one field
        # per block and not seven values on `disposition`: extending a section-level
        # string to cover seven sub-analyses would relocate the very problem this
        # fixes into the data model. `disposition` stays section-level, for
        # reachability; each group keys on this list.
        #
        # Keys: univariate, correlation, rolling, mv, marginal_sharpe, drawdown.
        "unavailable":      [],
        "sample_start":     ae.SAMPLE_START,
        "uni_rows":         [],
        "corr_chart_b64":   None,
        "corr_prose":       None,
        "rolling_chart_b64": None,
        "rolling_prose":    None,
        "con_rows":         [],
        "sharpe_con_no":    None,
        "sharpe_con_with":  None,
        "delta_sharpe_con": None,
        "msc_chart_b64":    None,
        "dd_rows":          [],
        # How the Drawdown Sensitivity note closes: what adding BTC did to the
        # portfolio's 2022 drawdown, the verb read from the table's two figures (#529).
        "dd_2022_note":     None,
        # The risk-free rate every Sharpe figure here uses, and where it came from
        # (audit item 15a): the sample's average 3-month Treasury bill rate.
        "rf_note":          None,
        # A close the book lacks inside the history of a ticker the section reads,
        # named with its date as the page names it (#521). None when it lacks none,
        # and on the exits that show no figures.
        "gap_note":         None,
        # Why a univariate row's Sharpe ratio, skewness and kurtosis print as "—": its
        # returns never move, so all three are undefined (#678, #690). None when every
        # row has them.
        "never_moves_note": None,
        "args_for":         [],
        "args_against":     [],
        # The marginal-Sharpe curve's highest allocation, for the "none found" banner,
        # which names the range it read (#426). None until the curve is read.
        "sharpe_curve_top": None,
        # Without the rolling series: no figures and no date. 5c replaces it (#478 I11).
        "conclusion": ae.conclusion(),
        # The conclusion as the PDF prints it: paragraphs, bold runs and a list (#625).
        "conclusion_blocks": markdown_blocks(ae.conclusion()),
    }

    try:
        btc_ret = ae.get_candidate_returns("BTC-USD", ae.SAMPLE_START)
        slv_ret = ae.get_sleeve_returns(ae.SAMPLE_START)
        spy_ret = ae.get_candidate_returns("SPY", ae.SAMPLE_START)
        if btc_ret.empty or slv_ret.empty:
            return {**_empty, "disposition": "no_data"}
    except Exception as exc:
        # NOT "omitted": the section renders a banner. The old message said
        # omitted, and an in-memory render disproved it — an internal message
        # contradicting the output, read by a maintainer mid-debug.
        logging.exception(
            "asset_eval data load failed — the section renders a failure banner "
            "in place of figures; it is NOT omitted from the PDF")
        return {**_empty, "disposition": "failed",
                "failure_reason": f"{type(exc).__name__}: {exc}"}

    result = {k: (list(v) if isinstance(v, list) else v) for k, v in _empty.items()}
    # Live by design, not locked to the report's quarter (#368): say through when.
    # One date only when every series the section reads ends on it; otherwise each
    # series' last date (#523). It was the last day three joined series shared, which
    # a row of the univariate table can run past.
    result["as_of"] = ae.through_line(ae.series_ends())
    # The series above carry the close before a missing day forward, so a close the
    # book lacks changes this section's figures. The page names it; so does the PDF,
    # under the line that says through when its data runs (#521). No candidate screen
    # here, so the tickers are the page's without the screen's.
    result["gap_note"] = ae.price_gap_note(in_report=True)
    # The sample's average 3-month Treasury bill rate (audit item 15a), live like the
    # returns it is set against. Without it no Sharpe figure can be computed, so the
    # section says so rather than computing them on a guess.
    from src import risk_free
    try:
        _rf = ae.sample_risk_free(btc_ret, slv_ret)
    except risk_free.RiskFreeUnavailable as exc:
        return {**_empty, "disposition": "failed",
                "failure_reason": f"{type(exc).__name__}: {exc}"}

    def _unavailable(part: str) -> None:
        """Called from an except: the section says which part is missing, the log says why."""
        logging.exception("asset_eval: its %s part could not be computed", part)
        result["unavailable"].append(part)

    # Names its series and its averaging window, as the page does (#478 I09, I10): the
    # window is the returns' own dates, the line above this one in the section.
    result["rf_note"] = ("Risk-free rate: " + risk_free.describe(
        _rf, name_series=True, window="the sample's own window") + ".")

    # 5a: Univariate statistics
    try:
        uni_tbl = ae.build_univariate_table(rf_annual=_rf.annual)
        if not uni_tbl.empty:
            for name, row in uni_tbl.iterrows():
                result["uni_rows"].append({
                    "asset":        name,
                    "ann_return":   f"{row['ann_return']:.1%}",
                    "ann_vol":      f"{row['ann_vol']:.1%}",
                    "sharpe":       _ratio_cell(row["sharpe"]),
                    "max_drawdown": f"{row['max_drawdown']:.1%}",
                    "skewness":     _ratio_cell(row["skewness"]),
                    "kurtosis":     _ratio_cell(row["kurtosis"]),
                })
            result["never_moves_note"] = ae.never_moves_note(uni_tbl)
    except Exception:
        _unavailable("univariate")

    # 5b: Full-sample correlation with each sleeve
    corr: pd.Series = pd.Series(dtype=float)
    try:
        corr = ae.compute_full_sample_correlations(btc_ret, slv_ret)
        if not corr.empty:
            fig_corr = correlation_bars(corr.reindex(ae.sleeve_names()), height=290)
            # The page's chart takes the page's type; the PDF keeps its own sizes.
            fig_corr.update_layout(margin=dict(l=130, r=20, t=8, b=40),
                                   font=dict(family="sans-serif", size=9, color="#333"),
                                   yaxis=dict(tickfont_size=11))
            result["corr_chart_b64"] = _chart_b64(fig_corr, 700, 290)
            result["corr_prose"] = _correlation_prose(corr)
    except Exception:
        _unavailable("correlation")

    # 5c: Rolling 60-day correlation (BTC vs SPY). The conclusion cites this series and
    # the marginal-Sharpe curve's range (#627), so it is built once both are read, below.
    _conclusion_rolling = None
    try:
        rolling_corr = ae.compute_rolling_correlation(btc_ret, spy_ret, window=60)
        if not rolling_corr.empty:
            # The conclusion cites this series' two averages and its date.
            _conclusion_rolling = rolling_corr
            fig_roll = go.Figure()
            fig_roll.add_hline(y=0, line_dash="dash", line_color="#9E9E9E", line_width=1)
            fig_roll.add_trace(go.Scatter(
                x=rolling_corr.index, y=rolling_corr.values,
                mode="lines",
                line=dict(color="#2E4057", width=1.5),
                name="BTC-SPY 60d",
            ))
            fig_roll.update_layout(
                height=200,
                margin=dict(l=45, r=10, t=8, b=30),
                paper_bgcolor="white", plot_bgcolor="#FAFAFA",
                showlegend=False,
                yaxis=dict(gridcolor="#EBEBEB", range=[-1.05, 1.05], title="Correlation"),
                xaxis=dict(gridcolor="#EBEBEB"),
                font=dict(family="sans-serif", size=9, color="#333"),
            )
            result["rolling_chart_b64"] = _chart_b64(fig_roll, 700, 200)

            # The averages, and nothing they were not read for (#426). Each carried a
            # reading whatever its figure: "consistent with the 'uncorrelated
            # alternative' narrative" and "persistently elevated after
            # institutionalization; correlation rises when diversification is most
            # needed". No label read those from the averages beside them. Each prints
            # as the page and the conclusion print it, never "-0.00" (fmt_corr, #425).
            pre_avg, post_avg, _ = ae.pre_post_2020(rolling_corr)
            prose_parts: list[str] = []
            if not np.isnan(pre_avg):
                prose_parts.append(f"Pre-2020 average: {ae.fmt_corr(pre_avg)}.")
            if not np.isnan(post_avg):
                prose_parts.append(f"Post-2020 average: {ae.fmt_corr(post_avg)}.")
            result["rolling_prose"] = " ".join(prose_parts)
    except Exception:
        _unavailable("rolling")

    # 5f: Constrained MV analysis
    mv_result: dict = {}
    msc: pd.DataFrame = pd.DataFrame()
    try:
        mv_result = ae.compute_mv_analysis(btc_ret, slv_ret, _rf.annual)
        if mv_result:
            sleeves_list    = mv_result["sleeves"]
            w_con_no        = mv_result["w_con_no"]
            w_con_with      = mv_result["w_con_with"]
            sharpe_con_no   = mv_result["sharpe_con_no"]
            sharpe_con_with = mv_result["sharpe_con_with"]
            delta_sharpe_con = sharpe_con_with - sharpe_con_no
            btc_wt_con      = float(w_con_with[-1])

            for i, s in enumerate(sleeves_list):
                result["con_rows"].append({
                    "sleeve": s,
                    "w_no":   f"{w_con_no[i]:.1%}",
                    "w_with": f"{w_con_with[i]:.1%}",
                })
            result["con_rows"].append({
                "sleeve": "BTC",
                "w_no":   "—",
                "w_with": f"{btc_wt_con:.1%}",
            })
            from src.prose_helpers import places_that_add
            dp = places_that_add([sharpe_con_with, -sharpe_con_no], delta_sharpe_con, least=3)
            result["sharpe_con_no"]   = f"{sharpe_con_no:.{dp}f}"
            result["sharpe_con_with"] = f"{sharpe_con_with:.{dp}f}"
            # A Sharpe ratio is not in basis points (audit item 9).
            result["delta_sharpe_con"] = f"{delta_sharpe_con:+.{dp}f}"
    except Exception:
        _unavailable("mv")

    # 5g: Marginal Sharpe curve
    try:
        msc = ae.compute_marginal_sharpe_curve(btc_ret, slv_ret, ae.sleeve_weights(), _rf.annual)
        if not msc.empty:
            fig_msc = go.Figure()
            fig_msc.add_trace(go.Scatter(
                x=msc["btc_alloc"] * 100,
                y=msc["sharpe"],
                mode="lines+markers",
                line=dict(color="#2E4057", width=2),
                marker=dict(size=6),
                name="Portfolio Sharpe",
            ))
            fig_msc.update_layout(
                height=200,
                margin=dict(l=50, r=10, t=8, b=40),
                paper_bgcolor="white", plot_bgcolor="#FAFAFA",
                showlegend=False,
                xaxis=dict(title="BTC Allocation (%)", gridcolor="#EBEBEB"),
                yaxis=dict(title="Portfolio Sharpe",   gridcolor="#EBEBEB"),
                font=dict(family="sans-serif", size=9, color="#333"),
            )
            result["msc_chart_b64"] = _chart_b64(fig_msc, 700, 200)
    except Exception:
        _unavailable("marginal_sharpe")

    # 5h: Drawdown sensitivity
    #
    # THE COLUMNS ARE THE PORTFOLIO'S, NOT BITCOIN'S — which is the whole of #276.
    # `Max DD` here is the blended portfolio's worst peak-to-trough loss at each
    # candidate allocation, and it IMPROVES as BTC rises (-31.3% -> -29.8% on the
    # 2026-08-21 book). The Decision Framework immediately below asserts a drawdown
    # figure of Bitcoin's own, which is four times larger. Rendered adjacently with
    # neither subject named, the pair reads as a contradiction.
    #
    # These three numbers are lifted out for 5j so that argument can name both
    # subjects rather than only its own. Kept as floats, not the formatted strings
    # in dd_rows: 5j formats for a sentence, the table formats for a cell.
    _port: dict[str, float] = {}
    try:
        dd_sens = ae.compute_drawdown_sensitivity(
            btc_ret, slv_ret, ae.sleeve_weights(), rf_annual=_rf.annual
        )
        if not dd_sens.empty:
            for _, row in dd_sens.iterrows():
                mdd22_val = row["2022 MDD"]
                result["dd_rows"].append({
                    "alloc":  row["BTC Alloc"],
                    "cagr":   f"{row['CAGR']:.1%}",
                    "max_dd": f"{row['Max DD']:.1%}",
                    "sharpe": f"{row['Sharpe']:.2f}",
                    "mdd22":  f"{mdd22_val:.1%}" if not np.isnan(mdd22_val) else "—",
                })
            _base = dd_sens.iloc[0]
            _top  = dd_sens.iloc[-1]
            if not np.isnan(_base["2022 MDD"]) and not np.isnan(_top["2022 MDD"]):
                _port = {
                    "max_dd":    float(_base["Max DD"]),
                    "alloc_top": str(_top["BTC Alloc"]),
                    "mdd22_lo":  float(_base["2022 MDD"]),
                    "mdd22_hi":  float(_top["2022 MDD"]),
                }
            # 2022 stated once, as the page's 5h states it (#604, decided by the owner
            # on October 15, 2026): each series' calendar-year return from the book, the
            # naive benchmark's two legs and bitcoin. The note printed bitcoin's
            # peak-to-trough fall, and the case-against bullet printed it again, signed.
            # The caption above the table once described a "2022 stress scenario:
            # equities -20%, bonds -15%, BTC -65%" that nothing computed (#276).
            from src.benchmarks import NAIVE_60_40
            (_eq_t, _), (_bd_t, _) = NAIVE_60_40

            def _year_return(ticker: str) -> float:
                try:
                    return ae.return_in_year(ae.get_candidate_returns(ticker, ae.SAMPLE_START))
                except Exception:
                    return float("nan")

            _r22 = {_eq_t: _year_return(_eq_t), _bd_t: _year_return(_bd_t),
                    "BTC": ae.return_in_year(btc_ret)}
            result["dd_2022_note"] = ae.drawdown_2022_note(_r22, _port)
    except Exception:
        _unavailable("drawdown")

    # 5j: Decision framework
    try:
        args_for: list[str]     = []
        args_against: list[str] = []

        # The whole curve the chart above plots, not its 10% point alone (#426), read by
        # ae.sharpe_argument, which the page calls too (#629). The banner says "none
        # found" only when the curve was read (sharpe_curve_top is set): with no curve, or
        # none at 0%, it says nothing was assessed.
        _sharpe_case, result["sharpe_curve_top"] = ae.sharpe_argument(msc, mv_result)
        if _sharpe_case:
            args_for.append(_sharpe_case)

        if not corr.empty:
            btc_spy_j = float(corr.get("US Large Core", float("nan")))
            equity_like = ae.equity_like_argument(btc_spy_j)
            if equity_like:
                args_against.append(equity_like)

        # DERIVED, and the derivation is not the point — the SUBJECT is (#276).
        #
        # This read "Maximum historical drawdown exceeding 80%" as a constant. The
        # number was TRUE: -81.5% over the report's own sample, measured from the
        # same btc_ret three blocks above. What it never said is WHOSE drawdown,
        # and it renders directly beneath a table whose Max DD column is the
        # PORTFOLIO's and four times smaller. So the defect was never staleness —
        # deriving the figure and stopping there would have fixed a number that was
        # already right and left the confusion exactly as it was. The clause that
        # does the work is the one naming the table's figure as something else.
        #
        # btc_ret cannot be empty here: the loader above returns `no_data` before
        # reaching this block if it is. So Bitcoin's own drawdown always renders.
        # The PORTFOLIO half comes from 5h, which can fail on its own — hence two
        # forms, and the reduced one says the contrast is ABSENT rather than
        # quietly dropping it. A missing contrast otherwise reads as no contrast.
        args_against.append(_drawdown_argument(_max_drawdown(btc_ret), _port, ae.SAMPLE_START))

        args_against.extend([
            # Bitcoin's tax line, the Asset Evaluation page's own text (audit item 15d).
            # It was frozen here pending #278 as a commodity tax-character statement,
            # but it is bitcoin's line, not a commodity fund's: the IRS treats bitcoin as
            # property (Notice 2014-21). Shared, so the page and the PDF cannot drift.
            ae.BITCOIN_TAX_LINE,
            # LABELLED AS STANDING (#276). Unlike the drawdown above it, this is not a
            # measurement withheld — it is not measurable, and should not become
            # conditional. Saying so is what lets a reader tell the two apart.
            "Standing argument, not a measurement: no intrinsic cash flow or fundamental "
            "valuation anchor, so expected return is purely sentiment-driven and MV inputs "
            "are unreliable for forward-looking allocation. A judgement about the asset class, "
            "true of any portfolio, and independent of every figure above",
        ])

        result["args_for"]     = args_for
        result["args_against"] = args_against
    except Exception:
        # 5j has no ae.* call of its own — it is purely downstream of 5g (msc),
        # 5f (mv_result) and 5b (corr), so it cannot fail independently; a raise
        # here means one of those produced malformed data rather than raising.
        # Recorded under marginal_sharpe because that is what gates args_for, and
        # a silent pass here would restore exactly the defect #249 is about.
        _unavailable("marginal_sharpe")

    # The loads succeeded, so this is not "failed" — but each analysis below has
    # its own try/except and any of them can come back empty. Keyed on what was
    # actually produced rather than on uni_rows alone, which is what discarded
    # successful work before #250.
    _other = any((result["corr_chart_b64"], result["corr_prose"],
                  result["rolling_chart_b64"], result["rolling_prose"],
                  result["con_rows"], result["msc_chart_b64"],
                  result["dd_rows"], result["args_for"], result["args_against"]))
    if result["uni_rows"]:
        result["disposition"] = "computed"
    elif _other:
        result["disposition"] = "partial"
    else:
        result["disposition"] = "no_data"

    # The conclusion reads the rolling series' averages and the curve's range (#627). It is
    # markdown, shared with the page; the PDF prints it as blocks (#625).
    result["conclusion"] = ae.conclusion(_conclusion_rolling, result["sharpe_curve_top"])
    result["conclusion_blocks"] = markdown_blocks(result["conclusion"])
    return result


# ── Methodology template variables ───────────────────────────────────────────

def _drift_bands_sentence(strategic: list, order: list) -> str:
    """Each sleeve's tolerance band from the policy, as Drift Status applies it
    (_build_holdings_section): "±300 bps for US Large Core and US Large Quality;
    ±200 bps for every other sleeve" (#426). The methodology stated a size rule, ±300 bps
    for sleeves of 10% target or more, which Real Assets (10.2%, a 200 bps band) does
    not follow. The bands are named, so no sleeve is an exception to them. The band
    held by the most sleeves comes last, as "every other sleeve"."""
    import math
    by_band: dict = {}
    for name in order:
        row = next(r for r in strategic if r["name"] == name)
        # As SQLite's ROUND, half away from zero, on a band that is never negative.
        by_band.setdefault(int(math.floor(row["tolerance_band"] * 10000 + 0.5)), []).append(name)
    if len(by_band) == 1:
        return f"±{next(iter(by_band))} bps for every sleeve"
    widest = max(by_band, key=lambda b: (len(by_band[b]), b))
    parts = []
    for band in sorted(by_band, reverse=True):
        if band != widest:
            names = by_band[band]
            who = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            parts.append(f"±{band} bps for {who}")
    parts.append(f"±{widest} bps for every other sleeve")
    return "; ".join(parts)


def _build_methodology_vars() -> dict:
    """Return DB-derived values used in the PDF methodology section.

    Keeps the quarterly_report.html template free of hardcoded SAA numerics.
    Called once per report render. Inside a quarter lock that holds the book's policy
    it reads the lock's (#525), so a locked report's methodology states the policy its
    figures were computed with.
    """
    from src import policy
    from src.benchmarks import _sleeve_benchmarks

    classes = policy.asset_classes()
    # Phase 38a — strategic SAA only (target_weight > 0). Cash / SPAXX and
    # any non-SAA residual are operational, excluded from the methodology.
    parent_rows = [r for r in classes if r["parent_id"] is None and r["target_weight"] > 0]
    strategic = [r for r in classes if r["parent_id"] is not None and r["target_weight"] > 0]
    sleeve_count = len(strategic)
    strategic_order = [
        r["name"] for r in sorted(
            strategic, key=lambda r: r["sort_order"] if r["sort_order"] is not None
            else r["asset_class_id"])
    ]

    # "Equity 80% / Income 10% / Real Assets 10%" (ex-cash strategic parents)
    parent_weight_str = " / ".join(
        f"{r['name']} {round(r['target_weight'] * 100):.0f}%"
        for r in parent_rows
    )

    # Benchmark tickers, DERIVED from the DB benchmark map — never a hardcoded list, so
    # a taxonomy change (e.g. the international split) can't leave a stale basket that
    # silently omits sleeves. Single-component sleeves show their ticker; a blend
    # (Real Assets) shows its weighted parts.
    sb = _sleeve_benchmarks()

    def _fmt_bench(comps: list) -> str:
        return (comps[0][0] if len(comps) == 1
                else " + ".join(f"{round(w * 100):.0f}% {t}" for t, w in comps))

    # "60% VNQ + 40% DBC" — the Real Assets blend, still surfaced on its own.
    ra_bench_str = _fmt_bench(sb.get("Real Assets", []))
    # Full basket in SAA display order, with the cash benchmark (BIL) appended last.
    basket_parts = [_fmt_bench(sb[s]) for s in strategic_order if sb.get(s)]
    for _s, _comps in sb.items():
        if _s not in strategic_order and _comps:
            basket_parts.append(_fmt_bench(_comps))
    methodology_benchmark_basket = ", ".join(basket_parts)

    return {
        "methodology_parent_weights":      parent_weight_str,
        "methodology_sleeve_count":        sleeve_count,
        "methodology_ra_bench":            ra_bench_str,
        "methodology_benchmark_basket":    methodology_benchmark_basket,
        "methodology_drift_bands":         _drift_bands_sentence(strategic, strategic_order),
    }


# ── Main public function ──────────────────────────────────────────────────────

def report_dates(snapshot_captured_at: Optional[str],
                 now: Optional[datetime] = None) -> "tuple[str, Optional[str]]":
    """The cover's two dates, both in New York time: the day the report was generated
    and the day the quarter's prices were locked. On the public demo the server's clock
    is UTC, so its own date is a day ahead from 8 PM ET."""
    locked = None
    if snapshot_captured_at:
        locked = format_long_date(
            datetime.fromisoformat(snapshot_captured_at).astimezone(ET).date())
    return format_long_date(today_et(now)), locked


QUARTER_TILE_KEYS = ("portfolio_return_pct", "sp500_return_pct", "blended_return_pct",
                     "alpha_sp_str", "alpha_bl_str")


def locked_quarter_figures(quarter_label: str, start_date: str, end_date: str) -> dict:
    """A completed quarter's headline figures exactly as the PDF prints them, built
    by the PDF's own executive summary inside the quarter's lock (#383).

    The Performance page's "(locked)" tiles read this. They computed the quarter
    from the page's live series under a "locked" label with no lock behind it: a
    revision of a close inside the quarter after it locked moved them and not the
    report. #392 made the live series' quarter slice equal the report's quarter
    figure; the tiles read the lock anyway, because a tile labelled locked must read
    the lock even when the numbers agree. Takes the lock the report takes, capturing
    it first if none exists, so the first view of a quarter locks it just as the
    first report would. Raises LockCoverageError when the data does not yet reach the
    quarter's end."""
    quarter_id = label_to_quarter_id(quarter_label)
    snap = get_quarter_snapshot(quarter_id)[0]
    if snap is None:
        snap, _ = capture_quarter_snapshot(quarter_id)
    with snapshot_price_context(snap):
        summary = _build_executive_summary(start_date, end_date)
    return {k: summary[k] for k in QUARTER_TILE_KEYS}



# What each pending input is called in a pending line: (what must cover the quarter,
# its date clause, its missing clause). The French files and momentum share one.
_FRENCH_PENDING = ("the factor data", "the Fama-French factor data on file ends {}",
                   "no Fama-French factor data is on file for the quarter")
_PENDING_WORDS = {
    FF5_US: _FRENCH_PENDING, FF5_DEVELOPED_EXUS: _FRENCH_PENDING, UMD: _FRENCH_PENDING,
    HYG: ("the HYG price data", "the HYG price data on file ends {}",
          "no HYG price data is on file for the quarter"),
    # The cover's name for the input (#488, decided by the owner on October 16, 2026). It
    # was "the ETF fact-sheet data", a name from the withdrawn style box (#477): the file
    # holds fund durations only, and SCHP's comes from its N-CSRS, not a fact sheet.
    ETF_METADATA: ("the fund durations", "the fund durations on file are dated {}",
                   "no fund durations are on file"),
}
# The pending names that take a plural verb: "the fund durations cover the quarter".
_PLURAL_PENDING = frozenset({_PENDING_WORDS[ETF_METADATA][0]})


def _metadata_clause(pending_date: str, quarter_end: str) -> str:
    """The fund durations' waiting clause (#463): the date that disqualifies the file,
    and which way. The lock records the newest date when the file is too new for the
    quarter and the oldest when it is too old."""
    d, end = date.fromisoformat(pending_date), date.fromisoformat(quarter_end)
    start = date(end.year, end.month - 2, 1)
    if d > end:
        return (f"the newest fund durations on file are dated {format_long_date(d)}, "
                f"after the quarter ended {format_long_date(end)}")
    if d < start:
        return (f"the oldest fund durations on file are dated {format_long_date(d)}, "
                f"before the quarter began {format_long_date(start)}")
    return f"the fund durations on file are dated {format_long_date(d)}"


def _pending_note(snap, section: str, subject: str = "section") -> Optional[str]:
    """The pending line for a locked section whose inputs are still pending, or None.

    French publishes a month's factors about a month after it ends, so on October 1
    the Q3 factor and benchmark sections wait for them rather than lock on two-thirds
    of the quarter (#382). HYG and the fund durations wait the same way (#386),
    and the line names each input that is waiting, with its date."""
    pending = (getattr(snap, "inputs_pending", None) or {}) if snap is not None else {}
    waiting = [n for n in SECTION_INPUTS[section] if n in pending]
    if not waiting:
        return None
    groups: dict = {}
    for n in waiting:
        groups.setdefault(_PENDING_WORDS[n], []).append(pending[n])
    q_end = getattr(snap, "quarter_end", None)
    whats, clauses, bound_named = [], [], False
    for (what, dated, missing), ends in groups.items():
        whats.append(what)
        known = [e for e in ends if e]
        if known and q_end and (what, dated, missing) == _PENDING_WORDS[ETF_METADATA]:
            clauses.append(_metadata_clause(min(known), q_end))
            bound_named = True
            continue
        clauses.append(dated.format(format_long_date(min(known))) if known else missing)
    verb = "covers" if len(whats) == 1 and whats[0] not in _PLURAL_PENDING else "cover"
    closed = (f"; the quarter ended {format_long_date(q_end)}"
              if q_end and not (bound_named and len(clauses) == 1) else "")
    data = "; ".join(clauses)
    return (f"Pending: this {subject} locks when {' and '.join(whats)} {verb} the quarter. "
            f"{data[0].upper()}{data[1:]}{closed}.")


def _make_report_env() -> Environment:
    """Jinja environment for the PDF templates, with autoescape ON (audit #6).

    autoescape neutralizes HTML/script injection through any templated value —
    notably the visitor-supplied recipient name and any ticker / thesis / fund
    string. The trusted stylesheet is the one value that must pass through raw;
    the template marks it ``{{ css_content|safe }}`` so autoescape does not mangle
    the CSS.
    """
    return Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)


def generate_quarterly_report_bytes(
    start_date: str,
    end_date: str,
    recipient_name: str = "Matthew Orefice",
    is_demo: Optional[bool] = None,
) -> bytes:
    """
    Render a quarterly report and return the PDF as in-memory bytes — no file is
    written. This is the session-safe entry point (audit #6): the Streamlit page
    serves these bytes straight to st.download_button, so on shared Cloud
    infrastructure one visitor's report never lands on a shared disk path where
    another visitor's session could glob and download it.

    When zero trades exist, produces a structural report (SAA + macro only).
    `is_demo` defaults to the app's resolved TRACKER_MODE (src.config.IS_DEMO) so a
    report generated from the public demo is labeled demo/illustrative rather than
    as a real personal account; pass explicitly to override (e.g. in tests).
    """
    if is_demo is None:
        is_demo = IS_DEMO
    # The report documents ONE account (the self-directed taxable book); scope the
    # has-trades gate to it. Global (any account has any trade) would render the
    # scoped Performance/Attribution/Holdings sections as empty banners when only a
    # non-portfolio account carries trades; scoped, they are skipped instead (a
    # structural report). Scoped ⊆ global, so this can only flip True→False — it can
    # never make a currently-skipped section appear.
    report_acct = get_portfolio_account_id()
    with get_connection() as conn:
        trade_count = conn.execute(
            "SELECT COUNT(*) FROM trades WHERE account_id = ?", (report_acct,)
        ).fetchone()[0]
    has_trades = trade_count > 0

    period_label = _format_period_label(start_date, end_date)
    start_date = _measured_from(start_date, end_date)

    # Quarter-locking: use immutable snapshot prices for standard completed quarters so
    # that retroactive adj_close updates cannot shift historical report numbers.
    quarter_id = label_to_quarter_id(period_label)
    snap_df: Optional[pd.DataFrame] = None
    snapshot_captured_at: Optional[str] = None
    if quarter_id and is_quarter_complete(quarter_id):
        snap_df, snapshot_captured_at = get_quarter_snapshot(quarter_id)
        if snap_df is None:
            snap_df, snapshot_captured_at = capture_quarter_snapshot(quarter_id)
        else:
            # Lock any input the lock was still waiting on, if its data now covers
            # the quarter (#382). Inputs already locked never move.
            snap_df = complete_quarter_inputs(quarter_id) or snap_df

    # A section whose inputs have not covered the quarter renders as pending, with
    # the date its data ends, rather than locking on part of the quarter (#382).
    factor_pending = _pending_note(snap_df, "factor")
    bench_pending = _pending_note(snap_df, "benchmark")
    duration_pending = _pending_note(snap_df, "positioning", subject="duration figure")

    ctx = snapshot_price_context(snap_df) if snap_df is not None else nullcontext()
    with ctx:
        exec_data        = _build_executive_summary(start_date, end_date) if has_trades else None
        hold_data        = _build_holdings_section(end_date)              if has_trades else {"rows": [], "chart_b64": None}
        perf_data        = _build_performance_section(start_date, end_date) if has_trades else None
        attr_data        = _build_attribution_section(start_date, end_date) if has_trades else None
        pos_data         = (_build_positioning_section(end_date,
                                                       duration_pending=duration_pending)
                            if has_trades else None)
        factor_data      = (_build_factor_section(end_date)
                            if has_trades and not factor_pending else None)
        bench_attr_data  = (_build_benchmark_section(start_date, end_date)
                            if has_trades and not bench_pending else None)
        thesis_data      = _build_thesis_section(start_date, end_date, account_id=report_acct)
        # The methodology states the policy the figures were computed with: the lock's,
        # inside a quarter lock that holds one (#525).
        methodology_vars = _build_methodology_vars()
    # LIVE BY DESIGN, so built OUTSIDE the lock. Both read through today (the macro
    # dashboard, and candidate returns that include tickers the lock does not
    # carry); inside a working lock, the locked tickers' series would stop at the
    # quarter's end while the rest ran to today. They sat inside the block harmlessly
    # only while the lock reached no caller (#368).
    macro_data       = _build_macro_section()
    asset_eval_data  = _build_asset_eval_section()

    css_content = (TEMPLATES_DIR / "report_styles.css").read_text(encoding="utf-8")

    env  = _make_report_env()
    tmpl = env.get_template("quarterly_report.html")

    gen_date, snapshot_display = report_dates(snapshot_captured_at)

    inception_str   = get_inception_date(account_id=report_acct)
    si_days_report  = (date.fromisoformat(end_date) - date.fromisoformat(inception_str)).days

    # Data-frontier disclosure. Rendered ONLY when this report is the auto-selected
    # quarter AND that quarter was stepped back from the calendar's most recent one
    # because committed prices cannot reach its close. A custom date range is the
    # caller's explicit choice and gets no step-back explanation — the note would be
    # describing a decision the caller did not make.
    staleness_note: Optional[str] = None
    _capped = most_recent_reportable_quarter(inception_str)
    if _capped is not None and period_label == _capped[2]:
        staleness_note = quarter_staleness_note(inception_str)

    html_content = tmpl.render(
        css_content          = css_content,
        period_label         = period_label,
        recipient_name       = recipient_name,
        generation_date      = gen_date,
        snapshot_captured_at = snapshot_display,
        # Series the lock could not capture: read live, so the cover says so (#204).
        snapshot_gaps        = list(getattr(snap_df, "gaps", ()) or ()),
        staleness_note       = staleness_note,
        # Quarters that closed before the quarter-end lock rule are restated by it,
        # and say so; None for any other report (#368).
        restatement_note     = restatement_note(quarter_id, snap_df),
        # What this quarter's lock holds, from the lock's own lists, and the two
        # sections built outside it (#478 section 3). Every locked report carries it.
        lock_holds_note      = lock_holds_note(snap_df),
        # The methodology's Price Data entry says the same of the lock (#482).
        price_data_lock_note = price_data_lock_note(snap_df, snapshot_display),
        # A quarter reported with the undated duration table says so in this note,
        # which every quarter locked before #455 carries.
        inputs_restatement_note = (" ".join(filter(None, (
            inputs_restatement_note(quarter_id, snap_df),
            undated_durations_note(snap_df)))) or None),
        input_corrections_note = input_corrections_note(snap_df),
        # Which drift rule this period's Holdings table was read by, for its definition.
        drift_band_alone     = _band_alone(end_date),
        # The book's DRIP lots were rebuilt after this quarter locked (#406 item 12).
        lot_rebuild_note     = lot_rebuild_note(snap_df),
        # The equity style box was withdrawn and this lock restated (#468).
        style_box_withdrawn_note = style_box_withdrawn_note(snap_df),
        # The lock froze closes its book lacked, and was restated with them (#491).
        filled_closes_note   = filled_closes_note(snap_df),
        # The lock's gaps list was rewritten to remove a gap that was never one (#469).
        gap_corrections_note = gap_corrections_note(snap_df),
        # A lock from before #383 states the construction its benchmark figures used;
        # every other report states the rule in its methodology.
        benchmark_construction_note = benchmark_construction_note(snap_df),
        window_base_note     = window_base_note(snap_df, inception_str, end_date),
        blended_rule_note    = (None if benchmark_construction_note(snap_df)
                                else blended_rule_note()),
        factor_pending       = factor_pending,
        bench_pending        = bench_pending,
        has_trades           = has_trades,
        inception_date       = inception_str,
        si_days              = si_days_report,
        cover_sub_id         = _account_label(is_demo),
        report_disclaimer    = _report_disclaimer(is_demo),
        # Where CAPE comes from, in one wording for the pages and the PDF (#478 I07).
        cape_credit          = CAPE_CREDIT,
        exec           = exec_data,
        hold           = hold_data,
        perf           = perf_data,
        attr           = attr_data,
        pos            = pos_data,
        factor         = factor_data,
        bench_attr     = bench_attr_data,
        macro          = macro_data,
        thesis         = thesis_data,
        asset_eval     = asset_eval_data,
        # The book's policy recorded after this quarter locked (#525).
        policy_recorded_note = policy_recorded_note(snap_df),
        **methodology_vars,
    )

    return _render_pdf(html_content)


def generate_quarterly_report(
    start_date: str,
    end_date: str,
    recipient_name: str = "Matthew Orefice",
    output_path: Optional[Path] = None,
    is_demo: Optional[bool] = None,
) -> Path:
    """
    Generate a quarterly PDF report and WRITE it to disk, returning the Path.

    Retained for CLI / personal-mode / test use. The public Streamlit page does
    NOT call this — it uses generate_quarterly_report_bytes() and serves the bytes
    from memory, so no PDF is written to the shared Cloud filesystem (audit #6).
    When zero trades exist, produces a structural report (SAA + macro only).
    `is_demo` defaults to the app's resolved TRACKER_MODE (src.config.IS_DEMO) so a
    report generated from the public demo is labeled demo/illustrative rather than
    as a real personal account; pass explicitly to override (e.g. in tests).
    """
    if is_demo is None:
        is_demo = IS_DEMO
    pdf_bytes = generate_quarterly_report_bytes(
        start_date, end_date, recipient_name=recipient_name, is_demo=is_demo
    )
    if output_path is None:
        period_label = _format_period_label(start_date, end_date)
        _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        output_path = _REPORTS_DIR / _format_filename(start_date, end_date, period_label)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(pdf_bytes)
    return output_path
