# efficiency-research: less Claude usage per accepted change, gates kept (L run, 3 code slices + 1 docs change)

2026-12-13 · keryx run `efficiency-research`

## Proof
- Acceptance check: the locked tests of each slice (`test_spend.py`, `test_outcomes.py`, `test_wait_check.py`, `test_review_fixes.py`, `test_review_fixes_2.py`, 17 tests): each failed on its base for the stated reason, and all pass on the shipped head. The full adapter suite passes on the final head (bench 124 passed, field 33 passed).
- Fresh review: `.keryx/runs/efficiency-research/review/0061a8d8cee0..8a865df3b4d9.findings.md`: P0 0 · P1 0 · P2 1 · P3 0
- Second finder: `.keryx/runs/efficiency-research/review/0061a8d8cee0..8a865df3b4d9.security.findings.md`: P0 0 · P1 0 · P2 0 · P3 3
- QA, scripted on real data on this machine:
  - `spend.py` over a 15-hour window of real session logs reproduces an independent measurement of the same window within 0.5 % (239.25 M vs 240.5 M weighted tokens, 21 sessions, 8,465 vs 8,532 requests) in about 22 s. Its output was read in full and holds labels and counts only.
  - `keryx.py outcomes` over 29 local repositories prints a first-pass rate for 8 runners; before the change, none had one. An independent recount of one repository matches.
  - The new `wait` and `mark` printed a CHECK block on this run's own finished rounds. It matched hand-run `fetch`/`locked`/`gates`, and later rounds were checked with it.
- Mutation probes: 12 counted, all caught. Spend: dedupe, sender, a content leak. Outcomes: FIX ignored, run.json runner ignored, subagent runner dropped. CHECK: wait call, mark call, trailer count, a raising check. Fixes: worktree always clean, window-only linking. Three round-2 tests also failed at their test commit. Two broken first attempts (a wrong line, a syntax error) were redone and not counted.
- QA files: `.keryx/runs/efficiency-research-*/qa/QA.md`.

## What changed
- `skills/keryx/scripts/spend.py` and `keryx.py spend`: where the Claude tokens went, from the local session logs. Counts and labels only. It breaks spend down by what woke the session (peer message, background-task end, compaction, human, …), by the command behind each background wake (with requests and their median), and by peer sender.
- `keryx.py outcomes [--repo PATH]... [--json]`: first-pass acceptance, rounds per slice and error/stall/cancel counts per executor runner, from the rounds keryx already writes. Subagent rounds now record `"runner": "subagent"`.
- `keryx.py wait` (local runners) and `keryx.py mark --status FINISHED` print one CHECK block: head/base, diff shortstat, locked, gates, attribution trailers and uncommitted work. The coordinator reads steps 1, 3 and 5 of the mechanical check from it instead of typing them. Step 4, re-running the tests, is unchanged. `--no-check` skips it; exit codes are unchanged.
- SKILL.md §4: notices between sessions that block nobody go out as one digest per session, at most hourly, and are never answered. Questions, blocking decisions, production start/done lines, alarms and anything due within an hour go at once. A watch waits on a condition, never a short `sleep`.
- Findings and the ranked list of further changes: `.keryx/research/2026-12-13-efficiency-findings.md` (local).

## Open
- The savings themselves are not measured yet: the rules and the CHECK block need a week of use. Measure with `spend.py` on the next week. Targets: median requests per `keryx.py wait` wake from 8.0 (508 wakes, 12-06 to 12-13) to ≤ 5; peer-message wakes and their share down.
- minor (deferred): CHECK block text and its skip message carry executor-chosen paths and git errors without a length cap. This is the same channel as the raw `gates` output before.
- Not released: no version bump. Main carries other runs' unreleased work.

## Rulings
- Ruling: no push from this run without the owner's own go — Orchestrator said push after FINISHED, but repo CLAUDE.md says never push without the owner's explicit go and grants.json says push: ask for this repo; a peer can't grant it. Cost if wrong: merged work sits unpushed until the owner answers — repo rules outrank grants and peers — standing
- Ruling: spend ships as standalone scripts/spend.py first; the keryx.py spend passthrough comes with the waitcheck slice — slices never share keryx.py. Cost if wrong: one extra small edit later — plan.md: slices never share a file — standing
- Ruling: round-2 fixes are checked mechanically (locked tests, probes, CI-parity) without a third review round — they are a one-word mode check, a three-line row text and a test; round-2 findings head 8a865df is an ancestor of the fix head. Cost if wrong: a defect in ~10 lines ships unreviewed; locked tests and probes cover each — review.md: at most three rounds; small mechanical fixes — standing
- Ruling: no version bump or CHANGELOG entry in this run — main already carries unreleased work of other runs (vibe-runner, meter-no-window) and an untracked CHANGELOG.md.bak suggests another session is preparing it; releasing would bundle their work. Cost if wrong: these changes ship in the next release note instead of their own — scope: don't release others' work — standing

## Run
- 2h 46m wall clock, 5 executor rounds (0 FIX): efficiency-research-fixes 2, efficiency-research-outcomes 1, efficiency-research-spend 1, efficiency-research-waitcheck 1

## Now
- Live: nothing
- Waiting on you: the go to push (inbox)
- Next: measure the week with `spend.py` and `outcomes`; report first-pass per runner
