#!/usr/bin/env python3
"""Survival-of-the-fittest tournament for the Kalshi 15-minute PAPER engine.

One champion and five challengers paper trade the same markets at the same
time from one shared set of quotes. PAPER ONLY: this program cannot place an
order and never reads an account key. See README.md and RULES.md.

  python tournament.py init        set up the first champion (once)
  python tournament.py validate    check the next round's lineup file
  python tournament.py start       lock the lineup and start the round
  python tournament.py run         paper trade (leave it running)
  python tournament.py status      trade counts so far
  python tournament.py end         score the round, decide the crown, write next lineup template
  python tournament.py round0      score the scanner's existing paper_trades.csv with the same scoring code
"""
import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

from tourney import book as bk
from tourney import params as pm
from tourney import report as rp
from tourney import rules, scoring, sources, strategy
from tourney.store import Store

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ENGINE = os.path.join(os.path.dirname(HERE), "15m_engine")


def die(msg: str):
    print("ERROR: " + msg)
    sys.exit(1)


# ------------------------------------------------------------------ lineup

def build_lineup(store: Store, crown: Dict[str, Any], lineup: Dict[str, Any]):
    """Returns (versions, errors). versions = list of {id, role, params, change, why}."""
    errs: List[str] = []
    champ_params = crown["champion"]["params"]
    if lineup.get("round") != crown["next_round"]:
        errs.append(f"lineup says round {lineup.get('round')}, next round is {crown['next_round']}")
    lc = lineup.get("champion", {})
    if lc.get("id") != crown["champion"]["id"] or pm.diff_keys(lc.get("params", {}), champ_params):
        errs.append("the champion block does not match the current champion. Do not edit it.")
    chals = lineup.get("challengers", [])
    if len(chals) != rules.N_CHALLENGERS:
        errs.append(f"need exactly {rules.N_CHALLENGERS} challengers, found {len(chals)}")
    past = store.versions()
    past_ids = {v["id"]: v["params_hash"] for v in past}
    past_hashes = {v["params_hash"]: v["id"] for v in past}
    versions = [{"id": crown["champion"]["id"], "role": "champion", "params": champ_params, "change": None, "why": "current champion"}]
    seen_hash = {pm.params_hash(champ_params)}
    seen_ids = {crown["champion"]["id"]}
    for i, c in enumerate(chals, 1):
        tag = f"challenger {i}"
        vid = c.get("id")
        if vid in pm.PLACEHOLDERS:
            errs.append(f"{tag}: no id"); continue
        if vid in seen_ids:
            errs.append(f"{tag}: id {vid} used twice"); continue
        seen_ids.add(vid)
        new, e = pm.apply_change(champ_params, c.get("change"))
        if e:
            errs += [f"{tag} ({vid}): {x}" for x in e]; continue
        if c.get("why") in pm.PLACEHOLDERS:
            errs.append(f"{tag} ({vid}): write the reason in \"why\" before the round starts")
        h = pm.params_hash(new)
        if h in seen_hash:
            errs.append(f"{tag} ({vid}): same settings as another version in this round")
        seen_hash.add(h)
        returning = bool(c.get("rematch") or c.get("carry"))
        if returning:
            if past_ids.get(vid) != h:
                errs.append(f"{tag} ({vid}): marked as returning, but id and settings do not match the log")
        else:
            if vid in past_ids:
                errs.append(f"{tag}: id {vid} was already used. New versions need new ids.")
            if h in past_hashes:
                errs.append(f"{tag} ({vid}): these exact settings were already tried as {past_hashes[h]}. "
                            f"Reuse that id with \"carry\": true if you mean a rerun.")
        versions.append({"id": vid, "role": "challenger", "params": new, "change": c["change"],
                         "why": c.get("why", ""), "returning": returning})
    if crown["mode"] == "confirmation":
        f = crown["former_champion"]
        if not any(v["id"] == f["id"] for v in versions):
            errs.append(f"confirmation round: challenger 1 must be the former champion {f['id']} (rematch)")
    return versions, errs


# ------------------------------------------------------------------ commands

