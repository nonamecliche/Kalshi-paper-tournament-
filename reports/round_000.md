# Round zero: the scanner's existing paper ledger, scored with the tournament's scoring code

- Source: `15m_engine/paper_trades.csv`. 3135 rows, 3112 settled (WON or LOST), 23 void. Opened 2026-11-24 21:55:05 UTC to 2026-11-29 21:37:08 UTC.
- This is NOT a tournament round. These trades were seen before any challenger was designed, and the five first challengers were picked while looking at them. Nothing here can win a crown.
- All numbers are paper fills at the quoted ask, any size, no queue, no slippage. Real results will be worse.

## Fees: already in the scanner's taker numbers
Recomputed all 3112 taker results from entry price, stake and outcome with the tournament's own formula (Kalshi fee = 0.07 x price x (1 - price) per contract). Mismatches beyond a rounding cent: 0. So `pnl_taker` already includes the Kalshi taker fee and the tournament uses the same formula. `pnl_maker` has no fee and assumes every order placed 1c above the bid gets filled.

## Every strategy, taker fills
| Strategy | Exchange | Settled | 15-min windows | Win rate | Return per $1 | 95% range | Maker as the scanner counts it |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SYNTHETIC_ARB | polymarket | 1035 | 203 | 42.8% | -0.012 | -0.112 to +0.088 | +0.029 |
| SYNTHETIC_ARB | kalshi | 1034 | 202 | 57.0% | +0.087 | +0.012 to +0.166 | +0.125 |
| CROSS_EXCHANGE_LAG | kalshi | 439 | 105 | 57.2% | +0.305 | +0.101 to +0.504 | +0.349 |
| CROSS_EXCHANGE_LAG | polymarket | 287 | 66 | 41.8% | +0.032 | -0.204 to +0.282 | +0.074 |
| SPIKE_FADE_15M | kalshi | 139 | 54 | 13.7% | -0.155 | -0.712 to +0.571 | -0.089 |
| SPIKE_FADE_15M | polymarket | 94 | 39 | 16.0% | +0.159 | -0.737 to +1.362 | +0.329 |
| LATE_LOCK_T12 | kalshi | 33 | 31 | 97.0% | +0.076 | +0.003 to +0.116 | +0.086 |
| T0_BB_FADE | kalshi | 17 | 14 | 58.8% | +0.168 | -0.313 to +0.629 | +0.218 |
| FX_MOMENTUM_15M | kalshi | 16 | 16 | 68.8% | -0.026 | -0.383 to +0.294 | +0.018 |
| LATE_LOCK_T12 | polymarket | 11 | 11 | 90.9% | +0.023 | -0.185 to +0.135 | +0.031 |
| T0_BB_FADE | polymarket | 7 | 6 | 28.6% | -0.427 | -1.014 to +0.208 | -0.413 |

The 95% range resamples whole 15-minute windows, because trades in the same window win and lose together. A range that includes zero means the result could be nothing.

## First champion: CROSS_EXCHANGE_LAG on Kalshi
- 439 settled trades in 105 windows, 57.2% wins, average entry ask 0.457.
- Return per $1 risked, taker, fees in: **+0.305** (95% range +0.104 to +0.503).
- One trade's return swings a lot: standard deviation 1.56 per $1. Standard error of the average is 0.075 if trades were independent and 0.101 once you group by window (trades in a window move together).
- Trades per day: {'2026-11-24': 34, '2026-11-25': 159, '2026-11-26': 55, '2026-11-27': 5, '2026-11-28': 45, '2026-11-29': 141}. Sides: {'YES': 414, 'NO': 25}.
- Same strategy on Polymarket: +0.032 per $1, so the result is one-sided.

### Design-only preview of the five first challengers
Each row filters the champion's recorded entries by the challenger's one change. It is in-sample and it is not how a live challenger behaves (a stricter version can still enter later in the same window at a different price). It shows why each change was picked, nothing more.

| Challenger | Change | Recorded trades it keeps | Win rate | Return per $1 |
| --- | --- | --- | --- | --- |
| v002 | gap_min 0.06 -> 0.08 | 274 of 439 | 61.3% | +0.527 |
| v003 | elapsed_min_sec 60 -> 120 | 355 of 439 | 57.7% | +0.377 |
| v004 | max_ask 0.80 -> 0.50 | 252 of 439 | 47.6% | +0.462 |
| v005 | assets: all 9 -> the 5 crypto | 377 of 439 | 56.8% | +0.266 |
| v006 | kalshi_no_blocked_by_poly_yes true -> false | cannot be previewed: it adds trades the scanner never took | n/a | n/a |

## SYNTHETIC_ARB: labelled risk-free, it is not
- 1039 arb windows: 1030 with both legs, 9 with only one leg. **532 of 1039 lost money** (526 of the 1030 two-leg ones).

**Finding (from the code and confirmed in the ledger): the two legs are not the same size.** `open_paper_trade()` gives each leg its own dollar stake and buys `risk_usd / ask` contracts. A real lock needs the same NUMBER of contracts on both sides. Equal dollars means the cheap leg holds many more contracts than the expensive leg.
- Only 15 of 1030 pairs had matching contract counts (within 2%).
- Example from the ledger (GOLD, window 1795638600): kalshi YES at 0.079 with $250.00 = 3165 contracts, against polymarket NO at 0.880 with $144.41 = 164 contracts. Result: -246.72.
- When the expensive (more likely) leg won: 672 pairs, average -32.75 per pair. When the cheap leg won: 343 pairs, average +106.38 per pair.
- So it is not an arb. It is a large bet on the cheap side with a small hedge. It loses a little most of the time and wins big sometimes. The positive total comes from the cheap side winning more often than its price said, in this sample.
- Check: resizing every pair to equal contracts (the smaller leg's count) turns 526 losing pairs into 8, and the total into +10,112 paper dollars at the ledger's stakes.

**Finding: the two exchanges do not always settle the same way.** In 15 of 1030 two-leg pairs both legs settled on the same side (7 both won, 8 both lost). That cannot happen if YES on one exchange and NO on the other were true opposites. Those 8 are the losses that stay even with equal contracts.

**Guess (not verified):** the cause is different settlement references. The scanner's own comment mentions a "CF Benchmarks vs Chainlink basis trap", and its strike check only runs when a spot price is available and compares against a third source. I did not check either exchange's settlement rules for these markets.

**Finding:** 9 windows got only one leg. In the code the two legs are opened by two separate calls, and each can be refused on its own (spread over 6c, ask outside 7c to 93c, or not enough paper cash on that exchange), so the pair is not atomic.

