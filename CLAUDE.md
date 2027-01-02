# Project guidance for Claude Code

## Commits
- Do NOT add `Co-Authored-By` trailers to any git commit in this
  project. No AI attribution in commit messages. Commits are
  authored solely by the repository owner.
- Match the existing commit style: concise subject, optional short
  body (e.g. "Phase NN: <change>").

## Verification discipline (non-negotiable)
- The push proof has TWO forms and they are not interchangeable. Run
  the one that matches the stage, and say which ref you checked:
    - pre-merge, on a feature branch:
      `git log origin/<branch>..HEAD` empty means pushed.
    - post-merge, on main:
      `git log origin/main..HEAD` empty means shipped.
  An earlier version of this bullet named only the second and called
  it "the only proof of a push". That is right about merges and wrong
  about branches: run it pre-merge and it PRINTS the commit — correctly,
  since origin/main does not have it yet — and the output reads exactly
  like a failed push. A local commit is still not "shipped."
- After a merge, also confirm the merge tree matches the tip CI passed
  on: `git rev-parse main^{tree}` vs `<verified-tip>^{tree}`. Equal
  trees are what make CI's green a statement about what actually
  landed. Two PRs merged back to back produce a tree no CI run tested.
- For UI changes, rendered-output verification in local Streamlit
  is required; passing tests is necessary but not sufficient.
