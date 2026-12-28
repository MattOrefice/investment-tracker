"""Prose-vs-table consistency tests.

Section 4 of Phase 10. Verifies that:
1. prose_helpers functions obey their documented thresholds
2. DB-derived fractions used in prose (non-equity %, non-US equity %)
   are algebraically consistent with the underlying asset_classes table
3. Sleeve target weights referenced in the methodology paragraph match
   the DB values that the prose expressions pull from
"""
from __future__ import annotations

import sys
import pathlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from src.prose_helpers import percentile_label, significance_label


# ── significance_label unit tests ─────────────────────────────────────────────

def test_significance_label_1pct():
    """|t| >= 2.58 → 1% level."""
    assert significance_label(2.58) == "statistically significant at the 1% level"
    assert significance_label(-3.5) == "statistically significant at the 1% level"
    assert significance_label(10.0) == "statistically significant at the 1% level"


def test_significance_label_5pct():
    """1.96 <= |t| < 2.58 → 5% level."""
    assert significance_label(1.96) == "statistically significant at the 5% level"
    assert significance_label(2.57) == "statistically significant at the 5% level"
    assert significance_label(-2.0) == "statistically significant at the 5% level"


def test_significance_label_10pct():
    """1.65 <= |t| < 1.96 → marginal (10% level)."""
    assert significance_label(1.65) == "marginally significant (10% level)"
    assert significance_label(1.95) == "marginally significant (10% level)"
    assert significance_label(-1.7) == "marginally significant (10% level)"


def test_significance_label_not_significant():
    """|t| < 1.65 → not distinguishable from zero."""
    assert significance_label(0.0)  == "not statistically distinguishable from zero"
    assert significance_label(1.64) == "not statistically distinguishable from zero"
    assert significance_label(-1.0) == "not statistically distinguishable from zero"


def test_significance_label_monotone():
    """Higher |t| must never yield a weaker label."""
    thresholds = [0.5, 1.64, 1.65, 1.95, 1.96, 2.57, 2.58, 5.0]
    labels = [significance_label(t) for t in thresholds]
    tier_order = [
        "not statistically distinguishable from zero",
        "marginally significant (10% level)",
        "statistically significant at the 5% level",
        "statistically significant at the 1% level",
    ]
    tiers = [tier_order.index(lbl) for lbl in labels]
    assert tiers == sorted(tiers), f"Labels not monotone with t: {list(zip(thresholds, labels))}"


# ── percentile_label unit tests ────────────────────────────────────────────────

def test_percentile_label_extreme():
    """pct > 90 → historically extreme."""
    assert percentile_label(91) == "historically extreme"
    assert percentile_label(100) == "historically extreme"


def test_percentile_label_very_high():
    """75 < pct <= 90 → very high historically."""
    assert percentile_label(76) == "very high historically"
    assert percentile_label(90) == "very high historically"


def test_percentile_label_elevated():
    """55 < pct <= 75 → elevated historically."""
    assert percentile_label(56) == "elevated historically"
    assert percentile_label(75) == "elevated historically"


def test_percentile_label_near_median():
    """40 < pct <= 55 → near the historical median."""
    assert percentile_label(41) == "near the historical median"
    assert percentile_label(55) == "near the historical median"


def test_percentile_label_below_median():
    """25 < pct <= 40 → below the historical median."""
    assert percentile_label(26) == "below the historical median"
    assert percentile_label(40) == "below the historical median"


def test_percentile_label_historically_low():
    """pct <= 25 → historically low."""
    assert percentile_label(0)  == "historically low"
    assert percentile_label(25) == "historically low"


def test_percentile_label_monotone():
    """Higher percentile must yield a tier >= lower percentile."""
    vals = [0, 25, 26, 40, 41, 55, 56, 75, 76, 90, 91]
    labels = [percentile_label(v) for v in vals]
    tier_order = [
        "historically low",
        "below the historical median",
        "near the historical median",
        "elevated historically",
        "very high historically",
        "historically extreme",
    ]
    tiers = [tier_order.index(lbl) for lbl in labels]
    assert tiers == sorted(tiers), f"Percentile labels not monotone: {list(zip(vals, labels))}"


# ── DB-backed prose consistency tests ─────────────────────────────────────────

def test_identity_non_equity_fraction_algebraic_consistency():
    """1 - equity_weight == sum of non-equity parent weights (Income + Real Assets + Cash).

    The Performance page L291 computes _non_eq_pct = 1 - _saa_parents['Equity'].
    This must equal the sum of the other three parent weights. Verifies that the
    SAA table is internally consistent (no phantom allocation gap).
    """
    from src.db import get_connection

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NULL"
        ).fetchall()

    parents = {r["name"]: r["target_weight"] for r in rows}
    equity_wt = parents.get("Equity", None)
    assert equity_wt is not None, "Equity parent row missing from asset_classes"

    non_eq_from_complement = 1.0 - equity_wt
    non_eq_from_sum = sum(w for name, w in parents.items() if name != "Equity")

    assert abs(non_eq_from_complement - non_eq_from_sum) < 1e-9, (
        f"1 - Equity ({non_eq_from_complement:.4f}) != sum of other parents "
        f"({non_eq_from_sum:.4f}). SAA parent weights don't sum to 1."
    )


