"""Household account display, look-through, and aggregation helpers.

Accounts are keyed by pseudonym; raw Fidelity account numbers are never
stored or joined on (ingestion resolves them to pseudonyms). UI code renders
display_name and never surfaces the join key.
"""
import re
from pathlib import Path

import pandas as pd

from src.ingestion.fidelity import is_pending_activity
from src.prose_helpers import and_list

# Fidelity's reported returns are typed in by hand, in private/ (gitignored). The files of
# the same names in data/seed/ hold made-up figures that only show the format: the page
# read those, and printed them under "Returns as reported by Fidelity".
RETURNS_DIR = Path(__file__).resolve().parent.parent / "private"
_PERF_COLS  = ["account_pseudonym", "return_type", "period", "return_pct", "si_start_date", "source"]
_BENCH_COLS = ["benchmark_name", "period", "return_pct", "as_of_range", "source"]
_PERF_PERIODS = ("1M", "3M", "YTD", "1Y", "3Y", "5Y", "SI")


def exclude_non_household_positions(
    positions_df: pd.DataFrame, accounts_df: pd.DataFrame,
) -> pd.DataFrame:
    """Drop positions belonging to accounts flagged ``included_in_household=0``.

    Some accounts hold money that is not a household asset — e.g. unvested,
    forfeitable employer contributions — and must never enter a total,
    allocation, or liquidity calc. This is the single point every personal-mode
    page calls right after loading ``positions_df``/``accounts_df``, so every
    downstream consumer sees the same, already-filtered household consistently
    rather than each re-deriving its own exclusion.

    An ``accounts_df`` with no ``included_in_household`` column RAISES: it means
    the accounts frame was loaded from a schema that predates the exclusion flag,
    and silently returning every position would fail OPEN — pulling forfeitable /
    non-household money into totals with no signal. That is a schema error to fix
    at the source, not a state to paper over by including everything.
    """
    if "included_in_household" not in accounts_df.columns:
        raise ValueError(
            "exclude_non_household_positions: accounts_df has no "
            "'included_in_household' column. The accounts table predates the "
            "household-exclusion flag; migrate it (add the column) rather than "
            "aggregating every account — a missing flag must not silently "
            "include forfeitable/non-household money."
        )
    excluded = set(
        accounts_df.loc[accounts_df["included_in_household"] == 0, "pseudonym"].dropna()
    )
    if not excluded:
        return positions_df
    return positions_df[~positions_df["pseudonym"].isin(excluded)].copy()


def look_through_position(
    symbol: str,
    dollar_value: float,
    compositions_df: pd.DataFrame,
    securities_df: pd.DataFrame,
) -> pd.DataFrame:
    """Decompose a holding into sleeve-level dollar values.

    If the symbol has rows in compositions_df, expands into N rows where each
    row's dollar_value = input * weight. Rows sum to input dollar_value
    (within floating-point rounding).

    If no composition exists, returns a single row using the security's
    sleeve_category from securities_df.

    The export's pending-activity line (``is_pending_activity``) is cash in its
    account: one row in the ``cash`` sleeve, with no securities row needed (#705).

    Raises ValueError if the symbol has neither a composition nor a
    sleeve_category — this is a hard guard against silent mis-aggregation.
    """
    if is_pending_activity(symbol):
        return pd.DataFrame([{"sleeve": "cash", "dollar_value": dollar_value}])
    comp = compositions_df[compositions_df["fund_symbol"] == symbol]
    if not comp.empty:
        return pd.DataFrame({
            "sleeve":       comp["underlying_sleeve"].values,
            "dollar_value": dollar_value * comp["weight"].values,
        })

    sec_match = securities_df[securities_df["ticker"] == symbol]
    if not sec_match.empty:
        sleeve = sec_match.iloc[0].get("sleeve_category")
        if sleeve:
            return pd.DataFrame([{"sleeve": sleeve, "dollar_value": dollar_value}])

    raise ValueError(
        f"look_through_position: no composition or sleeve_category for symbol {symbol!r}. "
        "Ensure the symbol is loaded in securities and fund_compositions tables."
    )


def _taxonomy_roots(asset_classes_df: pd.DataFrame):
    """(root_of, parent, roots): a class id's root NAME, each id's parent id (None
    for a root), and the set of root names."""
    ac = asset_classes_df.set_index("asset_class_id")
    parent = {int(i): (None if pd.isna(p) else int(p)) for i, p in ac["parent_id"].items()}
    name = {int(i): str(n) for i, n in ac["name"].items()}

    def root_of(class_id: int) -> str:
        seen: set[int] = set()
        while parent[class_id] is not None:
            if class_id in seen:
                raise ValueError(f"asset_classes has a parent cycle through id {class_id}")
            seen.add(class_id)
            class_id = parent[class_id]
        return name[class_id]

    return root_of, parent, {name[i] for i, p in parent.items() if p is None}


def sleeve_categories(
    securities_df: pd.DataFrame, asset_classes_df: pd.DataFrame,
) -> dict[str, str]:
    """Every sleeve that has a category, mapped to it, from EXACTLY ONE source (#212).

    A category is a ROOT of the SAA taxonomy (an ``asset_classes`` row with no
    parent). Two sources supply it, each authoritative for its own sleeves:

    * **the taxonomy**, for an SAA sleeve: one whose ``is_in_saa=1`` security is filed
      under an SAA class (a row WITH a parent). The category is that class's root.
      This is the selection ``compute_household_allocation`` maps sleeves to SAA
      names with, so a sleeve the Household View shows as SAA is one read from here.
    * **``OFF_SAA_SLEEVE_CATEGORY``** in ``src/location_config.py``, for the rest.

    RAISES on a sleeve with BOTH sources, on a declared category that is not a root of
    this taxonomy (so "category" means one thing whichever source supplies it), and
    on an SAA sleeve whose in-SAA securities sit under different roots.

    A sleeve with NEITHER source is simply absent. That is an error only for a HELD
    sleeve, and only the caller knows what is held: see ``equity_sleeves``.
    """
    from src.location_config import OFF_SAA_SLEEVE_CATEGORY

    root_of, parent, roots = _taxonomy_roots(asset_classes_df)

    filed: dict[str, dict[str, list[str]]] = {}
    in_saa = securities_df[(securities_df["is_in_saa"] == 1)
                           & securities_df["sleeve_category"].notna()]
    for sleeve, class_id, ticker in zip(in_saa["sleeve_category"],
                                        in_saa["asset_class_id"], in_saa["ticker"]):
        if pd.isna(class_id) or parent.get(int(class_id)) is None:
            continue   # parked under a root, or dangling: the taxonomy files it nowhere
        filed.setdefault(str(sleeve), {}).setdefault(root_of(int(class_id)), []).append(
            str(ticker))

    split = {s: r for s, r in filed.items() if len(r) > 1}
    if split:
        raise ValueError(
            f"the taxonomy files these SAA sleeves under more than one root: {split}. "
            f"A sleeve has one category; refile the securities that disagree."
        )
    from_taxonomy = {s: next(iter(r)) for s, r in filed.items()}

    both = sorted(set(from_taxonomy) & set(OFF_SAA_SLEEVE_CATEGORY))
    if both:
        detail = ", ".join(
            f"{s!r} (taxonomy: {from_taxonomy[s]!r} via "
            f"{'/'.join(filed[s][from_taxonomy[s]])}; declared: "
            f"{OFF_SAA_SLEEVE_CATEGORY[s]!r})" for s in both)
        raise ValueError(
            f"sleeve category has two sources for {detail}. The taxonomy is "
            f"authoritative for an SAA sleeve: delete its line from "
            f"OFF_SAA_SLEEVE_CATEGORY in src/location_config.py. Two copies of one "
            f"fact are free to drift apart (#212)."
        )

    bad = {s: c for s, c in OFF_SAA_SLEEVE_CATEGORY.items() if c not in roots}
    if bad:
        raise ValueError(
            f"OFF_SAA_SLEEVE_CATEGORY in src/location_config.py declares {bad}, but "
            f"this taxonomy's roots are {sorted(roots)}. A declared category must be "
            f"one of them, so that 'category' means one thing whichever source "
            f"supplies it (#212)."
        )
    return {**from_taxonomy, **OFF_SAA_SLEEVE_CATEGORY}


def equity_sleeves(
    held: dict[str, str],
    securities_df: pd.DataFrame,
    asset_classes_df: pd.DataFrame,
) -> frozenset[str]:
    """The HELD sleeves whose category is Equity (``sleeve_categories``).

    ``held`` maps each held sleeve to one symbol that holds it, which the error names.

    RAISES if a held sleeve has no category. The hand-kept set this replaced let
    ``.isin()`` drop an unknown sleeve from an equity denominator silently, and the
    error grew with the position (#212). The message names the step that clears it:
    the pending migration for a sleeve in ``PENDING_TAXONOMY_SLEEVES``, otherwise the
    declaration.
    """
    from src.location_config import EQUITY_CATEGORY, PENDING_TAXONOMY_SLEEVES

    _root_of, _parent, roots = _taxonomy_roots(asset_classes_df)
    if EQUITY_CATEGORY not in roots:
        raise ValueError(
            f"the taxonomy has no {EQUITY_CATEGORY!r} root (roots: {sorted(roots)}), so "
            f"no sleeve could be equity. Refusing to return an empty equity set."
        )
    categories = sleeve_categories(securities_df, asset_classes_df)

    missing = sorted(s for s in held if s not in categories)
    if missing:
        class_name = dict(zip(asset_classes_df["asset_class_id"], asset_classes_df["name"]))

        def _where(sleeve: str) -> str:
            flagged = securities_df[(securities_df["sleeve_category"] == sleeve)
                                    & (securities_df["is_in_saa"] == 1)]
            return "; ".join(
                f"{t} is flagged is_in_saa=1 but still filed under "
                f"{class_name.get(c, f'asset_class_id {c}')!r}"
                for t, c in zip(flagged["ticker"], flagged["asset_class_id"]))

        def _named(sleeves: list[str]) -> str:
            return ", ".join(f"{s!r} (held via {held[s]})" for s in sleeves)

        lines = []
        # One sentence per pending STEP, not per sleeve: the three tilts share one
        # migration, and repeating it three times buries the instruction.
        by_step: dict[str, list[str]] = {}
        for s in missing:
            if s in PENDING_TAXONOMY_SLEEVES:
                by_step.setdefault(PENDING_TAXONOMY_SLEEVES[s], []).append(s)
        for step, sleeves in by_step.items():
            where = "; ".join(w for w in map(_where, sleeves) if w)
            lines.append(
                f"{_named(sleeves)}: SAA sleeves the taxonomy has not filed yet"
                f"{' (' + where + ')' if where else ''}. The step that clears this is "
                f"{step}. Do NOT declare them in OFF_SAA_SLEEVE_CATEGORY: that clears "
                f"this error now and becomes a second source of their category when "
                f"the split lands.")
        for s in (s for s in missing if s not in PENDING_TAXONOMY_SLEEVES):
            where = _where(s)
            lines.append(
                f"{_named([s])}: no category{' (' + where + ')' if where else ''}. The "
                f"taxonomy files it under no SAA class, and OFF_SAA_SLEEVE_CATEGORY in "
                f"src/location_config.py does not declare it. Declare it there as one "
                f"of {sorted(roots)}; or, if it belongs in the SAA, file its security "
                f"under an SAA class instead.")
        raise ValueError(
            "Cannot size equity. " + " | ".join(lines) + " There is no default: an "
            "unknown sleeve silently leaving an equity denominator is the defect #212 "
            "removed."
        )
    return frozenset(s for s in held if categories[s] == EQUITY_CATEGORY)


