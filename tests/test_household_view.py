"""Tests for Phase 25.6: Household View page data-prep helpers.

Tests the pure data-shaping functions in src/household.py that back the
Household View page — does NOT test Streamlit rendering directly.
"""
import pathlib
import sqlite3

import pandas as pd
import pytest

from src.household_data import find_latest_positions_csv

ROOT        = pathlib.Path(__file__).resolve().parent.parent
TRACKER_DB  = ROOT / "data" / "tracker.db"
# Newest dated positions CSV in data/uploads/ (None if the personal file is absent).
HOLDINGS_CSV = find_latest_positions_csv()


# ── Helpers ────────────────────────────────────────────────────────────────────

def _tracker_db_has_schema() -> bool:
    """True only if tracker.db exists AND carries the schema (the trades table)."""
    if not TRACKER_DB.exists() or TRACKER_DB.stat().st_size == 0:
        return False
    conn = sqlite3.connect(str(TRACKER_DB))
    try:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='trades'"
        ).fetchone() is not None
    finally:
        conn.close()


def _skip_if_no_holdings():
    # These tests read BOTH the positions CSV and tracker.db. A CSV alone is not
    # enough: on a machine with a CSV but an unpopulated tracker.db (no schema) the
    # reads below would error instead of skip. Require both.
    if HOLDINGS_CSV is None or not HOLDINGS_CSV.exists():
        pytest.skip("Holdings CSV not present (personal-mode only)")
    if not _tracker_db_has_schema():
        pytest.skip("tracker.db not populated (no schema / trades table) — personal-mode only")


def _load_fixtures():
    from src.ingestion.fidelity import parse_fidelity_csv
    positions_df = parse_fidelity_csv(HOLDINGS_CSV)
    conn = sqlite3.connect(str(TRACKER_DB))
    accounts_df   = pd.read_sql_query("SELECT * FROM accounts", conn)
    securities_df = pd.read_sql_query("SELECT * FROM securities", conn)
    conn.close()
    return positions_df, accounts_df, securities_df


# ── build_drift_table ──────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def alloc_df_total():
    _skip_if_no_holdings()
    from src.ingestion.fidelity import parse_fidelity_csv
    conn = sqlite3.connect(str(TRACKER_DB))
    pos   = parse_fidelity_csv(HOLDINGS_CSV)
    acct  = pd.read_sql_query("SELECT * FROM accounts", conn)
    sec   = pd.read_sql_query("SELECT * FROM securities", conn)
    comp  = pd.read_sql_query("SELECT * FROM fund_compositions", conn)
    saa   = pd.read_sql_query(
        "SELECT asset_class_id, name, target_weight FROM asset_classes "
        "WHERE parent_id IS NOT NULL AND target_weight > 0", conn
    )
    conn.close()
    from src.household import compute_household_allocation
    return compute_household_allocation(pos, acct, sec, comp, saa, mode="look_through", scope="total")


def test_drift_table_separates_saa_and_off_saa(alloc_df_total):
    from src.household import build_drift_table
    saa_tbl, off_tbl = build_drift_table(alloc_df_total)
    assert len(saa_tbl) > 0, "SAA table should have rows"
    assert len(off_tbl) > 0, "Off-SAA table should have rows"


def test_drift_table_saa_has_drift_column(alloc_df_total):
    from src.household import build_drift_table
    saa_tbl, off_tbl = build_drift_table(alloc_df_total)
    assert "Drift (pp)" in saa_tbl.columns
    assert "Drift (pp)" not in off_tbl.columns


def test_drift_table_saa_sorted_by_abs_drift_desc(alloc_df_total):
    from src.household import build_drift_table
    saa_tbl, _ = build_drift_table(alloc_df_total)
    drifts = saa_tbl["Drift (pp)"].abs()
    assert (drifts.diff().dropna() <= 0.01).all(), (
        "SAA table should be sorted by abs(drift_pp) descending"
    )


def test_drift_table_off_saa_sorted_by_dollar_value_desc(alloc_df_total):
    from src.household import build_drift_table
    _, off_tbl = build_drift_table(alloc_df_total)
    if len(off_tbl) > 1:
        dollars = off_tbl["Actual ($)"]
        assert (dollars.diff().dropna() <= 0).all(), (
            "Off-SAA table should be sorted by dollar_value descending"
        )


