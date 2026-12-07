"""Scoring rules as constants. RULES.md explains them in plain English.

These were fixed on 2026-12-02, before round 1. If you change a number here, the
rules hash changes, and every round report prints the hash it was scored under,
so a mid-tournament edit is visible. Change rules only between rounds and log why.
"""
import hashlib
import os

MIN_TRADES_CHAMPION = 300      # settled WON/LOST trades the champion needs before a round can end
MIN_TRADES_CHALLENGER = 150    # same, for each challenger
MAX_ROUND_DAYS = 14            # after this a round may be closed anyway; short versions cannot take the crown
CROWN_MARGIN = 0.10            # challenger must beat champion by at least this much return per $1 risked
CROWN_CONFIDENCE = 0.99        # share of paired bootstrap resamples where challenger > champion (0.05 / 5 challengers)
BOOTSTRAP_RESAMPLES = 10000
BOOTSTRAP_SEED = 20261202
N_CHALLENGERS = 5

# Fees used in scoring. Same formulas the scanner already uses in settle_open_trades().
KALSHI_TAKER_FEE_RATE = 0.07   # fee per contract = 0.07 * price * (1 - price)
POLY_TAKER_FEE_RATE = 0.015    # scanner's formula: 0.015 * min(price, 1 - price). Only used for round zero.

SETTLE_DELAY_SEC = 45          # scanner: settle_after = window end + 45s
VOID_AFTER_SEC = 1200          # scanner: no result 20 min after that -> VOID, stake returned
START_BANKROLL = 1000.0        # scanner: INITIAL_BANKROLL per exchange


def rules_hash() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256()
    for name in ("rules.py", "scoring.py", "strategy.py", "book.py"):
        with open(os.path.join(here, name), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:12]