def compute_household_allocation(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    compositions_df: pd.DataFrame,
    saa_targets_df: pd.DataFrame,
    mode: str = "look_through",
    scope: str = "total",
) -> pd.DataFrame:
    """Resolve household positions to SAA sleeves and off-SAA buckets.

    Parameters
    ----------
    positions_df : ingestion output (pseudonym, symbol, current_value, ...)
    accounts_df  : accounts table with managed_by column
    securities_df: securities table with sleeve_category, is_in_saa, asset_class_id
    compositions_df: fund_compositions table
    saa_targets_df: asset_classes rows with parent_id IS NOT NULL
                    must have columns [asset_class_id, name, target_weight]
    mode         : 'look_through' — decompose fund compositions into underlying sleeves
                   'as_held'      — treat every holding by its own sleeve_category
    scope        : 'total'         — all accounts
                   'self_only'     — accounts where managed_by='self'
                   'external_only' — accounts where managed_by='external'

    Returns
    -------
    DataFrame with columns:
        sleeve, dollar_value, percent_weight, target_weight,
        drift_pp, drift_bps, rationale, is_off_saa

    sleeve names: SAA sleeves use asset_classes.name ("US Large Core", "Real Assets", …);
    off-SAA entries keep their sleeve_category string.
    """
    # ── 1. scope filter ────────────────────────────────────────────────────
    if scope == "self_only":
        valid_accts = set(
            accounts_df[accounts_df["managed_by"] == "self"]["pseudonym"].dropna()
        )
    elif scope == "external_only":
        valid_accts = set(
            accounts_df[accounts_df["managed_by"] == "external"]["pseudonym"].dropna()
        )
    else:
        valid_accts = None

    if valid_accts is not None:
        scoped = positions_df[positions_df["pseudonym"].isin(valid_accts)].copy()
    else:
        scoped = positions_df.copy()

    scoped_total = float(scoped["current_value"].sum())

    # ── 2. derive sleeve_category → SAA output name mapping ────────────────
    # Join securities (is_in_saa=1) with saa_targets_df on asset_class_id.
    # This naturally collapses real_assets_reit + real_assets_commodities → "Real Assets".
    saa_secs = (
        securities_df[securities_df["is_in_saa"] == 1][["sleeve_category", "asset_class_id"]]
        .drop_duplicates("sleeve_category")
    )
    saa_join = saa_secs.merge(
        saa_targets_df[["asset_class_id", "name", "target_weight"]],
        on="asset_class_id",
        how="left",
    )
    sleeve_to_saa_name: dict[str, str] = dict(
        zip(saa_join["sleeve_category"], saa_join["name"])
    )
    # SAA target per output name (deduplicated — Real Assets appears twice in saa_join)
    saa_name_to_target: dict[str, float] = (
        saa_join.drop_duplicates("name").set_index("name")["target_weight"].to_dict()
    )
    saa_output_names: set[str] = set(saa_name_to_target.keys())

    # ── 3. resolve each position to sleeve-level rows ──────────────────────
    parts: list[pd.DataFrame] = []
    for _, pos in scoped.iterrows():
        symbol = str(pos["symbol"])
        dollar = float(pos["current_value"])

        if mode == "look_through":
            parts.append(look_through_position(symbol, dollar, compositions_df, securities_df))
        else:
            sec = securities_df[securities_df["ticker"] == symbol]
            sleeve = (
                "cash" if is_pending_activity(symbol)       # cash in its account (#705)
                else str(sec.iloc[0]["sleeve_category"])
                if not sec.empty and sec.iloc[0].get("sleeve_category")
                else "unknown"
            )
            parts.append(pd.DataFrame([{"sleeve": sleeve, "dollar_value": dollar}]))

    if not parts:
        empty = pd.DataFrame(
            columns=["sleeve", "dollar_value", "percent_weight", "target_weight",
                     "drift_pp", "drift_bps", "rationale", "is_off_saa"]
        )
        return empty

    resolved = pd.concat(parts, ignore_index=True)

    # ── 4. map sleeve_category → SAA output name (off-SAA keeps own name) ──
    resolved["output_sleeve"] = resolved["sleeve"].map(sleeve_to_saa_name).fillna(resolved["sleeve"])

    # ── 5. group by output sleeve ──────────────────────────────────────────
    grouped = (
        resolved.groupby("output_sleeve", sort=False)["dollar_value"]
        .sum()
        .reset_index()
        .rename(columns={"output_sleeve": "sleeve"})
    )

    # ── 6. internal sum assertion ──────────────────────────────────────────
    resolved_total = float(grouped["dollar_value"].sum())
    assert abs(resolved_total - scoped_total) < 1.0, (
        f"Sleeve sum {resolved_total:.2f} ≠ scoped portfolio total {scoped_total:.2f}"
    )

    # ── 7. weights, targets, drift ─────────────────────────────────────────
    grouped["percent_weight"] = grouped["dollar_value"] / scoped_total * 100
    grouped["is_off_saa"] = ~grouped["sleeve"].isin(saa_output_names)
    grouped["target_weight"] = grouped["sleeve"].map(saa_name_to_target).fillna(0.0)

    def _drift_pp(row: pd.Series) -> float:
        if row["is_off_saa"]:
            return 0.0
        return float(row["percent_weight"]) - float(row["target_weight"]) * 100.0

    grouped["drift_pp"] = grouped.apply(_drift_pp, axis=1)
    grouped["drift_bps"] = (grouped["drift_pp"] * 100).round(0)

    # ── 8. rationale ───────────────────────────────────────────────────────
    _ALLOWED = {"no_exposure", "on_target", "underweight", "overweight", "off_saa_exposure"}

    def _rationale(row: pd.Series) -> str:
        if row["is_off_saa"]:
            return "off_saa_exposure"
        if row["dollar_value"] == 0 and row["target_weight"] > 0:
            return "no_exposure"
        if abs(row["drift_pp"]) < 1.0:
            return "on_target"
        if row["drift_pp"] <= -1.0:
            return "underweight"
        return "overweight"

    grouped["rationale"] = grouped.apply(_rationale, axis=1)

    # ── 9. add SAA sleeves with zero exposure (no_exposure rows) ───────────
    present = set(grouped["sleeve"])
    zero_rows = []
    for saa_name, tgt in saa_name_to_target.items():
        if saa_name not in present and tgt > 0:
            zero_rows.append({
                "sleeve":         saa_name,
                "dollar_value":   0.0,
                "percent_weight": 0.0,
                "target_weight":  tgt,
                "is_off_saa":     False,
                "drift_pp":       -tgt * 100.0,
                "drift_bps":      round(-tgt * 10000.0, 0),
                "rationale":      "no_exposure",
            })
    if zero_rows:
        grouped = pd.concat([grouped, pd.DataFrame(zero_rows)], ignore_index=True)

    cols = ["sleeve", "dollar_value", "percent_weight", "target_weight",
            "drift_pp", "drift_bps", "rationale", "is_off_saa"]
    return (
        grouped[cols]
        .sort_values("dollar_value", ascending=False)
        .reset_index(drop=True)
    )


def household_summary(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    as_of_date: str = "",
) -> dict:
    """Return high-level KPI dict for the Household View header.

    Keys: total_aum, account_count, as_of_date, self_aum, external_aum.
    """
    total_aum = float(positions_df["current_value"].sum())
    self_accts = set(
        accounts_df[accounts_df["managed_by"] == "self"]["pseudonym"].dropna()
    )
    ext_accts = set(
        accounts_df[accounts_df["managed_by"] == "external"]["pseudonym"].dropna()
    )
    self_aum = float(
        positions_df[positions_df["pseudonym"].isin(self_accts)]["current_value"].sum()
    )
    external_aum = float(
        positions_df[positions_df["pseudonym"].isin(ext_accts)]["current_value"].sum()
    )
    return {
        "total_aum":     round(total_aum, 2),
        "account_count": int(positions_df["pseudonym"].nunique()),
        "as_of_date":    as_of_date,
        "self_aum":      round(self_aum, 2),
        "external_aum":  round(external_aum, 2),
    }


# ── Presentation helpers (used by Household View page) ────────────────────────

# A sleeve's standing against its target, as the drift table prints it.
_STATUS_LABEL = {"no_exposure": "none held", "on_target": "on target",
                 "underweight": "underweight", "overweight": "overweight"}

# Account tax treatments, as a table prints them.
TAX_TREATMENT_LABEL = {
    "taxable": "Taxable", "roth_ira": "Roth IRA", "traditional_ira": "Traditional IRA",
    "workplace_plan": "Workplace plan", "hsa": "HSA", "other": "Other",
}


def manager_label(managed_by, tax_treatment) -> str:
    """Who manages an account, as the Household View prints it: "Self" for one managed_by
    self, "Plan" for a workplace plan, "Advisor" for the rest.

    It called every account not managed by self "Advisor", workplace plans included, and
    counted them all as advisor-managed (December 2026). A plan's funds are the plan's
    menu, not the advisor's choice. managed_by itself does not change: a plan is still
    externally managed, and the page's self and external totals still read it."""
    if managed_by == "self":
        return "Self"
    if tax_treatment == "workplace_plan":
        return "Plan"
    return "Advisor"