# ── build_account_breakdown ────────────────────────────────────────────────────

def test_account_breakdown_no_join_key_leak():
    _skip_if_no_holdings()
    from src.household import build_account_breakdown
    pos, acct, sec = _load_fixtures()
    result = build_account_breakdown(pos, acct, sec)
    result_str = result.to_string(index=False)
    assert "pseudonym" not in result.columns
    for pseudo in acct["pseudonym"].dropna():
        assert pseudo not in result_str, (
            f"pseudonym {pseudo!r} leaked into account breakdown output"
        )


def test_account_breakdown_has_display_name_column():
    _skip_if_no_holdings()
    from src.household import build_account_breakdown
    pos, acct, sec = _load_fixtures()
    result = build_account_breakdown(pos, acct, sec)
    assert "Account" in result.columns
    assert "account_number" not in result.columns


def test_account_breakdown_has_expected_columns():
    _skip_if_no_holdings()
    from src.household import build_account_breakdown
    pos, acct, sec = _load_fixtures()
    result = build_account_breakdown(pos, acct, sec)
    for col in ("Account", "Managed By", "Tax Treatment", "Dominant Sleeve", "Total AUM ($)"):
        assert col in result.columns, f"Missing column: {col!r}"


def test_account_breakdown_has_a_row_for_each_account_in_the_file():
    """Counted from the positions file, which gained the current employer's 401(k) in
    December 2026; seven was pinned here."""
    _skip_if_no_holdings()
    from src.household import build_account_breakdown
    pos, acct, sec = _load_fixtures()
    result = build_account_breakdown(pos, acct, sec)
    accounts = pos["pseudonym"].nunique()
    assert accounts >= 1, "premise: the file holds accounts"
    assert len(result) == accounts, f"Expected {accounts} account rows, got {len(result)}"


# ── build_strategic_comparison ────────────────────────────────────────────────

def test_strategic_comparison_shape():
    from src.household import build_strategic_comparison
    df = build_strategic_comparison()
    assert df.shape == (9, 3), f"Expected (9, 3), got {df.shape}"
    assert list(df.columns) == ["Dimension", "SAA Framework", "Advisor Book"]


def test_strategic_comparison_dimension_labels():
    from src.household import build_strategic_comparison
    expected = [
        "Equity tilts",
        "Equity risk mgmt",
        "Fixed income role",
        "Fixed income duration",
        "Real assets",
        "Thematic",
        "Single stocks",
        "Active management",
        "Tax-location",
    ]
    assert list(build_strategic_comparison()["Dimension"]) == expected


def test_strategic_comparison_key_cells():
    from src.household import build_strategic_comparison
    df = build_strategic_comparison()
    assert df.iloc[0]["SAA Framework"] == "Factor (Quality, Value, Small Value)"
    assert df.iloc[2]["SAA Framework"] == "Duration ballast (Treasury + TIPS)"
    assert df.iloc[4]["SAA Framework"] == "Strategic 10% (commodities + REIT)"
    # It named GAOSX, which has left the household (December 2026).
    active = df.set_index("Dimension").loc["Active management", "Advisor Book"]
    assert active == "Hedged equity and multi-sector FI"


# ── the funds the page looks through, read from the file (December 2026) ─────────

_FUND_SECURITIES = pd.DataFrame([
    {"ticker": "RFUTX", "name": "American Funds 2060 Target Date (R6)"},
    {"ticker": "GAOSX", "name": "JPMorgan Global Allocation Fund I"},
    {"ticker": "09259D548", "name": "BlackRock LifePath Index 2065 Fund"},
    {"ticker": "VOO", "name": "Vanguard S&P 500 ETF"},
])
_FUND_COMPOSITIONS = pd.DataFrame(
    {"fund_symbol": ["RFUTX", "GAOSX", "09259D548", "31564E540"]})


def _held(**values) -> pd.DataFrame:
    return pd.DataFrame([{"pseudonym": "a", "symbol": s, "current_value": v}
                         for s, v in values.items()])


