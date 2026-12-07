"""Scoring. One metric: return per $1 risked, taker fills, fees included.

Every settled trade counts once and equally (profit or loss divided by the
dollars risked on that trade, then averaged), so a version cannot look better
just because its paper bankroll grew and its later bets were bigger.
"""
import math
import random
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from . import rules


def scoreable(trades: List[Dict[str, Any]], round_start_ts: Optional[float] = None) -> List[Dict[str, Any]]:
    out = []
    for t in trades:
        if t.get("outcome") not in ("WON", "LOST"):
            continue
        if round_start_ts is not None and float(t["opened_ts"]) < round_start_ts:
            continue  # rule 1: only trades opened after the round started
        out.append(t)
    return out


def trade_return(t: Dict[str, Any]) -> float:
    return float(t["pnl_taker"]) / float(t["risk_usd"])


def _by_window(trades: List[Dict[str, Any]]) -> Dict[int, Tuple[float, int]]:
    acc: Dict[int, List[float]] = defaultdict(lambda: [0.0, 0])
    for t in trades:
        a = acc[int(t["window_ts"])]
        a[0] += trade_return(t)
        a[1] += 1
    return {w: (v[0], v[1]) for w, v in acc.items()}


def summarize(trades: List[Dict[str, Any]], resamples: int = 2000, seed: int = rules.BOOTSTRAP_SEED) -> Dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {"n": 0, "wins": 0, "win_rate": None, "ret_per_dollar": None, "windows": 0,
                "ci95": None, "avg_ask": None, "pnl_per_100_flat": None}
    rets = [trade_return(t) for t in trades]
    mean = sum(rets) / n
    bw = _by_window(trades)
    wins = sum(1 for t in trades if t["outcome"] == "WON")
    ci = None
    if len(bw) >= 5:
        rng = random.Random(seed)
        keys = list(bw.values())
        sims = []
        for _ in range(resamples):
            s = c = 0.0
            for _ in range(len(keys)):
                v = keys[rng.randrange(len(keys))]
                s += v[0]
                c += v[1]
            if c:
                sims.append(s / c)
        sims.sort()
        ci = (sims[int(0.025 * len(sims))], sims[int(0.975 * len(sims)) - 1])
    return {
        "n": n, "wins": wins, "win_rate": wins / n, "ret_per_dollar": mean, "windows": len(bw),
        "ci95": ci, "avg_ask": sum(float(t["entry_ask"]) for t in trades) / n,
        "pnl_per_100_flat": 100.0 * sum(rets),  # dollars made if every trade had risked a flat $100
    }


def paired(champ: List[Dict[str, Any]], chal: List[Dict[str, Any]],
           resamples: int = rules.BOOTSTRAP_RESAMPLES, seed: int = rules.BOOTSTRAP_SEED) -> Dict[str, Any]:
    """Challenger minus champion, resampling whole 15-minute windows.

    Both versions saw the same windows at the same time. Resampling windows (not
    single trades) keeps that pairing and respects that trades inside one window
    move together. confidence = share of resamples where the challenger's return
    per $1 is above the champion's.
    """
    a, b = _by_window(champ), _by_window(chal)
    if not a or not b:
        return {"diff": None, "confidence": None, "ci95": None, "shared_windows": 0}
    windows = sorted(set(a) | set(b))
    rows = [(a.get(w, (0.0, 0)), b.get(w, (0.0, 0))) for w in windows]
    mean_a = sum(v[0] for v in a.values()) / sum(v[1] for v in a.values())
    mean_b = sum(v[0] for v in b.values()) / sum(v[1] for v in b.values())
    rng = random.Random(seed)
    m = len(rows)
    diffs = []
    for _ in range(resamples):
        sa = ca = sb = cb = 0.0
        for _ in range(m):
            ra, rb = rows[rng.randrange(m)]
            sa += ra[0]; ca += ra[1]; sb += rb[0]; cb += rb[1]
        if ca and cb:
            diffs.append(sb / cb - sa / ca)
    diffs.sort()
    conf = sum(1 for d in diffs if d > 0) / len(diffs) if diffs else None
    ci = (diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]) if diffs else None
    return {"diff": mean_b - mean_a, "confidence": conf, "ci95": ci,
            "shared_windows": len(set(a) & set(b)), "windows_total": m}


def round_complete(counts: Dict[str, int], champion_id: str) -> bool:
    for vid, n in counts.items():
        need = rules.MIN_TRADES_CHAMPION if vid == champion_id else rules.MIN_TRADES_CHALLENGER
        if n < need:
            return False
    return True


def judge_round(champion_id: str, trades_by_version: Dict[str, List[Dict[str, Any]]],
                round_start_ts: float, mode: str = "normal",
                former_champion_id: Optional[str] = None) -> Dict[str, Any]:
    """Apply the crown rules. mode is "normal" or "confirmation"."""
    scored = {vid: scoreable(tr, round_start_ts) for vid, tr in trades_by_version.items()}
    table = {}
    champ_sum = summarize(scored[champion_id])
    table[champion_id] = dict(champ_sum, role="champion", enough=champ_sum["n"] >= rules.MIN_TRADES_CHAMPION)
    qualifiers = []
    for vid, tr in scored.items():
        if vid == champion_id:
            continue
        s = summarize(tr)
        pr = paired(scored[champion_id], tr)
        enough = s["n"] >= rules.MIN_TRADES_CHALLENGER
        passes = bool(
            enough and table[champion_id]["enough"]
            and pr["diff"] is not None and pr["diff"] >= rules.CROWN_MARGIN
            and pr["confidence"] is not None and pr["confidence"] >= rules.CROWN_CONFIDENCE
            and s["ret_per_dollar"] is not None and s["ret_per_dollar"] > 0
        )
        table[vid] = dict(s, role="challenger", enough=enough, vs_champion=pr, passes_crown_test=passes)
        if passes:
            qualifiers.append((pr["diff"], vid))
    qualifiers.sort(reverse=True)
    verdict: Dict[str, Any] = {"mode": mode, "table": table, "qualifiers": [v for _, v in qualifiers]}

    if mode == "confirmation":
        # The new champion has to hold up against the one it replaced. No new crown this round.
        f = table.get(former_champion_id)
        c = table[champion_id]
        held = bool(c["enough"] and c["ret_per_dollar"] is not None and c["ret_per_dollar"] > 0
                    and f is not None and f["ret_per_dollar"] is not None
                    and c["ret_per_dollar"] >= f["ret_per_dollar"])
        verdict["held"] = held
        verdict["next_champion"] = champion_id if held else former_champion_id
        verdict["next_mode"] = "normal"
        verdict["carry_forward"] = [v for v in verdict["qualifiers"] if v != former_champion_id]
        verdict["reason"] = ("new champion held: enough trades, positive, and at least as good as the former champion"
                             if held else "new champion did not hold, former champion restored")
    elif qualifiers:
        verdict["next_champion"] = qualifiers[0][1]
        verdict["next_mode"] = "confirmation"
        verdict["former_champion"] = champion_id
        verdict["reason"] = f"{qualifiers[0][1]} beat the champion by the margin at the required confidence"
    else:
        verdict["next_champion"] = champion_id
        verdict["next_mode"] = "normal"
        verdict["reason"] = "no challenger cleared the crown test, champion stays"
    return verdict


def lucky_pass_chance(challengers_tested: int) -> float:
    """Chance that at least one of N no-better challengers clears the confidence bar by luck alone."""
    return 1.0 - rules.CROWN_CONFIDENCE ** max(challengers_tested, 0)


def fmt(x: Optional[float], spec: str = "+.3f") -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else format(x, spec)
