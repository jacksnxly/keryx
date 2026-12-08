# vibe-runner: keryx dispatches executors through the official Mistral Vibe CLI

2026-12-08 · keryx run `vibe-runner`

## Proof
- Acceptance check:
  `KERYX_CONFIG=<a config that declares {"runner": "vibe"}> python3 skills/keryx/scripts/keryx.py executors` lists the
  provider. On the base (ecad2c7): exit 1,
  `keryx: …/config.json: provider mistral-vibe-cli "runner" must be one of: codex`.

  Then, live (the coordinator runs these, not the executor): a smoke `create` + `wait` on a toy task in a scratch
  repository finishes through `vibe`; Mistral's `/v1/billing/budget` shows the Vibe budget moving and the API budget
  not; inside that round `env | grep -c MISTRAL` prints 0 and the key file cannot be read; no skill from
  `~/.agents/skills` is offered to the model.
  By Amendment 2 also: while a round runs, a scan of every process of this user finds the key in no process's
  arguments or environment (the first build, round 01: found in the uv, vibe and Python processes on every pass).
- Fresh review: `.keryx/runs/vibe-runner/review/6887e446d9c3..2d0c1119ce61.findings.md`: P0 0 · P1 0 · P2 2 · P3 1
- Second finder: `.keryx/runs/vibe-runner/review/6887e446d9c3..2d0c1119ce61.security.findings.md`: P0 0 · P1 0 · P2 1 · P3 2
- QA: `.keryx/runs/vibe-runner/qa/QA.md` (kept where the run ran, not committed)
- Tests on fd53ee6: the whole adapter suite 560 of 560, bench 124 passed and 2 skipped, field 33 passed.
- Mutation probes: 25 on the first finished head, 6 on the launch chain, 7 on the link and rename fix; every one was
  caught.
- Live on fd53ee6: the first real job (keryx run `meter-no-window`, a bug fix in this repository) ran through
  `create` and `wait` on `zai-glm-5-3` and finished in 2 minutes with two clean commits. The Vibe budget went from
  6.18 % to 6.28 % (EUR 0.13), the API budget did not move. 42 scans of up to 812 processes during the round found the
  key in none, and it is in none of the round's 376 files.

## What changed
A provider in `~/.config/keryx/config.json` can now say `"runner": "vibe"`. Its rounds run through Mistral's official
Vibe CLI (pinned to 3.2.1) and draw the plan's Vibe allowance; a Codex provider on the same key draws the much smaller
API allowance. `create`, `followup`, `wait`, `preflight`, `setup --detect` and `executors` know the new runner.

- The CLI runs inside the macOS sandbox and gets the key through a one-shot pipe, so the key is in no environment, no
  argument and no file a round can read.
- A round cannot change keryx's records, the owner's keryx config or its own guard files. A config behind a symbolic
  link is refused, and the folders above a closed folder cannot be moved away.
- `zai-glm-5-3` is pinned: it is the newest GLM that Mistral serves to a Vibe key.
- Limits: macOS only, no plan mode, and no tool that brings its own macOS sandbox (SwiftPM, xcodebuild's package steps,
  Bazel, Chromium without `--no-sandbox`).

Where: `skills/keryx/scripts/keryx.py`, `skills/keryx/references/execute.md`, `README.md` and seven `tests/test_vibe_*`
files; branch `sub/vibe-runner`, merged into `main`.

## Open
- Not seen live: a spent Vibe allowance (HTTP 402, code 2304) and a rate limit (429). Both are read from the CLI's
  error codes in unit tests; neither could be provoked.
- Not claimed: code that a model plants on purpose (in the repository, its git hooks, a program file, a shell profile)
  and that runs later with the owner's rights. Read an executor's diff before you run it. A tighter runner is a logged
  follow-up.
- The first finder of the second review was a Sonnet session: the strongest model's session was stopped by its own
  safety filter before it wrote a finding.
- Deferred: minor (deferred): export.json in the round's own output folder can be forged by a round that is then killed; it could record a false usage limit, skew the cost ledger or name a session