def test_the_looked_through_funds_are_the_held_ones_largest_first_a_cusip_by_name():
    from src.household import looked_through_funds
    pos = pd.concat([_held(GAOSX=300.0, VOO=900.0, RFUTX=500.0),
                     pd.DataFrame([{"pseudonym": "b", "symbol": "09259D548",
                                    "current_value": 100.0},
                                   {"pseudonym": "c", "symbol": "GAOSX",
                                    "current_value": 250.0}])])
    funds = looked_through_funds(pos, _FUND_COMPOSITIONS, _FUND_SECURITIES)
    assert [(f["label"], f["value"]) for f in funds] == [
        ("GAOSX", 550.0), ("RFUTX", 500.0), ("BlackRock LifePath Index 2065 Fund", 100.0)]
    assert "31564E540" not in {f["symbol"] for f in funds}, "a fund no longer held"


def test_rfutxs_value_and_its_rank_print_only_while_they_are_true():
    from src.household import funds_of_funds_sentence, looked_through_funds

    def said(pos):
        return funds_of_funds_sentence(
            looked_through_funds(pos, _FUND_COMPOSITIONS, _FUND_SECURITIES), pos)

    largest = said(_held(RFUTX=500.0, GAOSX=300.0, VOO=100.0))
    assert largest == ("The household holds two funds-of-funds, largest first: RFUTX "
                       f"(American Funds 2060 Target Date (R6), my single largest position at "
                       f"~${500:,.0f}) and GAOSX (JPMorgan Global Allocation Fund I).")
    second = said(_held(RFUTX=500.0, VOO=900.0))
    assert "my single largest position" not in second and f"at ~${500:,.0f})" in second
    gone = said(_held(VOO=900.0, **{"09259D548": 100.0}))
    assert gone == ("The household holds one fund-of-funds, largest first: BlackRock "
                    "LifePath Index 2065 Fund.")
    assert said(_held(VOO=900.0)) == "The household holds no fund-of-funds today."


# ── sleeve_display_name ───────────────────────────────────────────────────────

def test_sleeve_display_name_known_key():
    from src.household import sleeve_display_name
    assert sleeve_display_name("intl_all_exus") == "International (All ex-US)"
    assert sleeve_display_name("us_large_core") == "US Large Core"


def test_sleeve_display_name_fallback_title_case():
    from src.household import sleeve_display_name
    result = sleeve_display_name("something_unknown")
    assert result == "Something Unknown", f"Expected title-case fallback, got {result!r}"


# ── get_substitution_note ─────────────────────────────────────────────────────

def test_substitution_note_known():
    from src.household import get_substitution_note
    note = get_substitution_note("intl_all_exus")
    assert "Intl Dev + EM" in note
    assert "high" in note


def test_substitution_note_none():
    from src.household import get_substitution_note
    assert get_substitution_note("crypto") == "—"
    assert get_substitution_note("thematic") == "—"


# ── build_top_holdings ────────────────────────────────────────────────────────

def test_top_holdings_returns_five_rows():
    _skip_if_no_holdings()
    from src.household import build_top_holdings
    pos, acct, sec = _load_fixtures()
    result = build_top_holdings(pos, acct, sec, n=5)
    assert len(result) == 5, f"Expected 5 rows, got {len(result)}"
    assert list(result.columns) == ["Holding", "Symbol", "Account", "$ Value", "% of Household"]


def test_top_holdings_sorted_descending():
    _skip_if_no_holdings()
    from src.household import build_top_holdings
    pos, acct, sec = _load_fixtures()
    result = build_top_holdings(pos, acct, sec, n=5)
    values = result["$ Value"].tolist()
    assert values == sorted(values, reverse=True), "Holdings should be sorted by $ value descending"


# ── build_single_stock_summary ────────────────────────────────────────────────

def test_single_stock_summary_contains_mco():
    _skip_if_no_holdings()
    from src.household import build_single_stock_summary
    pos, _, sec = _load_fixtures()
    result = build_single_stock_summary(pos, sec)
    assert "MCO" in result, f"Expected MCO in summary, got: {result!r}"
    assert result.startswith("Single-stock exposure:")


