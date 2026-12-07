# Kalshi paper trading tournament

A "survival of the fittest" harness for testing a trading idea without fooling yourself. One champion and five challengers paper trade the same Kalshi 15-minute markets at the same time. Each challenger is the champion with exactly one setting changed. After enough trades, the scoring code decides whether a challenger takes the crown. The rules were written before round 1 and are in `RULES.md`.

Paper only. It never places an order, has no order code, and needs no account or key. It reads public prices only.

## Status
- Offline tests pass (48). Run them with `python tests/test_offline.py`, no network needed.
- The live loop has not been run against Kalshi or Polymarket yet. There are no tournament results. Nothing here is a claim that the strategy makes money.
- `reports/round_000.md` scores an older paper ledger with the same scoring code. It is in-sample and cannot win a crown.

## Setup
The tournament reads quotes from a separate 15-minute market scanner (`15m_engine`) that is not part of this repo. Without it you can read the code and run the offline tests, which use replays and fake responses. To run a live round, put this folder next to the scanner:

```
kalshi-bot/
  15m_engine/      (the scanner, not included)
  tournament/      (this repo)
```

Python 3 (tested on 3.12). No extra packages beyond what the scanner needs.

## Run a round
```
python tournament.py init        # once. Sets v001 as champion.
python tournament.py validate    # checks lineups/round_001.json
python tournament.py start       # starts round 1. Only trades after this moment count.
python tournament.py run         # leave it running
python tournament.py status      # trade counts so far
python tournament.py end         # scores the round, writes the report and the next lineup
```
Then open `reports/round_001.md`, fill in `lineups/round_002.json`, and repeat from `validate`.

You can stop `run` and start it again. It picks up where it was.

## Where prices come from
`run` has two live modes. All six versions share the same quotes in both.

- `--source snapshot` (default). Reads `15m_engine/live_snapshot.json`, which your scanner writes every scan. Your scanner has to be running. The tournament adds zero price requests. It only asks Kalshi for the result of each contract it traded, once per contract.
- `--source fetch`. Calls your scanner's own fetch functions itself, once per asset per scan. About 36 requests per scan for 9 assets, the same for six versions as for one. Do not run this and the scanner together, that doubles your requests.

If any request comes back 429 (rate limited), the tournament stops right away and tells you. It does not retry.

`--engine-dir PATH` if the scanner is somewhere else.

## Files
| File | What it is |
| --- | --- |
| `tournament.py` | The program. Commands above. |
| `RULES.md` | The scoring rules in plain English. |
| `AGENTS.md` | Instructions for your coding agent (Antigravity, Gemini). Point it at this file. |
| `tourney/rules.py` | The rule numbers. |
| `tourney/params.py` | The champion's settings and the list of settings a challenger may change. |
| `tourney/strategy.py` | The CROSS_EXCHANGE_LAG entry logic, copied from your scanner as one function. |
| `tourney/book.py` | Paper bankroll, sizing, fees, loss breaker for one version. |
| `tourney/scoring.py` | Return per $1, the paired comparison, the crown test. |
| `tourney/sources.py` | The three price sources and the 429 stop. |
| `tourney/store.py`, `tourney/report.py` | Logs, state, report writing. |
| `lineups/round_001.json` | Round 1: champion and five challengers. |
| `reports/round_000.md` | Your old ledger scored with this scoring code. Read this first. |
| `tests/test_offline.py` | Offline tests. No network. `python tests/test_offline.py` |

Created as you run: `state/crown.json` (who is champion), `log/` (append-only history), `data/round_NNN/` (trades, state, a recording of the quotes), more `reports/` and `lineups/`.

## Round 1 lineup
Champion v001 is CROSS_EXCHANGE_LAG on Kalshi with your scanner's numbers: 6c gap, ask 80c or less, 60 to 720 seconds into the window, both spreads 5c or less, all nine assets.

| Id | One change | Why |
| --- | --- | --- |
| v002 | gap 6c to 8c | Small gaps made nothing in the old ledger |
| v003 | start at 120s, not 60s | The first two minutes were flat |
| v004 | ask 50c or less, not 80c | Cheaper entries earned more per dollar |
| v005 | crypto only | Tests whether gold, silver, oil, gas matter |
| v006 | let Kalshi NO trade | The scanner's branch order blocks it, so 414 of 439 old trades were YES |

These five were picked while looking at the old ledger. That is exactly why the old ledger cannot score them. Round 1 does.

## The rules, short
- Only trades opened after the round started count.
- Round ends at 300 settled trades for the champion and 150 for each challenger, or after 14 days.
- Score is return per $1 risked, taker, Kalshi fee included.
- A challenger needs to beat the champion by +0.10 per $1 and hold that lead in 99% of paired resamples on the same windows.
- A new champion must hold in the next round against the old one, or the old one comes back.
- Everything is logged. Nothing is deleted. The count of versions tried is on every report.

## What paper fills do not capture
This is the big one. Every number here assumes you bought at the ask you saw. Real trading is worse in three ways.

- Fill size. The paper trade buys $20 to $150 of contracts at the best ask. The best ask may have only a few contracts on it. The rest would fill higher or not at all. The scanner does not read how many contracts are offered.
- Queue position. A maker order sits behind everyone already at that price. It may never fill, and it fills most easily when the price is moving against you. This is why the tournament ignores maker numbers.
- Slippage. The scanner polls every 20 seconds. The price you saw can be gone by the time an order arrives. This strategy buys a price that looks stale against another exchange, so it is exactly the kind of price most likely to be gone.

The trades file has a `next_scan_ask` column: the ask for the same side on the next scan. If the ask usually jumped up right after entry, the edge was probably never fillable. Check it before believing a result.

One more: the old result on Kalshi was +0.31 per $1 while the same strategy on Polymarket was about flat. A real lag edge would not obviously be that one-sided. Treat +0.31 as unproven.

## What has been tested
Offline only. The scoring ran on a real paper ledger, the six versions ran through replays and fake HTTP responses, and the crown rules ran on made-up data with a known answer. The live loop has NOT been run against Kalshi or Polymarket.
