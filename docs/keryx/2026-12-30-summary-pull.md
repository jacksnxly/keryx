# summary-pull

2026-12-30 · keryx run `summary-pull`

## Proof
- Acceptance check: a display can link a run to its pull request from `summary.json`; on the base the file named none.
- Fresh review: no P0 or P1; one P2 and two P3, all fixed. The last two fixes came after the review and are covered by tests that fail without them.
- QA: read-only over 148 real run logs, 66 name one pull request, 4 name two and stay empty. A joint test with the reader that shows them: 3 of 3 right.
The whole suite is green on GitHub at the merged head.

## What changed
Each run's `summary.json` also has `pull` (number, link, when the run first named it) and `title` (what the run is about). Merged as 59bb09f (PR 19).

## Open
Use on a server: no server has this version yet.

## Rulings
- Ruling: a pair of pull requests written with a dash is fixed before the merge — it served an older number — a wrong number is worse than none

## Run
- 1h 49m wall clock, 3 executor rounds (2 FIX)

## Now
- Live: on main; no machine uses it yet.
- Waiting on you: nothing
- Next: the Morndo lane updates the servers' plugin, after telling the Orchestrator.