def test_identity_non_us_equity_fraction_matches_intl_plus_em():
    """Non-US equity fraction = Intl Developed + Emerging Markets target weights.

    The Performance page L292 computes _non_us_eq as the sum of these two
    sleeve target weights. This test checks that both sleeves exist in the DB
    and that their sum is the expected non-US equity fraction (27% for the
    current SAA).
    """
    from src.db import get_connection

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NOT NULL"
        ).fetchall()

    from src.sleeve_config import international_sleeves

    sleeves = {r["name"]: r["target_weight"] for r in rows}
    # DB-derived: the developed-international sleeves present in whatever book this
    # reads (one on personal, four on demo). Their combined weight is invariant.
    _intl = international_sleeves()
    _missing = [s for s in _intl if s not in sleeves]
    assert not _missing, f"international sleeves missing from asset_classes: {_missing}"
    intl_wt = sum(sleeves[s] for s in _intl)
    em_wt   = sleeves.get("Emerging Markets")

    assert intl_wt is not None, "international sleeves missing from asset_classes"
    assert em_wt   is not None, "'Emerging Markets' sleeve missing from asset_classes"

    non_us_eq = intl_wt + em_wt
    assert 0.20 < non_us_eq < 0.35, (
        f"Non-US equity fraction {non_us_eq:.2f} is outside the expected range [0.20, 0.35]. "
        "The SAA or the sleeve names may have changed."
    )


def test_prose_methodology_sleeve_keys_present():
    """All sleeve names used in the methodology paragraph exist in the SAA DB.

    The Performance page methodology paragraph references 'US Large Value',
    'US Small Cap', 'Emerging Markets', 'Real Assets', and 'TIPS' by name
    as dict keys in _saa_sleeves. If any sleeve is renamed or removed, the
    .get() calls fall back to hard-coded defaults — this test catches that.
    """
    from src.db import get_connection

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT name FROM asset_classes WHERE parent_id IS NOT NULL"
        ).fetchall()

    sleeve_names = {r["name"] for r in rows}
    required = {
        "US Large Value",
        "US Small Cap",
        "Emerging Markets",
        "Real Assets",
        "TIPS",
    }
    missing = required - sleeve_names
    assert not missing, (
        f"Sleeve names referenced in methodology paragraph are absent from DB: {missing}. "
        "Update the prose expressions in pages/2_Performance.py to match the new names."
    )


def test_prose_equity_parent_name_matches():
    """Equity parent name is 'Equity' — the key used in _saa_parents.get('Equity', ...)."""
    from src.db import get_connection

    with get_connection() as conn:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM asset_classes WHERE parent_id IS NULL"
        ).fetchall()]

    assert "Equity" in names, (
        f"'Equity' parent not found in asset_classes. Found: {names}. "
        "The Performance page prose uses _saa_parents.get('Equity', 0.72) — "
        "if the parent was renamed, the fallback default will be used silently."
    )


def test_prose_factor_profile_fi_caption_matches_weights():
    """FI sleeve caption weight percentages (60%/40%) are derived from fi_weights.

    pages/4_Factor_Profile.py renders the FI proportions inline using fi_weights, the
    regression's own weights (the SAA targets since #525). This test verifies the
    rendered string is well-formed and that VGIT carries more weight than SCHP
    (consistent with Core FI 6% > TIPS 4%).
    """
    from src.factors import fi_weights

    fi_tickers = ["VGIT", "SCHP"]
    pct_parts = [round(fi_weights().get(t, 0) * 100) for t in fi_tickers]

    assert sum(pct_parts) == 100, (
        f"FI caption weights don't sum to 100%: {pct_parts}. "
        "Check fi_weights in src/factors.py."
    )
    assert all(p > 0 for p in pct_parts), (
        f"FI caption has a zero-weight ticker: {list(zip(fi_tickers, pct_parts))}."
    )
    assert pct_parts[0] > pct_parts[1], (
        f"Expected VGIT weight > SCHP weight (Core FI 6% > TIPS 4%); "
        f"got VGIT={pct_parts[0]}% SCHP={pct_parts[1]}%."
    )


def _db_target_shares(tickers) -> "dict[str, float]":
    """Each ticker's sleeve target over the sum of theirs, read here with SQL of its own,
    not through the code under test."""
    from src.db import get_connection
    marks = ",".join("?" * len(tickers))
    with get_connection() as conn:
        rows = conn.execute(f"""
            SELECT s.ticker, ac.target_weight
            FROM securities s
            JOIN asset_classes ac ON s.asset_class_id = ac.asset_class_id
            WHERE s.ticker IN ({marks}) AND ac.parent_id IS NOT NULL
        """, tuple(tickers)).fetchall()
    db_wts = {r["ticker"]: r["target_weight"] for r in rows}
    assert sorted(db_wts) == sorted(tickers), f"a fund has no sleeve: {sorted(db_wts)}"
    total = sum(db_wts[t] for t in tickers)
    return {t: db_wts[t] / total for t in tickers}