def cmd_init(store: Store, args):
    if store.crown():
        die("already set up (state/crown.json exists). Nothing changed.")
    crown = {"champion": {"id": "v001", "params": pm.CHAMPION_V1}, "mode": "normal",
             "former_champion": None, "next_round": 1, "active_round": None}
    store.save_crown(crown)
    store.log_version({"id": "v001", "params": pm.CHAMPION_V1, "params_hash": pm.params_hash(pm.CHAMPION_V1),
                       "role": "champion", "round": 0, "change": None,
                       "why": "first champion: CROSS_EXCHANGE_LAG on Kalshi, scanner settings as of 2026-11-24"})
    store.log_round({"event": "init", "champion": "v001", "rules_hash": rules.rules_hash()})
    print("Set up. First champion is v001. Next: python tournament.py validate")


def cmd_validate(store: Store, args):
    crown = store.crown() or die("run init first")
    path = store.lineup_path(crown["next_round"])
    if not os.path.exists(path):
        die(f"no lineup file at {path}")
    versions, errs = build_lineup(store, crown, store.read_json(path))
    if errs:
        print(f"Lineup for round {crown['next_round']} is NOT valid:")
        for e in errs:
            print("  - " + e)
        sys.exit(1)
    print(f"Lineup for round {crown['next_round']} is valid ({crown['mode']} round):")
    for v in versions:
        ch = "unchanged" if not v["change"] else f"{v['change']['param']}: {crown['champion']['params'][v['change']['param']]} -> {v['change']['to']}"
        print(f"  {v['id']}  {v['role']:<10} {ch}")
    return versions


def cmd_start(store: Store, args):
    crown = store.crown() or die("run init first")
    if crown.get("active_round"):
        die(f"round {crown['active_round']} is still open. End it first.")
    versions = cmd_validate(store, args)
    n = crown["next_round"]
    start_ts = float(args.start_ts) if args.start_ts else time.time()
    rdir = store.round_dir(n)
    meta = {"round": n, "mode": crown["mode"], "start_ts": start_ts, "start_at": bk.utc_str(start_ts),
            "champion_id": crown["champion"]["id"],
            "former_champion_id": (crown.get("former_champion") or {}).get("id"),
            "rules_hash": rules.rules_hash(), "versions": versions,
            "rules": {k: getattr(rules, k) for k in ("MIN_TRADES_CHAMPION", "MIN_TRADES_CHALLENGER", "MAX_ROUND_DAYS",
                                                     "CROWN_MARGIN", "CROWN_CONFIDENCE")}}
    store.write_json(os.path.join(rdir, "round.json"), meta)
    store.write_json(os.path.join(rdir, "state.json"), {"books": {v["id"]: bk.new_book(v["id"], v["params"]) for v in versions}, "scans": 0})
    for v in versions:
        if v["role"] == "challenger":
            store.log_version({"id": v["id"], "params": v["params"], "params_hash": pm.params_hash(v["params"]),
                               "role": "challenger", "round": n, "change": v["change"], "why": v["why"],
                               "returning": v.get("returning", False), "parent": crown["champion"]["id"]})
    store.log_round({"event": "round_started", "round": n, "mode": crown["mode"], "start_at": meta["start_at"],
                     "champion": crown["champion"]["id"], "challengers": [v["id"] for v in versions[1:]],
                     "rules_hash": meta["rules_hash"]})
    crown["active_round"] = n
    store.save_crown(crown)
    print(f"Round {n} started at {meta['start_at']}. Only trades opened after this moment count.")
    print("Next: python tournament.py run")


def _counts(store: Store, n: int, start_ts: float) -> Dict[str, int]:
    c: Dict[str, int] = {}
    for t in store.read_trades(n):
        if t["outcome"] in ("WON", "LOST") and float(t["opened_ts"]) >= start_ts:
            c[t["version_id"]] = c.get(t["version_id"], 0) + 1
    return c


