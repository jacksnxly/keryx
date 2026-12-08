# keryx: a test-first workflow plugin for Claude Code

[![test](https://github.com/jacksnxly/keryx/actions/workflows/test.yml/badge.svg)](https://github.com/jacksnxly/keryx/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/jacksnxly/keryx)](https://github.com/jacksnxly/keryx/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**keryx makes a coding agent prove its work.** It is a [Claude Code](https://code.claude.com/docs) plugin for fixing bugs and red CI jobs, building features from a spec, and reviewing pull requests: the agent writes an acceptance check that fails first, locks the tests, lets a cheaper model write the code, checks the result mechanically, runs QA on the real app, breaks the change on purpose to see that the tests notice, and gets one fresh code review before anything counts as done.

- **Measured on real work**: in its first 71 real runs, keryx scored 91/100 against 83 for the plan-and-subagent skill pack used before. A "done" later proved untrue in 11 % of runs instead of 36 %, and the owner had to correct it about a quarter as often ([field results](docs/bench/2026-11-field.md)).
- **Test-driven by default**: the acceptance check fails before the work and passes after; locked tests cannot be edited by the agent that writes the code.
- **Cheaper executors**: a Sonnet subagent ships with the plugin; the Cursor CLI, a GLM Coding Plan or Cursor Cloud can take over, with automatic fallback when one fails or hits a usage limit.
- **Real QA and code review**: scripted and exploratory QA with kept evidence, mutation probes, and a review with a written bar (P0–P3), a production-reach question and two reviewers for risky changes. The reviewer's brief ships with the plugin, so the bar is the same in every run.
- **Finished means finished**: a run counts as done only when its log records what shipped and a well-formed fresh review covers the shipped commit.
- **Guards architecture**: guard tests, import contracts, dependency rules and CI config changed by an executor are flagged; a domain-driven design lens applies wherever a change touches business rules.
- **A hotfix lane**: harm happening now is fixed at once by the session's own model, behind a regression test and a fast review, without a plan or an executor; the lasting fix follows as its own run, and the hotfix is not finished without it.
- **Stays inside your limits**: it asks once how far it may go (commit, push, PR, merge, deploy) and never goes further.

```mermaid
flowchart LR
  A[Intake: one question at a time] --> B[Acceptance check fails on the base]
  B --> C[Plan + locked tests]
  C --> D[Executor: tests first, then code]
  D --> E[Mechanical check: locks, bounds, gates]
  E --> F[QA on the real surface + mutation probes]
  F --> G[One fresh review]
  G --> H[Finish within the autonomy given]
  F -- finding --> D
  G -- finding --> D
```

## Install

```bash
claude plugin marketplace add jacksnxly/keryx
claude plugin install keryx@keryx
```

Inside a session the same works as `/plugin marketplace add jacksnxly/keryx` and `/plugin install keryx@keryx`. Requirements: Claude Code, git, Python 3.11 or later.

## Use

Ask for the work and say keryx, or call it directly:

```
/keryx:keryx fix the failing checkout test
/keryx:keryx build the export button from docs/spec/export.md
/keryx:keryx review and fix this branch
/keryx:keryx review this PR, findings only
/keryx:hotfix login returns 500 on production since 09:12
```

keryx remembers the choices you make that will come up again (your executor order, how far it may go, a repository's traps) in `~/.config/keryx/memory.md` and, per repository, in `.keryx/memory.md`. It never stores a secret; edit or delete either file at any time.

The first time it needs an executor, keryx runs a short setup: it shows which executors it found on this machine and asks which to use, in which order. The answer is saved in `~/.config/keryx/config.json`; say "keryx setup" to change it. A provider joins the ladder the same way once its entry is in the file — for example a monthly-allowance plan on another vendor's API, run through `codex exec` under a name of its own.

| Executor | What you need |
|---|---|
| `subagent` | Nothing: the plugin's `keryx:executor` agent on Sonnet. Always available. It runs with your session's environment, without MCP tools, and cannot push from its worktree. |
| `cli` | The [Cursor CLI](https://cursor.com/cli), logged in (`agent login`). |
| `glm` | A GLM Coding Plan key in `$GLM_API_KEY` or `~/.config/glm/coding-plan.key`. |
| `<provider>` | A provider declared in `~/.config/keryx/config.json`: run through the [Codex CLI](https://developers.openai.com/codex/) (`"runner": "codex"`) driving any model behind an https API, with the key in a file (`keyFile`) — never in the config, never printed — or on a ChatGPT login kept in a Codex home of its own (`codexHome`, one per account; `CODEX_HOME=<home> codex login` once), or through the official [Mistral Vibe CLI](https://docs.mistral.ai/vibe/code/cli) (`"runner": "vibe"`, macOS only), whose rounds draw the plan's Vibe allowance and whose key travels in no environment and no argument: the CLI reads it once, through its own credential command, from a pipe that keryx feeds from outside the macOS sandbox that seals the round. |
| `cloud` | A Cursor API key and the repository on GitHub. |

When an executor fails (an error, a stop, a dispatch that never starts), keryx moves the same work to the next one in your order, and writes the code itself after the last.

Plans with a usage quota lose what is left of it at their reset. Turn on the reset order (say "keryx setup" and give each plan's reset date) and keryx uses first the executor whose plan resets soonest, then the next, falling back to your order for executors without a reset date. The setup saves it like this:

```bash
keryx.py setup --order resets --reset cli=2026-11-06/month --reset glm=2026-11-11T03:24:16Z/week
```

Each `--reset` gives a plan's next reset in UTC and how often it repeats (`month`, `week`, or nothing for once). keryx rolls it forward on its own. `--order ladder` turns it off and keeps the dates. Reset ordering uses the dates you give it, and an executor that hits its limit is skipped until its limit lifts. Use `keryx.py setup --budget on` to show remaining quota in the status block, or `keryx.py budget` to read it on demand.

By default the session does its own research. With a [Codex](https://learn.chatgpt.com/docs/non-interactive-mode) account, keryx can hand research — official docs, versions, how a library or API behaves — to it instead, so those questions run on your Codex plan:

```bash
keryx.py setup --research codex     # --research none turns it off
```

Each question then runs as `keryx.py research --slug <run> "<question>"`: `codex exec` with your own Codex login, read-only, with live web search and without your Codex config, rules, plugins, apps or memories. The answer comes back with its sources and is saved under the run (`.keryx/runs/<run>/research/`). `"model"` and `"effort"` in the config's `"research"` entry choose the model. When the run fails, the session researches the question itself.

## FAQ

**How do I make Claude Code write tests first?** Install keryx and ask for the change with `/keryx:keryx`. Every M or L task starts with a check that fails on the current code, then locked tests the executor must make pass without editing them.

**How do I stop Claude Code from saying a task is done when it is not?** Make "done" something it has to prove. In keryx an acceptance check fails before the work and passes after it, and QA runs on the real surface. `keryx.py finish` refuses to call a run finished until the run log records what shipped and a fresh review covers the shipped commit. Across 71 real keryx runs, a "done" was later found untrue in 11 % of runs; with the plan-and-subagent skill pack used before, it was 36 % of 47 tasks ([how this was measured](docs/bench/2026-11-field.md)).

**Can a cheaper model write the code?** Yes. Run the one-time setup and keryx uses your executors in order: the bundled Sonnet subagent, the Cursor CLI, a GLM Coding Plan or a Cursor Cloud Agent. If one errors or hits a usage limit, the next one continues on the same task. With the reset order on, keryx uses up first the plan whose quota lapses soonest.

**Will it push, merge or deploy on its own?** Only as far as you allow at the start of the run, and never past your repository's own rules.

**Does it work on Linux and macOS?** Yes; CI runs on Linux, and it is used daily on macOS.

**Is it a code review tool?** It includes one: `/keryx:keryx review this PR` reviews, validates every finding against the code and fixes the confirmed ones with a failing test each; add "findings only" to change nothing.

## How a run goes

1. **Size the work.** S is done inline; M gets a plan, an executor and one review; L is split into slices that run in parallel. Urgent work takes the hotfix lane: fixed at once by the session itself, then the lasting fix as its own run.
2. **Intake.** keryx reads what it can, asks only what it cannot find, one question at a time, and asks once how far it may go: commit, push, open a PR, merge, deploy.
3. **An acceptance check that fails first.** Who accepts the work and what they look at becomes a command, a test or a comparison, run on the base before anything is built.
4. **Plan and locked tests.** Decisions and exact tests, no implementation code. The tests are locked: an executor that changes one fails the check.
5. **Execute.** Tests first, shown to fail for the stated reason, then the code.
6. **Check.** Mechanical first (locked tests intact, diff inside its bounds, architecture gates untouched, no assistant attribution), then QA on the real surface and mutation probes that break the change on purpose.
7. **One fresh review** of the whole branch from a brief that ships with keryx, each finding checked before it is acted on.
8. **Finish** within the autonomy, with a short report committed next to the change (`docs/keryx/<date>-<slug>.md`): the proof first, then what changed, what is open, every ruling made on your behalf, and what is live, waiting on you and next. `keryx.py finish` refuses until the run log has a finish row, the review covers the shipped commit and the report is there. Then `keryx.py cleanup` removes the merged executor branches, and the follow-ups the run recommended start on their own or go to the owner's inbox (`keryx.py inbox --all`), as the owner's standing grants say (`keryx.py grants`).

Every decision is logged as it is made (`.keryx/runs/<slug>/decisions.tsv`), so a run can be picked up after a context reset.

## Where keryx keeps its files

```
<your repository>/
├── .keryx/                     ignored by git (it carries its own .gitignore)
│   ├── memory.md               this repository's traps
│   ├── runs/<slug>/            one folder per task
│   │   ├── PLAN.md             decisions and locked tests
│   │   ├── decisions.tsv       the run log
│   │   ├── locked/  rounds/    locked test blocks, each executor round
│   │   ├── review/             the reviewer's brief and findings
│   │   └── qa/QA.md            QA steps, screenshots, responses
│   └── glm/<slug>/             a GLM executor's own Claude Code config
├── docs/keryx/
│   └── <date>-<slug>.md        the run's report, committed with the change
└── .worktrees/                 ignored by git (it carries its own .gitignore)
    └── <runner>-<slug>/        each executor's worktree
```

Screenshots and executor logs never leave `.keryx/`, since they can show real data. `git clean -fdx` deletes `.keryx/`. A submodule keeps its own `.keryx/`; a bare repository keeps it in the repository's own folder, shared by its worktrees. Runs started with keryx 1.1 or earlier finish in `.git/cursor-loop/`.

The executors that run another company's model read less of it: a GLM executor reads no run and not the memory (its own config lives in `.keryx/glm/`), and the Cursor CLI may not read QA evidence, reproductions or the memory. Both are permission rules, not a sandbox: GLM's rule also covers commands such as `cat`, but not a script that opens the file itself, and the Cursor CLI's documentation does not say whether its rule reaches shell commands. The bundled subagent is Claude, like the session that runs keryx, and reads what that session reads.

## What is in the repository

- `skills/keryx/` — the workflow (`SKILL.md`, `references/`), the reviewer's brief (`prompts/`) and the executor adapter (`scripts/keryx.py`).
- `skills/evidence/` — the always-on rule: get the evidence that could prove a claim wrong before making it.
- `agents/executor.md` — the Sonnet executor agent.
- `bench/` — a replay benchmark that compares workflow versions on recorded tasks.
- `field/` — reads a real run's transcript and run log into one record: time, tokens, questions, executor runs.
- `docs/bench/` — published results: the replay baseline and the field comparison on real work.

## Tests

```bash
(cd skills/keryx && python3 -m unittest discover -s tests)
(cd field && python3 -m pytest -q)
(cd bench && uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt && .venv/bin/pytest -q)
```

No test calls a model. Live benchmark runs need `KERYX_LIVE=1`.

## History

Up to v0.6.2 this repository held a release-notes generator; it is still available at the [`v0.6.2` tag](https://github.com/jacksnxly/keryx/tree/v0.6.2). See `CHANGELOG.md` for keryx 1.0.

## Security and contributing

Report vulnerabilities privately (see `SECURITY.md`). How to propose changes: `CONTRIBUTING.md`.

## License

MIT, see `LICENSE`.