def test_prose_fi_weights_come_from_the_db_targets():
    """The FI sleeve regression's weights are Core Fixed Income's and TIPS's targets
    (#525). They were the constant _FI_WEIGHTS, which this test held to the book; now a
    target change reaches the regression with no code change. On the demo book the
    targets are 6 and 4 ninety-eighths, so the weights are 60/40, bit for bit."""
    from src.factors import fi_weights
    weights = fi_weights()
    assert weights == _db_target_shares(["VGIT", "SCHP"])
    assert list(weights) == ["VGIT", "SCHP"], "the order the return series sums in"
    assert weights == {"VGIT": 0.6, "SCHP": 0.4}


def test_prose_us_weights_come_from_the_db_targets():
    """The US equity sleeve regression's weights are its four funds' sleeve targets
    (#525). They were the constant _SAA_US (17/15/9/8 of 49), which this test held to
    the book. On the demo book the targets are 17, 15, 9 and 8 ninety-eighths, so the
    weights are those of 49: SPHQ's and VTV's bit for bit, VOO's and AVUV's within one
    unit in the last place (the stored targets are not the nearest doubles to 17/98
    and 8/98)."""
    from src.factors import us_weights
    weights = us_weights()
    assert weights == _db_target_shares(["VOO", "SPHQ", "VTV", "AVUV"])
    assert list(weights) == ["VOO", "SPHQ", "VTV", "AVUV"], "the order the series sums in"
    for ticker, parts in {"VOO": 17, "SPHQ": 15, "VTV": 9, "AVUV": 8}.items():
        assert abs(weights[ticker] - parts / 49) <= 6e-17, ticker


def test_prose_methodology_has_no_hardcoded_weight_defaults():
    """pages/2_Performance.py must resolve SAA weights with NO hardcoded fallback.

    INVERTED (PR #1c). This test previously asserted those fallback defaults MATCHED
    the live DB target_weight, extracting the literals from the page source. It
    guarded a mechanism that no longer exists: the page now resolves every SAA weight
    through _require_saa_weight(), which RAISES on an unresolvable name.

    Why the fallbacks went (#127, #1c). Each default was BIT-IDENTICAL to its live
    target — enforced by the very assertion this replaces — so a renamed, split, or
    removed sleeve rendered the stale weight into the prose with no error and nothing
    visibly different. Only membership distinguished a fallback from a correct lookup;
    the value could not. Keeping them in sync did not make the fallback safe, it made
    its silence GUARANTEED.

    So do not reintroduce a default as a fix for a KeyError/ValueError here. The
    lookups raise now, which means a default can no longer be stale — it can only be
    silent. If a sleeve was split or renamed, update the prose to name the new
    sleeves. This test fails if the pattern returns.
    """
    import re

    perf_page = pathlib.Path(__file__).resolve().parent.parent / "pages" / "2_Performance.py"
    source = perf_page.read_text(encoding="utf-8")

    # Same extraction as before, asserted EMPTY rather than matched against the DB.
    pattern = re.compile(
        r"_saa_(?:parents|sleeves)\.get\(\s*['\"]([^'\"]+)['\"]\s*,\s*([^)]+)\)"
    )
    matches = pattern.findall(source)
    assert not matches, (
        "pages/2_Performance.py resolves SAA weights with hardcoded fallback "
        f"defaults again: {[(n, d.strip()) for n, d in matches]}. Use "
        "_require_saa_weight(), which raises and names the missing sleeve. A default "
        "here is bit-identical to the live target, so if it ever fires it renders a "
        "stale weight with no error and no visible change — see #127 / #1c."
    )

    # The sanctioned accessor must still be the one in use, or the guard above passes
    # vacuously on a page that resolves nothing at all.
    assert "_require_saa_weight(" in source, (
        "pages/2_Performance.py no longer calls _require_saa_weight() — the raising "
        "accessor was removed, so this guard would pass vacuously."
    )


# ── Phase 12.1 additions ───────────────────────────────────────────────────────

def test_prose_pdf_methodology_parent_weights_match_db():
    """PDF methodology section parent weight string is DB-derived, not hardcoded.

    templates/quarterly_report.html renders {{ methodology_parent_weights }} from
    _build_methodology_vars(), which lists STRATEGIC parents (target_weight > 0).
    Phase 38a: cash is operational float (target 0), so the string is the three
    strategic parents (Equity / Income / Real Assets) and they sum to 100%.
    """
    import re
    from src.db import get_connection

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT name, target_weight FROM asset_classes "
            "WHERE parent_id IS NULL AND target_weight > 0 ORDER BY asset_class_id"
        ).fetchall()

    result = " / ".join(
        f"{r['name']} {round(r['target_weight'] * 100):.0f}%"
        for r in rows
    )

    for cat in ("Equity", "Income", "Real Assets"):
        assert cat in result, (
            f"Parent category '{cat}' missing from methodology weight string: '{result}'"
        )
    assert "Cash" not in result, (
        f"Cash should be operational (untargeted), not in the strategic parent string: '{result}'"
    )

    pcts = [int(m) for m in re.findall(r"(\d+)%", result)]
    assert sum(pcts) == 100, (
        f"Parent weights in methodology string don't sum to 100%: {result}"
    )


