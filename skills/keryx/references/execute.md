# Execute

## Who writes the code

keryx works with Claude Code alone. Which executors a person has, and in which order, is set once with `keryx.py setup` and read with `keryx.py executors`; without a setup the ladder is the Claude subagent alone. *(owner)*

| Executor | Name | How |
|---|---|---|
| A Claude subagent | `subagent` | `keryx.py create --runner subagent` makes its worktree (`.worktrees/sub-<slug>`, branch `sub/<slug>`) and loop state and starts nothing; you dispatch the plugin's `keryx:executor` agent (Sonnet) through the Agent tool in the background with that worktree path in its brief. Its completion notice is its report; `keryx.py mark --slug S --status FINISHED|ERROR` closes the round. It runs with your session's environment and permission mode and reads what your session reads, `.keryx/` included (a plugin agent cannot carry its own deny rules), without MCP tools, and its worktree cannot push; put `cli` or `glm` first for work that must not see your credentials. Always available. |
| Cursor CLI | `cli` | `keryx.py create --runner cli`: `.worktrees/cursor-<slug>`, branch `cursor/<slug>`; commits stay local. Its permission rules refuse it the runs' QA evidence and reproductions and the memory. |
| GLM Coding Plan | `glm` | `keryx.py create --runner glm`: headless Claude Code on a GLM Coding Plan, `.worktrees/glm-<slug>`, branch `glm/<slug>`. The model is a third party's: it sees the repository, never credentials (secret variables stripped, `.env` files and key folders denied, no MCP servers); its permission rules refuse it every run and the memory in `.keryx/` (its own config is `.keryx/glm/<slug>/`). Permission rules cover its file tools and commands such as `cat`, not a script that opens a file itself. |
| A Codex provider | `<name>` | `keryx.py create --runner <name>`: a provider declared in `config.json` (`"runner": "codex"`), run through `codex exec` — `.worktrees/<name>-<slug>`, branch `<name>/<slug>`. Full access on this machine (it can read the provider's key file and the run records under `.keryx/` — unlike the glm runner's read rules), a scrubbed environment and its own `CODEX_HOME` (`.keryx/codex/<slug>/`, no MCP servers). gh gets a placeholder token so gh commands fail (`GH_CONFIG_DIR` stays an empty folder). No git credentials over HTTPS, git over SSH off (`GIT_SSH_COMMAND=false`); pushes go nowhere. These guards stop mistakes, not a determined executor that runs with your user's rights (keychain, SSH keys). The key comes from the provider's `keyFile` and never reaches its shells' environment. |
| A Vibe provider | `<name>` | `keryx.py create --runner <name>`: a provider declared in `config.json` (`"runner": "vibe"`), run through the official Mistral Vibe CLI headless — `.worktrees/<name>-<slug>`, branch `<name>/<slug>`. The key is in no environment and no argument: the CLI reads it once, through its own credential command, from a pipe that keryx feeds from outside the sandbox. The round cannot read the key from its environment, the process table, the key file by any path (a copy, a link, a rename), or the CLI's memory with tools such as `vmmap`, and it cannot change its home's guard files, keryx's records for the repository, or the owner's keryx config. The home (`.keryx/vibe/<slug>/`) is rebuilt for every launch, skills, MCP servers and connectors are off, and the worktree stays untrusted so its `AGENTS.md` is not loaded by the CLI: the brief carries the rules. As for every local executor, the guard does not stop what a round plants on purpose (in the repository, its git settings and hooks, program files you can write, your shell profile) from running later with your rights, when it can get the key — read an executor's diff before you run it; a round can read other files on the machine, the run records under `.keryx/`, and other processes' arguments and environment, and a Codex provider on the same key holds that key in its own process environment while it runs. Limits: macOS only; no plan mode; a tool that applies its own macOS sandbox (SwiftPM, xcodebuild's package steps, Bazel, Chromium without `--no-sandbox`) fails inside a round — `create` and `followup` refuse a brief that names one and `wait` stops a running round when a shell command's own error line shows its sandbox was refused, each time naming the next executor (`--ignore-sandbox-tools` sends it anyway); debuggers and memory tools that need another process's task port (`lldb`, `vmmap`, Instruments) do not work inside a round; a command that prints nothing for an hour ends the round. |
| Cursor Cloud Agent | `cloud` | `keryx.py create --runner cloud`: on Cursor's machines; the repository must be on GitHub. |
| You, inline | `inline` | S work, M work that is mostly judgement, and the rung after the last executor. |

The executor never dispatches its own subagents, never reviews itself in your place, never pushes. The owner's commands (`grant`, `repo --ci`, `repo --report`, `ask`, `answer`, `cleanup`, and `log` rows of the phases `answer` and `next`) refuse to run inside an executor round: the environment of a Cursor, GLM or provider round carries `KERYX_EXECUTOR=1`. A Claude subagent runs with your session's environment and a cloud agent on another machine, so neither carries it. Like the other guards, this stops mistakes, not a determined executor. *(evidence; owner; borrowed: found by the security pass of this change's own review)*

### First use: setup

When nothing is set up, `keryx.py executors` says so on stderr. Then, once: run `keryx.py setup --detect`, show the owner what it found, and ask which executors to use and in which order — the cheapest available first, the subagent last. Save the answer with `keryx.py setup --executors <list>`, and `keryx.py remember` it. Never probe or guess usage limits. *(owner; evidence: a run skipped the question because nothing told it the setup was missing)*

A provider (a model behind an https API that Codex can drive) is declared by the owner in the same `config.json`, and joins the ladder like any executor — `setup --detect` says whether its key file is there:

```json
"providers": {"mistral-vibe": {"runner": "codex", "baseUrl": "https://api.mistral.ai/v1",
                               "keyFile": "~/.config/mistral/vibe.key", "model": "zai-glm-5-3",
                               "effort": "high", "codexConfig": {"web_search": "disabled"}}}
```

A provider can instead run on a ChatGPT login: it names `codexHome`, a Codex home of its own (one per account), and no `baseUrl` or `keyFile`. Create the home's login once with `CODEX_HOME=<home> codex login` (keryx writes the home's `config.toml` first, so the login is kept in `auth.json` there); keryx owns that `config.toml` (its first line says so) and refuses a home whose `config.toml` it did not write, a home with other files and no `config.toml`, and always `~/.codex`; it keeps `CODEX_HOME` out of the executor's shells (`shell_environment_policy`), and only a ChatGPT login counts (an API-key login is refused). keryx never reads or prints `auth.json`; the round's environment carries no API key, only `CODEX_HOME`. `setup --detect` and `preflight --runner <name>` check the login with `codex login status`. The plan's usage-limit message ("You’ve hit your usage limit … try again at <time>") is read as a `plan` limit, the time in this machine's local time; "try again later" waits five hours. A workspace with no credit left or at its spend cap ("Your workspace is out of credits", "You hit your spend cap … workspace") is a `workspace` limit: no reset time is given, so keryx looks again a day later — log the account into the workspace that has the plan.

```json
"providers": {"codex-a": {"runner": "codex", "codexHome": "~/.config/keryx/codex/a",
                          "model": "gpt-6.2-sol", "effort": "high"}}
```

A provider can also run through the official Mistral Vibe CLI, which draws the plan's Vibe allowance where a Codex provider on the same key draws the API allowance:

```json
"providers": {"mistral-vibe-cli": {"runner": "vibe", "keyFile": "~/.config/mistral/vibe.key",
                                   "model": "zai-glm-5-3", "effort": "high"}}
```

Its key travels through no environment and no argument (any process of the same user can read another's environment from the process table): the sandboxed CLI reads it once, through its own `credential_command` (`/bin/cat` on this launch's pipe), from a FIFO that a launcher outside the sandbox feeds and then removes (that launcher starts no program through the round's `PATH`, and the process that feeds the pipe has an empty environment). The sandbox seals the key file and the home's guard files against reads and renames — a `cat`, a hard link, a symlink, a copy or a `mv` of the key file all fail — closes the home's `keys/` folder except the pipe itself, denies other processes' task ports, so `vmmap` and the like cannot read the CLI's memory, and closes keryx's own records for the repository and the owner's keryx config to a round's writes (a config behind a symbolic link is refused: keep the files themselves in its folder, or set `KERYX_CONFIG` to the real path); the home the CLI reads (`.keryx/vibe/<slug>/`) is rebuilt for every launch, so no planted hook, env file or plugin survives; every skill, MCP server and connector is off; and the worktree is never `--trust`ed, so its `AGENTS.md` is not loaded by the CLI — the brief carries the rules. What the guard does not stop, as for every local executor: outside the paths named above a round writes with your rights, so what a model plants on purpose (in the repository, its git settings and hooks, a program file you can write such as uv, the CLI's cached code or Python, a tool on your `PATH`, your shell profile) runs later with your rights, outside this guard or as part of the next round's own launch (uv, the CLI's cached code), and can then get the key — read an executor's diff before you run it; a round can read other files on the machine, the run records under `.keryx/`, and other processes' arguments and environment; and a Codex provider on the same key holds that key in its own process environment while it runs. Its limits, plainly: macOS only; no plan mode; a tool that applies its own macOS sandbox (SwiftPM, xcodebuild's package steps, Bazel, Chromium without `--no-sandbox`) fails inside a round — `create` and `followup` refuse a brief that names one, `wait` stops a running round when a shell command's own error line shows its sandbox was refused (a line that merely quotes the sentence does not count) and prints `NEEDS_OWN_SANDBOX`, each time naming the next executor (`--ignore-sandbox-tools` sends it anyway); debuggers and memory tools that need another process's task port (`lldb`, `vmmap`, Instruments) do not work inside a round; and a command that prints nothing for an hour ends the round.

### A usage limit

A round stopped by a usage limit ends ERROR, and `wait` prints `USAGE_LIMIT` with the reset: a time in UTC for GLM (which prints UTC+8), a span such as "4 days" for Cursor. If the reset is within about 45 minutes, wait for it and `followup` on the same slug: the round resumes its session and its uncommitted work; when `followup` finds no session (the run died before it started one), `create` on the same slug and runner again. Otherwise take the next rung (`executors --after`; `inline` means you). *(evidence: runs that resumed after a GLM reset lost ~25 minutes; GLM prints its reset time in UTC+8)*

`wait` and `status` record the limit for every session on the machine (`limits.json` beside the config): `keryx.py executors` leaves that runner out, says until when, and lists it again once the reset has passed. Take every new round and slice from `keryx.py executors`, never from the runner the last round used. `create` and `followup` refuse a runner at its limit and name the next rung, before a worktree or a round folder exists. A limit that lifts early (the owner upgraded the plan) stays until its recorded time: pass `--ignore-limit`, or delete that runner's entry from `limits.json`. *(evidence: the owner had to say "glm is free again" or "glm is back" 8 times in a week; 8 GLM rounds started into a limit another round had already hit)*

A provider's 429 is a rate limit, not a spent quota: `wait` retries the round itself with the same brief, after two minutes and then after four (`--rate-wait`, `--rate-retries`), and only then ends ERROR and records the limit, so the next rung takes over. *(evidence: 9 of 10 provider errors were a 429; after 4 of them the provider answered again within 11 minutes, and two longer episodes lasted past 14 and 19 minutes)*

For a provider that limits how many rounds run at once, the owner sets a cap in `config.json`, `"maxParallel": {"<runner>": 2}`: `create` and `followup` refuse a round past it, counted over every repository under the config's `roots`, and name the next rung. No cap is set by default. *(owner; evidence: 5 of the 9 rate limits hit while no other keryx round ran on that provider, so a cap is not what stops them)*

`keryx.py setup --budget on` adds an **Executors** row to `progress`. Each ChatGPT login's meter gives the percentage left in its tightest window, with readings cached for up to 10 minutes. Other executors show a recorded limit or just their name when quota is unknown. While the budget is on, an exhausted window from the login's meter takes precedence over the round's usage-limit message. Use `keryx.py budget [--json]` for fresh readings and each executor's plan, quota, reset time and source. The command also works with the budget off, which is the default. With the budget on, each finished round also saves `cost.json` (meter difference, tokens, minutes) in its round folder and adds a line to `costs.jsonl` beside the config; `budget` shows the learned estimate for an IMPLEMENT-sized (M) round. A round that ran while another slug held a reservation on the same login is marked `overlap` and teaches no estimate; `mark` records a subagent round's cost (minutes only) the same way.

With the budget on, pick the executor for a round with `keryx.py executors --mode <MODE> --size <S|M|L>` (size defaults to M). It lists the executors that are available, best first: those whose cautious cost (p80 of the learned estimate) fits what is left in the 5 h and the weekly window (less what running rounds hold), the higher pressure first (the burn rate needed to use the weekly window before its reset, over the rate the login can manage), then the tightest fit; then those with no meter or estimate yet, in ladder order; then those that must wait for a reset. One reason line per executor goes to stderr. A meter that shows room clears a stale limit record for that login; `--mode` reads every meter fresh. A login left out for an exhausted or blocked meter gets one stderr line saying why. `create` and `followup` on a ChatGPT login hold the round's p80 in `reservations.json` beside the config until `wait` ends the round; a hold older than 3 hours is ignored, so a crashed wait cannot starve an executor. `--mode` takes the first mode word, so `TESTS-ONLY then IMPLEMENT` is TESTS-ONLY. An executor with no estimate yet and under 25% left in a window ranks after other unknown ones. With the budget off, `--mode` and `--size` change nothing.

Each login's reset credits show in `budget` as `credits` (available count) and `creditExpires` (soonest expiry). When no executor fits, `executors --mode` spends a login's credit only if its weekly window is used up and the credit would expire within 3 days, and only under the owner's `reset-credits allow` grant (default `ask`: it prints `keryx.py budget --spend-credit <name>` instead). Each spend is logged to `credits.jsonl` beside the config, never with the credit id. `keryx.py budget --spend-credit <name>` is the owner's own command: it spends that login's soonest-expiring available credit and is refused inside an executor round.

Use `keryx.py executors --slug <slug> --size <S|M|L>` with the optional `trial` config block (`name`, `arms`, `sizes`, `seed`, `until`) to put the run's assigned arm first when the trial covers that size and the arm is available. Each slug's `trial.json` records its assignment or exclusion, and later selections reuse an assigned arm while the trial name and arm still match.

### When a plan ends

`setup --ends RUNNER=DATE` saves that runner's plan end in `config.json` (a date alone means 23:59:59Z that day, a full `YYYY-MM-DDTHH:MM:SSZ` is kept as given, `RUNNER=none` clears it, and the flag repeats). From that moment the runner is left out wherever a usage limit would leave it out, and every message says `plan ended <time>`; `create` and `followup` refuse it and name the next rung. During the last 24 hours a round of that runner that ends ERROR records the plan as ended no matter what the round printed, and `wait` prints the next `create` after an ERROR; a switch to a different worktree after ERROR or EXPIRED carries the uncommitted files along, while after CANCELLED or STALLED they stay in the old worktree.

### The plan that resets first

A plan's unused quota lapses at its reset. When the owner turns on the reset order (`config.json` `"order": "resets"`), `keryx.py executors` lists first the executor whose plan resets soonest, then the next; executors without a reset date follow in the saved order, and a runner at its usage limit is still left out. Its stderr names each executor's next reset. Ask the owner for each plan's next reset in UTC and how often it repeats, and save it with `setup --order resets --reset <runner>=<date or time>/<month|week>` (no period for a one-off, `<runner>=none` to drop one); keryx rolls the dates forward itself. `--order ladder` turns it off and keeps the dates. The dates come from the owner, never from a provider. *(owner; evidence: on 2026-11-04 every round went to GLM, whose quota resets on 11-11, while Cursor's lapses on 11-06)*

### On any executor error, the next rung

A round that ends ERROR, EXPIRED or CANCELLED, a dispatch that fails, or a run that stalls a second time moves to `keryx.py executors --after <runner>` on the same slug: `create --slug <same> --runner <next> --prompt-file <brief>` keeps the plan, the locks, the base and the round count and starts from the last executor's commits (from GitHub's copy only: the cloud rung refuses commits that exist only here). A first stall usually left its commits: fetch, check, and follow up once on the same executor. Log the switch with its reason. *(owner; evidence: five runs re-created their slugs by hand after an executor stopped)*

## Cursor adapter

```bash
python3 "$SKILL_DIR/scripts/keryx.py" setup [--detect | --executors subagent,cli,glm]   # once per machine
python3 "$SKILL_DIR/scripts/keryx.py" setup --ends cli=2026-12-23   # plan end; a date is 23:59:59Z, RUNNER=none clears
python3 "$SKILL_DIR/scripts/keryx.py" setup --order resets --reset cli=2026-11-06/month   # soonest reset first; --order ladder = off
python3 "$SKILL_DIR/scripts/keryx.py" executors [--after <runner>] [--mode <MODE> --size <S|M|L>]   # the ladder, or the next rung; the budget ranks it by cost
python3 "$SKILL_DIR/scripts/keryx.py" preflight            # every FAIL blocks; it lists the models
python3 "$SKILL_DIR/scripts/keryx.py" preflight --runner glm   # key, endpoint, and a one-line probe answered by GLM
python3 "$SKILL_DIR/scripts/keryx.py" preflight --runner <provider>   # a declared provider: codex, key file, one probe run
python3 "$SKILL_DIR/scripts/keryx.py" create --slug S --prompt-file <state>/rounds-in/01.md --model <id> --ref <base sha>
python3 "$SKILL_DIR/scripts/keryx.py" wait --slug S        # run in the background; you are notified (not for subagents)
python3 "$SKILL_DIR/scripts/keryx.py" mark --slug S --status ERROR   # a subagent round that failed
# wait and mark --status FINISHED print this CHECK block, so steps 1, 3 and 5 are read from it rather than typed; step 4 (re-run the tests yourself) is unchanged
python3 "$SKILL_DIR/scripts/keryx.py" fetch --slug S       # its head into refs/keryx/S
python3 "$SKILL_DIR/scripts/keryx.py" locked --slug S [--ref R]   # every locked block must be ok
python3 "$SKILL_DIR/scripts/keryx.py" gates --slug S [--ref R]    # architecture gates the diff changed
python3 "$SKILL_DIR/scripts/keryx.py" followup --slug S --prompt-file <state>/rounds-in/02.md
python3 "$SKILL_DIR/scripts/keryx.py" scrub --slug S       # strip the attribution trailer before anything leaves
python3 "$SKILL_DIR/scripts/keryx.py" review-brief --slug S [--risk]   # the fresh reviewer's brief and how to dispatch it
python3 "$SKILL_DIR/scripts/keryx.py" report --slug S                  # draft docs/keryx/<date>-S.md for the owner to read
python3 "$SKILL_DIR/scripts/keryx.py" finish --slug S [--head R] [--findings-only]   # FINISHED, or what the run still lacks
```

For Cursor, pick the cheapest model preflight lists that has done this kind of work. For GLM, `create --runner glm` with no `--model` runs glm-5.3; a provider runs the model its entry declares; every other command takes only `--slug`, since the loop remembers its runner. Never poll in short loops; while it runs, prepare the QA script and the review package. *(owner; fact)*

## The brief

A worker cannot ask you anything mid-run, so a brief with a missing field is not sent. *(evidence)*

Write the brief with the file tool, never through the shell: an unquoted heredoc runs every backtick span in the brief as a command. *(evidence: a brief that said never to run `git stash` and `git add -A` ran both in the main checkout)*

```markdown
Mode: TESTS-ONLY | IMPLEMENT | FIX | QA
Goal: <one sentence>
The plan: <PLAN.md pasted in full>
Rules: work only in this worktree; do not push; do not edit the locked tests or any architecture gate (guard tests, import contracts, dependency rules, lint and CI config) unless the plan says so; use the plan's terms for new
names and keep domain code free of framework, database and provider imports; no co-author or
"generated with" trailers; do not start subagents; run the commands below and paste their real output;
start no long-lived process (dev server, watcher): a check that needs a server runs through a test runner that
starts and stops it, and anything you did start is stopped before your final report; commit before the final
report: uncommitted work does not count.
TESTS-ONLY: add the locked tests exactly as written, run them, commit as `test: …`; write no fix.
IMPLEMENT: make the locked tests and the done-when commands pass; commit as `fix: …` / `feat: …`.
FIX: the findings below, verbatim; every rule above still holds.
QA: change no product code. Work through the case list below on the surface named, one case at a time; for each,
save what you sent and what came back under the evidence folder named, and report `as expected` or `DIFFERENT`
with the file. Never print a credential; create only test data, and delete it before your final report.
Report (your last message): first line `Status: DONE | DONE_WITH_CONCERNS | NEEDS_CONTEXT | BLOCKED`,
then the commands you ran with their output, then the files you changed.
```

Exact values (numbers, strings, signatures) appear once, in the plan. A follow-up repeats every rule still in force: follow-ups silently drop the ones they leave out. *(evidence: a FIX round without the commit line finished DONE with everything uncommitted)*

## Order

1. **Tests first.** Run 1 is TESTS-ONLY. Then `fetch`, `locked`, and read the failing output yourself: each test must fail on the base for the reason the plan states. A test that passes, or fails on a typo or a missing fixture, is a plan defect: fix the plan, log the ruling, run 1 again. *(evidence)*
2. **Implement** as a follow-up on the same agent: it keeps its context and its build cache. A Claude subagent gets TESTS-ONLY and IMPLEMENT in one brief, as two commits; check red at the test commit. Its next round (a FIX) is `followup`, after `mark` closed the last one: dispatch a fresh `keryx:executor` with the new brief in the same worktree. *(evidence)*
3. **Status.** DONE → check. DONE_WITH_CONCERNS → read the concerns first. NEEDS_CONTEXT → supply it in a follow-up. BLOCKED → more context, a stronger executor, a smaller slice, or a corrected plan; never the same request unchanged. *(borrowed)* A run that errors or times out is not a report: read its events and retry once as fits the cause. Never set `wait --timeout` below its default for an IMPLEMENT or FIX round: a long run is not a stalled one, and silence and stuck tool calls have their own clocks. *(evidence: a 90-minute cap stopped a GLM round mid-implementation with nothing committed)* `wait` bounds every run with three clocks: 10 silent minutes with nothing in flight, 60 minutes for one tool call, and `--timeout` for the whole run; past any of them it saves what was running (`processes.txt`, credentials masked), stops the run with everything it started, and returns `STALLED` (exit 4) or a timeout (exit 3). A run that reported its result but did not exit is stopped after a minute and counts as finished. Seen: two executors finished, left dev servers running and never reported, because the CLI waits on everything a run leaves behind. A stalled run's commits are usually all there: `fetch`, check, and follow up only for what is missing. Live QA on a running server is the coordinator's job, not the executor's. *(evidence)*

## Escalation

Two failed fix rounds on the same finding move it one rung up the ladder (`create --slug <same> --runner <next> --escalate --prompt-file <brief>`); past the last executor, to you. Log each step with its reason. Code you write yourself still gets the fresh review. *(owner)*

Before a third attempt on one problem, write down the premise the failed attempts share and test it directly. *(evidence)*

## Parallel slices (L)

Up to 3 at once, each named `<slug>-<name>` and listed in the plan's Slices so the report counts its rounds, never two on the same file, spread across the configured executors when there are several. Merge each finished slice into your integration branch before the next depends on it. *(owner)*

## Taking turns

`keryx.py turn KIND [--first] [--wait SECONDS] [--as LABEL] -- COMMAND` holds one place for KIND and then runs COMMAND; `keryx.py turn status` lists the holders, then who waits, since when and why (no place, or too little free memory). Whoever came first goes first, per kind; `--first`, for a production fix or a hotfix only, goes before everything that waits and stops nothing that runs. A kind with a memory setting (`minFreeMb` or `maxMemMb`) takes one waiting command per label (`--as`, else the tmux window): the second is told so at once and exits 75. Places come from `turns` in config.json (`dir`, and `kinds` with `places`, `minFreeMb`, `nice` and `maxMemMb`, which runs the command in a systemd scope of its own that is killed at that limit with exit 137, so a runaway build dies alone; where `systemd-run --user` does not work the command runs without a limit and says so); with no `kinds`, every kind has one place, and the lock files are the same ones a shell helper locks with flock (it shares the places, but does not stand in the queue). The command's own exit code comes back, and a full kind waits (an hour by default, `--wait 0` tries once) and exits 75 when nothing ran.
