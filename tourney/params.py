"""Version parameters. A version is the champion's parameter set with exactly one change."""
import hashlib
import json
from typing import Any, Dict, List, Tuple

# First champion: CROSS_EXCHANGE_LAG, Kalshi side only, numbers copied from
# 15m_engine/paper_15m_scanner.py as it was on 2026-11-24 (file date in the zip).
# The comment after each line says where the number sits in the scanner.
CHAMPION_V1: Dict[str, Any] = {
    "gap_min": 0.06,              # "p_mkt['yes_mid'] - k_mkt['yes_ask'] >= 0.06"
    "max_ask": 0.80,              # "k_mkt['yes_ask'] <= 0.80"
    "elapsed_min_sec": 60,        # "60 <= elapsed <= 720"
    "elapsed_max_sec": 720,
    "max_spread_each": 0.05,      # "k_mkt['spread'] <= 0.05 and p_mkt['spread'] <= 0.05"
    "entry_max_spread": 0.06,     # open_paper_trade(): "spread > 0.06 or ask < 0.07 or ask > 0.93" rejects
    "entry_min_ask": 0.07,
    "entry_max_ask": 0.93,
    "assets": ["ETH", "BTC", "SOL", "XRP", "DOGE", "GOLD", "SILVER", "WTI", "NATGAS"],  # every asset with a Polymarket symbol
    "kalshi_no_blocked_by_poly_yes": True,  # the if/elif order: the Polymarket-YES branch is tested before Kalshi-NO
    "risk_pct": 0.02,             # CORE_RISK_PCT
    "risk_min_usd": 10.0,         # compute_risk_usd(): min(150, max(10, eq * 0.02))
    "risk_max_usd": 150.0,
    "breaker_consec_losses": 4,   # 4 straight core losses -> cooldown
    "breaker_cooldown_sec": 3600,
    "breaker_daily_stop_pct": 0.12,  # daily loss of 12% of equity -> no new trades that UTC day
}

PARAM_TYPES = {k: type(v) for k, v in CHAMPION_V1.items()}

# Assets the scanner can actually compare across both exchanges (has "kalshi" and "poly" symbols).
ALLOWED_ASSETS = ["ETH", "BTC", "SOL", "XRP", "DOGE", "GOLD", "SILVER", "WTI", "NATGAS"]

PLACEHOLDERS = (None, "", "FILL_ME")


def params_hash(params: Dict[str, Any]) -> str:
    canon = dict(params)
    canon["assets"] = sorted(canon["assets"])
    return hashlib.sha256(json.dumps(canon, sort_keys=True).encode()).hexdigest()[:12]


def check_params(params: Dict[str, Any]) -> List[str]:
    errs = []
    for k in CHAMPION_V1:
        if k not in params:
            errs.append(f"missing parameter {k}")
    for k, v in params.items():
        if k not in PARAM_TYPES:
            errs.append(f"unknown parameter {k} (the scanner has no such setting)")
            continue
        want = PARAM_TYPES[k]
        if want is float and isinstance(v, int) and not isinstance(v, bool):
            continue
        if want is int and (isinstance(v, bool) or not isinstance(v, int)):
            errs.append(f"{k} must be a whole number")
        elif want is bool and not isinstance(v, bool):
            errs.append(f"{k} must be true or false")
        elif want is float and not isinstance(v, float):
            errs.append(f"{k} must be a number")
        elif want is list:
            if not isinstance(v, list) or not v:
                errs.append("assets must be a non-empty list")
            else:
                bad = [a for a in v if a not in ALLOWED_ASSETS]
                if bad:
                    errs.append(f"assets not tradable on both exchanges in the scanner: {bad}")
                if len(set(v)) != len(v):
                    errs.append("assets has duplicates")
    return errs


def apply_change(champion: Dict[str, Any], change: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Build a challenger from the champion plus ONE change {"param": name, "to": value}.

    The lineup file can only express one change per challenger, so a challenger
    with two changes cannot be written down at all. This function also rejects
    blanks, unknown parameters and "changes" that change nothing.
    """
    errs: List[str] = []
    if not isinstance(change, dict) or set(change.keys()) - {"param", "to", "from"}:
        return {}, ["change must be {\"param\": ..., \"to\": ...} and nothing else"]
    name, to = change.get("param"), change.get("to")
    if name in PLACEHOLDERS or to in PLACEHOLDERS:
        return {}, ["change is not filled in"]
    if name not in champion:
        return {}, [f"unknown parameter {name}"]
    new = dict(champion)
    new[name] = to
    errs += check_params(new)
    same = sorted(to) == sorted(champion[name]) if name == "assets" and isinstance(to, list) else to == champion[name]
    if same:
        errs.append(f"{name} is already {champion[name]} on the champion, this changes nothing")
    return new, errs


def diff_keys(a: Dict[str, Any], b: Dict[str, Any]) -> List[str]:
    out = []
    for k in sorted(set(a) | set(b)):
        va, vb = a.get(k), b.get(k)
        if k == "assets" and isinstance(va, list) and isinstance(vb, list):
            if sorted(va) != sorted(vb):
                out.append(k)
        elif va != vb:
            out.append(k)
    return out