def test_prose_pdf_methodology_sleeve_count_matches_db(use_demo_db):
    """PDF methodology section sleeve count (12) is DB-derived, not hardcoded.

    Pins the demo book (use_demo_db): the 12-sleeve count is the demo taxonomy;
    the personal book keeps 9 until the personal restructure lands.


    templates/quarterly_report.html renders {{ methodology_sleeve_count }} from
    _build_methodology_vars(), which counts STRATEGIC sleeves (target_weight > 0).
    Phase 38a: cash is operational float (target 0), so cash is excluded.
    Phase 39: the developed-international sleeve split into four, taking the
    strategic count from 9 to 12. The template renders the count from the DB, so
    only this pin moves — it exists so a taxonomy change triggers review.
    """
    from src.db import get_connection

    with get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM asset_classes WHERE parent_id IS NOT NULL AND target_weight > 0"
        ).fetchone()[0]

    assert count == 12, (
        f"Expected 12 strategic SAA sleeves in asset_classes, got {count}. "
        "If the SAA taxonomy changed, update the methodology template and this test."
    )


def test_prose_pdf_real_assets_benchmark_caption_matches_source():
    """Real Assets benchmark description in PDF template matches _sleeve_benchmarks().

    templates/quarterly_report.html renders {{ methodology_ra_bench }} derived
    from _sleeve_benchmarks()["Real Assets"] in src/benchmarks.py. This test
    verifies the benchmark uses VNQ + DBC (not DJP which was delisted 2020)
    and that the 60/40 split is intact. Note: the portfolio holds PDBC (no-K-1);
    DBC is deliberately used as the benchmark for long price history.
    """
    from src.benchmarks import _sleeve_benchmarks

    ra = _sleeve_benchmarks().get("Real Assets")
    assert ra is not None, "'Real Assets' key missing from _sleeve_benchmarks()"
    assert len(ra) == 2, (
        f"Expected 2 tickers in Real Assets benchmark, got {len(ra)}: {ra}"
    )

    tickers = [t for t, _w in ra]
    weights = [w for _t, w in ra]
    weight_map = dict(zip(tickers, weights))

    assert "VNQ" in tickers, f"VNQ not in Real Assets benchmark tickers: {tickers}"
    assert "DBC" in tickers, (
        f"DBC not in Real Assets benchmark tickers: {tickers}. "
        "DJP was delisted 2020; benchmark should use DBC. "
        "If DBC was also replaced, update _sleeve_benchmarks() and this test."
    )
    assert abs(sum(weights) - 1.0) < 1e-9, (
        f"Real Assets benchmark weights don't sum to 1.0: {weights}"
    )
    assert abs(weight_map["VNQ"] - 0.6) < 1e-9 and abs(weight_map["DBC"] - 0.4) < 1e-9, (
        f"Expected 60/40 VNQ/DBC split; got {weight_map}. "
        "Update _sleeve_benchmarks() in src/benchmarks.py."
    )


def test_prose_saa_real_assets_db_label_matches_computed_split():
    """asset_classes.benchmark_ticker for Real Assets matches the computed split.

    pages/1_SAA.py renders the sleeve-level (parent_id IS NOT NULL) Real Assets
    row's benchmark_ticker straight from the DB. That label is a separate copy
    of the same truth as _sleeve_benchmarks()["Real Assets"] in src/benchmarks.py
    (the actual computation) — a prior migration desynced them, writing a 50/50
    label while the computation stayed 60/40. This test compares the DB label
    against the computed split directly rather than pinning either as a fresh
    literal, so the two sources can't silently diverge again.
    """
    from src.db import get_connection
    from src.benchmarks import _sleeve_benchmarks

    with get_connection() as conn:
        row = conn.execute(
            "SELECT benchmark_ticker FROM asset_classes "
            "WHERE name = 'Real Assets' AND parent_id IS NOT NULL"
        ).fetchone()

    assert row is not None, "No sleeve-level 'Real Assets' row found in asset_classes"
    label = row["benchmark_ticker"]

    computed = _sleeve_benchmarks()["Real Assets"]
    expected_label = " + ".join(f"{t} ({w:.0%})" for t, w in computed)

    assert label == expected_label, (
        f"asset_classes.benchmark_ticker for Real Assets is {label!r}, but the "
        f"computed benchmark split (_sleeve_benchmarks()['Real Assets']) is "
        f"{computed} — expected DB label {expected_label!r}. The DB label has "
        "drifted from the computation; fix the migration in src/db.py, not this test."
    )