- `git diff --stat` CANNOT tell you whether a committed SQLite file
  changed. It prints `Bin 28254208 -> 28254208 bytes` whether demo.db
  is clean or carries hundreds of rows of drift — the size is stable
  because sqlite reuses pages. Use `python tools/fingerprint_db.py
  data/demo.db`, which compares per-table row counts and content
  hashes and names both sides of the comparison.
  THE SUITE DRIFT THIS GUARDED AGAINST IS FIXED (#227/#269, 2026-08-19).
  A local personal-mode run used to write the TRACKED demo.db — nine
  runs for nine, +235 to +324 price rows each — because some tests open
  it directly regardless of mode. `tests/conftest.py` now redirects
  write-mode opens of `data/*.db` to a per-session copy, and the suite
  additionally self-checks every `git ls-files data` entry (per-test
  stat names the culprit; per-session sha256 is authoritative, #271/#272).
  A GREEN SUITE IS NOW THE PROOF that nothing moved.
  So fingerprint_db is no longer a gate before every commit — it is the
  DIAGNOSTIC you run to find out WHAT changed once the suite reports that
  something did, because it is the only thing that names tables and row
  counts. Pair it with `sha256sum data/tracker.db`, which nothing else
  covers. Keep the `git diff --stat` warning above: it stays true, and it
  is why a byte-size check can never stand in for either.
- State root cause in plain English before changes that touch
  multiple files or git history.

## Before every push
- Run the full CI-style suite on the tip you will push: `TRACKER_MODE=demo
  python -m pytest -q -n 4` in a worktree with no `data/tracker.db`, with
  `requirements-ci.txt` installed: it is `requirements.txt` plus pytest-xdist,
  pinned, which only the test run needs and Streamlit Cloud never installs (#544).
  A targeted run cannot see a relationship between two correct lines (#366, #380,
  #387).
- A local suite run never shares the machine with another suite run (#612). Two
  `-n 4` runs started together put two kaleido Chrome sessions side by side, and
  the PDF chart test's teardown caught kaleido's pipe-logger thread still running.
  The same tree gave no such error run alone. Start the CI-style suite, the
  `live_data` tests or the personal harness only when no other run is going.
- For any PR that changes a rendered page, ALSO run the `live_data` tests in
  demo mode, as the scheduled job does: `TRACKER_MODE=demo python -m pytest -m
  live_data -q`. pytest.ini excludes them from the default suite and PR CI, so a
  PR can break them unseen; #387 hid Macro's Forward P/E panel, a `live_data`
  test pinned it, and main's scheduled job went red the next morning (#394).
  They make live calls, so run them with the network up and WITHOUT a FRED key:
  the scheduled job sets none (`.github/workflows/live-data.yml`). Run them in
  the suite's worktree, which has no `.env` to supply one, with the variable
  unset in the shell: `env -u FRED_API_KEY TRACKER_MODE=demo python -m pytest -m
  live_data -q`. This step said "FRED_API_KEY set" until #485: a `live_data`
  test that needed FRED passed three pre-push runs with the key and failed on
  schedule without it. A test that needs a FRED series goes in the default suite
  with that series stubbed.
- Every direct dependency is pinned exactly (decided by the owner on October 22,
  2026), and moving one is its own PR, with the full suite and the personal golden
  on the new version, as #678 did for pandas.
- A local run that fails only with Windows' "paging file is too small" or a
  MemoryError, in a test the change doesn't touch, is re-run once, alone, on the
  same tip. A pass is reported with both runs and the run carries on; a second
  failure is a STOP.
- CI that runs out of time with no test failed, after an install step at least twice
  as long as main's last green run's, is re-run once (#786). A pass is reported with
  both runs and the run carries on. A second red is a STOP. #785's PR run was cut off
  that way on a runner about four times slower from its install step on, and the same
  tip passed on its re-run.

## Modes
- TRACKER_MODE controls demo (Streamlit Cloud, public, paper-trade)
  vs personal (local, real household data in data/tracker.db).
- Personal-mode data and the Household View page must NEVER deploy
  publicly. demo.db schema changes stay additive and inert.
- data/uploads/*.csv and data/tracker.db are gitignored — never
  commit them.
- private/account_map.json is required for personal-mode Fidelity ingest
  (maps raw account numbers to pseudonyms). Gitignored — copy manually
  between machines, never commit.
- private/household_performance.csv and private/household_benchmarks.csv hold
  the returns the Household View prints, typed in from Fidelity. Without them
  it says none are on file. Their namesakes in data/seed/ are made up and
  only show the format.

## Layout
- Every page is set on one grid (decided by the owner on December 31, 2026).
  `assets/site.css` is the site's one stylesheet, and `src/ui_helpers.py` holds the parts
  a page is built from: `page_head`, `key_figures`, `page_notes`, `panels`, `panel_head`,
  `reading_head`, `show_legend`, `show_chart` and `figures_table`. A page calls them and
  writes no CSS of its own.
- A page is its head, six key figures or none, a row of notes, then its sections. The
  sections of a row open on one line, each with its name and its controls.
- A chart's key is on its heading's line, and what a reference line means is in the
  caption under the chart. Neither is printed over the series.
- After a change to a page or to the stylesheet, run `python scripts/check_layout.py`
  against the running app. It opens every page in a real browser at 3,408 by 1,640 (the
  owner's monitor at 75% zoom) and four smaller sizes, and names what a glance at a picture
  misses: text over text, text cut off, a page that scrolls sideways, a column with no
  width. Then look at the pictures it saves.

## Simulated years (demo only)
- The demo's history starts in October 2021 (decided by the owner on December 25,
  2026, changing the rule of October 18, 2026 on #667 that kept simulated history on the
  Policy Backtest page). `src/simulated_history.py` runs today's policy on the committed
  prices up to the ledger's first day and joins the two. It is computed on every read
  and stored nowhere. The landing page, Performance, Benchmark Attribution, Factor
  Profile and Risk open on it.
- No report section and no quarter lock reads it, and `tests/test_simulated_history.py`
  fails on an import from one. Trade Log, Tax Lots and the quarterly report start with
  the ledger.
- A changed target, band or fund is a new policy: move `POLICY_SET` to its date, and the
  hash beside it in that test. The pages call every return before that date hindsight.

## Tests
- Live-data tests (FRED etc.) are marked @pytest.mark.live_data
  and excluded from the default suite via pytest.ini. Do not
  un-exclude.
- A TEST-COUNT BASELINE IS MEANINGLESS WITHOUT ITS HARNESS. Quote
  them together, and match the harness on BOTH sides of any
  comparison — including a run made only to confirm nothing moved.
  There are two harnesses and they produce different numbers from the
  same tree:
    - LOCAL, personal mode: plain `python -m pytest -q`. `.env` pins
      TRACKER_MODE=personal, so DB_PATH=data/tracker.db and the
      personal fixtures are present. Guards UP (see below) — since
      #269/#270 both guard states give identical failure sets by name,
      so guards-up is the default rather than merely permitted.
    - CI, demo mode: `python -m pytest --tb=long -q -n 4` with
      TRACKER_MODE=demo and NO data/tracker.db (it is gitignored, so
      tests keyed on the personal cache skip). This is the only
      demo-mode full suite that matters — verify it by SHA rather than
      reproducing it locally.
  CI runs the suite on four workers since #544 (October 14, 2026); the
  personal harness stays serial. A test whose outcome differs between a
  serial run and a parallel one, now or later, is a STOP: diff the two by
  junit id, outcome and message. Under `-n` the summary line prints no
  deselected count, so take the selected count from `--collect-only`.
  No count is written here on purpose: like a tip SHA, a baseline
  figure is false the moment the next PR adds a test. Re-measure and
  quote the harness with it.
- RECORD THE COLLECTION TOTAL ALONGSIDE THE SPLIT, and confirm a
  recorded baseline belongs to the tree it names — re-measure after the
  final commit, not before it. `failed + passed + skipped` must equal
  `python -m pytest --collect-only -q | tail -1`'s selected count; if
  it does not, the figure is incomplete and any delta computed from it
  inherits the gap. The second clause is the one that bites: a suite
  run taken mid-session measures an INTERMEDIATE tree, and a review
  round that adds tests afterwards leaves the recorded number
  attributed to a commit it never described. That happened at #246 —
  1808 accounted for against 1810 collected, because two tests were
  added after the measurement (#247).
- RECORD, NO LONGER A PROCEDURE — the harness USED to carry a
  date-dependent data condition, and baselines recorded before #241 was
  fixed may read 15 failures where later ones read 13. Both were
  correct. #241's two banner-control tests fired only when tracker.db's
  committed price frontier equalled today: the legacy banner was a pure
  clock read, and `as_of_live_line`'s state 1 deliberately renders that
  same sentence when the book is fully current, so the two converged and
  the test's `assert changed` had nothing to detect. It asserted
  something FALSE — the contract is that they are identical there.
  The test now derives state 1 per page and asserts the contrast, so
  #241's two tests no longer depend on the date and **the frontier
  check is not required** for them. Kept as a record rather than
  deleted: without it the 15-then-13 sequence in earlier notes reads as
  a regression that healed itself. Do not reinstate the check as a
  standing step — an instruction guarding a fixed condition is the
  class of stale claim this file has had to correct three times.
- THE COUNT DEPENDS ON THE DATE AGAIN, through a different mechanism
  (#302, 2026-09-23). This file said "the count no longer depends on
  the date"; that was true of #241 and false in general. 19
  personal-mode render tests copy tracker.db, block the network, and
  need a price within `get_sleeve_weights_on_date`'s 7-day look-back.
  They pass while tracker.db's newest price is within 7 days of today
  and fail after. Since #269 the suite's price writes go to a
  per-session copy, so running the suite no longer advances the cache.
  Only rendering a page that fetches prices with the network up does.
  #302's PRODUCT half (#338) fixed the mechanism: the look-back runs from
  the newest STORED price, not the calendar. Its TEST half moved those
  render tests, and #187's modules, onto the FROZEN TEST BOOK
  (tests/fixtures/frozen_book.db, built by tools/build_frozen_book.py from
  the public demo.db only, never tracker.db). They render a copy, offline,
  with date.today() pinned to the book's next day (FROZEN_TODAY in
  tests/conftest.py), so they no longer read the real book or the
  calendar, and they run in CI. To change the book, re-run the builder
  deliberately and review it like any data PR.
- "Guards" means the read-only attribute set on data/demo.db,
  data/tracker.db and every `git ls-files data` entry, to prove a
  diagnostic did not mutate tracked data. RUN THE SUITE GUARDS-UP.
  An earlier version of this bullet said guards-up and the full suite
  were MUTUALLY EXCLUSIVE. That was true until 2026-08-19 and is not
  now: #269 sends the DDL write that aborted collection to a per-session
  copy, and #270 stopped three attribution fixtures inheriting the
  read-only bit via `shutil.copy`. Measured on the same tree, both
  states give 13 failures with IDENTICAL NAMES — diffed, not counted.
  Guards stay up because they are the only OUT-OF-PROCESS protection:
  every other guard here patches a call surface someone enumerated, and
  enumeration has already failed once (#271).
  AT SESSION CLOSE, CLEAR THE READ-ONLY BIT ON data/tracker.db (every
  entry `git ls-files data` lists stays read-only). A read-only
  tracker.db crashes the owner's local app at startup: app.py's
  bootstrap runs `tools/migrate_accounts_phase25_2.py`, whose
  `ALTER TABLE ... ADD COLUMN account_number` fails on it (#306's
  add/drop cycle). This happened on 2026-09-23, when a session ended
  with guards at 15 of 15. Guarding tracker.db DURING a session is still
  right. Leaving it guarded AFTER is not, because the #269 redirect
  already keeps the suite's writes off it. Last step of every session:
  `Set-ItemProperty data/tracker.db -Name IsReadOnly -Value $false`,
  then confirm it reads False and that every tracked entry still reads
  True: `git ls-files data | Get-Item | Where-Object { -not $_.IsReadOnly }`
  prints nothing. No count is written here on purpose: it read "14" until
  #389 retired a tracked file and left 13 (#390).
- ONE red test is DELIBERATE and load-bearing: #177
  (`test_exactly_the_saa_tickers_are_flagged`, the only live signal
  that the personal book has diverged from its documented taxonomy).
  Do not "fix" it. #187's mode-sensitive render tests were CLOSED by
  rendering them against the frozen test book (#302), so they are no
  longer expected red. Any failure beyond #177 is real.

## Quarterly close-out
After the quarter's last close, in this order, in the mode whose book you are
closing (personal from `.env`; demo with `TRACKER_MODE=demo`). Every step names
the code that supports it.
- First, the NYSE holiday table in `src/demo_refresh.py` must reach the end of next
  year: `python -c "from src.demo_refresh import holiday_table_refusal as r;
  print(r())"` prints `None`. The demo's close-out tools (advance, check, lock,
  complete) refuse to run until it does (#466). Extend it from
  nyse.com/markets/hours-calendars, and enter an unscheduled closure by hand from
  NYSE's notice (`NYSE_UNSCHEDULED_CLOSURES`). Nothing falls back when an expected
  session never trades: a lock waits on that close until the closure is entered.
- Enter the quarter's durations in `data/etf_metadata.json`: every entry is a
  fund's duration (AGG's stands for the Bloomberg US Agg), with its
  `duration_measure`, `duration_source` and `as_of`; give each a figure dated
  inside the quarter, with `as_of` set to that date. A quarter lock takes the
  file only when every `as_of` falls inside the quarter (#389), so until then
  the report's duration line renders as pending. Commit the file; nothing
  refreshes it. A figure entered after the quarter's lock was committed (demo)
  goes in with the lock completed: the pending-inputs step below.
- Confirm prices cover the quarter's last close: `python -c "from
  src.holdings import committed_price_frontier as f; print(f())"` must print
  the quarter's last trading day or later. Until then a lock is refused
  (`LockCoverageError`), never taken short, and the report steps back to the
  previous quarter (`asof.most_recent_reportable_quarter`).
- Demo only, to make the step above true of the committed book: advance the
  snapshot through the quarter's last NYSE session, `python
  tools/advance_demo_prices.py 2026-09-30` (the date as YYYY-MM-DD). It fetches
  every ticker the book holds prices for into a scratch copy, checks the delta
  (no existing row changed, no session missing, no dividend dated inside the
  committed history, none missing or unconfirmed) and writes it in one
  transaction, or refuses and leaves the book as it was (#397). Nothing else
  writes prices into `data/demo.db`.
- Answer every open dividend. The provider can leave one out or give a wrong amount
  and say nothing: for December 2026 it did both, for ten funds. So each fund's
  payments are matched with its own a year earlier (`src/dividend_gaps.py`), and from
  Q4 2026 on the advance above and a lock both refuse while one is missing or unlike
  last year's, naming it. `python tools/check_dividends.py 2026Q4` lists them for the
  book of the mode you are in. Answer each from the fund company's own distribution
  table in `data/filed_dividends.json`, with its source: the amount a share, 0 where it
  paid nothing, and the provider's amount as `instead_of` where that was wrong. Then
  run the step again: every fetch, and every personal start, brings the book to the file.
- Demo only, after the snapshot advance: confirm every ticker's committed
  history ends on the same date and holds no gap, `python
  tools/check_price_histories.py`. It lists each end date with its tickers, then
  every date inside a ticker's own span on which it is wrong, and exits 1 unless
  the histories end on one date and hold no gap. SPY is the session reference: an
  exchange-traded ticker must hold a close on every date SPY holds between its
  own first and last close, and BTC-USD on every calendar day of its span. So no
  ticker lags silently (#406 item 8: IWB and IWF ended 2026-06-08 while the
  holdings ran to 2026-07-20), and none lacks a close an end date cannot show
  (#491: the book lacked 33, and Q2 2026's lock froze 32 of them). The end-date
  half is applied in demo mode only, so run it with `TRACKER_MODE=demo`: in
  personal mode the tool checks the personal book for gaps alone, because a
  ticker no page reads (`^GSPC` today) is never refreshed there, and its first
  line says which mode, book and checks it ran.
- Demo only, once that check passes and before the report takes the lock:
  regenerate the DRIP lots from the ledger, `python
  tools/rebuild_demo_drip_lots.py`, and commit `data/demo.db`. It derives every
  lot through the DRIP write path at the raw close on its reinvestment date,
  offline, and refuses if a position would no longer close.
  `tests/test_demo_drip_lots.py` fails until the lots are regenerated (#406
  item 12).
- Refresh CAPE and trailing P/E for the quarter-end observation: `python
  tools/refresh_market_data.py --files cape pe`, then commit the diff. Both come from
  Robert Shiller's file on shillerdata.com, which he updates in a month's first days.
  The refresh writes each CAPE reading with the date of that file, and the lock takes
  the quarter's last month only from a reading made after that month's last NYSE session
  (#478 I06). A refresh run before he has published one finds the older file, which holds
  the month's reading so far, and CAPE stays pending until it is run again.
- Generate the quarter's report (Performance page, "Most recent completed
  quarter"). That takes the lock. Prices, dividends, HYG, CAPE, in-quarter
  durations and the book's SAA policy lock now (the policy is the asset classes,
  their targets, bands and benchmarks, and each ticker's sleeve, as they stand
  that day: `src/policy.py`, #525); the French factors and momentum wait, and
  the factor and benchmark sections render as pending with the date French
  ends. `python -c
  "from src.cache import get_quarter_snapshot as g;
  print(g('2026Q3')[0].inputs_pending)"` lists what waits (quarter id YYYYQn).
- When French publishes the quarter's final month (about a month after it
  ends): `python tools/refresh_market_data.py --files ff_us ff_developed_exus
  ff_umd`, then the pending-inputs step below, and commit the files and the
  book together. Generate the report again; confirm `inputs_pending` prints
  `{}` and the factor and benchmark sections render.
- Pending inputs, whenever one comes to cover a locked quarter (French's
  files, a duration entered late, a CAPE reading made after its month ended).
  Generating the report locks it (`cache.complete_quarter_inputs`) without
  moving anything already locked. In personal mode the step also re-runs
  `python tools/update_locked_figures_golden.py` after the report, which accepts the
  completed lock into the personal golden because its records changed (#418; see
  "Locked figures" below). In demo mode it reaches only a container's runtime
  cache, which a re-seed rebuilds from whatever files are committed then, so
  complete the committed
  lock too: `python tools/complete_demo_lock_inputs.py 2026Q3 ff5_us
  ff5_developed_exus umd` (the quarter id, then each input to complete, by its
  `inputs_pending` name), and commit `data/demo.db` with the files. It runs the
  report path's completion on a scratch copy and writes only when exactly the
  named inputs move from pending to held and every other byte of that lock,
  and every other lock, is unchanged.
  `tests/test_complete_demo_lock_inputs.py` fails while a committed lock waits
  on an input the committed files cover. Then regenerate the figures golden,
  `python tools/update_locked_figures_golden.py`, and commit it with the book:
  the sections that were pending print figures now, and
  `tests/test_locked_figures_golden.py` fails until they are recorded (see
  "Locked figures" below).
- Run the lock tests: `python -m pytest -q tests/test_quarter_lock.py
  tests/test_quarter_lock_inputs.py tests/test_hyg_price_layer.py
  tests/test_one_blended_series.py tests/test_window_base_close.py
  tests/test_style_box_withdrawn.py tests/test_locked_figures_golden.py`.
  Re-baseline a golden only for the reason its
  docstring names, in its own commit: `test_q2_locked_headline_figures_golden`
  (frozen book) moves only with the lock rule, and
  `test_benchmark_gap_renormalization_is_numeric_stack_invariant` only with a
  demo.db price change inside 2025-05-01 to 2026-07-20.
- Run the `live_data` tests: `TRACKER_MODE=demo python -m pytest -m live_data -q`.
- Demo only, to commit the quarter's lock: run `python
  tools/check_price_histories.py` again and go on only if it passes, because no
  lock is taken from a book with a gap (#491). Then `python
  tools/lock_demo_quarters.py`, and commit `data/demo.db`. It locks from the
  committed prices and dividends, offline, never re-locks a quarter already
  locked, and refuses a quarter the committed prices do not cover, which is why
  the advance comes first. It refuses the same way (`LockCoverageError`) when a
  ticker the lock covers has no close on a date between its own first and last
  close, in either mode, and until those closes are filled the report steps back
  to the previous quarter and names them (`cache.quarter_lock_gaps`). Until the
  lock is committed, the demo's new quarter is locked only in each container's
  runtime cache. With the lock, commit its figures: `python
  tools/update_locked_figures_golden.py` adds the new lock to the golden, and
  `tests/test_locked_figures_golden.py` fails until it is there. And pin what the lock
  holds in a test of its own, as `tests/test_q3_2026_lock.py` does. A close-out moves no
  test of what was done to the book before it: those read the book as it stood at Q3
  2026 (`DEMO_AT_Q3_2026`, `tests/conftest.py`).
- Every earlier lock's FIGURES are held to a committed golden since #525 (see
  "Locked figures" below), and that golden is the check on earlier locks (decided by
  the owner on October 17, 2026, #397). No harness diffs every earlier locked report's
  full TEXT byte for byte: it would flag the wording changes the rules allow, since a
  locked report's wording is free to change and only its figures are held.

## Locked figures
- `tests/fixtures/locked_figures_golden.json` holds every figure each committed
  quarter lock's report prints, in `data/demo.db` and the frozen book: the six
  sections built inside the lock and the Performance page's locked tiles (#525).
  `tests/test_locked_figures_golden.py` renders every lock and fails on any
  difference. Macro Context and Asset Evaluation are computed at each render and
  are not in it; neither are the cover, the methodology page or any wording. How
  a figure is told from wording is in `tests/locked_figures.py`'s docstring. A
  figure printed in words is held whole beside the numbers (#541): an ordinal (the
  CAPE's "99th percentile"), a date whose month is a word ("June 30, 2026"), a
  number spelled out. So is a quarter's label, "Q2 2026" (#553).
- A LABEL IS HELD BY THE CLASS IT STATES, NOT ITS WORDS. Words a locked section's
  code picks by testing a computed figure (a significance level, "in line with
  benchmark", "outperforming", what a factor sentence reads from its loading) go
  through `prose_helpers.label(family, cls, words)`, and the families and their
  classes are `prose_helpers.LABEL_CLASSES`. The golden holds each label's class: a
  moved cut-off that moves a class fails it, and rewording a label moves nothing. A
  new word the code picks from a figure goes through `label()`, with its family
  declared, or the golden cannot see it. A classification in a table cell (a
  significance star, a drift status) is compared whole, words and all, like any
  cell.
- A PR THAT MOVES A LOCKED FIGURE UPDATES THE GOLDEN IN THE SAME PR, and does one
  of two things:
    - carries a restatement: a record in each lock whose figures move and a
      sentence on that lock's cover that reads the record, as the lot rebuild
      (#450), the style box (#477), the filled closes (#491) and the gap rewrite
      (#531) each did; or
    - records a new rule in the locks taken after it and leaves the earlier
      locks on the old one, as `benchmark_rule` does (#383), so no committed
      figure moves and the golden changes only by the new locks' entries.
  A lock holds the book's SAA policy (#525), so a changed target, band,
  benchmark or sleeve moves no locked quarter. It holds no method: a changed
  constant, cut-off or formula reaches every locked quarter the moment it merges.
  The golden is what makes that visible.
- Regenerate it with `python tools/update_locked_figures_golden.py`, the
  golden's only writer. It refuses, and writes nothing, when a lock's figures
  moved while that lock's own records did not, and names each figure. It accepts
  a lock taken since, a pending input completed, and a lock whose records
  changed. Do not edit the JSON by hand to get past a refusal: the refusal is the
  finding.
- A change that moves only wording does not touch the golden. One exception to
  know: a number a sentence types in its own source ("95% CI", or spelled out,
  "the one equity region") is read as a figure, because the render cannot tell it
  from a computed one. Rewording such a
  sentence moves the golden with no figure moving: regenerate with `--wording
  "<what was reworded>"` and say so in the PR. The writer lets it through only
  when no table cell, no tile and no label's class moved.
- THE PERSONAL BOOK HAS A GOLDEN OF ITS OWN (#418, decided by the owner on October 17,
  2026): `data/private/locked_figures_golden.json`, every figure data/tracker.db's locks
  print, read as the committed books' are. It is NEVER COMMITTED: data/private/ is
  gitignored as a whole, `tests/test_locked_figures_golden.py` asserts `git check-ignore`
  covers the file, and no personal figure goes in a PR, an issue, a test or a fixture.
  When tracker.db exists the writer renders a scratch copy of it, offline, and writes
  that file under the same rule, refusals included, and
  `test_every_figure_the_personal_books_locks_print_is_its_goldens` renders it again and
  compares. Where tracker.db is absent, as in CI, the writer leaves the file alone and the
  test skips; with tracker.db present and no file, the test fails. Completing a personal
  lock's pending inputs (generating the quarter's report once French or a late input
  covers it: "Pending inputs" under "Quarterly close-out") prints figures where sections
  were pending, so the test fails until the writer is re-run, and the writer accepts them
  because the lock's records changed. Generate the report first: a writer run before it
  should refuse, because its scratch render completes inputs tracker.db's own lock still
  waits on (derived from the render path, not yet seen).

## History baseline (post-2026-06-08 reorg)
- History was reorganized twice on 2026-06-08, both as
  tree-preserving commit-tree rebuilds (final tree byte-identical):
  first the pre-v1.0 history into 15 prose milestone commits, then
  the post-v1.0 phase work folded into prose product commits
  (34 → 22 commits; tree f16d472… preserved).
- 2026-07-16: the security-audit work landed at d3f5c7e (PRs #118–#122 —
  fail-closed mode resolution, ticker validation, income moved to the runtime
  profile, ignore/pin hygiene). Stated as a landmark, NOT as "the current tip":
  a tip SHA written here is false the moment the next merge lands, including the
  merge that writes it. For the tip, run `git rev-parse main`.
- 2026-07-08: a `git filter-repo` rewrite purged raw Fidelity account
  numbers from history (account-number PII removal). The LEAK COMMIT is
  431fc8f94ae51c62a752537246f24064ad42103c. It and everything after it were
  rewritten; the pre-rewrite SHAs (including the old tips 3d221fd, 554ae5f,
  1f652f5) are unreachable — do NOT reference any pre-rewrite SHA. b7fa2c3
  (v1.0) is UNCHANGED because it predates the leak; it is the reliable
  pre-leak landmark, verified an ancestor of main.
- An earlier version of this note named `fe71234` as the rewrite boundary.
  That SHA is WRONG — `git rev-list --all` finds zero commits with that
  prefix (checked 2026-07-16). Use 431fc8f… for the leak and b7fa2c3 for the
  last known-good pre-leak point. Do not resurrect fe71234.
- The purge is CONFIRMED and the ticket is CLOSED (2026-07-16). GitHub Support
  completed it; the owner verified `git fetch origin 431fc8f…` returns "not our
  ref". Independently checked 2026-07-16 that 431fc8f… is absent from this
  clone's object store (`git cat-file -e` → absent) and that no unreachable
  object here carries account data (the only `[0-9]{9,}` hits are Fama-French
  decimal tails in data/cache/*.csv stashes). Do not re-open this.
- Local mirrors: BOTH ARE GONE, verified 2026-07-16.
  ../investment-tracker-BACKUP-20260708.git and
  ../investment-tracker-backup-pre-phase26.git are both absent, and a sweep of
  C:\Users\jenni found no other bare/mirror repo. The pre-phase26 mirror
  (created 2026-05-14) DID exist and was deleted 2026-07-16 on the finding that
  it held the leak commit. Do NOT describe it as clean or as still on disk —
  both were claimed here before and both were wrong.
- Caveat on that finding, recorded so it is neither over- nor under-trusted:
  whether the mirror truly held 431fc8f… is now UNVERIFIABLE. The check used was
  a bare `git rev-parse <40-hex>`, which echoes ANY well-formed SHA back without
  testing existence — it returns a freshly-invented SHA identically (demonstrated
  2026-07-16) — and the mirror no longer exists to re-check. Deletion was correct
  regardless: a mirror spanning the leak window, unprovable either way, is not
  worth keeping. Treat it as if it held the commit.
- To test whether an object EXISTS use `git cat-file -e <sha>` or
  `git rev-parse --verify <sha>^{commit}`. NEVER bare `git rev-parse <sha>` —
  it validates the string's shape, not the object's presence, and reading it as
  proof is what produced the two wrong claims above. Creation dates prove
  nothing either: a mirror can hold commits authored long after it was made,
  because fetches keep updating it.
- v1.0 tag points to b7fa2c3 (the v1.0-launch milestone commit;
  original annotation preserved) — unchanged through both reorgs.
- All pre-reorg commit SHAs in earlier notes/CHANGELOG history are
  now unreachable on origin — do NOT reference them. The 22-commit
  log is the canonical history.
- origin has only: main + the v1.0 tag (nothing else).

## Known Issues
- holdings.py is account-scoped since PR #139 (0b2a26d, 2026-07-23): base
  reads take a required keyword-only account_id (raise on None), and
  get_portfolio_account() resolves exactly one active taxable+self
  trade-bearing account or raises. Two-account CI fixtures exist
  (tests/test_account_scoping.py; and in tests/test_attribution.py, the
  test named `test_brinson_fachler_period_excludes_non_portfolio_account`,
  which builds its second account in a `demo_two_account.db` fixture). An
  earlier version of this bullet called holdings.py account-blind and
  demanded read-time scoping before multi-account work — both fixed by
  #139 (note: #152 scoped the PDF on top of it; #139 itself has no
  CHANGELOG entry, which is why the paper trail misleads). Surviving
  multi-account risks are UI defaults: pages/11 Execute-and-Log defaults
  to the most-trades account, pages/10's manual form to the
  first-alphabetical account, and page 10's trade table shows all
  accounts with no Account column.
- Fidelity rotates workplace-plan account identifiers. The Jul-2026 export
  changed the plan UUID vs May-2026. private/account_map.json must be
  updated when this happens; parse_fidelity_csv raises on an unmapped
  account, which is the intended behavior. The map is gitignored — carry
  new entries manually between machines.
- RESOLVED 2026-08-19, kept as a record because the reasoning recurs.
  A read-only guard and the personal-mode suite USED TO be mutually
  exclusive. `_auto_migrate` performs a DDL write on any DB carrying the
  vestigial `accounts.account_number` column — `_drop_account_number`
  runs `DROP INDEX IF EXISTS` + `ALTER TABLE ... DROP COLUMN` when it
  finds it — and with guards up that write failed, so
  tests/test_attribution.py errored during COLLECTION and no guards-up
  full-suite number existed to quote. #232.
  It is DISSOLVED, not worked around: the write still happens, but
  `tests/conftest.py` redirects it to a per-session copy (#269), so the
  guard and the migration no longer contend. Measured single-variable,
  guards up both sides: redirect off aborts collection in 2.24s, redirect
  on completes. #232 and #227 are CLOSED.
  Nothing was ever broken here: the column was all-NULL where it was
  found, no account numbers, and the migration itself works.
  CORRECTED 2026-09-23 (#306): this record said that once a DB has been
  opened writably the column is gone and the write stops, so the
  condition "only appears on a DB restored from an older copy, a second
  machine, or a clone seeded pre-migration". FALSE. Every personal-mode
  start re-creates it: bootstrap runs `tools/migrate_accounts_phase25_2.py`,
  which ADDS `accounts.account_number` and its unique index, and the next
  writable connection's `_auto_migrate` m4 (`_drop_account_number`) DROPS
  them again. The schema and the migrations disagree about one column,
  and it is the column m4 exists to remove. It is ALL-NULL when re-added
  (count 0 after a full bootstrap on a copy, 2026-09-23): nothing is
  written into it and nothing leaks. This is churn, not exposure. But it is a DDL write on every start, and the
  #232 collection abort would reproduce (derived from its mechanism, not
  re-run) on any guarded run that meets a freshly bootstrapped book with
  the redirect off.
  The lasting lesson is the one this bullet was written for: it corrected
  a claim made after PR #175 that the last write-on-touch channel had been
  closed. #175 closed the others and the claim was generalised past its
  evidence. The 2026-08-19 census found that generalisation was wrong by
  more than it looked — 1,118 mutating statements in a full run, of which
  404 were not price-cache writes at all.
- A running Streamlit server survives merges and hot-reloads partially,
  rendering a mix of old and new module state. Restart it after any PR
  before trusting a personal-mode render. A visual "bug" in a long-running
  session is a stale-cache artifact until proven otherwise.
- The SAME staleness applies to the deployed Streamlit Cloud demo, and there
  it presents as a page-level ImportError. Streamlit re-executes a page
  script from disk on every rerun but does NOT re-import modules already in
  sys.modules, so a process warm from before a merge runs the NEW page file
  against the OLD module object. Fired 2026-07-27 on the Performance page:
  `ImportError: cannot import name 'quarter_staleness_note' from 'src.asof'`
  at pages/2_Performance.py:12 AS THE TRACEBACK READ THAT DAY — quoted
  evidence, not a live pointer; do not follow it or "correct" it, since
  the line has since moved and the record is the point. PR #159 (f07cfce)
  added that function
  to src/asof.py and to the page's import list in ONE commit — so only a
  split-brain process can see the name missing. Reboot the app from the
  Cloud dashboard; there is nothing to fix in the code. Before bisecting a
  reported page-import bug, first confirm the names actually fail to resolve
  at HEAD — `tests/test_page_imports_resolve.py` answers that in 0.24s.
- The BOOK is not stale that way since #480. A running demo looks at
  `data/demo.db` on every page load (`db.use_runtime_cache`: one stat, a hash
  only when its size or modification time moved) and re-seeds its runtime cache
  when the hash is not the one it was seeded from, which drops every runtime
  quarter lock and fetched row. It waits while another page is still rendering.
  So a `demo.db` commit needs no reboot; a code change still does, as above.
- pages/14_Asset_Location.py and 13_Household_View.py raise
  `look_through_position: no composition or sleeve_category for symbol 'VEA'`
  when executed in demo mode. This is NOT a demo-data gap and must NOT be
  "fixed" by populating demo.db. Verified 2026-07-27 and re-verified
  2026-08-17: fund_compositions is empty (0 rows for any fund) and EVERY
  securities row has sleeve_category NULL (27 of 27 tickers) — VEA is
  merely the first symbol the iteration reaches, not a missing row.
  An earlier version of this bullet said "demo.db has no household tables
  at all". That is not the gap: the table LISTS are identical apart from
  quarter_snapshots (which only demo.db has), and demo.db's accounts table
  carries all five household columns — included_in_household, pseudonym,
  managed_by, display_name, tax_treatment. The difference is ROWS, not
  schema: 1 account in demo.db against 7 in tracker.db. Said the old way it
  sends a reader looking for missing tables. The raise
  is the fail-loud guard from b915f09 working correctly on a publicly
  unreachable path: app.py gates 13/14/15 behind `if not IS_DEMO`, so the
  error only appears when a page module is executed directly, bypassing the
  router's mode gate. Seeding that reference data into demo.db would violate
  both "personal-mode data must NEVER deploy publicly" and "demo.db schema
  changes stay additive and inert". If 13/14/15 ever need executing CI
  coverage, build a personal-mode fixture DB. This is also why the page
  import guard is static/AST-based rather than execute-every-page.
- SPLITS (decided by the owner on October 18, 2026). The provider's close is
  split-adjusted, so the first fetch after an ex-date answers on the new scale while
  the book's rows before it are on the old one. `fetch_prices` stores each split event
  an answer carries (`splits`, a runtime table on the demo's overlay). Before storing
  the answer, when the stored close for the last session before the ex-date is about
  ratio x the provider's close for that day, it divides every stored close and dividend
  before the ex-date by the ratio, once, in the store's transaction, and records it as
  applied (`src.prices._apply_split`). A history already on the new scale is left
  alone. Locks hold their own snapshots, so nothing locked moves.
  `tools/advance_demo_prices.py` accepts a changed row only when a split recorded as
  applied explains it.
  A position whose ticker split after the position's first trade is unresolved
  (`split_unadjusted`) and is not valued. Its share counts are on the old scale, and
  handling them is a later decision. A split before every trade in the position
  changes nothing.
  RECOVERY FOR A SPLIT THAT WAS EVER MISSED (a history holding two scales, which reads
  as a one-day move of about 1 - 1/ratio at the ex-date): re-fetch that ticker's full
  range through the price layer, as #304's migration re-fetched every ticker's.
  `fetch_prices(ticker, <its first stored date>)` in the mode whose book it is. The
  answer carries the split, so the old-scale history is rescaled first, and then every
  stored row is replaced by the provider's. #304's own tool is not the way: it refuses
  on the old-scale dividends. For data/demo.db the re-fetch is a committed change in
  the #283 data-path shape, asserted per table.
