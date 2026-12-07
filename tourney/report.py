"""Round reports, the next-round lineup template, and the round-zero report."""
import csv
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List

from . import book as bk
from . import params as pm
from . import rules, scoring
from .scoring import fmt


def _pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def _ci(ci):
    return "n/a" if not ci else f"{ci[0]:+.3f} to {ci[1]:+.3f}"


# ------------------------------------------------------------------ round report

def round_report(result: Dict[str, Any], meta: Dict[str, Any], all_trades: List[Dict[str, Any]], crowns_total: int) -> str:
    vmap = {v["id"]: v for v in meta["versions"]}
    champ = meta["champion_id"]
    L = []
    L.append(f"# Round {result['round']} results ({result['mode']} round)")
    L.append("")
    L.append(f"- Started {result['start_at']}, scored {result['end_at']}. Closed as: {result['how']}.")
    L.append(f"- Rules hash at start {result['rules_hash']}, at scoring {result['rules_hash_at_scoring']}."
             + ("" if result["rules_hash"] == result["rules_hash_at_scoring"] else " THE RULES OR SCORING CODE CHANGED DURING THIS ROUND. Treat the result as void."))
    L.append("- Paper fills. Metric is return per $1 risked, taker entry at the ask, Kalshi fee included, held to settlement.")
    L.append("")
    L.append("| Version | Role | One change vs champion | Settled | Win rate | Return per $1 | 95% range | Vs champion | Confidence | Crown test |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for vid, row in result["table"].items():
        v = vmap[vid]
        ch = "none" if not v["change"] else f"{v['change']['param']}: {vmap[champ]['params'][v['change']['param']]} -> {v['change']['to']}"
        need = rules.MIN_TRADES_CHAMPION if vid == champ else rules.MIN_TRADES_CHALLENGER
        n = f"{row['n']}" + ("" if row["enough"] else f" (short of {need})")
        vs = row.get("vs_champion") or {}
        test = "n/a" if vid == champ else ("PASS" if row.get("passes_crown_test") else "no")
        L.append(f"| {vid} | {row['role']} | {ch} | {n} | {_pct(row['win_rate'])} | {fmt(row['ret_per_dollar'])} | {_ci(row['ci95'])} | "
                 f"{fmt(vs.get('diff'))} | {_pct(vs.get('confidence'))} | {test} |")
    L.append("")
    L.append(f"**Decision: {result['reason']}.**")
    L.append(f"Champion before: {result['champion_before']}. Champion after: {result['champion_after']}.")
    if result["mode"] == "normal" and result["crown_changed"]:
        L.append(f"The new champion is on probation. Next round is a confirmation round: {result['champion_before']} "
                 f"runs again as challenger 1, and if the new champion does not hold, {result['champion_before']} gets the crown back.")
    if result.get("carry_forward"):
        L.append(f"Cleared the crown test during a confirmation round (no crown is given in those): {', '.join(result['carry_forward'])}. "
                 f"They may run again unchanged next round if they are still one change away from the champion.")
    L.append("")
    L.append("## Crown test (fixed before the round)")
    L.append(f"A challenger takes the crown only if all of these are true: it and the champion have their minimum settled trades "
             f"({rules.MIN_TRADES_CHALLENGER} and {rules.MIN_TRADES_CHAMPION}); it beats the champion by at least "
             f"{rules.CROWN_MARGIN:+.2f} per $1 risked; that lead shows up in at least {100 * rules.CROWN_CONFIDENCE:.0f}% of paired "
             f"resamples of the same 15-minute windows; and its own return is above zero.")
    L.append("")
    L.append("## Luck counter")
    t = result["challenger_tests_run"]
    L.append(f"- Distinct versions tried since the start: {result['distinct_versions_tried']}. Challenger tests run: {t}. Crown changes so far: {crowns_total}.")
    L.append(f"- If none of those {t} challengers were truly better, the chance that at least one would still clear the "
             f"{100 * rules.CROWN_CONFIDENCE:.0f}% bar by luck is about {100 * scoring.lucky_pass_chance(t):.0f}%. "
             f"The margin and the confirmation round are there to catch those.")
    L.append("")
    L.append("## Not scored, for information")
    voids = Counter(t_["version_id"] for t_ in all_trades if t_["outcome"] == "VOID")
    L.append(f"- Void trades (no settlement found, stake returned): {dict(voids) if voids else 'none'}. "
             f"Trades still open when the round was scored and dropped: {result['open_trades_dropped']}.")
    ct = [t_ for t_ in scoring.scoreable(all_trades, meta["start_ts"]) if t_["version_id"] == champ]
    seen = [t_ for t_ in ct if t_.get("next_scan_ask") not in ("", None)]
    if seen:
        still = [t_ for t_ in seen if float(t_["next_scan_ask"]) <= float(t_["entry_ask"]) + 0.01]
        s_all, s_still = scoring.summarize(seen, resamples=200), scoring.summarize(still, resamples=200)
        L.append(f"- Was the champion's entry price still there one scan later? Checked on {len(seen)} trades: "
                 f"{len(still)} still had the ask within 1c of entry. Return per $1 on those: {fmt(s_still['ret_per_dollar'])}, "
                 f"on all checked: {fmt(s_all['ret_per_dollar'])}. If the edge only exists on prices that vanish, it is not fillable.")
    mk = [float(t_["pnl_maker_assumed"]) / float(t_["risk_usd"]) for t_ in ct if t_.get("pnl_maker_assumed") not in ("", None)]
    if mk:
        L.append(f"- Champion's maker number the way the scanner computes it (assumes every bid+1c order fills, no fee): "
                 f"{sum(mk) / len(mk):+.3f} per $1. Not used for anything. A paper engine cannot know whether a resting order fills.")
    L.append("")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ next lineup template

def _next_ids(versions_log: List[Dict[str, Any]], k: int) -> List[str]:
    top = 0
    for v in versions_log:
        m = re.fullmatch(r"v(\d+)", v["id"])
        if m:
            top = max(top, int(m.group(1)))
    return [f"v{top + i:03d}" for i in range(1, k + 1)]


def next_lineup_template(crown: Dict[str, Any], versions_log: List[Dict[str, Any]], carry: List[str],
                         last_round_versions: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    champ = crown["champion"]
    slots: List[Dict[str, Any]] = []
    if crown["mode"] == "confirmation":
        f = crown["former_champion"]
        keys = pm.diff_keys(champ["params"], f["params"])
        slots.append({"id": f["id"], "rematch": True, "change": {"param": keys[0], "to": f["params"][keys[0]]},
                      "why": "Former champion, unchanged. If the new champion does not hold against it, it gets the crown back."})
    for vid in carry:
        v = last_round_versions.get(vid)
        if v and len(slots) < rules.N_CHALLENGERS:
            keys = pm.diff_keys(champ["params"], v["params"])
            if len(keys) == 1:
                slots.append({"id": vid, "carry": True, "change": {"param": keys[0], "to": v["params"][keys[0]]},
                              "why": "Cleared the crown test in a confirmation round. Rerun unchanged."})
    for vid in _next_ids(versions_log, rules.N_CHALLENGERS - len(slots)):
        slots.append({"id": vid, "change": {"param": "FILL_ME", "to": "FILL_ME"}, "why": "FILL_ME"})
    return {
        "round": crown["next_round"],
        "mode": crown["mode"],
        "how_to_fill": [
            "Each challenger is the champion with exactly ONE setting changed. That is all this file can express.",
            "Set change.param to one name from champion.params and change.to to the new value. Write why in plain words.",
            "Write the why BEFORE the round. Do not look at this round's results to pick the change after the fact.",
            "Do not edit the champion block, the ids, or any slot marked rematch or carry.",
            "Then run: python tournament.py validate",
        ],
        "champion": champ,
        "challengers": slots,
    }


# ------------------------------------------------------------------ round zero

def _load_scanner_csv(path: str) -> List[Dict[str, Any]]:
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            for k in ("entry_bid", "entry_ask", "maker_px", "fair_prob", "contracts", "risk_usd", "pnl_taker", "pnl_maker"):
                r[k] = float(r[k])
            r["window_ts"] = int(r["window_ts"])
            r["opened_ts"] = datetime.strptime(r["opened_at"], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).timestamp()
            out.append(r)
    return out


def round_zero_report(csv_path: str) -> str:
    raw = _load_scanner_csv(csv_path)
    settled = [t for t in raw if t["outcome"] in ("WON", "LOST")]
    L = ["# Round zero: the scanner's existing paper ledger, scored with the tournament's scoring code", ""]
    L.append(f"- Source: `{csv_path.split('/')[-2]}/{csv_path.split('/')[-1]}`. {len(raw)} rows, {len(settled)} settled (WON or LOST), "
             f"{len(raw) - len(settled)} void. Opened {min(t['opened_at'] for t in settled)} to {max(t['opened_at'] for t in settled)}.")
    L.append("- This is NOT a tournament round. These trades were seen before any challenger was designed, and the five first "
             "challengers were picked while looking at them. Nothing here can win a crown.")
    L.append("- All numbers are paper fills at the quoted ask, any size, no queue, no slippage. Real results will be worse.")
    L.append("")

    # fee check: recompute every taker P&L from price, stake and outcome with the tournament's formula
    mism = 0
    for t in settled:
        mine = bk.taker_pnl(t["exchange"], t["entry_ask"], t["risk_usd"], t["outcome"] == "WON")
        if abs(mine - t["pnl_taker"]) > 0.011:
            mism += 1
    L.append("## Fees: already in the scanner's taker numbers")
    L.append(f"Recomputed all {len(settled)} taker results from entry price, stake and outcome with the tournament's own formula "
             f"(Kalshi fee = 0.07 x price x (1 - price) per contract). Mismatches beyond a rounding cent: {mism}. "
             f"So `pnl_taker` already includes the Kalshi taker fee and the tournament uses the same formula. "
             f"`pnl_maker` has no fee and assumes every order placed 1c above the bid gets filled.")
    L.append("")

    L.append("## Every strategy, taker fills")
    L.append("| Strategy | Exchange | Settled | 15-min windows | Win rate | Return per $1 | 95% range | Maker as the scanner counts it |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    groups = defaultdict(list)
    for t in settled:
        groups[(t["strategy"], t["exchange"])].append(t)
    for (st, ex), tr in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        s = scoring.summarize(tr, resamples=2000)
        mk = sum(t["pnl_maker"] / t["risk_usd"] for t in tr) / len(tr)
        L.append(f"| {st} | {ex} | {s['n']} | {s['windows']} | {_pct(s['win_rate'])} | {fmt(s['ret_per_dollar'])} | {_ci(s['ci95'])} | {mk:+.3f} |")
    L.append("")
    L.append("The 95% range resamples whole 15-minute windows, because trades in the same window win and lose together. "
             "A range that includes zero means the result could be nothing.")
    L.append("")

    cel = groups[("CROSS_EXCHANGE_LAG", "kalshi")]
    s = scoring.summarize(cel, resamples=10000)
    rets = [scoring.trade_return(t) for t in cel]
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
    byw = defaultdict(list)
    for t in cel:
        byw[t["window_ts"]].append(scoring.trade_return(t))
    cse = math.sqrt(sum((sum(v) - mean * len(v)) ** 2 for v in byw.values())) / len(rets)
    nse = sd / math.sqrt(len(rets))
    days = Counter(t["opened_at"][:10] for t in cel)
    sides = Counter(t["side"] for t in cel)
    L.append("## First champion: CROSS_EXCHANGE_LAG on Kalshi")
    L.append(f"- {s['n']} settled trades in {s['windows']} windows, {_pct(s['win_rate'])} wins, average entry ask {s['avg_ask']:.3f}.")
    L.append(f"- Return per $1 risked, taker, fees in: **{fmt(s['ret_per_dollar'])}** (95% range {_ci(s['ci95'])}).")
    L.append(f"- One trade's return swings a lot: standard deviation {sd:.2f} per $1. Standard error of the average is {nse:.3f} if trades "
             f"were independent and {cse:.3f} once you group by window (trades in a window move together).")
    L.append(f"- Trades per day: {dict(sorted(days.items()))}. Sides: {dict(sides)}.")
    L.append(f"- Same strategy on Polymarket: {fmt(scoring.summarize(groups[('CROSS_EXCHANGE_LAG', 'polymarket')])['ret_per_dollar'])} per $1, "
             f"so the result is one-sided.")
    L.append("")

    L.append("### Design-only preview of the five first challengers")
    L.append("Each row filters the champion's recorded entries by the challenger's one change. It is in-sample and it is not how a "
             "live challenger behaves (a stricter version can still enter later in the same window at a different price). "
             "It shows why each change was picked, nothing more.")
    L.append("")
    L.append("| Challenger | Change | Recorded trades it keeps | Win rate | Return per $1 |")
    L.append("| --- | --- | --- | --- | --- |")

    def prev(name, change, keep):
        tr = [t for t in cel if keep(t)]
        ss = scoring.summarize(tr, resamples=200)
        L.append(f"| {name} | {change} | {ss['n']} of {len(cel)} | {_pct(ss['win_rate'])} | {fmt(ss['ret_per_dollar'])} |")
    prev("v002", "gap_min 0.06 -> 0.08", lambda t: t["fair_prob"] - t["entry_ask"] >= 0.08 - 1e-9)
    prev("v003", "elapsed_min_sec 60 -> 120", lambda t: t["opened_ts"] - t["window_ts"] >= 120)
    prev("v004", "max_ask 0.80 -> 0.50", lambda t: t["entry_ask"] <= 0.50 + 1e-9)
    prev("v005", "assets: all 9 -> the 5 crypto", lambda t: t["asset"] in ("ETH", "BTC", "SOL", "XRP", "DOGE"))
    L.append(f"| v006 | kalshi_no_blocked_by_poly_yes true -> false | cannot be previewed: it adds trades the scanner never took | n/a | n/a |")
    L.append("")

    # synthetic arb
    arb = [t for t in settled if t["strategy"] == "SYNTHETIC_ARB"]
    wins = defaultdict(list)
    for t in arb:
        wins[(t["window_ts"], t["asset"])].append(t)
    two = [v for v in wins.values() if len(v) == 2]
    one = [v for v in wins.values() if len(v) == 1]
    lost_all = sum(1 for v in wins.values() if sum(t["pnl_taker"] for t in v) < 0)
    lost_two = sum(1 for v in two if sum(t["pnl_taker"] for t in v) < 0)
    both_w = sum(1 for v in two if all(t["outcome"] == "WON" for t in v))
    both_l = sum(1 for v in two if all(t["outcome"] == "LOST" for t in v))
    split = [v for v in two if len({t["outcome"] for t in v}) == 2]
    exp_won = [v for v in split if max(v, key=lambda t: t["entry_ask"])["outcome"] == "WON"]
    cheap_won = [v for v in split if max(v, key=lambda t: t["entry_ask"])["outcome"] == "LOST"]
    avg = lambda vs: sum(sum(t["pnl_taker"] for t in v) for v in vs) / len(vs) if vs else 0.0
    eq_contracts = sum(1 for v in two if abs(v[0]["contracts"] - v[1]["contracts"]) / max(v[0]["contracts"], v[1]["contracts"]) < 0.02)
    hedged_neg = 0
    hedged_tot = 0.0
    for v in two:
        c = min(v[0]["contracts"], v[1]["contracts"])
        pnl = 0.0
        for t in v:
            pnl += bk.taker_pnl(t["exchange"], t["entry_ask"], c * t["entry_ask"], t["outcome"] == "WON")
        hedged_tot += pnl
        hedged_neg += pnl < 0
    ex = max(two, key=lambda v: abs(v[0]["contracts"] - v[1]["contracts"]))
    L.append("## SYNTHETIC_ARB: labelled risk-free, it is not")
    L.append(f"- {len(wins)} arb windows: {len(two)} with both legs, {len(one)} with only one leg. "
             f"**{lost_all} of {len(wins)} lost money** ({lost_two} of the {len(two)} two-leg ones).")
    L.append("")
    L.append("**Finding (from the code and confirmed in the ledger): the two legs are not the same size.** "
             "`open_paper_trade()` gives each leg its own dollar stake and buys `risk_usd / ask` contracts. A real lock needs the "
             "same NUMBER of contracts on both sides. Equal dollars means the cheap leg holds many more contracts than the expensive leg.")
    L.append(f"- Only {eq_contracts} of {len(two)} pairs had matching contract counts (within 2%).")
    a, b = sorted(ex, key=lambda t: t["entry_ask"])
    L.append(f"- Example from the ledger ({a['asset']}, window {a['window_ts']}): {a['exchange']} {a['side']} at {a['entry_ask']:.3f} with "
             f"${a['risk_usd']:.2f} = {a['contracts']:.0f} contracts, against {b['exchange']} {b['side']} at {b['entry_ask']:.3f} with "
             f"${b['risk_usd']:.2f} = {b['contracts']:.0f} contracts. Result: {sum(t['pnl_taker'] for t in ex):+.2f}.")
    L.append(f"- When the expensive (more likely) leg won: {len(exp_won)} pairs, average {avg(exp_won):+.2f} per pair. "
             f"When the cheap leg won: {len(cheap_won)} pairs, average {avg(cheap_won):+.2f} per pair.")
    L.append("- So it is not an arb. It is a large bet on the cheap side with a small hedge. It loses a little most of the time and "
             "wins big sometimes. The positive total comes from the cheap side winning more often than its price said, in this sample.")
    L.append(f"- Check: resizing every pair to equal contracts (the smaller leg's count) turns {lost_two} losing pairs into {hedged_neg}, "
             f"and the total into {hedged_tot:+,.0f} paper dollars at the ledger's stakes.")
    L.append("")
    L.append(f"**Finding: the two exchanges do not always settle the same way.** In {both_w + both_l} of {len(two)} two-leg pairs both legs "
             f"settled on the same side ({both_w} both won, {both_l} both lost). That cannot happen if YES on one exchange and NO on the "
             f"other were true opposites. Those {both_l} are the losses that stay even with equal contracts.")
    L.append("")
    L.append("**Guess (not verified):** the cause is different settlement references. The scanner's own comment mentions a "
             "\"CF Benchmarks vs Chainlink basis trap\", and its strike check only runs when a spot price is available and compares against "
             "a third source. I did not check either exchange's settlement rules for these markets.")
    if one:
        L.append("")
        L.append(f"**Finding:** {len(one)} windows got only one leg. In the code the two legs are opened by two separate calls, and each can be "
                 f"refused on its own (spread over 6c, ask outside 7c to 93c, or not enough paper cash on that exchange), so the pair is not atomic.")
    L.append("")
    return "\n".join(L) + "\n"