def test_prose_pdf_drift_thresholds_match_db():
    """The configured book's sleeves hold two tolerance bands, 200 and 300 bps.

    The PDF's Drift Status rule assumed exactly these two tiers until #426; it now names
    each sleeve's band from the policy, whatever bands it holds
    (test_the_pdf_drift_rule_names_each_sleeves_band_from_the_policy). This keeps the
    book's own two-band structure in view.
    """
    from src.db import get_connection

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT CAST(ROUND(tolerance_band * 10000) AS INTEGER) AS band_bps "
            "FROM asset_classes WHERE parent_id IS NOT NULL ORDER BY band_bps"
        ).fetchall()

    band_bps_vals = [r["band_bps"] for r in rows]

    assert len(band_bps_vals) == 2, (
        f"Expected exactly 2 distinct tolerance bands, got {len(band_bps_vals)}: {band_bps_vals}. "
        "PDF drift prose assumes a two-tier band structure."
    )
    assert 200 in band_bps_vals, (
        f"Expected a 200 bps (±2%) tolerance band; found: {band_bps_vals}. "
        "Update _build_methodology_vars() fallback and the methodology template."
    )
    assert 300 in band_bps_vals, (
        f"Expected a 300 bps (±3%) tolerance band; found: {band_bps_vals}. "
        "Update _build_methodology_vars() fallback and the methodology template."
    )


def test_the_pdf_drift_rule_names_each_sleeves_band_from_the_policy(tmp_path):
    """On the frozen book in every mode: its policy holds the case the old rule
    misstated, which the configured book need not."""
    from tests.conftest import pin_today, point_at_frozen_book, unpin_leftovers
    with pytest.MonkeyPatch.context() as mp:
        pin_today(mp)
        point_at_frozen_book(mp, tmp_path)
        _the_drift_rule_names_each_sleeves_band()
    unpin_leftovers()


def _the_drift_rule_names_each_sleeves_band():
    """The methodology's Drift Status rule names each sleeve's tolerance band from the
    policy, as the Drift Status column applies it (#426, decided by the owner on
    October 15, 2026).

    It stated a size rule: ±300 bps for sleeves with a target of 10% or more, ±200 bps
    for smaller ones, with the cutoff typed as _TOLERANCE_BAND_LARGE_CUTOFF_PCT = 10 so
    that it was not inferred from the data. Real Assets, a 10.2% target with a 200 bps
    band, does not follow it, while the column applied its 200 bps. The sentence now
    names the bands, so there is no cutoff to infer and no exception to leave out.
    """
    import re
    from src import policy
    from src.reports import TEMPLATES_DIR, _build_methodology_vars
    from jinja2 import Environment

    sleeves = [r for r in policy.sleeves() if r["target_weight"] > 0]
    bands = {r["name"]: round(r["tolerance_band"] * 10_000) for r in sleeves}
    assert any(bands[r["name"]] == 200 and r["target_weight"] >= 0.10 for r in sleeves), (
        "premise: a sleeve with a 10% target or more holds a 200 bps band")
    sentence = _build_methodology_vars()["methodology_drift_bands"]
    named, other_band = {}, None
    for clause in sentence.split("; "):
        band, who = re.fullmatch(r"±(\d+) bps for (.+)", clause).groups()
        if who in ("every other sleeve", "every sleeve"):
            other_band = int(band)
        else:
            for name in re.split(r", | and ", who):
                named[name] = int(band)
    for name, band in bands.items():
        assert named.get(name, other_band) == band, (name, band, sentence)
    assert set(named) < set(bands), sentence

    tpl = (TEMPLATES_DIR / "quarterly_report.html").read_text(encoding="utf-8")
    block = re.search(r"<dt>Drift Status</dt>\s*<dd>.*?</dd>", tpl, re.S).group(0)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", Environment(autoescape=True)
                  .from_string(block).render(**_build_methodology_vars())))
    assert re.sub(r"\s+", " ", sentence) in text and "smaller sleeves" not in text, text


# ── Phase 13 additions — SAA investment thesis paragraph ─────────────────────

