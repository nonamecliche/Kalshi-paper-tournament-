"""Files on disk. Logs are append-only. Nothing here ever deletes or rewrites a log line."""
import csv
import json
import os
import time
from typing import Any, Dict, List, Optional

TRADE_COLS = [
    "round", "version_id", "trade_id", "opened_ts", "opened_at", "closed_ts", "closed_at", "window_ts",
    "exchange", "asset", "contract_id", "side", "entry_bid", "entry_ask", "maker_px", "fair_prob",
    "strike_K", "risk_usd", "outcome", "pnl_taker", "pnl_maker_assumed", "next_scan_ask",
]


class Store:
    def __init__(self, home: str):
        self.home = home
        for d in ("state", "log", "lineups", "reports", "data"):
            os.makedirs(os.path.join(home, d), exist_ok=True)

    def p(self, *parts: str) -> str:
        return os.path.join(self.home, *parts)

    # ---- small json helpers
    def read_json(self, path: str, default=None):
        if not os.path.exists(path):
            return default
        with open(path) as f:
            return json.load(f)

    def write_json(self, path: str, obj: Any):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f, indent=2)
        os.replace(tmp, path)

    def append_jsonl(self, path: str, obj: Dict[str, Any]):
        with open(path, "a") as f:
            f.write(json.dumps(obj, sort_keys=True) + "\n")

    def read_jsonl(self, path: str) -> List[Dict[str, Any]]:
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f if line.strip()]

    # ---- tournament state
    def crown(self) -> Optional[Dict[str, Any]]:
        return self.read_json(self.p("state", "crown.json"))

    def save_crown(self, crown: Dict[str, Any]):
        self.write_json(self.p("state", "crown.json"), crown)

    def versions(self) -> List[Dict[str, Any]]:
        return self.read_jsonl(self.p("log", "versions.jsonl"))

    def log_version(self, entry: Dict[str, Any]):
        self.append_jsonl(self.p("log", "versions.jsonl"), entry)

    def log_round(self, entry: Dict[str, Any]):
        entry = dict(entry, logged_at=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()))
        self.append_jsonl(self.p("log", "rounds.jsonl"), entry)

    def rounds(self) -> List[Dict[str, Any]]:
        return self.read_jsonl(self.p("log", "rounds.jsonl"))

    # ---- per round
    def round_dir(self, n: int) -> str:
        d = self.p("data", f"round_{n:03d}")
        os.makedirs(d, exist_ok=True)
        return d

    def lineup_path(self, n: int) -> str:
        return self.p("lineups", f"round_{n:03d}.json")

    def append_trade(self, n: int, trade: Dict[str, Any]):
        path = os.path.join(self.round_dir(n), "trades.csv")
        new = not os.path.exists(path)
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=TRADE_COLS)
            if new:
                w.writeheader()
            w.writerow({k: trade.get(k, "") for k in TRADE_COLS})

    def read_trades(self, n: int) -> List[Dict[str, Any]]:
        path = os.path.join(self.round_dir(n), "trades.csv")
        if not os.path.exists(path):
            return []
        with open(path, newline="") as f:
            return list(csv.DictReader(f))
