"""CROSS_EXCHANGE_LAG entry logic, Kalshi side, as a pure function.

It mirrors block "4. CROSS_EXCHANGE_LAG" of paper_15m_scanner.py. The scanner
tests four branches in a fixed if/elif order:
  1. buy Kalshi YES      2. buy Polymarket YES
  3. buy Kalshi NO       4. buy Polymarket NO
The first true branch wins and the rest are skipped for that scan, even when
the winning branch cannot open a trade any more. The tournament trades Kalshi
only, so branch 2 never opens anything here, but with
kalshi_no_blocked_by_poly_yes = true it still blocks branch 3, exactly like
the scanner does.

The block uses the scanner's own fixed numbers (6c gap, 80c cap), not the
version's gap_min and max_ask. Otherwise a challenger that changes gap_min or
max_ask would also quietly change how often Kalshi NO is blocked, which would
be two changes in one.
"""
from typing import Any, Dict, Optional

SCANNER_POLY_GAP = 0.06   # literal in the scanner's Polymarket-YES branch
SCANNER_POLY_CAP = 0.80   # literal in the scanner's Polymarket-YES branch


def decide(params: Dict[str, Any], asset: str, k: Optional[Dict[str, Any]],
           p: Optional[Dict[str, Any]], elapsed_sec: float) -> Optional[Dict[str, Any]]:
    if not k or not p:
        return None
    if asset not in params["assets"]:
        return None
    if not (params["elapsed_min_sec"] <= elapsed_sec <= params["elapsed_max_sec"]):
        return None
    if not (k["spread"] <= params["max_spread_each"] and p["spread"] <= params["max_spread_each"]):
        return None
    gap, cap = params["gap_min"], params["max_ask"]

    if p["yes_mid"] - k["yes_ask"] >= gap and k["yes_ask"] <= cap:
        return {"side": "YES", "bid": k["yes_bid"], "ask": k["yes_ask"], "fair_prob": p["yes_mid"]}
    if params["kalshi_no_blocked_by_poly_yes"]:
        if k["yes_mid"] - p["yes_ask"] >= SCANNER_POLY_GAP and p["yes_ask"] <= SCANNER_POLY_CAP:
            return None  # scanner would be in its Polymarket-YES branch here
    if (1.0 - p["yes_mid"]) - k["no_ask"] >= gap and k["no_ask"] <= cap:
        return {"side": "NO", "bid": k["no_bid"], "ask": k["no_ask"], "fair_prob": 1.0 - p["yes_mid"]}
    return None