def test_saa_thesis_has_no_hardcoded_weight_defaults():
    """pages/1_SAA.py must resolve thesis weights with NO hardcoded fallback.

    INVERTED (PR #1c). This test previously asserted the next(..., fallback) defaults
    in the investment-thesis paragraph MATCHED the live DB target_weight, extracting
    the literals from the page source. It guarded a mechanism that no longer exists:
    the page now resolves every weight through _require_weight(), which RAISES on an
    unresolvable name.

    Why the fallbacks went (#127, #1c). Each default was BIT-IDENTICAL to its live
    target — enforced by the very assertion this replaces — so a renamed, split, or
    removed sleeve rendered the stale weight into the thesis prose with no error and
    nothing visibly different. Only membership distinguished a fallback from a correct
    lookup; the value could not. Keeping them in sync did not make the fallback safe,
    it made its silence GUARANTEED.

    So do not reintroduce a default as a fix for a StopIteration/ValueError here. The
    lookups raise now, which means a default can no longer be stale — it can only be
    silent. If a sleeve was split or renamed, rewrite the thesis prose to name the new
    sleeves. This test fails if the pattern returns.
    """
    import re

    saa_page = pathlib.Path(__file__).resolve().parent.parent / "pages" / "1_SAA.py"
    source = saa_page.read_text(encoding="utf-8")

    # Same extraction as before, asserted EMPTY rather than matched against the DB.
    pattern = re.compile(
        r'\[?"name"\]\s*==\s*"([^"]+)"\)\s*,\s*([\d.]+\s*/\s*[\d.]+|[\d.]+)\s*\)'
    )
    matches = pattern.findall(source)
    assert not matches, (
        "pages/1_SAA.py resolves thesis weights with hardcoded fallback defaults "
        f"again: {matches}. Use _require_weight(), which raises and names the missing "
        "sleeve. A default here is bit-identical to the live target, so if it ever "
        "fires it renders a stale weight with no error and no visible change — see "
        "#127 / #1c."
    )

    assert "_require_weight(" in source, (
        "pages/1_SAA.py no longer calls _require_weight() — the raising accessor was "
        "removed, so this guard would pass vacuously."
    )


def test_saa_thesis_cape_label_matches_computed_percentile():
    """CAPE language in the SAA thesis paragraph is consistent with percentile_label() output.

    pages/1_SAA.py calls _load_cape_label() which computes the CAPE percentile from the
    Shiller dataset and passes it through percentile_label(). This test verifies:
    1. The cached CAPE series produces a valid percentile (not NaN / degenerate).
    2. The resulting label is one of the recognized qualitative buckets.
    3. CAPE is above the historical median (a sanity check — at 40x it should be far above).
    """
    from src.shiller import get_cape_series
    from src.macro import percentile
    from src.prose_helpers import percentile_label

    VALID_LABELS = {
        "historically low",
        "below the historical median",
        "near the historical median",
        "elevated historically",
        "very high historically",
        "historically extreme",
    }

    s = get_cape_series()
    cv = float(s.dropna().iloc[-1])
    pct = percentile(s.dropna(), cv)
    label = percentile_label(pct)

    assert label in VALID_LABELS, (
        f"percentile_label({pct:.1f}) returned '{label}', not in {VALID_LABELS}. "
        "SAA thesis uses this label dynamically — check percentile_label() thresholds in "
        "src/prose_helpers.py."
    )
    assert pct > 50, (
        f"CAPE at {cv:.1f}x is at only the {pct:.0f}th historical percentile — below the median. "
        "At sub-median CAPE, the SAA thesis claim of 'elevated valuations' is questionable. "
        "Review the thesis paragraph in pages/1_SAA.py."
    )


def test_saa_thesis_readings_this_high_still_describe_cape():
    """Soft-warning test: the SAA thesis's static 'readings this high' sentence should be
    reviewed if current CAPE drops below 35.

    pages/1_SAA.py says, after the derived CAPE sentence, that 'readings this high have been
    followed by low or negative real returns over the next 10 years'. Its evidence is the 34
    months in Shiller's December 4, 2026 file with a CAPE of 35 or more and ten years of data
    after them, so below 35 the sentence claims more than that evidence shows. It named 40
    until December 2026, while CAPE stood at 38.3. This test does NOT fail CI: it issues a
    pytest warning when the cached CAPE drops below 35, signaling that the static sentence
    may need updating.
    """
    import warnings
    from src.shiller import get_cape_series

    REVIEW_THRESHOLD = 35.0

    try:
        s = get_cape_series()
        cv = float(s.dropna().iloc[-1])
    except Exception:
        return  # CAPE data unavailable — skip silently

    if cv < REVIEW_THRESHOLD:
        warnings.warn(
            f"Current CAPE ({cv:.1f}x) has dropped below {REVIEW_THRESHOLD}x, where the "
            "evidence for the SAA thesis's static 'readings this high have been followed by "
            "low or negative real returns' sentence (pages/1_SAA.py) stops. Review it: it may "
            "no longer describe current valuation conditions. The valuation sentence before "
            "it, and its precedent years, are derived.",
            UserWarning,
            stacklevel=2,
        )


# ── Phase 38a — ex-cash SAA guards ─────────────────────────────────────────────

