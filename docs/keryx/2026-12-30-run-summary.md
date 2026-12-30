# run-summary

2026-12-30 · keryx run `run-summary`

## Proof
- Acceptance check: a display can read which agent works on a run from one file; on the base there was no file, now Morndo's own reader takes it.
- Fresh review: three rounds, no P0 or P1; seven P2 fixed, one P3 deferred. The last fix came after the last round and is covered by tests.
- QA: two sessions side by side by hand, an unwritable file, ordinary and secret names.
Letting `answer` claim the lane fails two tests. The whole suite is green on GitHub at the merged head.

## What changed
Each run now has `.keryx/runs/<slug>/summary.json`: who works on it, its steps, checks, review and how it ended. Merged as 9ad5cb2 (PR 18). Nothing changes for a session that does not read it.

## Open
Use on a server: no server has this version yet. If the write that reopens a finished run fails on a full disk, a later write can show the run as finished (deferred).
- Deferred: minor (deferred): if the write that reopens a finished run fails, a later write shows it finished again

## Rulings
- Ruling: keryx writes the summary itself — only keryx knows its own formats, and any agent CLI can write the same file — if wrong, one file to delete — '- — '-
- Ruling: no slowdown means one best-effort local write, no waiting — zero latency is impossible — my wording was wrong — '- — '-

## Run
- 1h 20m wall clock, 5 executor rounds (2 FIX)

## Now
- Live: on main; no machine uses it yet.
- Waiting on you: nothing
- Next: the Morndo lane updates the servers' plugin, after telling the Orchestrator.