## Rulings
- Ruling: a Vibe provider has no plan mode — the CLI has no read-only mode that can still search (only read_file is left; there is no grep tool) — probe plan/r1.stderr.log — costs if wrong: a plan-only round goes to another executor
- Ruling: the coordinator did the outside research itself, not the Codex research agent — the open questions needed live probes of the CLI, and the two ChatGPT logins had 7% and 11% of their week left for the executor rounds — keryx.py executors --mode IMPLEMENT at 12:27Z — costs if wrong: none; every decision rests on a probe or a cited docs page
- Ruling: tests and implementation go to the executor in one brief as two commits — the coordinator already saw all 35 locked tests fail on the base and checks the test commit again — saves one Codex round on logins that are nearly spent — costs if wrong: none; red is proven twice
- Ruling: two test_executor_credits tests (fixtures with November dates) and bench's skill-pack test (walks ignored run records) fail on the base and are not this task — the done-commands name them — preflight on the base — costs if wrong: CI on main stays red on the two date tests until the follow-up fixes them
- Ruling: this round's executor is the official Vibe CLI itself, started by the coordinator's own sealed launcher in the worktree that 'create --runner subagent' prepares — both ChatGPT logins and Cursor are at their limits until 17:11Z and tomorrow, the lead asked to keep Claude use lean, and the Vibe allowance is what this run unlocks — keryx.py executors at 13:2xZ listed only subagent; the launcher applies exactly what the probes proved (sandbox with the rename rules, shell wrapper, rebuilt home) — costs if wrong: GLM 5.3 may not finish an M round; then the Codex logins take it after 17:11Z; keryx's books show this round under 'subagent'
- Ruling: a Vibe provider refuses a brief that names a tool with its own macOS sandbox (swift build, test, run, package; xcodebuild; bazel) before the round exists, and wait stops a running Vibe round at the first refused-sandbox output; both name the next rung, and --ignore-sandbox-tools sends a round anyway — the team lead's plan note: iOS and Bazel slices must not burn a Vibe round; probed: swift build fails there, Chromium only without --no-sandbox (Playwright passes it) — costs if wrong: a brief that only mentions such a command is refused once and goes to the next rung or gets the flag
- Ruling (replaces row 8): the guard is the macOS sandbox around the whole CLI tree plus key delivery through the CLI's credential_command and a one-shot pipe, with other processes' task ports denied — the key is in no environment, argument or readable file; the shell wrapper stays as a second line — round 01's delivery through the environment left the key readable from the process table — costs if wrong: the setting is not on docs.mistral.ai pages I found, so a CLI update could change it (the version is pinned); debuggers and vmmap do not work inside a round
- Ruling: what the guard does not claim — a model that deliberately plants code for a later run (the repository, a tool on PATH, a shell profile) is not stopped, as with every executor here, and a round can read other processes' arguments and environment; the docs say so in plain words — keryx runs an executor's code with the owner's rights after the round, so that class cannot be closed by this runner — costs if wrong: the owner may want a tighter runner (tools-only sandbox or the CLI's agent socket); logged as a follow-up
- Ruling: the coordinator committed the amended and new locked tests on the executor's branch itself (one test commit) and round 02 is IMPLEMENT only — 46 of the three files' 57 tests were seen red on round 01's head first, and retyping 990 lines of tests is where an executor drops a character — red first holds; the lock check proves the files byte for byte — costs if wrong: none; keryx locked reports any drift
- Ruling: the provider stays on the pinned zai-glm-5-3 — it is the newest GLM Mistral serves to a Vibe key (the 'latest' aliases point at it), and zai-glm-5-4 is refused for that key scope — the smoke on 5.4 did not pass its first condition (it must run) — costs if wrong: none today; when Mistral opens 5.4 to Vibe keys the provider's model line changes, and CLI 3.2.1 does not know that model, so its context length has to be declared or the CLI pin raised
- Ruling: the boundary of the Vibe runner is written into the plan for the reviewers — claimed: the round itself cannot read the key, cannot change keryx's records, the owner's config or its guard files, and the launcher outside the sandbox takes no input a round can write; not claimed: what a model plants on purpose in places the owner's later commands run (repository, git settings and hooks, writable program files, PATH, shell profile), which can then read the key file — the owner was shown this boundary on 2026-12-04 23:09Z and answered 'for mistral both A' (main session transcript); without it in the plan every review would re-report the class — costs if wrong: a hostile model can still reach the key later through planted code; the tighter runner is row 30

## Run
- 88h 01m wall clock, 5 executor rounds (3 FIX)

## Now
- Live: `main` on the owner's Mac, with the provider `mistral-vibe-cli` (GLM 5.3) after Codex and before the subagent
- Waiting on you: nothing
- Next: the coordinating session offers GLM to the lanes that wait for an executor