def test_sleeve_weights_match_db(use_demo_db):
    """The two SAA target sources must agree (Phase 38a risk #2).

    src.asset_evaluation's ex-cash MV-analysis weights must equal the DB strategic
    targets sleeve-for-sleeve, so a change to one cannot silently diverge from the
    other. The benchmark-proxy subsystem abbreviated 'International ...' to
    'Intl ...' until audit item 13; the names are now the DB's, so this map is the
    identity it must stay. Pins the demo book (use_demo_db): it
    carries the full 12-sleeve taxonomy this asserts. asset_evaluation derives its
    maps at import (mode-frozen), so we re-derive under the pinned demo DB rather
    than read the module constant captured under the personal default.
    """
    from src.db import get_connection
    import src.asset_evaluation as ae
    _, SLEEVE_WEIGHTS = ae._derive_sleeve_maps()

    _AE_TO_DB = {
        "US Large Core":     "US Large Core",
        "US Large Quality":  "US Large Quality",
        "US Large Value":    "US Large Value",
        "US Small Cap":      "US Small Cap",
        "International Core":         "International Core",
        "International Quality":      "International Quality",
        "International Large Value":  "International Large Value",
        "International Small Value":  "International Small Value",
        "Emerging Markets":  "Emerging Markets",
        "Core Fixed Income": "Core Fixed Income",
        "TIPS":              "TIPS",
        "Real Assets":       "Real Assets",
    }

    with get_connection() as conn:
        db = {
            r["name"]: r["target_weight"]
            for r in conn.execute(
                "SELECT name, target_weight FROM asset_classes "
                "WHERE parent_id IS NOT NULL AND target_weight > 0"
            ).fetchall()
        }

    assert len(SLEEVE_WEIGHTS) == 12, f"Expected 12 ex-cash sleeve weights, got {len(SLEEVE_WEIGHTS)}"
    assert len(db) == 12, f"Expected 12 strategic DB sleeves, got {len(db)}"
    for ae_name, db_name in _AE_TO_DB.items():
        assert db_name in db, f"DB strategic sleeve '{db_name}' missing"
        assert abs(SLEEVE_WEIGHTS[ae_name] - db[db_name]) < 1e-6, (
            f"SLEEVE_WEIGHTS['{ae_name}']={SLEEVE_WEIGHTS[ae_name]:.6f} != "
            f"DB '{db_name}'={db[db_name]:.6f}. The two SAA target sources diverged — "
            "update src/asset_evaluation.py and/or the DB/seed together."
        )


def _cents(dollars: float) -> int:
    return round(dollars * 100)


def _assert_cash_bridge(attrs: dict) -> None:
    """invested_value = total_value − cash_mv, to the precision the attrs carry.

    get_sleeve_weights_on_date computes invested = total − cash_mv UNROUNDED, then
    rounds all three to cents SEPARATELY. The difference below is therefore a whole
    number of cents, and three roundings of at most half a cent each bound it by 1.5
    cents, so the only values it can take are 0 and ±1 cent. A one-cent drift is the
    rounding. Two cents or more is a broken sum. Compared in integer cents, because
    in dollars the 1-cent case lands a float's width either side of 0.01, which is
    how the old strict `< 0.01` failed on an unchanged SHA (#359).
    """
    drift = _cents(attrs["invested_value"]) - (
        _cents(attrs["total_value"]) - _cents(attrs["cash_mv"]))
    assert abs(drift) <= 1, (
        f"invested_value {attrs['invested_value']} != total_value "
        f"{attrs['total_value']} - cash_mv {attrs['cash_mv']}: off by {drift} cents, "
        "more than three cent-roundings can produce"
    )


# The values the CI push run of 35e23af produced (run 36026519453, attempt 1): the
# rounding drift at exactly one cent, which the old check read as 0.010000000000218.
_CI_FLAKE = {"invested_value": 1334.56, "total_value": 1355.65, "cash_mv": 21.08}


def test_the_bridge_accepts_the_rounding_that_failed_ci():
    """#359. The old check rejected this; the rounding produced it legitimately."""
    old = abs(_CI_FLAKE["invested_value"]
              - (_CI_FLAKE["total_value"] - _CI_FLAKE["cash_mv"])) < 0.01
    assert old is False, "the case no longer reproduces the old failure"
    _assert_cash_bridge(_CI_FLAKE)


@pytest.mark.parametrize("invested", [1334.55, 1334.59, 1355.65],
                         ids=["2-cents-under", "2-cents-over", "cash-not-subtracted"])
def test_the_bridge_still_rejects_a_broken_sum(invested):
    """Two cents is the smallest drift rounding cannot produce, so it must fail, as
    must the gross break (cash never subtracted)."""
    with pytest.raises(AssertionError, match="more than three cent-roundings"):
        _assert_cash_bridge({**_CI_FLAKE, "invested_value": invested})


def _frozen_conftest(config):
    return next(p for p in config.pluginmanager.get_plugins()
                if getattr(p, "FROZEN_TODAY", None) is not None)


