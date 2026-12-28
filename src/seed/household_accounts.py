"""Seed household account metadata for personal mode.

Defines the household accounts by pseudonym, with their tax treatment,
management type, and display metadata. Keyed on pseudonym — raw Fidelity
account numbers are NEVER stored here. Ingestion resolves a real account
number to its pseudonym via private/account_map.json (gitignored); only the
pseudonym reaches the schema, fixtures, and logs.

Only runs against tracker.db — never demo.db.
"""
import logging
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

_TAX_TO_TYPE: dict[str, str] = {
    "taxable":         "taxable",
    "traditional_ira": "retirement",
    "roth_ira":        "retirement",
    "hsa":             "hsa",
    "workplace_plan":  "retirement",
    "other":           "other",
}

# (tax_treatment, managed_by, pseudonym, display_name, included_in_household,
#  label_is_placeholder)
# included_in_household=0 means the account holds money that is not a household
# asset — excluded from every total, allocation, and liquidity calc at this one
# source, never re-filtered per page.
# The self-directed taxable book is NOT seeded here. It is acct_01 — the base
# account db.py creates (id 1), which carries the trade ledger and is what
# get_portfolio_account() resolves. Seeding a second self-directed taxable account
# ("acct_taxable_01") duplicated that identity: the SAME real account under two ids
# (trades booked to acct_01, positions/CSV mapped to acct_taxable_01), which only
# ever reconciled by coincidence. acct_01 now carries the household identity too —
# the positions CSV maps to it via account_map.json, and its household-facing
# display_name ("Individual Taxable (Self-Directed)") is set in
# bootstrap_personal_db (personal-only, so demo's acct_01 keeps "Personal
# Fidelity"). See tools/migrate_accounts_phase45_merge.py.
_ACCOUNTS: list[tuple[str, str, str, str, int, bool]] = [
    ("taxable",         "external", "acct_taxable_02",  "Individual Taxable (TOD)", 1, False),
    ("traditional_ira", "external", "acct_trad_ira_01", "Traditional IRA", 1, False),
    ("roth_ira",        "external", "acct_roth_01",     "Roth IRA", 1, False),
    # 0% vested — forfeitable money in a former employer's plan (it holds a small
    # target-date position), not the user's asset. Excluded from household
    # totals/allocation/liquidity. account_map.json binds that raw account to
    # acct_wkpl_01.
    ("workplace_plan",  "external", "acct_wkpl_01",     "Former employer's plan (unvested)", 0, True),
    # Fully-vested former employer's 401(k) — the user's own asset, and their single
    # largest position: the American Funds 2060 (RFUTX) target-date fund. Included in
    # the household; the rollover source (see ROLLOVER_SOURCE_PSEUDONYM).
    # account_map.json binds RFUTX's raw account here.
    ("workplace_plan",  "external", "acct_wkpl_02",     "Former employer's 401(k)", 1, True),
    ("hsa",             "external", "acct_hsa_01",      "HSA", 1, False),
    # The current employer's 401(k) (December 2026): in the household, its funds chosen
    # from the plan's menu (DIRECTABLE_PSEUDONYMS). The label is the seed's own and names
    # no employer, so it is not a placeholder and needs no private label.
    # account_map.json binds its raw account here.
    ("workplace_plan",  "external", "acct_wkpl_03",     "Current employer's 401(k)", 1, False),
]
# A PLACEHOLDER LABEL NEVER OVERWRITES (#743, decided by the owner on November 21, 2026).
# The two labels marked True are neutral on purpose (#725): committed text names no
# employer or workplace-plan provider. A placeholder is written only when its row is
# first created. A book that already holds a label for that account keeps it, so the
# personal book's real labels stand on every start, whatever private/personal_profile.json
# holds. Its `withheld_names` feeds only the census (tests/test_no_employer_names.py).
# An unmarked label is the seed's own and still reaches an existing row.


def seed_household_accounts(db_path: str | Path) -> None:
    """UPSERT the household accounts in _ACCOUNTS into the accounts table, keyed on
    pseudonym.

    A label marked as a placeholder in _ACCOUNTS is written only when the row is
    created, never over an existing row's display_name (#743).

    One more household account, the self-directed taxable book, is acct_01, the
    db.py base account, NOT seeded here (see the _ACCOUNTS note above)."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        for tax_treat, managed_by, pseudonym, display_name, included, placeholder in _ACCOUNTS:
            acct_type = _TAX_TO_TYPE.get(tax_treat, "other")
            try:
                conn.execute(
                    """
                    INSERT INTO accounts
                        (name, type, custodian, is_active,
                         tax_treatment, pseudonym, display_name, managed_by,
                         included_in_household)
                    VALUES (?, ?, 'Fidelity', 1, ?, ?, ?, ?, ?)
                    ON CONFLICT(pseudonym) DO UPDATE SET
                        -- name is a NOT NULL UNIQUE internal identifier, set once at
                        -- INSERT; it is NEVER rendered (the UI reads display_name). It
                        -- is deliberately NOT updated here: overwriting it from
                        -- display_name would make a label SWAP between two existing
                        -- rows transiently violate UNIQUE(name) (row A wants the name
                        -- row B still holds), silently skipping one row. display_name
                        -- is the mutable label and carries the swap; name stays put.
                        type          = excluded.type,
                        custodian     = excluded.custodian,
                        is_active     = excluded.is_active,
                        tax_treatment = excluded.tax_treatment,
                        -- a placeholder never overwrites an existing label (#743)
                        display_name  = CASE WHEN ? THEN accounts.display_name
                                             ELSE excluded.display_name END,
                        managed_by    = excluded.managed_by,
                        included_in_household = excluded.included_in_household
                    """,
                    (display_name, acct_type, tax_treat, pseudonym, display_name, managed_by,
                     included, placeholder),
                )
            except Exception:
                logger.warning("Failed to upsert account %r — skipping", pseudonym, exc_info=True)
        conn.commit()
        logger.info("Seeded %d household accounts in %s", len(_ACCOUNTS), db_path)
    finally:
        conn.close()
