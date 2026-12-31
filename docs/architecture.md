# Architecture

Technical design reference for the investment analytics tracker. Three-minute read.

---

## Overview

A personal investment analytics system built to mirror an institutional allocator workflow. The application runs in two modes controlled by the `TRACKER_MODE` environment variable:

- **personal**: local only, reads from `data/tracker.db` (real holdings, gitignored). Must be requested explicitly.
- **demo** (default): public deployment on Streamlit Community Cloud, reads from `data/demo.db` (fake paper trades, committed)

Mode resolution fails closed: an unset, unreadable, or unrecognised `TRACKER_MODE` resolves to demo, never personal. The modes are not symmetric in failure cost — demo on a local machine is a visibly wrong portfolio, whereas personal on the public deployment would put the Household View in the nav and enable writes on an anonymous app.

The same codebase handles both modes. `src/config.py` resolves `DB_PATH` and API keys from `st.secrets` first (Cloud), then `.env` (local).

---

## Data flow

Four external data sources feed the system:

```
Yahoo Finance (v8/chart API)  →  src/prices.py  →  SQLite prices table
FRED API                      →  src/macro.py   →  SQLite macro_cache table (24h TTL)
Ken French Data Library       →  src/factors.py →  data/cache/ff_factors_*.csv, ff_umd_us.csv, ff_beme_breakpoints.csv (committed inputs, no TTL)
shillerdata.com (ie_data.xls) →  src/shiller.py →  data/shiller_cape.csv (committed input, no TTL)
                              →  src/trailing_pe.py →  data/trailing_pe.csv (committed input, no TTL)
```

CAPE and the trailing P/E come from Robert Shiller's own data file, which he publishes at shillerdata.com about once a month. There is no fallback: a fetch that fails leaves the committed files as they are. `data/shiller_cape.csv` and `data/trailing_pe.csv` are committed inputs with no TTL: `src/shiller.py` and `src/trailing_pe.py` read them and never fetch, and `tools/refresh_market_data.py` is their only writer.

Prices and FRED series are cached locally as they are read. `src/prices.py` calls the Yahoo Finance v8/chart endpoint directly via `requests` (not the `yfinance` library) with a browser User-Agent header to avoid 429 rate-limiting. The Ken French factor files are committed inputs under `data/cache/` (`ff_factors_us.csv`, `ff_factors_developed_exus.csv`, `ff_umd_us.csv`, and `ff_beme_breakpoints.csv`) with no TTL: `src/factors.py` reads them and never fetches, and `tools/refresh_market_data.py` is their only writer.

The SQLite database (`src/db.py`) is the single source of truth for portfolio state. `get_connection()` is the only connection factory; all modules that touch the DB import from there.

---

## Module organization

The analytics in `src/` import no Streamlit, so each function can be tested without the app. Two modules do import it: `ui_helpers.py`, the page helpers, and `config.py`, which reads `st.secrets`.

**Portfolio state**

| Module | Responsibility |
|--------|---------------|
| `db.py` | `get_connection()`, schema definitions |
| `config.py` | `DB_PATH`, `IS_DEMO`, API key resolution |
| `prices.py` | Yahoo Finance fetch + SQLite cache; `get_prices()`, `bulk_refresh()` |
| `holdings.py` | Net shares, `get_portfolio_value_series()`, sleeve weights, inception date |
| `simulated_history.py` | The demo's years before its ledger: today's policy simulated from October 2021 and joined to the paper portfolio's record. Computed on read; no report reads it |
| `returns.py` | Daily-linked TWR, Modified Dietz, `annualize()`, `period_return()` |
| `headline.py` | The landing page's four figures, from the same functions as the Performance page's |
| `cache.py` | Quarter locks: a completed quarter's inputs, held so its report cannot move |

**Attribution and factor analysis**

