"""One paper book per version. Mirrors PaperEngine.open_paper_trade / settle_open_trades.

Differences from the scanner, on purpose:
  * Cash moves by TAKER profit and loss (fees included). The scanner credits its
    cash with the maker number, which assumes every bid+1c order fills for free.
  * The loss streak and daily stop only see this version's own trades. In the
    scanner they are shared across three strategies and both exchanges.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import rules


def utc_str(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def taker_pnl(exchange: str, ask: float, risk_usd: float, won: bool) -> float:
    """Profit or loss for buying at the ask and holding to settlement, fee included."""
    contracts = risk_usd / ask
    if exchange == "kalshi":
        fee_per_c = rules.KALSHI_TAKER_FEE_RATE * ask * (1.0 - ask)
    else:
        fee_per_c = rules.POLY_TAKER_FEE_RATE * min(ask, 1.0 - ask)
    fee = contracts * fee_per_c
    return (contracts * (1.0 - ask) - fee) if won else (-risk_usd - fee)


def maker_pnl_assumed(maker_px: float, risk_usd: float, won: bool) -> float:
    """The scanner's maker number: assumes a fill at bid+1c, no fee. Shown for reference, never scored."""
    return (risk_usd / maker_px) * (1.0 - maker_px) if won else -risk_usd


def new_book(version_id: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "version_id": version_id,
        "params": params,
        "cash": rules.START_BANKROLL,
        "consec_losses": 0,
        "cooldown_until": 0.0,
        "daily_pnl": {},
        "seen_keys": [],
        "open_trades": [],
        "n_settled": 0,
        "n_void": 0,
        "blocked_by_breaker": 0,
    }


def equity(book: Dict[str, Any]) -> float:
    return book["cash"] + sum(t["risk_usd"] for t in book["open_trades"])


def breaker_tripped(book: Dict[str, Any], now: float) -> bool:
    p = book["params"]
    if now < book["cooldown_until"]:
        return True
    eq = equity(book)
    day_pnl = book["daily_pnl"].get(utc_day(now), 0.0)
    return eq > 0 and day_pnl <= -(eq * p["breaker_daily_stop_pct"])


def try_open(book: Dict[str, Any], now: float, window_ts: int, asset: str, contract_id: str,
             order: Dict[str, Any], strike: Optional[float]) -> Optional[Dict[str, Any]]:
    p = book["params"]
    key = f"{asset}|{window_ts}"
    if key in book["seen_keys"]:
        return None
    if breaker_tripped(book, now):
        book["blocked_by_breaker"] += 1
        return None
    bid, ask = order["bid"], order["ask"]
    if (ask - bid) > p["entry_max_spread"] or ask < p["entry_min_ask"] or ask > p["entry_max_ask"]:
        return None
    risk = round(min(p["risk_max_usd"], max(p["risk_min_usd"], equity(book) * p["risk_pct"])), 2)
    if book["cash"] < risk:
        return None
    book["cash"] -= risk
    book["seen_keys"].append(key)
    if len(book["seen_keys"]) > 2000:
        book["seen_keys"] = book["seen_keys"][-2000:]
    trade = {
        "version_id": book["version_id"],
        "trade_id": f"{book['version_id']}|{asset}|{window_ts}",
        "opened_ts": now,
        "opened_at": utc_str(now),
        "window_ts": window_ts,
        "settle_after": window_ts + 900 + rules.SETTLE_DELAY_SEC,
        "exchange": "kalshi",
        "asset": asset,
        "contract_id": contract_id,
        "side": order["side"],
        "entry_bid": round(bid, 4),
        "entry_ask": round(ask, 4),
        "maker_px": round(min(bid + 0.01, ask), 4),
        "fair_prob": round(order["fair_prob"], 4),
        "strike_K": strike or 0.0,
        "risk_usd": risk,
        "next_scan_ask": None,   # same-side ask at the next scan, a rough "was the price still there" check
    }
    book["open_trades"].append(trade)
    return trade


def settle(book: Dict[str, Any], trade: Dict[str, Any], outcome: Optional[str], now: float) -> Dict[str, Any]:
    """outcome is "YES", "NO" or None (None = void, stake returned)."""
    p = book["params"]
    book["open_trades"] = [t for t in book["open_trades"] if t["trade_id"] != trade["trade_id"]]
    risk = trade["risk_usd"]
    trade["closed_ts"] = now
    trade["closed_at"] = utc_str(now)
    if outcome is None:
        trade.update(outcome="VOID", pnl_taker=0.0, pnl_maker_assumed=0.0)
        book["cash"] += risk
        book["n_void"] += 1
        return trade
    won = trade["side"] == outcome
    pt = taker_pnl("kalshi", trade["entry_ask"], risk, won)
    trade.update(outcome="WON" if won else "LOST", pnl_taker=round(pt, 4),
                 pnl_maker_assumed=round(maker_pnl_assumed(trade["maker_px"], risk, won), 4))
    book["cash"] += risk + pt
    book["n_settled"] += 1
    day = utc_day(now)
    book["daily_pnl"][day] = round(book["daily_pnl"].get(day, 0.0) + pt, 4)
    if won:
        book["consec_losses"] = 0
    else:
        book["consec_losses"] += 1
        if book["consec_losses"] >= p["breaker_consec_losses"]:
            book["cooldown_until"] = now + p["breaker_cooldown_sec"]
            book["consec_losses"] = 0
    return trade