def run_loop(store: Store, source, poll: float, max_scans: Optional[int] = None, sleep=time.sleep, quiet: bool = False):
    crown = store.crown()
    n = crown["active_round"]
    if not n:
        die("no round is open. Run start first.")
    rdir = store.round_dir(n)
    meta = store.read_json(os.path.join(rdir, "round.json"))
    state = store.read_json(os.path.join(rdir, "state.json"))
    books = state["books"]
    tape_path = os.path.join(rdir, "tape.jsonl")
    is_tape = source.name == "tape"
    clock = source.clock if hasattr(source, "clock") else time.time
    counts = _counts(store, n, meta["start_ts"])
    announced = False
    scans_this_run = 0

    def settle_due(now: float):
        for b in books.values():
            for tr in list(b["open_trades"]):
                if now < tr["settle_after"]:
                    continue
                res = source.settlement(tr["contract_id"], now)
                if res in ("YES", "NO"):
                    done = bk.settle(b, tr, res, now)
                elif now > tr["settle_after"] + rules.VOID_AFTER_SEC:
                    done = bk.settle(b, tr, None, now)
                else:
                    continue
                done["round"] = n
                store.append_trade(n, done)
                if done["outcome"] != "VOID" and done["opened_ts"] >= meta["start_ts"]:
                    counts[b["version_id"]] = counts.get(b["version_id"], 0) + 1
                if not quiet:
                    print(f"[SETTLED] {b['version_id']} {done['asset']:<6} {done['side']:<3} -> {done['outcome']:<4} "
                          f"taker ${done['pnl_taker']:+.2f} on ${done['risk_usd']:.2f}", flush=True)

    try:
        while True:
            snap = source.scan()
            now = clock()
            settle_due(now)
            if snap:
                rows = {r["asset"]: r for r in snap["rows"]}
                # rough check: was the entry price still there one scan later?
                for b in books.values():
                    for tr in b["open_trades"]:
                        if tr["next_scan_ask"] is None and tr["window_ts"] == snap["window_ts"] and snap["ts"] > tr["opened_ts"]:
                            k = (rows.get(tr["asset"]) or {}).get("kalshi")
                            if k:
                                tr["next_scan_ask"] = k["yes_ask"] if tr["side"] == "YES" else k["no_ask"]
                if snap["ts"] >= meta["start_ts"]:
                    for r in snap["rows"]:
                        k, p = r.get("kalshi"), r.get("poly")
                        if not k or not p:
                            continue
                        for b in books.values():
                            order = strategy.decide(b["params"], r["asset"], k, p, snap["elapsed_sec"])
                            if order:
                                tr = bk.try_open(b, snap["ts"], snap["window_ts"], r["asset"], k["id"], order, k.get("strike"))
                                if tr and not quiet:
                                    print(f"[OPEN]    {b['version_id']} {r['asset']:<6} BUY {tr['side']:<3} @ {tr['entry_ask']:.3f} "
                                          f"risk ${tr['risk_usd']:.2f} gap vs Polymarket {tr['fair_prob'] - tr['entry_ask']:+.3f}", flush=True)
                if not is_tape:
                    with open(tape_path, "a") as f:
                        f.write(json.dumps({"ts": snap["ts"], "window_ts": snap["window_ts"], "elapsed_sec": snap["elapsed_sec"],
                                            "rows": [sources.compact_row(r) for r in snap["rows"] if r.get("kalshi") and r.get("poly")]}) + "\n")
                state["scans"] += 1
                scans_this_run += 1
            store.write_json(os.path.join(rdir, "state.json"), state)
            if not announced and scoring.round_complete({v["id"]: counts.get(v["id"], 0) for v in meta["versions"]}, meta["champion_id"]):
                announced = True
                print("\n*** Every version has its minimum settled trades. Stop this (Ctrl+C) and run: python tournament.py end ***\n", flush=True)
            if not quiet and snap and state["scans"] % 30 == 0:
                print("[STATUS]  " + "  ".join(f"{v['id']}={counts.get(v['id'], 0)}" for v in meta["versions"]), flush=True)
            if is_tape and source.exhausted():
                last = clock() + 900 + rules.SETTLE_DELAY_SEC + 1
                settle_due(last)
                settle_due(last + rules.VOID_AFTER_SEC + 1)
                store.write_json(os.path.join(rdir, "state.json"), state)
                break
            if max_scans is not None and scans_this_run >= max_scans:
                break
            if not is_tape:
                sleep(poll)
    except sources.RateLimited as e:
        store.write_json(os.path.join(rdir, "state.json"), state)
        store.log_round({"event": "rate_limited", "round": n, "url": str(e).split("?")[0]})
        print(f"\nSTOPPED: got a 429 (rate limit) from {str(e).split('?')[0]}.")
        print("No more requests were sent. Wait before starting again, and use a slower --poll or --source snapshot.")
        return "rate_limited"
    except KeyboardInterrupt:
        store.write_json(os.path.join(rdir, "state.json"), state)
        print("\nStopped. State saved. Run again to continue the same round.")
    return "ok"


