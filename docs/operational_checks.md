# Operational Checks

Periodic maintenance tasks to keep the portfolio tracker running correctly.

---

## Daily / on-demand

### Refresh prices cache

Run when the bound test soft-warns about cache staleness, or before generating a quarterly report:

```bash
python scripts/rebuild_prices_cache.py
```

Or for a specific date window:

```bash
python scripts/rebuild_prices_cache.py --since 2025-01-01
```

SPAXX and DJP are excluded automatically (SPAXX = $1.00 constant; DJP = delisted 2020).

### Run fast tests

```bash
python -m pytest                                 # fast tests only (slow + live_data excluded via pytest.ini)
python -m pytest -m "slow and not live_data"      # only the slow/network-bound tests
python -m pytest -m "not slow and not live_data"  # explicit fast filter (same as default)
python -m pytest -m "bound and not live_data"     # only Layer 2 reasonability bounds
```

Always include `and not live_data` in a CLI `-m` filter. A bare `-m` flag overrides
`pytest.ini`'s `addopts` entirely rather than narrowing it, which silently re-includes
the live external-API tests (see README.md's Running Locally section).

---

## Quarterly

### Update fund durations

`data/etf_metadata.json` holds each bond fund's duration with its measure, its source, and
its as-of date. The Performance page, the fund rationales, and the scenario model read it,
and a quarter lock keeps the durations its report used. Each quarter, read the issuer's page
again and commit the new figures with their dates.

### Verify ETF expense ratios

Expense ratios are in the securities table, seeded from `src/seed_securities.py`; SPAXX's is
in `pages/8_Research.py`. Review them once a year against each fund's prospectus. A change
goes to the seed and, through a migration in `tools/`, to the committed books.

### Add the Federal Reserve's meeting dates

`src/fomc.py` holds the published FOMC dates, which the Fed announces more than a year ahead
and sometimes revises. Read them again from federalreserve.gov when the calendar's last year
begins.

---

## Semi-annual / as-needed

### Review CAPE data freshness

CAPE and the trailing P/E come from Robert Shiller's own data file, `ie_data.xls` on
shillerdata.com, which he updates about once a month, in its first days.
`data/shiller_cape.csv` and `data/trailing_pe.csv` are committed inputs with no TTL:
nothing refreshes them at runtime, and the Macro page's "Force refresh" button re-fetches
FRED only. The Macro page shows a staleness note once a file's newest reading is older
than `asof.MARKET_DATA_STALE_DAYS_VALUATION` days. To refresh them, run `python
tools/refresh_market_data.py --files cape pe` and commit the diff. The tool refuses a
file that ends before the one on hand.

### The factor regressions' sleeve weights read the SAA targets

The US equity and fixed-income sleeve regressions weight each fund by its sleeve's SAA
target, read when the regression runs (`factors.target_weights`, #525). A revised
target reaches them with no code change, and a quarter lock holds the targets its report
was computed with, so a revision moves no locked quarter. Nothing here needs updating
when the SAA changes; a fund added to or removed from a regressed sleeve is a change to
`factors._US_FUNDS` or `factors._FI_FUNDS`.

The tests `test_prose_us_weights_come_from_the_db_targets` and
`test_prose_fi_weights_come_from_the_db_targets` fail if the weights stop following the
targets.

---

## One-time setup

### Configure real portfolio database

1. Copy `data/demo.db` to `data/tracker.db` (or let `src/db.py` auto-create it)
2. Seed the SAA: `python src/seed_saa.py`
3. Seed securities: `python src/seed_securities.py`
4. Enter real trades via the Trade Log page or directly via sqlite3

### Streamlit Cloud deployment

1. Push `data/demo.db` to main (it is committed; `tracker.db` is gitignored)
2. Set `TRACKER_MODE=demo` in Streamlit Cloud secrets
3. Set `FRED_API_KEY` in Streamlit Cloud secrets
4. Set `password` in `.streamlit/secrets.toml` on the deployment host

See `.streamlit/secrets.toml.example` for the template.
