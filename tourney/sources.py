"""Where quotes and settlements come from. Three sources, one shape.

snapshot : read 15m_engine/live_snapshot.json, which the scanner already writes
           every cycle. Zero extra quote requests. The scanner must be running.
fetch    : call the scanner's own fetch_kalshi_market / fetch_polymarket_market
           once per asset per scan. One set of calls feeds all six versions.
tape     : replay a recorded tape file. No network at all. Used for tests.

All network calls go through the scanner's functions (read-only public
endpoints, no keys). A 429 from any endpoint stops the run.
"""
import importlib.util
import json
import os
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple


class RateLimited(Exception):
    pass


class _RequestsGuard:
    """Wraps the scanner's `requests` so the runner can see a 429 and count calls."""

    def __init__(self, real):
        self._real = real
        self.calls = 0
        self.rate_limited_url: Optional[str] = None

    def get(self, url, *args, **kwargs):
        if self.rate_limited_url:
            raise RateLimited(self.rate_limited_url)  # no more requests after a 429
        self.calls += 1
        r = self._real.get(url, *args, **kwargs)
        if getattr(r, "status_code", 200) == 429:
            self.rate_limited_url = url
        return r


def load_scanner(engine_dir: str, requests_override=None):
    """Import paper_15m_scanner.py from the engine folder without running it."""
    path = os.path.join(engine_dir, "paper_15m_scanner.py")
    if not os.path.exists(path):
        raise FileNotFoundError(f"scanner not found at {path}")
    spec = importlib.util.spec_from_file_location("paper_15m_scanner_for_tournament", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    guard = _RequestsGuard(requests_override if requests_override is not None else mod.requests)
    mod.requests = guard
    return mod, guard


class Settler:
    """One settlement lookup per contract, shared by all versions, retried at most every 30s."""

    def __init__(self, scanner, guard, retry_sec: int = 30):
        self.scanner, self.guard, self.retry_sec = scanner, guard, retry_sec
        self.cache: Dict[str, str] = {}
        self.last_try: Dict[str, float] = {}

    def result(self, contract_id: str, now: float) -> Optional[str]:
        if contract_id in self.cache:
            return self.cache[contract_id]
        if now - self.last_try.get(contract_id, 0.0) < self.retry_sec:
            return None
        self.last_try[contract_id] = now
        # PaperEngine._query_settlement never touches self, so it can be called without building an engine.
        res = self.scanner.PaperEngine._query_settlement(None, "kalshi", contract_id)
        if self.guard.rate_limited_url:
            raise RateLimited(self.guard.rate_limited_url)
        if res in ("YES", "NO"):
            self.cache[contract_id] = res
        return res


class FetchSource:
    name = "fetch"

    def __init__(self, engine_dir: str, assets: List[str], requests_override=None, clock: Callable[[], float] = time.time):
        self.scanner, self.guard = load_scanner(engine_dir, requests_override)
        self.assets = assets
        self.clock = clock
        self.settler = Settler(self.scanner, self.guard)
        self.universe = {i["asset"]: i for i in self.scanner.ASSET_UNIVERSE}

    def scan(self) -> Optional[Dict[str, Any]]:
        now = self.clock()
        window_ts = (int(now) // 900) * 900
        rows = []
        for asset in self.assets:
            item = self.universe.get(asset)
            if not item or not item.get("kalshi") or not item.get("poly"):
                continue
            k = self.scanner.fetch_kalshi_market(item["kalshi"])
            p = self.scanner.fetch_polymarket_market(item["poly"], window_ts)
            if self.guard.rate_limited_url:
                raise RateLimited(self.guard.rate_limited_url)
            rows.append({"asset": asset, "kalshi": k, "poly": p})
        return {"ts": now, "window_ts": window_ts, "elapsed_sec": int(now) - window_ts, "rows": rows}

    def settlement(self, contract_id: str, now: float) -> Optional[str]:
        return self.settler.result(contract_id, now)


class SnapshotSource:
    name = "snapshot"

    def __init__(self, engine_dir: str, requests_override=None, clock: Callable[[], float] = time.time, max_age_sec: int = 90):
        self.path = os.path.join(engine_dir, "live_snapshot.json")
        self.scanner, self.guard = load_scanner(engine_dir, requests_override)
        self.settler = Settler(self.scanner, self.guard)
        self.clock = clock
        self.max_age_sec = max_age_sec
        self.last_updated: Optional[str] = None

    def scan(self) -> Optional[Dict[str, Any]]:
        try:
            with open(self.path, "r") as f:
                snap = json.load(f)
        except (OSError, ValueError):
            return None  # missing, or caught mid-write
        upd = snap.get("updated_at")
        if not upd or upd == self.last_updated:
            return None
        ts = datetime.fromisoformat(upd).timestamp()
        if self.clock() - ts > self.max_age_sec:
            return None  # the scanner is not running, or stalled
        self.last_updated = upd
        rows = [{"asset": m["asset"], "kalshi": m.get("kalshi"), "poly": m.get("poly")} for m in snap.get("markets", [])]
        # elapsed_sec in the file is what the scanner used for its own decisions that cycle.
        return {"ts": ts, "window_ts": int(snap["window_ts"]), "elapsed_sec": int(snap["elapsed_sec"]), "rows": rows}

    def settlement(self, contract_id: str, now: float) -> Optional[str]:
        return self.settler.result(contract_id, now)


class TapeSource:
    """Replays tape.jsonl plus a {contract_id: "YES"|"NO"} settlements file. No network."""
    name = "tape"

    def __init__(self, tape_path: str, settlements_path: str):
        with open(tape_path) as f:
            self.scans = [json.loads(line) for line in f if line.strip()]
        self.scans.sort(key=lambda s: s["ts"])
        with open(settlements_path) as f:
            self.settlements = json.load(f)
        self.i = 0
        self.now = self.scans[0]["ts"] if self.scans else 0.0

    def clock(self) -> float:
        return self.now

    def exhausted(self) -> bool:
        return self.i >= len(self.scans)

    def scan(self) -> Optional[Dict[str, Any]]:
        if self.exhausted():
            return None
        s = self.scans[self.i]
        self.i += 1
        self.now = s["ts"]
        return s

    def settlement(self, contract_id: str, now: float) -> Optional[str]:
        return self.settlements.get(contract_id)


def compact_row(row: Dict[str, Any]) -> Dict[str, Any]:
    def q(m):
        if not m:
            return None
        return {k: m.get(k) for k in ("id", "yes_bid", "yes_ask", "no_bid", "no_ask", "yes_mid", "spread", "strike")}
    return {"asset": row["asset"], "kalshi": q(row.get("kalshi")), "poly": q(row.get("poly"))}