# ── methodology_note_markdown ─────────────────────────────────────────────────

def test_methodology_note_returns_nonempty_string():
    from src.household import methodology_note_markdown
    note = methodology_note_markdown()
    assert isinstance(note, str) and len(note) > 0


def test_methodology_note_contains_heading():
    from src.household import methodology_note_markdown
    note = methodology_note_markdown()
    assert "Methodology Note — Household-Level Asset Location" in note


def test_methodology_note_contains_load_bearing_phrases():
    from src.household import methodology_note_markdown
    note = methodology_note_markdown()
    # The figure is templated now (resolved from the live CSV by the caller), so the
    # load-bearing phrase carries the placeholder, not a hardcoded percentage.
    assert "{external_pct} is externally managed" in note
    assert "look-through over as-held" in note
    assert "off-SAA" in note
    assert "two-philosophy finding" in note


def test_methodology_note_names_its_funds_from_the_file():
    """It typed RFUTX and GAOSX, and raised on {rfutx_value} once RFUTX left. The funds it
    looks through now come from funds_of_funds_sentence (December 2026)."""
    from src.household import (funds_of_funds_sentence, looked_through_funds,
                               methodology_note_markdown)
    note = methodology_note_markdown()
    assert "{funds_of_funds}" in note and "{rfutx_value}" not in note
    assert "RFUTX" not in note and "GAOSX" not in note
    assert "JHEQX" in note, "the note still names the hedged-equity funds it discusses"
    pos = _held(RFUTX=500.0, VOO=100.0)
    said = funds_of_funds_sentence(
        looked_through_funds(pos, _FUND_COMPOSITIONS, _FUND_SECURITIES), pos)
    assert "RFUTX (American Funds 2060 Target Date (R6), my single largest position" in said


def test_the_note_and_the_synthesis_name_roles_not_people():
    """Who runs an account is said as the page's tables say it: self-directed, or the
    advisor. Neither passage gives a relation or an age."""
    import re
    from src.household import manager_label, methodology_note_markdown
    note = methodology_note_markdown()
    page = (ROOT / "pages" / "13_Household_View.py").read_text(encoding="utf-8")
    people = re.compile(r"\b(mother|father|spouse|family|hers?)\b|-year-old", re.I)
    assert people.findall(note) == [] and people.findall(page) == []
    assert f"the {manager_label('external', 'taxable').lower()} runs" in note


def test_methodology_note_figures_are_templated_not_hardcoded():
    """Every stale figure the audit flagged must be a placeholder, not a literal,
    and the note must resolve cleanly against live-shaped values (render_prose
    raises on any unresolvable placeholder — same rule as the Asset Location page)."""
    import re
    from src.household import methodology_note_markdown
    from src.location_actions import render_prose
    note = methodology_note_markdown()
    for ph in ("{total_aum}", "{self_aum}", "{external_pct}", "{off_saa_value}",
               "{account_count}", "{funds_of_funds}", "{looked_through_share}"):
        assert ph in note, f"methodology note must template {ph}"
    # Invariant: the unresolved template carries NO hardcoded dollar figure — every
    # amount is a placeholder. Replaces a list of specific (real) stale literals;
    # no real figure appears in this test.
    assert not re.search(r"\$\s?\d", note), (
        "methodology note must not hardcode a dollar figure — template it instead"
    )
    # Synthetic substitution values — arbitrary, only exercise render_prose.
    resolved = {
        "total_aum": "$100,000", "self_aum": "$5,000", "external_pct": "95.0%",
        "off_saa_value": "$60,000", "account_count": "8",
        "funds_of_funds": "The household holds one fund-of-funds, largest first: X (Y).",
        "looked_through_share": "12%",
    }
    out = render_prose(note, resolved)
    assert all(v in out for v in resolved.values())


def _paragraph(note: str, start: str) -> str:
    found = [p for p in note.split("\n\n") if p.startswith(start)]
    assert len(found) == 1, f"premise: one paragraph starts {start!r}"
    return found[0]