| Module | Responsibility |
|--------|---------------|
| `attribution.py` | Brinson-Fachler decomposition; algebra check assert (allocation + selection = active) |
| `linked_attribution.py` | The same over years: run on each stretch in which nothing trades, and linked by Carino's method |
| `benchmarks.py` | SAA-target-weighted blended benchmark; per-sleeve benchmark series |
| `factors.py` | FF5 per-sleeve regressions (US and Developed ex-US); benchmark-relative regression; dynamic interpretations |
| `risk.py` | Five-factor risk model, scenario shocks, risk contribution by sleeve |
| `policy_backtest.py` | The SAA policy applied to monthly returns since 2006, from committed files |

**Macro and research**

| Module | Responsibility |
|--------|---------------|
| `macro.py` | FRED integration, the regime classifier, CAPE excess yield, dynamic interpretations |
| `fomc.py` | The Federal Reserve's published meeting dates |
| `shiller.py` | CAPE from Robert Shiller's data file (shillerdata.com); reads the committed `data/shiller_cape.csv` and never fetches |
| `asset_evaluation.py` | Pure functions for SAA candidate analysis: Sharpe contribution, correlation, drawdown, mean-variance tangency |
| `positioning.py` | Active tilts, effective duration, scenario analysis (pure functions, no DB access) |
| `rebalance.py` | Band-breach detection, contribution allocation (pure functions, no DB access) |

**Operations and output**

| Module | Responsibility |
|--------|---------------|
| `tax_lots.py` | Lot-level cost basis, holding period, harvest candidates |
| `drip.py` | Dividend tracking, reinvestment simulation |
| `reports.py` | PDF assembly: data collection, Jinja2 render, WeasyPrint (Linux) / xhtml2pdf (Windows) |
| `ui_helpers.py` | The parts every page is built from: its head, key figures, rows of sections, charts, and tables of figures |
| `charts.py` | Charts drawn both on a page and in the PDF, and the site's chart colors |
| `asof.py` | `as_of_banner()` — shared date display used on every page |

---

## Pages as presentation

Pages in `pages/` import from `src/`, lay the results out, and draw the charts. A figure that more than one place shows is computed in `src/` once, so a page and the PDF cannot disagree.

`app.py` is the landing page. Pages are registered explicitly via `st.Page(...)` calls passed to `st.navigation()` — not auto-discovered from `pages/`; a page absent from that list stays invisible in the sidebar even if it imports cleanly and passes its own tests (see the CHANGELOG entry "Risk page registered in navigation..."). The `IS_DEMO` flag from `src/config.py` gates write operations and shows a demo-mode banner; no page bypasses this check.

Every page is set on one grid: three columns on a big monitor, two in a narrower window, one on a laptop or a phone. `assets/site.css` is its one stylesheet, which `app.py` puts on every page, and a page asks for its layout by calling a helper in `src/ui_helpers.py`, never by writing a rule. The font and the colors are the theme's, in `.streamlit/config.toml`. The PDF is assembled by `src/reports.py` from the same data functions, with its own charts.

---

## Testing strategy

Tests in three layers, organized to catch different failure modes:

**Layer 1 — Math identities**
Unit tests against hand-calculated values. Cover TWR chain-linking, Modified Dietz mid-period deposits, Brinson-Fachler algebra (allocation + selection must equal active return within 0.001 bps), and factor regression plumbing. Located in `tests/test_returns.py`, `tests/test_attribution.py`, `tests/test_factors.py`.

**Layer 2 — Reasonability bounds**
Tests that assert outputs fall within plausible ranges given demo-db inputs — portfolio values between $5k and $500k, alpha between −5000 and +5000 bps, R² between 0 and 1, sleeve weights summing to ~1.0. Located in `tests/test_bound_layer2.py`. These catch regressions that pass math checks but produce nonsensical values.

**Layer 3 — Prose and structure guards**
Snapshot tests (`tests/test_interpretation_snapshots.py`) pin exact string output of eight of the nine `interpret_*` functions in `src/macro.py` and `src/factors.py`; the ninth, `interpret_nfci`, was added later and is covered by ordinary unit tests in `tests/test_interpretations.py` rather than a pinned snapshot. Any change to a snapshotted interpretation triggers a diff; placeholder bugs (unclosed `{variable}` strings) are caught immediately. Repository structure tests (`tests/test_repo_structure.py`) assert that required files exist and CI fixtures are wired correctly.

