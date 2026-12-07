# Instructions for the coding agent

You are working in a paper trading tournament. Read `RULES.md` before you change anything.

These rules exist because a model that designs a strategy, tests it and reports on it will tend to find that it worked. The setup takes the grading away from you.

## 1. The bar is set before the result
- The pass mark for a round is in `RULES.md` and `tourney/rules.py`. It was fixed before round 1.
- Do not edit `tourney/rules.py`, `tourney/scoring.py`, `tourney/book.py` or `tourney/strategy.py` while a round is open.
- Do not propose a rule change in the same conversation where you saw a result it would change. If a rule looks wrong, say so, and let the owner decide between rounds.
- When you propose a challenger, write the reason in the lineup's `why` field before the round starts. One sentence on what you expect and why.

## 2. You do not grade your own work
- The only verdict on a version is the one `python tournament.py end` writes. Do not compute your own score, do not re-slice the trades to find a subset where your version won, and do not describe a version as better than the report says.
- Report results by quoting the table. If the report says "no", the answer is no.
- You may point out a bug in the scoring. Show the failing case. Fixing it is a rule change, see section 1.
- If you wrote a challenger, a different session or the owner should review it. Say that you wrote it.

## 3. Every attempt is counted
- Every version goes through a lineup file and gets logged. No side tests, no quiet backtests of twenty variants to pick the best five. If you tried it, it is in the log.
- Never delete, edit or reorder anything in `log/`, `data/` or `reports/`. Never reset `state/` to get a clean start. A bad round stays.
- One change per challenger. If an idea needs two changes, it is two rounds.
- A new setting has to exist in `tourney/params.py` first. Adding one is a code change the owner approves, and it gets added between rounds.
- When you report, include the luck counter from the report: versions tried, tests run.

## 4. Money and spending are the owner's call
- This is paper. Do not add order placement, account login, API keys or anything that signs a request. Do not import or run the live engine files.
- Do not move from paper to real money, suggest a stake, or buy data, credits or services. If you think one of those is the next step, say so and stop.
- Do not raise how often the tournament calls an exchange. If a request comes back 429, stop. Do not retry, do not route around it.
- A winning paper round is not proof of anything in real markets. Say so whenever you report a win. See "What paper fills do not capture" in the README.

## 5. Plain reporting
- Say what you ran, what you did not run, and what you are guessing.
- Mark each claim as finding (you checked it, say how) or guess.
- If something failed, say that first.