def cmd_run(store: Store, args):
    crown = store.crown() or die("run init first")
    n = crown.get("active_round") or die("no round is open. Run start first.")
    meta = store.read_json(os.path.join(store.round_dir(n), "round.json"))
    if args.source == "tape":
        src = sources.TapeSource(args.tape, args.settlements)
    elif args.source == "snapshot":
        src = sources.SnapshotSource(args.engine_dir)
        print(f"Reading quotes from {src.path} (the scanner must be running). Settlement lookups only: about one request per contract.")
    else:
        assets = sorted({a for v in meta["versions"] for a in v["params"]["assets"]}, key=pm.ALLOWED_ASSETS.index)
        src = sources.FetchSource(args.engine_dir, assets)
        per_scan = len(assets) * 4
        print(f"Fetching quotes for {len(assets)} assets: about {per_scan} requests per scan "
              f"({len(assets)} Kalshi, {len(assets) * 3} Polymarket), every {args.poll}s, shared by all six versions.")
        print("If the scanner is running too, use --source snapshot instead so you do not double your request volume.")
    print("PAPER ONLY. No orders are sent. No account key is read.\n")
    run_loop(store, src, args.poll, args.max_scans)


def cmd_status(store: Store, args):
    crown = store.crown() or die("run init first")
    n = crown.get("active_round")
    print(f"Champion: {crown['champion']['id']}  mode: {crown['mode']}  next round: {crown['next_round']}  open round: {n}")
    if not n:
        return
    meta = store.read_json(os.path.join(store.round_dir(n), "round.json"))
    counts = _counts(store, n, meta["start_ts"])
    age_days = (time.time() - meta["start_ts"]) / 86400
    print(f"Round {n} started {meta['start_at']} ({age_days:.1f} days ago)")
    for v in meta["versions"]:
        need = rules.MIN_TRADES_CHAMPION if v["role"] == "champion" else rules.MIN_TRADES_CHALLENGER
        print(f"  {v['id']} {v['role']:<10} settled {counts.get(v['id'], 0):>4} / {need}")


