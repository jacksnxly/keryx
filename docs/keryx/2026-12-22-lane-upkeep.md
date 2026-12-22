# lane-upkeep: follow-ups that close, plan ends without a lost round, turns (L run, 3 slices)

2026-12-22 · keryx run `lane-upkeep`

## Proof
- Acceptance check: the locked tests of the three slices failed on the base for the stated reason and pass on the final head. The whole adapter suite on b5821d5: 747 tests ran, 0 failed, 3 skipped; bench 123 passed, 3 skipped; field 33 passed.
- Fresh review, three rounds, all findings confirmed against the code and fixed, each with a test that failed first (`tests/test_upkeep_review.py`, 36 tests; one fix, the rollback of a short log write on a machine without file locks, has no test):
  - the whole branch, two finders: `60855cd25e24..8e87bbd85f8c.findings.md` and `….security.findings.md`
  - the fixes, two finders: `8e87bbd85f8c..789bc7e5fb8d.findings.md` and `….security.findings.md`
  - the fixes of the fixes, one finder: `789bc7e5fb8d..a2c74322526e.findings.md`; what it found was checked mechanically, without a fourth round
- QA with real executors on the final head: a cancelled round stayed cancelled while `wait` watched it. A round killed on its plan's last day retired the plan; the next executor got its two uncommitted files, finished the work and committed it. `turn` and a shell script with the same `flock` folder wait for each other.
- QA on a real inbox: 614 open rows print as 52 lines.
- Mutation probes: follow-ups 5 of 5 caught; plan ends 4 of 5 (the fifth is covered by `git apply` being all or nothing); review fixes 13 of 14 (the miss: two `finish` commands at the same moment would write one closing row too many).

## What changed
- **Follow-ups close.** `log --from SLUG:ROW` closes the one a run starts from, `finish` closes those the run's intake names, `answer --also` gives several rows one answer. `log next` names rows that read alike. `inbox` shows what needs the owner and the newest 20 that may start, and counts the rest.
- **A plan that ends does not cost a round.** `setup --ends RUNNER=DATE`; an ERROR in the last 24 hours retires the runner at once, `wait` prints the next command, and the next executor gets the uncommitted files.
- **`keryx.py turn KIND -- COMMAND`**: sessions take turns with heavy work on one machine.
- One reader for a brief's mode, a killed round ends, stray `._` files are ignored, a cloud branch is found in the API's own spelling. Released as 1.10.0.

## Open
- The plan end was tried with a plan end set in a scratch config, not with a plan that really ran out.
- The cloud runner's part is covered by tests with a stubbed API only; no cloud round was run.
- First-pass rates from before 1.10.0 are not comparable: the old reader missed most modes.

## Rulings
- Ruling: turn may still start a command up to one second after its wait ends — without the second, the last try at the deadline would always fail; costs at most one second of lateness — kept
- Ruling: the third and last review round is one finder on the round-2 fixes only — both finders of round 2 reported the same defects; the change is 100 lines — one finder

## Run
- 1h 26m wall clock, 3 executor rounds (0 FIX): lane-upkeep-ends 1, lane-upkeep-followups 1, lane-upkeep-turn 1

## Now
- Live: nothing
- Waiting on you: nothing
- Next: resume the executor trial and measure first-pass again after a week on 1.10.0
