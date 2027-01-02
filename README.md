# Investment Analytics Tracker

A multi-asset portfolio measured against its own policy: return attribution, factor regressions, risk, macro context, and a locked report every quarter.

**Live demo:** [mattorefice-investment.streamlit.app](https://mattorefice-investment.streamlit.app/) &nbsp;·&nbsp; ![CI](https://github.com/MattOrefice/investment-tracker/actions/workflows/ci.yml/badge.svg) &nbsp;·&nbsp; [![Live Data Tests](https://github.com/MattOrefice/investment-tracker/actions/workflows/live-data.yml/badge.svg)](https://github.com/MattOrefice/investment-tracker/actions/workflows/live-data.yml)

Built by [Matt Orefice, CFA](https://www.linkedin.com/in/matthew-orefice-cfa-83536b190/).

---

![The Macro page: the business-cycle regime and the readings behind it, over a table of every indicator, its latest value and where it ranks](docs/images/hero_macro.png)

---

## What it answers

The demo runs a paper portfolio of ETFs from May 2025, with its policy simulated back to October 2021, so its returns, attribution, and risk are measured over five years. Its annualized return and its gap to each benchmark are on the demo's [landing page](https://mattorefice-investment.streamlit.app/), updated daily.

| Question | Page |
|----------|------|
| What is the policy, and why? | SAA |
| Did the portfolio beat its policy, and through which sleeves? | Performance, Benchmark Attribution |
| What does it hold beneath the labels: size, value, quality, duration, credit? | Factor Profile |
| Where does its risk come from, and what would a shock cost? | Risk |
| How would the policy have done since 2006? | Policy Backtest |
| Where are growth, inflation, policy, credit, and valuations against their history? | Macro |
| Do the sleeves diversify each other? | Correlations |
| Why these funds, and does a new asset belong? | Research, Asset Evaluation |
| What was traded and why, where does new cash go, and what would a sale be taxed on? | Trade Log, Capital Deployment, Tax Lots |

The primary benchmark is the portfolio's own policy: each sleeve's benchmark ETF at its SAA target weight, not the S&P 500. It is rebalanced to target weights at the start of each calendar quarter and chain-linked (the rule since September 26, 2026). A quarter's report is locked when it is taken: a later price revision cannot change it, and a correction has to be recorded in the lock and stated on the report's cover.

---

## Methodology

### Returns

Daily-linked TWR chains sub-period returns as `TWR = ∏(1 + r_t) − 1`, where `r_t = (V_t − V_{t−1} − CF_t) / V_{t−1}`. Contributions and withdrawals are netted at the end of their day, so new cash is never counted as performance. Modified Dietz weights each flow by the fraction of the period it was invested, under the same end-of-day convention. Risk metrics use the same flow-adjusted daily returns. For a single deposit the two methods agree within 1 basis point, and an identity test holds them to it.

### The simulated years

Before May 2025 the demo's portfolio is today's policy, run on the daily returns of its own funds from the first day all of them are priced. Every sleeve starts at its target and goes back to it at a month-end when one is outside its band. There are no contributions, costs, or taxes. The two records are joined on the paper portfolio's first day, so no return is made at the join. The policy took its present form in July 2026, so every return before then has the benefit of hindsight, and the pages say so where they show one. Trades, tax lots, and the quarterly reports start in May 2025.

### Attribution

Active return is split per sleeve into an allocation effect, `(w_p − w_b)(r_b − r_b,total)`, and a selection effect, `w_p(r_p − r_b)`, after Brinson and Fachler. Allocation is what weighting a sleeve away from its target did; selection is what the fund did against the sleeve's benchmark. The effects sum to total active return within 1 basis point, and a test enforces it. Over more than a year they are computed for each stretch in which neither side trades and linked by Carino's method, so five years of them sum to the annualized active return. Performance puts a stage in front of this one: what the policy itself added over a 60/40 portfolio.

### Factor regressions

Each equity sleeve is regressed on the Fama-French five factors of its own region: US factors for VOO, SPHQ, VTV, and AVUV, and Developed ex-US factors for the international funds. One regression on the whole portfolio would read foreign and real-asset returns as US alpha. The fixed-income sleeve is regressed on term and credit factors. Each international tilt fund is set beside a passive fund of its style that, like the factors, covers Canada and leaves out South Korea, so a difference in country mix is not read as skill. Standard errors are Newey-West HAC (lag = ⌊4 × (T/100)^(2/9)⌋).

A second regression sets the portfolio's excess return against the policy benchmark plus size, value, and profitability. Its intercept is the active return that neither the policy nor a style tilt explains.

### Risk

Daily excess returns are regressed on five factors at once: market, size, value, rates (IEF over cash), and credit (HYG over IEF). The same betas price five hypothetical shocks, with yield and spread moves turned into factor returns through duration: linear estimates, not forecasts. An Euler decomposition then shows each sleeve's share of volatility beside its share of capital.

### Macro

FRED series on growth, inflation, policy, credit, and financial conditions, with Shiller's CAPE, sector returns, and the size and value factors. Each reading is ranked within a stated window of its own history. A rules-based classifier names the phase of the business cycle from three of them: the NBER recession indicator, the 10-year less 2-year spread, and the unemployment rate. The rules are in [docs/regime_classifier.md](docs/regime_classifier.md).

### Asset evaluation

A candidate is judged by its own statistics, its correlation with each sleeve, what it does to the policy portfolio's Sharpe ratio and drawdowns, and what a Sharpe ratio leaves out: liquidity, tax, custody, and fit with the mandate. Bitcoin is the worked example. A separate screen takes any ticker.

### Integrity Testing

Three layers: (1) math identities that must hold by construction (Brinson-Fachler effects sum to active return, sleeve weights sum to 100%, TWR equals absolute return for a single deposit); (2) reasonability bounds with tolerance (Sortino 1.15–1.75× Sharpe in magnitude on a symmetric series, VaR and CVaR within an expected range); (3) guards that hold the prose to the data, so a figure in a sentence comes from its computation and not from a typed constant. All three layers run on every push via GitHub Actions, and each run reports its own passed and skipped counts. Most skips gate on personal-mode data files (a holdings CSV, a Fidelity export, and a populated `tracker.db`) that hold real account data and are not committed, so those skip identically in CI and in a fresh local clone.

### Data Sources

| Source | Series | Caching |
|--------|--------|---------|
| Yahoo Finance | Daily closes, dividends, and splits for every holding and benchmark | SQLite; a locked quarter keeps the prices it was computed from |
| Fund companies' distribution tables | The dividends Yahoo Finance left out or got wrong, each with its source | Committed JSON (`data/filed_dividends.json`), entered by hand |
| FRED | Yields, spreads, inflation, growth, labor, financial conditions, and the NBER recession indicator | SQLite, 24-hour TTL |
| Robert Shiller's data file (shillerdata.com) | CAPE and the S&P 500's trailing P/E (monthly) | Committed CSVs (`data/shiller_cape.csv`, `data/trailing_pe.csv`), no TTL: only `tools/refresh_market_data.py` writes them |
| Ken French Data Library | Five factors (US, Developed ex-US), UMD momentum, NYSE book-to-market breakpoints | Committed CSVs under `data/cache/` (`ff_factors_us.csv`, `ff_factors_developed_exus.csv`, `ff_umd_us.csv`, `ff_beme_breakpoints.csv`), no TTL: only `tools/refresh_market_data.py` writes them |

**Commodities.** The portfolio holds PDBC and measures it against DBC, which tracks the same index. PDBC is a regulated investment company that reports on Form 1099; DBC is a commodity pool that issues a K-1. The gap between their returns appears as selection in the Real Assets sleeve, whose benchmark is 60% VNQ and 40% DBC.

---

## Implementation

- **Stack:** Python 3.11, Streamlit, pandas, NumPy, statsmodels, Plotly, SQLite
- **Reports:** Jinja2 templates rendered to PDF by WeasyPrint (xhtml2pdf on Windows)
- **Deployment:** Streamlit Community Cloud, redeployed on each push to `main`

The analytics live in `src/`, where only the page helpers and the settings reader import Streamlit, so each function can be tested without the app. Pages are registered by hand in `app.py`: a file in `pages/` that is not listed there does not appear. The design is described in [docs/architecture.md](docs/architecture.md).

```
app.py                  landing page and page registry
assets/                 the site's stylesheet and its name as drawn
pages/                  one file a page
  1_SAA.py                    the policy: targets, bands, and the reason for each sleeve
  2_Performance.py            returns, two-stage attribution, drift, duration, PDF report
  3_Macro.py                  readings against their history, business-cycle regime
  4_Factor_Profile.py         five-factor regressions by sleeve, tilt funds against controls
  5_Asset_Evaluation.py       correlation screen for any ticker, Bitcoin case study
  6_Benchmark_Attribution.py  regression on the policy benchmark and style factors
  7_Risk.py                   factor betas, five shocks, risk by sleeve
  8_Research.py               each fund against its benchmark, and why it was chosen
  9_Correlations.py           sleeve correlations: matrix, pairs, and averages
  10_Trade_Log.py             trades, the thesis behind each, and their themes
  11_Capital_Deployment.py    where new cash goes, and which sleeves are out of band
  12_Tax_Lots.py              cost basis, holding period, and harvest candidates by lot
  16_Policy_Backtest.py       the policy on monthly returns since 2006
  13, 14, 15                  household view, asset location, liquidity: personal mode only
src/                    the analytics, data access, and report builder
templates/              the PDF report's HTML and CSS
tests/                  the pytest suite
tools/                  data refreshes and one-time migrations
docs/                   design notes, methodology, and runbooks
```

---

## Running Locally

```bash
git clone https://github.com/MattOrefice/investment-tracker.git
cd investment-tracker
python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt

# Run the demo (paper-trade portfolio, no real holdings required)
TRACKER_MODE=demo streamlit run app.py           # macOS / Linux
$env:TRACKER_MODE="demo"; streamlit run app.py   # Windows PowerShell
```

The Macro page needs a free [FRED API key](https://fred.stlouisfed.org/docs/api/api_key.html) in `.env` (see `.env.example`). For a quarterly PDF, open **Performance** and choose **Generate Quarterly Report**.

To run the test suite:

```bash
TRACKER_MODE=demo python -m pytest    # macOS / Linux
$env:TRACKER_MODE="demo"; python -m pytest  # Windows PowerShell
```

Slow and live-data tests are excluded via `pytest.ini` (`addopts = -m "not slow and not live_data"`). Do not pass a CLI `-m`: it replaces that default and silently brings back the tests that call live APIs. To run those deliberately: `python -m pytest -m "live_data"`.

The personal portfolio (`TRACKER_MODE=personal`, `data/tracker.db`) is gitignored and exists locally only. The demo portfolio (`data/demo.db`) is committed and is what the public app reads.

---

## CI/CD

GitHub Actions runs `python -m pytest -n 4` under `TRACKER_MODE=demo` on every push and pull request to `main`, on four workers with pytest-xdist (installed from `requirements-ci.txt`, which Streamlit Cloud never reads), and each run reports its own pass and skip counts. No external API is called on a pull request. A separate workflow (`.github/workflows/live-data.yml`, daily and on demand) runs only the live-data tests against the real Ken French and Yahoo endpoints, so a change in a provider's format is caught without holding up a pull request. See `docs/ci_setup.md` for branch protection and secrets.

---

## Disclaimer

A personal project, for information and education only. Nothing here is investment advice, a recommendation to buy or sell any security, or an offer of advisory services. The disclaimer printed on each PDF report is `REPORT_DISCLAIMER` in `src/reports.py`.

---

## License

MIT. See `LICENSE`.

---

## Author

Matt Orefice, CFA. [LinkedIn](https://www.linkedin.com/in/matthew-orefice-cfa-83536b190/).
