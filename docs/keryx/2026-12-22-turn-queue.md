# turn-queue: `keryx.py turn` serves in order (M run)

2026-12-22 · keryx run `turn-queue`

## Proof
- Acceptance check: `skills/keryx/tests/test_turn_queue.py` failed on fc36d86 for the stated reason (six waiting commands ran in the order c a e d b f) and passes on f27d9e8. The whole adapter suite there: 787 tests ran, 0 failed, 3 skipped; bench 123 passed, 3 skipped.
- The owner's shell test of the shared places passes 15 of 15 with this version, on a separate places folder with the same kinds.
- Fresh review, three rounds, 21 distinct findings: 20 fixed, each with a test that failed first (one of them the old call in `test_upkeep_review.py`), 1 rejected (see Rulings). The last round, on the whole change, ended without a P0 or P1 from its second reviewer; the first one's five findings and that one's two were fixed and checked mechanically, without a fourth round.
- QA: a real waiter stopped for 62 seconds is passed after a minute, shown as "not answering, skipped", and runs once it goes on.

## What changed
- First come, first served per kind. `--first`, for a production fix or a hotfix, goes before everything that waits and stops nothing that runs.
- `turn status` lists who waits, since when and why.
- One waiting command per label for a kind with a memory setting; the second is told at once and exits 75.
- No new setting. Released as 1.11.0.

## Rulings
- The limit per label covers kinds with `minFreeMb` or `maxMemMb`: the settings must stay as they are, and older versions refuse a key they do not know.
- It limits waiting, not running: a command that finds a free place starts, also when its label has another one waiting. A `--first` command that would have to wait is refused like any other and told which one already waits.
- A process frozen in the middle of a look at the queue loses the queue's lock after 5 seconds. The worst that follows is a start out of order; the number of places always holds.

## Open
- Older versions and shell scripts that use `flock` share the places but do not stand in the queue.
- Tried on Linux only. macOS uses the same calls; CI has no macOS run of these tests.