def test_ex_cash_denominator_drops_cash_and_sums_to_one(pytestconfig, tmp_path):
    """get_sleeve_weights_on_date measures strategic weights ex-cash (Phase 38a).

    Cash / SPAXX must NOT be a strategic row; the strategic weights are a share of
    invested value (sum ~1.0); operational cash is exposed on .attrs with
    invested_value = total_value - cash_mv.

    On #342's frozen book, offline, with today pinned. It used to read the configured
    book at date.today(): live prices in CI, so the rounding drift moved with the
    market and an unchanged SHA went red then green (#359).
    """
    conftest = _frozen_conftest(pytestconfig)
    try:
        with pytest.MonkeyPatch.context() as mp:
            conftest.pin_today(mp)
            conftest.point_at_frozen_book(mp, tmp_path)
            # Imported AFTER the pin, which replaces datetime.date: a name bound before
            # it keeps the real class, and this test then passed the machine's date
            # while saying today was pinned (#497).
            from datetime import date
            from src.holdings import get_sleeve_weights_on_date
            assert date.today() == conftest.FROZEN_TODAY, "premise: the pin reaches this date"
            sw = get_sleeve_weights_on_date(date.today().isoformat())
    finally:
        conftest.unpin_leftovers()

    # PREMISE: the frozen book holds SPAXX, so there is cash to exclude.
    assert not sw.empty, "the frozen book produced no sleeve weights"
    assert sw.attrs.get("cash_mv", 0) > 0, "the frozen book holds no cash; the ex-cash split is untested"

    assert "Cash / SPAXX" not in sw.index, "cash must be excluded from strategic rows"
    assert abs(sw["Actual Weight"].sum() - 1.0) < 0.01, (
        f"ex-cash strategic weights should sum to ~1.0, got {sw['Actual Weight'].sum():.4f}"
    )
    for key in ("total_value", "cash_mv", "invested_value", "cash_weight_of_total"):
        assert key in sw.attrs, f"operational-cash attr '{key}' missing from sleeve frame"
    _assert_cash_bridge(sw.attrs)


# ── Stale nine/ten-sleeve strings must not return to rendered prose ────────────
# The 2026-07 sweep removed hardcoded pre-restructure strings ("10-sleeve",
# "9 strategic sleeves", "27% ... (VEA + IEMG)", "19% weight") from prose that
# renders on the 12-sleeve demo book. These are source-text guards: the numbers
# are DB-derived now, and a literal reappearing means a regression to a frozen
# taxonomy.

_PAGES_DIR = pathlib.Path(__file__).resolve().parent.parent / "pages"
_ROOT_DIR  = pathlib.Path(__file__).resolve().parent.parent


def test_macro_usd_prose_has_no_frozen_non_us_figures():
    src = (_PAGES_DIR / "3_Macro.py").read_text(encoding="utf-8")
    assert "VEA + IEMG" not in src, (
        "Macro page re-hardcodes the old two-ticker non-US book (VEA + IEMG)"
    )
    assert "27% non-US" not in src, (
        "Macro page re-hardcodes the pre-restructure 27% non-US figure — "
        "derive it via _non_us_equity_pct()"
    )


def test_saa_cash_note_sleeve_count_is_derived():
    src = (_PAGES_DIR / "1_SAA.py").read_text(encoding="utf-8")
    assert "the 9 strategic" not in src, (
        "SAA cash note re-hardcodes the personal book's sleeve count — "
        "derive it from sub_classes"
    )


def test_seed_vea_rationale_has_no_frozen_weight():
    src = (_ROOT_DIR / "src" / "seed_securities.py").read_text(encoding="utf-8")
    assert "19% weight" not in src, (
        "VEA holding rationale re-hardcodes the old undivided International "
        "Developed weight"
    )


def test_demo_db_vea_rationale_matches_seed():
    """The committed demo.db must carry the seed's VEA rationale (no stale 19%)."""
    import sqlite3

    conn = sqlite3.connect(_ROOT_DIR / "data" / "demo.db")
    try:
        row = conn.execute(
            "SELECT holding_rationale FROM securities WHERE ticker = 'VEA'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert "19% weight" not in row[0], (
        "demo.db VEA rationale is stale — run tools/migrate_demo_vea_rationale.py"
    )


def test_readme_has_no_hardcoded_sleeve_count():
    """README prose is count-free by design — it cannot be DB-derived, so any
    literal sleeve count in it goes stale on the next restructure."""
    src = (_ROOT_DIR / "README.md").read_text(encoding="utf-8")
    assert "10-sleeve" not in src, "README re-hardcodes a sleeve count"
    assert "12-sleeve" not in src, (
        "README hardcodes the demo book's count — reword count-free instead"
    )


def test_correlations_history_prose_is_derived():
    """The Correlations page derives its history/universe prose from the data;
    these literals froze the personal 9-sleeve world into demo renders."""
    src = (_PAGES_DIR / "9_Correlations.py").read_text(encoding="utf-8")
    assert "9-sleeve common window" not in src, (
        "Correlations page re-hardcodes the 9-sleeve history caption"
    )
    assert "the six equity sleeves" not in src, (
        "Correlations page re-hardcodes the personal book's equity-sleeve count"
    )
    assert "SPY, QUAL, IWD, IWM, EFA, EEM, IEF, TIP" not in src, (
        "Correlations methodology re-hardcodes the nine-benchmark ticker list — "
        "derive it from _SLEEVES"
    )