def test_decision_1_sizes_its_funds_from_the_file():
    """It said looking through "would misstate the household's true exposure by roughly a
    third", and called the exposure "one workplace fund's glide path", both typed while the
    household held more than one such fund (December 2026)."""
    from src.household import methodology_note_markdown
    note = methodology_note_markdown()
    d1 = _paragraph(note, "**Methodology decision 1")
    assert ("blobs would hide what {looked_through_share} of the household really holds. "
            "I decompose each") in d1
    assert ("exposure is actually those funds' glide paths, not discretionary positioning"
            in d1)
    for typed in ("roughly a third", "one workplace fund", "misstate"):
        assert typed not in note, typed


def test_with_no_fund_to_look_through_decision_1_ends_after_its_first_sentence():
    from src.household import methodology_note_markdown
    note = methodology_note_markdown(looks_through=False)
    assert _paragraph(note, "**Methodology decision 1") == (
        "**Methodology decision 1 — look-through over as-held.** {funds_of_funds}")
    assert "{looked_through_share}" not in note
    full, short = methodology_note_markdown().split("\n\n"), note.split("\n\n")
    i = next(k for k, p in enumerate(full) if p.startswith("**Methodology decision 1"))
    assert short[:i] + short[i + 1:] == full[:i] + full[i + 1:], "only decision 1 differs"


@pytest.mark.parametrize("values, total, share", [
    ([30_000.0, 10_000.0], 73_500.0, "54%"),        # the page's synthetic file
    ([30_000.0], 63_500.0, "47%"),
    ([1.0, 0.4], 2.8, "50%"),
    ([], 100.0, "0%"),
    ([5.0], 0.0, None),                              # no total: the placeholder raises
])
def test_looked_through_share_is_the_funds_value_over_the_household(values, total, share):
    from src.household import looked_through_share
    assert looked_through_share([{"value": v} for v in values], total) == share


def test_methodology_note_raises_on_unresolvable_figure():
    from src.household import methodology_note_markdown
    from src.location_actions import render_prose
    note = methodology_note_markdown()
    with pytest.raises(ValueError):
        render_prose(note, {"total_aum": "$1", "self_aum": "$1", "external_pct": "1%",
                            "account_count": "1", "funds_of_funds": "x",
                            "off_saa_value": None})


# ── load_household_performance / build_performance_table ─────────────────────

_PERF_CSV  = ROOT / "data" / "seed" / "household_performance.csv"
_BENCH_CSV = ROOT / "data" / "seed" / "household_benchmarks.csv"


def test_load_performance_missing_file_returns_empty_df(tmp_path):
    from src.household import load_household_performance
    df = load_household_performance(tmp_path / "nonexistent.csv")
    assert df.empty
    assert list(df.columns) == [
        "account_pseudonym", "return_type", "period", "return_pct", "si_start_date", "source"
    ]


def _returns_csv(tmp_path, text: str, name="household_performance.csv", encoding="utf-8"):
    folder = tmp_path / "private"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(text, encoding=encoding)
    return folder / name


_PERF_HEAD = "account_pseudonym,return_type,period,return_pct,si_start_date,source\n"


@pytest.mark.parametrize("text, why", [
    ("account,return_type,period,return_pct,si_start_date,source\nacct_01,TWR,1M,1.0,,x\n",
     "`private/household_performance.csv` has no column named account_pseudonym."),
    (_PERF_HEAD + "acct_01,TWR,1M,1.0,,x\nacct_01,TWR,3M,n/m,,x\n",
     "`private/household_performance.csv` holds a return that is not a number: n/m."),
    ("# only comments\n", "`private/household_performance.csv` could not be read as a CSV file"),
])
def test_a_returns_file_that_cannot_be_used_says_why(tmp_path, text, why):
    """It read as an empty one, so a file with one wrong heading left the page saying that
    no returns were on file."""
    from src.household import ReturnsFileError, load_household_performance
    with pytest.raises(ReturnsFileError) as err:
        load_household_performance(_returns_csv(tmp_path, text))
    assert str(err.value).startswith(why)