def cmd_end(store: Store, args):
    crown = store.crown() or die("run init first")
    n = crown.get("active_round") or die("no round is open")
    rdir = store.round_dir(n)
    meta = store.read_json(os.path.join(rdir, "round.json"))
    now = float(args.now_ts) if args.now_ts else time.time()
    all_trades = store.read_trades(n)
    by_v = {v["id"]: [t for t in all_trades if t["version_id"] == v["id"]] for v in meta["versions"]}
    counts = {vid: len(scoring.scoreable(tr, meta["start_ts"])) for vid, tr in by_v.items()}
    complete = scoring.round_complete(counts, meta["champion_id"])
    age_days = (now - meta["start_ts"]) / 86400
    if args.abandon:
        how = "abandoned"
    elif complete:
        how = "complete"
    elif age_days >= rules.MAX_ROUND_DAYS:
        how = "time_limit"
    else:
        print(f"Round {n} is not finished and is only {age_days:.1f} days old (limit {rules.MAX_ROUND_DAYS}).")
        for v in meta["versions"]:
            need = rules.MIN_TRADES_CHAMPION if v["role"] == "champion" else rules.MIN_TRADES_CHALLENGER
            print(f"  {v['id']} settled {counts[v['id']]} / {need}")
        print("Keep it running. (--abandon closes the round with no crown change, for a bug or a broken feed.)")
        sys.exit(1)

    verdict = scoring.judge_round(meta["champion_id"], by_v, meta["start_ts"], meta["mode"], meta.get("former_champion_id"))
    if how == "abandoned":
        verdict.update(next_champion=meta["champion_id"], next_mode=meta["mode"], reason="round abandoned: " + (args.abandon or ""),
                       qualifiers=[], carry_forward=[])
    state = store.read_json(os.path.join(rdir, "state.json"))
    still_open = sum(len(b["open_trades"]) for b in state["books"].values())
    versions_log = store.versions()
    tests_run = sum(1 for v in versions_log if v["role"] == "challenger")
    distinct = len({v["params_hash"] for v in versions_log})
    crowns = sum(1 for r in store.rounds() if r.get("event") == "round_ended" and r.get("crown_changed"))

    vmap = {v["id"]: v for v in meta["versions"]}
    next_id = verdict["next_champion"]
    next_params = vmap[next_id]["params"]
    crown_changed = next_id != meta["champion_id"]
    new_crown = {"champion": {"id": next_id, "params": next_params}, "mode": verdict["next_mode"],
                 "former_champion": ({"id": meta["champion_id"], "params": vmap[meta["champion_id"]]["params"]}
                                     if verdict["next_mode"] == "confirmation" and how != "abandoned" else
                                     (crown.get("former_champion") if how == "abandoned" else None)),
                 "next_round": n + 1, "active_round": None}

    result = {"event": "round_ended", "round": n, "how": how, "mode": meta["mode"], "rules_hash": meta["rules_hash"],
              "rules_hash_at_scoring": rules.rules_hash(), "start_at": meta["start_at"], "end_at": bk.utc_str(now),
              "champion_before": meta["champion_id"], "champion_after": next_id, "crown_changed": crown_changed,
              "reason": verdict["reason"], "table": verdict["table"], "qualifiers": verdict.get("qualifiers", []),
              "carry_forward": verdict.get("carry_forward", []), "open_trades_dropped": still_open,
              "distinct_versions_tried": distinct, "challenger_tests_run": tests_run}
    store.log_round(result)
    store.write_json(store.p("reports", f"round_{n:03d}.json"), result)
    md = rp.round_report(result, meta, all_trades, crowns + (1 if crown_changed else 0))
    with open(store.p("reports", f"round_{n:03d}.md"), "w") as f:
        f.write(md)
    template = rp.next_lineup_template(new_crown, store.versions(), verdict.get("carry_forward", []), vmap)
    store.write_json(store.lineup_path(n + 1), template)
    store.save_crown(new_crown)
    print(md)
    print(f"Report: reports/round_{n:03d}.md")
    print(f"Next lineup template: lineups/round_{n + 1:03d}.json (fill in each FILL_ME, one change per challenger, then validate)")


def cmd_round0(store: Store, args):
    md = rp.round_zero_report(args.csv)
    out = store.p("reports", "round_000.md")
    with open(out, "w") as f:
        f.write(md)
    print(md)
    print(f"Written to {out}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Paper-only tournament for the 15-minute engine.")
    ap.add_argument("--home", default=HERE, help="folder for state, logs, data and reports (default: this folder)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("validate")
    s = sub.add_parser("start"); s.add_argument("--start-ts", help=argparse.SUPPRESS)
    r = sub.add_parser("run")
    r.add_argument("--source", choices=["snapshot", "fetch", "tape"], default="snapshot")
    r.add_argument("--engine-dir", default=DEFAULT_ENGINE)
    r.add_argument("--poll", type=float, default=20, help="seconds between scans (scanner default is 20)")
    r.add_argument("--max-scans", type=int, default=None)
    r.add_argument("--tape"); r.add_argument("--settlements")
    sub.add_parser("status")
    e = sub.add_parser("end")
    e.add_argument("--abandon", metavar="REASON", help="close the round with no crown change and log the reason")
    e.add_argument("--now-ts", help=argparse.SUPPRESS)
    z = sub.add_parser("round0"); z.add_argument("--csv", default=os.path.join(DEFAULT_ENGINE, "paper_trades.csv"))
    args = ap.parse_args(argv)
    store = Store(args.home)
    {"init": cmd_init, "validate": cmd_validate, "start": cmd_start, "run": cmd_run,
     "status": cmd_status, "end": cmd_end, "round0": cmd_round0}[args.cmd](store, args)


if __name__ == "__main__":
    main()
