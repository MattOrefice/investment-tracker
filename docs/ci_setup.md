# CI Setup — GitHub Actions, Branch Protection, and Secrets

## Overview

CI runs on every push and PR to `main` via `.github/workflows/ci.yml`.  
Fast tests (no `@pytest.mark.slow`) run on `ubuntu-24.04` / Python 3.11 with `TRACKER_MODE=demo`, on four workers (`-n 4`, pytest-xdist from `requirements-ci.txt`, #544).

---

## Branch protection (GitHub → Settings → Branches)

1. Go to **Settings → Branches → Add branch protection rule**
2. Branch name pattern: `main`
3. Enable:
   - ✅ **Require status checks to pass before merging**
     - Add status check: `test` (the job name in ci.yml)
   - ✅ **Require branches to be up to date before merging**
   - ✅ **Do not allow bypassing the above settings** (prevents admins from merging red)
4. Leave "Require a pull request before merging" **off** — this is a solo project; direct push to main is intentional.

With these rules, GitHub will block merging any PR whose CI run is red.  
The pre-push test gate in `tools/push-and-verify.sh` provides the same protection for direct pushes.

---

## Secrets (for Streamlit Cloud, not GitHub Actions)

GitHub Actions tests run in `TRACKER_MODE=demo` and do not need a FRED API key.  
The only secret required by CI is none — the workflow sets `TRACKER_MODE: demo` inline.

For **Streamlit Cloud** deployment secrets (set in the Cloud dashboard, not committed):

| Secret key | Purpose |
|---|---|
| `TRACKER_MODE` | Set to `demo` |
| `FRED_API_KEY` | FRED macro data (Series: T10Y2Y, DFF, BAMLH0A0HYM2, USREC) |
| `password` | Streamlit built-in auth (single shared password) |

These go in **App settings → Secrets** on share.streamlit.io, not in `.streamlit/secrets.toml` (which is gitignored anyway). The `.streamlit/secrets.toml.example` file documents the expected structure.

### Secret resolution order in src/config.py

```
st.secrets  →  os.getenv / .env  →  hardcoded default ("demo")
```

The default is **demo**, and resolution fails closed: unset, unreadable, and unrecognised values all resolve to demo. Personal mode must be asked for explicitly. This matters most on Cloud, where `TRACKER_MODE` lives only in the Streamlit dashboard's secrets — if it were ever unset there, the old `"personal"` default would have put the Household View in the nav and enabled writes on a public app.

`src/config.py` catches only the expected miss — `StreamlitSecretNotFoundError`, which Streamlit raises (rather than returning the `.get()` default) when no secrets file exists, the normal case for local dev, pytest, and CI. Any other secrets failure propagates: an unexpected error while reading config must not be silently reinterpreted as "no secret set". This replaces the blanket `try/except Exception` from Phase 12.2, which swallowed every failure into the fallback path.

---

## Email / notification suppression

By default GitHub sends an email for every failed CI run. To suppress:

1. **Account-level**: github.com → Settings → Notifications → Email → uncheck "Failed workflows only on your default branch" or set to "Don't notify me"
2. **Per-repo**: Repository → Watch → Custom → uncheck "Actions"

For solo projects, suppressing all Actions emails and relying on the red ✗ badge on commits is cleaner than inbox noise on every push.

---

## Pre-push test gate

`tools/push-and-verify.sh` runs `python -m pytest -m "not slow"` before every `git push`.  
This catches failures before they reach CI, keeping the commit history clean.

```bash
# Normal push (runs tests first):
bash tools/push-and-verify.sh main

# Emergency bypass (creates a CI risk — use only for non-code commits like docs):
SKIP_TESTS=1 bash tools/push-and-verify.sh main
```

**Do not use `SKIP_TESTS=1` for commits that touch `src/`, `tests/`, `pages/`, or `templates/`.**

---

## Keep-awake workflow

`.github/workflows/keep-awake.yml` runs every hour at minute 17 (`17 * * * *`, plus manual
dispatch) to keep the public Streamlit Cloud demo from sleeping. Community Cloud's free tier
sleeps an app after ~12h of inactivity, and a plain HTTP ping does not wake it — the request
gets a static shell while the Python backend stays asleep. The workflow instead opens the app
in headless Chromium via Playwright (`scripts/keep_awake.py`), which runs the page's JS, opens
the WebSocket, and clicks the wake button if the app has gone to sleep. A visit takes about a
minute.

It ran every 3 hours at minute 0 until December 2026. GitHub runs schedules best-effort and
names the start of every hour as a busy time, when scheduled runs are delayed or dropped: from
December 1 to 15, 2026 GitHub ran the job 25 times instead of 120, up to 28 hours apart.
`tests/test_keep_awake_schedule.py` reads the cron: every hour, and not at minute 0.

Every hour did not fix it: GitHub ran the hourly schedule once in its first 16 slots
(December 28 to 29, 2026). So each run also starts the next visit. After the visit, the
workflow's `next` job waits on the `keep-awake-timer` environment, whose wait timer holds the
job without using a runner. Then it dispatches the workflow on main, unless a newer run of it
exists. Only the newest run carries on, so two runs never keep two chains going: a run that
starts while another waits, scheduled or by hand, becomes the newest one, and the older one
starts nothing when its timer ends. `deployment: false` keeps the job out of the repository's
Deployments. The job runs after a failed visit too, and starts nothing if the run is
cancelled.

The schedule stays, to restart the chain if a link is ever missed: a dispatch that fails, or
a run cancelled while it waits. The two together mean a visit about every five hours from the
chain, plus any scheduled run GitHub does start.
`tests/test_keep_awake_starts_its_next_visit.py` reads the job and runs its shell step with a
stand-in for `gh`.

The wait timer is set in the repository's settings, not in the workflow: 300 minutes, with no
reviewers. Read it with
`gh api repos/MattOrefice/investment-tracker/environments/keep-awake-timer --jq .protection_rules`,
and set it with
`gh api -X PUT repos/MattOrefice/investment-tracker/environments/keep-awake-timer -F wait_timer=300`.
Without the timer, each run would start the next one as soon as its visit ended, so keep it
set.

GitHub also turns off a public repository's scheduled workflows after 60 days without
activity in the repository. If that happens, re-enable the workflow from its Actions page.

---

## Diagnosing CI failures

If a CI run shows red:

1. Go to **Actions → the failing run → test job → expand the failing step**
2. The `--tb=long` flag in ci.yml shows full tracebacks, not one-liners
3. The "Show key package versions" step shows which Streamlit/WeasyPrint/kaleido versions CI resolved — useful for environment-mismatch debugging
4. Common failure modes:
   - `st.secrets` exception escaping the `except` block → `src/config.py` version guard
   - WeasyPrint missing system libs → ci.yml installs no apt package; its REMOVED note records why (the step hung, and nothing CI asserted needed it). CI has only the libraries the runner image already carries. Streamlit Cloud installs Pango and HarfBuzz from packages.txt (#598)
   - `tests/test_the_pdf_draws_its_charts.py` printing "chart not available" → kaleido 1.5.0 found no browser or got none back. CI uses the Chrome GitHub's runner already has, with no apt step, so a runner image without Chrome shows here first (#567)

See `docs/phase_12_2_ci_diagnostic.md` for the Phase 12 root-cause analysis and applied fixes.