def test_a_returns_file_saved_by_excel_with_percent_signs_reads(tmp_path):
    from src.household import load_household_performance
    path = _returns_csv(tmp_path, _PERF_HEAD + "acct_01,TWR,1M,+1.25%,,x\nacct_01,TWR,3M,-3.1%,,x\n"
                                               "acct_01,TWR,YTD,--,,x\n", encoding="utf-8-sig")
    got = load_household_performance(path)["return_pct"].tolist()
    assert got[:2] == [1.25, -3.1] and pd.isna(got[2])


def test_load_performance_seed_file_row_count():
    from src.household import load_household_performance
    df = load_household_performance(_PERF_CSV)
    assert len(df) == 49, f"Expected 49 seed rows (28 TWR + 21 MWR), got {len(df)}"


def test_load_performance_empty_return_is_nan_not_zero():
    from src.household import load_household_performance
    df = load_household_performance(_PERF_CSV)
    # acct_01 TWR 3M is empty in the seed file — must be NaN, not 0.0
    row = df[
        (df["account_pseudonym"] == "acct_01")
        & (df["return_type"] == "TWR")
        & (df["period"] == "3M")
    ]
    assert not row.empty, "Expected acct_01 TWR 3M row to exist"
    assert pd.isna(row.iloc[0]["return_pct"]), "Empty return_pct must be NaN, not 0.0"


def _make_accounts_df_7():
    return pd.DataFrame({
        "pseudonym": [
            "acct_01", "acct_taxable_02", "acct_roth_01", "acct_wkpl_01",
            "acct_trad_ira_01", "acct_hsa_01", "acct_wkpl_02",
        ],
        "display_name": [
            "Individual Taxable (Self-Directed)", "Individual Taxable (TOD)", "Roth IRA",
            "Former employer's 401(k)", "Traditional IRA", "HSA",
            "Former employer's plan (unvested)",
        ],
        "managed_by": [
            "self", "external", "external", "external",
            "external", "external", "external",
        ],
        "tax_treatment": [
            "taxable", "taxable", "roth_ira", "workplace_plan",
            "traditional_ira", "hsa", "workplace_plan",
        ],
    })


def _make_perf_df_twr():
    """4 accounts with TWR data; 3 absent accounts should show '—'."""
    rows = []
    for pseudo in ["acct_01", "acct_taxable_02", "acct_roth_01", "acct_wkpl_01"]:
        for period in ["1M", "3M", "YTD", "1Y", "3Y", "5Y", "SI"]:
            rows.append({
                "account_pseudonym": pseudo,
                "return_type": "TWR",
                "period": period,
                "return_pct": 5.0,
                "si_start_date": "2020-01-01" if period == "SI" else float("nan"),
                "source": "Fidelity (time-weighted, pre-tax)",
            })
    return pd.DataFrame(rows)


def _make_perf_df_mwr():
    """3 accounts with MWR data; 4 absent accounts should show '—'."""
    rows = []
    for pseudo in ["acct_01", "acct_taxable_02", "acct_roth_01"]:
        for period in ["1M", "3M", "YTD", "1Y", "3Y", "5Y", "SI"]:
            rows.append({
                "account_pseudonym": pseudo,
                "return_type": "MWR",
                "period": period,
                "return_pct": 8.0,
                "si_start_date": "2020-01-01" if period == "SI" else float("nan"),
                "source": "Fidelity (money-weighted, pre-tax)",
            })
    return pd.DataFrame(rows)


def test_build_performance_table_twr_returns_all_7_accounts():
    from src.household import build_performance_table
    tbl = build_performance_table(_make_perf_df_twr(), _make_accounts_df_7(), return_type="TWR")
    assert len(tbl) == 7, f"Expected 7 rows (all accounts), got {len(tbl)}"
    # The 3 absent accounts should have "—" for all period columns
    absent = tbl[tbl["Account"].isin(["Traditional IRA", "HSA",
                                      "Former employer's plan (unvested)"])]
    assert len(absent) == 3
    for col in ("1M", "3M", "YTD", "1Y", "3Y", "5Y", "Since Inception"):
        assert (absent[col] == "—").all(), f"Absent account has non-dash in {col}"


