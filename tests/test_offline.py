#!/usr/bin/env python3
"""Offline tests. NO network: every HTTP call is answered by a fake inside this file.

  python tests/test_offline.py

Needs the scanner folder for the tests that drive the scanner's own fetch
functions and replay its ledger. Default: ../15m_engine next to this folder.
Override with the environment variable TOURNAMENT_ENGINE_DIR.
Everything is written to a temporary folder (or TOURNAMENT_TEST_OUT), never
into the real tournament state.
"""
import csv
import io
import json
import os
import random
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import tournament as T  # noqa: E402
from tourney import book as bk, params as pm, rules, scoring, sources, strategy  # noqa: E402
from tourney.store import Store  # noqa: E402

ENGINE = os.environ.get("TOURNAMENT_ENGINE_DIR", os.path.join(os.path.dirname(ROOT), "15m_engine"))
OUT = os.environ.get("TOURNAMENT_TEST_OUT") or tempfile.mkdtemp(prefix="tournament_test_")
RESULTS = []


def ok(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def cli(home, *argv):
    buf = io.StringIO()
    code = 0
    with redirect_stdout(buf):
        try:
            T.main(["--home", home] + list(argv))
        except SystemExit as e:
            code = e.code or 0
    return code, buf.getvalue()


def fresh(name):
    d = os.path.join(OUT, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    return d


def mk(yes_bid, yes_ask, cid="K-1", strike=100.0):
    return {"exchange": "kalshi", "id": cid, "yes_bid": yes_bid, "yes_ask": yes_ask, "no_bid": round(1 - yes_ask, 4),
            "no_ask": round(1 - yes_bid, 4), "yes_mid": (yes_bid + yes_ask) / 2, "spread": yes_ask - yes_bid, "strike": strike}


def pmk(yes_bid, yes_ask):
    return {"exchange": "polymarket", "id": "p", "yes_bid": yes_bid, "yes_ask": yes_ask, "no_bid": round(1 - yes_ask, 4),
            "no_ask": round(1 - yes_bid, 4), "yes_mid": (yes_bid + yes_ask) / 2, "spread": yes_ask - yes_bid, "strike": None}


# ---------------------------------------------------------------- 1. strategy
def test_strategy():
    P = dict(pm.CHAMPION_V1)
    o = strategy.decide(P, "BTC", mk(0.40, 0.41), pmk(0.49, 0.51), 300)
    ok("strategy: Kalshi YES when Polymarket mid is 9c above Kalshi ask", o and o["side"] == "YES" and o["ask"] == 0.41)
    ok("strategy: no trade at a 5c gap", strategy.decide(P, "BTC", mk(0.40, 0.41), pmk(0.45, 0.47), 300) is None)
    ok("strategy: no trade before 60s or after 720s",
       strategy.decide(P, "BTC", mk(0.40, 0.41), pmk(0.49, 0.51), 59) is None and strategy.decide(P, "BTC", mk(0.40, 0.41), pmk(0.49, 0.51), 721) is None)
    ok("strategy: no trade when the ask is above 80c", strategy.decide(P, "BTC", mk(0.80, 0.81), pmk(0.90, 0.92), 300) is None)
    ok("strategy: no trade when either spread is over 5c",
       strategy.decide(P, "BTC", mk(0.34, 0.41), pmk(0.49, 0.51), 300) is None and strategy.decide(P, "BTC", mk(0.40, 0.41), pmk(0.46, 0.54), 300) is None)
    # Kalshi rich vs Polymarket: scanner's Polymarket-YES branch is true, so Kalshi NO is blocked
    k, p = mk(0.60, 0.61), pmk(0.49, 0.51)
    ok("strategy: Kalshi NO is blocked while the Polymarket-YES branch is true (scanner order)", strategy.decide(P, "BTC", k, p, 300) is None)
    P2 = dict(P, kalshi_no_blocked_by_poly_yes=False)
    o = strategy.decide(P2, "BTC", k, p, 300)
    ok("strategy: with the block off, the same quotes buy Kalshi NO", o and o["side"] == "NO" and abs(o["ask"] - 0.40) < 1e-9)
    # Polymarket spread wide enough that its YES branch is false -> Kalshi NO allowed even with the block on
    o = strategy.decide(P, "BTC", mk(0.60, 0.61), pmk(0.51, 0.55), 300)
    ok("strategy: Kalshi NO trades with the block on when the Polymarket-YES branch is false", o and o["side"] == "NO")
    ok("strategy: asset filter", strategy.decide(dict(P, assets=["ETH"]), "BTC", mk(0.40, 0.41), pmk(0.49, 0.51), 300) is None)
    ok("strategy: needs both markets", strategy.decide(P, "BTC", mk(0.40, 0.41), None, 300) is None)


# ---------------------------------------------------------------- 2. one change only
def test_params():
    C = pm.CHAMPION_V1
    new, e = pm.apply_change(C, {"param": "gap_min", "to": 0.08})
    ok("params: one change accepted", not e and pm.diff_keys(C, new) == ["gap_min"])
    ok("params: unfilled template slot rejected", pm.apply_change(C, {"param": "FILL_ME", "to": "FILL_ME"})[1])
    ok("params: unknown setting rejected", pm.apply_change(C, {"param": "use_rsi", "to": 14})[1])
    ok("params: a change that changes nothing rejected", pm.apply_change(C, {"param": "gap_min", "to": 0.06})[1])
    ok("params: two settings in one change rejected", pm.apply_change(C, {"param": "gap_min", "to": 0.08, "max_ask": 0.5})[1])
    ok("params: asset the scanner cannot compare rejected", pm.apply_change(C, {"param": "assets", "to": ["BTC", "EURUSD"]})[1])
    ok("params: wrong type rejected", pm.apply_change(C, {"param": "gap_min", "to": "big"})[1])
    ok("params: same assets in another order is not a change", pm.apply_change(C, {"param": "assets", "to": list(reversed(C["assets"]))})[1])


# ---------------------------------------------------------------- 3. book maths
def test_book():
    # first row of the scanner's own ledger: Kalshi YES, ask 0.78, $25 risked, WON, pnl_taker 6.67
    ok("book: taker P&L matches the scanner's ledger row (6.67)", abs(bk.taker_pnl("kalshi", 0.78, 25.0, True) - 6.67) < 0.006)
    ok("book: a loss costs the stake plus the fee", bk.taker_pnl("kalshi", 0.50, 100.0, False) < -100.0)
    b = bk.new_book("vX", dict(pm.CHAMPION_V1))
    order = {"side": "YES", "bid": 0.40, "ask": 0.41, "fair_prob": 0.50}
    t1 = bk.try_open(b, 1000.0, 900, "BTC", "K-1", order, 1.0)
    ok("book: first trade risks 2% of $1,000 = $20", t1 and t1["risk_usd"] == 20.0)
    ok("book: one trade per asset per window", bk.try_open(b, 1010.0, 900, "BTC", "K-1", order, 1.0) is None)
    ok("book: entry filter rejects an ask under 7c", bk.try_open(b, 1010.0, 900, "ETH", "K-2", {"side": "YES", "bid": 0.05, "ask": 0.06, "fair_prob": 0.2}, 1.0) is None)
    bk.settle(b, t1, "NO", 2000.0)
    ok("book: cash moves by the taker loss", abs(b["cash"] - (1000 + bk.taker_pnl("kalshi", 0.41, 20.0, False))) < 1e-6)
    for i in range(3):
        t = bk.try_open(b, 3000.0 + i, 1800 + 900 * i, "BTC", f"K-{i}", order, 1.0)
        bk.settle(b, t, "NO", 3000.0 + i)
    ok("book: 4 straight losses start a 60 minute cooldown", b["cooldown_until"] > 3000 and bk.try_open(b, 3100.0, 9000, "BTC", "K-9", order, 1.0) is None)
    ok("book: trading resumes after the cooldown", bk.try_open(b, 3002.0 + 3601, 9900, "BTC", "K-10", order, 1.0) is not None)
    b2 = bk.new_book("vY", dict(pm.CHAMPION_V1))
    t = bk.try_open(b2, 1000.0, 900, "BTC", "K-1", order, 1.0)
    bk.settle(b2, t, None, 5000.0)
    ok("book: a void trade returns the stake and is not counted", b2["cash"] == 1000.0 and b2["n_settled"] == 0 and b2["n_void"] == 1)


# ---------------------------------------------------------------- 4. replay the scanner's real ledger
def ledger_tape(out_dir):
    """Rebuild one quote snapshot per recorded Kalshi CROSS_EXCHANGE_LAG trade.

    The ledger stores Kalshi's bid and ask and Polymarket's midpoint (fair_prob)
    at entry. Polymarket's spread is not stored, so it is set to 1c, or wider
    for NO trades (a NO trade only happened when the Polymarket-YES branch was false).
    """
    rows = [r for r in csv.DictReader(open(os.path.join(ENGINE, "paper_trades.csv")))
            if r["strategy"] == "CROSS_EXCHANGE_LAG" and r["exchange"] == "kalshi" and r["outcome"] in ("WON", "LOST")]
    scans, settle = [], {}
    for r in rows:
        ts = datetime.strptime(r["opened_at"], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).timestamp()
        w = int(r["window_ts"])
        bid, ask, fair = float(r["entry_bid"]), float(r["entry_ask"]), float(r["fair_prob"])
        if r["side"] == "YES":
            k = {"id": r["contract_id"], "yes_bid": bid, "yes_ask": ask, "no_bid": 1 - ask, "no_ask": 1 - bid}
            pmid, half = fair, 0.005
        else:
            k = {"id": r["contract_id"], "no_bid": bid, "no_ask": ask, "yes_bid": 1 - ask, "yes_ask": 1 - bid}
            pmid = 1 - fair
            half = 0.005
            kmid = (k["yes_bid"] + k["yes_ask"]) / 2
            while half < 0.025 and kmid - (pmid + half) >= 0.06:
                half += 0.005
        k["yes_mid"] = (k["yes_bid"] + k["yes_ask"]) / 2
        k["spread"] = k["yes_ask"] - k["yes_bid"]
        k["strike"] = float(r["strike_K"])
        p = {"id": "poly", "yes_bid": pmid - half, "yes_ask": pmid + half, "no_bid": 1 - pmid - half, "no_ask": 1 - pmid + half,
             "yes_mid": pmid, "spread": 2 * half, "strike": None}
        scans.append({"ts": ts, "window_ts": w, "elapsed_sec": int(ts - w), "rows": [{"asset": r["asset"], "kalshi": k, "poly": p}]})
        settle[r["contract_id"]] = r["side"] if r["outcome"] == "WON" else ("NO" if r["side"] == "YES" else "YES")
    scans.sort(key=lambda s: s["ts"])
    tape, sp = os.path.join(out_dir, "ledger_tape.jsonl"), os.path.join(out_dir, "ledger_settlements.json")
    with open(tape, "w") as f:
        for s in scans:
            f.write(json.dumps(s) + "\n")
    json.dump(settle, open(sp, "w"))
    return rows, scans, tape, sp


def test_ledger_replay():
    if not os.path.exists(os.path.join(ENGINE, "paper_trades.csv")):
        ok("ledger replay: SKIPPED, no paper_trades.csv in " + ENGINE, True)
        return
    d = fresh("ledger_replay")
    rows, scans, tape, sp = ledger_tape(d)
    settle = json.load(open(sp))
    # (a) champion logic with the breaker switched off must re-take the recorded trades
    P = dict(pm.CHAMPION_V1, breaker_consec_losses=10 ** 9, breaker_daily_stop_pct=10 ** 9)
    b = bk.new_book("replay", P)
    done = []
    for s in scans:
        r = s["rows"][0]
        o = strategy.decide(P, r["asset"], r["kalshi"], r["poly"], s["elapsed_sec"])
        if o:
            t = bk.try_open(b, s["ts"], s["window_ts"], r["asset"], r["kalshi"]["id"], o, r["kalshi"]["strike"])
            if t:
                done.append(bk.settle(b, t, settle[t["contract_id"]], s["ts"] + 1))
    want = {(r["asset"], int(r["window_ts"]), r["side"]) for r in rows}
    got = {(t["asset"], t["window_ts"], t["side"]) for t in done}
    ok("ledger replay: champion re-takes the scanner's recorded Kalshi lag trades", len(want - got) <= 0.02 * len(want) and not (got - want),
       f"recorded {len(want)}, re-taken {len(got)}, missed {len(want - got)} (ledger rounds prices to 4 places, so a gap of exactly 6c can miss)")
    matched = [t for t in done if (t["asset"], t["window_ts"], t["side"]) in want]
    mine = scoring.summarize(matched, resamples=10)["ret_per_dollar"]
    theirs_rows = [r for r in rows if (r["asset"], int(r["window_ts"]), r["side"]) in got]
    theirs = sum(float(r["pnl_taker"]) / float(r["risk_usd"]) for r in theirs_rows) / len(theirs_rows)
    ok("ledger replay: tournament scoring gives the same return per $1 as the scanner's own pnl_taker", abs(mine - theirs) < 2e-3, f"tournament {mine:+.4f}, scanner {theirs:+.4f}")
    # (b) the whole program end to end on that tape: init, start, run, end
    code, _ = cli(d, "init")
    shutil.copy(os.path.join(ROOT, "lineups", "round_001.json"), os.path.join(d, "lineups", "round_001.json"))
    code, out = cli(d, "start", "--start-ts", str(scans[0]["ts"] - 1))
    ok("ledger replay: shipped round 1 lineup validates and starts", code == 0, out.strip().splitlines()[-1] if out else "")
    T.run_loop(Store(d), sources.TapeSource(tape, sp), 0, quiet=True)
    code, out = cli(d, "end", "--now-ts", str(scans[-1]["ts"] + 20 * 86400))
    rep = json.load(open(os.path.join(d, "reports", "round_001.json")))
    ok("ledger replay: round closes and writes a report plus the next lineup template",
       code == 0 and os.path.exists(os.path.join(d, "lineups", "round_002.json")) and rep["how"] in ("complete", "time_limit"),
       "champion settled %d, challengers %s" % (rep["table"]["v001"]["n"], [rep["table"][v]["n"] for v in ("v002", "v003", "v004", "v005", "v006")]))
    return d


# ---------------------------------------------------------------- 5. the scanner's own fetch code against fake HTTP
class FakeResp:
    def __init__(self, status, payload):
        self.status_code, self._p = status, payload

    def json(self):
        return self._p


class FakeHTTP:
    """Stands in for `requests`. Answers Kalshi and Polymarket URLs from a small script. Never touches the network."""

    def __init__(self, clock, quotes, results, limit_after=None):
        self.clock, self.quotes, self.results, self.limit_after = clock, quotes, results, limit_after
        self.log = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.log.append(url)
        if self.limit_after is not None and len(self.log) > self.limit_after:
            return FakeResp(429, {})
        w = (int(self.clock()) // 900) * 900
        if url.endswith("/markets"):
            asset = params["series_ticker"][2:-3]
            q = self.quotes(asset, self.clock())
            if not q:
                return FakeResp(200, {"markets": []})
            yb, ya = q["k"]
            return FakeResp(200, {"markets": [{"ticker": f"KX{asset}15M-{w}", "yes_bid_dollars": str(yb), "yes_ask_dollars": str(ya),
                                               "no_bid_dollars": str(round(1 - ya, 4)), "no_ask_dollars": str(round(1 - yb, 4)),
                                               "floor_strike": 100.0, "close_time": "x", "volume_fp": "1000"}]})
        if "/markets/slug/" in url:
            slug = url.rsplit("/", 1)[1]
            return FakeResp(200, {"closed": False, "clobTokenIds": json.dumps([slug + "|up", slug + "|down"]), "endDate": "x", "volumeNum": 100})
        if url.endswith("/book"):
            slug, side = params["token_id"].split("|")
            asset = {"xau": "GOLD", "xag": "SILVER"}.get(slug.split("-")[0], slug.split("-")[0].upper())
            yb, ya = self.quotes(asset, self.clock())["p"]
            if side == "up":
                return FakeResp(200, {"bids": [{"price": str(yb - 0.01)}, {"price": str(yb)}], "asks": [{"price": str(ya + 0.01)}, {"price": str(ya)}]})
            return FakeResp(200, {"bids": [{"price": str(round(1 - ya, 4))}], "asks": [{"price": str(round(1 - yb, 4))}]})
        if "/markets/KX" in url:
            tick = url.rsplit("/", 1)[1]
            return FakeResp(200, {"market": {"result": self.results.get(tick, "")}})
        return FakeResp(404, {})


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_mock_fetch():
    if not os.path.exists(os.path.join(ENGINE, "paper_15m_scanner.py")):
        ok("mock fetch: SKIPPED, no scanner in " + ENGINE, True)
        return
    d = fresh("mock_fetch")
    cli(d, "init")
    shutil.copy(os.path.join(ROOT, "lineups", "round_001.json"), os.path.join(d, "lineups", "round_001.json"))
    w0 = 1_800_000_000 // 900 * 900
    clock = Clock(w0 + 70)
    cli(d, "start", "--start-ts", str(w0))

    def quotes(asset, now):
        if asset == "BTC":     # 7c gap at 70s: champion, v004, v005, v006 take it; v002 (8c) and v003 (120s) do not
            return {"k": (0.40, 0.41), "p": (0.47, 0.49)}
        if asset == "GOLD":    # 12c gap, ask 0.60: champion, v002, v006 now; v003 once 120s has passed; not v004 (ask) or v005 (crypto)
            return {"k": (0.59, 0.60), "p": (0.71, 0.73)}
        if asset == "ETH":     # Kalshi rich: only v006 (NO side unblocked) trades
            return {"k": (0.60, 0.61), "p": (0.49, 0.51)}
        return {"k": (0.50, 0.51), "p": (0.50, 0.52)}  # no gap

    results = {f"KXBTC15M-{w0}": "yes", f"KXGOLD15M-{w0}": "no", f"KXETH15M-{w0}": "no"}
    http = FakeHTTP(clock, quotes, results)
    src = sources.FetchSource(ENGINE, pm.ALLOWED_ASSETS, requests_override=http, clock=clock)
    store = Store(d)

    def sleep(_):
        clock.t += 20

    T.run_loop(store, src, 20, max_scans=4, sleep=sleep, quiet=True)   # scans at 70s, 90s, 110s, 130s
    per_scan = len(http.log) / 4
    ok("mock fetch: one shared set of requests per scan (9 assets x 4 calls = 36), not six sets", per_scan == 36, f"{per_scan:.0f} requests per scan for six versions")
    st = store.read_json(os.path.join(store.round_dir(1), "state.json"))
    opened = {v: sorted((t["asset"], t["side"]) for t in b["open_trades"]) for v, b in st["books"].items()}
    want = {"v001": [("BTC", "YES"), ("GOLD", "YES")], "v002": [("GOLD", "YES")], "v003": [("BTC", "YES"), ("GOLD", "YES")],
            "v004": [("BTC", "YES")], "v005": [("BTC", "YES")], "v006": [("BTC", "YES"), ("ETH", "NO"), ("GOLD", "YES")]}
    ok("mock fetch: each version took exactly the trades its one change implies (through the scanner's real fetch code)", opened == want, json.dumps(opened))
    v3 = {t["asset"]: t["opened_ts"] - w0 for t in st["books"]["v003"]["open_trades"]}
    ok("mock fetch: the 120s challenger entered later than the champion, on the same shared quotes", v3.get("BTC") == 130 and v3.get("GOLD") == 130, str(v3))
    n_before = len(http.log)
    clock.t = w0 + 900 + 60
    T.run_loop(store, src, 20, max_scans=1, sleep=sleep, quiet=True)
    settle_calls = [u for u in http.log[n_before:] if "/markets/KX" in u]
    ok("mock fetch: one settlement lookup per contract, shared by all versions", len(settle_calls) == 3, f"{len(settle_calls)} lookups for 10 open trades")
    trades = store.read_trades(1)
    by = {(t["version_id"], t["asset"]): t["outcome"] for t in trades}
    ok("mock fetch: settlements applied (BTC yes -> YES buyers won, GOLD no -> YES buyers lost, ETH no -> NO buyer won)",
       len(trades) == 10 and by[("v001", "BTC")] == "WON" and by[("v001", "GOLD")] == "LOST" and by[("v006", "ETH")] == "WON")
    ok("mock fetch: a tape of the shared quotes was recorded", os.path.getsize(os.path.join(store.round_dir(1), "tape.jsonl")) > 0)
    t = next(x for x in trades if x["version_id"] == "v001" and x["asset"] == "BTC")
    ok("mock fetch: next-scan price check recorded", t["next_scan_ask"] not in ("", None))

    # 429 stops everything
    d2 = fresh("mock_429")
    cli(d2, "init")
    shutil.copy(os.path.join(ROOT, "lineups", "round_001.json"), os.path.join(d2, "lineups", "round_001.json"))
    cli(d2, "start", "--start-ts", str(w0))
    clock2 = Clock(w0 + 70)
    http2 = FakeHTTP(clock2, quotes, results, limit_after=10)
    src2 = sources.FetchSource(ENGINE, pm.ALLOWED_ASSETS, requests_override=http2, clock=clock2)
    buf = io.StringIO()
    with redirect_stdout(buf):
        res = T.run_loop(Store(d2), src2, 20, max_scans=50, sleep=lambda _: None, quiet=True)
    ok("rate limit: a 429 stops the run and no further request is sent", res == "rate_limited" and len(http2.log) == 11, f"{len(http2.log)} requests total, the 11th got the 429")

    # snapshot source: read the scanner's live_snapshot.json, zero quote requests
    d3 = fresh("mock_snapshot")
    eng = os.path.join(d3, "engine")
    os.makedirs(eng)
    shutil.copy(os.path.join(ENGINE, "paper_15m_scanner.py"), eng)
    clock3 = Clock(w0 + 100)
    http3 = FakeHTTP(clock3, quotes, results)
    src3 = sources.SnapshotSource(eng, requests_override=http3, clock=clock3)
    snap = {"updated_at": datetime.fromtimestamp(w0 + 95, timezone.utc).isoformat(), "window_ts": w0, "elapsed_sec": 90,
            "markets": [{"asset": "BTC", "kalshi": mk(0.40, 0.41, f"KXBTC15M-{w0}"), "poly": pmk(0.47, 0.49), "spot": None}]}
    json.dump(snap, open(os.path.join(eng, "live_snapshot.json"), "w"))
    s1, s2 = src3.scan(), src3.scan()
    ok("snapshot source: reads the scanner's live_snapshot.json once per update with zero quote requests",
       s1 and s1["elapsed_sec"] == 90 and s1["rows"][0]["asset"] == "BTC" and s2 is None and len(http3.log) == 0)
    clock3.t = w0 + 1000
    json.dump(dict(snap, updated_at=datetime.fromtimestamp(w0 + 96, timezone.utc).isoformat()), open(os.path.join(eng, "live_snapshot.json"), "w"))
    ok("snapshot source: ignores a stale file (scanner stopped)", src3.scan() is None)


# ---------------------------------------------------------------- 6. crown rules end to end on synthetic tapes
def synth_tape(path, seed, start, windows, good):
    """Made-up quotes with a known truth. `good(gap)` returns the edge a trade has at that gap."""
    rng = random.Random(seed)
    scans, settle = [], {}
    for i in range(windows):
        w = start + 900 * i
        rows = []
        for asset in ("BTC", "ETH", "SOL", "XRP", "DOGE"):
            ask = round(rng.uniform(0.30, 0.60), 2)
            gap = rng.choice([0.065, 0.07, 0.075, 0.09, 0.10, 0.12])
            pmid = ask + gap
            cid = f"KX{asset}15M-{w}"
            rows.append({"asset": asset, "kalshi": mk(round(ask - 0.01, 2), ask, cid), "poly": pmk(pmid - 0.005, pmid + 0.005)})
            settle[cid] = "YES" if rng.random() < min(0.97, max(0.03, ask + good(gap))) else "NO"
        scans.append({"ts": w + 200, "window_ts": w, "elapsed_sec": 200, "rows": rows})
    with open(path, "w") as f:
        for s in scans:
            f.write(json.dumps(s) + "\n")
    sp = path.replace(".jsonl", "_settle.json")
    json.dump(settle, open(sp, "w"))
    return path, sp, scans[-1]["ts"]


def fill_template(d, n, changes):
    p = os.path.join(d, "lineups", f"round_{n:03d}.json")
    lu = json.load(open(p))
    it = iter(changes)
    for c in lu["challengers"]:
        if c["change"]["param"] == "FILL_ME":
            param, to = next(it)
            c["change"] = {"param": param, "to": to}
            c["why"] = "test"
    json.dump(lu, open(p, "w"), indent=2)
    return lu


def test_crown_rules():
    d = fresh("crown")
    store = Store(d)
    cli(d, "init")
    shutil.copy(os.path.join(ROOT, "lineups", "round_001.json"), os.path.join(d, "lineups", "round_001.json"))
    t0 = 1_800_000_000 // 900 * 900
    # Truth for round 1: gaps under 8c are slightly bad (-3 points of win chance), gaps of 8c or more are good (+15). So v002 really is better.
    tape, sp, last = synth_tape(os.path.join(d, "r1.jsonl"), 1, t0, 320, lambda g: 0.15 if g >= 0.08 else -0.03)
    start_ts = t0 + 900 * 20   # start 20 windows in: the first 20 windows must not be scored
    cli(d, "start", "--start-ts", str(start_ts))
    code, out = cli(d, "end", "--now-ts", str(start_ts + 3600))
    ok("crown: a round cannot be closed early with too few trades", code != 0 and "not finished" in out)
    T.run_loop(store, sources.TapeSource(tape, sp), 0, quiet=True)
    trades = store.read_trades(1)
    ok("rule 1: nothing opened before the round start is traded or scored", min(float(t["opened_ts"]) for t in trades) >= start_ts,
       f"{len(trades)} trades, earliest {min(float(t['opened_ts']) for t in trades) - start_ts:+.0f}s after start")
    log_before = open(os.path.join(d, "log", "rounds.jsonl")).read()
    ver_before = open(os.path.join(d, "log", "versions.jsonl")).read()
    code, out = cli(d, "end", "--now-ts", str(last + 3600))
    r1 = json.load(open(os.path.join(d, "reports", "round_001.json")))
    row = r1["table"]["v002"]
    ok("crown: the truly better challenger takes the crown", r1["champion_after"] == "v002" and row["passes_crown_test"],
       f"v002 vs champion {row['vs_champion']['diff']:+.3f} per $1 at {100 * row['vs_champion']['confidence']:.1f}% confidence, n={row['n']}")
    ok("crown: challengers that are not better do not pass", not any(r1["table"][v]["passes_crown_test"] for v in ("v003", "v005")),
       "v003 diff %+.3f, v005 diff %+.3f" % (r1["table"]["v003"]["vs_champion"]["diff"], r1["table"]["v005"]["vs_champion"]["diff"]))
    crown = store.crown()
    ok("crown: next round is a confirmation round with the old champion kept on file", crown["mode"] == "confirmation" and crown["former_champion"]["id"] == "v001")
    lu = json.load(open(os.path.join(d, "lineups", "round_002.json")))
    ok("template: slot 1 is the former champion as a rematch, four slots left blank with fresh ids",
       lu["challengers"][0]["id"] == "v001" and lu["challengers"][0].get("rematch") and lu["challengers"][0]["change"] == {"param": "gap_min", "to": 0.06}
       and [c["id"] for c in lu["challengers"][1:]] == ["v007", "v008", "v009", "v010"] and all(c["change"]["param"] == "FILL_ME" for c in lu["challengers"][1:]))
    code, out = cli(d, "validate")
    ok("template: an unfilled template does not validate", code != 0 and "not filled in" in out)
    # try to sneak in a second change by editing the champion block
    bad = json.load(open(os.path.join(d, "lineups", "round_002.json")))
    bad["champion"]["params"]["max_ask"] = 0.5
    json.dump(bad, open(os.path.join(d, "lineups", "round_002.json"), "w"))
    code, out = cli(d, "validate")
    ok("template: editing the champion block is refused", code != 0 and "does not match the current champion" in out)
    json.dump(lu, open(os.path.join(d, "lineups", "round_002.json"), "w"))
    fill_template(d, 2, [("max_ask", 0.5), ("elapsed_min_sec", 120), ("gap_min", 0.10), ("gap_min", 0.10)])
    code, out = cli(d, "validate")
    ok("template: two challengers with the same settings are refused", code != 0 and "same settings as another version" in out)
    json.dump(lu, open(os.path.join(d, "lineups", "round_002.json"), "w"))
    fill_template(d, 2, [("max_ask", 0.5), ("elapsed_min_sec", 120), ("gap_min", 0.10), ("max_spread_each", 0.03)])
    code, out = cli(d, "start", "--start-ts", str(last + 7200))
    ok("template: a correctly filled template starts round 2", code == 0)

    # Round 2 truth: same as before, so the new champion (8c gap) should hold against the old one.
    t1 = (int(last) // 900 + 20) * 900
    tape2, sp2, last2 = synth_tape(os.path.join(d, "r2.jsonl"), 2, t1, 460, lambda g: 0.15 if g >= 0.08 else -0.03)
    T.run_loop(store, sources.TapeSource(tape2, sp2), 0, quiet=True)
    code, out = cli(d, "end", "--now-ts", str(last2 + 3600))
    r2 = json.load(open(os.path.join(d, "reports", "round_002.json")))
    ok("confirmation: new champion holds and is confirmed", code == 0 and r2["champion_after"] == "v002" and store.crown()["mode"] == "normal",
       "v002 %+.3f vs former champion v001 %+.3f" % (r2["table"]["v002"]["ret_per_dollar"], r2["table"]["v001"]["ret_per_dollar"]))
    ok("confirmation: no crown is handed out during a confirmation round", r2["champion_before"] == r2["champion_after"])
    ok("log: earlier log lines are untouched, new ones only appended",
       open(os.path.join(d, "log", "rounds.jsonl")).read().startswith(log_before) and open(os.path.join(d, "log", "versions.jsonl")).read().startswith(ver_before))
    vers = store.versions()
    ok("log: every version ever entered is on file", len(vers) == 1 + 5 + 5 and len({v["params_hash"] for v in vers}) == 10,
       f"{len(vers)} entries, {len({v['params_hash'] for v in vers})} distinct settings (v001 appears twice: champion and rematch)")
    lu3 = json.load(open(os.path.join(d, "lineups", "round_003.json")))
    fill_template(d, 3, [("gap_min", 0.06), ("max_ask", 0.5), ("elapsed_min_sec", 180), ("elapsed_max_sec", 600), ("risk_pct", 0.01)])
    code, out = cli(d, "validate")
    ok("log: re-entering settings that were already tried under a new id is refused", code != 0 and "already tried" in out)

    # Second tournament: the challenger wins round 1 by luck of the draw, then flops. The old champion must get the crown back.
    d2 = fresh("crown_restore")
    s2 = Store(d2)
    cli(d2, "init")
    shutil.copy(os.path.join(ROOT, "lineups", "round_001.json"), os.path.join(d2, "lineups", "round_001.json"))
    tape, sp, last = synth_tape(os.path.join(d2, "r1.jsonl"), 3, t0, 320, lambda g: 0.15 if g >= 0.08 else -0.03)
    cli(d2, "start", "--start-ts", str(t0))
    T.run_loop(s2, sources.TapeSource(tape, sp), 0, quiet=True)
    cli(d2, "end", "--now-ts", str(last + 3600))
    ok("restore: challenger takes the crown in round 1", s2.crown()["champion"]["id"] == "v002")
    fill_template(d2, 2, [("max_ask", 0.5), ("elapsed_min_sec", 120), ("gap_min", 0.10), ("max_spread_each", 0.03)])
    cli(d2, "start", "--start-ts", str(last + 7200))
    # Round 2 truth flips: small gaps are now the good ones.
    tape2, sp2, last2 = synth_tape(os.path.join(d2, "r2.jsonl"), 4, t1, 900, lambda g: -0.06 if g >= 0.08 else 0.15)
    T.run_loop(s2, sources.TapeSource(tape2, sp2), 0, quiet=True)
    code, out = cli(d2, "end", "--now-ts", str(last2 + 3600))
    if code != 0:
        print(out)
    r2 = json.load(open(os.path.join(d2, "reports", "round_002.json")))
    ok("restore: the new champion fails its confirmation round and the old champion is restored",
       s2.crown()["champion"]["id"] == "v001" and s2.crown()["mode"] == "normal",
       "v002 %+.3f vs v001 %+.3f" % (r2["table"]["v002"]["ret_per_dollar"], r2["table"]["v001"]["ret_per_dollar"]))

    # No real difference at all: nobody should be crowned.
    d3 = fresh("crown_null")
    s3 = Store(d3)
    cli(d3, "init")
    shutil.copy(os.path.join(ROOT, "lineups", "round_001.json"), os.path.join(d3, "lineups", "round_001.json"))
    tape, sp, last = synth_tape(os.path.join(d3, "r1.jsonl"), 5, t0, 320, lambda g: 0.05)
    cli(d3, "start", "--start-ts", str(t0))
    T.run_loop(s3, sources.TapeSource(tape, sp), 0, quiet=True)
    cli(d3, "end", "--now-ts", str(last + 3600))
    r = json.load(open(os.path.join(d3, "reports", "round_001.json")))
    ok("null: when no version is truly better, the champion stays", r["champion_after"] == "v001",
       "best challenger diff %+.3f" % max(r["table"][v]["vs_champion"]["diff"] for v in ("v002", "v003", "v004", "v005", "v006")))


def test_no_keys_no_orders():
    bad = []
    for base, _, files in os.walk(ROOT):
        if "tests" in base or "__pycache__" in base:
            continue
        for fn in files:
            if fn.endswith(".py"):
                src = open(os.path.join(base, fn)).read()
                for word in ("requests.post", ".post(", "kalshi_auth", "private_key", "API_KEY", "portfolio/orders", "import requests"):
                    if word in src:
                        bad.append((fn, word))
    ok("safety: tournament code has no order call, no key handling and no HTTP library of its own", not bad, str(bad))


if __name__ == "__main__":
    print(f"engine dir: {ENGINE}\noutput dir: {OUT}\n")
    test_strategy()
    test_params()
    test_book()
    test_ledger_replay()
    test_mock_fetch()
    test_crown_rules()
    test_no_keys_no_orders()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)
