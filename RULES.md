# Tournament rules

Fixed on 2026-12-02, before round 1 ran. The numbers live in `tourney/rules.py`. Every report prints a hash of the rules and scoring code, so an edit in the middle of a round shows up.

Change a rule only between rounds, and write down why in `log/rounds.jsonl` (use `end --abandon "reason"` if a round is open). Never change a rule after seeing a result it would flip.

## 1. What plays
- One champion and five challengers trade the same markets from the same quotes at the same moment. Paper only.
- Strategy: CROSS_EXCHANGE_LAG, Kalshi side only. Buy the Kalshi side that is cheap against Polymarket's midpoint, hold to settlement.
- A challenger is the champion with exactly one setting changed. The lineup file cannot express two.
- Each version has its own $1,000 paper bankroll, its own position sizing and its own loss breaker.

## 2. What counts
- Only trades opened after the round's start time. Nothing from before, and nothing from the old ledger. The trades used to come up with a challenger can never score it.
- Only trades that settled WON or LOST. Void trades and trades still open when the round is scored are dropped and listed.

## 3. The metric
- Return per $1 risked: for each trade, taker profit or loss divided by dollars staked, then the plain average over trades. Every trade counts the same, so a version cannot win just by its bankroll growing.
- Taker entry at the quoted ask. Kalshi taker fee included: 0.07 x price x (1 - price) per contract.
- The scanner's `pnl_taker` already includes that same fee. Checked on all 3,112 settled rows in the old ledger, zero mismatches. Nothing was added on top.
- Maker numbers are shown for information and never used. A paper engine cannot know whether a resting order would have filled.

## 4. When a round ends
- The champion needs 300 settled trades and each challenger needs 150.
- If that has not happened after 14 days, the round can be closed anyway. A version under its minimum cannot take the crown.
- `end --abandon "reason"` closes a round early with no crown change. For bugs and broken feeds only. It is logged.

Why 300 and 150 (an estimate, not a proof):
- In the old ledger one champion trade swings by about 1.56 per $1 (standard deviation). Trades in the same 15-minute window win and lose together, so 439 trades behaved like roughly 240 independent ones.
- That puts the uncertainty on the champion's own average at about 0.10 per $1 with 439 trades, and about 0.12 with 300.
- A challenger that only filters the champion's trades shares most of them, so the difference between the two is tighter: roughly 0.08 to 0.10.
- So a round this size can see differences of around 0.2 per $1 and cannot see small ones. Seeing 0.05 would take thousands of trades.
- The old ledger averaged about 88 champion trades a day, very uneven (5 one day, 159 another). Expect a round to take roughly 4 to 8 days. That is a guess.

## 5. Taking the crown
A challenger takes the crown only if all four are true:
1. It and the champion both reached their minimums.
2. It beat the champion by at least +0.10 per $1 risked.
3. The lead holds in at least 99% of 10,000 paired resamples. Paired means whole 15-minute windows are resampled and both versions are scored on the same resampled windows, so a lucky stretch of markets helps both equally.
4. Its own return is above zero.

If more than one passes, the biggest lead wins.

Why these numbers:
- 99% and not 95% because five challengers are tested each round. Five tries at 95% gives about a 1 in 4 chance of a false winner. At 99% it is about 1 in 20.
- +0.10 because a tiny lead can pass a confidence test and still be worth nothing after real fills.

## 6. The new champion has to hold
- The round after a crown change is a confirmation round. The old champion runs again as challenger 1.
- The new champion keeps the crown only if it reaches its minimum, its return is above zero, and it is at least as good as the old champion in that round.
- Otherwise the old champion is restored.
- No new crown is handed out during a confirmation round. A challenger that passes the test there is marked "carry forward" and can be entered again.

## 7. The log
- `log/versions.jsonl`: every version ever entered, with its full settings. Append only.
- `log/rounds.jsonl`: every round start, result and abandonment. Append only.
- Nothing is deleted or rewritten. A bad round stays in the log.
- Settings that were already tried cannot be entered again under a new id (except a rematch or a carry forward).
- Every report shows the luck counter: how many versions and challenger tests there have been, and the chance that at least one passed by luck alone.

## 8. Where the tournament differs from the scanner, on purpose
- Paper cash moves by the taker result. The scanner credits cash with the maker result, which assumes every order fills for free.
- The loss breaker looks only at that version's own trades. In the scanner it is shared across strategies and both exchanges.
- When checking whether the Kalshi NO side is blocked by the scanner's Polymarket YES branch, the scanner's fixed 6c and 80c are used, not the version's own numbers. Otherwise changing the gap would also change the blocking, which is two changes.

## 9. What no rule here can fix
Paper fills. See the README. A champion that wins every round on paper has still not shown it can make money.