def test_build_performance_table_mwr_returns_all_7_accounts():
    from src.household import build_performance_table
    tbl = build_performance_table(_make_perf_df_mwr(), _make_accounts_df_7(), return_type="MWR")
    assert len(tbl) == 7, f"Expected 7 rows, got {len(tbl)}"
    # The former employer's 401(k) (acct_wkpl_01 here) and 3 absent accounts should be all "—"
    no_data = tbl[tbl["Account"].isin([
        "Former employer's 401(k)", "Traditional IRA", "HSA",
        "Former employer's plan (unvested)",
    ])]
    assert len(no_data) == 4
    for col in ("1M", "3M", "YTD", "1Y", "3Y", "5Y", "Since Inception"):
        assert (no_data[col] == "—").all(), f"MWR-absent account has non-dash in {col}"


def test_build_performance_table_no_pseudonym_leak():
    from src.household import build_performance_table
    tbl = build_performance_table(_make_perf_df_twr(), _make_accounts_df_7(), return_type="TWR")
    tbl_str = tbl.to_string()
    assert "acct_01" not in tbl_str, "Pseudonym join key leaked into performance table"


def test_build_performance_table_self_directed_sorts_first():
    from src.household import build_performance_table
    tbl = build_performance_table(_make_perf_df_twr(), _make_accounts_df_7(), return_type="TWR")
    assert tbl.iloc[0]["Account"] == "Individual Taxable (Self-Directed)"
    assert tbl.iloc[0]["Managed By"] == "Self"


@pytest.mark.parametrize("managed_by, tax_treatment, label", [
    ("self", "taxable", "Self"),
    ("self", "workplace_plan", "Self"),            # managed_by self comes first
    ("external", "workplace_plan", "Plan"),
    ("external", "taxable", "Advisor"),
    ("external", "roth_ira", "Advisor"),
    ("external", "traditional_ira", "Advisor"),
    ("external", "hsa", "Advisor"),
])
def test_manager_label_calls_only_the_advisors_accounts_the_advisors(
        managed_by, tax_treatment, label):
    """It called every account not managed by self "Advisor", workplace plans included
    (December 2026)."""
    from src.household import manager_label
    assert manager_label(managed_by, tax_treatment) == label


def test_the_returns_table_calls_a_workplace_plan_the_plans():
    from src.household import build_performance_table
    tbl = build_performance_table(_make_perf_df_twr(), _make_accounts_df_7(), return_type="TWR")
    said = dict(zip(tbl["Account"], tbl["Managed By"]))
    assert said == {
        "Individual Taxable (Self-Directed)": "Self", "Individual Taxable (TOD)": "Advisor",
        "Roth IRA": "Advisor", "Former employer's 401(k)": "Plan", "Traditional IRA": "Advisor",
        "HSA": "Advisor", "Former employer's plan (unvested)": "Plan"}


def test_load_benchmarks_missing_file_returns_empty_df(tmp_path):
    from src.household import load_household_benchmarks
    df = load_household_benchmarks(tmp_path / "nonexistent.csv")
    assert df.empty
    assert list(df.columns) == ["benchmark_name", "period", "return_pct", "as_of_range", "source"]


def test_load_benchmarks_seed_file_row_count():
    from src.household import load_household_benchmarks
    df = load_household_benchmarks(_BENCH_CSV)
    assert len(df) == 6, f"Expected 6 benchmark rows, got {len(df)}"


def test_build_benchmark_table_household_row_first():
    from src.household import load_household_benchmarks, build_benchmark_table
    df = load_household_benchmarks(_BENCH_CSV)
    tbl = build_benchmark_table(df)
    assert len(tbl) == 6
    assert tbl.iloc[0]["Benchmark"] == "Household (time-weighted)"
    # Synthetic seed value (audit #5): the real household return was replaced with an
    # obviously-round demo figure so no real track record ships in the repo.
    assert "+12.00%" in tbl.iloc[0]["1Y Return"]


def _returns(household, sp500, us_total, acwi_ex_us, us_agg, munis) -> "dict[str, float]":
    return {
        "Household (time-weighted)": household, "S&P 500": sp500,
        "Dow Jones US Total Market": us_total, "MSCI ACWI ex USA": acwi_ex_us,
        "Bloomberg US Aggregate Bond": us_agg, "Bloomberg Municipal Bond": munis,
    }