CI runs on every commit via GitHub Actions.

---

## Key design decisions

**Per-sleeve factor regressions, not a single portfolio regression.**
Running one FF5 regression on the full portfolio mixes US equity, international, and real-asset returns into a model that only spans US factors. In testing, this produced a spurious +826 bps significant alpha — the model was misspecifying international return variance as unexplained residual. Per-sleeve regressions with region-appropriate factor sets (US factors for VOO/SPHQ/VTV/AVUV, Developed ex-US factors for the international funds) eliminate this misspecification. The design decision is documented in `src/factors.py`'s module docstring.

**SAA-target-weighted blended benchmark.**
Performance is measured against a custom benchmark built from SAA target weights applied to each sleeve's benchmark ticker (SPY, EFA, IEF, etc.). This is not the S&P 500. It separates the question "did we beat the S&P 500?" (answered on the Performance page) from "did we add value relative to our own policy benchmark?" (answered on Benchmark Attribution). The blended benchmark is constructed in `src/benchmarks.py` and used as the Bench-RF regressor in `src/factors.py`.

**Dynamic interpretations driven from live data.**
Each metric panel on the Macro and Factor Profile pages ends with a prose sentence generated by an `interpret_*` function. These functions take numeric values (current reading, percentile) and return calibrated text tied to specific portfolio sleeves. The text updates as data updates — no hardcoded commentary. Snapshot tests lock the output so rewording is intentional, not accidental.

**Demo-mode write protection.**
`IS_DEMO` from `src/config.py` is checked before any SQLite write in the application layer. The demo deployment on Streamlit Community Cloud serves `data/demo.db` as a read-only artifact. This lets the same codebase serve both a live personal tracker and a public demo without conditional logic scattered across pages.

---

## Personal-mode household aggregation (Phase 25)

The application's dual-mode design separates two distinct use cases. The demo deployment runs on Streamlit Community Cloud, served from `data/demo.db` — a committed SQLite file containing paper trades representing the public artifact. Personal mode runs locally against `data/tracker.db`, which holds real account data and is gitignored. Both modes execute the same codebase; `TRACKER_MODE` selects which database and which pages are active.

Phase 25 added an ingestion and aggregation layer that lives entirely inside personal mode: a Fidelity CSV ingestion module (`src/ingestion/`), an accounts metadata table with pseudonymization and `managed_by` flags, a household securities sleeve mapping loader, fund composition look-through for target-date and allocation funds, and a Household View page aggregating all accounts against the SAA with scope and fund-treatment toggles, off-SAA exposure reporting, and asset-location observations. The corresponding schema migrations applied to `demo.db` were strictly additive — new columns default to null or zero, new tables are empty — so the demo artifact is structurally extended but behaviorally unchanged. The Household View page (`pages/13_Household_View.py`) is registered in `st.navigation` only when `TRACKER_MODE=personal`; direct URL access on Cloud returns "Page not found."

This establishes the pattern for future personal-mode extensions: schema changes to `demo.db` must be additive and inert, and page registration must be mode-gated. Personal-mode features can therefore extend both the schema and the page set without affecting the public artifact, provided these two constraints are observed.

---

## Household View analytical extensions (Phase 26)

Phase 26 extended the Household View with editorial context and asset-location analytics: an advisor-vs-SAA strategic comparison section (26.0) and a suite of analytical panels covering drift sort, tax-drag ranking, sleeve substitution mapping, and concentration analysis (26.1). The demo-vs-personal split established in Phase 25 continues to hold — no Phase 26 features are accessible in demo mode. The 22 macro render tests in `tests/render/test_macro_render.py` were marked `@pytest.mark.live_data` and excluded from the default suite via `addopts` in `pytest.ini`; they run only when opted in with `-m live_data`, keeping the default suite deterministic in CI.