def build_drift_table(
    alloc_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split allocation DataFrame into presentation-ready SAA and off-SAA tables.

    Returns (saa_table, off_saa_table):
      saa_table    — SAA sleeves sorted by abs(drift_pp) descending, with Drift column
      off_saa_table — Off-SAA sleeves sorted by dollar_value descending, with Substitutes For
    """
    saa = alloc_df[~alloc_df["is_off_saa"]].copy()
    off = alloc_df[alloc_df["is_off_saa"]].copy()

    saa = saa.sort_values("drift_pp", key=lambda s: s.abs(), ascending=False).reset_index(drop=True)
    off = off.sort_values("dollar_value", ascending=False).reset_index(drop=True)

    saa_tbl = pd.DataFrame({
        "Sleeve":      saa["sleeve"],
        "Actual (%)":  saa["percent_weight"].round(1),
        "Actual ($)":  saa["dollar_value"].round(0).astype(int),
        "Target (%)":  (saa["target_weight"] * 100).round(1),
        "Drift (pp)":  saa["drift_pp"].round(1),
        "Status":      saa["rationale"].map(_STATUS_LABEL).fillna(saa["rationale"]),
    })
    off_tbl = pd.DataFrame({
        "Sleeve":          off["sleeve"].map(sleeve_display_name),
        "Actual (%)":      off["percent_weight"].round(1),
        "Actual ($)":      off["dollar_value"].round(0).astype(int),
        "Substitutes For": off["sleeve"].map(get_substitution_note),
    })
    return saa_tbl, off_tbl


def compute_sleeve_by_account(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
) -> pd.DataFrame:
    """Per-account, per-sleeve dollar exposure in long form.

    Returns columns [pseudonym, sleeve_category, current_value, pct_of_account],
    one row per (account, sleeve). Unmapped tickers coalesce to 'unknown';
    pct_of_account is the sleeve's share of that account's total (0–100).

    This is the intermediate build_account_breakdown reduces to a single dominant
    sleeve — surfaced here so callers (the Asset Location page) can use the full
    matrix instead of re-deriving it. accounts_df is accepted for API symmetry
    with the other household builders; the grouping needs only positions +
    securities. The [pseudonym, sleeve_category, current_value] projection is
    byte-identical to the frame build_account_breakdown previously built inline.
    """
    sec = securities_df[["ticker", "sleeve_category"]].copy()
    joined = positions_df.merge(sec, left_on="symbol", right_on="ticker", how="left")
    # The pending-activity line is cash in its account, not an unmapped ticker (#705).
    joined.loc[joined["symbol"].map(is_pending_activity), "sleeve_category"] = "cash"
    joined["sleeve_category"] = joined["sleeve_category"].fillna("unknown")

    sleeve_by_acct = (
        joined.groupby(["pseudonym", "sleeve_category"])["current_value"]
        .sum()
        .reset_index()
    )
    acct_total = sleeve_by_acct.groupby("pseudonym")["current_value"].transform("sum")
    sleeve_by_acct["pct_of_account"] = sleeve_by_acct["current_value"] / acct_total * 100
    return sleeve_by_acct


def build_account_breakdown(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
) -> pd.DataFrame:
    """Per-account exposure summary using display_name only.

    The pseudonym join key is dropped; only display_name identifies accounts.
    Columns: Account, Managed By, Tax Treatment, Dominant Sleeve, Total AUM ($).
    """
    acct = (
        accounts_df[["pseudonym", "display_name", "managed_by", "tax_treatment"]]
        .dropna(subset=["pseudonym"])
        .copy()
    )

    totals = positions_df.groupby("pseudonym")["current_value"].sum().reset_index()

    sleeve_by_acct = compute_sleeve_by_account(positions_df, accounts_df, securities_df)
    dom_idx = sleeve_by_acct.groupby("pseudonym")["current_value"].idxmax()
    dominant = (
        sleeve_by_acct.loc[dom_idx, ["pseudonym", "sleeve_category"]]
        .rename(columns={"sleeve_category": "dominant_sleeve"})
    )

    result = (
        totals
        .merge(dominant, on="pseudonym", how="left")
        .merge(acct, on="pseudonym", how="left")
        .drop(columns=["pseudonym"])
        .rename(columns={
            "current_value":  "Total AUM ($)",
            "display_name":   "Account",
            "managed_by":     "Managed By",
            "tax_treatment":  "Tax Treatment",
            "dominant_sleeve": "Dominant Sleeve",
        })
        .sort_values("Total AUM ($)", ascending=False)
        .reset_index(drop=True)
    )
    result["Dominant Sleeve"] = result["Dominant Sleeve"].map(sleeve_display_name)
    return result[["Account", "Managed By", "Tax Treatment", "Dominant Sleeve", "Total AUM ($)"]]


def build_strategic_comparison() -> pd.DataFrame:
    """Return the SAA-vs-advisor-book comparison table.

    Static editorial content — not derived from holdings, so it types no figure from
    them (#721): a size the book holds belongs to the pages that read it.
    """
    rows = [
        ("Equity tilts",          "Factor (Quality, Value, Small Value)",       "Market-cap broad"),
        ("Equity risk mgmt",      "Diversification",                            "Active hedging overlays"),
        ("Fixed income role",     "Duration ballast (Treasury + TIPS)",         "Yield generation (credit, floating, HY)"),
        ("Fixed income duration", "Intermediate Treasury + TIPS",               "Mixed; mostly credit-spread risk"),
        ("Real assets",           "Strategic 10% (commodities + REIT)",         "Token gestures (gold + REIT)"),
        ("Thematic",              "None (Bitcoin was evaluated and declined)", "Many small positions across themes"),
        ("Single stocks",         "None",                                       "One position (employer stock)"),
        ("Active management",     "None",                                       "Hedged equity and multi-sector FI"),
        ("Tax-location",          "Designed-in",                                "Not the priority"),
    ]
    return pd.DataFrame(rows, columns=["Dimension", "SAA Framework", "Advisor Book"])


# ── Sleeve display names ───────────────────────────────────────────────────────

_SLEEVE_DISPLAY_NAMES: dict[str, str] = {
    "us_large_core":           "US Large Core",
    "us_large_quality":        "US Large Quality",
    "us_large_value":          "US Large Value",
    "us_large_growth":         "US Large Growth",
    "us_small_core":           "US Small Core",
    "us_small_value":          "US Small Value",
    "us_mid_cap":              "US Mid Cap",
    "us_sector_tech":          "US Sector — Tech",
    "us_sector_healthcare":    "US Sector — Healthcare",
    # intl_developed is retained deliberately after the Phase 39 SAA split: VEA
    # keeps this category, so it still resolves to the International Core sleeve
    # via the asset_class_id join, and IEFA (is_in_saa=0, a clean VEA substitute)
    # keeps counting toward that sleeve exactly as before. Moving VEA off this
    # category would silently drop IEFA to off-SAA and change household drift.
    "intl_developed":          "International Developed",
    "intl_quality":            "International Quality",
    "intl_large_value":        "International Large Value",
    "intl_small_value":        "International Small Value",
    "intl_all_exus":           "International (All ex-US)",
    "emerging_markets":        "Emerging Markets",
    "core_fi_treasury":        "Core FI — Treasury",
    "core_fi_credit":          "Core FI — Credit",
    "high_yield_fi":           "High Yield FI",
    "high_yield_muni":         "High Yield Muni",
    "floating_rate":           "Floating Rate",
    "multi_sector_fi":         "Multi-Sector FI",
    "tips":                    "TIPS",
    "real_assets_commodities": "Real Assets — Commodities",
    "real_assets_reit":        "Real Assets — REIT",
    "real_assets_gold":        "Real Assets — Gold",
    "hedged_equity":           "Hedged Equity",
    "liquid_alt":              "Liquid Alternatives",
    "thematic":                "Thematic",
    "multi_asset":             "Multi-Asset",
    "target_date":             "Target Date",
    "cash":                    "Cash",
    "single_stock":            "Single Stock",
    "crypto":                  "Crypto",
}


def sleeve_display_name(sleeve_key: str) -> str:
    """Map a snake_case sleeve key to a UI display label.

    Falls back to title-cased, space-separated form for unknown keys.
    """
    return _SLEEVE_DISPLAY_NAMES.get(sleeve_key, sleeve_key.replace("_", " ").title())


# ── Off-SAA substitution mapping ──────────────────────────────────────────────

_OFF_SAA_SUBSTITUTIONS: dict[str, tuple[str, str]] = {
    "intl_all_exus":        ("Intl Dev + EM", "high"),
    "us_small_core":        ("US Small Value", "medium"),
    "us_mid_cap":           ("US Large Core", "low"),
    "us_large_growth":      ("US Large Core", "medium"),
    "us_sector_tech":       ("US Large Core", "low"),
    "us_sector_healthcare": ("US Large Core", "low"),
    "core_fi_credit":       ("Core FI — Treasury", "low"),
    "high_yield_fi":        ("—", "none"),
    "high_yield_muni":      ("—", "none"),
    "floating_rate":        ("—", "none"),
    "multi_sector_fi":      ("Core FI — Treasury", "low"),
    "hedged_equity":        ("US Large Core", "medium"),
    # BILPX, the sleeve's one holding, is an event-driven equity fund: an alternative,
    # not a substitute for cash (#707).
    "liquid_alt":           ("—", "none"),
    "real_assets_gold":     ("Real Assets — Commodities", "medium"),
    "thematic":             ("—", "none"),
    "multi_asset":          ("—", "none"),
    "target_date":          ("—", "none"),
    "single_stock":         ("—", "none"),
    "crypto":               ("—", "none"),
}


def get_substitution_note(sleeve_key: str) -> str:
    """Return a formatted substitution note for an off-SAA sleeve key.

    Returns a string like "Intl Dev + EM (high)" or "—" if no substitute.
    """
    entry = _OFF_SAA_SUBSTITUTIONS.get(sleeve_key)
    if entry is None or entry[1] == "none":
        return "—"
    saa_equiv, equiv_level = entry
    return f"{saa_equiv} ({equiv_level})"


# ── Assumed per-sleeve distribution yields ─────────────────────────────────────
# The yield table lives in src/location_config.py — location-model parameters whose
# only consumer is build_location_register, via _assumed_yield_with_source below.

# How a row's yield was arrived at. Closed set, like coverage.py's UNRESOLVED_REASONS:
# the render layer maps every value to a marker, so an unrecognised basis would show
# no marker at all — silently the thing this replaced.
#
# Three, down from five. `default` and `look_through_partial` were removed with the
# fallback itself (#210 PR 3): a basis that cannot occur is a claim the artifact does
# not support, and leaving an unreachable one behind is a fallback waiting to be
# re-wired.
# HOW the yield was arrived at — not WHERE it is stored. `table` used to mean "the
# sleeve has an entry in SLEEVE_ASSUMED_YIELD", which is a fact about storage and spans
# three different provenances: a benchmark's measured TTM, a sum of published series,
# and somebody's judgement. The register rendered all three identically (#289), so a
# reader could not tell a measured 3.97% from an authored 6.00%.
#
# Split three ways at #289. The disclosure paragraph already made this distinction —
# yield_assumption_note has counted proxied / constructed / authored since #213 — so
# the paragraph and the per-row column disagreed about how many kinds existed.
YIELD_BASES: frozenset[str] = frozenset({
    "proxy",         # a benchmark's TTM distribution yield (SLEEVE_YIELD_PROXY)
    "constructed",   # summed from published series (SLEEVE_YIELD_CONSTRUCTION)
    "authored",      # a judgement of MAGNITUDE (SLEEVE_YIELD_AUTHORED)
    "structural",    # no cash flow to yield (SLEEVE_YIELD_STRUCTURAL) — a fact about
                     # the asset, not an estimate. Kept apart from `authored` because
                     # the marker decides what a reviewer is invited to reconsider, and
                     # whether bullion pays a dividend is not a question review improves.
    "look_through",  # a blend, decomposed through fund_compositions
    "not_modelled",  # the model declines to size this row (yield is None)
})

# Weights that sum this far from 1.0 are not a composition we can look through.
_WEIGHT_TOLERANCE = 0.01


def _unlisted_sleeve_error(sleeve_key: str, symbol: str, *, underlying_of: str = "") -> ValueError:
    """The message for a sleeve the model has never been told how to size.

    Names the SLEEVE (what is unconfigured) and the SYMBOL (where to find it in the
    book), and lists all three places a fix can go rather than only reporting that one
    is missing. Says "configuration gap" explicitly: this is not a data condition a
    page reader can act on, and it surfaces as a traceback rather than an in-page
    message for that reason.

    ``underlying_of`` distinguishes "this holding's sleeve is unlisted" from "this
    holding is a blend and one of its UNDERLYING sleeves is unlisted" — without it a
    reader would look up the blend's own sleeve in the table and find it correctly
    absent, which is the wrong diagnosis.
    """
    where = (f"underlying sleeve {sleeve_key!r} of blend {underlying_of!r} "
             f"(symbol {symbol!r})" if underlying_of
             else f"sleeve {sleeve_key!r} (symbol {symbol!r})")
    return ValueError(
        f"{where} has no yield basis: it is absent from SLEEVE_ASSUMED_YIELD, "
        "BLEND_SLEEVES and NOT_MODELLED_SLEEVES in src/location_config.py. This is a "
        "configuration gap, not a data condition — a new sleeve name reached the "
        "location model before the model was told how to size it. Add an entry (with "
        "its proxy in SLEEVE_YIELD_PROXY), declare it a blend, or declare it not "
        "modelled. Refusing to fall back to an equity default, which is what this "
        "replaced."
    )


# HOW WELL EACH BASIS IS VERIFIED, least first (#297). A blend's yield is derived
# from its components, and "look-through" alone hides what those components rest on,
# so the blend names its LEAST-verified component. The ordering is a stated choice:
#   authored     a judgement, no measurement behind it
#   proxy        a named benchmark's TTM distributions (measured, but the choice of
#                benchmark is authored, and candidates spread widely: see
#                location_config.PROXY_WIDEST_SPREAD_PCT)
#   constructed  arithmetic on published series (reproducible from its inputs)
#   structural   a fact about the asset (no cash flow to yield)
BASIS_VERIFICATION_ORDER = ("authored", "proxy", "constructed", "structural")


def blend_weakest_basis(symbol: str, compositions_df: "pd.DataFrame | None") -> "str | None":
    """The least-verified basis among a blend's components, or None when it has no
    usable composition. Uses the same basis resolution the yield uses, so the two
    cannot disagree about a component."""
    if compositions_df is None or compositions_df.empty or not symbol:
        return None
    mix = compositions_df[compositions_df["fund_symbol"] == symbol]
    bases = []
    for under in mix["underlying_sleeve"].astype(str):
        try:
            _y, b = _assumed_yield_with_source(under)
        except KeyError:
            return None
        if b in BASIS_VERIFICATION_ORDER:
            bases.append(b)
    return min(bases, key=BASIS_VERIFICATION_ORDER.index) if bases else None


def _assumed_yield_with_source(
    sleeve_key: str,
    symbol: str = "",
    compositions_df: "pd.DataFrame | None" = None,
) -> tuple["float | None", str]:
    """The yield applied to a row, AND how it was arrived at.

    Returns ``(yield, basis)`` with ``basis`` in :data:`YIELD_BASES`. A
    ``not_modelled`` row returns ``None`` for the yield — never 0.0, which would be a
    claim that the holding throws off no income.

    Resolution order, and why:

    1. **table** — the sleeve has an authored entry, with its declared basis recorded
       in ``SLEEVE_YIELD_PROXY`` where one exists.
    2. **blend** (``BLEND_SLEEVES``) — decomposed through ``fund_compositions``: the
       weight-weighted yield of its underlying sleeves. A derivation from data already
       on record, not a new judgement — the same frame ``look_through_position`` uses
       for the Household View and the thematic card's denominator. A blend with no
       usable composition returns ``not_modelled`` rather than falling back.
    3. **``NOT_MODELLED_SLEEVES``** — an explicit refusal. See that set for why.
    4. **anything else RAISES.** There is no fallback. An unlisted sleeve is a config
       gap, and an unlisted *underlying* sleeve raises for the same reason: a
       look-through that quietly defaults part of its weight is the same defect one
       level down.

    ``compositions_df=None`` means the caller supplied no compositions, so nothing can
    be looked through and every blend refuses. That direction is deliberate: the two
    failure modes are a VISIBLE refusal on a blend versus a SILENT equity yield on a
    bond-carrying fund, and only the first is self-correcting — a reader who sees "not
    modelled" asks why, where a reader who sees a number has nothing to ask about. Same
    contract ``_thematic_equity_figures`` already applies to this frame.
    """
    from src.location_config import (BLEND_SLEEVES, NOT_MODELLED_SLEEVES,
                                     SLEEVE_ASSUMED_YIELD, SLEEVE_YIELD_AUTHORED,
                                     SLEEVE_YIELD_CONSTRUCTION, SLEEVE_YIELD_PROXY,
                                     SLEEVE_YIELD_STRUCTURAL)

    if sleeve_key in SLEEVE_ASSUMED_YIELD:
        # WHICH MAP DECLARED IT, not where the number is stored. No new lookup — the
        # three basis maps already partition SLEEVE_ASSUMED_YIELD, and a test asserts
        # they do, so an entry cannot land in the table without declaring a basis.
        if sleeve_key in SLEEVE_YIELD_PROXY:
            basis = "proxy"
        elif sleeve_key in SLEEVE_YIELD_CONSTRUCTION:
            basis = "constructed"
        elif sleeve_key in SLEEVE_YIELD_STRUCTURAL:
            basis = "structural"
        elif sleeve_key in SLEEVE_YIELD_AUTHORED:
            basis = "authored"
        else:
            raise KeyError(
                f"sleeve {sleeve_key!r} has a yield but declares no basis. Add it to "
                f"SLEEVE_YIELD_PROXY, SLEEVE_YIELD_CONSTRUCTION, "
                f"SLEEVE_YIELD_AUTHORED or SLEEVE_YIELD_STRUCTURAL in "
                f"src/location_config.py. There is no "
                f"default: an undeclared basis rendering as a measured one is the "
                f"defect #289 removed."
            )
        return SLEEVE_ASSUMED_YIELD[sleeve_key], basis

    if sleeve_key in BLEND_SLEEVES:
        if compositions_df is None or compositions_df.empty or not symbol:
            return None, "not_modelled"
        mix = compositions_df[compositions_df["fund_symbol"] == symbol]
        if mix.empty or abs(float(mix["weight"].sum()) - 1.0) > _WEIGHT_TOLERANCE:
            # No composition, or one that does not account for the whole fund. A
            # partial composition would silently understate every weighted yield, so
            # it refuses rather than normalising a number nobody can check.
            return None, "not_modelled"
        total = 0.0
        for _, part in mix.iterrows():
            under = str(part["underlying_sleeve"])
            if under in NOT_MODELLED_SLEEVES:
                # A component the model DECLINES to size makes the whole blend
                # unsizable — the same rule as the partial-composition check four
                # lines above, and for the same reason: normalising over the
                # remaining weight produces a number nobody can check, and it is
                # WRONG IN THE SAFE-LOOKING DIRECTION (a 95% answer reads as a 100%
                # answer). This is deliberately not gated on the component's weight.
                # A 5% component is precisely where normalising feels harmless,
                # which is why the rule has no small-component exception: the next
                # blend to hit this would otherwise arrive without one.
                #
                # Distinct from the raise below. An UNLISTED underlying is a config
                # gap and must be loud; a NOT-MODELLED one is a decision already
                # taken and recorded, so it refuses like any other unsizable row.
                return None, "not_modelled"
            if under not in SLEEVE_ASSUMED_YIELD:
                raise _unlisted_sleeve_error(under, symbol, underlying_of=sleeve_key)
            total += float(part["weight"]) * SLEEVE_ASSUMED_YIELD[under]
        return total, "look_through"

    if sleeve_key in NOT_MODELLED_SLEEVES:
        return None, "not_modelled"

    raise _unlisted_sleeve_error(sleeve_key, symbol)


def _tax_character(sleeve_key: str, symbol: str) -> str:
    """The declared tax character of a holding's income. RAISES if undeclared.

    Security first, sleeve as the default — character is a property of a FUND while a
    sleeve is a property of EXPOSURE, and `hedged_equity` is the standing proof they
    can disagree (equity exposure, ordinary income).

    NO FALLBACK, which is the whole point. Defaulting an unlisted sleeve to `ordinary`
    would be indistinguishable from someone having decided it is ordinary, and the
    defect this replaces was exactly that: a boolean that answered `ordinary` for
    every sleeve nobody had thought about, including US Treasuries. Same rule as
    SLEEVE_ASSUMED_YIELD since #210 (PR 3).

    Read at call time so patching the config in a test changes behaviour with no edit
    here.
    """
    from src.location_config import SECURITY_TAX_CHARACTER, SLEEVE_TAX_CHARACTER
    if symbol in SECURITY_TAX_CHARACTER:
        return SECURITY_TAX_CHARACTER[symbol]
    try:
        return SLEEVE_TAX_CHARACTER[sleeve_key]
    except KeyError:
        raise KeyError(
            f"no tax character declared for sleeve {sleeve_key!r} (symbol {symbol!r}). "
            f"Add it to SLEEVE_TAX_CHARACTER in src/location_config.py, or override "
            f"the symbol in SECURITY_TAX_CHARACTER. There is deliberately no default: "
            f"assuming 'ordinary' is how US Treasury interest came to be charged state "
            f"tax (#283)."
        ) from None


def income_rate(character: str, tax_profile: dict) -> float:
    """The rate a holding's INCOME is taxed at, from its declared character.

    Reads the first two of the character's three facts. The third (gain treatment) is
    realization_rate's, and they must not be conflated: `treasury` interest is
    state-exempt while a gain on the same fund is state-taxed.
    """
    from src.location_config import SECTION_199A_DEDUCTION, TAX_CHARACTER, _require_rate
    federal_kind, state_taxed, _ = TAX_CHARACTER[character]
    fed_ordinary = float(tax_profile["federal_marginal"])
    federal = {
        "ordinary": fed_ordinary,
        "ltcg":     float(tax_profile["federal_ltcg"]),
        # Qualified REIT dividends are ordinary income less §199A's deduction — NOT
        # the LTCG rate. Two different corrections that land near each other.
        "199a":     fed_ordinary * (1.0 - SECTION_199A_DEDUCTION),
        "exempt":   0.0,
    }[federal_kind]
    # The net investment income tax reaches every federally taxable kind of investment
    # income, a REIT dividend in full (the §199A deduction does not reduce it), and not
    # tax-exempt interest (#724; Instructions for Form 8960).
    niit = 0.0 if federal_kind == "exempt" else _require_rate(tax_profile, "niit")
    state = float(tax_profile["state_marginal"]) if state_taxed else 0.0
    return federal + niit + state


def realization_rate(character: str, tax_profile: dict) -> float:
    """The rate a SALE's embedded gain is taxed at, from the same declared character.

    One vocabulary, two consumers — not two vocabularies. Declaring an asset twice
    would need a reconciliation rule between the declarations; declaring it once with
    three facts does not. This is also the term a refused sleeve still reaches: an
    unsizable income does not make a holding unsellable.
    """
    from src.location_config import COLLECTIBLES_FEDERAL_RATE, TAX_CHARACTER, _require_rate
    _, _, gain_kind = TAX_CHARACTER[character]
    federal = (COLLECTIBLES_FEDERAL_RATE if gain_kind == "collectibles"
               else float(tax_profile["federal_ltcg"]))
    # A gain is net investment income whatever its federal rate (#724).
    return federal + _require_rate(tax_profile, "niit") + float(tax_profile["state_ltcg"])


def _relocation_is_categorically_wrong(sleeve_key: str) -> bool:
    """True if relocating this sleeve is wrong at any size — an ELIGIBILITY question,
    deliberately not derived from tax character.

    A muni is wrong to shelter because of what the DESTINATION does to it (a pre-tax
    shelter converts exempt interest into ordinary income at withdrawal), not because
    of what its income IS. An MLP would be wrong for an unrelated reason (UBTI).
    Bundling the two is what made a state-exempt mirror impossible to add.
    """
    from src.location_config import RELOCATION_IS_CATEGORICALLY_WRONG
    return sleeve_key in RELOCATION_IS_CATEGORICALLY_WRONG


# ── Asset-location register (Asset Location page) ──────────────────────────────
#
# build_location_register sees four mislocation cases, not only tax drag, and carries a
# realization-cost term.


def compute_embedded_gain(positions_df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Per (pseudonym, symbol) embedded gain and cost basis from the ingest frame.

    Rows with NaN total_gain_loss or cost_basis_total (cash / money-market lines,
    and the pending-activity line, which is cash) are EXCLUDED, never zero-filled —
    a NaN gain is 'not applicable', not $0.

    Returns (df, n_excluded):
      df: columns [pseudonym, symbol, embedded_gain, cost_basis, gain_pct]
      n_excluded: count of position rows dropped for missing gain/cost.
    """
    cols = ["pseudonym", "symbol", "embedded_gain", "cost_basis", "gain_pct"]
    needed = positions_df[["pseudonym", "symbol", "total_gain_loss", "cost_basis_total"]].copy()
    valid_mask = (needed["total_gain_loss"].notna() & needed["cost_basis_total"].notna()
                  & ~needed["symbol"].map(is_pending_activity))
    n_excluded = int((~valid_mask).sum())
    valid = needed[valid_mask]
    if valid.empty:
        return pd.DataFrame(columns=cols), n_excluded

    grouped = (
        valid.groupby(["pseudonym", "symbol"], as_index=False)
        .agg(embedded_gain=("total_gain_loss", "sum"),
             cost_basis=("cost_basis_total", "sum"))
    )
    grouped["gain_pct"] = (
        grouped["embedded_gain"] / grouped["cost_basis"].replace(0, pd.NA) * 100
    )
    return grouped[cols], n_excluded


def build_location_register(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    tax_profile: dict,
    priority_by_account_type: dict,
    shelter_priority: dict,
    *,
    compositions_df: "pd.DataFrame | None" = None,
) -> pd.DataFrame:
    """Rank asset-location cleanup actions across four mislocation cases.

    Cases (disjoint per holding):
      A  low  tax-efficiency in a taxable account   -> move to a shelter
      B  medium tax-efficiency in a taxable account -> move to a shelter
      C  low/medium efficiency in a ROTH            -> premium-space waste;
                                                       move to Traditional/workplace
      D  a sleeve STRANDED in taxable — a sheltered account wants it strictly more
         than taxable does (roth rank < taxable rank), and the Roth holds a
         lower-priority sleeve that could be displaced -> swap into the Roth.
         Equal priority is NOT a strand (a sleeve in the taxable map is a fine
         taxable holding). Two inputs, two jobs: the per-account-type priority
         maps only IDENTIFY which rows qualify; the dollar benefit is sized by
         SLEEVE_ASSUMED_YIELD via _assumed_yield_with_source — through a
         look-through for a blend, and RAISING for a sleeve the config has never
         been told how to size (there is no fallback).

    Case C is opportunity cost, not income-tax drag: a zero-yield asset registers
    no drag while being the worst possible use of never-taxed space (e.g. USRT/IAU
    in the Roth).
    The `cash` sleeve is excluded throughout — it is dry powder for the deploy
    view, not a holding to relocate. A sleeve in RELOCATION_IS_CATEGORICALLY_WRONG
    (today: municipal) is excluded from cases A/B — relocating it into a pre-tax
    shelter converts exempt interest into ordinary income at withdrawal, so it stays
    in taxable and generates no action (it keeps its drag magnitude). That is an
    ELIGIBILITY rule with its own reasons, deliberately not derived from tax
    character: it turns on what the DESTINATION does to the income, not on what the
    income is, and the next entry (an MLP, for UBTI) shares nothing with this one.

    Money model — every rate derived per row from the holding's declared TAX
    CHARACTER (#278), nothing precomputed and no hardcoded rate:
      character       = SECURITY_TAX_CHARACTER[symbol] or SLEEVE_TAX_CHARACTER[sleeve],
                        RAISING if neither declares one — there is no `ordinary`
                        default, because that default is what charged US Treasury
                        interest state tax for as long as it existed (#283)
      annual_benefit  = value * assumed_sleeve_yield * income_rate(character)
                        (income-shelter value at stake — a ranking magnitude, not a
                        forecast)
      cost_to_realize = 0                                       in-shelter sale
                      = embedded_gain * realization_rate(character)  taxable sale
                        — the SAME character, a DIFFERENT one of its three facts.
                        Treasury interest is state-exempt while a gain on the same
                        fund is state-taxed, so one value could not serve both.
      is_free         = cost_to_realize <= 0  (in-shelter, or a loss to harvest)
      payback_months  = 12 * cost_to_realize / annual_benefit, None when free

    Columns: holding, symbol, account, sleeve, case, annual_benefit,
             embedded_gain, cost_to_realize, is_free, payback_months
    Sorted: free actions first (annual_benefit desc), then paid by payback asc.
    """
    # The three precomputed rates that used to live here are gone: every rate is now
    # derived per row from the holding's declared tax character, via income_rate() and
    # realization_rate(). Precomputing them was what made a third state unrepresentable
    # — `state_only` existed only because a boolean needed somewhere to branch to.

    # Case D is comparative: a sleeve is stranded only if a shelter ranks it
    # strictly better than taxable does. Absent from a map = infinity (that
    # account does not want it); both absent = no case D.
    roth_priority    = priority_by_account_type.get("roth_ira", {})
    taxable_priority = priority_by_account_type.get("taxable", {})
    _INF = 10 ** 9

    sec = securities_df[["ticker", "name", "tax_efficiency", "sleeve_category"]].copy()
    acct = (
        accounts_df[["pseudonym", "display_name", "tax_treatment"]]
        .dropna(subset=["pseudonym"]).copy()
    )
    joined = (
        positions_df
        .merge(sec, left_on="symbol", right_on="ticker", how="left")
        .merge(acct, on="pseudonym", how="left")
    )

    eg_df, _ = compute_embedded_gain(positions_df)
    eg_lookup = {(r["pseudonym"], r["symbol"]): r["embedded_gain"] for _, r in eg_df.iterrows()}

    # Roth/HSA (shelter priority 1) sleeve occupancy — the "premium space" whose
    # waste case C and case D reason about.
    sba = compute_sleeve_by_account(positions_df, accounts_df, securities_df)
    tt_by_acct = acct.set_index("pseudonym")["tax_treatment"].to_dict()
    roth_sleeves: set[str] = {
        r["sleeve_category"]
        for _, r in sba.iterrows()
        if shelter_priority.get(tt_by_acct.get(r["pseudonym"], "")) == 1
        and r["sleeve_category"] != "cash"
    }

    def _worst_roth_below(p: int):
        """A Roth-held sleeve strictly lower priority than p (or unranked)."""
        worst, worst_key = None, -1
        for s in roth_sleeves:
            sp = roth_priority.get(s)
            if sp is None or sp > p:
                key = sp if sp is not None else 10 ** 9
                if key > worst_key:
                    worst, worst_key = s, key
        return worst

    rows: list[dict] = []
    for _, row in joined.iterrows():
        te = str(row.get("tax_efficiency") or "")
        tt = str(row.get("tax_treatment") or "")
        sleeve = str(row.get("sleeve_category") or "")
        dollar = float(row.get("current_value", 0) or 0)
        if not te or not tt or not sleeve or sleeve == "cash":
            continue

        roth_rank    = roth_priority.get(sleeve, _INF)
        taxable_rank = taxable_priority.get(sleeve, _INF)
        if tt == "taxable" and te == "low":
            case = "A"
        elif tt == "taxable" and te == "medium":
            case = "B"
        elif tt == "roth_ira" and te in ("low", "medium"):
            case = "C"
        elif (tt == "taxable" and roth_rank < taxable_rank
              and _worst_roth_below(roth_rank) is not None):
            case = "D"
        else:
            continue

        # THE RATE COMES FROM THE HOLDING'S DECLARED CHARACTER (#278). This was
        # `state_only if _is_federally_exempt(sleeve) else ordinary` — two outcomes,
        # so every sleeve nobody had classified got the combined ordinary rate,
        # including US Treasuries, whose interest no state may tax (#283).
        # YIELD FIRST, THEN CHARACTER, and the order is load-bearing rather than
        # stylistic. #210 built a careful raise for an unlisted sleeve — it names the
        # sleeve and the symbol and points at all three config sets. Resolving
        # character first pre-empted it with a narrower message, and six yield-raise
        # tests went red saying so. The character raise is for the different case: a
        # sleeve the yield table KNOWS whose character nobody declared.
        sleeve_yield, yield_basis = _assumed_yield_with_source(
            sleeve, str(row["symbol"]), compositions_df)
        character = _tax_character(sleeve, str(row["symbol"]))
        char_rate = income_rate(character, tax_profile)
        annual_benefit = (
            None if sleeve_yield is None else dollar * sleeve_yield * char_rate)
        # Cases A/B are only worth acting on if there is income tax to save — AND a
        # federally-exempt sleeve generates NO relocation action, categorically:
        # there is no federal tax to save, and moving it into a pre-tax shelter would
        # convert exempt interest into ordinary income at withdrawal — strictly
        # worse. The state-only drag above stays available to any by-sleeve drag
        # aggregate; it simply never fires an A/B action. Categorical, not size-based:
        # a dollar threshold could resurrect a categorically-wrong recommendation for
        # a large muni.
        # A refused row SURVIVES this filter. The suppression means "there is no
        # income tax to save here"; an unsizeable row makes no such claim, and
        # dropping it would hide the holding entirely rather than mark it.
        if case in ("A", "B") and (
            _relocation_is_categorically_wrong(sleeve)
            or (annual_benefit is not None and annual_benefit <= 0)
        ):
            continue

        embedded_gain = eg_lookup.get((row["pseudonym"], row["symbol"]))
        has_gain = embedded_gain is not None and pd.notna(embedded_gain)
        if tt != "taxable" or not has_gain:
            cost_to_realize = 0.0                      # in-shelter sale is free
        else:
            # THE OTHER TERM, and it takes the same character (#278). This was a flat
            # `ltcg`, which is right for almost everything and wrong for a physical-
            # metal trust: IAU's federal long-term rate is 28%, not 15%. #278 as
            # filed dismissed this path as "used only for cost_to_realize, never for
            # the recurring drag" — true, and wrong there too.
            cost_to_realize = float(embedded_gain) * realization_rate(
                character, tax_profile)
        is_free = cost_to_realize <= 0
        payback_months = (
            None if (is_free or annual_benefit is None or annual_benefit <= 0)
            else round(12.0 * cost_to_realize / annual_benefit, 1)
        )

        rows.append({
            "holding":         str(row.get("name") or row.get("description") or row["symbol"]),
            "symbol":          row["symbol"],
            "account":         str(row.get("display_name") or ""),
            "sleeve":          sleeve,
            "case":            case,
            "current_value":   round(dollar, 2),     # position market value (from positions CSV)
            "annual_benefit":  (None if annual_benefit is None
                                else round(annual_benefit, 2)),
            # Provenance of the yield multiplicand. `yield_basis` is load-bearing, not
            # decoration: pandas stores a None benefit as NaN, and NaN alone cannot say
            # WHY the cell is empty. Every total that sums this column must consult
            # the basis — see location_actions.drag_coverage.
            "assumed_yield": sleeve_yield,
            "yield_basis":   yield_basis,
            # For a blend, the least-verified basis among its components (#297), so an
            # authored component is never hidden behind "look-through". None otherwise.
            "yield_basis_weakest": (
                blend_weakest_basis(str(row["symbol"]), compositions_df)
                if yield_basis == "look_through" else None),
            # Provenance of the RATE multiplicand, exactly as yield_basis is of the
            # yield. Both multiplicands are authored, so both declare themselves;
            # carrying one and not the other would say the rate is self-evident.
            "tax_character": character,
            "embedded_gain":   (round(float(embedded_gain), 2) if has_gain else None),
            "cost_to_realize": round(cost_to_realize, 2),
            "is_free":         bool(is_free),
            "payback_months":  payback_months,
        })

    cols = ["holding", "symbol", "account", "sleeve", "case", "current_value",
            "annual_benefit", "assumed_yield", "yield_basis", "yield_basis_weakest",
            "tax_character",
            "embedded_gain", "cost_to_realize", "is_free", "payback_months"]
    if not rows:
        return pd.DataFrame(columns=cols)

    out = pd.DataFrame(rows, columns=cols)

    def _paykey(r):
        if pd.notna(r["payback_months"]):
            return float(r["payback_months"])
        return -1.0 if r["is_free"] else 1e9      # free -> first; paid+no-payback -> last

    out["_free_rank"] = (~out["is_free"]).astype(int)   # 0 free, 1 paid
    out["_pay"] = out.apply(_paykey, axis=1)
    out = (
        out.sort_values(by=["_free_rank", "_pay", "annual_benefit"],
                        ascending=[True, True, False])
        .drop(columns=["_free_rank", "_pay"])
        .reset_index(drop=True)
    )
    return out


# ── Concentration panel ────────────────────────────────────────────────────────

# A fund family by the words Fidelity's export prints for it, in the order they are tried.
_ISSUER_WORDS = (
    ("Vanguard", ("VANGUARD",)),
    ("iShares / BlackRock", ("ISHARES", "BLACKROCK")),
    ("JPMorgan", ("JPMORGAN", "JP MORGAN", "J.P. MORGAN", "J P MORGAN")),
    ("Fidelity", ("FIDELITY",)),
    ("Capital Group / American Funds", ("AMERICAN FUNDS",)),
    ("Avantis", ("AVANTIS",)),
    ("Schwab", ("SCHWAB",)),
    ("Invesco", ("INVESCO",)),
    ("State Street / SPDR", ("SPDR", "STATE STREET")),
    ("Innovator", ("INNOVATOR",)),
    ("Dimensional", ("DIMENSIONAL",)),
    ("First Trust", ("FIRST TR",)),
    ("Global X", ("GLOBAL X",)),
    ("WisdomTree", ("WISDOMTREE",)),
    ("ARK", ("ARK ETF",)),
)
_FIDELITY_CASH = ("SPAXX", "FDRXX", "FCASH")          # printed as "HELD IN MONEY MARKET"


def _infer_issuer(description: str, symbol: str) -> str:
    """Infer fund family / issuer from holding description or symbol."""
    desc = str(description).upper()
    if str(symbol).rstrip("*") in _FIDELITY_CASH or desc.startswith("FID "):
        return "Fidelity"
    for issuer, words in _ISSUER_WORDS:
        if any(w in desc for w in words):
            return issuer
    return "Other"


def build_top_holdings(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    n: int = 5,
) -> pd.DataFrame:
    """Return top-N holdings by dollar value.

    Columns: Holding, Symbol, Account, $ Value, % of Household

    The pending-activity line is cash, not a holding: it counts in the household
    total and is never listed (#705).
    """
    total_aum = float(positions_df["current_value"].sum())
    sec = securities_df[["ticker", "name"]].copy()
    acct = accounts_df[["pseudonym", "display_name"]].copy()

    df = (
        positions_df[~positions_df["symbol"].map(is_pending_activity)]
        .merge(sec, left_on="symbol", right_on="ticker", how="left")
        .merge(acct, on="pseudonym", how="left")
        .sort_values("current_value", ascending=False)
        .head(n)
        .reset_index(drop=True)
    )

    desc_col = df.get("description", pd.Series("", index=df.index)).fillna("")
    holding_names = df["name"].fillna(desc_col).fillna(df["symbol"])

    return pd.DataFrame({
        "Holding":         holding_names,
        "Symbol":          df["symbol"],
        "Account":         df["display_name"].fillna(""),
        "$ Value":         df["current_value"].round(0).astype(int),
        "% of Household":  (df["current_value"] / total_aum * 100).round(1),
    })


def build_issuer_concentration(
    positions_df: pd.DataFrame,
    n: int = 3,
) -> pd.DataFrame:
    """Return top-N issuers by dollar value.

    Columns: Issuer, $ Total, % of Household

    The pending-activity line is cash with no issuer: it counts in the household
    total and in no issuer's (#705). What no family is named for ranks last, as "Other".
    """
    total_aum = float(positions_df["current_value"].sum())
    positions_df = positions_df[~positions_df["symbol"].map(is_pending_activity)]
    desc_col = (
        positions_df["description"]
        if "description" in positions_df.columns
        else pd.Series("", index=positions_df.index)
    )
    issuers = [
        _infer_issuer(str(desc), str(sym))
        for desc, sym in zip(desc_col.fillna(""), positions_df["symbol"])
    ]
    df = positions_df.copy()
    df["issuer"] = issuers

    grouped = (
        df.groupby("issuer")["current_value"]
        .sum()
        .reset_index()
        # "Other" is every family _infer_issuer does not name, not an issuer: it ranks last.
        .assign(unnamed=lambda d: d["issuer"] == "Other")
        .sort_values(["unnamed", "current_value"], ascending=[True, False])
        .head(n)
        .reset_index(drop=True)
    )
    return pd.DataFrame({
        "Issuer":          grouped["issuer"],
        "$ Total":         grouped["current_value"].round(0).astype(int),
        "% of Household":  (grouped["current_value"] / total_aum * 100).round(1),
    })


def build_single_stock_summary(
    positions_df: pd.DataFrame,
    securities_df: pd.DataFrame,
) -> str:
    """Return a one-line single-stock exposure summary.

    Example: "Single-stock exposure: $5,000 (2.5%) — Example Corp (XYZ)."
    """
    sec = securities_df[["ticker", "name", "sleeve_category"]].copy()
    single_stocks = (
        positions_df
        .merge(sec, left_on="symbol", right_on="ticker", how="left")
        .query("sleeve_category == 'single_stock'")
    )

    if single_stocks.empty:
        return "Single-stock exposure: none."

    total_aum = float(positions_df["current_value"].sum())
    ss_total = float(single_stocks["current_value"].sum())
    pct = ss_total / total_aum * 100

    names = []
    for _, row in single_stocks.iterrows():
        holding_name = str(row.get("name") or row["symbol"])
        sym = str(row["symbol"])
        names.append(f"{holding_name} ({sym})")

    return f"Single-stock exposure: ${ss_total:,.0f} ({pct:.1f}%) — {', '.join(names)}."


_CUSIP = re.compile(r"[0-9A-Z]{8}[0-9]")
_NUMBER_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def looked_through_funds(positions_df: pd.DataFrame, compositions_df: pd.DataFrame,
                         securities_df: pd.DataFrame) -> "list[dict]":
    """The held funds that have fund_compositions rows, largest first, as {symbol, label,
    name, value}. ``label`` is the ticker, or the fund's name for a fund the file lists by
    its CUSIP; ``name`` is the securities table's name.

    The Household View prints this list wherever it names the funds it looks through
    (December 2026). It typed them, so it named GAOSX after GAOSX had left the household,
    and printed RFUTX's value whether or not RFUTX was held."""
    held = (positions_df.groupby("symbol")["current_value"].sum()
            .sort_index().sort_values(ascending=False, kind="stable"))
    funds = set(compositions_df["fund_symbol"])
    names = dict(zip(securities_df["ticker"], securities_df["name"]))
    out = []
    for symbol, value in held.items():
        if symbol not in funds:
            continue
        name = names.get(symbol) or symbol
        out.append({"symbol": symbol, "label": name if _CUSIP.fullmatch(symbol) else symbol,
                    "name": name, "value": float(value)})
    return out


def funds_of_funds_sentence(funds: "list[dict]", positions_df: pd.DataFrame) -> str:
    """The methodology note's account of the funds it looks through, from
    looked_through_funds. RFUTX prints its value while it is held, and is called "my
    single largest position" only while it is the household's largest holding."""
    if not funds:
        return "The household holds no fund-of-funds today."
    largest = positions_df.groupby("symbol")["current_value"].sum().idxmax()
    parts = []
    for f in funds:
        if f["symbol"] == "RFUTX":
            at = (f"my single largest position at ~${f['value']:,.0f}" if largest == "RFUTX"
                  else f"at ~${f['value']:,.0f}")
            parts.append(f"RFUTX ({f['name']}, {at})")
        elif f["label"] == f["symbol"]:
            parts.append(f"{f['symbol']} ({f['name']})")
        else:
            parts.append(f["label"])
    n = len(funds)
    count = _NUMBER_WORDS[n] if n < len(_NUMBER_WORDS) else str(n)
    kind = "fund-of-funds" if n == 1 else "funds-of-funds"
    return f"The household holds {count} {kind}, largest first: {and_list(parts)}."


def looked_through_share(funds: "list[dict]", total_aum: float) -> "str | None":
    """What share of the household the funds looked_through_funds lists hold: their value
    over the household's total, as a whole percent. None when there is no total, so the
    methodology note's placeholder raises rather than printing a share of nothing.

    Methodology decision 1 typed it as "roughly a third" (December 2026)."""
    if not total_aum:
        return None
    return f"{sum(f['value'] for f in funds) / total_aum * 100:.0f}%"


# Methodology decision 1 after its first sentence (funds_of_funds_sentence): why the funds
# are looked through, and what share of the household they hold. It said they "would
# misstate the household's true exposure by roughly a third" and that the exposure was "one
# workplace fund's glide path", both typed (December 2026).
_LOOK_THROUGH_CASE = (
    " Treating these as opaque \"target-date\" or \"multi-asset\" blobs would hide what "
    "{looked_through_share} of the household really holds. I decompose each into underlying "
    "sleeves at approximate prospectus glide-path weights, sourced and flagged as estimates. "
    "The look-through reveals that a large share of the household's apparent US-equity and "
    "international-developed exposure is actually those funds' glide paths, not discretionary "
    "positioning — invisible at the account level, obvious once decomposed."
)


def methodology_note_markdown(looks_through: bool = True) -> str:
    """Returns the household asset-location methodology note as a markdown TEMPLATE.
    Personal-mode editorial content — must never render in demo mode.

    Dollar/percent figures are {placeholders} (total_aum, self_aum, external_pct,
    off_saa_value, looked_through_share), and so are the facts that change with the
    positions file (account_count; funds_of_funds, from funds_of_funds_sentence), resolved
    by the caller from the live CSV via location_actions.render_prose — same rule as the
    Asset Location page: an unresolvable placeholder RAISES rather than rendering a stale
    number.

    ``looks_through`` says whether the household holds a fund the page looks through.
    Without one, decision 1 ends after its first sentence, which says so, and the note
    has no {looked_through_share}."""
    case = _LOOK_THROUGH_CASE if looks_through else ""
    return """\
### Methodology Note — Household-Level Asset Location
*An allocator's analysis of a multi-manager household*

**The setup.** I'm a CFA charterholder, and an advisor has managed the bulk of my investable assets for years, in a good portfolio. As I built out my own strategic asset allocation framework, I wanted to answer a question most retail tooling can't: not "how is each account doing," but "what does my entire household look like as a single allocation, and how far does it sit from the framework I would run if I controlled every dollar?" This note documents what the household-aggregation view revealed and the methodology decisions behind it.

**The structural fact that shapes everything.** Of ~{total_aum} across {account_count} accounts, exactly {self_aum} — the self-directed brokerage I opened in May 2026 — is under my discretion. The other {external_pct} is externally managed: the accounts the advisor runs, plus workplace plans invested mainly in target-date funds. This means household drift against my SAA is largely *observed*, not *actionable*. The framework is mine; the dollars mostly aren't. A tool that surfaced drift as if I could rebalance it would imply a control I don't have, so this page distinguishes self-directed (actionable) exposure from externally-managed (observed) context throughout.

**Methodology decision 1 — look-through over as-held.** {funds_of_funds}""" + case + """

**Methodology decision 2 — honest off-SAA reporting over forced mapping.** My SAA prescribes factor tilts: quality (SPHQ), value (VTV), small-value (AVUV). The advisor book holds broad-market equivalents — IXUS/VXUS for international, broad small-core rather than small-value, a range of thematic and hedged-equity strategies. The temptation is to map these onto the nearest SAA sleeve and call it close enough. I don't. Exposures that don't map cleanly to a factor-tilted SAA target are reported as "off-SAA" — held, real, but counted against no target. Roughly {off_saa_value} of the household sits in off-SAA categories: broad international, small-core, hedged equity (JHEQX, JEPI, JEPQ, HELO), thematic ETFs, multi-sector and high-yield fixed income. Forcing these into SAA sleeves would manufacture false precision; reporting them honestly is the analytical point.

**Methodology decision 3 — substitution analysis as a separate layer.** Off-SAA doesn't mean unwanted. IXUS + VXUS is a high-equivalence substitute for my VEA+IEMG international target. Broad small-core is a medium-equivalence stand-in for small-value (same size factor, different value tilt). Hedged equity is a medium substitute for US large core with downside dampening. Multi-sector credit is a low-equivalence substitute for Treasury duration — it generates yield but doesn't provide the recession ballast my framework wants from fixed income. Separating "off-SAA" from "off-SAA but a reasonable substitute" keeps the drift numbers honest while acknowledging that two allocators can express the same view through different instruments.

**The two-philosophy finding.** The deepest takeaway isn't a number — it's that the advisor's book and my framework are two coherent, defensible philosophies that happen to differ on nearly every axis. The advisor's is a risk-aware, income-focused diversifier with explicit downside management: broad-market equity core, active hedged-equity overlays that price left-tail risk, a credit-tilted fixed-income book built for yield rather than duration ballast. Mine is academically-grounded: factor tilts, Treasury and TIPS for ballast, commodities and REITs at a strategic 10%, no hedging overlay, no thematics. Neither is wrong. The advisor's optimizes for "won't blow up, generates income, sleeps well at night", which is what a careful manager of someone else's money should do. Mine optimizes for long-horizon factor premia and tax-aware location, which my situation arguably justifies. The framework's job here is to make the gap legible, not to declare a winner.

**The asset-location wrinkle.** Aggregating across accounts surfaces a tax-location pattern that's invisible account-by-account: low-tax-efficiency assets (REITs, commodities, multi-sector and high-yield bond funds, even a Bitcoin ETF) sit in the taxable account, while tax-efficient broad-equity ETFs sit in the Roth and Traditional IRAs. The textbook prescription is the reverse — shelter the tax-inefficient assets, hold the efficient ones in taxable. This isn't a criticism of the advisor; it's a common artifact of optimizing each account for diversification rather than optimizing location across the household. The page estimates the annual tax drag of the largest mislocations, ranked. The dollar figures are modest at current balances, but the pattern is the kind of thing that compounds and that only a household-level view catches.

**What this is and isn't.** This is a personal analytical tool, run on my own real positions, kept private. It's not investment advice, not a critique of the advisor, and not a coordination mandate — most of these accounts aren't mine to trade. It's an allocator's attempt to see his own total picture clearly, to articulate where his framework and the household as it stands diverge, and to be honest about which of those divergences are actionable and which are simply the shape of the household he has.
"""


class ReturnsFileError(ValueError):
    """A returns file that is there and cannot be used. The message says which file and why,
    as the Household View prints it."""


def _returns_file(csv_path, columns: "list[str]") -> pd.DataFrame:
    """The hand-typed returns file at ``csv_path``, in ``columns``: empty when there is no
    file. "12.3%" reads as 12.3, since the figures are copied from a page that prints them
    that way. A file that cannot be used raises: it used to read as if there were none, so
    one wrong heading left the page saying that no returns were on file."""
    p = Path(csv_path)
    if not p.exists():
        return pd.DataFrame(columns=columns)
    name = f"`{p.parent.name}/{p.name}`"
    try:
        df = pd.read_csv(p, comment="#", encoding="utf-8-sig")
    except (OSError, ValueError) as exc:
        raise ReturnsFileError(f"{name} could not be read as a CSV file: {exc}") from exc
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise ReturnsFileError(f"{name} has no column named {and_list(missing)}.")
    typed = df["return_pct"].astype("string").str.strip().replace({"": pd.NA, "--": pd.NA,
                                                                   "—": pd.NA})
    df["return_pct"] = pd.to_numeric(typed.str.rstrip("%"), errors="coerce").astype(float)
    wrong = typed[typed.notna() & df["return_pct"].isna()]
    if len(wrong):
        raise ReturnsFileError(f"{name} holds a return that is not a number: {wrong.iloc[0]}.")
    return df[columns].copy()


def load_household_performance(csv_path) -> pd.DataFrame:
    """Load manually-entered Fidelity performance figures (RETURNS_DIR, or the sample).

    Returns a tidy DataFrame with columns:
        account_pseudonym, return_type, period, return_pct, si_start_date, source

    Empty return_pct cells remain NaN — they are not-reported, not zero.
    A missing file is an empty DataFrame with the columns; one that is there and cannot be
    used raises ReturnsFileError.
    """
    return _returns_file(csv_path, _PERF_COLS)


def build_performance_table(
    performance_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    return_type: str = "TWR",
) -> pd.DataFrame:
    """Pivot performance data for the given return_type to one row per account.

    Returns:
        Account | Managed By | 1M | 3M | YTD | 1Y | 3Y | 5Y | Since Inception | SI Start

    All accounts in accounts_df appear; those with no data show "—".
    Self-directed account sorts first, then alphabetically.
    Return columns use "+N.NN%" format; missing values show "—".
    Managed By is manager_label's, so accounts_df needs tax_treatment too.
    """
    accts = accounts_df[["pseudonym", "display_name", "managed_by", "tax_treatment"]].copy()

    if not performance_df.empty:
        filtered = performance_df[performance_df["return_type"] == return_type].copy()
    else:
        filtered = pd.DataFrame(columns=_PERF_COLS)

    # Collect SI start dates per account
    si_map: dict = {}
    if not filtered.empty:
        si_rows = filtered[filtered["period"] == "SI"][["account_pseudonym", "si_start_date"]]
        si_map = (
            si_rows.dropna(subset=["si_start_date"])
            .drop_duplicates("account_pseudonym")
            .set_index("account_pseudonym")["si_start_date"]
            .to_dict()
        )

    # Pivot return_pct by period, indexed by account_pseudonym
    if not filtered.empty:
        pivot = filtered.pivot_table(
            index="account_pseudonym",
            columns="period",
            values="return_pct",
            aggfunc="first",
        )
        period_lookup = {p: pivot[p].to_dict() for p in pivot.columns}
    else:
        period_lookup = {}

    # Build result — left-join from accounts so all appear
    result = accts.copy()
    for period in _PERF_PERIODS:
        lookup = period_lookup.get(period, {})
        result[period] = result["pseudonym"].map(lookup)

    result["SI Start"] = result["pseudonym"].map(si_map)

    # Rename display columns
    result = result.rename(columns={
        "display_name": "Account",
        "managed_by":   "Managed By",
        "SI":           "Since Inception",
    })
    result["Managed By"] = [manager_label(m, t) for m, t in
                            zip(result["Managed By"], result["tax_treatment"])]

    # Sort: self-directed first, then alphabetical
    result["_sort"] = result["Managed By"].map({"Self": 0}).fillna(1)
    result = (
        result.sort_values(["_sort", "Account"])
        .drop(columns=["_sort", "pseudonym", "tax_treatment"])
        .reset_index(drop=True)
    )

    # Format return columns: "+N.NN%" or "—" for NaN
    for col in ("1M", "3M", "YTD", "1Y", "3Y", "5Y", "Since Inception"):
        result[col] = result[col].apply(
            lambda x: "—" if (x is None or (isinstance(x, float) and pd.isna(x))) else f"{x:+.2f}%"
        )
    result["SI Start"] = result["SI Start"].apply(
        lambda x: "—" if (x is None or (isinstance(x, float) and pd.isna(x))) else str(x)
    )

    return result[["Account", "Managed By", "1M", "3M", "YTD", "1Y", "3Y", "5Y", "Since Inception", "SI Start"]]


def accounts_without_returns(performance_table: pd.DataFrame) -> "list[str]":
    """The accounts build_performance_table shows a dash for in every period."""
    periods = ["1M", "3M", "YTD", "1Y", "3Y", "5Y", "Since Inception"]
    blank = (performance_table[periods] == "—").all(axis=1)
    return list(performance_table.loc[blank, "Account"])


def load_household_benchmarks(csv_path) -> pd.DataFrame:
    """Load household-vs-benchmark comparison data (RETURNS_DIR, or the sample).

    Returns a DataFrame with columns:
        benchmark_name, period, return_pct, as_of_range, source

    A missing file is an empty DataFrame with the columns; one that is there and cannot be
    used raises ReturnsFileError.
    """
    return _returns_file(csv_path, _BENCH_COLS)


def build_benchmark_table(benchmarks_df: pd.DataFrame) -> pd.DataFrame:
    """Build a display-ready benchmark comparison table.

    Returns: Benchmark | 1Y Return
    Row order is preserved from the CSV (Household first, then equity, then bonds).
    """
    if benchmarks_df.empty:
        return pd.DataFrame()
    result = benchmarks_df[["benchmark_name", "return_pct"]].copy()
    result = result.rename(columns={"benchmark_name": "Benchmark"})
    result["1Y Return"] = result["return_pct"].apply(
        lambda x: "—" if pd.isna(x) else f"{x:+.2f}%"
    )
    return result[["Benchmark", "1Y Return"]].reset_index(drop=True)


_HOUSEHOLD_ROW = "Household (time-weighted)"
_EQUITY_INDEXES = ("S&P 500", "Dow Jones US Total Market", "MSCI ACWI ex USA")
_BOND_INDEXES = ("Bloomberg US Aggregate Bond", "Bloomberg Municipal Bond")


def household_benchmark_sentence(returns: "dict[str, float]") -> "str | None":
    """Which indexes the household's one-year return beat and which it did not, read from
    the figures; None unless every one is there. The page typed the verdict ("trailed US
    equity benchmarks ... while exceeding both bond benchmarks", "and it does") around
    figures from the file, so a file with another result would have been contradicted, and
    a negative return printed "+-3.10%"."""
    names = _EQUITY_INDEXES + _BOND_INDEXES
    if any(pd.isna(returns.get(n)) for n in (_HOUSEHOLD_ROW, *names)):
        return None
    house = returns[_HOUSEHOLD_ROW]

    sides = {"trailed": [], "matched": [], "beat": []}
    for n in names:
        gap = round(house - returns[n], 2)            # to the figures as they are printed
        side = "beat" if gap > 0 else "trailed" if gap < 0 else "matched"
        sides[side].append(f"{n} ({returns[n]:+.2f}%)")
    verdict = "; ".join(f"it {verb} {and_list(rows)}" for verb, rows in sides.items() if rows)
    text = f"The household returned {house:+.2f}% over the year: {verdict}."
    if (all(returns[n] > house for n in _EQUITY_INDEXES)
            and all(returns[n] < house for n in _BOND_INDEXES)):
        text += (" Between the equity and the bond indexes is where a household that holds "
                 "both, and real assets, lands when stocks have a strong year.")
    return text


# The sleeves of the advisor's fixed-income book, as the Household View's synthesis
# describes it: "a multi-sector fixed income book ... built around yield generation
# through credit and floating-rate exposure rather than duration ballast". They are
# the sleeves of the six tickers that sentence typed when it was written; the tickers
# themselves are read from the book now (#706), because the manager swaps funds.
ADVISOR_FIXED_INCOME_SLEEVES: tuple[str, ...] = (
    "multi_sector_fi", "core_fi_credit", "high_yield_fi", "floating_rate",
    "high_yield_muni",
)


def advisor_fixed_income_tickers(
    positions_df: pd.DataFrame, accounts_df: pd.DataFrame, securities_df: pd.DataFrame,
) -> list[str]:
    """The tickers of the advisor's fixed-income book, read from the book: every
    holding in an account manager_label calls the advisor's whose sleeve is in
    ADVISOR_FIXED_INCOME_SLEEVES, sorted. Empty when the book holds none.

    It read every externally managed account (managed_by = 'external'), workplace plans
    included, so a plan's bond fund was listed as the advisor's (December 2026). A plan's
    funds are the plan's menu: the accounts are picked the way the page counts the
    advisor's, by manager_label, which needs each account's tax_treatment."""
    if positions_df.empty or accounts_df.empty or securities_df.empty:
        return []
    advisor = {p for p, m, t in zip(accounts_df["pseudonym"], accounts_df["managed_by"],
                                    accounts_df["tax_treatment"])
               if manager_label(m, t) == "Advisor"}
    sleeve_of = dict(zip(securities_df["ticker"], securities_df["sleeve_category"]))
    held = positions_df.loc[positions_df["pseudonym"].isin(advisor), "symbol"]
    return sorted({str(s) for s in held
                   if sleeve_of.get(s) in ADVISOR_FIXED_INCOME_SLEEVES})