def test_the_benchmark_sentence_says_what_the_figures_say():
    """The page typed the verdict around figures it read from a file: the household "trailed
    US equity benchmarks" and "exceeded both bond benchmarks", whatever the file held."""
    from src.household import household_benchmark_sentence as sentence

    between = sentence(_returns(12.0, 20.0, 19.0, 15.0, 5.0, 4.0))
    assert between.startswith(
        "The household returned +12.00% over the year: it trailed S&P 500 (+20.00%), Dow Jones "
        "US Total Market (+19.00%), and MSCI ACWI ex USA (+15.00%); it beat Bloomberg US "
        "Aggregate Bond (+5.00%) and Bloomberg Municipal Bond (+4.00%).")
    assert "Between the equity and the bond indexes" in between

    # Stocks fell and bonds rose: the household beat the one and trailed the other.
    reversed_year = sentence(_returns(-3.1, -18.0, -19.0, -16.0, 5.0, 4.0))
    assert "The household returned -3.10% over the year" in reversed_year
    assert "it trailed Bloomberg US Aggregate Bond (+5.00%) and Bloomberg Municipal Bond" \
        in reversed_year
    assert "it beat S&P 500 (-18.00%)" in reversed_year
    assert "strong year" not in reversed_year
    assert "+-" not in reversed_year

    best = sentence(_returns(30.0, 20.0, 19.0, 15.0, 5.0, 4.0))
    assert "trailed" not in best and "beat S&P 500 (+20.00%)" in best

    level = sentence(_returns(20.0, 20.0, 19.0, 15.0, 5.0, 4.0))
    assert "it matched S&P 500 (+20.00%)" in level


def test_the_benchmark_sentence_waits_for_every_figure():
    from src.household import household_benchmark_sentence as sentence
    assert sentence({}) is None
    assert sentence(_returns(12.0, float("nan"), 19.0, 15.0, 5.0, 4.0)) is None


def test_a_negative_return_keeps_its_own_sign():
    """The table put a plus in front of every return: a loss of 3.1% read "+-3.10%"."""
    from src.household import build_benchmark_table
    tbl = build_benchmark_table(pd.DataFrame(
        {"benchmark_name": ["A", "B", "C"], "return_pct": [-3.1, 4.0, float("nan")]}))
    assert list(tbl["1Y Return"]) == ["-3.10%", "+4.00%", "—"]


@pytest.mark.parametrize("symbol, description, issuer", [
    ("RFUTX", "American Funds 2060 Target Date Retirement Fd;R6", "Capital Group / American Funds"),
    ("JEPQ", "J P MORGAN EXCHANGE TRADED FD NASDAQ EQT PREM", "JPMorgan"),
    ("CIBR", "FIRST TR EXCHANGE TRADED FD II NASDAQ CYB ETF", "First Trust"),
    ("BOTZ", "GLOBAL X FDS RBTCS ARTFL INTE", "Global X"),
    ("SPAXX", "HELD IN MONEY MARKET", "Fidelity"),
    ("31564E540", "FID FRDM INX 2065 T", "Fidelity"),
    ("XYZ", "EXAMPLE CORP COM USD0.01", "Other"),
])
def test_an_issuer_is_read_from_the_words_the_export_prints(symbol, description, issuer):
    from src.household import _infer_issuer
    assert _infer_issuer(description, symbol) == issuer


def test_what_has_no_named_issuer_ranks_last():
    """"Other" led the table with nearly half the household: it held the largest single
    fund, whose family the function did not know."""
    from src.household import build_issuer_concentration
    pos = pd.DataFrame({"symbol": ["X", "VOO", "IWB"], "current_value": [900.0, 50.0, 100.0],
                        "description": ["UNKNOWN COMPANY", "VANGUARD S&P 500", "ISHARES RUSSELL 1000"]})
    assert list(build_issuer_concentration(pos)["Issuer"]) == [
        "iShares / BlackRock", "Vanguard", "Other"]
