#!/usr/bin/env python3
"""keryx adapter: start and follow the executor of each slice (the Cursor CLI, a GLM Coding Plan, a Claude subagent, a Cursor Cloud Agent) from the coordinator's session.

Claude Code is the coordinator. This script starts and follows the implementer
and reads its git output; every judgement (plan, review, QA, merge) stays with
the coordinator. Two runners do the implementing:

  cli    (default) the Cursor CLI in headless mode on this machine
         (`agent -p --force`, https://cursor.com/docs/cli/headless), in its own
         git worktree <repo>/.worktrees/cursor-<slug> on branch cursor/<slug>.
         Draws from the plan's included usage. Commits stay local; nothing is pushed.
  cloud  a Cursor Cloud Agent through the Cloud Agents API v1
         (https://cursor.com/docs/cloud-agent/api/endpoints). Commits land on a
         remote cursor/* branch. Needs prepaid credit on the X Subscription.
  glm    Claude Code in headless mode (https://code.claude.com/docs/en/headless) against
         Z.ai's GLM Coding Plan endpoint (https://docs.z.ai/devpack/tool/claude), for when
         Cursor's usage is spent. Same worktree model: .worktrees/glm-<slug>, branch glm/<slug>.
  subagent  a Claude subagent the coordinator dispatches itself with the keryx executor agent;
         it needs no key and no install, so it is the whole ladder when nothing is configured.
         `create --runner subagent` prepares its worktree (.worktrees/sub-<slug>, branch sub/<slug>)
         and loop state but starts no process; the coordinator marks the round's outcome with `mark`.
         The subagent's worktree cannot push (a per-worktree push URL goes nowhere).
  <name>  a provider declared in config.json ("providers"), run through a provider runner of its own.
         "runner": "codex" runs `codex exec` against that provider's API ({"baseUrl": …, "keyFile": …,
         "model": …}); instead of baseUrl and keyFile it may name "codexHome": a Codex home where the
         owner ran `codex login` with a ChatGPT account; no API key is used and keryx owns that home's
         config.toml. "runner": "vibe" runs the official Mistral Vibe CLI headless ({"keyFile": …,
         "model": …}), so its rounds draw the plan's Vibe allowance where a Codex provider on the same
         key would draw the API allowance. Same worktree model: .worktrees/<name>-<slug>, branch
         <name>/<slug>. A codex provider's key is passed only as $KERYX_CODEX_API_KEY in the executor's
         own CODEX_HOME; a Vibe provider's key is in no environment and no argument: the sandboxed
         CLI reads it once, through its own credential command, from a pipe that a launcher outside
         the sandbox feeds. It is never printed.

The ladder of executors a machine has, in the order to try them, is saved once with `setup`;
after a failed run, `create` on the same slug hands it to the next executor (the last rung is
"inline": the coordinator writes the code itself).

State lives in <main checkout>/.keryx/runs/<slug>/: per repository, shared by its worktrees,
ignored by git through .keryx/.gitignore, and outside .git, a protected path where an agent's
writes prompt or are denied. Runs started before 1.2 keep <git-common-dir>/cursor-loop/<slug>/.

Usage (run from inside the target repository):
  keryx.py preflight [--runner cli|cloud|glm|subagent|<provider>]
  keryx.py setup     [--executors LIST] [--order ladder|resets] [--reset RUNNER=WHEN[/EVERY]]
                     [--research AGENT|none] [--detect]
                     (save this machine's ladder and its research agent; probe what works here)
  keryx.py research  [--slug SLUG] [--timeout SECONDS] QUESTION
                     (ask the research agent; with none set, the session researches the question itself)
  keryx.py executors [--after RUNNER]                (the ladder still available; the next executor after a runner)
  keryx.py remember [--repo] NOTE                   (keep a choice or trap for later runs; never a secret)
  keryx.py recall                                   (print the user's and this repository's keryx memory)
  keryx.py outcomes  [--repo PATH]... [--json]      (first-pass acceptance and failures per executor, from the rounds
                    already written. A slice is a slug with a FINISHED round whose mode contains IMPLEMENT;
                    it is first-pass when no round's mode contains FIX and none ended ERROR, STALLED or
                    CANCELLED. A round whose mode is QA does not count against first-pass. Read-only.
                    --repo reads PATH/.keryx/runs and needs no git checkout; repeated, the counts add up.)
  keryx.py spend     [--root DIR]... [--since ISO] [--until ISO] [--json]
  keryx.py turn      KIND [--first] [--wait SECONDS] [--as LABEL] -- COMMAND...
                     (one shared place for KIND, first come first served, then run COMMAND; --first is for a
                     production fix; `turn status` lists who holds a place and who waits)
  keryx.py mark --slug S --status STATUS [--no-check]   (close a subagent round: FINISHED, ERROR, STALLED, CANCELLED)
  keryx.py models    [--runner cli|cloud|glm]
  keryx.py create    --slug S --prompt-file F [--runner cli|cloud|glm|subagent|<provider>] [--model ID] [--ref REF]
                    [--env NAME=value]... [--param id=value]... [--mode agent|plan] [--image P]...
                    [--escalate]
                    (local runners only: --env; cloud-only: --param --image; on a failed run,
                    re-create switches to the new executor on the same slug; --escalate also takes
                    over a finished one)
  keryx.py followup  --slug S --prompt-file F [--mode agent|plan]
  keryx.py wait      --slug S [--timeout SECONDS] [--no-check]
  keryx.py status    --slug S
  keryx.py fetch     --slug S
  keryx.py gates     --slug S [--ref REF]  (did the run touch an architecture or CI gate file?)
  keryx.py locked    --slug S [--ref REF]  (check locked test blocks against the implementer's head;
                    --ref checks a commit `fetch` cannot read, e.g. a subagent's branch)
  keryx.py mark      --slug S --status FINISHED|ERROR|STALLED|CANCELLED [--no-check]   (record a subagent round's outcome)
  keryx.py cancel    --slug S
  keryx.py scrub     --slug S                (cli: strip Cursor's attribution trailer from local commits)
  keryx.py artifacts --slug S [--download]   (cloud)
  keryx.py usage     --slug S                (cloud)
  keryx.py archive   --slug S                (cloud)
  keryx.py log       --slug S PHASE DECISION WHY EVIDENCE RESULT [--from SLUG:ROW]
                    (the coordinator's own row; --from closes that open follow-up as started as this slug)
  keryx.py review-brief --slug S [--base REF] [--head REF] [--risk] [--hotfix]   (write the fresh reviewer's brief;
                        print how to dispatch it)
  keryx.py report    --slug S [--head REF]   (draft docs/keryx/<date>-<slug>.md, the run report the coordinator fills in)
  keryx.py finish   --slug S [--head REF] [--findings-only]   (the run is finished only when this prints FINISHED;
                    --findings-only: a findings-only review changes nothing, so no run report)

Every command that changes loop state appends a row to <state>/decisions.tsv (one tab-separated row
per decision); the coordinator adds its own rows with `keryx.py log`.

Cloud runner: the API key comes from $CURSOR_API_KEY or the macOS keychain item
"cursor-api-key"; it is never printed or written to disk by this script.
CLI runner: uses the CLI's own login (`agent login`).
GLM runner: the plan key comes from $GLM_API_KEY or ~/.config/glm/coding-plan.key; it is never printed
or written into the state dir by this script.
Provider runner: the key comes from the provider's keyFile in config.json; it is never printed or
written to disk by this script. A codex provider's key reaches the executor only as $KERYX_CODEX_API_KEY
in the environment of its own CODEX_HOME. A Vibe provider's key is in no environment and no argument
(any process of the same user can read another's environment): the sandboxed CLI reads it once,
through its own credential command, from a pipe that a launcher outside the sandbox feeds.
"""

from __future__ import annotations

import argparse
import base64
import calendar
import contextlib
import contextvars
import datetime as dt
import fnmatch
import functools
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import secrets
import selectors
import shlex
import shutil
import signal
import stat
import subprocess
import statistics
import sys
import tempfile
import textwrap
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = os.environ.get("CURSOR_API_BASE", "https://api.cursor.com")
USER_AGENT = "keryx/1.2"
TERMINAL_RUN_STATES = {"FINISHED", "ERROR", "CANCELLED", "EXPIRED"}
KEYCHAIN_SERVICE = "cursor-api-key"
DEFAULT_CLI_MODEL = "grok-4.7-xhigh"

# Commands the CLI implementer may never run, even with --force (the CLI honours
# explicit denies: https://cursor.com/docs/cli/reference/parameters, --force).
# The base is the command's first token (https://cursor.com/docs/cli/reference/permissions).
CLI_DENY = [
    "Shell(kubectl)", "Shell(helm)", "Shell(argocd)", "Shell(ssh)", "Shell(scp)", "Shell(sftp)",
    "Shell(rsync)", "Shell(gh)", "Shell(security)", "Shell(sudo)", "Shell(sops)", "Shell(vercel)",
    "Shell(wrangler)", "Shell(flyctl)", "Shell(aws)", "Shell(gcloud)",
]
# A push from the implementer's worktree goes nowhere: git reads these as
# config overrides for every git command the CLI starts.
NO_PUSH_ENV = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "remote.origin.pushurl",
    "GIT_CONFIG_VALUE_0": "https://push-disabled.invalid/keryx",
}

# Runners that work in a local worktree on this machine, and each one's worktree and branch prefix
# (sub/<slug> for a Claude subagent, which the coordinator dispatches itself).
LOCAL_RUNNERS = ("cli", "glm", "subagent")
WORKTREE_PREFIX = {"cli": "cursor", "glm": "glm", "subagent": "sub"}
# The GLM runner is Claude Code on the Coding Plan's own Anthropic endpoint; the general API endpoint would bill the
# pay-as-you-go balance instead (https://docs.z.ai/devpack/tool/claude). A plan bought on Zhipu's China platform
# answers on open.bigmodel.cn; $GLM_BASE_URL or ~/.config/glm/base-url picks it.
GLM_BASE_URLS = ("https://api.z.ai/api/anthropic", "https://open.bigmodel.cn/api/anthropic")
DEFAULT_GLM_MODEL = "opus"
GLM_ENV = {
    # Z.ai's manual Claude Code setup (docs.z.ai/devpack/tool/claude, checked 2026-10-26).
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.3[1m]",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "glm-5.3[1m]",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash[1m]",
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "1000000",
    "API_TIMEOUT_MS": "3000000",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_AUTOUPDATER": "1",
}
EXECUTOR_ENV = {"KERYX_EXECUTOR": "1"}
# The model behind this runner is a third party's: it gets the repository, never the owner's credentials.
SECRET_ENV = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.I)
# Deny rules block in every permission mode, bypassPermissions included (https://code.claude.com/docs/en/permission-modes).
GLM_DENY = [f"Bash({c} *)" for c in (
    "kubectl", "helm", "argocd", "ssh", "scp", "sftp", "rsync", "gh", "security", "sudo", "sops", "vercel",
    "wrangler", "flyctl", "aws", "gcloud", "git push",
)] + [f"Bash({c})" for c in ("kubectl", "ssh", "gh", "vercel", "env", "printenv")] + [
    "Read(~/.ssh/**)", "Read(~/.config/glm/**)", "Read(~/.kube/**)", "Read(~/.cursor/**)",
    "Edit(~/.config/keryx/**)",
    "Read(~/Library/Application Support/com.vercel.cli/**)",
    # A third party's model reads no run (a run's QA evidence and reproductions can show real people) and not
    # the repository's memory; its own config lives in .keryx/glm/<slug>/, beside the runs and still readable
    # to the executor that reads its large tool outputs back from it.
    "Read(**/.keryx/runs/**)", "Read(//**/.keryx/runs/**)",
    "Read(**/.keryx/memory.md)", "Read(//**/.keryx/memory.md)",
    # Seen 2026-10-25: a GLM run printed the non-secret lines of a checkout's .env.local while debugging.
    "Read(**/.env)", "Read(**/.env.*)", "Read(//**/.env)", "Read(//**/.env.*)", "Edit(**/.env*)", "Edit(//**/.env*)",
    "Bash(cp *.env*)", "Bash(cat *.env*)", "Bash(grep *.env*)", "Bash(source *.env*)",
]
# A provider declared in config.json ("providers") runs on this machine through a runner of its own:
# `codex exec` (runner "codex") against the provider's API, or the official Mistral Vibe CLI (runner
# "vibe", headless), whose rounds draw the plan's Vibe allowance. A codex provider's key file is named
# in the config, and the key itself reaches the executor only as $KERYX_CODEX_API_KEY in the
# environment of its own CODEX_HOME. A Vibe provider's key is in no environment and no argument: the
# sandboxed CLI reads it once, through its own credential command, from a pipe that a launcher outside
# the sandbox feeds, and the shell that CLI hands the model unsets the placeholder.
PROVIDER_RUNNERS = ("codex", "vibe")
CODEX_KEY_ENV = "KERYX_CODEX_API_KEY"
CODEX_METER_TIMEOUT = 20
# The pinned Mistral Vibe CLI, the wrapper that is its shell tool, and the macOS sandbox that seals
# a Vibe round's key file: without a usable sandbox a Vibe round is refused before it starts.
VIBE_PIN = "mistral-vibe==3.2.1"
VIBE_PYTHON = "3.14"
VIBE_KEY_ENV = "MISTRAL_API_KEY"
VIBE_SHELL = "keryx-shell"
VIBE_SANDBOX = "/usr/bin/sandbox-exec"
# With no MISTRAL_API_KEY in its environment the CLI looks into the macOS Keychain; this placeholder
# (it looks like no key: no run of 32 or more letters and digits) keeps it out, and no variable of a
# round holds a key.
VIBE_KEY_PLACEHOLDER = "keryx-vibe-round-holds-no-key"
VIBE_KEYS = "keys"
# A provider name is no built-in executor (EXECUTORS): lowercase, 2-31 characters, a letter first.
PROVIDER_NAME = re.compile(r"[a-z][a-z0-9-]{1,30}")
# codexConfig may carry any scalar Codex setting except the ones keryx writes itself.
CODEX_OWNED_CONFIG = ("model_provider", "model_providers", "model", "model_reasoning_effort", "sandbox_mode",
                      "approval_policy", "shell_environment_policy", "cli_auth_credentials_store", "features")
# A login provider names a Codex home (`codexHome`) where the owner ran `codex login` with a ChatGPT account.
# keryx owns that home's config.toml (this first line marks it) and never reads or writes its auth.json.
LOGIN_HOME_MARK = "# keryx writes this file for a provider's ChatGPT login; edit config.json instead"


class LoopError(RuntimeError):
    """A failure the coordinator must see; never swallowed."""


# ---------------------------------------------------------------- credentials (cloud)


def api_key() -> str:
    key = os.environ.get("CURSOR_API_KEY", "").strip()
    if key:
        return key
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError as exc:
        raise LoopError("no CURSOR_API_KEY and no macOS `security` tool to read the keychain") from exc
    if out.returncode != 0 or not out.stdout.strip():
        raise LoopError(
            "no Cursor API key: set CURSOR_API_KEY or store it with "
            f"`security add-generic-password -a \"$USER\" -s {KEYCHAIN_SERVICE} -w`"
        )
    return out.stdout.strip()


# ---------------------------------------------------------------- http (cloud)


def _request(method: str, path: str, body: dict | None = None, *, accept: str = "application/json",
             extra_headers: dict | None = None, timeout: float = 60):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    token = base64.b64encode(f"{api_key()}:".encode()).decode()
    headers = {"Authorization": f"Basic {token}", "Accept": accept, "User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    headers.update(extra_headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout)


def call(method: str, path: str, body: dict | None = None, *, timeout: float = 60) -> dict:
    try:
        with _request(method, path, body, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:2000]
        raise LoopError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise LoopError(f"{method} {path} -> network error: {exc.reason}") from exc
    return json.loads(raw) if raw else {}


# ---------------------------------------------------------------- git + state


def git(*args: str, cwd: str | Path | None = None, check: bool = True) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True, cwd=cwd)
    if check and out.returncode != 0:
        raise LoopError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout.strip()


def normalize_repo_url(remote: str) -> str:
    """git@github.com:o/r.git, ssh://git@github.com/o/r, https://github.com/o/r.git -> https://github.com/o/r"""
    remote = remote.strip()
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+?)(?:\.git)?/?$", remote)
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    m = re.match(r"^https?://(?:[^@/]+@)?([^/]+)/(.+?)(?:\.git)?/?$", remote)
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    raise LoopError(f"cannot turn remote {remote!r} into a repository URL")


def common_dir() -> Path:
    common = Path(git("rev-parse", "--git-common-dir"))
    return common if common.is_absolute() else (Path.cwd() / common).resolve()


def main_worktree() -> Path:
    """The repository's main checkout, where .keryx/ lives, in every layout: this checkout when its git
    dir is the common dir (the main checkout itself, a separate git dir, a submodule), the folder above
    a .git common dir (a linked worktree), the checkout the common dir's config names (a submodule's
    worktree: core.worktree, in the shared config or, once the settings move, the main worktree's own
    config.worktree), else the bare repository's own folder, which its worktrees share — and
    which no other bare repository in the same folder shares with it. Paths are compared resolved,
    because git prints each one as it found it."""
    common = common_dir().resolve()
    current = Path(git("rev-parse", "--absolute-git-dir")).resolve()
    if current == common:
        top = git("rev-parse", "--show-toplevel", check=False)
        if top:
            return Path(top).resolve()
    if common.name == ".git":
        return common.parent.resolve()
    worktree = git("config", "--file", str(common / "config"), "--get", "core.worktree", check=False)
    if not worktree:  # extensions.worktreeConfig moved it into the main worktree's own file (keryx does too)
        worktree = git("config", "--file", str(common / "config.worktree"), "--get", "core.worktree", check=False)
    if worktree:
        named = Path(worktree)
        return (common / named).resolve() if not named.is_absolute() else named.resolve()
    return common


def state_root() -> Path:
    return main_worktree() / ".keryx" / "runs"


def legacy_root() -> Path:
    """Where a run started before 1.2 lives: under the git common dir, which nothing writes to now."""
    return common_dir() / "cursor-loop"


SLUG_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")


def slug_dir(slug: str, *, must_exist: bool = True) -> Path:
    if not SLUG_PATTERN.fullmatch(slug):
        raise LoopError("slug must be lowercase letters, digits and dashes (1-61 chars)")
    d = state_root() / slug
    try:
        legacy = legacy_root() / slug
    except LoopError:  # no repository here (state_root may be pointed elsewhere): no legacy run either
        pass
    else:
        if legacy.is_dir():
            # A trial record lives in the current layout even when the round still lives in the old one.
            if not d.is_dir() or all(p.name == "trial.json" or p.match(".trial-*.tmp") for p in d.iterdir()):
                d = legacy
    if must_exist and not (d / "agent.json").exists():
        raise LoopError(f"no loop state for {slug!r} at {d} (run `create` first)")
    return d


def ensure_ignored(folder: Path) -> None:
    """Before anything is written into `folder` (the .keryx folder the run root sits in, or .worktrees), its
    .gitignore exists with exactly `*` (created if missing, never overwritten), so git status never shows a
    run's files or an executor's worktree. The folder itself is passed in, so this needs no repository around
    the current directory."""
    ignore = folder / ".gitignore"
    if not ignore.exists():
        folder.mkdir(parents=True, exist_ok=True)
        ignore.write_text("*\n")


def repo_relative(path: Path) -> str:
    """A path relative to the repository's main checkout (.keryx/runs/<slug>/… for a run, or
    .git/cursor-loop/<slug>/… for one started before 1.2): a folder outside the checkout is named
    with ../ segments — never an absolute path, never an exception. The path is resolved first, so a
    checkout reached through a symlink is still named from the checkout itself."""
    return os.path.relpath(Path(path).resolve(), main_worktree())


LOCAL_PATH = "<!-- a local path was here -->"
# Any other absolute path: segments with no spaces, brackets or colons in them (a compiler's "file.py:3" ends
# before the colon, and each PATH entry is its own match), and a leading "/" that starts a path of its own —
# after a space, "=", ">", ":" or a flag ("-I/tmp"), or the "//" of a file:// URL — not one glued into a word
# or a URL's host ("example.com/tmp"), which is why the lookbehind stops a match only after two word characters.
ANY_ABSOLUTE_PATH = re.compile(r"(?<!\w\w)(?<![.~])/[^\s/`'\"()\[\]{}<>|;,:]+(?:/[^\s/`'\"()\[\]{}<>|;,:]+)*")
# The system's own programs, libraries and devices, which name no person's files: "2>/dev/null" and "/usr/bin/env"
# say nothing private, so they stay as they are. Only these: /System/Volumes/Data is the user's data volume on
# macOS, /usr/home is FreeBSD's home folder, and /usr/local, /usr/share/nginx, /dev/shm, /etc and /Library can
# name a client (found by the second and third reviews).
SYSTEM_PATHS = ("/bin/", "/sbin/", "/lib/", "/lib64/", "/usr/bin/", "/usr/sbin/", "/usr/lib/", "/usr/libexec/",
                "/usr/include/", "/proc/self/", "/System/Library/")
SYSTEM_DEVICES = ("/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", "/dev/tty", "/dev/stdin", "/dev/stdout",
                  "/dev/stderr")


def strip_local_paths(text: str, checkouts: Path | list[Path], home: Path) -> str:
    """Text as a committed report may hold it: each checkout's path becomes repo-relative (its bare form
    becomes "."), then the home directory becomes "~", and every other absolute path whose first segment is a
    directory on this machine becomes a placeholder — a report names no local path. Each is replaced
    only where it ends at a path boundary: a "/", the end of the text, or anything but a character that
    continues a path name ("." and "-" continue one only when a name character follows, so a path that
    ends a sentence is still replaced and a sibling folder that shares its name is left as it is)."""
    checkouts = [checkouts] if isinstance(checkouts, Path) else checkouts
    for path, inside, bare in [(c, "", ".") for c in checkouts] + [(home, "~/", "~")]:
        at_boundary = re.escape(str(path)) + r"(?!\w|[.-]\w)(/)?"
        text = re.sub(at_boundary, lambda m: inside if m.group(1) else bare, text)

    def hide(match: re.Match) -> str:
        path, kept = match.group(0), ""
        while path[-1:] == ".":  # a full stop can end the sentence, not the path
            kept = path[-1] + kept
            path = path[:-1]
        first = path.lstrip("/").split("/", 1)[0]
        system = path in SYSTEM_DEVICES or (path + "/").startswith(SYSTEM_PATHS)
        real = first and not system and os.path.isdir("/" + first)
        return LOCAL_PATH + kept if real else match.group(0)

    return ANY_ABSOLUTE_PATH.sub(hide, text)


def load_agent(d: Path) -> dict:
    return json.loads((d / "agent.json").read_text())


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tsv_cell(value) -> str:
    """One line, and no leading character a spreadsheet would run as a formula."""
    v = re.sub(r"[\t\n\r]", " ", str(value))
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


def append_log(d: Path, phase: str, decision: str, why: str, evidence: str, result: str) -> None:
    """Append a row to <state>/decisions.tsv (columns: ts phase decision why evidence result)."""
    append_log_rows(d, [(phase, decision, why, evidence, result)])


def append_log_rows(d: Path, rows: list[tuple[str, str, str, str, str]]) -> None:
    """Append rows in one write, all of them or none: what a full disk cut short is taken back. The log is locked
    meanwhile, so that never takes back another session's row."""
    d.mkdir(parents=True, exist_ok=True)
    text = "".join("\t".join(tsv_cell(c) for c in (now(), *row)) + "\n" for row in rows)
    with (d / "decisions.tsv").open("ab", buffering=0) as fh:
        with contextlib.suppress(ImportError):  # Unix only; the lock goes when the file closes
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        start = os.fstat(fh.fileno()).st_size
        if start == 0:
            text = "ts\tphase\tdecision\twhy\tevidence\tresult\n" + text
        data = text.encode()
        written = fh.write(data)
        if written != len(data):
            if os.fstat(fh.fileno()).st_size == start + written:  # without a lock, somebody's row may follow ours
                os.ftruncate(fh.fileno(), start)
            raise LoopError(f"could not write {d / 'decisions.tsv'}: the disk is full; nothing was logged")
    _summary_changed(d)


def rounds(d: Path) -> list[Path]:
    return sorted(p for p in (d / "rounds").glob("[0-9][0-9]") if p.is_dir())


def round_modes(d: Path) -> list[str | None]:
    modes = []
    for round_path in rounds(d):
        try:
            text = (round_path / "prompt.md").read_text()
        except OSError:
            modes.append(None)
            continue
        mode = brief_mode(text)
        modes.append(None if mode == "UNKNOWN" else mode)
    return modes


# A later row may retire an earlier one: "Ruling (replaces row 3): …" stands in for row 3.
REPLACES_ROW = re.compile(r"(?i)\breplaces row (\d+)\b")


def read_log_rows(d: Path) -> list[tuple[int, list[str]]]:
    """The run log's rows, each with its number: row N is the Nth line after the header. A malformed line
    keeps its number for the rows after it but is not returned."""
    log = d / "decisions.tsv"
    if not log.exists():
        return []
    return [(n, c) for n, c in enumerate((line.split("\t") for line in log.read_text().splitlines()[1:]), 1)
            if len(c) >= 6]


STANDARD_PHASES = {
    "intake", "size", "ground-truth", "plan", "dispatch", "execute", "check", "qa", "probe", "review",
    "ruling", "waiting", "answer", "next", "ci", "ship", "deploy", "release", "merge", "cleanup",
    "followup", "finish", "done", "note", "repro",
}
PHASE = re.compile(r"[a-z][a-z-]{1,19}")
FINISH_PHASE = re.compile(r"finish-[a-z][a-z0-9-]{1,19}")


def normalise_phase(phase: str) -> str:
    """The one spelling a program can read, before the shape is checked."""
    phase = phase.strip().lower()
    if phase in {"ground truth", "ground", "groundtruth"}:
        return "ground-truth"
    return phase


def standard_phase(phase: str) -> bool:
    return phase in STANDARD_PHASES or phase.startswith("finish-")


def run_size(rows: list[tuple[int, list[str]]] | Path) -> str | None:
    """The latest size row's letter, or None when that row does not parse. A run folder reads its own log."""
    if isinstance(rows, Path):
        rows = read_log_rows(rows)
    row = next((cells for _, cells in reversed(rows) if cells[1] == "size"), None)
    return _size_letter(row[2]) if row is not None else None


def _size_letter(decision: str) -> str | None:
    text = decision.strip()
    match = re.fullmatch(r"(?i)(?:size\s+)?([SML])(?:$|(?:\s*[,:]\s*|\s+[—–-]\s+|\s+\().*)", text)
    if not match:
        return None
    return match.group(1).upper()


def is_ruling(phase: str, decision: str) -> bool:
    """A ruling row: the phase says so, or the decision starts with "Ruling"."""
    return phase == "ruling" or decision.lower().startswith("ruling")


def _replaced_rows(rows: list[tuple[int, list[str]]]) -> set[int]:
    replaced = set()
    for _, c in rows:
        m = REPLACES_ROW.search(c[2])
        if m:
            replaced.add(int(m.group(1)))
    return replaced


def standing_rulings(rows: list[tuple[int, list[str]]]) -> list[tuple[int, list[str]]]:
    """The rulings that still stand: no later row names one as the row it replaces."""
    replaced = _replaced_rows(rows)
    return [(n, c) for n, c in rows if is_ruling(c[1], c[2]) and n not in replaced]


def deferred_rows(rows: list[tuple[int, list[str]]]) -> list[tuple[int, list[str]]]:
    """The rows marked deferred in their decision's label (the text before its first colon) — a row that only
    mentions the word later in its sentence is not one."""
    return [(n, c) for n, c in rows if "(deferred" in c[2].split(":", 1)[0].lower()]


def is_hotfix_run(rows: list[tuple[int, list[str]]]) -> bool:
    """A hotfix run: its log has an intake row that declares the lane as a field — `lane hotfix` at the start or after
    a separator (`size S · lane hotfix: …`, `size S, lane hotfix`) — never a mention inside a sentence: "not lane
    hotfix", or a follow-up's "the lasting fix behind the lane hotfix hf", is no hotfix."""
    return bool(hotfix_started(rows))


def hotfix_started(rows: list[tuple[int, list[str]]]) -> str:
    """The time of the run's first hotfix intake row, or "" when the run is not a hotfix."""
    stamps = [c[0] for _, c in rows if c[1] == "intake" and re.search(r"(?i)(?:^|[·,;|])\s*lane hotfix\b", c[2])]
    return min(stamps) if stamps else ""


def followup_rows(rows: list[tuple[int, list[str]]]) -> list[tuple[str, str]]:
    """The run's follow-up rows: phase `followup`, decision `<slug>: <what the lasting fix does>`, the slug matching
    the slug rule. A row in another shape is not a follow-up."""
    found = []
    for _, c in rows:
        m = re.fullmatch(r"([a-z0-9][a-z0-9-]{0,60}): (.+)", c[2]) if c[1] == "followup" else None
        if m:
            found.append((m.group(1), m.group(2)))
    return found


def followup_waived(rulings: list[tuple[int, list[str]]]) -> bool:
    """A standing ruling whose text after `Ruling: ` (or `Ruling (replaces row N): `) is `no follow-up — <why>`
    (case-insensitive; a dash, en dash, em dash or colon before the reason) waives the follow-up: the ruling says the
    hotfix itself is the lasting fix."""
    text_after = re.compile(r"(?i)^ruling(?: \(replaces row \d+\))?:\s*(.*)$")
    for _, c in rulings:
        m = text_after.match(c[2])
        # the phrase, a separator and a reason (`no follow-up — <why>`), not prose like "no follow-up run is open yet"
        if m and re.match(r"(?i)no follow-ups?(?:\s+[—–-]\s*|\s*:\s*)\S", m.group(1)):
            return True
    return False


_DROP_FOLLOWUP = re.compile(r"(?i)^ruling(?: \(replaces row \d+\))?:\s*drop follow-up ([a-z0-9][a-z0-9-]{0,60})(?![\w-])")


def standing_followups(rows: list[tuple[int, list[str]]], rulings: list[tuple[int, list[str]]]) -> list[tuple[str, str]]:
    """The follow-ups still asked for: every follow-up row, less those a standing ruling drops
    (`Ruling: drop follow-up <slug> — <why>`, for a row logged by mistake). `finish` checks these, the report names
    them, so the two never disagree."""
    dropped = {m.group(1) for _, c in rulings for m in [_DROP_FOLLOWUP.match(c[2])] if m}
    return [(slug, what) for slug, what in followup_rows(rows) if slug not in dropped]


def run_folders(d: Path, *, roots: list[Path] | None = None) -> list[Path]:
    """The run's own folder and its slices': every folder named <slug>-<name> beside it, in either layout, that
    the run itself names as a whole name (in its plan or in a cell of one of its rows) and whose log starts no
    earlier than this run's — a later, separate run that merely shares the prefix is not a slice. A run with
    no rows of its own counts no slices."""
    return [d] + _later_prefix_folders(d, roots=roots)[0]


def unnamed_later_runs(d: Path) -> list[Path]:
    """The later <slug>-<name> folders with executor rounds that the run does not name: perhaps slices of a plan
    that called them "slice A", perhaps separate runs. Neither counted nor dropped without a word: the report
    names them for the coordinator to settle (found by the second review)."""
    return [f for f in _later_prefix_folders(d)[1] if rounds(f)]


def _later_prefix_folders(d: Path, *, prospective: Path | None = None, roots: list[Path] | None = None,
                          include_unstarted: bool = False) -> tuple[list[Path], list[Path]]:
    """(named, unnamed): the <slug>-<name> folders, in either layout, whose log starts no earlier than the run's,
    split by whether the run names them. A prospective slice has no start time yet."""
    rows = read_log_rows(d)
    if not rows and prospective is None and not include_unstarted:
        return [], []

    def started_later(folder: Path) -> bool:
        first = read_log_rows(folder)
        return first[0][1][0] >= own if first else include_unstarted or not own

    own = rows[0][1][0] if rows else ""
    # a hotfix's follow-ups are separate runs, never its slices; an ordinary run has no follow-ups to set aside
    follow_ups = ({slug for slug, _ in standing_followups(rows, standing_rulings(rows))} if is_hotfix_run(rows)
                  else set())  # a row dropped by a ruling sets nothing aside
    follow_ups.discard(d.name)  # a row naming the run itself must not set its own later runs aside

    def a_follow_up(name: str) -> bool:  # the follow-up run, or one of its own slices
        return any(name == f or name.startswith(f + "-") for f in follow_ups)
    named = (d / "PLAN.md").read_text() if (d / "PLAN.md").exists() else ""
    named += "\n" + "\n".join("\t".join(c) for _, c in rows)
    later = []
    if roots is None:
        roots = [state_root()]
        try:
            roots.append(legacy_root())
        except LoopError:  # no repository here: only the state root can hold a slice
            pass
    for root in roots:
        later += [s for s in sorted(root.glob(f"{d.name}-*"))
                  if s.is_dir() and len(s.name) > len(d.name) + 1 and started_later(s) and not a_follow_up(s.name)]
    if (prospective is not None and prospective not in later and prospective.name.startswith(f"{d.name}-")
            and len(prospective.name) > len(d.name) + 1 and not a_follow_up(prospective.name)):
        later.append(prospective)
    is_named = [bool(re.search(rf"(?<![\w-]){re.escape(s.name)}(?![\w-])", named)) for s in later]
    return (sorted((s for s, n in zip(later, is_named) if n), key=lambda s: s.name),
            sorted((s for s, n in zip(later, is_named) if not n), key=lambda s: s.name))


def folder_rounds(folder: Path) -> tuple[int, int]:
    """(rounds, FIX rounds) in one run folder."""
    rs = rounds(folder)
    fixes = sum(1 for r in rs if (r / "prompt.md").exists()
                and any(line.startswith("Mode: FIX") for line in (r / "prompt.md").read_text().splitlines()))
    return len(rs), fixes


def current_round(d: Path) -> Path:
    rs = rounds(d)
    if not rs:
        raise LoopError(f"{d} has no rounds")
    return rs[-1]


def new_round(d: Path, prompt_file: str) -> Path:
    try:
        prompt = Path(prompt_file).read_text()
    except OSError as exc:
        raise LoopError(f"cannot read the brief {prompt_file}: {exc.strerror or exc}") from exc
    if not prompt.strip():
        raise LoopError(f"{prompt_file} is empty")
    r = d / "rounds" / f"{len(rounds(d)) + 1:02d}"
    r.mkdir(parents=True, exist_ok=False)
    (r / "prompt.md").write_text(prompt)
    _summary_changed(d, "reopen")
    return r


def read_prompt(prompt_file: str) -> str:
    text = Path(prompt_file).read_text()
    if not text.strip():
        raise LoopError(f"{prompt_file} is empty")
    return text


def prompt_payload(prompt_file: str, images: list[str]) -> dict:
    payload: dict = {"text": read_prompt(prompt_file)}
    if images:
        if len(images) > 5:
            raise LoopError("the API takes at most 5 images per prompt")
        payload["images"] = []
        for p in images:
            mime = mimetypes.guess_type(p)[0]
            if mime not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
                raise LoopError(f"{p}: unsupported image type {mime}")
            payload["images"].append({"data": base64.b64encode(Path(p).read_bytes()).decode(), "mimeType": mime})
    return payload


def pin_base(ref: str) -> str:
    """A full SHA as given; a remote branch or tag fetched fresh from origin; otherwise a local ref."""
    if re.fullmatch(r"[0-9a-f]{40}", ref):
        return ref
    fetched = subprocess.run(["git", "fetch", "--quiet", "origin", ref], capture_output=True, text=True)
    if fetched.returncode == 0:
        return git("rev-parse", "FETCH_HEAD")
    local = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], capture_output=True, text=True)
    if local.returncode == 0:
        return local.stdout.strip()
    raise LoopError(f"cannot resolve {ref!r}: not on origin ({fetched.stderr.strip()}) and not a local ref")


# ---------------------------------------------------------------- pure helpers (tested)


def parse_sse(lines):
    """Yield (event_id, event_type, data_dict_or_text) from an iterable of decoded SSE lines."""
    ev_id, ev_type, data = None, "message", []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            if data:
                text = "\n".join(data)
                try:
                    payload = json.loads(text)
                except ValueError:
                    payload = text
                yield ev_id, ev_type, payload
            ev_type, data = "message", []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "id":
            ev_id = value
        elif field == "event":
            ev_type = value
        elif field == "data":
            data.append(value)
    if data:
        text = "\n".join(data)
        try:
            yield ev_id, ev_type, json.loads(text)
        except ValueError:
            yield ev_id, ev_type, text


def parse_params(pairs: list[str]) -> list[dict]:
    """["reasoning_effort=xhigh", "fast=false"] -> [{"id": ..., "value": ...}] for model.params."""
    out = []
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key or not value:
            raise LoopError(f"--param expects id=value, got {pair!r}")
        out.append({"id": key.strip(), "value": value.strip()})
    return out


def parse_env(pairs: list[str]) -> dict:
    """["CARGO_BUILD_JOBS=6"] -> {"CARGO_BUILD_JOBS": "6"}; the guard-rail variables cannot be overridden."""
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise LoopError(f"--env expects NAME=value, got {pair!r}")
        if (key in ("KUBECONFIG", "SSH_AUTH_SOCK", "PATH", "EXIT_FILE", "CURSOR_CONFIG_DIR", "CODEX_HOME",
                    CODEX_KEY_ENV, VIBE_KEY_ENV, "GH_CONFIG_DIR", "GH_TOKEN", "GITHUB_TOKEN", "GIT_SSH_COMMAND",
                    "GIT_TERMINAL_PROMPT")
                or key.startswith(("GIT_CONFIG", "ANTHROPIC", "CLAUDE", "GLM_", "OPENAI", "CODEX", "VIBE_"))
                or "ASKPASS" in key.upper()):
            raise LoopError(f"--env may not set {key} (a guard rail of the local runners)")
        out[key] = value
    return out


def squash_ws(text: str) -> str:
    """Whitespace-insensitive form of code: runs collapse to one space, and space next to
    punctuation goes, so a formatter's line wraps (`a\n    .b()` vs `a.b()`) compare equal
    while `let x` and `letx` stay different."""
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r" ?([^\w ]) ?", r"\1", text)
    return re.sub(r",([)\]}])", r"\1", text)  # a formatter's trailing comma before a closing bracket


def locked_block_present(block: str, file_text: str) -> bool:
    """A locked test block counts as present when it appears with only whitespace changes."""
    body = squash_ws(file_text)
    if squash_ws(block) in body:
        return True
    if block.rstrip().endswith(","):
        return squash_ws(block.rstrip()[:-1]) in body
    return False


def inherited(d: Path, name: str) -> Path:
    """A slice's own file, else the same file in the nearest run it belongs to, else its own path."""
    own = d / name
    if own.exists():
        return own
    if not d.parent.is_dir():
        return own
    try:
        prefixes = sorted((p for p in d.parent.iterdir()
                           if p != d and p.is_dir() and d.name.startswith(p.name + "-")),
                          key=lambda p: len(p.name), reverse=True)
    except OSError:
        return own
    for folder in prefixes:
        try:
            plan = (folder / "PLAN.md").read_text() if (folder / "PLAN.md").exists() else ""
            rows = read_log_rows(folder)
        except OSError:
            continue
        named = plan + "\n" + "\n".join("\t".join(cells) for _, cells in rows)
        if not re.search(rf"(?<![\w-]){re.escape(d.name)}(?![\w-])", named):
            continue
        candidate = folder / name
        if candidate.exists():
            return candidate
    return own


def qa_file(d: Path, *, roots: list[Path] | None = None) -> Path:
    own = d / "qa" / "QA.md"
    if own.exists() or not d.parent.is_dir():
        return own
    try:
        candidates = sorted((folder for folder in d.parent.iterdir()
                             if folder != d and folder.is_dir()
                             and d.name.startswith(folder.name + "-")),
                            key=lambda folder: len(folder.name), reverse=True)
    except OSError:
        return own
    for folder in candidates:
        if d in run_folders(folder, roots=roots):
            candidate = folder / "qa" / "QA.md"
            if candidate.exists():
                return candidate
    return own


# A finding's last fields: <sep> P<0-3> <sep> <confidence from 0 to 1>, where the separator is an em or en
# dash or one or two hyphens, with optional spaces (`— P1 — 0.8`, `- P2 - .6`).
FINDING_TAIL = re.compile(r"\s*(?:—|–|--|-)\s*(P[0-3])\s*(?:—|–|--|-)\s*(1(?:\.0+)?|0?\.\d+|0)\s*$")
FINDING_HEADER = re.compile(r"^(Head|Reach|Spec|Findings|Tests):")


def run_files(folder: Path, pattern: str) -> list[Path]:
    """The folder's files that match, by name, without the binary `._name` copies macOS leaves beside each file
    on another disk: a run that moved machines had one per findings file, each counted as a review round."""
    return sorted(p for p in folder.glob(pattern) if not p.name.startswith("._"))


def review_findings(text: str) -> dict:
    """Parse a reviewer's findings file: the reviewed head, a count per grade, and every way the file is
    not well-formed (the brief tells the reviewer the exact shape to write)."""
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        m = FINDING_HEADER.match(line)
        if m:
            current = m.group(1)
            sections.setdefault(current, []).append(line[m.end():])
        elif current is not None:
            sections[current].append(line)
    counts = {"P0": 0, "P1": 0, "P2": 0, "P3": 0}
    problems = []
    head = next((a.strip() for a in sections.get("Head", [])
                 if re.fullmatch(r"[0-9a-f]{7,40}", a.strip())), None)
    if head is None:
        problems.append("no Head line with the reviewed commit")
    for name in ("Reach", "Spec"):
        if not "\n".join(sections.get(name, [])).strip():
            problems.append(f"no {name} answer")
    if "Findings" not in sections:
        problems.append("no Findings section")
    else:
        answer = "\n".join(sections["Findings"]).strip()
        if not answer:
            problems.append("Findings is empty; write 'Findings: none'")
        elif answer.lower() != "none":
            findings = []
            for line in answer.splitlines():
                if line.startswith("- "):
                    findings.append(line[2:].strip())
                elif line.strip():
                    if findings:  # a wrapped finding continues the line above it
                        findings[-1] += " " + line.strip()
                    else:  # a list that lost its dash is still a finding, so the grade check names it
                        findings.append(line.strip())
            for f in findings:
                m = FINDING_TAIL.search(f)
                if m:
                    counts[m.group(1)] += 1
                else:
                    problems.append(f"finding without a P-grade and a confidence: {f[:80]}")
    return {"head": head, "counts": counts, "problems": problems}


def push_triggers_for(workflow: dict, branch: str) -> bool:
    """True when a GitHub Actions workflow runs on a push to `branch`."""
    on = workflow.get(True, workflow.get("on"))
    if on == "push" or (isinstance(on, list) and "push" in on):
        return True
    if not isinstance(on, dict) or "push" not in on:
        return False
    push = on["push"] or {}
    branches, ignore = push.get("branches"), push.get("branches-ignore")
    if branches is None and ignore is None:
        return not push.get("tags")  # tags-only filters never fire on branch pushes
    if branches is not None:
        hit = any(fnmatch.fnmatch(branch, pat) for pat in branches if not pat.startswith("!"))
        miss = any(fnmatch.fnmatch(branch, pat[1:]) for pat in branches if pat.startswith("!"))
        return hit and not miss
    return not any(fnmatch.fnmatch(branch, pat) for pat in ignore)


def cli_command(model: str, workspace: str, prompt: str, session_id: str | None, mode: str) -> list[str]:
    """The headless Cursor CLI invocation for one run (https://cursor.com/docs/cli/headless)."""
    cmd = ["agent", "-p", "--force", "--trust", "--workspace", workspace,
           "--output-format", "stream-json", "--model", model]
    if mode == "plan":
        cmd += ["--mode", "plan"]
    if session_id:
        cmd += ["--resume", session_id]
    return cmd + [prompt]


def cli_env(base: dict) -> dict:
    """The implementer's environment: no cluster credentials, no SSH agent, pushes go nowhere."""
    env = {k: v for k, v in base.items() if k not in ("SSH_AUTH_SOCK", "KUBECONFIG", "GH_TOKEN", "GITHUB_TOKEN")}
    env["KUBECONFIG"] = "/dev/null"
    home = base.get("HOME") or os.path.expanduser("~")  # the home it was given: a test's own home has no real CLI
    env["PATH"] = os.path.join(home, ".local", "bin") + os.pathsep + base.get("PATH", "")
    env.update(NO_PUSH_ENV)
    env.update(EXECUTOR_ENV)
    return env


def glm_command(model: str, prompt: str, session_id: str | None, mode: str, settings: str) -> list[str]:
    """The headless Claude Code invocation for one GLM run (https://code.claude.com/docs/en/cli-reference): our
    settings on top of the repository's, and no MCP server at all (--strict-mcp-config without --mcp-config)."""
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--model", model,
           "--permission-mode", "plan" if mode == "plan" else "bypassPermissions",
           "--settings", settings, "--strict-mcp-config"]
    if session_id:
        cmd += ["--resume", session_id]
    return cmd + ["--", prompt]


def _glm_file(environ: dict, name: str) -> Path:
    return Path(environ.get("HOME") or os.path.expanduser("~")) / ".config" / "glm" / name


def glm_key(environ: dict) -> str:
    key = (environ.get("GLM_API_KEY") or "").strip()
    path = _glm_file(environ, "coding-plan.key")
    if not key and path.is_file():
        key = path.read_text().strip()
    if not key:
        raise LoopError(f"no GLM Coding Plan key: set $GLM_API_KEY or write it to {path} (mode 600)")
    return key


def glm_base_url(environ: dict) -> str:
    path = _glm_file(environ, "base-url")
    url = (environ.get("GLM_BASE_URL") or (path.read_text().strip() if path.is_file() else "") or GLM_BASE_URLS[0])
    if url not in GLM_BASE_URLS:
        raise LoopError(f"GLM_BASE_URL must be one of the Coding Plan endpoints {GLM_BASE_URLS}, not {url}")
    return url


def glm_env(base: dict, config_dir: str) -> dict:
    """The cli runner's guard rails, without credentials or this session's own Claude settings, on the plan."""
    key, url = glm_key(base), glm_base_url(base)
    env = {k: v for k, v in cli_env(base).items()
           if not k.startswith(("CLAUDE", "ANTHROPIC", "GLM_")) and not SECRET_ENV.search(k)}
    env.update(NO_PUSH_ENV)  # GIT_CONFIG_KEY_0 matches the secret filter; half a guard breaks every git command
    env.update(GLM_ENV)
    env.update({"ANTHROPIC_BASE_URL": url, "ANTHROPIC_AUTH_TOKEN": key, "CLAUDE_CONFIG_DIR": config_dir})
    return env


def glm_config_dir(d: Path) -> Path:
    """Where a GLM run's Claude Code config lives: beside the runs (.keryx/glm/<slug>/), so the deny rules can
    cover every run while the config itself stays readable to the executor that reads its large tool outputs
    back from it — told from the run's folder alone, with no repository around the current directory. A run
    started before 1.2 keeps its config inside its own folder."""
    if d.parent.name == "runs" and d.parent.parent.name == ".keryx":
        return d.parent.parent / "glm" / d.name
    return d / "claude-config"


def write_glm_config(d: Path) -> Path:
    """A config dir of its own (no user memory, skills, hooks, plugins or MCP servers), attribution off, denies."""
    if d.parent.name == "runs" and d.parent.parent.name == ".keryx":
        ensure_ignored(d.parent.parent)  # .keryx/ ignores itself from its first file on
    cfg_dir = glm_config_dir(d)
    cfg_dir.mkdir(parents=True, exist_ok=True)
    settings = {"attribution": {"commit": "", "pr": "", "sessionUrl": False}, "autoMemoryEnabled": False,
                "permissions": {"deny": GLM_DENY}}
    (cfg_dir / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    return cfg_dir


# ---------------------------------------------------------------- provider runner (codex exec)


CODEX_RUST_LOG = "warn,tungstenite::protocol=trace,tungstenite::protocol::frame=off"
_LOG_TIMESTAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)"
_LOG_RECORD = re.compile(rf"^{_LOG_TIMESTAMP}\s+(?:TRACE|DEBUG|INFO|WARN(?:ING)?|ERROR|CRITICAL|FATAL)\b")
_FRAME_TRACE = re.compile(rf"^(?:{_LOG_TIMESTAMP}\s+)?TRACE\s+"
                          r"(?:[\w.-]+(?:\{[^}\r\n]*\})?:[ \t]*)*"
                          r"(?P<target>(?:tokio_)?tungstenite(?:::\w+)*):\s*(?P<message>.*)")
_FRAME_CONTINUATION = re.compile(r"(?:<FRAME>|(?:final|reserved|opcode|length|payload length|payload):.*)?")
_RECEIVED_FRAME = re.compile(r"^Received message\b\s*(.*)")
_TERMINAL_RESPONSES = ("response.completed", "response.failed", "response.incomplete")


def _served_lines(lines_in, served_path: Path):
    """Drain stderr one line at a time and keep only response metadata from terminal frames."""
    frame_dump = False
    unparsed_message = False
    for line in lines_in:
        plain = re.sub(r"\x1b\[[0-9;]*m", "", line) if "\x1b" in line else line
        if unparsed_message:
            if not _LOG_RECORD.match(plain):
                continue
            unparsed_message = False
        trace = _FRAME_TRACE.match(plain)
        if not trace:
            if frame_dump and _FRAME_CONTINUATION.fullmatch(plain.strip()):
                continue
            frame_dump = False
            yield line
            continue
        target = trace["target"]
        frame_dump = target == "tungstenite::protocol::frame" or target.startswith("tungstenite::protocol::frame::")
        frame = _RECEIVED_FRAME.match(trace["message"]) if target == "tungstenite::protocol" else None
        if not frame:
            continue
        try:
            payload = json.loads(frame[1])
        except (ValueError, RecursionError):
            unparsed_message = True
            continue
        if not isinstance(payload, dict) or payload.get("type") not in _TERMINAL_RESPONSES:
            continue
        response = payload.get("response")
        if not isinstance(response, dict):
            continue
        entry = {"event": payload["type"], "model": _named(response.get("model")),
                 "serviceTier": _named(response.get("service_tier")), "status": _named(response.get("status")),
                 "usage": response.get("usage") if isinstance(response.get("usage"), dict) else None}
        try:
            with served_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except (OSError, RecursionError):
            # A side record must not stop stderr from draining or change the CLI's exit.
            continue


def served_filter(lines_in, served_path: Path) -> list[str]:
    return list(_served_lines(lines_in, served_path))


def _codex_pipe_lines(proc):
    import fcntl
    import termios

    fd = proc.stderr.fileno()
    pending = b""
    remaining = None
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while remaining != 0:
            if remaining is None:
                if proc.poll() is not None:
                    # Descendants can inherit stderr. Drain the bytes the CLI could have written
                    # before it exited, without waiting for its descendants to close the pipe.
                    remaining = int.from_bytes(fcntl.ioctl(fd, termios.FIONREAD, bytes(4)), sys.byteorder)
                    if not remaining:
                        break
                elif not selector.select(0.1):
                    continue
            count = 65536 if remaining is None else min(65536, remaining)
            chunk = os.read(fd, count)
            if not chunk:
                break
            if remaining is not None:
                remaining -= len(chunk)
            pending += chunk
            if b"\n" in chunk:
                *lines, pending = pending.split(b"\n")
                for line in lines:
                    yield line.decode("utf-8", "surrogateescape") + "\n"
    if pending:
        yield pending.decode("utf-8", "surrogateescape")


def _run_codex_pipe(served_path: Path, cmd: list[str]) -> int:
    """The detached launcher drains the CLI's stderr before publishing its exit code."""
    try:
        proc = subprocess.Popen(cmd, stderr=subprocess.PIPE)
    except OSError as exc:
        print(f"{cmd[0]}: {exc.strerror}", file=sys.stderr)
        code = 127 if isinstance(exc, FileNotFoundError) else 126
    else:
        with proc:
            for line in _served_lines(_codex_pipe_lines(proc), served_path):
                try:
                    sys.stderr.buffer.write(line.encode("utf-8", "surrogateescape"))
                except OSError:
                    pass  # Keep draining if the log cannot be written.
        code = proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
    Path(os.environ["EXIT_FILE"]).write_text(f"{code}\n")
    return 0


def _served_summary(round_dir: Path) -> tuple[list[str], list[str], str | None]:
    models, tiers = set(), set()
    last_tier = None
    try:
        with (round_dir / "served.jsonl").open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(entry, dict):
                    model, tier = _named(entry.get("model")), _named(entry.get("serviceTier"))
                    if model:
                        models.add(model)
                    if tier:
                        tiers.add(tier)
                        last_tier = tier
    except OSError:
        pass
    return sorted(models), sorted(tiers), last_tier


def codex_command(model: str, prompt: str, session_id: str | None, mode: str, effort: str | None) -> list[str]:
    """The `codex exec` invocation for one provider run. Full access, not workspace-write: Codex's sandbox
    refuses writes under .git even with the main .git in writable_roots, so it cannot commit from a linked
    worktree (probed 2026-11-07); plan mode still gets read-only. `resume` takes no -s and no config of its
    own after it, so a resumed turn carries its sandbox as -c sandbox_mode, and a prompt that starts with -
    needs the `--` before it."""
    sandbox = "read-only" if mode == "plan" else "danger-full-access"
    cmd = ["codex", "exec", "--json", "-m", model]
    if effort:
        cmd += ["-c", f'model_reasoning_effort="{effort}"']
    if session_id:
        cmd += ["-c", f'sandbox_mode="{sandbox}"', "resume", session_id]
    else:
        cmd += ["-s", sandbox]
    return cmd + ["--", prompt]


def codex_probe_command(model: str, effort: str | None) -> list[str]:
    """The preflight probe, which runs in a temporary directory that is not a repository. Codex refuses
    that unless `--skip-git-repo-check` is set, and the probe needs no write access, so the sandbox is
    read-only. Executor rounds stay on `codex_command` inside their worktree."""
    cmd = ["codex", "exec", "--json", "--skip-git-repo-check", "-m", model]
    if effort:
        cmd += ["-c", f'model_reasoning_effort="{effort}"']
    return cmd + ["-s", "read-only", "--", "Reply with exactly: KERYX_OK"]


def codex_key_file(provider: dict, environ: dict) -> Path:
    """The provider's key file path, a leading ~ read against the run's HOME."""
    name = str(provider.get("keyFile") or "")
    home = str(environ.get("HOME") or os.path.expanduser("~"))
    return Path(home + name[1:]) if name.startswith("~") else Path(name)


def is_login_provider(provider: dict) -> bool:
    """True for a provider that runs on a ChatGPT login in its own Codex home, not on an API key."""
    return "codexHome" in provider


def codex_login_home(provider: dict, environ: dict) -> Path:
    """The login provider's Codex home, a leading ~ read against the run's HOME."""
    name = str(provider.get("codexHome") or "")
    home = str(environ.get("HOME") or os.path.expanduser("~"))
    return Path(home + name[1:]) if name.startswith("~") else Path(name)


def write_login_home(provider: dict, environ: dict) -> Path:
    """Create the login provider's Codex home and write its config.toml: the default OpenAI provider with the
    home's own ChatGPT login, the model and effort, approvals off, the login kept in a file, and the features
    that reach beyond the repository switched off. A config.toml keryx did not write (its first line is not
    LOGIN_HOME_MARK) is refused and left alone. Never reads, writes or prints auth.json."""
    home = codex_login_home(provider, environ)
    config = home / "config.toml"
    user_home = str(environ.get("HOME") or os.path.expanduser("~"))
    if os.path.abspath(home) == os.path.abspath(Path(user_home) / ".codex"):
        raise LoopError(f"{home} is the default Codex home; point codexHome at a folder of its own "
                        "(a fresh one keryx can own)")
    try:
        if config.exists():
            first = config.read_text().split("\n", 1)[0]
            if first != LOGIN_HOME_MARK:
                raise LoopError(f"{home} already has a config.toml that keryx did not write; "
                                "point codexHome at a folder of its own (a fresh one keryx can own)")
        elif home.is_dir() and any(home.iterdir()):
            raise LoopError(f"{home} already has files and no config.toml of keryx's; "
                            "point codexHome at a folder of its own (a fresh one keryx can own)")
    except (OSError, UnicodeDecodeError) as exc:
        raise LoopError(f"cannot read {config}: {exc}")
    try:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise LoopError(f"cannot create {home}: {exc}")
    lines = [LOGIN_HOME_MARK, f"model = {_toml(provider['model'])}"]
    if provider.get("effort"):
        lines.append(f"model_reasoning_effort = {_toml(provider['effort'])}")
    lines += ['approval_policy = "never"', 'cli_auth_credentials_store = "file"']
    lines += [f"{key} = {_toml(value)}" for key, value in (provider.get("codexConfig") or {}).items()]
    lines += ["", "[features]"] + [f"{f} = false" for f in ("plugins", "remote_plugin", "apps", "memories")]
    lines += ["", "[shell_environment_policy]", 'exclude = ["CODEX_HOME"]']
    fd, tmp = tempfile.mkstemp(dir=home, prefix=".config.toml.")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, config)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return home


def codex_login_check(name: str, provider: dict, environ: dict) -> Path:
    """Write the login home, then ask `codex login status` there. Returns the home, or raises a LoopError that
    says how to log in. Prints nothing; the status text is not shown."""
    home = write_login_home(provider, environ)
    try:
        res = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, timeout=60,
                             env=codex_env(environ, str(home), None), stdin=subprocess.DEVNULL)
        ok = res.returncode == 0 and "Logged in using ChatGPT" in (res.stdout + res.stderr)
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        raise LoopError(f"{name}: no ChatGPT login in {home}: run  CODEX_HOME={home} codex login")
    return home


def codex_key(provider: dict, environ: dict) -> str:
    """The provider's key, read from its keyFile (~ is the run's HOME). Never printed or written to disk."""
    path = codex_key_file(provider, environ)
    key = path.read_text().strip() if path.is_file() else ""
    if not key:
        raise LoopError(f"the provider key file {path} is missing or empty; write the key to it (mode 600)")
    return key


def codex_env(base: dict, codex_home: str, key: str | None, gh_dir: str | None = None) -> dict:
    """The cli runner's guard rails, without credentials or any other runner's settings, with the provider's
    key the only one reaching Codex — through its own CODEX_HOME and env_key. gh gets a placeholder token
    so gh commands fail (an empty GH_CONFIG_DIR is not enough: `gh auth token` still reads the keychain);
    no git credential helper, askpass program, or SSH. The push URL still goes nowhere. These stop mistakes,
    not a determined executor that runs with the owner's rights (keychain, SSH keys). NO_PUSH_ENV itself is
    unchanged (the cli and glm runners keep the one push pair)."""
    env = {k: v for k, v in cli_env(base).items()
           if not k.startswith(("CODEX", "OPENAI", "ANTHROPIC", "CLAUDE")) and not SECRET_ENV.search(k)
           and "ASKPASS" not in k}
    env.update(NO_PUSH_ENV)  # GIT_CONFIG_KEY_0 matches the secret filter; half a guard breaks every git command
    # A second pair after the push block: an empty credential helper, so git cannot use the owner's store.
    env["GIT_CONFIG_COUNT"] = "2"
    env["GIT_CONFIG_KEY_1"] = "credential.helper"
    env["GIT_CONFIG_VALUE_1"] = ""
    env["GIT_SSH_COMMAND"] = "false"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GH_CONFIG_DIR"] = gh_dir or str(Path(codex_home) / "gh")
    env.pop("GITHUB_TOKEN", None)  # gh prefers GH_TOKEN; a real GITHUB_TOKEN must not survive beside it
    env["GH_TOKEN"] = "keryx-provider-round-has-no-github-access"
    env["CODEX_HOME"] = codex_home
    if key is not None:
        env[CODEX_KEY_ENV] = key
    env.update(EXECUTOR_ENV)
    return env


def parse_codex_meter(result: object) -> dict | None:
    """Keep only the plan, windows and reset credits from account/rateLimits/read."""
    limits = result.get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(limits, dict):
        return None

    def stamp(seconds: object) -> str | None:
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
            try:
                return _stamp(dt.datetime.fromtimestamp(seconds, dt.timezone.utc))
            except (OSError, OverflowError, ValueError):
                pass
        return None

    windows = []
    for name in ("primary", "secondary"):
        window = limits.get(name)
        if isinstance(window, dict):
            windows.append({"minutes": window.get("windowDurationMins"), "usedPercent": window.get("usedPercent"),
                            "resetsAt": stamp(window.get("resetsAt"))})
    resets = result.get("rateLimitResetCredits")
    raw_credits = resets.get("credits") if isinstance(resets, dict) else None
    credits = [{"id": credit.get("id"), "status": credit.get("status"), "expiresAt": stamp(credit.get("expiresAt"))}
               for credit in raw_credits if isinstance(credit, dict)] if isinstance(raw_credits, list) else []
    return {"plan": limits.get("planType"), "reached": limits.get("rateLimitReachedType"), "windows": windows,
            "credits": credits}


def _app_server_call(home: Path, environ: dict, method: str, params: dict | None,
                     timeout: float = CODEX_METER_TIMEOUT) -> dict | None:
    """One request to the login's own `codex app-server` (initialize, initialized, the call) with one deadline
    for the whole exchange. The result object, or None on any failure."""
    deadline = time.monotonic() + timeout
    try:
        with tempfile.TemporaryDirectory() as gh_dir:
            env = codex_env(environ, str(home), None, gh_dir=gh_dir)
            with subprocess.Popen(["codex", "app-server"], env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        pending = b""

                        def receive(reply_id: int):
                            nonlocal pending
                            while (remaining := deadline - time.monotonic()) > 0:
                                line, newline, rest = pending.partition(b"\n")
                                if newline:
                                    pending = rest
                                    reply = json.loads(line)
                                    if isinstance(reply, dict) and reply.get("id") == reply_id:
                                        if "error" in reply:
                                            break
                                        return reply["result"]
                                else:
                                    # A ready pipe can hold only part of a line. A buffered readline
                                    # could then wait beyond the exchange deadline.
                                    if not selector.select(remaining):
                                        break
                                    chunk = os.read(process.stdout.fileno(), 65536)
                                    if not chunk:
                                        break
                                    pending += chunk
                            raise ValueError("incomplete app-server exchange")

                        messages = [{"id": 1, "method": "initialize",
                                     "params": {"clientInfo": {"name": "keryx",
                                                               "version": USER_AGENT.partition("/")[2]}}},
                                    {"method": "initialized"}, {"id": 2, "method": method}]
                        if params is not None:
                            messages[-1]["params"] = params
                        result = None
                        for message in messages:
                            process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
                            process.stdin.flush()
                            if "id" in message:
                                result = receive(message["id"])
                        return result if isinstance(result, dict) else None
                finally:
                    # The Popen context waits for the killed process.
                    process.kill()
    except (OSError, ValueError, KeyError, RecursionError, subprocess.SubprocessError):
        return None


def read_codex_meter(home: Path, environ: dict, timeout: float = CODEX_METER_TIMEOUT) -> dict | None:
    """Read the login's meter with one deadline for the whole app-server exchange."""
    result = _app_server_call(home, environ, "account/rateLimits/read", None, timeout)
    if result is None:
        return None
    try:
        return parse_codex_meter(result)
    except (ValueError, KeyError, RecursionError):
        return None


def consume_reset_credit(home: Path, environ: dict, credit_id: str, idempotency_key: str,
                         timeout: float = CODEX_METER_TIMEOUT) -> str | None:
    """Spend one reset credit through the login's own app-server; the outcome, or None on any failure."""
    result = _app_server_call(home, environ, "account/rateLimitResetCredit/consume",
                              {"creditId": credit_id, "idempotencyKey": idempotency_key}, timeout)
    if result is None or "outcome" not in result:
        return None
    return str(result["outcome"])


def _codex_home_dir(d: Path) -> Path:
    """Where a provider run's Codex config lives: beside the runs (.keryx/codex/<slug>/), like the GLM
    runner's own config dir; a run folder somewhere else keeps it inside itself."""
    if d.parent.name == "runs" and d.parent.parent.name == ".keryx":
        return d.parent.parent / "codex" / d.name
    return d / "codex-home"


def _toml(value) -> str:
    """One TOML scalar: strings quoted (inner quotes and backslashes escaped), numbers and booleans bare."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return str(value)


def write_codex_home(d: Path, provider: dict) -> Path:
    """A CODEX_HOME of the run's own: the provider's endpoint behind $KERYX_CODEX_API_KEY, its model and
    effort, approvals off (keryx runs headless) and the key kept out of the executor's shells. No login,
    no MCP servers, no user config, and never the key itself. Rewriting it takes the provider as passed,
    so a follow-up sees a changed endpoint or codexConfig. `gh/` is an empty GH_CONFIG_DIR."""
    if d.parent.name == "runs" and d.parent.parent.name == ".keryx":
        ensure_ignored(d.parent.parent)  # .keryx/ ignores itself from its first file on
    home = _codex_home_dir(d)
    home.mkdir(parents=True, exist_ok=True)
    lines = ['model_provider = "keryx"', f"model = {_toml(provider['model'])}"]
    if provider.get("effort"):
        lines.append(f"model_reasoning_effort = {_toml(provider['effort'])}")
    lines.append('approval_policy = "never"')
    lines += [f"{key} = {_toml(value)}" for key, value in (provider.get("codexConfig") or {}).items()]
    lines += ["", "[model_providers.keryx]", 'name = "keryx"', f"base_url = {_toml(provider['baseUrl'])}",
              f"env_key = {_toml(CODEX_KEY_ENV)}", 'wire_api = "responses"',
              "", "[shell_environment_policy]", f"exclude = [{_toml(CODEX_KEY_ENV)}]"]
    (home / "config.toml").write_text("\n".join(lines) + "\n")
    (home / "gh").mkdir(exist_ok=True)
    return home


# ---------------------------------------------------------------- provider runner (the Mistral Vibe CLI)


def vibe_command(model: str, prompt_file: str, out_dir: str, session_id: str | None,
                 effort: str | None) -> list[str]:
    """The headless Mistral Vibe CLI invocation for one Vibe round: the pinned CLI, the brief in a file,
    one JSON object per finished message or tool call, everything auto-approved (the guard is the macOS
    sandbox, never a CLI setting). A new session names its model and thinking level; a follow-up only
    resumes its session (the CLI refuses --model and --thinking on one). Never --trust: a trusted
    worktree's own .vibe/config.toml would outrank the guard config. Never the brief in argv."""
    cmd = ["uvx", "--python", VIBE_PYTHON, "--from", VIBE_PIN, "vibe",
           "--prompt-file", prompt_file, "--output", "streaming", "--output-dir", out_dir,
           "--auto-approve"]
    if session_id:
        return cmd + ["--resume", session_id]
    cmd += ["--model", model]
    return cmd + (["--thinking", effort] if effort else [])


def vibe_probe_command(model: str, effort: str | None, prompt_file: str, out_dir: str) -> list[str]:
    """The preflight's one-turn probe: a new session that approves nothing, so a model that reaches
    for a tool simply stops (--max-turns 1, no --auto-approve)."""
    cmd = ["uvx", "--python", VIBE_PYTHON, "--from", VIBE_PIN, "vibe",
           "--prompt-file", prompt_file, "--output", "streaming", "--output-dir", out_dir,
           "--max-turns", "1", "--model", model]
    return cmd + (["--thinking", effort] if effort else [])


def _vibe_home_dir(d: Path) -> Path:
    """Where a Vibe round's home lives: beside the runs (.keryx/vibe/<slug>/), as for a Codex home;
    a run folder somewhere else keeps it inside itself."""
    if d.parent.name == "runs" and d.parent.parent.name == ".keryx":
        return d.parent.parent / "vibe" / d.name
    return d / "vibe-home"


def _refuse_linked_vibe_home(home: Path) -> None:
    """A home that is a symbolic link, or sits in one, is refused before anything is created or
    deleted — the rebuild must never empty a folder it does not own."""
    if home.is_symlink() or home.parent.is_symlink():
        raise LoopError(f"the Vibe home {home} is a symbolic link or sits in one; "
                        "point the run at a real folder keryx can rebuild")


def _vibe_config_link(environ: dict) -> Path | None:
    """A symbolic link that leads around the closed folder of the keryx config: the folder, one above
    it, or a file in it (the config, the grants). A round could write through it, or put a file of its
    own in its place. A link in a folder this user cannot write (macOS's /var) is no way around."""
    folder = Path(os.path.abspath(config_path(environ))).parent
    links = [p for p in (folder, *folder.parents) if p.is_symlink() and os.access(p.parent, os.W_OK)]
    if folder.is_dir():
        links += sorted(p for p in folder.iterdir() if p.is_symlink())
    return links[0] if links else None


def _refuse_vibe_config_folder(worktree: Path, environ: dict) -> None:
    """A Vibe round closes the folder of the keryx config to writing. When that folder holds the
    round's own worktree (a config file kept in the repository, a relative KERYX_CONFIG), every
    write of the round would be refused by the sandbox, so such a round is refused before a
    worktree, an agent.json or a round folder exists. Both paths are compared resolved; the folder
    itself counts as holding a worktree that is that folder. A config behind a symbolic link is
    refused as well: closing the folder does not reach the file the link points to."""
    link = _vibe_config_link(environ)
    if link is not None:
        raise LoopError(f"{link} is a symbolic link; a Vibe round closes the folder of the keryx config to "
                        "writing, and a link leads out of it: keep the files themselves in that folder, or "
                        "set KERYX_CONFIG to the real path")
    folder = config_path(environ).parent.resolve()
    real = Path(worktree).resolve()
    if real == folder or folder in real.parents:
        raise LoopError(f"the folder of the keryx config, {folder}, holds this round's worktree; "
                        "a Vibe round closes that folder to writing, so keep the config in a "
                        "folder of its own (the default is ~/.config/keryx)")


def write_vibe_home(d: Path, provider: dict) -> Path:
    """The round's VIBE_HOME, rebuilt for every launch: only logs/ (the CLI's sessions) survives, so a
    planted hooks.toml, .env or plugin is gone before the CLI starts. The config turns off everything
    that reaches beyond the brief (update checks, MCP servers, connectors, subagents, every skill, the
    ask and skill tools, session titles; no save_dir: a session folder of its own made the app-server
    miss its start) and points the CLI's shell tool at the wrapper below, which reads no login profile.
    The CLI's own provider entry carries no key: it reads the bearer token through its credential
    command from this launch's pipe (a FIFO under keys/, a fresh name every launch), which a launcher
    outside the sandbox feeds once. A home that is a symbolic link, or sits in one, is refused before
    anything is created or deleted."""
    home = _vibe_home_dir(d)
    _refuse_linked_vibe_home(home)
    if d.parent.name == "runs" and d.parent.parent.name == ".keryx":
        ensure_ignored(d.parent.parent)  # .keryx/ ignores itself from its first file on
    home.mkdir(parents=True, exist_ok=True)
    for entry in home.iterdir():  # everything but the sessions is keryx's to rewrite
        if entry.name == "logs":
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    keys = home / VIBE_KEYS
    keys.mkdir()
    pipe = keys / secrets.token_hex(16)
    os.mkfifo(pipe, 0o600)
    lines = ["enable_update_checks = false", "enable_mcp = false", "enable_connectors = false",
             "enable_subagents = false", 'disabled_skills = ["*"]',
             'disabled_tools = ["ask_user_question", "skill"]', "", "[session_logging]",
             "generate_titles = false", "", "[[models]]", f"name = {_toml(provider['model'])}",
             'provider = "mistral"', "", "[[providers]]", 'name = "mistral"',
             'api_base = "https://api.mistral.ai/v1"', 'backend = "mistral"',
             f"credential_command = [{_toml('/bin/cat')}, {_toml(str(pipe))}]", "", "[tools.bash]",
             f"shell = {_toml(str(home / VIBE_SHELL))}"]
    (home / "config.toml").write_text("\n".join(lines) + "\n")
    (home / "trusted_folders.toml").write_text("trusted = []\nuntrusted = []\n")
    shell = home / VIBE_SHELL
    shell.write_text(
        "#!/bin/sh\n"
        f"unset {VIBE_KEY_ENV}\n"
        'if [ "$1" = "-lc" ]; then shift; set -- -c "$@"; fi\n'  # the owner's login profile is never read
        'if [ -x /bin/bash ]; then exec /bin/bash "$@"; else exec /bin/sh "$@"; fi\n')
    shell.chmod(0o755)
    return home


def vibe_key_pipe(home: Path) -> Path:
    """The one pipe in <home>/keys: this launch's own key pipe, named in the home's config. Anything
    else there — no pipe, or more than one, or a planted file in its place — is refused."""
    keys = Path(home) / VIBE_KEYS
    try:
        entries = list(keys.iterdir())
    except OSError as exc:
        raise LoopError(f"the Vibe home {home} has no {VIBE_KEYS} folder for its key pipe: "
                        f"{exc.strerror or exc}") from exc
    if len(entries) != 1 or not stat.S_ISFIFO(entries[0].stat().st_mode):
        raise LoopError(f"the Vibe home {home} must hold exactly one key pipe in {keys}")
    return entries[0]


def vibe_env(base: dict, home: str) -> dict:
    """The same guard rails as a codex round (codex_env) without any Codex setting, and in addition
    every VIBE_* variable of the base dropped (the CLI reads them as settings that outrank its
    config.toml) and BASH_ENV and ENV dropped (the wrapper runs bash). Then VIBE_HOME and a
    placeholder key are the CLI's own: no variable holds a key — any process of the same user can read
    another's environment — and the placeholder keeps the CLI out of the macOS Keychain."""
    env = {k: v for k, v in codex_env(base, home, None).items()
           if not k.startswith("VIBE_") and k not in ("CODEX_HOME", CODEX_KEY_ENV, "BASH_ENV", "ENV")}
    env["VIBE_HOME"] = home
    env[VIBE_KEY_ENV] = VIBE_KEY_PLACEHOLDER
    return env


def _sbpl_filter(kind: str, path: Path) -> str:
    """One sandbox path rule: the resolved real path, its backslashes and quotes escaped."""
    text = str(Path(path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    return f'({kind} "{text}")'


def vibe_seal_profile(key_file: Path, home: Path, closed: tuple = (), reopened: tuple = ()) -> str:
    """The one sandbox profile every Vibe round runs under: everything allowed, except reading the key
    file, and renaming the key file, the home's guard files (keryx-shell, config.toml, hooks.toml,
    .env, trusted_folders.toml), the home, or any folder above the key file, the home or a `closed`
    folder — a rename is the one way past a path rule. The home's keys folder is closed to reading and writing except this
    launch's own pipe, and the last rule that matches decides, so the pipe's allow comes after the
    folder's deny. Right after the default allow the `closed` folders are denied to writing and the
    `reopened` ones allowed again — keryx's own records (agent.json and its like feed later launches)
    stay put, while this launch's home and output folder stay writable; the rules below still guard
    the files named in them. No other process's task port either: vmmap, heap and the like fail from
    inside. Every path is the resolved real path, so a symlink or a hard link names the same rule; the
    key itself is never in the profile. /bin/ps (setuid) needs its own allow, or a sandboxed process
    cannot run it."""
    key_real = Path(key_file).resolve()
    home_real = Path(home).resolve()
    pipe = vibe_key_pipe(home_real)
    guard_names = (VIBE_SHELL, "config.toml", "hooks.toml", ".env", "trusted_folders.toml")
    write_paths = [key_real, *(home_real / name for name in guard_names), home_real]
    for path in (key_real, home_real, *(Path(p).resolve() for p in closed)):
        write_paths += [parent for parent in path.parents if str(parent) != "/"]
    seen, write_filters = set(), []
    for path in write_paths:
        if str(path) not in seen:
            seen.add(str(path))
            write_filters.append(_sbpl_filter("literal", path))
    write_filters.append(_sbpl_filter("subpath", home_real / VIBE_KEYS))
    read_filters = [_sbpl_filter("literal", key_real), _sbpl_filter("subpath", home_real / VIBE_KEYS)]
    records = "(version 1)(allow default)"
    if closed:
        records += f"(deny file-write* {' '.join(_sbpl_filter('subpath', Path(p).resolve()) for p in closed)})"
    if reopened:
        records += f"(allow file-write* {' '.join(_sbpl_filter('subpath', Path(p).resolve()) for p in reopened)})"
    return (records
            + f"(deny file-read* {' '.join(read_filters)})"
            + f"(allow file-read* {_sbpl_filter('literal', pipe)})"
            + f"(deny file-write* {' '.join(write_filters)})"
            + "(deny mach-priv-task-port)"
            + '(allow process-exec (literal "/bin/ps") (with no-sandbox))')


def vibe_sealed(profile: str, cmd: list[str]) -> list[str]:
    """The round's command, run inside the macOS sandbox under the profile."""
    return [VIBE_SANDBOX, "-p", profile, *cmd]


_VIBE_FEED_SOURCE = (
    "import os, stat, sys\n"
    "key_file, pipe = sys.argv[1], sys.argv[2]\n"
    "try:\n"
    "    fd = os.open(pipe, os.O_WRONLY)  # no O_CREAT, no O_TRUNC: nothing is made or emptied\n"
    "except OSError:\n"
    "    sys.exit(1)\n"
    "if not stat.S_ISFIFO(os.fstat(fd).st_mode):\n"
    "    os.close(fd)\n"
    "    sys.exit(1)  # whatever sits in the pipe's place gets nothing\n"
    "try:\n"
    "    with os.fdopen(fd, 'w') as out:  # waits for the CLI's one read\n"
    "        out.write(open(key_file).read().strip() + chr(10))\n"
    "except OSError:\n"
    "    sys.exit(1)\n"
    "os.unlink(pipe)\n")


def vibe_feed_command(key_file: Path, pipe: Path) -> list[str]:
    """The feeder, one process outside the sandbox: it starts isolated (`-I`: no PYTHON* variable, no
    current folder on the module path) and opens the pipe for writing without creating or truncating
    anything, checks that what it opened is a FIFO (a missing pipe is not made, a regular file or a
    link to one in its place gets nothing), and only then writes the key file's content, stripped, and
    one newline, closes, removes the pipe and exits. No argument or output holds the key, and nothing
    is left to hand it to a later reader."""
    return [sys.executable, "-I", "-c", _VIBE_FEED_SOURCE, str(key_file), str(pipe)]


def vibe_launch(key_file: Path, pipe: Path, sealed_cmd: list[str]) -> list[str]:
    """The launch, a /bin/sh script outside the sandbox: it starts the feeder — exactly the words
    `vibe_feed_command` gives, so there is one definition of it — under /usr/bin/env -i in the
    background (the round's environment, which the launcher itself runs with, is a file a sealed
    round could have shaped: a planted PYTHONPATH or DYLD_* must not reach the process that reads
    the key), runs the sealed command, then kills the feeder if it still waits, removes the pipe
    and exits with the command's own exit code. Every program the script names is an absolute path,
    never a bare name the round's PATH could resolve (kill, wait and exit are the shell's own). No
    argument holds the key."""
    feed = vibe_feed_command(key_file, pipe)
    first = " ".join(f'"${i}"' for i in range(1, len(feed) + 1))
    script = (f'/usr/bin/env -i {first} & feeder=$!; pipe="${len(feed)}"; shift {len(feed)}; "$@"; code=$?; '
              'kill "$feeder" 2>/dev/null; wait "$feeder" 2>/dev/null; /bin/rm -f "$pipe"; exit "$code"')
    return ["/bin/sh", "-c", script, "sh", *feed, *sealed_cmd]


def vibe_sandboxed_tool(text: str) -> str | None:
    """The first command in a brief that applies its own macOS sandbox: `swift build`, `swift test`,
    `swift run`, `swift package`, `xcodebuild`, `bazel`. Inside a sandbox macOS starts no second one,
    so such a command fails inside a Vibe round. Whole words, any letter case, any white space
    between the two words of a swift command; the answer is the command in lower case with one
    space. Nothing else counts — not "Swift", not "playwright", not "bazelisk"."""
    found = []
    for tool in ("swift build", "swift test", "swift run", "swift package", "xcodebuild", "bazel"):
        pattern = r"\b" + r"\s+".join(re.escape(word) for word in tool.split()) + r"\b"
        match = re.search(pattern, text or "", re.I)
        if match:
            found.append((match.start(), tool))
    return min(found)[1] if found else None


def vibe_nested_sandbox(text) -> bool:
    """True only when a whole line of the text, stripped, is macOS's refusal to start a second sandbox
    inside the round's — `sandbox_apply: Operation not permitted`, with or without `sandbox-exec: `
    in front, or Chromium's `sandbox initialization failed: Operation not permitted`. A line that
    merely quotes the sentence (a grep of keryx's own source, a log excerpt in a document) is not
    this round failing; false for anything else, None included."""
    for line in str(text or "").splitlines():
        line = line.strip()
        if line.startswith("sandbox-exec: "):
            line = line[len("sandbox-exec: "):].strip()
        if line in ("sandbox_apply: Operation not permitted",
                    "sandbox initialization failed: Operation not permitted"):
            return True
    return False


def _vibe_nested_sandbox_hit(event: dict) -> tuple[str, str] | None:
    """The command and the matching line of a shell call whose own sandbox was refused inside the
    round's: the call's output text, or a failed call's error message. A tool that is no shell (a
    file read that finds the sentence in a source file or a log) never stops a round; a tool name
    that ends in bash counts when the call carries no kind."""
    if not isinstance(event, dict) or event.get("type") != "effect":
        return None
    detail = event.get("detail") or {}
    kind = detail.get("kind")
    if kind != "shell" and not (not kind and str(detail.get("toolName") or "").endswith("bash")):
        return None
    state = event.get("state") or {}
    texts = [state.get("outputText")]
    if state.get("status") == "failed":
        error = state.get("error")
        texts += [error.get("message") if isinstance(error, dict) else error,
                  state.get("errorMessage"), state.get("message")]
    command = str((detail.get("input") or {}).get("command") or detail.get("toolName") or "a tool call")
    for text in [str(t) for t in texts if isinstance(t, str) and t]:
        line = next((ln.strip() for ln in text.splitlines() if vibe_nested_sandbox(ln)), None)
        if line:
            return command, line
    return None


def _vibe_next_rung(config: dict, runner: str, environ: dict) -> str:
    """The executor after `runner` in the saved ladder, as the usage-limit refusal names it."""
    at = dt.datetime.now(dt.timezone.utc)
    return _executor_after(ordered_ladder(config, at), runner, environ, at)


def _vibe_sandboxed_tool_refusal(tool: str, config: dict, runner: str, environ: dict) -> str:
    """The refusal a brief with its own sandbox tool gets, on create and on follow-up alike."""
    return (f"`{tool}` applies its own macOS sandbox, which cannot start inside a Vibe round; "
            f"pass --ignore-sandbox-tools to send the brief anyway; "
            f"next rung: {_vibe_next_rung(config, runner, environ)}")


def vibe_seal_reason() -> str | None:
    """None when the macOS sandbox can seal a round here; otherwise one short sentence saying why it
    cannot: sandbox-exec is not installed (this is not macOS), or a sandbox is already applied to this
    process and a second one cannot go inside it."""
    if not os.path.exists(VIBE_SANDBOX):
        return (f"{VIBE_SANDBOX} is not installed: this machine is not macOS, or the tool is missing"
                if sys.platform != "darwin" else f"{VIBE_SANDBOX} is not installed on this Mac")
    try:
        res = subprocess.run([VIBE_SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"],
                             capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{VIBE_SANDBOX} cannot run a command in a sandbox here ({exc.__class__.__name__})"
    if res.returncode != 0:
        return f"{VIBE_SANDBOX} cannot apply a sandbox here: one is already applied to this process"
    return None


def _vibe_message_text(event: dict) -> str:
    return "".join(str(part.get("text") or "") for part in (event.get("content") or [])
                   if isinstance(part, dict) and part.get("type") == "text")


def vibe_outcome(events: list[dict], exit_code: int | None, export: dict | None) -> dict:
    """Status, session and final text of a Vibe round, from its streaming events and its export.json,
    in the cli_outcome shape. There is no final result event: the process exits. Exit 0 finished the
    round and the result is the last assistant message; the session is the first event's, else the
    export's. An ERROR takes the export's error message when there is one, and a round the CLI
    stopped early (exit 3) also names the export's outcome word."""
    export = export if isinstance(export, dict) else {}
    session = next((e.get("sessionId") for e in events if isinstance(e, dict) and e.get("sessionId")), None)
    if session is None:
        session = export.get("session_id")
    if exit_code == 0:
        status = "FINISHED"
    elif exit_code is None:
        status = "RUNNING"
    elif exit_code < 0 or exit_code in (130, 137, 143):
        status = "CANCELLED"
    else:
        status = "ERROR"
    text = next((_vibe_message_text(e) for e in reversed(events)
                 if isinstance(e, dict) and e.get("type") == "message" and e.get("role") == "assistant"), "")
    if status == "ERROR":
        error = export.get("error")
        message = str(error.get("message") or "") if isinstance(error, dict) else ""
        if message:
            text = message
        if exit_code == 3 and export.get("outcome"):
            text = (text + "\n" if text else "") + str(export["outcome"])
    return {"status": status, "session_id": session, "result": text, "durationMs": None, "exit": exit_code}


def vibe_limit(export: dict | None, at: dt.datetime | None = None) -> dict | None:
    """The usage limit a Vibe round ran into, from its export's error code only (the message is never
    parsed: another runner's words can quote it). A spent Vibe allowance (usage_limit, HTTP 402) lasts
    until the first of the next month after `at`; a rate limit (429) ten minutes."""
    error = export.get("error") if isinstance(export, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if code == "usage_limit":
        return {"kind": "allowance",
                "resetsAt": _stamp(_first_of_next_month(at or dt.datetime.now(dt.timezone.utc))),
                "resetsIn": None}
    if code == "rate_limit":
        return {"kind": "rate", "resetsAt": None, "resetsIn": "10 minutes"}
    return None


def _read_vibe_export(r: Path) -> dict | None:
    """The round's export.json, the CLI's own record of its outcome, session, usage and error. A round
    killed before the CLI wrote it, or one whose export is not JSON, reads as None."""
    try:
        export = json.loads((r / "vibe" / "export.json").read_text())
    except (OSError, ValueError):
        return None
    return export if isinstance(export, dict) else None


def _round_is_vibe(r: Path) -> bool:
    """True when the run that owns this round folder was started on a Vibe provider."""
    try:
        agent = json.loads((r.parent.parent / "agent.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(agent, dict) and agent.get("runnerKind") == "vibe"


# ---------------------------------------------------------------- executor ladder + gates (tested)

# The executors a person may have, in the order to try them: cli = Cursor CLI, glm = GLM Coding Plan,
# cloud = Cursor Cloud Agent, subagent = a Claude subagent the coordinator dispatches itself.
EXECUTORS = ("cli", "glm", "cloud", "subagent")
# Optional, and off until the owner sets one. Absent research leaves every session as it was.
RESEARCH_AGENTS = ("codex",)

# Files whose changes are architecture or release gates: the coordinator reviews those itself instead
# of trusting an executor with them. A repository's own guard or boundary tests belong in
# <state>/gates.txt, not here (these must not catch an ordinary source or test file).
DEFAULT_GATE_GLOBS = [
    "**/.importlinter", "**/.dependency-cruiser*", "**/*architecture*test*", "**/test_*architecture*",
    "**/*archunit*", ".github/workflows/**", "**/eslint.config.*", "**/.eslintrc*",
    "**/deny.toml", "**/clippy.toml",
]

# The reviewer's bar ships as files: the brief template, and where a repository keeps its architecture rules.
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
RULE_FILES = ("CLAUDE.md", "AGENTS.md", "ARCHITECTURE.md", "docs/adr", "docs/decisions", "doc/adr", "adr")


def config_path(environ: dict) -> Path:
    """Where the ladder is saved: $KERYX_CONFIG, else the XDG config home, else ~/.config."""
    if environ.get("KERYX_CONFIG"):
        return Path(environ["KERYX_CONFIG"])
    if environ.get("XDG_CONFIG_HOME"):
        return Path(environ["XDG_CONFIG_HOME"]) / "keryx" / "config.json"
    return Path(environ.get("HOME") or os.path.expanduser("~")) / ".config" / "keryx" / "config.json"


# Z.ai: [1308][Usage limit reached for 5 hour. Your limit will reset at …] and
# [1310][Weekly/Monthly Limit Exhausted. Your limit will reset at …] (both seen in the field).
GLM_LIMIT = re.compile(r"\[13\d\d\]\[(?:Usage limit reached for (?P<kind>[^.\]]+?)|(?P<span>\w+(?:/\w+)*) Limit Exhausted)\. "
                       r"Your limit will reset at (?P<at>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
CURSOR_LIMIT = re.compile(r"(?P<kind>\w+) usage limit reached\. It resets in (?P<span>[^.]+?)\.", re.I)
GLM_UTC_OFFSET = dt.timedelta(hours=8)  # Z.ai prints its reset time in UTC+8, no DST
# A provider endpoint behind `codex exec`: an allowance spent answers HTTP 402 (Mistral's monthly Vibe
# Code allowance with pay-as-you-go off) and a rate limit answers 429. Codex prints one of three shapes,
# and only these: "unexpected status 402", "last status: 402" once retries are spent, or
# "raw_status_code":402. The same three for 429. A looser "status 402" would match another runner's words.
CODEX_ALLOWANCE = re.compile(r'unexpected status 402\b|last status: 402\b|"raw_status_code":402\b')
# The ChatGPT plan's message (codex-rs protocol error.rs): "You’ve hit your usage limit. … or try again at <T>."
# or "… try again later."; <T> is the machine's local time, a bare time on the same day.
CHATGPT_LIMIT = re.compile(r"You[’']ve hit your usage limit[^\n]*?[Tt]ry again (?:at (?P<at>[^\n]+?)|(?P<later>later))\.(?:\s|$)")
# A ChatGPT workspace with no credit left or at its spend cap (the same file, RateLimitReachedType::Workspace*).
# Codex gives no reset time and someone must act, so the rung is looked at again a day later.
CHATGPT_WORKSPACE = re.compile(r"Your workspace is out of credits\.|You hit your spend cap set (?:in|by the owner of) "
                               r"your workspace\.")
CODEX_RATE = re.compile(r'unexpected status 429\b|last status: 429\b|"raw_status_code":429\b')


def _first_of_next_month(at: dt.datetime) -> dt.datetime:
    """00:00:00 UTC on the first day of the month after `at`: a monthly allowance resets then."""
    moment = _as_utc(at)
    year, month = (moment.year + 1, 1) if moment.month == 12 else (moment.year, moment.month + 1)
    return dt.datetime(year, month, 1, tzinfo=dt.timezone.utc)


def _chatgpt_reset(stamp: str, at: dt.datetime | None) -> str | None:
    """A ChatGPT reset time (`3:45 PM`, or `Nov 20th, 2026 3:45 PM`) read as machine-local time, as a UTC
    stamp; None when it does not parse. A bare time takes the local date of `at` (now), never rolled on."""
    stamp = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", stamp.strip())
    now = (at or dt.datetime.now(dt.timezone.utc))
    now = (now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)).astimezone()
    try:
        local = dt.datetime.strptime(stamp, "%b %d, %Y %I:%M %p")
    except ValueError:
        try:
            clock = dt.datetime.strptime(stamp, "%I:%M %p")
        except ValueError:
            return None
        local = dt.datetime.combine(now.date(), clock.time())
    return _stamp(local.astimezone(dt.timezone.utc))


def usage_limit(text: str, at: dt.datetime | None = None, codex: bool = True) -> dict | None:
    """Read a usage-limit message a run already printed: {"kind", "resetsAt", "resetsIn"}, else None.

    Never probes anything. GLM (Z.ai) and Cursor messages count for every runner. A codex provider's
    HTTP 402 and 429 count only when `codex` is set, which is a codex round's own report: another
    runner's words can contain the same text. A 402 lasts until the first of the next month after `at`
    (now UTC); a 429 lasts ten minutes. 401 and 400 are not limits."""
    m = GLM_LIMIT.search(text or "")
    if m:
        local = dt.datetime.strptime(m.group("at"), "%Y-%m-%d %H:%M:%S")
        return {"kind": m.group("kind") or m.group("span").lower(),
                "resetsAt": (local - GLM_UTC_OFFSET).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "resetsIn": None}
    m = CURSOR_LIMIT.search(text or "")
    if m:
        return {"kind": m.group("kind").lower(), "resetsAt": None, "resetsIn": m.group("span")}
    if not codex:
        return None
    body = text or ""
    m = CHATGPT_LIMIT.search(body)
    if m:
        reset = _chatgpt_reset(m.group("at"), at) if m.group("at") else None
        return {"kind": "plan", "resetsAt": reset, "resetsIn": None if reset else "5 hours"}
    if CHATGPT_WORKSPACE.search(body):
        return {"kind": "workspace", "resetsAt": None, "resetsIn": "1 day"}
    if CODEX_ALLOWANCE.search(body):
        moment = at or dt.datetime.now(dt.timezone.utc)
        return {"kind": "allowance", "resetsAt": _stamp(_first_of_next_month(moment)), "resetsIn": None}
    if CODEX_RATE.search(body):
        return {"kind": "rate", "resetsAt": None, "resetsIn": "10 minutes"}
    return None


def _round_is_codex(r: Path) -> bool:
    """True when the run that owns this round folder was started on a codex provider."""
    try:
        agent = json.loads((r.parent.parent / "agent.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(agent, dict) and agent.get("runnerKind") == "codex"


def round_usage_limit(r: Path) -> dict | None:
    """The usage limit a finished round ran into. A Vibe round reads its own export.json (stamped with
    the export file's time) and nothing else: the event log can quote a limit message from a file the
    executor read. Every other round reads its report (result.md, stderr.log) only, and Codex's 402
    and 429 wording counts only for a round whose runnerKind is codex."""
    if _round_is_vibe(r):
        export = _read_vibe_export(r)
        if export is None:
            return None
        written = dt.datetime.fromtimestamp((r / "vibe" / "export.json").stat().st_mtime, dt.timezone.utc)
        return vibe_limit(export, written)
    codex = _round_is_codex(r)
    texts = []
    for name in ("result.md", "stderr.log"):
        if (r / name).exists():
            written = dt.datetime.fromtimestamp((r / name).stat().st_mtime, dt.timezone.utc)
            texts.append(((r / name).read_text(errors="replace"), written))
    for text, written in texts:
        found = usage_limit(text, written, codex=codex)
        if found:
            return found
    return None


def report_usage_limit(d: Path, r: Path, limit: dict) -> None:
    environ = dict(os.environ)
    runner = load_agent(d).get("runner")
    if isinstance(runner, str) and runner:
        config = _budget_config(environ)
        provider = config["providers"].get(runner, {}) if config else {}
        if is_login_provider(provider):
            meter = read_codex_meter(codex_login_home(provider, environ), environ)
            limit = limit_from_meter(meter) or limit
    if limit.get("resetsAt"):
        when = f"resets at {limit['resetsAt']}"
    elif limit.get("resetsIn"):
        when = f"resets in {limit['resetsIn']}"
    else:
        when = "reset time unknown"
    print(f"USAGE_LIMIT  {limit['kind']} limit; {when}")
    ended = _plan_ended_map(environ, dt.datetime.now(dt.timezone.utc)).get(runner)
    if ended:
        print(f"      {runner}: plan ended {ended}; the reset does not bring it back, go to the next rung")
    else:
        print("      reset within ~45 min: wait, then followup on this slug (or create on it again if followup finds "
              "no session); later: the next rung (keryx.py executors --after RUNNER; inline means you)")
    append_log(d, "dispatch", f"round {r.name}: usage limit ({limit['kind']})", "the executor reported its limit",
               f"{r / 'result.md'}", when)
    if isinstance(runner, str) and runner:
        # The same limit applies to every session on this machine, not only this round's run.json.
        # A limits file that cannot be written must not take down wait or status: the round already ended.
        try:
            until = record_limit(environ, runner, limit, dt.datetime.now(dt.timezone.utc))
        except OSError as exc:
            print(f"could not record the limit for {runner}: {exc.strerror or exc}")
        else:
            if until:
                print(f"recorded   {runner} is left out of keryx.py executors until {until}")


SETUP_NOTE = ("keryx is not set up on this machine: run `keryx.py setup --detect`, then ask the owner "
              "which executors to use, in which order")


def setup_note(environ: dict) -> str | None:
    """A one-line note while no executor ladder has been saved; None once it exists."""
    return None if config_path(environ).exists() else SETUP_NOTE


_OPAQUE_RUN = re.compile(r"[A-Za-z0-9]{32,}")


def looks_secret(text: str) -> bool:
    """True for a credential-looking NAME=value pair, a known token prefix, or a long opaque run."""
    return _has_credential(text) or _OPAQUE_RUN.search(text) is not None


# A secret word anywhere in a name counts, run together or not (PGPASSWORD, privatekey, API_KEY2). Only plain words that
# hold one by accident are let through: hiding a word too many is better than showing a secret.
SUMMARY_SECRET = re.compile(
    r"passw|passphrase|secret(?!ar)|credential|token(?!i[sz])|(?<!mon)(?<!tur)(?<!don)key(?!board|note|word|stone)", re.I)


def _has_credential(text: str, *, summary: bool = False) -> bool:
    secret_name = (SUMMARY_SECRET if summary else SECRET_ENV).search
    for m in re.finditer(r"([A-Za-z_][\w.-]*)\s*[=:]\s*(?=\S)", text):
        if secret_name(m.group(1)):
            return True
    boundary = r"(?<![A-Za-z0-9])" if summary else ""
    return re.search(boundary + r"(?:ghp_|github_pat_|sk-|xox|AKIA|glpat-)[A-Za-z0-9_-]{16,}", text) is not None


def memory_file(scope: str, environ: dict) -> Path | None:
    if scope == "user":
        return config_path(environ).parent / "memory.md"
    try:
        return main_worktree() / ".keryx" / "memory.md"
    except LoopError:
        return None


def legacy_memory_file() -> Path | None:
    """The repository's memory as a pre-1.2 run left it, under the git common dir; None outside a repository."""
    try:
        return legacy_root() / "memory.md"
    except LoopError:
        return None


def parse_executors(text: str, providers=()) -> list[str]:
    """Comma-separated executor names: whitespace stripped, duplicates dropped keeping the first. A provider
    declared in `providers` (the config's name -> entry mapping, or the names alone) is an executor; bare
    `codex` never is: a provider has a name of its own."""
    declared = list(providers)  # a dict yields its names, the config view yields the same
    out: list[str] = []
    for name in (part.strip() for part in text.split(",")):
        if not name:
            continue
        if name not in EXECUTORS and name not in declared:
            choose = ", ".join(EXECUTORS + tuple(declared))
            raise LoopError(f"unknown executor {name!r}; choose from {choose}")
        if name not in out:
            out.append(name)
    if not out:
        raise LoopError("no executors in the list")
    return out


_ORDERS = ("ladder", "resets")
_RESET_EVERY = ("month", "week")
# A date alone is midnight UTC. Anything else, including a time with no Z, is not a reset.
_RESET_NEXT = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}):(\d{2})Z)?$")


def _parse_next(value: object) -> dt.datetime | None:
    """YYYY-MM-DD (midnight UTC) or YYYY-MM-DDTHH:MM:SSZ. None when it is neither, or not a real date."""
    if not isinstance(value, str):
        return None
    match = _RESET_NEXT.fullmatch(value)
    if not match:
        return None
    year, month, day, hour, minute, second = match.groups()
    try:
        return dt.datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0),
                           int(second or 0), tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def _validated_resets(path: Path, resets: object, providers=()) -> dict:
    """`resets` as saved. Every refusal names `path` first. `every` absent or null is a one-off."""
    if not isinstance(resets, dict):
        raise LoopError(f'{path}: "resets" must be an object')
    for name, spec in resets.items():
        if name not in EXECUTORS and name not in providers:
            raise LoopError(f"{path}: unknown executor {name!r} in resets")
        if not isinstance(spec, dict):
            raise LoopError(f"{path}: reset for {name} must be an object")
        if _parse_next(spec.get("next")) is None:
            raise LoopError(f"{path}: reset for {name} needs next as YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ")
        if "every" in spec and spec.get("every") is not None and spec.get("every") not in _RESET_EVERY:
            raise LoopError(f"{path}: reset for {name} every must be month or week")
    return resets


def _validated_providers(path: Path, providers: object) -> dict:
    """`providers` as saved: name -> a normalised entry (runner, baseUrl, keyFile, model, effort?,
    codexConfig?), or for a ChatGPT login (runner, codexHome, model, effort?, codexConfig?). Every refusal
    names `path` first. A provider names a key file or a Codex home, never a key."""
    if not isinstance(providers, dict):
        raise LoopError(f'{path}: "providers" must be an object')
    out: dict[str, dict] = {}
    for name, spec in providers.items():
        if name in EXECUTORS or not PROVIDER_NAME.fullmatch(name):
            raise LoopError(f"{path}: provider name {name!r} must be 2-31 characters of lowercase letters, "
                            f"digits and dashes, and not a built-in executor ({', '.join(EXECUTORS)})")
        where = f"{path}: provider {name}"
        if not isinstance(spec, dict):
            raise LoopError(f"{where} must be an object")
        if spec.get("runner") not in PROVIDER_RUNNERS:
            raise LoopError(f'{where} "runner" must be one of: {", ".join(PROVIDER_RUNNERS)}')
        if "key" in spec:
            raise LoopError(f'{where} names a key file (keyFile), never a key ("key")')
        if spec.get("runner") == "vibe":
            for setting in ("baseUrl", "codexHome", "codexConfig"):
                if setting in spec:
                    raise LoopError(f'{where} names "{setting}", a codex provider\'s setting; a Vibe provider '
                                    "needs keyFile, model and the optional effort")
            if not isinstance(spec.get("keyFile"), str) or not spec["keyFile"].strip():
                raise LoopError(f'{where} needs "keyFile" as a path holding the API key')
            if not isinstance(spec.get("model"), str) or not spec["model"].strip():
                raise LoopError(f'{where} needs "model" as the model id to run')
            if spec.get("effort") is not None and not isinstance(spec["effort"], str):
                raise LoopError(f'{where} "effort" must be a string (the model\'s thinking level)')
            entry = {"runner": "vibe", "keyFile": spec["keyFile"], "model": spec["model"]}
            if spec.get("effort") is not None:
                entry["effort"] = spec["effort"]
            out[name] = entry
            continue
        login = "codexHome" in spec
        if login:
            if "baseUrl" in spec or "keyFile" in spec:
                raise LoopError(f'{where} has "codexHome" (a ChatGPT login) and "baseUrl"/"keyFile" (an API key): '
                                "a provider has one or the other")
            if not isinstance(spec["codexHome"], str) or not spec["codexHome"].strip():
                raise LoopError(f'{where} "codexHome" must be a path to a Codex home with a ChatGPT login')
        else:
            if not isinstance(spec.get("baseUrl"), str) or not spec["baseUrl"].startswith("https://"):
                raise LoopError(f'{where} "baseUrl" must be an https:// URL (or name a "codexHome" for a ChatGPT login)')
            if not isinstance(spec.get("keyFile"), str) or not spec["keyFile"].strip():
                raise LoopError(f'{where} needs "keyFile" as a path holding the API key')
        if not isinstance(spec.get("model"), str) or not spec["model"].strip():
            raise LoopError(f'{where} needs "model" as the model id to run')
        if spec.get("effort") is not None and not isinstance(spec["effort"], str):
            raise LoopError(f'{where} "effort" must be a string (the model\'s reasoning effort)')
        config = spec.get("codexConfig")
        if config is not None:
            if not isinstance(config, dict):
                raise LoopError(f'{where} "codexConfig" must be an object of Codex settings')
            for key, value in config.items():
                if key in CODEX_OWNED_CONFIG:
                    raise LoopError(f'{where} "codexConfig" may not set {key} (keryx owns it)')
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key):
                    raise LoopError(f"{where} codexConfig setting {key!r} is not a plain setting name")
                if not isinstance(value, (str, int, float, bool)):
                    raise LoopError(f"{where} codexConfig setting {key!r} needs a string, number or boolean value")
        if login:
            entry = {"runner": spec["runner"], "codexHome": spec["codexHome"], "model": spec["model"]}
        else:
            entry = {"runner": spec["runner"], "baseUrl": spec["baseUrl"], "keyFile": spec["keyFile"],
                     "model": spec["model"]}
        if spec.get("effort") is not None:
            entry["effort"] = spec["effort"]
        if config is not None:
            entry["codexConfig"] = config
        out[name] = entry
    return out


def _validated_research(path: Path, value: object) -> dict | None:
    """The research agent, or None when it is absent or null. Every refusal names `path` and `research`."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise LoopError(f'{path}: "research" must be an object')
    unknown = sorted(set(value) - {"agent", "model", "effort"})
    if unknown:
        raise LoopError(f'{path}: "research" has unknown {", ".join(unknown)}')
    agent = value.get("agent")
    if agent not in RESEARCH_AGENTS:
        raise LoopError(f"{path}: unknown research agent {agent!r}; "
                        f"choose from {', '.join(RESEARCH_AGENTS)}")
    out = {"agent": agent}
    for key in ("model", "effort"):
        if key not in value:
            continue
        item = value[key]
        if not isinstance(item, str) or not item.strip():
            raise LoopError(f'{path}: "research" {key} must be a non-empty string')
        out[key] = item.strip()
    return out


def _kept_research(current: object, agent: str) -> dict:
    """What `setup --research` saves: the agent, plus model and effort when that agent is already the one set."""
    research: dict = {"agent": agent}
    if isinstance(current, dict) and current.get("agent") == agent:
        for key in ("model", "effort"):
            if key in current:
                research[key] = current[key]
    return research


def _validated_trial(path: Path, value: object, providers: dict) -> dict:
    where = f'{path}: "trial"'
    if not isinstance(value, dict):
        raise LoopError(f"{where} must be an object")
    if not isinstance(value.get("name"), str) or not value["name"].strip():
        raise LoopError(f'{where} "name" must be a non-empty string')
    arms = value.get("arms")
    if not isinstance(arms, list) or not arms or not all(isinstance(arm, str) for arm in arms):
        raise LoopError(f'{where} "arms" must be a non-empty list of executor names')
    for arm in arms:
        if arm not in EXECUTORS and arm not in providers:
            raise LoopError(f'{where} "arms" names unknown executor {arm!r}')
    sizes = value.get("sizes")
    if not isinstance(sizes, list) or not sizes or any(size not in ("S", "M", "L") for size in sizes):
        raise LoopError(f'{where} "sizes" must be a non-empty list of S, M or L')
    if not isinstance(value.get("seed"), str):
        raise LoopError(f'{where} "seed" must be a string')
    until = value.get("until")
    if not isinstance(until, str) or len(until) != 10 or not until.isascii() or _parse_next(until) is None:
        raise LoopError(f'{where} "until" must be a date in YYYY-MM-DD format')
    return {key: value[key] for key in ("name", "arms", "sizes", "seed", "until")}


def _trial_run_dir(d: Path) -> Path:
    """Find the nearest declaring parent and use the current state layout for the assignment."""
    runs = state_root() if d.parent.name == "cursor-loop" else d.parent
    if "-" not in d.name:
        return runs / d.name
    roots = [runs]
    if d.parent != runs:
        roots.append(d.parent)
    elif runs.parent.name == ".keryx":
        try:
            roots.append(legacy_root())
        except LoopError:
            pass
    prospective = None if d.is_dir() else d
    prefix = d.name.rpartition("-")[0]
    while prefix:
        for root in roots:
            parent = root / prefix
            if not parent.is_dir():
                continue
            slices, _ = _later_prefix_folders(parent, prospective=prospective, roots=roots, include_unstarted=True)
            if d in slices:
                return runs / prefix
        prefix = prefix.rpartition("-")[0]
    return runs / d.name


def trial_arm(trial: dict, slug: str) -> str:
    """Hash the given slug exactly. The caller resolves slice ownership first."""
    digest = hashlib.sha256(f"{trial['seed']}:{slug}".encode()).hexdigest()
    return trial["arms"][int(digest, 16) % len(trial["arms"])]


def _active_trial(config: dict, at: dt.datetime) -> dict | None:
    trial = config.get("trial")
    if trial and at.date().isoformat() <= trial["until"]:
        return trial
    return None


def _config_view(path: Path, data: object) -> dict:
    """The validated executor settings. Unknown keys are ignored. Every refusal names `path` first.

    While the order is `ladder` a bad `resets` is read as none, so the dates can never break the saved order;
    in the `resets` order it is refused."""
    if not isinstance(data, dict):
        raise LoopError(f'{path}: "executors" must be a list of names')
    names = data.get("executors")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise LoopError(f'{path}: "executors" must be a list of names')
    providers = _validated_providers(path, data.get("providers", {}))
    try:
        ladder = parse_executors(",".join(names), providers)
    except LoopError as exc:
        raise LoopError(f"{path}: {exc}") from exc
    order = data.get("order", "ladder")
    if order not in _ORDERS:
        raise LoopError(f"{path}: unknown order {order!r}; choose from {', '.join(_ORDERS)}")
    budget = data.get("budget", False)
    if not isinstance(budget, bool):
        raise LoopError(f'{path}: "budget" must be a boolean')
    try:
        resets = _validated_resets(path, data.get("resets", {}), providers)
    except LoopError:
        if order == "resets":
            raise
        resets = {}
    caps = data.get("maxParallel", {})
    if not isinstance(caps, dict) or not all(isinstance(name, str) and name
                                             and isinstance(value, int) and not isinstance(value, bool)
                                             and value >= 1 for name, value in caps.items()):
        raise LoopError(f'{path}: "maxParallel" must map each runner to a whole number of at least 1')
    roots = data.get("roots", [])
    if not isinstance(roots, list) or not all(isinstance(root, str) for root in roots):
        raise LoopError(f'{path}: "roots" must be a list of folders that hold repositories')
    config = {"executors": ladder, "order": order, "budget": budget, "resets": resets, "providers": providers,
              "maxParallel": caps, "roots": roots, "research": _validated_research(path, data.get("research"))}
    if "trial" in data:
        config["trial"] = _validated_trial(path, data["trial"], providers)
    return config


def load_config(environ: dict) -> dict:
    """The saved ladder, or the Claude subagent alone when it was never saved.

    `order` is `ladder` (the saved order) unless the file says `resets`. `resets` is read either way
    and changes the order only when `order` is `resets`. `providers` is the declared provider runners,
    an empty mapping when none are declared. `research` is the optional research agent, or None when
    none is set, a missing file included. `budget` is off unless explicitly enabled."""
    path = config_path(environ)
    if not path.exists():
        return {"executors": ["subagent"], "order": "ladder", "budget": False, "resets": {}, "providers": {},
                "maxParallel": {}, "roots": [], "research": None}
    try:
        data = json.loads(path.read_text())
    except ValueError as exc:
        raise LoopError(f"{path} is not valid JSON: {exc}") from exc
    return _config_view(path, data)


def _budget_config(environ: dict) -> dict | None:
    """The settings for optional budget lookups inside existing commands."""
    try:
        config = load_config(environ)
    except (OSError, LoopError):
        # Progress and usage-limit reporting also work without a readable executor config.
        return None
    return config if config["budget"] else None


def _add_months(anchor: dt.datetime, k: int) -> dt.datetime:
    """`anchor` plus `k` calendar months. The day is `anchor`'s own day, clamped to that month's end."""
    index = (anchor.month - 1) + k
    year = anchor.year + index // 12
    month = index % 12 + 1
    day = min(anchor.day, calendar.monthrange(year, month)[1])
    return anchor.replace(year=year, month=month, day=day)


def _month_after(anchor: dt.datetime, at: dt.datetime) -> dt.datetime:
    """The monthly reset strictly after `at`. `k` is the month distance, not a step per month."""
    k = (at.year - anchor.year) * 12 + (at.month - anchor.month)
    if k < 0:
        k = 0
    when = _add_months(anchor, k)
    if when <= at:
        when = _add_months(anchor, k + 1)
    return when


def next_reset(spec: dict, at: dt.datetime) -> str | None:
    """The first reset strictly after `at`, as YYYY-MM-DDTHH:MM:SSZ.

    `week` adds 7 days and `month` adds calendar months, both counted from `next` itself
    (31 January, then 28 February, then 31 March). A one-off at or before `at` is None.
    A naive `at` is UTC, the same as a stamp with no zone. `k` is arithmetic, so an old `next`
    does not walk one period at a time."""
    if not isinstance(spec, dict):
        return None
    anchor = _parse_next(spec.get("next"))
    if anchor is None:
        return None
    moment = _as_utc(at)
    every = spec.get("every")
    if anchor > moment:
        when = anchor  # the next reset as saved: never counted back from it
    elif every == "week":
        elapsed = moment - anchor
        period = 7 * 86400 * 1_000_000
        microseconds = (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
        when = anchor + dt.timedelta(days=7 * (microseconds // period + 1))
    elif every == "month":
        when = _month_after(anchor, moment)
    else:
        return None  # a one-off reset that has passed
    return _stamp(when)


def ordered_ladder(config: dict, at: dt.datetime) -> list[str]:
    """Who to try, in order. `ladder` is the saved order. `resets` puts soonest-reset first.

    Executors with no reset still to come follow, in the saved order. A tie keeps the saved order.
    Nothing is removed for a usage limit."""
    ladder = list(config["executors"])
    if config.get("order", "ladder") != "resets":
        return ladder
    resets = config.get("resets") if isinstance(config.get("resets"), dict) else {}
    ranked: list[tuple[str, int, str]] = []
    rest: list[str] = []
    for index, name in enumerate(ladder):
        spec = resets.get(name)
        when = next_reset(spec, at) if isinstance(spec, dict) else None
        if when is None:
            rest.append(name)
        else:
            ranked.append((when, index, name))
    ranked.sort()
    return [name for _, _, name in ranked] + rest


def next_executor(ladder: list[str], current: str) -> str:
    """The executor to try after `current`: the next rung, the first rung for a runner outside the
    ladder, and "inline" (the coordinator writes the code itself) after the last."""
    if current not in ladder:
        return ladder[0]
    rest = ladder[ladder.index(current) + 1:]
    return rest[0] if rest else "inline"


# <n> minute(s) | hour(s) | day(s) | week(s). "an hour" and "soon" are not a time.
_LIMIT_SPAN = re.compile(r"(\d+)\s+(minute|hour|day|week)s?", re.IGNORECASE)
_LIMIT_STAMP = "%Y-%m-%dT%H:%M:%SZ"


def _limits_path(environ: dict) -> Path:
    """Machine-wide usage limits, beside the ladder: <config dir>/limits.json."""
    return config_path(environ).parent / "limits.json"


def _as_utc(at: dt.datetime) -> dt.datetime:
    if at.tzinfo is None:
        return at.replace(tzinfo=dt.timezone.utc)
    return at.astimezone(dt.timezone.utc)


def _stamp(at: dt.datetime) -> str:
    return _as_utc(at).strftime(_LIMIT_STAMP)


def _parse_stamp(value: object) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return dt.datetime.strptime(value, _LIMIT_STAMP).replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def _meter_windows(meter: dict | None) -> list[dict]:
    windows = meter.get("windows") if isinstance(meter, dict) else None
    if not isinstance(windows, list):
        return []
    return [window for window in windows if isinstance(window, dict)
            and isinstance(used := window.get("usedPercent"), (int, float))
            and not isinstance(used, bool) and 0 <= used < float("inf")]


def limit_from_meter(meter: dict | None) -> dict | None:
    """The exhausted window whose reset is latest."""
    earliest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    exhausted = (window for window in _meter_windows(meter) if window["usedPercent"] >= 100)
    window = max(exhausted, key=lambda item: _parse_stamp(item.get("resetsAt")) or earliest, default=None)
    if window is None:
        return None
    minutes = window.get("minutes")
    kind = "5 hour" if minutes == 300 else "weekly" if minutes == 10080 else f"{minutes} minute"
    reset = _parse_stamp(window.get("resetsAt"))
    return {"kind": kind, "resetsAt": _stamp(reset) if reset is not None else None, "resetsIn": None}


def _read_meter_cache(path: Path) -> dict:
    try:
        cache = json.loads(path.read_text())
    except (OSError, ValueError, RecursionError):
        return {}
    return cache if isinstance(cache, dict) else {}


def codex_meters(config: dict, environ: dict, at: dt.datetime, max_age: int = 600) -> dict[str, dict | None]:
    """Read each Codex login's meter or reuse its latest result, including a failed read."""
    providers = config.get("providers", {})
    logins = {name: providers[name] for name in ordered_ladder(config, at)
              if name in providers and is_login_provider(providers[name])}
    if not logins:
        return {}
    path = config_path(environ).parent / "meters.json"
    cache = _read_meter_cache(path) if max_age > 0 else {}
    moment = _as_utc(at)
    meters = {}
    updates = {}
    for name, provider in logins.items():
        home = codex_login_home(provider, environ)
        entry = cache.get(name)
        if isinstance(entry, dict) and entry.get("home") == str(home) and "meter" in entry:
            read = _parse_stamp(entry.get("read"))
            cached = entry["meter"]
            if (read is not None and 0 <= (moment - read).total_seconds() < max_age
                    and (cached is None or isinstance(cached, dict))):
                meters[name] = cached
                continue
        meter = read_codex_meter(home, environ)
        meters[name] = meter
        updates[name] = {"read": _stamp(moment), "home": str(home), "meter": meter}
    if updates:
        # Re-read after the exchanges to keep other entries published while they were in flight.
        cache = _read_meter_cache(path)
        cache.update(updates)
        try:
            _write_json_atomic(path, cache, ".meters-")
        except OSError:
            pass  # The readings are still useful if the cache cannot be written.
    return meters


def credit_to_spend(meter: dict | None, at: dt.datetime, work_waiting: bool, within_days: int = 3) -> dict | None:
    """The reset credit worth spending now: work is waiting, the weekly window is used up and an available
    credit would expire within `within_days`. The one expiring first, else None."""
    if not work_waiting or not isinstance(meter, dict):
        return None
    if not any(window.get("minutes") == 10080 and window["usedPercent"] >= 100 for window in _meter_windows(meter)):
        return None
    moment = _as_utc(at)
    limit = moment + dt.timedelta(days=within_days)
    found = []
    for credit in meter.get("credits") or []:
        if not isinstance(credit, dict) or credit.get("status") != "available":
            continue
        expires = _parse_stamp(credit.get("expiresAt"))
        if expires is not None and moment < expires <= limit:
            found.append((expires, credit))
    return min(found, key=lambda pair: pair[0])[1] if found else None


def _soonest_credit(meter: dict | None, at: dt.datetime) -> dict | None:
    found = []
    for credit in (meter.get("credits") or []) if isinstance(meter, dict) else []:
        if isinstance(credit, dict) and credit.get("status") == "available":
            expires = _parse_stamp(credit.get("expiresAt"))
            if expires is None or expires > _as_utc(at):
                found.append((expires or dt.datetime.max.replace(tzinfo=dt.timezone.utc), credit))
    return min(found, key=lambda pair: pair[0])[1] if found else None


def _credits_path(environ: dict) -> Path:
    return config_path(environ).parent / "credits.jsonl"


def _spend_credit(name: str, provider: dict, credit: dict, environ: dict) -> str | None:
    """Spend one credit on a login and log it (never the credit id)."""
    outcome = consume_reset_credit(codex_login_home(provider, environ), environ, credit["id"], str(uuid.uuid4()))
    if outcome is None:
        return None  # the call failed: nothing was spent, so nothing is logged
    path = _credits_path(environ)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as fh:
            fh.write(json.dumps({"runner": name, "at": _stamp(dt.datetime.now(dt.timezone.utc)),
                                 "expiresAt": credit.get("expiresAt"), "outcome": outcome}) + "\n")
    except OSError:
        pass
    return outcome


def _cache_meter(name: str, provider: dict, meter: dict | None, environ: dict) -> None:
    """Write one login's fresh reading into meters.json, in the shape codex_meters keeps."""
    path = config_path(environ).parent / "meters.json"
    cache = _read_meter_cache(path)
    cache[name] = {"read": _stamp(dt.datetime.now(dt.timezone.utc)),
                   "home": str(codex_login_home(provider, environ)), "meter": meter}
    try:
        _write_json_atomic(path, cache, ".meters-")
    except OSError:
        pass


def executor_left(name: str, config: dict, environ: dict, at: dt.datetime, meters: dict) -> dict:
    """What remains for one executor, from its meter or the live limit on record."""
    meter = meters.get(name)
    if isinstance(meter, dict):
        reached = meter.get("reached")
        if isinstance(reached, str) and reached:
            left = 0
        else:
            used = max((window["usedPercent"] for window in _meter_windows(meter)), default=None)
            left = max(0, round(100 - used)) if used is not None else None
        limit = limit_from_meter(meter)
        until = limit["resetsAt"] if limit is not None else None
        reset = _parse_stamp(until)
        if reset is not None and reset <= _as_utc(at):
            left, until = None, None
        plan = meter.get("plan")
        return {"name": name, "plan": plan if isinstance(plan, str) else None,
                "left": left, "until": until, "source": "meter"}
    until = limited_runners(environ, at).get(name)
    if until is not None:
        return {"name": name, "plan": None, "left": 0, "until": until, "source": "limit"}
    return {"name": name, "plan": None, "left": None, "until": None, "source": "none"}


def _until_from_limit(limit: dict, at: dt.datetime) -> str | None:
    """The reset time: resetsAt when it is set, otherwise a span added to `at`. Anything else is None."""
    if not isinstance(limit, dict):
        return None
    resets_at = limit.get("resetsAt")
    if isinstance(resets_at, str) and resets_at.strip():
        return resets_at
    span = limit.get("resetsIn")
    if not isinstance(span, str):
        return None
    match = _LIMIT_SPAN.fullmatch(span.strip())
    if not match:
        return None
    count = int(match.group(1))
    unit = match.group(2).lower()
    delta = {
        "minute": dt.timedelta(minutes=count),
        "hour": dt.timedelta(hours=count),
        "day": dt.timedelta(days=count),
        "week": dt.timedelta(weeks=count),
    }.get(unit)
    if delta is None:
        return None
    try:
        return _stamp(at + delta)
    except (OverflowError, ValueError):
        return None


def _read_limits(path: Path) -> dict:
    """The limits file, or {} when it is missing, unreadable, or not a JSON object. Never raises."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _kept_limit(entry: object) -> dict | None:
    """kind, until and recorded — the only fields a limits file may hold. A bad entry is no limit."""
    if not isinstance(entry, dict):
        return None
    until = entry.get("until")
    if _parse_stamp(until) is None or not isinstance(until, str) or looks_secret(until):
        return None
    kept: dict[str, str] = {"until": until}
    for key in ("kind", "recorded"):
        value = entry.get(key)
        if isinstance(value, str) and value and not looks_secret(value):
            kept[key] = value
    return kept


def _write_limits(path: Path, data: dict) -> None:
    """Publish limits.json by replacing it: a reader sees the old file or the new one, never a torn write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".limits-", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, data: dict, prefix: str) -> None:
    """Publish a JSON file by replacing it, so a reader never sees a torn write."""
    _write_atomic(path, json.dumps(data, indent=2, sort_keys=True) + "\n", prefix)


def _write_atomic(path: Path, text: str, prefix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


GRANT_ACTIONS = ("push", "pr", "merge", "deploy-staging", "deploy-production", "production-data",
                 "branch-delete", "followups", "reset-credits")


def _grants_path(environ: dict) -> Path:
    return config_path(environ).parent / "grants.json"


def _empty_grants() -> dict:
    return {"default": {}, "repos": {}, "sources": {"default": {}, "repos": {}}}


def _read_grants(path: Path, *, strict: bool = True) -> dict:
    if not path.exists():
        return _empty_grants()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        if strict:
            raise LoopError(f"{path} is not valid JSON: {exc}") from exc
        return _empty_grants()
    if not isinstance(data, dict):
        if strict:
            raise LoopError(f"{path} must hold a JSON object")
        return _empty_grants()
    grants = _empty_grants()
    for scope in ("default", "repos"):
        values = data.get(scope, {})
        source_data = data.get("sources", {})
        sources = source_data.get(scope, {}) if isinstance(source_data, dict) else {}
        if not isinstance(values, dict) or not isinstance(sources, dict):
            if strict:
                raise LoopError(f'{path}: "{scope}" and "sources.{scope}" must both be objects')
            continue
        grants[scope] = values
        grants["sources"][scope] = sources
    return grants


def _valid_grant(action: str, value: str) -> bool:
    if action not in GRANT_ACTIONS:
        return False
    return value in ({"none", "safe", "all"} if action == "followups" else {"allow", "ask"})


def _grant_value(data: dict, action: str, repository: str) -> tuple[str, str]:
    default_value = "none" if action == "followups" else "ask"
    repo_values = data.get("repos", {}).get(repository, {})
    if isinstance(repo_values, dict) and action in repo_values:
        value = str(repo_values[action])
        if _valid_grant(action, value):
            return value, "this repository"
    default_values = data.get("default", {})
    if isinstance(default_values, dict) and action in default_values:
        value = str(default_values[action])
        if _valid_grant(action, value):
            return value, "default"
    return default_value, "not granted"


def _save_grant(environ: dict, action: str, value: str, source: str, repository: str, repo_scope: bool) -> None:
    if not _valid_grant(action, value):
        raise LoopError(f"unknown grant {action} {value!r}")
    if looks_secret(source):
        raise LoopError("the grant source looks like a credential; keryx never stores secrets")
    path = _grants_path(environ)
    data = _read_grants(path)
    scope = "repos" if repo_scope else "default"
    if repo_scope:
        data["repos"].setdefault(repository, {})[action] = value
        data["sources"]["repos"].setdefault(repository, {})[action] = source
    else:
        data["default"][action] = value
        data["sources"]["default"][action] = source
    _write_json_atomic(path, data, ".grants-")


def _grant_lines(environ: dict, repository: str) -> list[str]:
    data = _read_grants(_grants_path(environ))
    lines = []
    for action in GRANT_ACTIONS:
        value, origin = _grant_value(data, action, repository)
        lines.append(f"{action}  {value}  ({origin})")
    return lines


def _grant_lookup(environ: dict, action: str, repository: str) -> str:
    if action not in GRANT_ACTIONS:
        raise LoopError(f"unknown grant action {action!r}")
    data = _read_grants(_grants_path(environ), strict=False)
    return _grant_value(data, action, repository)[0]


ANSWER_ROW = re.compile(r"^row (\d+):")


def _answered_rows(rows: list[tuple[int, list[str]]]) -> set[int]:
    answered = set()
    for _, cells in rows:
        if cells[1] == "answer":
            match = ANSWER_ROW.match(cells[2])
            if match:
                answered.add(int(match.group(1)))
    return answered


def _open_questions(rows: list[tuple[int, list[str]]]) -> list[tuple[int, list[str]]]:
    answered = _answered_rows(rows)
    return [(number, cells) for number, cells in rows
            if cells[1] == "waiting" and cells[5] == "open"
            and cells[2].startswith("owner:") and number not in answered]


def _open_followups(rows: list[tuple[int, list[str]]]) -> list[tuple[int, list[str]]]:
    answered = _answered_rows(rows)
    return [(number, cells) for number, cells in rows
            if cells[1] == "next" and cells[5] in {"safe", "risk", "price"}
            and number not in answered]


def _followup_starts(grant: str, result: str) -> bool:
    """The owner's followups grant: `safe` starts safe rows, `all` starts safe and risk. A price never starts."""
    return (grant == "safe" and result == "safe") or (grant == "all" and result in {"safe", "risk"})


_FROM_SPEC = re.compile(r"([a-z0-9][a-z0-9-]{0,60}):([1-9]\d*)")
# An intake names a follow-up as `SLUG row N`, `SLUG:N` or `SLUG#N`. Part of a longer name, a path or a URL is not one.
_INTAKE_REF = re.compile(r"(?<![\w./:#@=-])([a-z0-9][a-z0-9-]{0,60})(?: row |:|#)([1-9]\d*)(?![\w-]|\.\d)")
_TEXT_DATE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
_WORD = re.compile(r"[a-z0-9]{2,}")
# Weighted overlap. In a repository with 614 open rows the reworded repeats scored 0.26 to 0.71, and below 0.25
# nearly every pair was two different tasks. The hint never stops a row, so it leans towards naming one.
ALIKE_MIN = 0.25
DEFAULT_FOLLOWUP_DAYS = 14


def _followups_lock() -> contextlib.AbstractContextManager:
    """Held from the check that a follow-up is open until it is closed, so two sessions cannot both take it.
    Without any run there is nothing to take, and nothing is created."""
    runs = state_root()
    try:
        legacy = legacy_root().is_dir()
    except LoopError:  # no repository here
        legacy = False
    if not runs.is_dir() and not legacy:
        return contextlib.nullcontext()
    ensure_ignored(runs.parent)
    return _locked_file(runs.parent / "followups")


def _named_open_followups(specs: list[str]) -> list[tuple[str, int]]:
    """The open follow-ups `log --from` names. Every spec is checked before the caller writes anything."""
    named = []
    seen = set()
    for spec in specs:
        match = _FROM_SPEC.fullmatch(spec)
        if match is None:
            raise LoopError(f"--from {spec} must name an open follow-up as SLUG:ROW")
        slug, row = match.group(1), int(match.group(2))
        if (slug, row) in seen:
            continue
        seen.add((slug, row))
        rows = read_log_rows(slug_dir(slug, must_exist=False))
        if not any(number == row for number, _ in _open_followups(rows)):
            raise LoopError(f"{slug} row {row} is not an open follow-up")
        named.append((slug, row))
    return named


def _close_followup(slug: str, row: int, how: str) -> bool:
    """Close one open follow-up and say so. A row that is not open is left as it is, and nothing is deleted."""
    rows = read_log_rows(slug_dir(slug, must_exist=False))
    if not any(number == row for number, _ in _open_followups(rows)):
        return False
    _append_owner_row(slug, "answer", f"row {row}: {how}", "-", "-", "closed")
    print(f"closed    {slug} row {row}: {how}")
    return True


def _followups_named_in(text: str) -> list[tuple[str, int]]:
    """The follow-ups of this repository a text names, each once, with the repository in front (as the inbox prints
    them) or without."""
    text = re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://\S+", " ", text)
    text = re.sub(rf"(?<![\w./:#@=-]){re.escape(main_worktree().name)}/", "", text)
    return list(dict.fromkeys((m.group(1), int(m.group(2))) for m in _INTAKE_REF.finditer(text)))


def _close_intake_followups(slug: str, rows: list[tuple[int, list[str]]]) -> None:
    """When a run has finished, close the open follow-ups its intake rows name: in the task, the why or the evidence
    (in the field logs half of them stand in the last two). Any other phase names nothing. An executor closes none."""
    if os.environ.get("KERYX_EXECUTOR") == "1":
        return
    named = _followups_named_in("\n".join("\n".join(cells[2:5]) for _, cells in rows if cells[1] == "intake"))
    if named:
        with _followups_lock():
            for source, row in named:
                _close_followup(source, row, f"done in {slug}")


def _word_set(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def _alike_followups(text: str, skip: tuple[str, int]) -> list[tuple[str, int, str]]:
    """Up to three open follow-ups in this repository whose rare words overlap `text`.

    `skip` is the row just logged: it would match itself. Rarity is how few open follow-ups use a word,
    so a word they all share barely counts. The row is still logged either way.
    """
    runs = state_root()
    if not runs.is_dir():
        return []
    found = []
    try:
        folders = list(runs.iterdir())
    except OSError:
        return []
    for folder in folders:
        if not folder.is_dir():
            continue
        try:
            rows = read_log_rows(folder)
        except (OSError, ValueError):
            continue
        for number, cells in _open_followups(rows):
            if (folder.name, number) == skip:
                continue
            found.append((folder.name, number, cells[2], _word_set(cells[2])))
    if not found:
        return []
    df: dict[str, int] = {}
    for _, _, _, words in found:
        for word in words:
            df[word] = df.get(word, 0) + 1
    query = _word_set(text)

    def weight(word: str) -> float:
        seen = df.get(word, 0)
        return 1.0 / seen if seen else 1.0

    scored = []
    for slug, row, body, words in found:
        whole = query | words
        total = sum(weight(word) for word in whole)
        if total == 0:
            continue
        score = sum(weight(word) for word in query & words) / total
        if score >= ALIKE_MIN:
            scored.append((-score, slug, row, body))
    scored.sort()
    return [(slug, row, body) for _, slug, row, body in scored[:3]]


def _dates_in(text: str) -> list[dt.date]:
    found = []
    for match in _TEXT_DATE.finditer(text):
        try:
            found.append(dt.datetime.strptime(match.group(1), "%Y-%m-%d").date())
        except ValueError:
            continue
    return found


def _followup_hold(cells: list[str], today: dt.date, days: int, now: dt.datetime, starts: bool) -> str | None:
    """Why a follow-up leaves the inbox, or None when it stays. Nothing is deleted either way.

    A risk, a price or a row the owner has to answer never ages out. A safe one that may start by itself does:
    a date still ahead waits, and a date that has arrived since the row was written starts its age over. A deferred
    minor waits with them.
    """
    if cells[2].casefold().startswith("minor (deferred") and cells[5] != "price":
        return "deferred"
    if cells[5] != "safe" or not starts:
        return None
    dates = _dates_in(cells[2])
    if any(day > today for day in dates):
        return "later"
    moment = _parse_stamp(cells[0])
    if moment is None:
        return None
    arrived = [day for day in dates if moment.date() < day <= today]
    if arrived:
        day = max(arrived)
        moment = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    if now - moment > dt.timedelta(days=days):
        return "older"
    return None


def _followup_days_for(runs: Path) -> int:
    """How many days a safe follow-up stays in the inbox. A missing or unusable setting keeps the default."""
    path = runs.parent / "config.json"
    if not path.exists():
        return DEFAULT_FOLLOWUP_DAYS
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return DEFAULT_FOLLOWUP_DAYS
    if not isinstance(data, dict):
        return DEFAULT_FOLLOWUP_DAYS
    value = data.get("followupDays", DEFAULT_FOLLOWUP_DAYS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return DEFAULT_FOLLOWUP_DAYS
    return value


def _inbox_tail(repository: str, days: int, counts: dict) -> str:
    """One line for what this repository's inbox left out. Aged rows come back with `inbox --old`."""
    parts = []
    if counts["older"]:
        unit = "day" if days == 1 else "days"
        parts.append(f"{counts['older']} older than {days} {unit}")
    if counts["later"]:
        parts.append(f"{counts['later']} dated later")
    if counts["deferred"]:
        word = "minor" if counts["deferred"] == 1 else "minors"
        parts.append(f"{counts['deferred']} deferred {word}")
    if counts["more"]:
        parts.append(f"{counts['more']} more")
    line = f"{repository}  " + ", ".join(parts)
    if counts["older"] or counts["later"] or counts["deferred"]:
        line += " — inbox --old"
    return line


def _short_age(timestamp: str) -> str:
    try:
        moment = dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return ""
    seconds = max(0, int((dt.datetime.now(dt.timezone.utc) - moment).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _inbox_repositories(environ: dict, include_roots: bool) -> list[tuple[str, Path]]:
    repositories = [(main_worktree().name, state_root())]
    if not include_roots:
        return repositories
    config = load_config(environ)
    roots = [Path(root) for root in config.get("roots", [])] or [main_worktree().parent]
    seen = {state_root().resolve()}
    for root in roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            runs = child / ".keryx" / "runs"
            resolved = runs.resolve()
            if (child.is_dir() and runs.is_dir()
                    and git("rev-parse", "--show-toplevel", cwd=child, check=False)
                    and resolved not in seen):
                seen.add(resolved)
                repositories.append((child.name, runs))
    return repositories


def _print_inbox(environ: dict, include_roots: bool, limit: int = 20, show_old: bool = False) -> None:
    """Every question and every ask row, plus the newest start rows. The rest is counted, never deleted."""
    if limit < 0:
        raise LoopError("--limit must be 0 (all) or more")
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date()
    questions = []
    visible = []
    tails = []
    grants = {}
    for repository, runs in _inbox_repositories(environ, include_roots):
        if not runs.is_dir():
            continue
        try:
            folders = list(runs.iterdir())
        except OSError:
            continue
        days = _followup_days_for(runs)
        grant = _grant_lookup(environ, "followups", repository)
        grants[repository] = grant
        counts = {"older": 0, "later": 0, "deferred": 0, "more": 0}
        starts = []
        for folder in folders:
            if not folder.is_dir():
                continue
            try:
                rows = read_log_rows(folder)
            except (OSError, ValueError):
                continue
            questions.extend((repository, folder.name, number, cells)
                             for number, cells in _open_questions(rows))
            for number, cells in _open_followups(rows):
                item = (repository, folder.name, number, cells)
                may_start = _followup_starts(grant, cells[5])
                reason = _followup_hold(cells, today, days, now, may_start)
                if reason is not None and not show_old:
                    counts[reason] += 1
                    continue
                # An aged row brought back with --old stays outside the newest-start cap.
                if reason is None and may_start:
                    starts.append(item)
                else:
                    visible.append(item)
        starts.sort(key=lambda item: (item[3][0], item[2]), reverse=True)  # newest first, so the cap keeps those
        shown = starts if limit == 0 else starts[:limit]
        counts["more"] = len(starts) - len(shown)
        visible.extend(shown)
        if any(counts.values()):
            tails.append(_inbox_tail(repository, days, counts))
    questions.sort(key=lambda item: (item[3][0], item[0], item[1], item[2]))  # oldest first, whatever the listing's order
    visible.sort(key=lambda item: (item[3][0], item[0], item[1], item[2]))
    for repository, slug, number, cells in questions:
        print(f"{repository}/{slug} row {number}  {_short_age(cells[0])}  {cells[2][len('owner: '):]}")
        if cells[4] not in {"", "-", "'-"}:
            for option in cells[4].split(" | "):
                print(f"    {option}")
        if cells[3] not in {"", "-", "'-"}:
            print(f"    blocks: {cells[3]}")
    for repository, slug, number, cells in visible:
        verdict = "start" if _followup_starts(grants[repository], cells[5]) else "ask"
        print(f"{verdict}  {repository}/{slug} row {number}  {cells[2]}")
    for line in tails:
        print(line)
    if not questions and not visible and not tails:
        print("inbox empty")


def _run_questions(d: Path) -> list[tuple[int, list[str]]]:
    """The open questions of one run and of the slices it names — never another run's: a session shows what it
    asked, and `inbox` is the one list across runs (seen 2026-11-12: four parallel sessions each showed one run's
    ten questions, and the owner answered once and then told three more sessions "already answered")."""
    found = []
    for folder in run_folders(d):
        try:
            rows = read_log_rows(folder)
        except (OSError, ValueError):
            continue
        found.extend((cells[0], folder.name, number, cells) for number, cells in _open_questions(rows))
    # Oldest first, then by run and row: a folder listing's order differs between file systems, and a
    # question must keep its number from one message to the next.
    return [(number, cells) for _, _, number, cells in sorted(found, key=lambda item: item[:3])]


def _one_line(text: str) -> str:
    """Text as one line of a list item: line breaks and runs of blanks become one blank."""
    return " ".join(str(text).split())


# The terminal draws the status block as a table while no cell needs more than about four lines; one longer cell
# turns every row into stacked "Header: value" records (seen 2026-11-12: a 97-character cell is a grid at 50
# columns, a 164-character one is stacked at 60). So a cell shows at most this many characters.
ROW_WIDTH = 96


def _shown_width(text: str) -> int:
    """How many characters a terminal shows of a cell: without the bold and code markers and the pipe escapes."""
    return len(text.replace("**", "").replace("`", "").replace("\\|", "|"))


def _cell(text: str) -> str:
    """Text as one table cell: one line, and no pipe that would end the cell."""
    return _one_line(text).replace("|", "\\|")


def executors_cell(entries: list[dict], at: dt.datetime) -> str:
    """The Executors row in ladder order, with reset times shown in the local time zone."""
    today = _as_utc(at).astimezone().date()
    parts = []
    for entry in entries:
        part = _cell(entry["name"])
        if entry["left"] is not None:
            part += f" {entry['left']}%"
            until = _parse_stamp(entry["until"])
            if until is not None:
                local = until.astimezone()
                part += " → " + local.strftime("%H:%M" if local.date() == today else "%m-%d")
        parts.append(part)
    while True:
        omitted = len(entries) - len(parts)
        cell = " · ".join(parts + ([f"+{omitted} more"] if omitted else []))
        if _shown_width(cell) <= ROW_WIDTH:
            return cell
        parts.pop()


def _waiting(folders: list[Path]) -> tuple[str, list[str]]:
    """The Waiting cell, and the open questions of the runs named (each with its slices) as a numbered list for
    under the table: each with what it blocks and its options, the recommended one in bold, and with its run's
    name when the block covers several runs. Long text belongs under the table, not in it."""
    found = []
    for d in folders:
        found.extend((cells[0], d.name, number, cells) for number, cells in _run_questions(d))
    found.sort(key=lambda item: item[:3])
    if not found:
        return "Nothing", []
    count = len(found)
    lines = []
    for number, (_, run, _, cells) in enumerate(found, 1):
        question = _one_line(cells[2][len("owner:"):])
        notes = [run] if len(folders) > 1 else []
        if cells[3] not in {"", "-", "'-"}:
            notes.append(f"blocks: {_one_line(cells[3])}")
        lines.append(f"{number}. **{question}**" + (f" ({'; '.join(notes)})" if notes else ""))
        options = [] if cells[4] in {"", "-", "'-"} else cells[4].split(" | ")
        for option in options:
            option = _one_line(option)
            if option.endswith(" (recommended)"):
                option = f"**{option[:-len(' (recommended)')]}** (recommended)"
            lines.append(f"   - {option}")
    return f"{count} decision{'s' if count != 1 else ''}, listed below", lines


def _plan_cell(names: list[str], current: int | None) -> str:
    """The plan with the current step in bold brackets. Too long for a row, it folds what is done into a count,
    and if that is still too long it keeps the steps next to the current one."""
    def joined(parts: list[tuple[int | None, str]]) -> str:
        return " → ".join(f"**[{name}]**" if number == current and current is not None else name
                          for number, name in parts)

    numbered = list(enumerate(names, 1))
    plan = joined(numbered)
    if _shown_width(plan) <= ROW_WIDTH:
        return plan
    if current is None:
        return f"all {len(names)} done"
    if current > 2:
        plan = joined([(None, f"{current - 1} done")] + numbered[current - 1:])
        if _shown_width(plan) <= ROW_WIDTH:
            return plan
    last = min(current + 1, len(names))
    window = joined(numbered[current - 1:last])
    before = f"{current - 1} done → " if current > 1 else ""
    after = f" → {len(names) - last} more" if last < len(names) else ""
    return before + window + after


def _saved_limits(path: Path) -> dict[str, dict]:
    current: dict[str, dict] = {}
    for name, entry in _read_limits(path).items():
        if not isinstance(name, str) or looks_secret(name):
            continue
        kept = _kept_limit(entry)
        if kept is not None:
            current[name] = kept
    return current


def _store_limit(path: Path, runner: str, kind: str, until: str, at: dt.datetime) -> str | None:
    """Save `runner`'s record. A reset that is already past does not replace one that is still live."""
    current = _saved_limits(path)
    existing = current.get(runner)
    moment = _as_utc(at)
    old_until = _parse_stamp(existing.get("until")) if existing else None
    if (old_until is not None and old_until > moment and existing.get("kind") == "plan ended"
            and kind != "plan ended"):
        return None  # a limit resets, an ended plan does not
    new_until = _parse_stamp(until)
    if old_until is not None and old_until > moment and (new_until is None or new_until <= moment):
        return None
    current[runner] = {"kind": kind, "until": until, "recorded": _stamp(at)}
    _write_limits(path, current)
    return until


def record_limit(environ: dict, runner: str, limit: dict, at: dt.datetime) -> str | None:
    """Remember `runner`'s usage limit until it resets.

    Returns the "until" time, or None when the reset cannot be read or a still-live record is left
    as it is (and then nothing is written). The first record is saved whatever its time. A reset
    that is still ahead replaces the runner's old one. Two sessions can record at once: the write
    is a temp file in the same folder plus os.replace, and where fcntl exists a lock so one record
    does not erase the other. The file holds runner names, kinds and times only."""
    until = _until_from_limit(limit, at)
    if until is None or not isinstance(runner, str) or not runner:
        return None
    kind = limit.get("kind") if isinstance(limit, dict) else None
    kind = kind if isinstance(kind, str) else ""
    if looks_secret(runner) or looks_secret(kind) or looks_secret(until):
        return None
    path = _limits_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    # fcntl is Unix-only. Without it the replace is still atomic; two writers can only lose an update.
    try:
        import fcntl
    except ImportError:
        return _store_limit(path, runner, kind, until, at)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _store_limit(path, runner, kind, until, at)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _valid_ends(value: object) -> dict[str, str]:
    """Plan-end stamps worth reading. Anything else is no end, so one bad entry cannot drop a runner."""
    if not isinstance(value, dict):
        return {}
    kept: dict[str, str] = {}
    for name, stamp in value.items():
        parsed = _parse_stamp(stamp)
        if (isinstance(name, str) and name and parsed is not None and _stamp(parsed) == stamp
                and not looks_secret(name) and not looks_secret(stamp)):
            kept[name] = stamp
    return kept


def _read_plan_ends(environ: dict) -> dict[str, str]:
    """`ends` from config.json. A missing file or a malformed entry is no end. Never raises."""
    try:
        data = json.loads(config_path(environ).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return _valid_ends(data.get("ends"))


def _passed_plan_ends(environ: dict, at: dt.datetime) -> dict[str, str]:
    """Runners whose plan end is at or before `at`. From that moment they are left out. Never raises."""
    try:
        moment = _as_utc(at)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return {}
    found = {}
    for name, stamp in _read_plan_ends(environ).items():
        parsed = _parse_stamp(stamp)
        if parsed is not None and parsed <= moment:
            found[name] = stamp
    return found


# Far enough ahead that a plan retired on its last day stays out for good.
PLAN_ENDED_UNTIL = "2099-12-31T00:00:00Z"


def _recorded_plan_ends(environ: dict, at: dt.datetime) -> dict[str, str]:
    """Runners a last-day failure already retired, mapped to when that was recorded, while the record is in force.
    Never raises."""
    try:
        moment = _as_utc(at)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return {}
    found = {}
    for name, entry in _read_limits(_limits_path(environ)).items():
        if not isinstance(name, str) or not isinstance(entry, dict) or entry.get("kind") != "plan ended":
            continue
        until = entry.get("until")
        parsed = _parse_stamp(until)
        if parsed is not None and parsed > moment and isinstance(until, str):
            seen = entry.get("recorded")
            found[name] = seen if _parse_stamp(seen) else until
    return found


def _plan_ended_map(environ: dict, at: dt.datetime) -> dict[str, str]:
    """The time to say in `plan ended`: the saved end once it has arrived, else an early retirement."""
    found = _recorded_plan_ends(environ, at)
    found.update(_passed_plan_ends(environ, at))
    return found


def _left_out_line(name: str, until: str, environ: dict, at: dt.datetime) -> str:
    ended = _plan_ended_map(environ, at).get(name)
    if ended:
        return f"{name}: plan ended {ended}"
    return f"{name}: usage limit until {until}; left out until then"


def _on_plans_last_day(environ: dict, runner: str, at: dt.datetime) -> bool:
    """True during the 24 hours up to and including the plan end. Earlier, and after it, false."""
    if not isinstance(runner, str) or not runner:
        return False
    end = _parse_stamp(_read_plan_ends(environ).get(runner))
    if end is None:
        return False
    try:
        moment = _as_utc(at)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False
    return end - dt.timedelta(hours=24) <= moment <= end


def _retire_ended_plan(environ: dict, runner: str, at: dt.datetime) -> None:
    """A round that ended ERROR at `at`, on the plan's last day, retires the runner now, whatever its text said.
    `at` is when the round failed, not when somebody read it. Never raises: the round has already ended."""
    if not _on_plans_last_day(environ, runner, at):
        return
    try:
        record_limit(environ, runner, {"kind": "plan ended", "resetsAt": PLAN_ENDED_UNTIL}, at)
    except OSError:
        pass


def limited_runners(environ: dict, at: dt.datetime) -> dict[str, str]:
    """Runners left out at `at`: a usage limit that resets after `at`, or a plan end that has
    arrived. A missing, unreadable or malformed file, or a malformed entry, is no limit — this
    never raises. This is the one place a runner is left out."""
    try:
        moment = _as_utc(at)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return {}
    found: dict[str, str] = {}
    for name, entry in _read_limits(_limits_path(environ)).items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            continue
        until = entry.get("until")
        parsed = _parse_stamp(until)
        if parsed is not None and parsed > moment:
            found[name] = until
    for name, stamp in _passed_plan_ends(environ, moment).items():
        found[name] = stamp
    return found


def available_ladder(ladder: list[str], environ: dict, at: dt.datetime) -> list[str]:
    """`ladder` in order, without the runners that are at a usage limit right now."""
    limited = limited_runners(environ, at)
    return [name for name in ladder if name not in limited]


def _executor_after(ladder: list[str], current: str, environ: dict, at: dt.datetime) -> str:
    """The first runner after `current` that is not at its limit. A runner outside the ladder
    starts at the first available one; "inline" when none remain."""
    limited = limited_runners(environ, at)
    start = ladder.index(current) + 1 if current in ladder else 0
    for name in ladder[start:]:
        if name not in limited:
            return name
    return "inline"


def _meter_shows_room(meter: object) -> bool:
    """A login's reading with nothing reached, at least one window, every window readable and none used up."""
    if not isinstance(meter, dict):
        return False
    reached = meter.get("reached")
    if isinstance(reached, str) and reached:
        return False
    listed = meter.get("windows")
    return (isinstance(listed, list) and bool(listed)
            and len(_meter_windows(meter)) == len(listed) and limit_from_meter(meter) is None)


def drop_lifted_limit(config: dict, runner: str, environ: dict, at: dt.datetime) -> bool:
    """True when `runner`'s usage-limit record lifted early and is now dropped: the owner reset the login by hand, or a
    reset credit was spent, so a fresh reading of its meter shows room before the recorded time. A runner without a
    record, one that is not a ChatGPT login, or a failed read keeps what is on record (False). A plan that has ended
    stays out: a meter that shows room does not clear it. The reading is always a fresh one: the cached reading can
    be ten minutes old and taken before the reset."""
    if runner not in limited_runners(environ, at):
        return False
    if runner in _plan_ended_map(environ, at):
        return False
    provider = config.get("providers", {}).get(runner)
    if not provider or not is_login_provider(provider):
        return False
    meter = read_codex_meter(codex_login_home(provider, environ), environ)
    if meter is None:
        return False
    _cache_meter(runner, provider, meter, environ)
    if not _meter_shows_room(meter):
        return False
    clear_limit(environ, runner)
    return True


def _refuse_limited_runner(config: dict, runner: str, environ: dict, ignore_limit: bool = False) -> None:
    """Refuse a runner whose plan has ended, and, unless `ignore_limit`, one at a usage limit.
    A plan end is not a limit that lifted early, so --ignore-limit does not pass it."""
    at = dt.datetime.now(dt.timezone.utc)
    ended = _plan_ended_map(environ, at).get(runner)
    if ended:
        next_rung = _executor_after(ordered_ladder(config, at), runner, environ, at)
        raise LoopError(f"{runner}: plan ended {ended}; next rung: {next_rung}")
    if ignore_limit:
        return
    until = limited_runners(environ, at).get(runner)
    if until is None or drop_lifted_limit(config, runner, environ, at):
        return
    next_rung = _executor_after(ordered_ladder(config, at), runner, environ, at)
    raise LoopError(f"{runner} is at its usage limit until {until}; next rung: {next_rung}")


def _running_round_count(config: dict, runner: str) -> int:
    roots = [state_root()] if state_root().is_dir() else []
    for root in config.get("roots", []):
        folder = Path(root)
        if not folder.is_dir():
            continue
        try:
            children = list(folder.iterdir())
        except OSError:
            continue
        roots.extend(child / ".keryx" / "runs" for child in children
                     if (child / ".keryx" / "runs").is_dir())
    counted = 0
    seen = set()
    for runs in roots:
        resolved = runs.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            folders = list(runs.iterdir())
        except OSError:
            continue
        for d in folders:
            if not d.is_dir():
                continue
            try:
                agent = json.loads((d / "agent.json").read_text())
            except (OSError, ValueError):
                agent = {}
            for r in rounds(d):
                try:
                    run = json.loads((r / "run.json").read_text())
                except (OSError, ValueError):
                    continue
                pid = run.get("pid")
                round_runner = run.get("runner") or (agent.get("runner") if isinstance(agent, dict) else None)
                if (run.get("status") == "RUNNING" and round_runner == runner
                        and isinstance(pid, int) and pid_alive(pid)):
                    counted += 1
    return counted


def _refuse_parallel_cap(config: dict, runner: str, environ: dict) -> None:
    cap = config.get("maxParallel", {}).get(runner)
    if cap is None:
        return
    count = _running_round_count(config, runner)
    if count < cap:
        return
    at = dt.datetime.now(dt.timezone.utc)
    next_rung = _executor_after(ordered_ladder(config, at), runner, environ, at)
    plural = "s" if count != 1 else ""
    raise LoopError(f"maxParallel: {runner} already has {count} round{plural} running; next rung: {next_rung}")


def _refuse_busy_runner(config: dict, runner: str, environ: dict, ignore_limit: bool) -> None:
    _refuse_limited_runner(config, runner, environ, ignore_limit)
    if ignore_limit:
        return
    _refuse_parallel_cap(config, runner, environ)


def can_switch(status) -> bool:
    """Only a failed run may hand its slug to the next executor; a live or finished one keeps it."""
    return status in ("ERROR", "STALLED", "EXPIRED", "CANCELLED")


def gate_hits(paths: list[str], globs: list[str]) -> list[str]:
    """The paths that touch a gate file, in input order without duplicates. Matching ignores case;
    a leading **/ glob with no other slash matches the file name only (a folder named like a gate
    never counts); any other glob matches the whole path, where a leading **/ also matches at the
    repository root."""
    name_pats, path_pats = [], []
    for g in globs:
        if g.startswith("**/") and "/" not in g[3:]:
            name_pats.append(g[3:])
        else:
            path_pats.append(g)
            if g.startswith("**/"):
                path_pats.append(g[3:])
    hits, seen = [], set()
    for p in paths:
        name = p.rsplit("/", 1)[-1]
        if p not in seen and (any(fnmatch.fnmatch(name.lower(), pat.lower()) for pat in name_pats)
                              or any(fnmatch.fnmatch(p.lower(), pat.lower()) for pat in path_pats)):
            seen.add(p)
            hits.append(p)
    return hits


def tool_calls(event: dict) -> list[tuple[str, str, str]]:
    """("start" | "end", call id, command) for each tool call an event opens or closes: Cursor sends tool_call
    events; Claude Code puts tool_use parts in assistant messages and tool_result parts in user messages;
    Codex opens a command_execution item on item.started and closes it on item.completed."""
    kind = event.get("type")
    if kind in ("item.started", "item.completed"):
        item = event.get("item") or {}
        if item.get("type") != "command_execution":
            return []
        if kind == "item.started":
            return [("start", item.get("id"), str(item.get("command") or "command_execution"))]
        return [("end", item.get("id"), "")]
    if kind == "tool_call":
        if event.get("subtype") != "started":
            return [("end", event.get("call_id"), "")]
        call_ = event.get("tool_call") or {}
        shell = (call_.get("shellToolCall") or {}).get("args") or {}
        return [("start", event.get("call_id"), str(shell.get("command") or next(iter(call_), "tool")))]
    content = (event.get("message") or {}).get("content") if kind in ("assistant", "user") else None
    out = []
    for part in content if isinstance(content, list) else []:
        if isinstance(part, dict) and part.get("type") == "tool_use":
            inp = part.get("input") or {}
            out.append(("start", part.get("id"), str(inp.get("command") or inp.get("file_path") or part.get("name"))))
        elif isinstance(part, dict) and part.get("type") == "tool_result":
            out.append(("end", part.get("tool_use_id"), ""))
    return out


def cli_summary(event: dict) -> str | None:
    """One progress line for a CLI stream-json event (https://cursor.com/docs/cli/reference/output-format),
    for a `codex exec --json` event, or for a Vibe streaming event: init with the thread id, a tool
    line per command_execution or effect event and a result line for the turn."""
    kind = event.get("type")
    if kind == "thread.started":
        return f"init  thread={event.get('thread_id')}"
    if kind == "item.started":
        item = event.get("item") or {}
        if item.get("type") == "command_execution":
            return f"tool  shell {str(item.get('command') or '')[:140]}".rstrip()
        return None
    if kind == "turn.completed":
        return "result completed"
    if kind == "turn.failed":
        message = str((event.get("error") or {}).get("message") or "")
        return f"result failed {message[:140]}".rstrip()
    if kind == "system" and event.get("subtype") == "init":
        return f"init  model={event.get('model')} session={event.get('session_id')}"
    if kind == "tool_call" and event.get("subtype") == "started":
        call_ = event.get("tool_call") or {}
        # The call sits under a key such as "shellToolCall" next to bookkeeping keys
        # (e.g. "hookAdditionalContexts"); the one carrying "args" is the call.
        name = next((k for k, v in call_.items() if isinstance(v, dict) and "args" in v), None)
        args = call_[name]["args"] if name else None
        if name is None and isinstance(call_.get("function"), dict):
            name, args = call_["function"].get("name", "?"), call_["function"].get("arguments")
        name = name or "?"
        detail = ""
        if isinstance(args, dict):
            detail = args.get("command") or args.get("path") or args.get("pattern") or ""
        return f"tool  {name} {str(detail)[:140]}".rstrip()
    if kind == "assistant":  # Claude Code: tool calls sit in the assistant message's content
        for part in (event.get("message") or {}).get("content", []) or []:
            if isinstance(part, dict) and part.get("type") == "tool_use":
                inp = part.get("input") or {}
                detail = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("path") or ""
                return f"tool  {part.get('name')} {str(detail)[:140]}".rstrip()
    if kind == "effect":  # the Mistral Vibe CLI: one JSON object per finished tool call
        detail = event.get("detail") or {}
        inp = detail.get("input") or {}
        what = inp.get("command") or inp.get("filePath") or ""
        return f"tool  {detail.get('toolName') or 'tool'} {str(what)[:140]}".rstrip()
    if kind == "result":
        return f"result {event.get('subtype')} error={event.get('is_error')} in {event.get('duration_ms')} ms"
    return None


def cli_outcome(events: list[dict], exit_code: int | None) -> dict:
    """Status, session and final text of a finished CLI run, from its stream-json events."""
    session = next((e.get("session_id") for e in events if e.get("session_id")), None)
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if result is not None and not result.get("is_error") and exit_code == 0:
        status = "FINISHED"
    elif exit_code is None:
        status = "RUNNING"
    elif exit_code < 0 or exit_code in (130, 137, 143):
        status = "CANCELLED"
    else:
        status = "ERROR"
    text = (result or {}).get("result") or ""
    if not text:
        text = "".join(
            part.get("text", "")
            for e in events if e.get("type") == "assistant"
            for part in (e.get("message") or {}).get("content", []) if isinstance(part, dict)
        )
    elif not re.search(r"(?m)^Status:", text):
        # A run woken again after its report (a background task ending) ends on a short aside, which may name the
        # status mid-sentence: only a line that starts with it is the report.
        reports = [e.get("result") or "" for e in events if e.get("type") == "result"]
        report = next((r for r in reversed(reports) if re.search(r"(?m)^Status:", r)), None)
        if report:
            text = report + "\n\n---\nLast message:\n" + text
    return {"status": status, "session_id": session, "result": text,
            "durationMs": (result or {}).get("duration_ms"), "exit": exit_code}


def _codex_error_message(event: dict) -> str:
    """A Codex error event's message: top-level `message`, or `error.message`."""
    return str(event.get("message") or (event.get("error") or {}).get("message") or "")


def _codex_agent_text(events: list[dict]) -> str:
    """The last agent_message text in a Codex event stream."""
    return next((str((e.get("item") or {}).get("text"))
                 for e in reversed(events)
                 if e.get("type") in ("item.started", "item.completed")
                 and (e.get("item") or {}).get("type") == "agent_message"
                 and (e.get("item") or {}).get("text")), "")


def _codex_failure_text(events: list[dict], failed: dict | None) -> str:
    """A failed turn's own error. Codex's `Reconnecting...` lines are retries, not the failure."""
    if failed is not None:
        message = _codex_error_message(failed)
        if message:
            return message
    for event in reversed(events):
        if event.get("type") != "error":
            continue
        message = _codex_error_message(event)
        if message and not message.startswith("Reconnecting..."):
            return message
    return ""


def codex_outcome(events: list[dict], exit_code: int | None) -> dict:
    """Status, thread and final text of a finished `codex exec` run, from its --json events, in the
    cli_outcome shape. The result is the last agent_message. Only an ERROR turn replaces that with its
    own failure (a `turn.failed` message, else a top-level error that is not a `Reconnecting...` retry),
    so a cancelled or stopped round keeps the executor's report and a real limit still reaches result.md."""
    session = next((e.get("thread_id") for e in events if e.get("thread_id")), None)
    failed = next((e for e in reversed(events) if e.get("type") == "turn.failed"), None)
    completed = any(e.get("type") == "turn.completed" for e in events)
    if completed and failed is None and exit_code == 0:
        status = "FINISHED"
    elif exit_code is None:
        status = "RUNNING"
    elif exit_code < 0 or exit_code in (130, 137, 143):
        status = "CANCELLED"
    else:
        status = "ERROR"
    text = _codex_agent_text(events)
    if status == "ERROR":
        failure = _codex_failure_text(events, failed)
        if failure:
            text = failure
    return {"status": status, "session_id": session, "result": text, "durationMs": None, "exit": exit_code}


# ---------------------------------------------------------------- cli runner


def worktree_path(slug: str, runner: str = "cli") -> Path:
    """A local runner's worktree: .worktrees/<prefix>-<slug>. A provider is its own prefix (mistral-vibe-<slug>)."""
    return main_worktree() / ".worktrees" / f"{WORKTREE_PREFIX.get(runner, runner)}-{slug}"


def ensure_excluded(pattern: str) -> None:
    exclude = common_dir() / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    if pattern not in lines:
        with exclude.open("a") as fh:
            fh.write(("\n" if lines and lines[-1] else "") + pattern + "\n")


ATTRIBUTION_TRAILER = re.compile(
    r"(?im)^(co-authored-by:[^\n]*(cursor|claude|anthropic|glm|z\.ai|zhipu|codex|openai|mistral)[^\n]*"
    r"|made with cursor[^\n]*|\W*generated with \[?claude code[^\n]*)\n?")


def write_cli_config(d: Path) -> Path:
    """A per-loop copy of the global CLI config with commit and PR attribution off.

    Attribution is a global-only CLI setting (https://cursor.com/docs/cli/reference/configuration);
    CURSOR_CONFIG_DIR points one run at another config dir, and the login is unaffected (checked
    2026-10-23: no `Co-authored-by: Cursor` trailer with the override, the trailer without it)."""
    src = Path(os.path.expanduser("~/.cursor/cli-config.json"))
    data = json.loads(src.read_text()) if src.exists() else {}
    data["attribution"] = {"attributeCommitsToAgent": False, "attributePRsToAgent": False}
    perms = data.setdefault("permissions", {})
    perms.setdefault("allow", [])
    perms["deny"] = sorted(set(perms.get("deny", [])) | set(CLI_DENY))
    cfg_dir = d / "cursor-config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "cli-config.json").write_text(json.dumps(data, indent=2) + "\n")
    return cfg_dir


def strip_attribution(message: str) -> str:
    """A commit message without an assistant's attribution lines, keeping one trailing newline."""
    return re.sub(r"\n{3,}", "\n\n", ATTRIBUTION_TRAILER.sub("", message)).rstrip() + "\n"


def write_cli_permissions(workspace: Path) -> None:
    """The workspace's own CLI config: the always-denied commands, and the runs' QA evidence and reproductions
    and the repository's memory under the main checkout — they can show real people, and the CLI's deny takes
    absolute paths."""
    cfg = workspace / ".cursor" / "cli.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(cfg.read_text()) if cfg.exists() else {}
    perms = data.setdefault("permissions", {})
    perms.setdefault("allow", [])
    runs = state_root()
    perms["deny"] = sorted(set(perms.get("deny", [])) | set(CLI_DENY) | {
        f"Read({runs}/*/qa/**)", f"Read({runs}/*/repro/**)", f"Read({runs.parent}/memory.md)"})
    cfg.write_text(json.dumps(data, indent=2) + "\n")
    ensure_excluded("/.cursor/cli.json")


def disable_mcp(workspace: str) -> list[str]:
    """Turns off, for the executor's workspace only, every MCP server the owner configured: an executor gets
    the repository and its tools, never the owner's databases or accounts (seen: each run started a Postgres
    MCP server). The CLI keeps this per workspace in ~/.cursor/projects/<workspace path>/mcp-disabled.json
    (found by test, 2026-10-25: the docs name no file), so the owner's own editor and sessions are untouched."""
    names: set[str] = set()
    for config in (Path(os.path.expanduser("~/.cursor/mcp.json")), Path(workspace) / ".cursor" / "mcp.json"):
        if config.is_file():
            try:
                names |= set((json.loads(config.read_text()).get("mcpServers") or {}).keys())
            except (ValueError, AttributeError):
                continue
    project = Path(os.path.expanduser("~/.cursor/projects")) / re.sub(
        r"[^A-Za-z0-9]+", "-", os.path.realpath(workspace)).strip("-")
    target = project / "mcp-disabled.json"
    if target.is_file():
        try:
            names |= set(json.loads(target.read_text()))
        except ValueError:
            pass
    project.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(sorted(names), indent=2) + "\n")
    return sorted(names)


def _codex_provider(agent: dict, environ: dict) -> dict:
    """The declared provider a provider round runs on (codex or vibe), re-read at every launch (a
    follow-up picks up a rotated key file or endpoint); the runner names it and runnerKind says which."""
    providers = load_config(environ).get("providers") or {}
    provider = providers.get(agent.get("runner"))
    if not provider:
        raise LoopError(f"provider {agent.get('runner')!r} is not declared in {config_path(environ)} anymore; "
                        "add it back, or switch the slug to another executor")
    return provider


def round_minutes(run: dict) -> float:
    """Use the runner's duration when available, otherwise the round's elapsed time."""
    duration = run.get("durationMs")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        return duration / 60000
    started = _parse_stamp(run.get("startedAt"))
    ended = _parse_stamp(run.get("endedAt"))
    return (ended - started).total_seconds() / 60 if started is not None and ended is not None else 0.0


def round_cost(before: dict | None, after: dict | None, events: list[dict], minutes: float) -> dict:
    """What a round cost: the used-percent difference per meter window (only a window in both meters with the
    same reset and no drop), the summed token counts of Codex and Claude Code result events, and the minutes."""
    windows: dict[str, float] = {}
    if isinstance(before, dict) and isinstance(after, dict):
        earlier = {w.get("minutes"): w for w in _meter_windows(before)}
        for window in _meter_windows(after):
            old = earlier.get(window.get("minutes"))
            if old is None or old.get("resetsAt") != window.get("resetsAt"):
                continue
            diff = window["usedPercent"] - old["usedPercent"]
            if diff >= 0:
                windows[str(window["minutes"])] = diff
    tokens = {"input": 0, "cached": 0, "output": 0}
    for event in events:
        usage = event.get("usage") if isinstance(event, dict) else None
        if not isinstance(usage, dict) or event.get("type") not in ("turn.completed", "result"):
            continue
        for key, names in (("input", ("input_tokens",)), ("cached", ("cached_input_tokens", "cache_read_input_tokens")),
                           ("output", ("output_tokens",))):
            for name in names:
                value = usage.get(name)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    tokens[key] += value
    return {"windows": windows, "tokens": tokens, "minutes": minutes}


_MODE_WORD = r"(?:TESTS(?:[- ]ONLY)?|IMPLEMENT|FIX|QA|PLAN)\b"
_MODE_LINE = re.compile(r"mode:\s*(\S.*)", re.I)
_MODE_INLINE = re.compile(rf"\bMode[:\s]\s*({_MODE_WORD}.*)")
_MODE_TITLE = re.compile(rf"[,(]\s*({_MODE_WORD}.*)")


def mode_text(text: str) -> str:
    """A brief's mode with the rest of its line, "" when it names none. A line that starts with `Mode:` wins; then
    `Mode` and a known mode anywhere in a line; then a title that has one after a comma or a bracket ("# …, IMPLEMENT"). The one reader
    for the cost ledger and the outcomes (seen 2026-12-17: two readers disagreed and 303 rounds of a day had no mode)."""
    lines = [line.strip().replace("**", "") for line in text.splitlines()]
    title = None
    found = (next((m for line in lines if (m := _MODE_LINE.match(line))), None)
             or next((m for line in lines if (m := _MODE_INLINE.search(line))), None)
             or (title := next((m for line in lines[:1] if line.startswith("#") and (m := _MODE_TITLE.search(line))),
                               None)))
    if found is None:
        return ""
    mode = found.group(1).strip()
    if found is title and "(" not in mode.split(")", 1)[0]:
        mode = mode.split(")", 1)[0]  # `# Brief 02 (QA): verify FIX` says QA; the rest is the title
    return mode[:-1] if mode.endswith(")") and mode.count(")") > mode.count("(") else mode


def brief_mode(text: str) -> str:
    """The first word of the brief's mode, upper-cased; UNKNOWN when there is none."""
    match = re.match(r"[A-Za-z][\w-]*", mode_text(text))
    return match.group(0).upper() if match else "UNKNOWN"


def _costs_path(environ: dict) -> Path:
    return config_path(environ).parent / "costs.jsonl"


def record_cost(environ: dict, entry: dict) -> None:
    """Append one entry to the machine-wide cost ledger, creating its folder."""
    path = _costs_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


def cost_samples(environ: dict) -> list[dict]:
    """Every ledger line that parses to an object; a missing or unreadable file is empty."""
    try:
        lines = _costs_path(environ).read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    samples = []
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            samples.append(value)
    return samples


def cost_estimate(samples: list[dict], runner: str, mode: str, size: str | None, window: str = "300") -> dict | None:
    """A log-normal estimate of a round's cost in one window: median and 80th percentile, from this runner's and
    mode's finished and legacy samples of this size first, else of any size."""
    def numbers(rows):
        found = []
        for row in rows:
            windows = row.get("windows")
            value = windows.get(window) if isinstance(windows, dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                found.append(max(float(value), 0.5))
        return found
    mine = [s for s in samples if isinstance(s, dict) and s.get("runner") == runner and s.get("mode") == mode
            and s.get("status", "FINISHED") == "FINISHED" and s.get("overlap") is not True]
    values, used = numbers(s for s in mine if s.get("size") == size), size
    if not values:
        values, used = numbers(mine), None
    if not values:
        return None
    logs = [math.log(v) for v in values]
    mu = statistics.fmean(logs)
    sigma = 0.6 if len(logs) == 1 else max(statistics.stdev(logs), 0.25)
    return {"median": round(math.exp(mu), 1), "p80": round(math.exp(mu + 0.8416 * sigma), 1),
            "n": len(values), "size": used}


class _locked_file:
    """An exclusive lock on `path`'s sidecar, where fcntl exists. Without it the atomic replace still holds."""

    def __init__(self, path: Path):
        self.path, self.handle, self.fcntl = path, None, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            import fcntl
        except ImportError:
            return self
        self.fcntl = fcntl
        self.handle = open(self.path.with_name(self.path.name + ".lock"), "a")
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.handle is not None:
            self.fcntl.flock(self.handle.fileno(), self.fcntl.LOCK_UN)
            self.handle.close()
        return False


def clear_limit(environ: dict, runner: str, plan_ended: bool = False) -> None:
    """Drop `runner`'s record from limits.json, locked and written like record_limit. Never raises.
    A plan that ended stays on record unless `plan_ended`: another session may have written it a moment ago."""
    path = _limits_path(environ)
    try:
        with _locked_file(path):
            current = _saved_limits(path)
            if runner in current and (plan_ended or current[runner].get("kind") != "plan ended"):
                del current[runner]
                _write_limits(path, current)
    except OSError:
        pass


RESERVATION_HOURS = 3


def _reservations_path(environ: dict) -> Path:
    return config_path(environ).parent / "reservations.json"


def _read_reservations(path: Path) -> dict:
    data = _read_limits(path)
    return {runner: slugs for runner, slugs in data.items() if isinstance(runner, str) and isinstance(slugs, dict)}


def reserve(environ: dict, runner: str, slug: str, windows: dict, at: dt.datetime) -> None:
    """Hold a running round's p80 per window, so the next choice counts it. Entries older than 3 h are dropped."""
    path = _reservations_path(environ)
    kept = {w: float(v) for w, v in windows.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0}
    with _locked_file(path):
        current = _read_reservations(path)
        moment = _as_utc(at)
        for name in list(current):
            for key in list(current[name]):
                entry = current[name][key]
                when = _parse_stamp(entry.get("at")) if isinstance(entry, dict) else None
                if when is None or (moment - when).total_seconds() > RESERVATION_HOURS * 3600:
                    del current[name][key]
            if not current[name]:
                del current[name]
        current.setdefault(runner, {})[slug] = {"at": _stamp(at), "windows": kept}
        _write_json_atomic(path, current, ".reservations-")


def release(environ: dict, runner: str, slug: str) -> None:
    """End a round's reservation. A missing file or entry is nothing to do."""
    path = _reservations_path(environ)
    if not path.exists():
        return
    with _locked_file(path):
        current = _read_reservations(path)
        if slug in current.get(runner, {}):
            del current[runner][slug]
            if not current[runner]:
                del current[runner]
            _write_json_atomic(path, current, ".reservations-")


def reserved(environ: dict, at: dt.datetime) -> dict[str, dict[str, float]]:
    """Per runner and window, the sum of the reservations made within the last 3 h. Never raises."""
    try:
        moment = _as_utc(at)
        found: dict[str, dict[str, float]] = {}
        for runner, slugs in _read_reservations(_reservations_path(environ)).items():
            for entry in slugs.values():
                when = _parse_stamp(entry.get("at")) if isinstance(entry, dict) else None
                windows = entry.get("windows") if isinstance(entry, dict) else None
                if when is None or not isinstance(windows, dict) or (moment - when).total_seconds() > RESERVATION_HOURS * 3600:
                    continue
                for window, value in windows.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                        total = found.setdefault(runner, {})
                        total[window] = total.get(window, 0.0) + float(value)
        return found
    except (OSError, ValueError, AttributeError, TypeError, OverflowError):
        return {}


def overlapped(environ: dict, runner: str, slug: str, at: dt.datetime) -> bool:
    """True when a live reservation (under 3 h old) on this login belongs to a slug other than `slug`."""
    try:
        moment = _as_utc(at)
        for name, entry in _read_reservations(_reservations_path(environ)).get(runner, {}).items():
            when = _parse_stamp(entry.get("at")) if isinstance(entry, dict) else None
            if name != slug and when is not None and (moment - when).total_seconds() <= RESERVATION_HOURS * 3600:
                return True
        return False
    except (OSError, ValueError, AttributeError, TypeError, OverflowError):
        return False


def _round_size(d: Path) -> str | None:
    """The run's size; a slice named in its parent's log takes the parent's."""
    size = run_size(d)
    if size is None and "-" in d.name:
        parent = d.parent / d.name.rpartition("-")[0]
        log = parent / "decisions.tsv"
        if log.is_file() and re.search(rf"(?<![\w-]){re.escape(d.name)}(?![\w-])", log.read_text()):
            size = run_size(parent)
    return size


def _reserve_round(d: Path, runner: str, prompt: str, environ: dict) -> None:
    """With the budget on, hold the p80 of this round on a metered runner until its wait ends. Never raises."""
    try:
        config = _budget_config(environ)
        provider = config["providers"].get(runner) if config else None
        if not provider or not is_login_provider(provider):
            return
        at = dt.datetime.now(dt.timezone.utc)
        mode, size, samples = brief_mode(prompt), _round_size(d), cost_samples(environ)
        windows = {}
        for window in ("300", "10080"):
            est = cost_estimate(samples, runner, mode, size, window)
            if est:
                windows[window] = est["p80"]
        # Reserve even with no estimate yet (empty windows): the entry still tells another round it overlapped.
        reserve(environ, runner, d.name, windows, at)
    except Exception:
        pass


def _release_round(d: Path, agent: dict, environ: dict) -> None:
    try:
        release(environ, str(agent.get("runner") or ""), d.name)
    except Exception:
        pass


def _fmt_pct(value: float) -> str:
    return f"{round(value)}%"


def _fmt_when(stamp: str, at: dt.datetime) -> str:
    when = _parse_stamp(stamp)
    if when is None:
        return stamp
    return when.strftime("%H:%M") if when.date() == _as_utc(at).date() else when.strftime("%m-%d %H:%M")


def _runner_ratio(samples: list[dict], runner: str) -> float | None:
    """The median of weekly / 5 h cost over this runner's finished samples that have both windows."""
    ratios = []
    for s in samples:
        windows = s.get("windows") if isinstance(s, dict) else None
        if not isinstance(windows, dict) or s.get("runner") != runner or s.get("status", "FINISHED") != "FINISHED":
            continue
        five, week = windows.get("300"), windows.get("10080")
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (five, week)) and five > 0:
            ratios.append(week / five)
    return statistics.median(ratios) if ratios else None


def choose_executors(config: dict, environ: dict, at: dt.datetime, mode: str, size: str | None,
                     meters: dict, samples: list[dict]) -> list[dict]:
    """The available executors, best first: those whose p80 cost fits (most pressed weekly window first, then the
    tightest fit), then those with nothing to judge by, then those that wait for a reset."""
    ladder = ordered_ladder(config, at)
    held = reserved(environ, at)
    limited = limited_runners(environ, at)
    ended_plans = _plan_ended_map(environ, at)
    found = []
    for index, name in enumerate(ladder):
        if name in ended_plans:
            continue  # a plan end is not a stale meter reading: clearing the record would put the runner back
        meter = meters.get(name)
        metered = isinstance(meter, dict)
        if metered:
            reached = meter.get("reached")
            if (isinstance(reached, str) and reached) or limit_from_meter(meter) is not None:
                continue
            if name in limited:
                clear_limit(environ, name)  # the meter shows room: the record is stale
        elif name in limited:
            continue
        left, estimates, failed = {}, {}, []
        pressure = until = None
        if metered:
            by_minutes = {w.get("minutes"): w for w in _meter_windows(meter)}
            for window in ("300", "10080"):
                found_window = by_minutes.get(int(window))
                est = cost_estimate(samples, name, mode, size, window)
                if found_window is None or est is None:
                    continue
                left[window] = 100 - found_window["usedPercent"] - held.get(name, {}).get(window, 0.0)
                estimates[window] = est
                if est["p80"] > left[window]:
                    failed.append(found_window)
        fits = None if not estimates else not failed
        scarce = None
        if fits is None and metered:
            lefts = [100 - w["usedPercent"] - held.get(name, {}).get(str(w.get("minutes")), 0.0)
                     for w in _meter_windows(meter)]
            if lefts and min(lefts) < 25:
                scarce = max(min(lefts), 0)
        if failed:
            stamps = [w.get("resetsAt") for w in failed if _parse_stamp(w.get("resetsAt")) is not None]
            until = max(stamps, key=_parse_stamp) if stamps else None
        ratio = _runner_ratio(samples, name) if metered else None
        week = next((w for w in _meter_windows(meter) if w.get("minutes") == 10080), None) if metered else None
        reset = _parse_stamp(week.get("resetsAt")) if week else None
        if "300" in estimates and "10080" in estimates and ratio and reset is not None:
            hours = (reset - _as_utc(at)).total_seconds() / 3600
            rate = 100 * ratio / (300 / 60)
            if hours > 0 and rate > 0:
                pressure = (max(left["10080"], 0) / hours) / rate
        if fits is None:
            reason = (f"{name}: unknown — no estimate yet, and only {_fmt_pct(scarce)} left" if scarce is not None
                      else f"{name}: unknown — no meter or no estimate yet")
        else:
            parts = []
            for window, label in (("300", "5h"), ("10080", "week")):
                if window in estimates:
                    parts.append(f"p80 {_fmt_pct(estimates[window]['p80'])} of {label}, left {_fmt_pct(left[window])}")
            if fits:
                reason = f"{name}: fits — " + "; ".join(parts)
                if pressure is not None:
                    reason += f"; pressure {pressure:.2f}"
            else:
                reason = f"{name}: waits — " + "; ".join(parts)
                if until:
                    reason += f"; fits after {_fmt_when(until, at)}"
        found.append({"name": name, "fits": fits, "pressure": pressure, "until": until, "reason": reason,
                      "_index": index, "_scarce": scarce is not None,
                      "_tight": left["300"] - estimates["300"]["p80"] if "300" in estimates else float("inf")})
    def key(item):
        if item["fits"] is True:
            p = item["pressure"]
            return (0, 0 if p is not None else 1, -(p or 0.0), item["_tight"], item["_index"])
        if item["fits"] is None:
            return (1, 1 if item["_scarce"] else 0, 0.0, 0.0, item["_index"])
        when = _parse_stamp(item["until"]) if item["until"] else None
        return (2, 0 if when else 1, when.timestamp() if when else 0.0, 0.0, item["_index"])
    found.sort(key=key)
    for item in found:
        del item["_index"], item["_tight"], item["_scarce"]
    return found


def _record_round_cost(d: Path, agent: dict, r: Path, run: dict, events: list[dict], environ: dict) -> None:
    """Save cost.json and add a ledger line, only with the budget on. Never changes the round's outcome."""
    cost_path = r / "cost.json"
    if cost_path.exists():
        return
    config = _budget_config(environ)
    if config is None:
        return
    try:
        after = None
        if agent.get("runnerKind") == "vibe":
            export = _read_vibe_export(r)
            usage = export.get("usage") if isinstance(export, dict) else None
            if isinstance(usage, dict):
                # The export's usage is this round's own token count, even on a resumed session.
                events = [{"type": "turn.completed", "usage": usage}]
        elif agent.get("runnerKind") == "codex":
            provider = _codex_provider(agent, environ)
            if is_login_provider(provider):
                after = read_codex_meter(codex_login_home(provider, environ), environ)
        before = None
        if (r / "meter-before.json").exists():
            before = json.loads((r / "meter-before.json").read_text())
        cost = round_cost(before, after, events, round_minutes(run))
        size = _round_size(d)
        prompt = (r / "prompt.md").read_text() if (r / "prompt.md").exists() else ""
        slug = str(agent.get("slug") or d.name)
        overlap = False
        try:
            overlap = bool(json.loads((r / "overlap.json").read_text()).get("overlap"))
        except (OSError, ValueError, AttributeError):
            pass
        at = dt.datetime.now(dt.timezone.utc)
        overlap = overlap or overlapped(environ, str(agent.get("runner") or ""), slug, at)
        selection = _load_object(d / "trial.json")
        run_slug = _named(selection.get("run")) or _trial_run_dir(d).name
        entry = {"runner": agent.get("runner", "cli"), "mode": brief_mode(prompt), "size": size,
                 "status": run["status"], "at": now(), "overlap": overlap, "slug": run_slug, **cost}
        trial = _active_trial(config, at)
        if (trial and size in trial["sizes"]
                and selection.get("name") == trial["name"] and "excluded" not in selection):
            if arm := _named(selection.get("arm")):
                entry["trial"] = {"name": selection["name"], "arm": arm}
        if agent.get("runnerKind") == "codex":
            models, tiers, _ = _served_summary(r)
            entry.update(servedModels=models, serviceTiers=tiers)
        try:
            cost_file = cost_path.open("x")  # only one concurrent wait can claim the round
        except FileExistsError:
            return
        try:
            with cost_file:
                cost_file.write(json.dumps(cost, indent=2, sort_keys=True) + "\n")
            record_cost(environ, entry)
        except Exception:
            cost_path.unlink(missing_ok=True)
            raise
    except Exception as exc:  # recording is a side record: it must not change the round's outcome
        print(f"cost not recorded: {exc}")


def _refuse_vibe_followup(d: Path, agent: dict, args, config: dict, environ: dict) -> None:
    """A Vibe follow-up is refused before it opens a round folder, with the same messages as `create`:
    a Vibe provider has no plan mode, the macOS sandbox must be usable here, and a brief that names a
    tool with its own sandbox is refused unless --ignore-sandbox-tools says otherwise. agent.json is a
    file an earlier round could write, so its extra pairs are checked here too, and so are a home that
    is a link, the folder of the keryx config around the round's worktree and the key file — a refusal
    after the round folder exists leaves the slug unusable.
    cli_launch keeps its own checks as the last line. The round's choice is saved in agent.json."""
    if args.mode == "plan":
        raise LoopError("a Vibe provider has no plan mode: run the round in agent mode")
    reason = vibe_seal_reason()
    if reason is not None:
        raise LoopError("the Vibe runner seals its key file with the macOS sandbox, and it cannot be "
                        f"used here: {reason}")
    provider = _codex_provider(agent, environ)
    parse_env([f"{name}={value}" for name, value in (agent.get("env") or {}).items()])
    _refuse_linked_vibe_home(_vibe_home_dir(d))
    _refuse_vibe_config_folder(agent["workspace"], environ)
    codex_key(provider, environ)  # no key file or an empty one: fail before a round folder exists
    runner = str(agent.get("runner") or "")
    tool = vibe_sandboxed_tool(read_prompt(args.prompt_file))
    if tool is not None and not args.ignore_sandbox_tools:
        raise LoopError(_vibe_sandboxed_tool_refusal(tool, config, runner, environ))
    agent["ignoreSandboxTools"] = bool(args.ignore_sandbox_tools)
    save_json(d / "agent.json", agent)


def cli_launch(d: Path, r: Path, agent: dict, prompt: str, mode: str) -> int:
    if agent.get("runnerKind") == "vibe":
        environ = dict(os.environ)
        provider = _codex_provider(agent, environ)
        if mode == "plan":
            raise LoopError("a Vibe provider has no plan mode: run the round in agent mode")
        seal_reason = vibe_seal_reason()
        if seal_reason is not None:
            raise LoopError("the Vibe runner seals its key file with the macOS sandbox, and it cannot be "
                            f"used here: {seal_reason}")
        # agent.json is a file an earlier round could write: its extra pairs are checked at every launch.
        extra_env = parse_env([f"{name}={value}" for name, value in (agent.get("env") or {}).items()])
        _refuse_vibe_config_folder(agent["workspace"], environ)
        home = write_vibe_home(d, {**provider, "model": agent["model"]})  # rebuilt for every launch
        codex_key(provider, environ)  # no key file or an empty one: fail before anything starts
        pipe = vibe_key_pipe(home)
        out_dir = r / "vibe"
        out_dir.mkdir(parents=True, exist_ok=True)  # the CLI writes export.json here
        # keryx's own records and the owner's config feed later launches: a sealed round cannot
        # change them. The home and the round's output folder are reopened, so the CLI can write
        # its sessions and its export; keryx opens the event stream and stderr itself, outside.
        records = d.parent.parent if (d.parent.name == "runs" and d.parent.parent.name == ".keryx") else d
        profile = vibe_seal_profile(codex_key_file(provider, environ), home,
                                    closed=[records, config_path(environ).parent],
                                    reopened=[home, out_dir])
        cmd = vibe_launch(codex_key_file(provider, environ), pipe,
                          vibe_sealed(profile, vibe_command(agent["model"], str(r / "prompt.md"),
                                                            str(out_dir), agent.get("sessionId"),
                                                            provider.get("effort"))))
        env = vibe_env(environ, str(home))
        env.update(extra_env)
        agent["configDir"] = str(home)
        return _spawn(r, agent, cmd, env, mode, "none (sandbox-sealed Vibe CLI)")
    if agent.get("runnerKind") in PROVIDER_RUNNERS:
        environ = dict(os.environ)
        provider = _codex_provider(agent, environ)
        # create and followup both launch here, so a changed baseUrl or codexConfig is written first.
        if is_login_provider(provider):
            home = write_login_home(provider, environ)
            gh = _codex_home_dir(d) / "gh"
            gh.mkdir(parents=True, exist_ok=True)
            env = codex_env(environ, str(home), None, gh_dir=str(gh))
            if _budget_config(environ) is not None:
                try:
                    meter = read_codex_meter(home, environ)
                    if meter is not None:
                        save_json(r / "meter-before.json", meter)
                except Exception as exc:  # a side record: never stops the launch
                    print(f"meter before not read: {exc}")
                try:
                    save_json(r / "overlap.json", {"overlap": overlapped(
                        environ, str(agent.get("runner") or ""), str(agent.get("slug") or d.name),
                        dt.datetime.now(dt.timezone.utc))})
                except Exception as exc:
                    print(f"overlap not read: {exc}")
        else:
            home = write_codex_home(d, provider)
            env = codex_env(environ, str(home), codex_key(provider, environ))
        agent["configDir"] = str(home)
        cmd = codex_command(agent["model"], prompt, agent.get("sessionId"), mode, provider.get("effort"))
        env.update(agent.get("env") or {})
        env.setdefault("RUST_LOG", CODEX_RUST_LOG)
        return _spawn(r, agent, cmd, env, mode, "none (own CODEX_HOME)")
    if agent.get("runner") == "glm":
        settings = str(Path(agent["configDir"]) / "settings.json")
        cmd = glm_command(agent["model"], prompt, agent.get("sessionId"), mode, settings)
        env = glm_env(dict(os.environ), agent["configDir"])
        env.update(agent.get("env") or {})
        return _spawn(r, agent, cmd, env, mode, "none (--strict-mcp-config)")
    if not agent.get("configDir"):
        # Loops created before the per-loop config existed get one on their next run.
        agent["configDir"] = str(write_cli_config(d))
        save_json(d / "agent.json", agent)
    cmd = cli_command(agent["model"], agent["workspace"], prompt, agent.get("sessionId"), mode)
    disabled = disable_mcp(agent["workspace"])
    env = cli_env(dict(os.environ))
    env.update(agent.get("env") or {})
    if agent.get("configDir"):
        env["CURSOR_CONFIG_DIR"] = agent["configDir"]
    return _spawn(r, agent, cmd, env, mode, disabled)


def _spawn(r: Path, agent: dict, cmd: list[str], env: dict, mode: str, mcp_disabled) -> int:
    out = (r / "events.ndjson").open("ab")
    err = (r / "stderr.log").open("ab")
    exit_file = r / "exit.code"
    # The detached wrapper records the exit code, so `wait` can read it after this script has gone.
    if agent.get("runnerKind") == "codex":
        wrapper = [sys.executable, "-u", str(Path(__file__).resolve()), "_codex-pipe", str(r / "served.jsonl"), *cmd]
    else:
        wrapper = ['/bin/sh', '-c', '"$@"; echo $? > "$EXIT_FILE"', "sh", *cmd]
    env["EXIT_FILE"] = str(exit_file)
    proc = subprocess.Popen(wrapper, cwd=agent["workspace"], stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                            env=env, start_new_session=True)
    save_json(r / "run.json", {"runner": agent.get("runner", "cli"), "pid": proc.pid, "status": "RUNNING",
                               "startedAt": now(), "mode": mode, "resumedSession": agent.get("sessionId"),
                               "mcpDisabled": mcp_disabled})
    return proc.pid


# Three clocks, so a slow step is never taken for a hang (the pattern of codexmon's watchdog and of CI no-output
# limits): idle time counts only while nothing runs, one tool call has its own limit, and --timeout caps the run.
STALL_S = 10 * 60  # silent this long, with no tool call in flight and no final result: the run is over
TOOL_S = 60 * 60  # one shell or tool call running this long is a hang (a server started in the foreground)
RESULT_GRACE_S = 60  # the CLI can report its result and never exit (a known Cursor issue): stop it after this


def _redact_urls_and_flags(text: str) -> str:
    text = re.sub(r"([a-zA-Z][\w+.-]*://)[^/\s:@]+:[^@\s]+@", r"\1***@", text)
    return re.sub(r"(?i)(--(?:password|token|api[-_]?key|secret)[= ])\S+", r"\1***", text)


def redact(text: str) -> str:
    """Masks credentials in a process line: URL passwords, --token style flags, KEY=value pairs."""
    text = _redact_urls_and_flags(text)
    return re.sub(r"(?i)\b(\w*(?:password|passwd|token|secret|api[_-]?key)\w*=)\S+", r"\1***", text)


def process_snapshot(pid: int) -> str:
    """What was running under a run when it was stopped, for the record; credentials masked."""
    listing = subprocess.run(["ps", "-ww", "-eo", "pid=,ppid=,etime=,args="],
                              capture_output=True).stdout.decode("utf-8", "replace")
    rows, children = {}, {}
    for line in listing.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            rows[int(parts[0])] = (parts[2], parts[3])
            children.setdefault(int(parts[1]), []).append(int(parts[0]))
    out, todo = [], [(pid, 0)]
    while todo:
        p, depth = todo.pop()
        if p in rows:
            out.append(f"{'  ' * depth}{p} {rows[p][0]} {redact(rows[p][1])[:300]}")
        todo += [(c, depth + 1) for c in reversed(children.get(p, []))]
    return "\n".join(out) + "\n"


def stuck_tool(in_flight: dict, now_s: float, limit_s: float) -> str | None:
    """The command of a tool call that has run past its limit, if any."""
    for started, command in in_flight.values():
        if now_s - started >= limit_s:
            return f"`{command[:120]}` ran {int((now_s - started) // 60)} min"
    return None


def stalled(events: list[dict], silent_s: float, after_s: float = STALL_S) -> bool:
    """A run that will never say it is done: no result, nothing running, and silent for `after_s`.

    A long command (a build, a test suite) sends no events until it ends, so a tool call still in flight is
    never a stall."""
    if silent_s < after_s or any(e.get("type") == "result" for e in events):
        return False
    in_flight = set()
    for e in events:
        for action, call_id, _ in tool_calls(e):
            (in_flight.add if action == "start" else in_flight.discard)(call_id)
    return not in_flight


def kill_tree(pid: int, grace_s: float = 5.0) -> list[int]:
    """Stops a process and everything below it, such as the dev servers an executor left running: they can sit
    in their own process groups, out of reach of a group kill."""
    listing = subprocess.run(["ps", "-ww", "-eo", "pid=,ppid="], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 2 and all(x.isdigit() for x in parts):
            children.setdefault(int(parts[1]), []).append(int(parts[0]))
    tree, todo = [], [pid]
    while todo:
        p = todo.pop()
        tree.append(p)
        todo += children.get(p, [])
    for p in reversed(tree):  # the leaves first, so nothing restarts what was just stopped
        try:
            os.kill(p, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline and any(pid_alive(p) for p in tree):
        time.sleep(0.2)
    for p in tree:
        if pid_alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
    return tree


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_events(path: Path) -> list[dict]:
    events = []
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                events.append({"type": "raw", "text": line[:500]})
    return events


# ---------------------------------------------------------------- commands


def _resolve_runner(name: str, environ: dict) -> tuple[str, dict | None]:
    """A --runner value: a built-in executor name, or a declared provider. Returns (the name, the
    provider's entry or None), with the same error text as an unknown executor."""
    if name in EXECUTORS:
        return name, None
    providers = load_config(environ).get("providers") or {}
    if name in providers:
        return name, providers[name]
    raise LoopError(f"unknown runner {name!r}; choose from {', '.join(EXECUTORS + tuple(providers))}")


def cmd_preflight(args) -> int:
    environ = dict(os.environ)
    runner, provider = _resolve_runner(args.runner, environ)
    if runner == "subagent":
        # The coordinator's own Claude session runs it; there is nothing on this machine to check.
        print("ok    Claude subagent: the coordinator dispatches it with the keryx executor agent")
        return 0
    problems = 0
    repo = ""
    if runner == "cloud":  # only a cloud agent clones from GitHub; a local run works in any checkout
        try:
            repo = normalize_repo_url(git("remote", "get-url", "origin"))
            print(f"ok    origin = {repo}")
        except LoopError as exc:
            print(f"FAIL  {exc}")
            return 1
    if runner == "glm":
        return _preflight_glm()
    if provider is not None:
        if provider.get("runner") == "vibe":
            return _preflight_vibe(runner, provider)
        return _preflight_codex(runner, provider)
    if runner == "cli":
        env = cli_env(dict(os.environ))
        found = subprocess.run(["sh", "-c", "command -v agent"], capture_output=True, text=True, env=env)
        if found.returncode != 0:
            print("FAIL  Cursor CLI not found: install with `curl https://cursor.com/install -fsS | bash`, then `agent login`")
            return 1
        version = subprocess.run(["agent", "--version"], capture_output=True, text=True, env=env).stdout.strip()
        print(f"ok    Cursor CLI {version} at {found.stdout.strip()}")
        status = subprocess.run(["agent", "status"], capture_output=True, text=True, env=env)
        if "Logged in" in status.stdout:
            print("ok    " + status.stdout.strip().splitlines()[0].lstrip("✓ ").strip())
        else:
            print("FAIL  Cursor CLI is not logged in: run `agent login` (browser login draws from the plan's included usage)")
            problems += 1
        models = subprocess.run(["agent", "models"], capture_output=True, text=True, env=env).stdout
        if f"{DEFAULT_CLI_MODEL} " in models:
            print(f"ok    default model {DEFAULT_CLI_MODEL} is available")
        else:
            print(f"WARN  {DEFAULT_CLI_MODEL} not listed by `agent models`; pass --model explicitly")
        print(f"ok    worktrees go to {worktree_path('example').parent}/cursor-<slug>")
        gcfg = Path(os.path.expanduser("~/.cursor/cli-config.json"))
        attribution = (json.loads(gcfg.read_text()).get("attribution") or {}) if gcfg.exists() else {}
        if attribution.get("attributeCommitsToAgent", True):
            print("ok    global attributeCommitsToAgent is on; loop runs use a per-loop config with it off "
                  "(CURSOR_CONFIG_DIR), so their commits carry no Co-authored-by: Cursor trailer")
    else:
        try:
            key = api_key()
            print("ok    api key found (not shown)")
        except LoopError as exc:
            print(f"FAIL  {exc}")
            return 1
        if key.startswith("grok_"):
            print("WARN  this is a grok_ key (X Subscription). Cursor's secrets API rejects grok_ keys, and cloud "
                  "endpoints answered with a false Privacy Mode (Legacy) error for one; an older crsr_ key worked")
            problems += 1
        try:
            models = call("GET", "/v1/models").get("items", [])
            grok = [m["id"] for m in models if "grok" in m["id"].lower()]
            print(f"ok    {len(models)} models; grok: {', '.join(grok) or 'none'}")
        except LoopError as exc:
            print(f"FAIL  models: {exc}")
            problems += 1
        try:
            listed = [r["url"].rstrip("/").removesuffix(".git").lower()
                      for r in call("GET", "/v1/repositories", timeout=120).get("items", [])]
            if repo.lower() in listed:
                print("ok    repository is visible to Cursor's GitHub app")
            else:
                print(f"WARN  {repo} not in /v1/repositories ({len(listed)} listed): install or extend the Cursor GitHub app")
                problems += 1
        except LoopError as exc:
            print(f"WARN  repositories check skipped: {exc}")
        try:
            envs = call("GET", "/v1/environments").get("items", [])
            print(f"ok    {len(envs)} saved cloud environment(s): " + ", ".join(e.get("name") or e.get("id", "?") for e in envs))
        except LoopError as exc:
            if "Privacy Mode" in str(exc):
                print("FAIL  Cursor account is in Privacy Mode (Legacy), which blocks every cloud agent endpoint. "
                      "Switch to Privacy Mode at https://cursor.com/dashboard/cloud-agents")
                problems += 1
            else:
                print(f"WARN  environments check skipped: {exc}")
        print("NOTE  cloud runs started through the API were refused with usage_limit_exceeded while credit was $0 "
              "(2026-10-23), although included usage was left; the cli runner is the default for that reason")
        top = Path(git("rev-parse", "--show-toplevel"))
        wf_dir = top / ".github" / "workflows"
        fired = []
        if wf_dir.is_dir():
            try:
                import yaml  # type: ignore
            except ImportError:
                yaml = None
                print("WARN  PyYAML missing: workflow push-trigger check skipped")
            if yaml:
                for f in sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))):
                    try:
                        wf = yaml.safe_load(f.read_text()) or {}
                    except yaml.YAMLError as exc:
                        print(f"WARN  {f.name}: unreadable YAML ({exc.__class__.__name__})")
                        continue
                    if isinstance(wf, dict) and push_triggers_for(wf, "cursor/example-branch"):
                        fired.append(f.name)
        if fired:
            print("WARN  a push to cursor/* runs these workflows: " + ", ".join(fired) + " (check none deploys)")
            problems += 1
        else:
            print("ok    no workflow runs on a push to cursor/* branches")
    return 1 if problems else 0


def _preflight_glm() -> int:
    """Claude Code present, the plan key readable and private, and one tiny run answered by a GLM model."""
    found = subprocess.run(["sh", "-c", "command -v claude"], capture_output=True, text=True)
    if found.returncode != 0:
        print("FAIL  Claude Code (`claude`) not found")
        return 1
    version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    print(f"ok    Claude Code {version} at {found.stdout.strip()}")
    environ = dict(os.environ)
    try:
        glm_key(environ)
        url = glm_base_url(environ)
    except LoopError as exc:
        print(f"FAIL  {exc}")
        return 1
    print("ok    GLM Coding Plan key found (not shown)")
    problems = 0
    key_file = _glm_file(environ, "coding-plan.key")
    if key_file.is_file() and key_file.stat().st_mode & 0o077:
        print(f"WARN  {key_file} is readable by others: chmod 600 it")
        problems += 1
    print(f"ok    endpoint {url} (the plan's own, not the pay-as-you-go API)")
    print(f"ok    worktrees go to {worktree_path('example', 'glm').parent}/glm-<slug>, branches glm/<slug>")
    runs = state_root()
    probe = runs / "_glm-preflight"
    ensure_ignored(runs.parent)  # the probe's config is written under .keryx/, which ignores itself first
    cfg = write_glm_config(probe)
    probe.mkdir(parents=True, exist_ok=True)  # the probe run's working directory; its config lives beside the runs
    res = subprocess.run(["claude", "-p", "--output-format", "json", "--model", DEFAULT_GLM_MODEL, "--settings",
                          str(cfg / "settings.json"), "--strict-mcp-config", "--", "Reply with exactly the word OK."],
                         capture_output=True, text=True, env=glm_env(environ, str(cfg)), cwd=str(probe), timeout=300,
                         stdin=subprocess.DEVNULL)
    try:
        out = json.loads(res.stdout)
    except ValueError:
        print(f"FAIL  probe run gave no JSON (exit {res.returncode}): {redact((res.stderr or res.stdout)[-400:])}")
        return problems + 1
    models = sorted((out.get("modelUsage") or {}).keys())
    text = str(out.get("result", "")).strip()
    if out.get("is_error") or "OK" not in text:
        print(f"FAIL  probe run: is_error={out.get('is_error')} result={text[:200]!r}")
        problems += 1
    elif not models or not all("glm" in m.lower() for m in models):
        # The run would draw on another account (the owner's Claude usage) instead of the plan.
        print(f"FAIL  probe run was answered by {models or 'an unnamed model'}, not a GLM model")
        problems += 1
    else:
        print(f"ok    probe run answered {text[:20]!r} by {', '.join(models)}")
    return 1 if problems else 0


def _preflight_codex(name: str, provider: dict) -> int:
    """Codex CLI present, the provider's key readable and private, and one tiny read-only `codex exec`
    probe through the provider's own CODEX_HOME that answered KERYX_OK. The probe runs outside a
    repository, so it skips Codex's git-repository check. Prints the model and base URL, never the key."""
    problems = 0
    found = subprocess.run(["sh", "-c", "command -v codex"], capture_output=True, text=True)
    if found.returncode != 0:
        print("FAIL  Codex CLI (`codex`) not found: install it, then declare the provider in config.json")
        return 1
    version = subprocess.run(["codex", "--version"], capture_output=True, text=True).stdout.strip()
    print(f"ok    Codex CLI {version} at {found.stdout.strip()}")
    environ = dict(os.environ)
    login = is_login_provider(provider)
    key = None
    if login:
        try:
            home = codex_login_check(name, provider, environ)
        except LoopError as exc:
            print(f"FAIL  {exc}")
            return 1
        print(f"ok    model {provider['model']} with the ChatGPT login in {home}")
    else:
        try:
            key = codex_key(provider, environ)
        except LoopError as exc:
            print(f"FAIL  {exc}")
            return 1
        print("ok    provider key found (not shown)")
        key_file = codex_key_file(provider, environ)
        if key_file.is_file() and key_file.stat().st_mode & 0o077:
            print(f"WARN  {key_file} is readable by others: chmod 600 it")
            problems += 1
        print(f"ok    model {provider['model']} at {provider['baseUrl']}")
    print(f"ok    worktrees go to {worktree_path('example').parent}/{name}-<slug>, branches {name}/<slug>")
    with tempfile.TemporaryDirectory() as tmp:  # the probe's own folder, thrown away with it
        if login:  # the account's own home, so the probe leaves no session in it
            cmd = codex_probe_command(provider["model"], provider.get("effort"))
            cmd.insert(cmd.index("--skip-git-repo-check") + 1, "--ephemeral")
            gh = Path(tmp) / "gh"
            gh.mkdir()
            env = codex_env(environ, str(home), None, gh_dir=str(gh))
        else:
            home = write_codex_home(Path(tmp), provider)
            cmd = codex_probe_command(provider["model"], provider.get("effort"))
            env = codex_env(environ, str(home), key)
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, env=env,
                                 cwd=tmp, timeout=300, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            print("FAIL  probe run did not answer within 300s")
            return problems + 1
        events = []
        for line in res.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        outcome = codex_outcome(events, res.returncode)
        if outcome["status"] == "FINISHED" and "KERYX_OK" in outcome["result"]:
            print(f"ok    probe run answered {outcome['result'][:30]!r}")
        else:
            detail = outcome["result"] or res.stderr or res.stdout or ""
            print(f"FAIL  probe run: exit {res.returncode}, {outcome['status']}: {redact(str(detail)[-300:])}")
            problems += 1
    return 1 if problems else 0


def _preflight_vibe(name: str, provider: dict) -> int:
    """A Vibe provider's preflight: uvx (which runs the pinned CLI), a usable macOS sandbox, the key
    file present and private, and one sealed one-turn probe, in a temporary folder with a home of its
    own, that answered KERYX_OK. Prints the model and the pinned CLI, never the key."""
    problems = 0
    found = subprocess.run(["sh", "-c", "command -v uvx"], capture_output=True, text=True)
    if found.returncode != 0:
        print("FAIL  `uvx` not found: install uv (https://docs.astral.sh/uv/), which runs the pinned "
              "Mistral Vibe CLI")
        return 1
    print(f"ok    uvx at {found.stdout.strip()}")
    reason = vibe_seal_reason()
    if reason is not None:
        print(f"FAIL  {reason}")
        return 1
    environ = dict(os.environ)
    try:
        codex_key(provider, environ)  # no key file or an empty one: fail before the probe runs
    except LoopError as exc:
        print(f"FAIL  {exc}")
        return 1
    print("ok    provider key found (not shown)")
    key_file = codex_key_file(provider, environ)
    if key_file.is_file() and key_file.stat().st_mode & 0o077:
        print(f"WARN  {key_file} is readable by others: chmod 600 it")
        problems += 1
    print(f"ok    model {provider['model']} through the pinned Mistral Vibe CLI ({VIBE_PIN})")
    print(f"ok    worktrees go to {worktree_path('example').parent}/{name}-<slug>, branches {name}/<slug>")
    with tempfile.TemporaryDirectory() as tmp:  # the probe's own folder, thrown away with it
        home = write_vibe_home(Path(tmp), provider)
        pipe = vibe_key_pipe(home)
        prompt = Path(tmp) / "prompt.md"
        prompt.write_text("Reply with exactly: KERYX_OK\n")
        out_dir = Path(tmp) / "out"
        profile = vibe_seal_profile(key_file, home)
        cmd = vibe_launch(key_file, pipe,
                          vibe_sealed(profile, vibe_probe_command(provider["model"], provider.get("effort"),
                                                                  str(prompt), str(out_dir))))
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, env=vibe_env(environ, str(home)),
                                 cwd=tmp, timeout=300, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            print("FAIL  probe run did not answer within 300s")
            return problems + 1
        events = []
        for line in res.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        try:
            export = json.loads((out_dir / "export.json").read_text())
        except (OSError, ValueError):
            export = None
        outcome = vibe_outcome(events, res.returncode, export if isinstance(export, dict) else None)
        if outcome["status"] == "FINISHED" and "KERYX_OK" in outcome["result"]:
            print(f"ok    probe run answered {outcome['result'][:30]!r}")
        else:
            detail = outcome["result"] or res.stderr or res.stdout or ""
            print(f"FAIL  probe run: exit {res.returncode}, {outcome['status']}: {redact(str(detail)[-300:])}")
            problems += 1
    return 1 if problems else 0


def _detect_executors() -> None:
    """One line per executor: can this machine run it? Keys are looked up, never printed."""
    print("subagent  yes  always available")
    env = cli_env(dict(os.environ))  # the runner's PATH: where a CLI install actually lands
    found = subprocess.run(["sh", "-c", "command -v agent"], capture_output=True, text=True, env=env)
    if found.returncode != 0:
        print("cli  no  Cursor CLI not found: install with `curl https://cursor.com/install -fsS | bash`, then `agent login`")
    else:
        status = subprocess.run(["agent", "status"], capture_output=True, text=True, env=env)
        if "Logged in" in status.stdout:
            print(f"cli  yes  Cursor CLI at {found.stdout.strip()}, logged in")
        else:
            print("cli  no  Cursor CLI is not logged in: run `agent login`")
    try:
        glm_key(dict(os.environ))
        print("glm  yes  GLM Coding Plan key found (not shown)")
    except LoopError as exc:
        print(f"glm  no  {exc}")
    try:
        api_key()
        print("cloud  yes  Cursor API key found (not shown)")
    except LoopError as exc:
        print(f"cloud  no  {exc}")
    environ = dict(os.environ)
    try:
        providers = load_config(environ).get("providers") or {}
    except LoopError as exc:  # detect is a probe: a bad config is one more finding, not a dead command
        print(f"provider  no  {exc}")
        providers = {}
    for name, provider in providers.items():
        if provider.get("runner") == "vibe":
            missing = []
            if subprocess.run(["sh", "-c", "command -v uvx"], capture_output=True, text=True).returncode != 0:
                missing.append("uvx not installed")
            try:
                codex_key(provider, environ)
            except LoopError as exc:
                missing.append(str(exc))
            reason = vibe_seal_reason()
            if reason is not None:
                missing.append(reason)
            state = "usable: uvx, the key file and the macOS sandbox" if not missing else ", ".join(missing)
            print(f"{name}  {'yes' if not missing else 'no'}  {state}")
            continue
        installed = subprocess.run(["sh", "-c", "command -v codex"], capture_output=True, text=True).returncode == 0
        if is_login_provider(provider):
            home = codex_login_home(provider, environ)
            codex_state = "codex installed" if installed else "codex not installed"
            usable = False
            try:
                if installed:
                    codex_login_check(name, provider, environ)
                    usable = True
                    state = f"{codex_state}, logged in at {home}"
                else:
                    state = f"{codex_state}, no ChatGPT login in {home}"
            except LoopError as exc:
                state = (f"{codex_state}, no ChatGPT login in {home}" if "no ChatGPT login" in str(exc) else str(exc))
            except OSError as exc:
                state = f"{codex_state}, cannot use {home}: {exc.strerror or exc}"
            print(f"{name}  {'yes' if usable else 'no'}  {state}")
            continue
        try:
            codex_key(provider, environ)
            key_state = "key file present"
            usable = installed
        except LoopError as exc:
            key_state = str(exc)
            usable = False
        codex_state = "codex installed" if installed else "codex not installed"
        print(f"{name}  {'yes' if usable else 'no'}  {codex_state}, {key_state}")


def _setup_base(path: Path, new_ladder: bool) -> tuple[dict, str | None]:
    """What setup starts from: the saved file with every key kept. With no saved file, or one that is not a JSON
    object, only a new ladder may start one (as in 1.4.0): an order or a reset alone would save a ladder nobody
    chose and silence the first-use setup note. The second value says what is wrong with a file the new ladder
    replaces; the caller keeps that file as <name>.broken once the new one is sure to be written."""
    if not path.exists():
        if not new_ladder:
            raise LoopError(f"{path} does not exist yet: save the ladder first with setup --executors LIST")
        return {}, None
    try:
        data = json.loads(path.read_text())
        problem = None if isinstance(data, dict) else "is not a JSON object"
    except ValueError as exc:
        problem = f"is not valid JSON ({exc})"
    if problem is None:
        return data, None
    if not new_ladder:
        raise LoopError(f"{path} {problem}: fix it, or replace it with setup --executors LIST")
    return {}, problem


def _apply_reset(path: Path, resets: dict, text: str, providers=()) -> None:
    """`RUNNER=WHEN[/EVERY]` saves that reset; `RUNNER=none` clears it. `next` is stored as given.
    A declared provider has a reset date like any plan."""
    if text.count("=") != 1:
        raise LoopError(f"{path}: reset must be RUNNER=WHEN[/EVERY], not {text!r}")
    runner, rest = text.split("=", 1)
    runner = runner.strip()
    if runner not in EXECUTORS and runner not in providers:
        raise LoopError(f"{path}: unknown executor {runner!r}; "
                        f"choose from {', '.join(EXECUTORS + tuple(providers))}")
    rest = rest.strip()
    if rest == "none":
        resets.pop(runner, None)
        return
    parts = rest.split("/")
    if len(parts) > 2:
        raise LoopError(f"{path}: reset {text!r} has an extra '/'")
    when, every = parts[0].strip(), parts[1].strip() if len(parts) == 2 else None
    if every is not None and every not in _RESET_EVERY:
        raise LoopError(f"{path}: reset for {runner} every must be month or week")
    if _parse_next(when) is None:
        raise LoopError(f"{path}: reset for {runner} needs next as YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ")
    spec = {"next": when}
    if every:
        spec["every"] = every
    resets[runner] = spec


def _end_stamp(text: str) -> str | None:
    """YYYY-MM-DD is 23:59:59Z that day (the plan runs through the day); a full stamp is kept."""
    parsed = _parse_next(text)
    if parsed is None:
        return None
    if "T" not in text:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return _stamp(parsed)


def _apply_end(path: Path, ends: dict, text: str, ladder: list) -> None:
    """`RUNNER=DATE` saves that plan end; `RUNNER=none` clears it. RUNNER has to be in the saved
    order: an end for a runner the ladder does not name would never be reached."""
    if text.count("=") != 1:
        raise LoopError(f"{path}: end must be RUNNER=DATE or RUNNER=YYYY-MM-DDTHH:MM:SSZ, not {text!r}")
    runner, rest = (part.strip() for part in text.split("=", 1))
    names = [name for name in ladder if isinstance(name, str)]
    if runner not in names:
        raise LoopError(f"{path}: {runner!r} is not in the saved order ({', '.join(names)})")
    if rest == "none":
        ends.pop(runner, None)
        return
    stamp = _end_stamp(rest)
    if stamp is None:
        raise LoopError(f"{path}: end for {runner} needs YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ")
    ends[runner] = stamp


def _print_setup(environ: dict) -> None:
    cfg = load_config(environ)
    print("\n".join(cfg["executors"]))
    print(f"order: {cfg['order']}")
    print(f"budget: {'on' if cfg['budget'] else 'off'}")
    for name, spec in cfg["resets"].items():
        every = spec.get("every") if isinstance(spec, dict) else None
        nxt = spec.get("next") if isinstance(spec, dict) else ""
        print(f"{name} {nxt}" + (f" {every}" if every else ""))
    for name, stamp in _read_plan_ends(environ).items():
        print(f"{name} ends {stamp}")
    research = cfg.get("research")
    if research:
        line = f"research: {research['agent']}"
        if research.get("model"):
            line += f" model {research['model']}"
        if research.get("effort"):
            line += f" effort {research['effort']}"
        print(line)
    else:
        print("research: none (the session researches itself)")
    print(config_path(environ))


def cmd_setup(args) -> int:
    """Save executor settings and the research agent, or print the setup.

    Starts from the whole saved file, so a key keryx does not know stays. The file is written only
    after `load_config` would read the result: setup never saves a file keryx then refuses, and the off
    switch, `--order ladder`, works even while a bad date stops the reset order. `--research` needs a
    saved ladder, as `--order` does."""
    environ = dict(os.environ)
    path = config_path(environ)
    reset_args = list(args.reset or [])
    end_args = list(args.ends or [])
    writing = bool(args.executors or args.order or reset_args or end_args or args.research is not None or args.budget)
    if writing:
        data, broken = _setup_base(path, bool(args.executors))
        providers = data.get("providers")
        providers = providers if isinstance(providers, dict) else {}
        if args.executors:
            data["executors"] = parse_executors(args.executors, providers)
        if args.order:
            data["order"] = args.order
        if args.budget:
            data["budget"] = args.budget == "on"
        if end_args:
            ladder = data.get("executors")
            if not isinstance(ladder, list) or not all(isinstance(name, str) for name in ladder):
                raise LoopError(f'{path}: "executors" must be a list of names')
            ends = data.get("ends")
            ends = dict(ends) if isinstance(ends, dict) else {}
            for text in end_args:
                _apply_end(path, ends, text, ladder)
            if ends:
                data["ends"] = ends
            else:
                data.pop("ends", None)
        if reset_args:
            current = data.get("resets", {})
            if not isinstance(current, dict):
                raise LoopError(f'{path}: "resets" must be an object')
            resets = dict(current)
            for text in reset_args:
                _apply_reset(path, resets, text, providers)
            data["resets"] = resets
        if args.research is not None:
            if args.research == "none":
                data.pop("research", None)
            else:
                data["research"] = _kept_research(data.get("research"), args.research)
        data["updatedAt"] = now()
        _config_view(path, data)
        if broken:
            kept = path.with_name(path.name + ".broken")
            os.replace(path, kept)
            print(f"keryx: {path} {broken}; kept it as {kept} and started a new one", file=sys.stderr)
        save_json(path, data)
        # The owner's word on a plan replaces what its last day recorded; a usage limit stays on record.
        recorded = _recorded_plan_ends(environ, dt.datetime.now(dt.timezone.utc)) if end_args else {}
        for text in end_args:
            if text.split("=", 1)[0].strip() in recorded:
                clear_limit(environ, text.split("=", 1)[0].strip(), plan_ended=True)
        print(path)
    if args.detect:
        _detect_executors()
    if not writing and not args.detect:
        _print_setup(environ)
    return 0


# ---------------------------------------------------------------- research agent


def research_command(out: str, prompt: str, model: str | None, effort: str | None) -> list[str]:
    """The read-only `codex exec` for one research question. The owner's config, execpolicy rules, plugins,
    apps and memories stay out, and the prompt is a single argument after `--` so a question may start with `-`."""
    cmd = ["codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
           "--disable", "plugins", "--disable", "remote_plugin", "--disable", "apps", "--disable", "memories",
           "-s", "read-only", "-c", 'approval_policy="never"', "-c", 'web_search="live"']
    if model:
        cmd += ["-m", model]
    if effort:
        cmd += ["-c", f'model_reasoning_effort="{effort}"']
    return cmd + ["-o", out, "--", prompt]


def _research_folder(slug: str | None) -> tuple[Path, Path | None]:
    """The folder that holds NN.md, and the run directory to log into when `--slug` was given.

    A slug saves under that run (and `.keryx` ignores itself, as `log` does). No slug saves beside the
    runs, in the main checkout's `.keryx/research`."""
    if slug:
        d = slug_dir(slug, must_exist=False)
        runs = state_root()
        if d.parent == runs:
            ensure_ignored(runs.parent)
        return d / "research", d
    root = main_worktree() / ".keryx"
    ensure_ignored(root)
    return root / "research", None


def _research_number(folder: Path) -> str:
    """The next two-digit NN, one past the highest NN.md already in the folder."""
    highest = 0
    if folder.is_dir():
        for path in folder.iterdir():
            match = re.fullmatch(r"(\d{2})\.md", path.name)
            if match and path.is_file():
                highest = max(highest, int(match.group(1)))
    return f"{highest + 1:02d}"


def _reserve_research(folder: Path, question: str) -> str:
    """Claim the next NN by creating NN.md exclusively, before the agent runs, so two research calls that
    overlap in one folder (parallel sessions share `.keryx/research/`) never take the same number."""
    folder.mkdir(parents=True, exist_ok=True)
    while True:
        number = _research_number(folder)
        try:
            with (folder / f"{number}.md").open("x") as fh:
                fh.write(f"# Research {number}\n\nQuestion: {question}\n\nRunning.\n")
            return number
        except FileExistsError:
            continue


def _research_prompt(question: str) -> str:
    """The research prompt with this question and the working directory filled in.

    `{cwd}` is replaced first, so braces in the question stay literal. `str.replace`, never `str.format`."""
    text = (PROMPTS / "research.md").read_text()
    return text.replace("{cwd}", os.getcwd()).replace("{question}", question)


def _research_events(text: str) -> list[dict]:
    events = []
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _captured(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _answer_file(path: Path) -> str:
    try:
        text = path.read_text()
    except OSError:
        return ""
    return text.strip()


def _log_research(d: Path | None, agent: str, question: str, evidence: str, result: str) -> None:
    if d is None:
        return
    append_log(d, "ground-truth", f"research ({agent}): {question}", "research agent", evidence, result)


def _fail_research(d: Path | None, saved: Path, agent: str, question: str, detail: str) -> int:
    """Say the run failed and that the session researches the question itself. NN.md keeps the question and
    the failure, so the log row's evidence exists and the next question takes the next number."""
    shown = redact(detail)[-300:]
    saved.write_text(f"# Research {saved.stem}\n\nQuestion: {question}\n\nAgent: {agent}\n\nFailed: {shown}\n")
    print(f"research failed: {shown}; research it yourself")
    _log_research(d, agent, question, repo_relative(saved), "failed")
    return 1


def cmd_research(args) -> int:
    """Hand the question to the research agent. With none set, say so and return 3, before any git call."""
    spec = load_config(os.environ)["research"]
    if spec is None:
        print("no research agent set: research this yourself "
              "(keryx.py setup --research codex hands research to Codex)")
        return 3
    question = args.question
    folder, d = _research_folder(args.slug)
    number = _reserve_research(folder, question)
    saved = folder / f"{number}.md"
    answer_path = folder / f"{number}.answer.md"
    events_path = folder / f"{number}.jsonl"
    evidence = repo_relative(saved)
    agent = spec["agent"]
    model = spec.get("model")
    try:
        res = subprocess.run(
            research_command(str(answer_path), _research_prompt(question), model, spec.get("effort")),
            cwd=os.getcwd(), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            env=dict(os.environ), timeout=args.timeout)
    except FileNotFoundError:
        return _fail_research(d, saved, agent, question, "codex not on PATH")
    except subprocess.TimeoutExpired as exc:
        events_path.write_text(redact(_captured(exc.stdout)))
        detail = _captured(exc.stderr).strip()
        timed = f"timed out after {args.timeout}s"
        return _fail_research(d, saved, agent, question, f"{timed}: {detail}" if detail else timed)
    except OSError as exc:
        return _fail_research(d, saved, agent, question, str(exc))
    events_path.write_text(redact(res.stdout or ""))
    outcome = codex_outcome(_research_events(res.stdout or ""), res.returncode)
    answer = redact(_answer_file(answer_path) or (outcome.get("result") or "").strip())
    answer_path.unlink(missing_ok=True)  # NN.md keeps the masked answer; the raw copy is not kept
    if outcome.get("status") == "FINISHED" and answer:
        shown = f"{agent} {model}" if model else agent
        saved.write_text(f"# Research {number}\n\nQuestion: {question}\n\nAgent: {shown}\n\n{answer}\n")
        print(answer)
        print(f"research: {evidence}")
        _log_research(d, agent, question, evidence, "answered")
        return 0
    if outcome.get("status") == "FINISHED":
        detail = "empty answer"
    else:
        detail = ((outcome.get("result") or "").strip() or (res.stderr or "").strip()
                  or f"exit {res.returncode}")
    return _fail_research(d, saved, agent, question, detail)


def _resets_line(config: dict, ladder: list[str], at: dt.datetime) -> str:
    """One line: `order: resets`, then each executor's next reset or `no reset`."""
    resets = config.get("resets") if isinstance(config.get("resets"), dict) else {}
    parts = []
    for name in ladder:
        spec = resets.get(name)
        when = next_reset(spec, at) if isinstance(spec, dict) else None
        parts.append(f"{name} resets {when}" if when else f"{name} no reset")
    return "order: resets, soonest first: " + ", ".join(parts)


def _saved_trial_arm(record: dict, trial: dict) -> str | None:
    arm = _named(record.get("arm"))
    if record.get("name") == trial["name"] and "excluded" not in record and arm in trial["arms"]:
        return arm
    return None


def _record_trial_selection(d: Path, run_dir: Path, trial: dict, available: list[str]) -> tuple[str, bool]:
    """Record eligibility and return the arm and whether the slug already had that assignment."""
    path = run_dir.with_name(d.name) / "trial.json"
    run_path = run_dir / "trial.json"
    state = run_dir.parent.parent
    ensure_ignored(state)
    with _locked_file(state / "trial-locks" / run_dir.name):
        own = _load_object(path)
        shared = _load_object(run_path) if path != run_path else own
        own_arm = _saved_trial_arm(own, trial)
        shared_arm = _saved_trial_arm(shared, trial)
        arm = own_arm or shared_arm or trial_arm(trial, run_dir.name)
        record = own
        if not own_arm:
            record = {"name": trial["name"], "run": run_dir.name}
            if arm in available:
                source = shared if shared_arm else trial
                record.update(arm=arm, seed=source.get("seed", trial["seed"]), assignedAt=now())
            else:
                record.update(excluded=f"arm {arm} unavailable", at=now())
        if path != run_path and arm in available and not run_path.exists():
            _write_json_atomic(run_path, {**record, "run": run_dir.name}, ".trial-")
        if record != own:
            _write_json_atomic(path, record, ".trial-")
        # Older rounds still read their own folder even though selection is also published in the current layout.
        legacy_path = d / "trial.json"
        if legacy_path != path and _load_object(legacy_path) != record:
            _write_json_atomic(legacy_path, record, ".trial-")
    return arm, own_arm is not None


def _trial_executor_order(names: list[str], config: dict, args, at: dt.datetime) -> list[str]:
    trial = _active_trial(config, at)
    if not trial or getattr(args, "size", "M") not in trial["sizes"]:
        return names
    name = trial["name"]
    slug = getattr(args, "slug", None)
    if not slug:
        print(f"trial {name}: pass --slug to assign an arm", file=sys.stderr)
        return names
    try:
        d = slug_dir(slug, must_exist=False)
    except LoopError:
        try:
            state_root()
        except LoopError:
            d = None  # The executor listing also works outside a repository.
        else:
            raise
    if d is None:
        run_slug = slug
        arm, kept_assignment = trial_arm(trial, slug), False
    else:
        run_dir = _trial_run_dir(d)
        run_slug = run_dir.name
        arm, kept_assignment = _record_trial_selection(d, run_dir, trial, names)
    if arm not in names:
        detail = "stays assigned, falling back" if kept_assignment else "not in the trial"
        print(f"trial {name}: arm {arm} unavailable — {slug} {detail}", file=sys.stderr)
        return names
    print(f"trial {name}: arm {arm} for {run_slug}", file=sys.stderr)
    if d is None:
        print("(not recorded: no repository)", file=sys.stderr)
    return [arm, *(runner for runner in names if runner != arm)]


def cmd_executors(args) -> int:
    """The ladder a session can use now. A runner at its usage limit is left out until that limit resets."""
    environ = dict(os.environ)
    note = setup_note(environ)
    if note:
        print(note, file=sys.stderr)
    config = load_config(environ)
    at = dt.datetime.now(dt.timezone.utc)
    ladder = ordered_ladder(config, at)
    if config.get("order") == "resets":
        print(_resets_line(config, ladder, at), file=sys.stderr)
    if not (config.get("budget") and getattr(args, "mode", None)):
        # The chooser reads every meter itself; the plain listing and --after read only the logins with a record.
        for name in ladder:
            if drop_lifted_limit(config, name, environ, at):
                print(f"{name}: its usage limit on record lifted early (its meter shows room); back on the ladder",
                      file=sys.stderr)
    if args.after:
        _resolve_runner(args.after, environ)  # a typo'd rung is an error, not the ladder's first rung
        print(_executor_after(ladder, args.after, environ, at))
        return 0
    if config.get("budget") and getattr(args, "mode", None):
        meters = codex_meters(config, environ, at, max_age=0)
        ranked = choose_executors(config, environ, at, brief_mode("Mode: " + args.mode), args.size, meters, cost_samples(environ))
        if not any(item["fits"] is True for item in ranked):
            ended_plans = _plan_ended_map(environ, at)
            for name in ladder:
                provider = config.get("providers", {}).get(name)
                if name in ended_plans or not provider or not is_login_provider(provider):
                    continue  # a credit frees a window, never a plan that has ended
                spend = credit_to_spend(meters.get(name), at, True)
                if spend is None:
                    continue
                hint = f"keryx.py budget --spend-credit {name}"
                try:
                    repository = main_worktree().name
                except Exception:
                    repository = ""  # outside a checkout: the default scope only
                if os.environ.get("KERYX_EXECUTOR"):
                    print(f"{name}: a reset credit expiring {spend['expiresAt']} would free it — {hint}",
                          file=sys.stderr)
                    continue
                if _grant_lookup(environ, "reset-credits", repository) != "allow":
                    print(f"{name}: a reset credit expiring {spend['expiresAt']} would free it — {hint}",
                          file=sys.stderr)
                    continue
                home = codex_login_home(provider, environ)
                with _locked_file(config_path(environ).parent / "credits"):
                    fresh = read_codex_meter(home, environ)
                    if fresh is None:
                        fresh = meters.get(name)  # the re-read failed: go on with the reading we have
                    spend = credit_to_spend(fresh, at, True)
                    outcome = _spend_credit(name, provider, spend, environ) if spend is not None else None
                    if spend is not None and outcome is None:
                        print(f"{name}: reset credit not spent (the call failed)", file=sys.stderr)
                    elif outcome is not None:
                        print(f"spent a reset credit on {name} (expired {spend['expiresAt']} otherwise): {outcome}",
                              file=sys.stderr)
                        fresh = read_codex_meter(home, environ)
                    if spend is None or outcome is not None:
                        meters[name] = fresh
                        _cache_meter(name, provider, fresh, environ)
                if spend is None or outcome is not None:
                    ranked = choose_executors(config, environ, at, brief_mode("Mode: " + args.mode), args.size, meters,
                                              cost_samples(environ))
                    break
        kept = {item["name"] for item in ranked}
        limited = limited_runners(environ, at)
        for name in ladder:
            if name not in kept and name in limited:
                print(_left_out_line(name, limited[name], environ, at), file=sys.stderr)
        for name in ladder:
            meter = meters.get(name)
            if name in kept or not isinstance(meter, dict):
                continue
            limit = limit_from_meter(meter)
            if limit is not None:
                print(f"{name}: out — {limit['kind']} window used up until {limit['resetsAt']}", file=sys.stderr)
            elif meter.get("reached"):
                print(f"{name}: out — blocked ({meter['reached']})", file=sys.stderr)
        for item in ranked:
            print(item["reason"], file=sys.stderr)
        names = _trial_executor_order([item["name"] for item in ranked], config, args, at)
        print("\n".join(names) if names else "inline")
        return 0
    limited = limited_runners(environ, at)
    for name in ladder:
        if name in limited:
            print(_left_out_line(name, limited[name], environ, at), file=sys.stderr)
    available = available_ladder(ladder, environ, at)
    names = _trial_executor_order(available, config, args, at)
    print("\n".join(names) if names else "inline")
    return 0


def cmd_budget(args) -> int:
    """Print each executor's plan and remaining quota from fresh meter readings."""
    environ = dict(os.environ)
    config = load_config(environ)
    if getattr(args, "spend_credit", None):
        return _spend_credit_by_hand(args.spend_credit, config, environ)
    meters = codex_meters(config, environ, dt.datetime.now(dt.timezone.utc), max_age=0)
    at = dt.datetime.now(dt.timezone.utc)
    entries = [executor_left(name, config, environ, at, meters) for name in ordered_ladder(config, at)]
    for entry in entries:
        meter = meters.get(entry["name"])
        if isinstance(meter, dict):
            live = []
            for c in meter.get("credits") or []:
                if isinstance(c, dict) and c.get("status") == "available":
                    expires = _parse_stamp(c.get("expiresAt"))
                    if expires is not None and expires > _as_utc(at):
                        live.append((expires, c["expiresAt"]))
            entry["credits"] = len(live)
            entry["creditExpires"] = min(live)[1] if live else None
        else:
            entry["credits"], entry["creditExpires"] = None, None
    samples = cost_samples(environ)
    for entry in entries:
        entry["cost"] = cost_estimate(samples, entry["name"], "IMPLEMENT", "M")
    if args.json:
        print(json.dumps(entries, indent=2))
        return 0
    print("name  plan  left  until  source  implement-M  credits")
    for entry in entries:
        left = f"{entry['left']}%" if entry["left"] is not None else "-"
        plan = entry["plan"] if entry["plan"] is not None else "-"
        cost = entry["cost"]
        shown = f"≈{cost['median']}% (p80 {cost['p80']}%, n={cost['n']})" if cost else "-"
        credits = "-" if entry["credits"] is None else (
            f"{entry['credits']}" + (f" (soonest {entry['creditExpires']})" if entry["creditExpires"] else ""))
        print(f"{entry['name']}  {plan}  {left}  {entry['until'] or '-'}  {entry['source']}  {shown}  {credits}")
    return 0


def _spend_credit_by_hand(name: str, config: dict, environ: dict) -> int:
    """`budget --spend-credit NAME`: the owner asked, so spend the soonest-expiring available credit."""
    _refuse_executor()
    provider = config.get("providers", {}).get(name)
    if not provider or not is_login_provider(provider):
        raise LoopError(f"{name!r} is not a ChatGPT login provider; only a login has reset credits")
    at = dt.datetime.now(dt.timezone.utc)
    meter = read_codex_meter(codex_login_home(provider, environ), environ)
    credit = _soonest_credit(meter, at)
    if credit is None:
        raise LoopError(f"{name} has no available reset credit")
    outcome = _spend_credit(name, provider, credit, environ)
    if outcome is None:
        raise LoopError(f"{name}: reset credit not spent (the call failed)")
    print(f"spent a reset credit on {name}: {outcome}")
    return 0


def cmd_models(args) -> int:
    if args.runner == "glm":
        print(f"{DEFAULT_GLM_MODEL} / sonnet -> {GLM_ENV['ANTHROPIC_DEFAULT_OPUS_MODEL']}, "
              f"haiku -> {GLM_ENV['ANTHROPIC_DEFAULT_HAIKU_MODEL']} (GLM Coding Plan)")
        return 0
    if args.runner == "cli":
        return subprocess.run(["agent", "models"], env=cli_env(dict(os.environ))).returncode
    for m in call("GET", "/v1/models").get("items", []):
        variants = ", ".join(v.get("displayName", "") for v in m.get("variants", []) or [])
        print(f"{m['id']:<40} {m.get('displayName', '')}" + (f"  [{variants}]" if variants else ""))
    return 0


def _handover_commit(d: Path, agent: dict) -> str:
    """Where a replacement executor starts: the failed one's head when it committed, else the base.
    The branch survives its worktree being removed; if neither exists there is nothing to name."""
    base = agent["baseSha"]
    head = ""
    if agent_is_local(agent):
        if agent.get("workspace") and Path(agent["workspace"]).is_dir():
            head = git("rev-parse", "HEAD", cwd=agent["workspace"], check=False)
        if not head:
            head = git("rev-parse", "--verify", "--quiet", f"refs/heads/{agent['branch']}", check=False)
        if not head:
            raise LoopError(f"neither the worktree {agent.get('workspace')} nor branch {agent['branch']!r} "
                            "exists; no handover commit to start the next executor from")
    elif (d / "head.txt").exists():
        head = (d / "head.txt").read_text().strip()
    ahead = git("rev-list", "--count", f"{base}..{head}", check=False) if head else ""
    return head if head and ahead.strip().isdigit() and int(ahead) > 0 else base


def _switch_plan(d: Path, slug: str, runner: str, escalate: bool = False) -> dict:
    """Read-only check of a re-create on an existing loop: may the loop change hands, and where would
    the next executor start? A live round keeps the existing error instead; --escalate also allows
    taking over a FINISHED round. Nothing is archived until every step of the new create has
    succeeded (see _archive_switch)."""
    agent = load_agent(d)
    r = current_round(d)
    run = json.loads((r / "run.json").read_text()) if (r / "run.json").exists() else {}
    status = run.get("status")
    if not (can_switch(status) or (escalate and status == "FINISHED")):
        raise LoopError(f"{slug} already has an implementer; use `followup`, or pick a new slug")
    return {"start": _handover_commit(d, agent), "baseSha": agent["baseSha"], "baseRef": agent.get("baseRef"),
            "old": agent.get("runner", "cli"), "round": r.name, "status": status,
            "workspace": agent.get("workspace"),
            "verb": "switch" if can_switch(status) else "escalate"}


def _archive_switch(d: Path, plan: dict, runner: str) -> None:
    """Now that nothing else can fail: archive agent.json and log the handover."""
    (d / "agent.json").rename(d / f"agent.{plan['round']}.json")
    append_log(d, "dispatch", f"{plan['verb']} executor {plan['old']} -> {runner} after {plan['status']}",
               "the executor failed; the next executor takes over the same slug",
               f"agent.json -> agent.{plan['round']}.json, rounds continue, worktree from {plan['start'][:12]}",
               plan["verb"] + "ed")


def _reuse_worktree(wt: Path, branch: str, start: str) -> None:
    """A worktree on `branch` at `start` for a replacement executor (the runner may be the same one):
    reuse the existing worktree when it is clean, and never reset away commits `start` does not contain."""
    ref = f"refs/heads/{branch}"
    has_branch = bool(git("rev-parse", "--verify", "--quiet", ref, check=False))
    if has_branch:
        head = git("rev-parse", ref)
        kept = subprocess.run(["git", "merge-base", "--is-ancestor", ref, start], capture_output=True)
        if kept.returncode != 0:
            raise LoopError(f"{branch} is at {head[:12]}, which the new start {start[:12]} does not contain; "
                            "moving the branch would drop the executor's commits")
    if wt.is_dir():
        if git("status", "--porcelain", cwd=wt):
            raise LoopError(f"{wt} has uncommitted changes; commit or discard them before switching executors")
        git("checkout", "--quiet", branch, cwd=wt)
        git("reset", "--hard", start, cwd=wt)
    elif has_branch:
        git("worktree", "add", str(wt), branch)
        git("reset", "--hard", start, cwd=wt)
    else:
        git("worktree", "add", "-b", branch, str(wt), start)


def _dirty_count(wt: Path) -> int | None:
    """Changed, new and deleted files, not ignored ones; None when git cannot say. Status must not refresh the
    real index."""
    if not wt.is_dir():
        return 0
    env = dict(os.environ)
    env.pop("GIT_INDEX_FILE", None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    out = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=wt, env=env, capture_output=True, text=True)
    if out.returncode != 0:
        return None
    return sum(1 for line in out.stdout.splitlines() if line.strip())


def _uncommitted_patch(old: Path) -> bytes:
    """A binary diff of `old`'s uncommitted files against its own head, built in a temporary index: against any other
    commit it would also undo what that commit has and `old` has not. The worktree's own index and branch are not
    the ones written, so they stay as they are. Git's settings for people (colours, prefixes) do not shape it."""
    with tempfile.TemporaryDirectory(prefix="keryx-index-") as folder:
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(Path(folder) / "index")

        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["git", *args], cwd=old, env=env, capture_output=True)
        if run("read-tree", "HEAD").returncode != 0 or run("add", "-A").returncode != 0:
            return b""
        tree = run("write-tree")
        if tree.returncode != 0:
            return b""
        diff = run("diff-tree", "-p", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv",
                   "--no-color", "--src-prefix=a/", "--dst-prefix=b/", "HEAD", tree.stdout.decode().strip())
        return diff.stdout if diff.returncode == 0 else b""


def _apply_patch(new: Path, patch: bytes) -> bool:
    """All of the patch or none of it, byte for byte whatever git's whitespace settings are."""
    if not patch.strip():
        return False
    env = dict(os.environ)
    env.pop("GIT_INDEX_FILE", None)
    applied = subprocess.run(["git", "-c", "apply.ignoreWhitespace=no", "apply", "--binary", "--whitespace=nowarn"],
                             cwd=new, env=env, input=patch, capture_output=True)
    return applied.returncode == 0


def _carry_switch(d: Path, plan: dict, new_wt: Path) -> None:
    """After ERROR or EXPIRED, copy uncommitted files onto a different worktree. The old worktree,
    its index and its branch stay as they were. A patch that does not apply still leaves the switch
    in place and says where the files are. CANCELLED and STALLED carry nothing."""
    old_raw = plan.get("workspace")
    if not isinstance(old_raw, str) or not old_raw:
        return
    old = Path(old_raw)
    try:
        different = old.resolve() != new_wt.resolve()
    except OSError:
        different = str(old) != str(new_wt)
    if not different or not old.is_dir():
        return
    status = plan.get("status")
    count = _dirty_count(old)
    if count is None:
        print(f"could not read the state of {old_raw}: look there for uncommitted files before you go on")
        return
    if status in ("CANCELLED", "STALLED"):
        if count:
            print(f"{count} uncommitted files stay in {old_raw}")
        return
    if status not in ("ERROR", "EXPIRED") or count == 0:
        return
    try:
        ok = _apply_patch(new_wt, _uncommitted_patch(old))
    except OSError:
        ok = False
    if ok:
        print(f"carried   {count} uncommitted files")
        append_log(d, "dispatch", f"carried {count} uncommitted files",
                   "a failed round's uncommitted work goes with the next executor", old_raw, "carried")
    else:
        print(f"the patch did not apply; {count} uncommitted files stay in {old_raw}")
        append_log(d, "dispatch", f"{count} uncommitted files stay in {old_raw}",
                   "the patch did not apply", old_raw, "stayed")


def keep_main_worktree_settings() -> None:
    """Under extensions.worktreeConfig git applies core.bare and core.worktree from the shared config to every
    worktree, so a bare repository's worktrees stop being work trees and a submodule's linked worktree reports
    the submodule's git dir as its top level. Both settings belong to the main worktree alone: they move into
    its config.worktree, as git's own worktree machinery does for a bare repository (git-worktree(1),
    CONFIGURATION FILE). Idempotent, so a repository an older keryx left broken is repaired by the next round."""
    shared = common_dir() / "config"
    own = common_dir() / "config.worktree"
    if git("config", "--type=bool", "--file", str(shared), "--get", "core.bare", check=False) == "true":
        git("config", "--file", str(own), "core.bare", "true")
        git("config", "--file", str(shared), "--unset", "core.bare")
    worktree = git("config", "--file", str(shared), "--get", "core.worktree", check=False)
    if worktree:
        git("config", "--file", str(own), "core.worktree", worktree)
        git("config", "--file", str(shared), "--unset", "core.worktree")


def block_pushes(wt: Path) -> None:
    """A subagent's worktree cannot push: a per-worktree push URL for origin (even before that remote
    exists) and every configured remote, under extensions.worktreeConfig — never the main worktree's
    or the shared config."""
    if not git("config", "--get", "extensions.worktreeConfig", check=False):
        git("config", "extensions.worktreeConfig", "true")
    keep_main_worktree_settings()
    for name in ["origin"] + [r for r in git("remote").split() if r != "origin"]:
        git("config", "--worktree", f"remote.{name}.pushurl", "https://push-disabled.invalid/keryx", cwd=wt)


def _refuse_subagent(agent: dict) -> None:
    """`wait` and `cancel` have no process to act on: a subagent reports to the coordinator."""
    if agent.get("runner") == "subagent":
        raise LoopError("a Claude subagent reports to the coordinator; there is nothing to wait for")


def agent_is_local(agent: dict) -> bool:
    """A round this machine runs in a worktree: a built-in local runner, or a declared provider (whose
    agent.json carries a runnerKind). Rounds from before providers have no runnerKind and resolve by name."""
    return agent.get("runner") in LOCAL_RUNNERS or agent.get("runnerKind") in PROVIDER_RUNNERS


def cmd_create(args) -> int:
    environ = dict(os.environ)
    runner, provider = _resolve_runner(args.runner, environ)
    config = load_config(environ)
    _refuse_busy_runner(config, runner, environ, getattr(args, "ignore_limit", False))
    d = slug_dir(args.slug, must_exist=False)
    switch = _switch_plan(d, args.slug, runner, args.escalate) if (d / "agent.json").exists() else None
    if switch:
        # A handover keeps the loop's base and ignores --ref entirely: it does not even resolve it.
        start, base_sha = switch["start"], switch["baseSha"]
        if runner == "cloud" and start != base_sha:
            raise LoopError(f"the cloud runner clones from GitHub and cannot start from {start[:12]}, which "
                            "exists only on this machine; switch to a local rung (cli, glm or subagent) instead")
    else:
        start = base_sha = pin_base(args.ref)
    if runner in LOCAL_RUNNERS or provider is not None:
        if args.param or args.image:
            raise LoopError("--param and --image are cloud-runner options")
        glm = runner == "glm"
        sub = runner == "subagent"
        vibe = provider is not None and provider.get("runner") == "vibe"
        model = args.model or (provider["model"] if provider else
                               "sonnet" if sub else DEFAULT_GLM_MODEL if glm else DEFAULT_CLI_MODEL)
        read_prompt(args.prompt_file)
        wt = worktree_path(args.slug, runner)
        branch = f"{WORKTREE_PREFIX.get(runner, runner)}/{args.slug}"
        if args.dry_run:
            shown = (f"keryx:executor with worktree {wt}" if sub
                     else glm_command(model, "<prompt>", None, args.mode, str(glm_config_dir(d) / "settings.json")) if glm
                     else vibe_command(model, "<prompt>", "<out-dir>", None, (provider or {}).get("effort")) if vibe
                     else codex_command(model, "<prompt>", None, args.mode, (provider or {}).get("effort")) if provider
                     else cli_command(model, str(wt), "<prompt>", None, args.mode))
            print(json.dumps({"runner": runner, "worktree": str(wt), "branch": branch, "base": start,
                              "model": model, "command": shown}, indent=2))
            return 0
        extra_env = parse_env(args.env)
        if glm:
            glm_env(dict(os.environ), "")  # no key, or a wrong endpoint: fail before a worktree exists
        login_home = None
        if vibe:
            if args.mode == "plan":
                raise LoopError("a Vibe provider has no plan mode: run the round in agent mode")
            _refuse_linked_vibe_home(_vibe_home_dir(d))  # before a worktree or agent.json exists
            _refuse_vibe_config_folder(wt, environ)  # a config folder around the worktree, likewise
            tool = vibe_sandboxed_tool(read_prompt(args.prompt_file))
            if tool is not None and not args.ignore_sandbox_tools:
                raise LoopError(_vibe_sandboxed_tool_refusal(tool, config, runner, environ))
            codex_key(provider, dict(os.environ))  # no key file: fail before a worktree exists
            seal_reason = vibe_seal_reason()
            if seal_reason is not None:
                raise LoopError("the Vibe runner seals its key file with the macOS sandbox, and it cannot be "
                                f"used here: {seal_reason}")
        elif provider and is_login_provider(provider):
            login_home = codex_login_check(runner, provider, dict(os.environ))  # no login: fail before a worktree
        elif provider:
            codex_key(provider, dict(os.environ))  # no key file: fail before a worktree exists
        ensure_ignored(wt.parent)  # .worktrees/ ignores itself before a worktree lands in it, as .keryx/ does
        if switch:
            _reuse_worktree(wt, branch, start)
        else:
            if wt.exists():
                raise LoopError(f"{wt} already exists")
            git("worktree", "add", "-b", branch, str(wt), start)
        if runner == "cli":
            write_cli_permissions(wt)
        if sub:
            block_pushes(wt)
        runs = state_root()
        if d.parent == runs:  # a run under .keryx/, whose folder ignores itself; a legacy run keeps its own
            ensure_ignored(runs.parent)
        if switch:
            # Everything that can fail has succeeded; only now does the loop change hands.
            _archive_switch(d, switch, runner)
            _carry_switch(d, switch, wt)
        if sub:
            agent = {"slug": args.slug, "runner": "subagent", "workspace": str(wt), "branch": branch,
                     "baseSha": base_sha, "baseRef": (switch or {}).get("baseRef", args.ref),
                     "model": model, "createdAt": now()}
            save_json(d / "agent.json", agent)
            r = new_round(d, args.prompt_file)
            save_json(r / "run.json", {"runner": "subagent", "status": "DISPATCHED", "startedAt": now()})
            append_log(d, "dispatch", f"run {r.name}: prepared a Claude subagent "
                                      f"(dispatch keryx:executor with worktree {wt})", "keryx create",
                       f"branch {branch}, base {start[:12]}", "DISPATCHED")
            print(f"run {r.name} prepared: dispatch keryx:executor with worktree {wt}\nbranch   {branch}")
            return 0
        agent = {"slug": args.slug, "runner": runner, "workspace": str(wt), "branch": branch, "baseSha": base_sha,
                 "baseRef": (switch or {}).get("baseRef", args.ref), "model": model, "sessionId": None,
                 "createdAt": now(), "env": extra_env,
                 "configDir": str(write_glm_config(d) if glm else
                                  login_home if login_home else
                                  write_vibe_home(d, {**provider, "model": model}) if vibe else
                                  write_codex_home(d, provider) if provider else write_cli_config(d))}
        if provider:
            agent["runnerKind"] = provider["runner"]
        if vibe:
            agent["ignoreSandboxTools"] = bool(args.ignore_sandbox_tools)
        save_json(d / "agent.json", agent)
        r = new_round(d, args.prompt_file)
        pid = cli_launch(d, r, agent, read_prompt(args.prompt_file), args.mode)
        _reserve_round(d, runner, read_prompt(args.prompt_file), environ)
        who = (f"{runner} (codex exec on {provider['model']} with the ChatGPT login in {login_home})" if login_home
               else f"{runner} (the Mistral Vibe CLI on {provider['model']})" if vibe
               else f"{runner} (codex exec on {provider['model']} at {provider['baseUrl']})" if provider
               else "GLM (Claude Code on the GLM Coding Plan)" if glm else "Cursor CLI")
        append_log(d, "dispatch", f"run {r.name}: started {who} ({args.mode} mode, model {model})", "keryx create",
                   f"pid {pid}, worktree {wt}, branch {branch}, base {start[:12]}", "RUNNING")
        print(f"run {r.name} started: pid {pid}\nworktree {wt}\nbranch   {branch}\nevents   {r / 'events.ndjson'}")
        return 0
    body: dict = {
        "prompt": prompt_payload(args.prompt_file, args.image),
        "repos": [{"url": normalize_repo_url(git("remote", "get-url", "origin")), "startingRef": start}],
        "workOnCurrentBranch": False,
        "autoCreatePR": False,
        "mode": args.mode,
        "name": f"keryx: {args.slug}"[:100],
    }
    if args.model:
        body["model"] = {"id": args.model}
        if args.param:
            body["model"]["params"] = parse_params(args.param)
    elif args.param:
        raise LoopError("--param needs --model")
    if args.dry_run:
        shown = json.loads(json.dumps(body))
        shown["prompt"]["text"] = shown["prompt"]["text"][:300] + "..."
        for img in shown["prompt"].get("images", []):
            img["data"] = f"<{len(img['data'])} base64 chars>"
        print(json.dumps(shown, indent=2))
        return 0
    resp = call("POST", "/v1/agents", body)
    agent, run = resp.get("agent", {}), resp.get("run", {})
    if not agent.get("id") or not run.get("id"):
        raise LoopError(f"unexpected create response: {json.dumps(resp)[:500]}")
    runs = state_root()
    if d.parent == runs:  # a run under .keryx/, whose folder ignores itself; a legacy run keeps its own
        ensure_ignored(runs.parent)
    if switch:
        _archive_switch(d, switch, runner)
    save_json(d / "agent.json", {
        "slug": args.slug, "runner": "cloud", "agentId": agent["id"], "url": agent.get("url"),
        "repo": body["repos"][0]["url"], "baseSha": base_sha,
        "baseRef": (switch or {}).get("baseRef", args.ref), "model": args.model,
        "modelParams": args.param, "createdAt": now(),
    })
    r = new_round(d, args.prompt_file)
    save_json(r / "run.json", run)
    append_log(d, "dispatch", f"run {r.name}: created cloud agent ({args.mode} mode, model {args.model or 'default'})",
               "keryx create", f"agent {agent['id']} run {run['id']} base {base_sha[:12]} {agent.get('url', '')}",
               str(run.get("status")))
    print(f"agent {agent['id']}  run {run['id']}  status {run.get('status')}\n{agent.get('url', '')}")
    return 0


def cmd_followup(args) -> int:
    environ = dict(os.environ)
    config = load_config(environ)
    d = slug_dir(args.slug)
    agent = load_agent(d)
    _refuse_busy_runner(config, str(agent.get("runner") or ""), environ, getattr(args, "ignore_limit", False))
    if agent.get("runner") == "subagent":
        # A subagent's fix round: the coordinator dispatches it; this script only opens the round.
        prev = current_round(d)
        prev_run = json.loads((prev / "run.json").read_text()) if (prev / "run.json").exists() else {}
        if prev_run.get("status") == "DISPATCHED":
            raise LoopError("mark the current round first")
        r = new_round(d, args.prompt_file)
        save_json(r / "run.json", {"runner": "subagent", "status": "DISPATCHED", "startedAt": now()})
        append_log(d, "dispatch", f"run {r.name}: prepared a Claude subagent follow-up "
                                  f"(dispatch keryx:executor with worktree {agent['workspace']})",
                   "keryx followup", f"round {r.name}, branch {agent['branch']}", "DISPATCHED")
        print(f"run {r.name} prepared: dispatch keryx:executor with worktree {agent['workspace']}")
        return 0
    if agent_is_local(agent):
        prev = current_round(d)
        if not (prev / "exit.code").exists() and pid_alive(json.loads((prev / "run.json").read_text())["pid"]):
            raise LoopError(f"run {prev.name} is still going; `wait` for it or `cancel` it first")
        if not agent.get("sessionId"):
            raise LoopError("no session id recorded yet; run `wait` on the previous run first")
        if agent.get("runnerKind") == "vibe":
            _refuse_vibe_followup(d, agent, args, config, environ)
        r = new_round(d, args.prompt_file)
        pid = cli_launch(d, r, agent, read_prompt(args.prompt_file), args.mode)
        _reserve_round(d, str(agent.get("runner") or ""), read_prompt(args.prompt_file), environ)
        append_log(d, "dispatch", f"run {r.name}: follow-up ({args.mode} mode)", "keryx followup",
                   f"pid {pid}, session {agent['sessionId']}", "RUNNING")
        print(f"run {r.name} started: pid {pid} (resuming session {agent['sessionId']})")
        return 0
    body = {"prompt": prompt_payload(args.prompt_file, []), "mode": args.mode}
    resp = call("POST", f"/v1/agents/{agent['agentId']}/runs", body)
    run = resp.get("run", resp)
    if not run.get("id"):
        raise LoopError(f"unexpected follow-up response: {json.dumps(resp)[:500]}")
    r = new_round(d, args.prompt_file)
    save_json(r / "run.json", run)
    append_log(d, "dispatch", f"run {r.name}: follow-up ({args.mode} mode)", "keryx followup",
               f"run {run['id']}", str(run.get("status")))
    print(f"run {r.name}: run {run['id']}  status {run.get('status')}")
    return 0


def _summarize(ev_type: str, payload) -> str | None:
    if not isinstance(payload, dict):
        return None
    if ev_type == "status":
        return f"status {payload.get('status')}"
    if ev_type == "tool_call" and payload.get("status") in (None, "started", "running"):
        args = json.dumps(payload.get("args", ""))[:140]
        return f"tool  {payload.get('name')} {args}"
    if ev_type == "error":
        return f"ERROR {payload.get('code')}: {payload.get('message')}"
    if ev_type == "result":
        return f"result {payload.get('status')} in {payload.get('durationMs')} ms"
    return None


def _wait_cli(d: Path, args) -> int:
    agent = load_agent(d)
    r = current_round(d)
    run = json.loads((r / "run.json").read_text())
    pid, events_path, exit_file = run["pid"], r / "events.ndjson", r / "exit.code"
    codex = agent.get("runnerKind") == "codex"
    vibe = agent.get("runnerKind") == "vibe"
    # Codex ends a turn with turn.completed or turn.failed where the CLIs send one `result` event; a
    # Vibe round has no result event at all — the process exits — so only the exit, the silence
    # clock and the timeout end it. A Vibe round prints a tool call only when it has ended, so a long
    # command looks like silence: silence counts against the limit of one tool call, not --stall.
    result_types = ("turn.completed", "turn.failed") if codex else () if vibe else ("result",)
    stall_after = max(args.stall, args.tool_timeout) if vibe else args.stall
    deadline = time.monotonic() + args.timeout
    offset = 0
    timed_out = is_stalled = lingered = stopped_own_sandbox = False
    stop_reason = ""
    needs_own_sandbox: tuple[str, str] | None = None  # (command, evidence) of a refused own sandbox
    seen: list[dict] = []
    in_flight: dict = {}  # call id -> (started, command)
    result_at = None
    while True:
        if events_path.exists():
            with events_path.open("rb") as fh:
                fh.seek(offset)
                chunk = fh.read()
            complete, _, _ = chunk.rpartition(b"\n")
            if complete:
                offset += len(complete) + 1
                for line in complete.decode("utf-8", "replace").splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    calls = tool_calls(event)
                    if calls or event.get("type") in result_types:
                        seen.append(event)
                    for action, call_id, command in calls:
                        if action == "start":
                            # Claude Code's events carry no timestamps: a call counts from when wait read it.
                            started = (event.get("timestamp_ms") or time.time() * 1000) / 1000
                            in_flight[call_id] = (started, command)
                        else:
                            in_flight.pop(call_id, None)
                    if event.get("type") in result_types:
                        result_at = time.time()
                    if vibe and needs_own_sandbox is None and not agent.get("ignoreSandboxTools"):
                        needs_own_sandbox = _vibe_nested_sandbox_hit(event)
                    summary = cli_summary(event)
                    if summary:
                        print(f"{now()} {summary}", flush=True)
        if exit_file.exists() or not pid_alive(pid):
            break  # a round that has already ended is never changed by the sandbox check: its exit decides
        if result_at is not None and time.time() - result_at >= args.result_grace:
            lingered, stop_reason = True, f"reported its result but did not exit within {args.result_grace}s"
        # Silence counts from the log's last write, so a wait started on a run that went quiet long ago sees it.
        silent = time.time() - events_path.stat().st_mtime if events_path.exists() else 0.0
        stuck = stuck_tool(in_flight, time.time(), args.tool_timeout) if result_at is None else None
        if not lingered and stuck:
            is_stalled, stop_reason = True, f"one tool call ran past {args.tool_timeout}s: {stuck}"
        elif not lingered and stalled(seen, silent, stall_after):
            is_stalled, stop_reason = True, f"silent {int(silent)}s with nothing in flight and no result"
        elif not lingered and time.monotonic() > deadline:
            timed_out, stop_reason = True, f"timed out after {args.timeout}s"
        if lingered or is_stalled or timed_out:
            (r / "processes.txt").write_text(process_snapshot(pid))
            kill_tree(pid)
            break
        if vibe and needs_own_sandbox is not None:
            # The round is still running and a tool's own sandbox was refused inside the round's.
            (r / "processes.txt").write_text(process_snapshot(pid))
            kill_tree(pid)
            stopped_own_sandbox = True
            break
        time.sleep(3)
    code = None
    if exit_file.exists():
        raw = exit_file.read_text().strip()
        code = int(raw) if raw.lstrip("-").isdigit() else None
    elif timed_out:
        code = -15
    events_all = read_events(events_path)
    # Killed with its whole process group (out of memory, a reboot), a round leaves no exit code: it has ended.
    died = code is None and not (lingered or is_stalled or stopped_own_sandbox or exit_file.exists())
    if lingered or (died and result_at is not None):  # it finished; only its exit was missing
        last = next((e for e in reversed(events_all) if e.get("type") in result_types), {})
        code = (0 if last.get("type") != "turn.failed" and not last.get("is_error") else 1) if codex \
            else (0 if not last.get("is_error") else 1)
    # A round `cancel` or an earlier wait stopped stays stopped, unless it had finished after all.
    stopped = json.loads((r / "run.json").read_text())
    outcome = (vibe_outcome(events_all, code, _read_vibe_export(r)) if vibe
               else codex_outcome(events_all, code) if codex else cli_outcome(events_all, code))
    if died and outcome["status"] == "RUNNING":
        outcome["status"] = "ERROR"
    if stopped.get("stopRequested"):
        stopped["status"] = "CANCELLED"
    if stopped.get("status") in ("CANCELLED", "STALLED") and outcome["status"] != "FINISHED":
        outcome["status"] = stopped["status"]
    if timed_out:
        outcome["status"] = "CANCELLED"
    if is_stalled:
        outcome["status"] = "STALLED"
    if stopped_own_sandbox:
        outcome["status"] = "ERROR"
        outcome["result"] = (f"`{needs_own_sandbox[0]}` applies its own macOS sandbox, which cannot "
                             f"start inside a Vibe round\n\n{needs_own_sandbox[1]}")
    if outcome["session_id"] and outcome["session_id"] != agent.get("sessionId"):
        agent["sessionId"] = outcome["session_id"]
        save_json(d / "agent.json", agent)
    run.update({"status": outcome["status"], "exit": outcome["exit"], "durationMs": outcome["durationMs"],
                "sessionId": outcome["session_id"], "endedAt": now()})
    if stopped_own_sandbox:
        run["needsOwnSandbox"] = {"command": needs_own_sandbox[0], "evidence": needs_own_sandbox[1]}
    (r / "result.md").write_text(outcome["result"])
    limit = round_usage_limit(r) if outcome["status"] == "ERROR" else None
    if limit:
        run["usageLimit"] = limit
    save_json(r / "run.json", run)
    _record_round_cost(d, agent, r, run, events_all, dict(os.environ))
    _release_round(d, agent, dict(os.environ))
    head = git("rev-parse", "HEAD", cwd=agent["workspace"])
    dirty = git("status", "--porcelain", cwd=agent["workspace"])
    print(f"branch {agent['branch']} at {head}" + ("  (UNCOMMITTED changes in the worktree)" if dirty else ""))
    denied = [d for e in events_all if e.get("type") == "result" for d in e.get("permission_denials") or []]
    if denied:  # Claude Code lists the calls its deny rules refused
        print(f"{len(denied)} tool call(s) refused by the deny rules: "
              + ", ".join(str(x.get("tool_name", "?")) for x in denied[:10]))
    stderr = (r / "stderr.log").read_text(errors="replace").strip() if (r / "stderr.log").exists() else ""
    if stderr:
        print("stderr: " + stderr[-800:])
    why = (f"{stop_reason}; stopped with everything it started (processes.txt)" if stop_reason
           else "the CLI process was killed and left no exit code" if died else "the CLI process ended")
    append_log(d, "dispatch", f"run {r.name}: ended", why, f"exit {outcome['exit']}, {r / 'result.md'}",
               f"{outcome['status']} in {outcome['durationMs']} ms")
    print(f"run {r.name} {outcome['status']} (exit {outcome['exit']}); result saved to {r / 'result.md'}")
    if stopped_own_sandbox:
        try:
            next_rung = _vibe_next_rung(load_config(dict(os.environ)), str(agent.get("runner") or ""),
                                        dict(os.environ))
        except (OSError, LoopError):
            next_rung = "inline"
        append_log(d, "dispatch", f"run {r.name}: stopped, a tool needs its own sandbox",
                   f"`{needs_own_sandbox[0]}` applies its own macOS sandbox, which cannot start inside "
                   "a Vibe round", f"{r / 'events.ndjson'}", "ERROR")
        print(f"NEEDS_OWN_SANDBOX  {needs_own_sandbox[0]}: {needs_own_sandbox[1][:200]}; "
              f"next rung: {next_rung}")
        return 2
    if is_stalled:
        print("the executor stopped talking without a final report; its commits are on the branch above: "
              "fetch and check them, and follow up for anything missing")
        return 4
    return 0 if outcome["status"] == "FINISHED" else (3 if timed_out else 2)


def _round_ended_at(r: Path, seen_alive: bool) -> dt.datetime:
    """When a local round ended: its exit code's time. One that was killed without: now when this wait still saw
    it alive, else its last event."""
    for name in ("exit.code",) if seen_alive else ("exit.code", "events.ndjson"):
        with contextlib.suppress(OSError):
            return dt.datetime.fromtimestamp((r / name).stat().st_mtime, dt.timezone.utc)
    return dt.datetime.now(dt.timezone.utc)


def _cloud_ended_at(run: dict) -> dt.datetime | None:
    """When a cloud run ended: the API gives its creation and its wall-clock duration. None when it does not."""
    try:
        made = dt.datetime.fromisoformat(run["createdAt"].replace("Z", "+00:00"))
        return _as_utc(made + dt.timedelta(milliseconds=run["durationMs"]))
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return None


def _print_next_create(d: Path, r: Path, runner: str, environ: dict, at: dt.datetime, first: str = "") -> None:
    """The next command after an ERROR. Nothing when that rung is the coordinator."""
    try:
        nxt = _executor_after(ordered_ladder(load_config(environ), at), runner, environ, at)
    except (LoopError, OSError, ValueError):
        return
    if nxt == "inline":
        return
    try:
        slug = load_agent(d).get("slug") or d.name
    except (OSError, ValueError):
        slug = d.name
    print(f"next      {first}keryx.py create --slug {slug} --runner {nxt} --prompt-file {shlex.quote(str(r / 'prompt.md'))}")


def _wait_local(d: Path, args) -> int:
    retries = max(0, args.rate_retries)
    while True:
        initial_run = json.loads((current_round(d) / "run.json").read_text())
        was_running = initial_run.get("status") == "RUNNING"
        seen_alive = was_running and pid_alive(initial_run["pid"])
        code = _wait_cli(d, args)
        r = current_round(d)
        run = json.loads((r / "run.json").read_text())
        limit = run.get("usageLimit")
        environ = dict(os.environ)
        at = dt.datetime.now(dt.timezone.utc)
        runner = str(run.get("runner") or load_agent(d).get("runner") or "")
        failed_now = was_running and run.get("status") == "ERROR"
        if run.get("status") == "ERROR":
            _retire_ended_plan(environ, runner, _round_ended_at(r, seen_alive))
        if not (failed_now and isinstance(limit, dict) and limit.get("kind") == "rate" and retries > 0
                and runner not in _plan_ended_map(environ, at)):
            if isinstance(limit, dict):
                report_usage_limit(d, r, limit)
            if run.get("status") == "ERROR" and runner:
                _print_next_create(d, r, runner, environ, at)
            if code == 0 and run.get("status") == "FINISHED" and not args.no_check:
                mechanical_check(d, args.slug)
            return code
        next_name = f"{len(rounds(d)) + 1:02d}"
        wait = args.rate_wait * 2 ** (args.rate_retries - retries)
        print(f"RATE_LIMIT  rate limit; retrying as run {next_name} in {wait}s")
        append_log(d, "dispatch", f"run {r.name}: rate limit; retrying as run {next_name}",
                   "a rate limit clears within minutes, so the same brief is tried again",
                   f"{r / 'result.md'}", "retry")
        retries -= 1
        if wait:
            time.sleep(wait)
        prompt_path = r / "prompt.md"
        prompt = prompt_path.read_text()
        next_round = new_round(d, str(prompt_path))
        cli_launch(d, next_round, load_agent(d), prompt, run.get("mode") or "agent")


def cmd_wait(args) -> int:
    if args.rate_wait < 0 or args.rate_retries < 0:
        raise LoopError("--rate-wait and --rate-retries must be zero or more")
    d = slug_dir(args.slug)
    agent = load_agent(d)
    _refuse_subagent(agent)
    if agent_is_local(agent):
        return _wait_local(d, args)
    r = current_round(d)
    run = json.loads((r / "run.json").read_text())
    run_id, agent_id = run["id"], agent["agentId"]
    was_running = run.get("status") not in TERMINAL_RUN_STATES
    deadline = time.monotonic() + args.timeout
    last_id = None
    final = None
    with (r / "events.ndjson").open("a") as events:
        while time.monotonic() < deadline and final is None:
            headers = {"Last-Event-ID": last_id} if last_id else None
            try:
                with _request("GET", f"/v1/agents/{agent_id}/runs/{run_id}/stream",
                              accept="text/event-stream", extra_headers=headers, timeout=180) as resp:
                    lines = (raw.decode("utf-8", "replace") for raw in resp)
                    for ev_id, ev_type, payload in parse_sse(lines):
                        last_id = ev_id or last_id
                        if ev_type == "heartbeat":
                            continue
                        events.write(json.dumps({"id": ev_id, "type": ev_type, "data": payload}) + "\n")
                        events.flush()
                        line = _summarize(ev_type, payload)
                        if line:
                            print(f"{now()} {line}", flush=True)
                        if ev_type in ("result", "done"):
                            final = payload if ev_type == "result" else (final or {})
                            break
            except urllib.error.HTTPError as exc:
                if exc.code == 410:
                    print(f"{now()} stream expired; polling the run instead", flush=True)
                elif exc.code == 400 and last_id:
                    print(f"{now()} stream refused Last-Event-ID; reconnecting from the start", flush=True)
                    last_id = None
                else:
                    raise LoopError(f"stream -> HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:500]}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                print(f"{now()} stream dropped ({exc.__class__.__name__}); checking run state", flush=True)
            state = call("GET", f"/v1/agents/{agent_id}/runs/{run_id}")
            if state.get("status") in TERMINAL_RUN_STATES:
                final = final or {}
                break
            if final is None:
                time.sleep(15)
    if final is None:
        append_log(d, "dispatch", f"run {r.name}: wait timed out after {args.timeout}s", "no terminal run state yet",
                   f"run {run_id}", "open")
        print(f"timed out after {args.timeout}s; run {run_id} may still be going (`status`, `cancel`)")
        return 3
    run = call("GET", f"/v1/agents/{agent_id}/runs/{run_id}")
    save_json(r / "run.json", run)
    (r / "result.md").write_text(str(run.get("result") or (final.get("text") if isinstance(final, dict) else "") or ""))
    for b in (run.get("git") or {}).get("branches") or []:
        print(f"branch {b.get('branch')}  pr {b.get('prUrl') or '-'}  ({b.get('repoUrl')})")
    status = run.get("status")
    append_log(d, "dispatch", f"run {r.name}: run ended", "terminal run state",
               f"run {run_id}, {r / 'result.md'}", f"{status} in {run.get('durationMs')} ms")
    print(f"run {run_id} {status}; result saved to {r / 'result.md'}")
    if status == "ERROR":
        environ = dict(os.environ)
        at = dt.datetime.now(dt.timezone.utc)
        runner = str(agent.get("runner") or "cloud")
        ended = _cloud_ended_at(run) or (at if was_running else None)
        if ended:
            _retire_ended_plan(environ, runner, ended)
        pushed = (run.get("git") or {}).get("branches")  # `create` starts from the head that `fetch` records
        _print_next_create(d, r, runner, environ, at, f"keryx.py fetch --slug {args.slug} && " if pushed else "")
    return 0 if status == "FINISHED" else 2


def cmd_status(args) -> int:
    d = slug_dir(args.slug)
    agent = load_agent(d)
    if agent.get("runner") == "subagent":
        # No process of ours to watch; the agent record is what there is to see.
        print(json.dumps(agent, indent=2, sort_keys=True))
        return 0
    r = current_round(d)
    run = json.loads((r / "run.json").read_text())
    if agent_is_local(agent):
        alive = pid_alive(run["pid"]) and not (r / "exit.code").exists()
        if not alive and run.get("status") == "ERROR":
            limit = run.get("usageLimit") or round_usage_limit(r)
            if limit:
                if "usageLimit" not in run:
                    run["usageLimit"] = limit
                    save_json(r / "run.json", run)
                    report_usage_limit(d, r, limit)
                else:
                    when = (f"resets at {limit['resetsAt']}" if limit.get("resetsAt")
                            else f"resets in {limit['resetsIn']}")
                    ended = _plan_ended_map(dict(os.environ), dt.datetime.now(dt.timezone.utc)).get(agent["runner"])
                    print(f"USAGE_LIMIT  {limit['kind']} limit; {f'plan ended {ended}' if ended else when}")
        tail = [s for s in (cli_summary(e) for e in read_events(r / "events.ndjson")[-40:]) if s][-8:]
        print(json.dumps({"runner": agent["runner"], "round": r.name, "pid": run["pid"], "running": alive,
                          "status": "RUNNING" if alive else run.get("status"), "session": agent.get("sessionId"),
                          "workspace": agent["workspace"], "branch": agent["branch"],
                          "head": git("rev-parse", "HEAD", cwd=agent["workspace"]), "recent": tail}, indent=2))
        return 0
    meta = call("GET", f"/v1/agents/{agent['agentId']}")
    live = call("GET", f"/v1/agents/{agent['agentId']}/runs/{run['id']}")
    print(json.dumps({"agent": {k: meta.get(k) for k in ("id", "status", "url", "latestRunId")},
                      "round": r.name, "run": {k: live.get(k) for k in ("id", "status", "durationMs", "git")}}, indent=2))
    return 0


def branch_of(d: Path) -> str:
    agent = load_agent(d)
    for r in reversed(rounds(d)):
        run = json.loads((r / "run.json").read_text())
        for b in (run.get("git") or {}).get("branches") or []:
            url = (b.get("repoUrl") or agent["repo"]).rstrip("/").removesuffix(".git").lower()
            # The API's documentation shows it without the scheme.
            if b.get("branch") and url.split("://")[-1] == agent["repo"].lower().split("://")[-1]:
                return b["branch"]
    raise LoopError("the agent has not reported a branch yet (has a run finished?)")


def cmd_fetch(args) -> int:
    d = slug_dir(args.slug)
    agent = load_agent(d)
    if agent_is_local(agent):
        branch = agent["branch"]
        head = git("rev-parse", "HEAD", cwd=agent["workspace"])
        git("update-ref", f"refs/keryx/{args.slug}", head)
        dirty = git("status", "--porcelain", cwd=agent["workspace"])
        if dirty:
            print("WARN  the worktree has uncommitted changes; only commits are reviewed:\n" + dirty)
    else:
        branch = branch_of(d)
        if branch in ("main", "master") or not branch.startswith("cursor/"):
            print(f"WARN  agent branch is {branch!r}, not a cursor/* branch")
        git("fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/keryx/{args.slug}")
        head = git("rev-parse", f"refs/keryx/{args.slug}")
    (d / "head.txt").write_text(head + "\n")
    print(f"branch {branch}\nhead   {head}\nbase   {agent['baseSha']}\nref    refs/keryx/{args.slug}")
    print(git("diff", "--stat", f"{agent['baseSha']}...{head}"))
    append_log(d, "review", f"round {current_round(d).name}: read the implementer's head on {branch}",
               "review needs the implementer's head", f"refs/keryx/{args.slug} = {head}", "fetched")
    return 0


def resolve_head(d: Path, ref: str | None) -> str:
    """The commit to review: the given ref (a branch a subagent wrote, which `fetch` cannot read),
    else the head `fetch` recorded."""
    if ref:
        sha = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        if not sha:
            raise LoopError(f"cannot resolve {ref!r}")
        return sha
    head = (d / "head.txt").read_text().strip() if (d / "head.txt").exists() else ""
    if not head:
        raise LoopError("no head recorded for this slug: run `fetch` for an executor loop, or name the commit "
                        "with --head (review-brief, finish) or --ref (gates, locked)")
    return head


def cmd_gates(args) -> int:
    """Did the run touch a gate file (architecture, lint, dependency or CI configuration)? Those are
    the owner's call, not the executor's."""
    d = slug_dir(args.slug)
    base = load_agent(d)["baseSha"]
    head = resolve_head(d, args.ref)
    globs = list(DEFAULT_GATE_GLOBS)
    extra = inherited(d, "gates.txt")
    if extra.exists():
        globs += [ln.strip() for ln in extra.read_text().splitlines()
                  if ln.strip() and not ln.lstrip().startswith("#")]
    hits = gate_hits([p for p in git("diff", "--name-only", "--no-renames",
                                     f"{base}...{head}").splitlines() if p], globs)
    for p in hits:
        print(f"GATE  {p}")
    append_log(d, "review", f"round {current_round(d).name}: gate check",
               "a gate file is the owner's call, not the executor's",
               f"git diff --name-only {base[:12]}...{head[:12]}",
               f"{len(hits)} gate files changed" if hits else "no gate file changed")
    if hits:
        return 1
    print("ok    no gate file changed")
    return 0


def cmd_locked(args) -> int:
    """Check locked test blocks: <state>/locked/<n>.json = {"path": ..., "block": ...}."""
    d = slug_dir(args.slug)
    head = resolve_head(d, args.ref)
    specs = run_files(inherited(d, "locked"), "*.json")
    if not specs:
        print("no locked test blocks registered (write <state>/locked/NN.json)")
        return 1
    bad = 0
    for spec in specs:
        s = json.loads(spec.read_text())
        shown = subprocess.run(["git", "show", f"{head}:{s['path']}"], capture_output=True, text=True)
        if shown.returncode != 0:
            print(f"MISSING  {s['path']} does not exist at {head[:12]}  ({spec.name})")
            bad += 1
        elif locked_block_present(s["block"], shown.stdout):
            print(f"ok       {s['path']}  ({spec.name})")
        else:
            print(f"CHANGED  {s['path']}: locked block not found verbatim  ({spec.name})")
            bad += 1
    append_log(d, "review", f"round {current_round(d).name}: locked-test check", "locked tests are the acceptance criteria",
               f"head {head[:12]}", f"{len(specs) - bad}/{len(specs)} intact")
    return 1 if bad else 0


def _capture_stdout(fn, args) -> tuple[int, str]:
    """Run a command function and keep what it prints. Its log rows still go to the run."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(args)
    return code, buf.getvalue()


def _locked_check_line(d: Path, args) -> str:
    """`N/M intact`, plus any CHANGED or MISSING path, or `none registered` when no spec exists."""
    specs = [p for p in run_files(inherited(d, "locked"), "*.json") if p.is_file()]
    if not specs:
        return "none registered"
    _, text = _capture_stdout(cmd_locked, args)
    intact = 0
    bad: list[str] = []
    for line in text.splitlines():
        if line.startswith("ok"):
            intact += 1
        elif line.startswith("CHANGED"):
            path = line.split(None, 1)[1].split(": locked block", 1)[0].strip()
            bad.append(f"CHANGED {path}")
        elif line.startswith("MISSING"):
            path = line.split(None, 1)[1].split(" does not exist", 1)[0].strip()
            bad.append(f"MISSING {path}")
    summary = f"{intact}/{intact + len(bad)} intact"
    if bad:
        return f"{summary}, " + ", ".join(bad)
    return summary


def _gates_check_line(text: str) -> str:
    paths = [line.split(None, 1)[1].strip() for line in text.splitlines() if line.startswith("GATE")]
    if not paths:
        return "no gate file changed"
    return ", ".join(f"GATE {path}" for path in paths)


def _attribution_count(base: str, head: str, cwd: str | Path | None) -> int:
    """Commits in base..head whose message matches the trailer `scrub` strips."""
    raw = git("log", f"{base}..{head}", "--format=%B%x00", cwd=cwd)
    return sum(1 for message in raw.split("\0") if ATTRIBUTION_TRAILER.search(message))


def _trailer_line(count: int) -> str:
    if count == 0:
        return "none"
    noun = "commit" if count == 1 else "commits"
    return f"{count} {noun} with an attribution line — run keryx.py scrub"


def _worktree_line(workspace: str | None) -> str:
    """`n/a` when the round has no local worktree, else `clean` or the uncommitted path count."""
    if not workspace:
        return "n/a (no local worktree)"
    lines = [line for line in git("status", "--porcelain", cwd=workspace).splitlines() if line.strip()]
    if not lines:
        return "clean"
    return f"{len(lines)} uncommitted path(s) — only commits count; commit or discard before judging"


def _mechanical_check_text(d: Path, slug: str) -> str:
    agent = load_agent(d)
    base = agent.get("baseSha")
    if not isinstance(base, str) or not base:
        raise LoopError("this slug has no baseSha")
    rnd = current_round(d)
    status = json.loads((rnd / "run.json").read_text()).get("status", "")
    ns = argparse.Namespace(slug=slug, ref=None)
    _capture_stdout(cmd_fetch, ns)
    head = (d / "head.txt").read_text().strip()
    where = agent.get("workspace") if agent_is_local(agent) else None
    locked = _locked_check_line(d, ns)
    _, gates_out = _capture_stdout(cmd_gates, ns)
    trailers = _trailer_line(_attribution_count(base, head, where))
    short = git("diff", "--shortstat", f"{base}...{head}", cwd=where).strip()
    worktree = agent.get("workspace") or ""
    rows = [
        ("diff", short or "none"),
        ("locked", locked),
        ("gates", _gates_check_line(gates_out)),
        ("trailers", trailers),
        ("worktree", _worktree_line(where)),
        ("next", f"re-run the tests in {worktree}, then judge"),
    ]
    if agent.get("runnerKind") == "codex":
        models, _, tier = _served_summary(rnd)
        if not models:
            value = "not confirmed"
        elif models != [agent.get("model")]:
            value = f"MISMATCH requested {agent.get('model')}, served {', '.join(models)}"
        else:
            value = f"{models[0]} (tier {tier or 'unknown'})"
        rows.append(("served", value))
    width = max(len(label) for label, _ in rows)
    heading = f"CHECK  {slug} {rnd.name} {status}  head {head[:12]}  base {base[:12]}"
    body = "\n".join(f"  {label:<{width}}  {value}" for label, value in rows)
    return f"{heading}\n{body}"


def mechanical_check(d: Path, slug: str) -> None:
    """Print one CHECK block for a finished round: fetch, locked, gates, attribution, and uncommitted work.

    The coordinator reads this instead of typing those commands. Any failure is printed and swallowed,
    so the caller's exit code and the round's status stay as they were.
    """
    try:
        print(_mechanical_check_text(d, slug))
    except Exception as exc:
        print(f"CHECK skipped: {type(exc).__name__}: {exc}")


# The section a hotfix lane brief ends with: minutes, not the whole bar, because the lasting fix follows in its own
# run (review-brief --hotfix).
HOTFIX_REVIEW_SECTION = (
    "\n## Hotfix\n\n"
    "This change is a hotfix: production is being harmed now, and the lasting fix follows in its own run. Review the\n"
    "diff only, for what makes things worse: report P0 and P1 only (data loss, security, wrong results served, a broken\n"
    "feature or contract, a change that cannot be rolled back), and leave P2 and P3 to the follow-up. Answer Reach and\n"
    "Spec in one line each, and keep to a few minutes.\n"
)


def cmd_review_brief(args) -> int:
    """Write the fresh reviewer's brief as a file (the bar, the paths, where to write the findings) and
    print how to dispatch it; field run 10 retyped the prompt and lost half of it."""
    d = slug_dir(args.slug, must_exist=False)
    if args.base:
        base = resolve_head(d, args.base)
    elif (d / "agent.json").exists() and load_agent(d).get("baseSha"):
        base = load_agent(d)["baseSha"]
    else:
        raise LoopError("--base is needed: this slug has no executor loop")
    head = resolve_head(d, args.head)
    name = f"{base[:12]}..{head[:12]}"
    past = {path.name for path in run_files(d / "review", "*.findings.md")
            if ".security." not in path.name} if (d / "review").is_dir() else set()
    past.discard(f"{name}.findings.md")
    if len(past) >= 3 and not args.extra:
        raise LoopError(f"three review rounds already done for {args.slug}; "
                        "name why another is needed with --extra WHY")
    if len(past) >= 3 and args.extra:
        append_log(d, "ruling", f"Ruling: review round {len(past) + 1} — {args.extra}",
                   "a fourth review round needs the owner's reason", f"{len(past)} earlier rounds", "standing")
    rv = d / "review"
    runs = state_root()
    if d.parent == runs:  # a run under .keryx/, whose folder ignores itself; a legacy run keeps its own
        ensure_ignored(runs.parent)
    rv.mkdir(parents=True, exist_ok=True)
    diff_path = rv / f"{name}.diff"
    diff_path.write_text(f"{git('log', '--format=%h %s', f'{base}..{head}')}\n\n"
                         f"{git('diff', '--stat', base, head)}\n\n"
                         f"{git('diff', base, head)}\n")
    toplevel = git("rev-parse", "--show-toplevel")
    plan = inherited(d, "PLAN.md")
    task = (f"{plan} (it holds the acceptance check)" if plan.exists()
            else f"no plan file: take the commit messages (git log {base[:12]}..{head[:12]}) "
                 f"and the PR description as the task")
    rules_paths = [str(Path(toplevel) / entry) for entry in RULE_FILES if (Path(toplevel) / entry).exists()]
    rules = (f"- Architecture rules of this repository: {', '.join(rules_paths)}. "
             "A break of one of them is a defect too: cite the rule and what it lets go wrong."
             if rules_paths else "")
    # The reviewer reads code at the reviewed head: an executor's head lives in its own worktree, while the
    # repository's own checkout may still be at the base.
    checkout = f"- No checkout holds the head: read files with git show {head[:12]}:<path>, never from a working tree."
    where = None
    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            where = line[len("worktree "):]
        elif where and line.startswith("HEAD ") and line[5:] == head:
            checkout = f"- The head is checked out in {where}: read the surrounding code there."
            break
    template = (PROMPTS / "reviewer.md").read_text()

    def brief_text(findings: Path, security: str) -> str:
        return (template.replace("{{repo}}", toplevel).replace("{{base}}", base).replace("{{head}}", head)
                .replace("{{package}}", str(diff_path)).replace("{{task}}", task).replace("{{rules}}", rules)
                .replace("{{checkout}}", checkout).replace("{{findings}}", str(findings))
                .replace("{{security}}", security)
                + (HOTFIX_REVIEW_SECTION if args.hotfix else ""))

    brief = rv / f"{name}.brief.md"
    brief.write_text(brief_text(rv / f"{name}.findings.md", ""))
    print(f"package   {diff_path}")
    print(f"dispatch  model={'opus' if args.risk or args.hotfix else 'sonnet'}  "
          f"prompt=\"Read {brief} and follow it exactly.\"")
    paths = [brief]
    if args.risk:  # a risk list diff gets a second finder with its own security pass
        security_brief = rv / f"{name}.security.brief.md"
        security_brief.write_text(brief_text(rv / f"{name}.security.findings.md",
                                             (PROMPTS / "reviewer-security.md").read_text().strip()))
        print(f"dispatch  model=sonnet  prompt=\"Read {security_brief} and follow it exactly.\"")
        paths.append(security_brief)
    finders = f"{2 if args.risk else 1} finder{'s' if args.risk else ''}" + (" (hotfix)" if args.hotfix else "")
    append_log(d, "review", f"review brief for {name}",
               "the reviewer gets keryx's bar from a file, not from memory",
               " ".join(str(p) for p in paths), finders)
    return 0


# scrub and archive log their own rows under the finish phase; they are adapter bookkeeping, never the run's
# finish row (this also covers run logs written before this release).
ADAPTER_FINISH_ROWS = ("scrubbed assistant attribution", "archived the cloud agent")


def parsed_reviews(d: Path) -> list[tuple[Path, dict]]:
    """Every first finder's findings file in the run's review folder, parsed, oldest name first."""
    parsed = []
    if (d / "review").is_dir():
        for p in run_files(d / "review", "*.findings.md"):
            if not p.name.endswith(".security.findings.md"):
                parsed.append((p, review_findings(p.read_text())))
    return parsed


def covering_review(parsed: list[tuple[Path, dict]], final: str | None) -> tuple[Path, dict] | None:
    """The review that counts for `final`: among the well-formed ones whose reviewed head is an ancestor
    of it, the closest to it (ties: the file written last). Another line of history never counts."""
    if final is None:  # A snapshot has no target commit. Never ask git for ancestry on this path.
        return max((pair for pair in parsed if not pair[1]["problems"]),
                   key=lambda pair: (pair[0].stat().st_mtime_ns, pair[0].name), default=None)

    def is_ancestor(sha: str) -> bool:
        return subprocess.run(["git", "merge-base", "--is-ancestor", sha, final],
                              capture_output=True).returncode == 0

    covering = [(p, r) for p, r in parsed if r["head"] and is_ancestor(r["head"])]
    return min(covering,
               key=lambda pr: (int(git("rev-list", "--count", f"{pr[1]['head']}..{final}")),
                               -pr[0].stat().st_mtime),
               default=None)


def committed_report(final: str, slug: str) -> str | None:
    """The run report the change ships: the newest docs/keryx/<date>-<slug>.md committed at `final`
    (newest by name, so a later day's report for the same slug wins). --full-tree reads the pathspec
    from the tree's root, wherever the command runs from."""
    listed = [p for p in git("ls-tree", "-r", "--full-tree", "--name-only", final, "--", "docs/keryx").splitlines()
              if re.fullmatch(rf"docs/keryx/\d{{4}}-\d{{2}}-\d{{2}}-{re.escape(slug)}\.md", p)]
    return max(listed) if listed else None


def _report_checkout(head: str, into: str | None) -> Path:
    """The checkout a report ships from: the named one, the one holding the shipped head, or this one.

    This checkout wins when its own HEAD is the head. Otherwise a single other worktree on a branch
    at that commit is the place: a detached scratch copy is discarded and would take the report with
    it. With no branch, one detached worktree is the place. Two or more branch checkouts, or several
    detached ones and no branch, need --into; nothing is written.
    """
    current = Path(git("rev-parse", "--show-toplevel")).resolve()
    if into:
        if not Path(into).is_dir():
            raise LoopError(f"{into} does not exist")
        top = git("rev-parse", "--show-toplevel", cwd=into, check=False)
        common = git("rev-parse", "--git-common-dir", cwd=into, check=False)
        if not top or not common:
            raise LoopError(f"{into} is not a checkout of this repository")
        common_path = Path(common)
        common_path = common_path.resolve() if common_path.is_absolute() else (Path(into) / common_path).resolve()
        if common_path != common_dir():
            raise LoopError(f"{into} is not a checkout of this repository")
        return Path(top).resolve()
    if head == git("rev-parse", "HEAD"):
        return current
    # `branch` is printed after HEAD, so a record is only complete at the next worktree line.
    branches: list[Path] = []
    detached: list[Path] = []
    where: Path | None = None
    sha = ""
    on_branch = False

    def keep() -> None:
        if where is not None and sha == head and where != current:
            (branches if on_branch else detached).append(where)

    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            keep()
            where = Path(line[len("worktree "):]).resolve()
            sha = ""
            on_branch = False
        elif line.startswith("HEAD "):
            sha = line[5:]
        elif line.startswith("branch "):
            on_branch = True
    keep()
    if len(branches) == 1:
        return branches[0]
    if not branches and len(detached) == 1:
        return detached[0]
    if not branches and not detached:
        return current
    found = branches + detached
    listed = ", ".join(str(path) for path in found)
    raise LoopError(f"{len(found)} checkouts hold {head[:12]}: {listed}; pass --into <path>")


def cmd_report(args) -> int:
    """Draft the run report docs/keryx/<date>-<slug>.md from the run's own record. The proof comes
    first and a Now block (live, waiting on the owner, next) closes it; what only the coordinator
    knows stays as <!-- --> placeholders, which `finish` refuses until they are gone. The file is
    never overwritten once it exists."""
    d = slug_dir(args.slug, must_exist=False)
    log = d / "decisions.tsv"
    if not log.exists():
        raise LoopError(f"no run log at {log}")
    if args.head:
        final = git("rev-parse", "--verify", "--quiet", f"{args.head}^{{commit}}", check=False)
        if not final:
            raise LoopError(f"cannot resolve {args.head!r}")
    else:
        final = git("rev-parse", "HEAD")  # the branch that ships, where the report gets committed
    local_report = _read_repo_settings().get("report") == "local"
    report_path = d / "REPORT.md" if local_report else None
    top = _report_checkout(final, args.into)
    date = dt.date.today().isoformat()
    name = f"docs/keryx/{date}-{args.slug}.md"
    if local_report:
        if report_path.exists():
            raise LoopError(f"{report_path} already exists; the coordinator's prose is never overwritten")
    elif (top / name).exists():
        raise LoopError(f"{name} already exists; the coordinator's prose is never overwritten")
    def safe(c: list[str]) -> bool:
        return not any(looks_secret(c[i]) for i in (2, 3, 5))

    rows = read_log_rows(d)
    left_out = sum(1 for _, c in rows if not safe(c))
    keep = {n for n, c in rows if safe(c)}  # a credential-looking row is left out, numbered or not
    rulings = [(n, c) for n, c in standing_rulings(rows) if n in keep]
    deferred = deferred_rows([(n, c) for n, c in rows if n in keep])
    followups = standing_followups([(n, c) for n, c in rows if n in keep], standing_rulings(rows))
    review = covering_review(parsed_reviews(d), final)
    plan = (d / "PLAN.md").read_text() if (d / "PLAN.md").exists() else ""

    def committed(text: str) -> str:
        """The report is committed, often to a public repository: nothing it copies names a local path."""
        # this checkout first (a bare repository's worktree lies outside its main folder), then the main one
        return strip_local_paths(text, list(dict.fromkeys((top, main_worktree()))), Path.home())

    title = next((re.sub(r"^#{1,6}\s+", "", line).strip() for line in plan.splitlines() if line.strip()),
                 args.slug)
    if looks_secret(title):
        title, left_out = args.slug, left_out + 1
    else:
        title = committed(title)
    # The whole Acceptance check section, up to the next heading, with its edge blank lines gone and its
    # indentation kept (nested bullets and indented code come out as they went in, one common indent less).
    check, inside = [], False
    for line in plan.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line.strip() == "## Acceptance check"
        elif inside:
            check.append(line.rstrip())
    while check and not check[0]:
        check.pop(0)
    while check and not check[-1]:
        check.pop()
    check = textwrap.dedent("\n".join(check)).splitlines()
    if any(looks_secret(line) for line in check):
        check, left_out = [], left_out + 1
    if left_out:
        print("a row of the log was left out of the report: it looks like a credential", file=sys.stderr)
    if len(check) == 1:
        proof = f"- Acceptance check: {committed(check[0])}\n"
    elif check:
        proof = "- Acceptance check:\n" + "".join(f"  {committed(line)}\n" if line else "\n" for line in check)
    else:
        proof = "- Acceptance check: <!-- the check, failing on the base and passing now -->\n"
    qa = qa_file(d)
    counts = review[1]["counts"] if review is not None else None
    second_finder = ""
    if review is not None:
        stem = review[0].name.removesuffix(".findings.md")
        second = review[0].with_name(f"{stem}.security.findings.md")
        if review[0].with_name(f"{stem}.security.brief.md").exists() and second.exists():
            c2 = review_findings(second.read_text())["counts"]
            second_finder = (f"- Second finder: `{repo_relative(second)}`: "
                             f"P0 {c2['P0']} · P1 {c2['P1']} · P2 {c2['P2']} · P3 {c2['P3']}\n")
    folders = run_folders(d)
    counted = [folder_rounds(f) for f in folders]
    total, fixes = sum(n for n, _ in counted), sum(k for _, k in counted)
    parts = [(f.name, n) for f, (n, _) in zip(folders, counted) if n]
    started = dt.datetime.strptime(rows[0][1][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc) \
        if rows else dt.datetime.now(dt.timezone.utc)
    wall = (dt.datetime.now(dt.timezone.utc) - started).total_seconds()
    run_line = f"- {int(wall) // 3600}h {int(wall) % 3600 // 60:02d}m wall clock, {total} executor rounds ({fixes} FIX)"
    if len(folders) > 1 and parts:  # the slices' rounds are counted too, so each folder is named
        run_line += ": " + ", ".join(f"{name} {n}" for name, n in parts)
    unnamed = unnamed_later_runs(d)
    if unnamed:
        # the draft is never drafted again, so the note carries what it takes to count such a run in by hand
        run_line += (" <!-- " + ", ".join("{} ({} rounds, {} FIX)".format(f.name, *folder_rounds(f)) for f in unnamed)
                     + " started after this run, which never names it: if a slice, add its rounds to this line"
                     " and name it in the plan; if another run, delete this note -->")
    follow_up = ""  # a hotfix run reports the run that will do the lasting fix, until it is logged
    if is_hotfix_run(rows) and followup_waived(standing_rulings(rows)):
        # said in the report itself: the ruling may be one the Rulings section leaves out (it looks like a credential)
        follow_up = "- Follow-up: none — waived by a ruling (`Ruling: no follow-up — …` in the run log)\n"
    elif is_hotfix_run(rows):
        if followups:
            follow_up = "".join(f"- Follow-up: `{slug}`: {committed(what)}\n" for slug, what in followups)
        else:
            follow_up = (f"- Follow-up: <!-- the follow-up run that does the lasting fix: keryx.py log "
                         f"--slug {args.slug} followup \"{args.slug}-root: <what>\" WHY EVIDENCE RESULT, "
                         "then log its intake -->\n")
    text = (
        f"# {title}\n"
        "\n"
        f"{date} · keryx run `{args.slug}`\n"
        "\n"
        "## Proof\n"
        + proof
        + (f"- Fresh review: `{repo_relative(review[0])}`: "
           f"P0 {counts['P0']} · P1 {counts['P1']} · P2 {counts['P2']} · P3 {counts['P3']}\n"
           if review is not None else "- Fresh review: <!-- none yet -->\n")
        + second_finder
        + (f"- QA: `{repo_relative(qa)}` (kept where the run ran, not committed)\n" if qa.exists()
           else "- QA: <!-- what QA covered -->\n")
        + "<!-- Anything else that proves it: mutation probes, CI runs. -->\n"
        "\n"
        "## What changed\n"
        "<!-- For the person who uses it: what is different now, and where it lives (branch, commits, PR). -->\n"
        "\n"
        "## Open\n"
        "<!-- What was not verified, and why. -->\n"
        + "".join(f"- Deferred: {committed(c[2])}\n" for _, c in deferred)
        + follow_up
        + "\n"
        "## Rulings\n"
        + ("".join(f"- {committed(c[2])} — {committed(c[3])} — {committed(c[5])}\n" for _, c in rulings)
           or "- none\n")
        + "\n"
        "## Run\n"
        f"{run_line}\n"
        "\n"
        "## Now\n"
        "- Live: <!-- what is running or in use now, and where -->\n"
        "- Waiting on you: <!-- what needs the owner now, or \"nothing\" -->\n"
        "- Next: <!-- the next step, and who takes it -->\n"
    )
    if local_report:
        report_path.write_text(text)
        print(report_path)
    else:
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_text(text)
        print(top / name)
    _summary_changed(d, report=None if local_report else name)
    return 0


def _next_lines(rows: list[tuple[int, list[str]]]) -> list[str]:
    environ = dict(os.environ)
    repository = main_worktree().name
    grant = _grant_lookup(environ, "followups", repository)
    lines = []
    for _, cells in _open_followups(rows):
        starts = _followup_starts(grant, cells[5])
        lines.append(f"next      {'start' if starts else 'ask'}  {cells[2]}")
    return lines


def _finish_rows_output(d: Path, slug: str, final: str, rows: list[tuple[int, list[str]]],
                         finish_rows: list[list[str]], extra: list[str]) -> None:
    started = dt.datetime.strptime(rows[0][1][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    wall = (dt.datetime.now(dt.timezone.utc) - started).total_seconds()
    _close_intake_followups(slug, rows)  # nothing before FINISHED can fail any more
    print(f"FINISHED  {slug}  head {final[:12]}")
    print(f"wall      {int(wall) // 3600}h {int(wall) % 3600 // 60:02d}m since {rows[0][1][0]}")
    for line in extra:
        print(line)
    for cells in finish_rows:
        print(f"shipped   {cells[2]} — {cells[5]}")
    for line in _next_lines(read_log_rows(d)):
        print(line)


def _save_finished(d: Path, slug: str, final: str, finish_rows: list[list[str]], data: dict) -> None:
    finished = {"slug": slug, "finishedAt": now(), "head": final,
                "reviews": [], "finishRows": len(finish_rows)}
    finished.update(data)
    save_json(d / "finished.json", finished)
    _summary_changed(d, "finished")
    append_log(d, "done", "run finished", "the finish gate was met", f"head {final[:12]}",
               f"{len(finish_rows)} finish rows")


def _finish_size_s(d: Path, slug: str, final: str, rows: list[tuple[int, list[str]]],
                   finish_rows: list[list[str]]) -> int:
    problems = []
    if not finish_rows:
        problems.append(f"missing  a finish row: log one per PR or branch shipped with "
                        f"keryx.py log --slug {slug} finish WHAT WHY EVIDENCE RESULT")
    if any(rounds(folder) for folder in run_folders(d)):
        problems.append("size S with an executor round: re-size it (size M or L)")
    if problems:
        print(f"NOT FINISHED  {slug}")
        for line in problems:
            print(line)
        return 1
    _finish_rows_output(d, slug, final, rows, finish_rows, ["size S"])
    _save_finished(d, slug, final, finish_rows, {"size": "S"})
    return 0


def _finish_qa_only(d: Path, slug: str, final: str, rows: list[tuple[int, list[str]]],
                    finish_rows: list[list[str]]) -> int:
    problems = []
    if not finish_rows:
        problems.append(f"missing  a finish row: log one per PR or branch shipped with "
                        f"keryx.py log --slug {slug} finish WHAT WHY EVIDENCE RESULT")
    if any(mode != "QA" for folder in run_folders(d) for mode in round_modes(folder)):
        problems.append("qa-only with an executor round that is not QA: re-size the run or finish it normally")
    qa = qa_file(d)
    if not qa.exists() or not qa.read_text().strip():
        problems.append(f"missing  the QA file: {qa} — write what was opened and where its evidence lives")
    if problems:
        print(f"NOT FINISHED  {slug}")
        for line in problems:
            print(line)
        return 1
    _finish_rows_output(d, slug, final, rows, finish_rows, [f"qa        {qa}"])
    _save_finished(d, slug, final, finish_rows, {"kind": "qa-only"})
    return 0


def _finish_umbrella(d: Path, slug: str, final: str, rows: list[tuple[int, list[str]]],
                     finish_rows: list[list[str]]) -> int:
    problems = []
    if not finish_rows:
        problems.append(f"missing  a finish row: log one per PR or branch shipped with "
                        f"keryx.py log --slug {slug} finish WHAT WHY EVIDENCE RESULT")
    if rounds(d):
        problems.append("umbrella with an executor round: finish its slices and let the umbrella coordinate")
    slices = run_folders(d)[1:]
    if not slices:
        problems.append(f"missing  the slices: {slug} has no slices (no slices)")
    else:
        problems.extend(f"missing  the slice {folder.name} has no finished.json: finish that slice first"
                        for folder in slices if not (folder / "finished.json").exists())
    if problems:
        print(f"NOT FINISHED  {slug}")
        for line in problems:
            print(line)
        return 1
    names = [folder.name for folder in slices]
    _finish_rows_output(d, slug, final, rows, finish_rows, [f"slices    {', '.join(names)}"])
    _save_finished(d, slug, final, finish_rows, {"kind": "umbrella", "slices": names})
    return 0


def _finish_rows(rows: list[tuple[int, list[str]]]) -> list[list[str]]:
    return [c for _, c in rows if c[1].split("-")[0] == "finish"
            and not c[2].startswith(ADAPTER_FINISH_ROWS)]


def cmd_finish(args) -> int:
    """The run is finished only when its log has a finish row and a fresh, well-formed review covers the
    shipped head; the newest review on that line of history decides, and nothing older rescues it."""
    d = slug_dir(args.slug, must_exist=False)
    log = d / "decisions.tsv"
    if not log.exists():
        raise LoopError(f"no run log at {log}")
    final = resolve_head(d, args.head)
    rows = read_log_rows(d)
    _summary_changed(d)
    finish_rows = _finish_rows(rows)
    rulings = standing_rulings(rows)
    deferred = deferred_rows(rows)
    followups = standing_followups(rows, rulings)
    hotfix = is_hotfix_run(rows)
    size = run_size(rows)
    if not hotfix and args.umbrella:
        return _finish_umbrella(d, args.slug, final, rows, finish_rows)
    if not hotfix and args.qa_only:
        return _finish_qa_only(d, args.slug, final, rows, finish_rows)
    if not hotfix and size == "S":
        return _finish_size_s(d, args.slug, final, rows, finish_rows)

    def commits_behind(sha: str) -> int:
        return int(git("rev-list", "--count", f"{sha}..{final}"))

    parsed = parsed_reviews(d)
    review = covering_review(parsed, final)

    problems = []
    if not finish_rows:
        problems.append(f"missing  a finish row: log one per PR or branch shipped with "
                        f"keryx.py log --slug {args.slug} finish WHAT WHY EVIDENCE RESULT")
    fresh = (f"missing  a fresh review of this head or an earlier commit of it: "
             f"keryx.py review-brief --slug {args.slug}, then the reviewer writes its findings file")
    if review is None:
        problems.append(fresh)
        problems += [f"bad      {p}: {'; '.join(r['problems'])}" for p, r in parsed if r["problems"]]
    elif review[1]["problems"]:
        problems.append(f"bad      {review[0]}: {'; '.join(review[1]['problems'])}")
        problems.append(fresh)
    second = None
    if review is not None:
        stem = review[0].name.removesuffix(".findings.md")
        if review[0].with_name(f"{stem}.security.brief.md").exists():  # this review was dispatched with --risk
            path = review[0].with_name(f"{stem}.security.findings.md")
            parsed_second = review_findings(path.read_text()) if path.exists() else None
            second = (path, parsed_second)
            if parsed_second is None or parsed_second["problems"]:
                if parsed_second is not None:
                    problems.append(f"bad      {path}: {'; '.join(parsed_second['problems'])}")
                problems.append(f"missing  the second finder's findings: {path}")
    qa = qa_file(d)
    qa_waived = any(cells[2].startswith("Ruling: no QA file") for _, cells in rulings)
    if (size in {"M", "L"} and not args.findings_only and not qa_waived
            and (not qa.exists() or not qa.read_text().strip())):
        problems.append(f"missing  the QA file: {qa} — write what was opened and where its evidence lives, "
                        'or rule it out with "Ruling: no QA file — …"')
    report = None
    if not args.findings_only:  # a findings-only review changes nothing, so it ships no report
        if _read_repo_settings().get("report") == "local":
            report = d / "REPORT.md"
            if not report.exists():
                problems.append(f"missing  the run report at head {final[:12]}: {report} — "
                                f"keryx.py report --slug {args.slug} writes REPORT.md")
            elif "<!--" in report.read_text():
                problems.append(f"missing  the run report at head {final[:12]}: {report} still has "
                                "<!-- --> placeholders")
        else:
            report = committed_report(final, args.slug)
            if report is None:
                problems.append(f"missing  the run report at head {final[:12]}: keryx.py report --slug {args.slug}, "
                                "fill it in and commit it with the change (pass --head <the shipped commit> "
                                "when it ships from another branch)")
            elif "<!--" in git("show", f"{final}:{report}"):
                problems.append(f"missing  the run report at head {final[:12]}: {report} still has <!-- --> "
                                "placeholders (pass --head <the shipped commit> when it ships from another branch)")
    opened = []  # the follow-ups whose run was opened for this hotfix
    if hotfix and not followup_waived(rulings):  # the fast lane pays for itself: the lasting fix runs as its own
        unmet = []                               # keryx run, or a standing ruling says why not
        for slug, what in followups:
            if slug == args.slug:  # the lasting fix needs a run of its own, or the gate would wave itself through
                unmet.append(f"missing  the follow-up run {slug} is this hotfix run itself: name the run that "
                             f"does the lasting fix (keryx.py log --slug {args.slug} followup \"{args.slug}-root: …\")")
            elif not (slug_dir(slug, must_exist=False) / "decisions.tsv").exists():
                unmet.append(f"missing  the follow-up run {slug} has no run log: log its intake "
                             f"(keryx.py log --slug {slug} intake …)")
            elif not any(c[1] == "intake" and c[0] >= hotfix_started(rows)
                         for _, c in read_log_rows(slug_dir(slug, must_exist=False))):
                # a run opened before the hotfix, or one with only a note, is not the lasting fix's run
                unmet.append(f"missing  the follow-up run {slug} has no intake since this hotfix began: log its "
                             f"intake (keryx.py log --slug {slug} intake …)")
            else:
                opened.append((slug, what))
        if not followups:
            problems.append(f"missing  the follow-up run: keryx.py log --slug {args.slug} followup "
                            f"\"{args.slug}-root: <what the lasting fix does>\" WHY EVIDENCE RESULT, then that "
                            f"run's intake — or the waiver, when the hotfix is the lasting fix: keryx.py log "
                            f"--slug {args.slug} ruling \"Ruling: no follow-up — <why the hotfix is the lasting "
                            "fix>\" WHY EVIDENCE RESULT")
        problems += unmet  # every follow-up still asked for is opened; a row logged by mistake is dropped by a ruling
    if problems:
        print(f"NOT FINISHED  {args.slug}")
        for line in problems:
            print(line)
        return 1

    def review_line(path: Path, r: dict) -> str:
        behind = commits_behind(r["head"])
        where = "the final head" if behind == 0 else \
            f"{behind} commit{'s' if behind != 1 else ''} before the final head"
        c = r["counts"]
        return (f"review    {path}  head {r['head'][:12]}, {where}  "
                f"P0 {c['P0']} · P1 {c['P1']} · P2 {c['P2']} · P3 {c['P3']}")

    started = dt.datetime.strptime(rows[0][1][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    wall = (dt.datetime.now(dt.timezone.utc) - started).total_seconds()
    _close_intake_followups(args.slug, rows)  # nothing before FINISHED can fail any more
    print(f"FINISHED  {args.slug}  head {final[:12]}")
    print(f"wall      {int(wall) // 3600}h {int(wall) % 3600 // 60:02d}m since {rows[0][1][0]}")
    if size is None:
        print(f"size      not logged (log one with keryx.py log --slug {args.slug} size S|M|L WHY EVIDENCE RESULT)")
    else:
        print(f"size {size}")
    reviews = [str(review[0])]
    print(review_line(review[0], review[1]))
    if second is not None:
        reviews.append(str(second[0]))
        print(review_line(second[0], second[1]))
    if report is not None:
        print(f"report    {report}")
    for c in finish_rows:
        print(f"shipped   {c[2]} — {c[5]}")
    for _, c in rulings:
        print(f"ruling    {c[2]} — {c[3]} — {c[5]}")
    for _, c in deferred:
        print(f"deferred  {c[2]}")
    for slug, what in opened:
        print(f"followup  {slug}: {what}")
    for line in _next_lines(read_log_rows(d)):
        print(line)
    folders = run_folders(d)
    counted = [folder_rounds(f) for f in folders]
    total, fixes = sum(n for n, _ in counted), sum(k for _, k in counted)
    parts = [(f.name, n) for f, (n, _) in zip(folders, counted) if n]
    if total:
        line = f"rounds    {total} executor rounds, {fixes} of them FIX"
        if len(folders) > 1 and parts:  # the slices' rounds are counted too, so each folder is named
            line += " (" + ", ".join(f"{name} {n}" for name, n in parts) + ")"
        print(line)
    for f in unnamed_later_runs(d):
        n, k = folder_rounds(f)
        print(f"unnamed   {f.name}: {n} executor rounds ({k} FIX), started after this run, which never names it")
    qa = qa_file(d)
    print(f"qa        {qa}" if qa.exists() else f"qa        none (no {qa})")
    finished = {"slug": args.slug, "finishedAt": now(), "head": final,
                "reviews": reviews, "finishRows": len(finish_rows)}
    if size is not None:
        finished["size"] = size
    if hotfix:
        finished["followups"] = [slug for slug, _ in opened]
    if report is not None:
        finished["report"] = str(report)
    save_json(d / "finished.json", finished)
    _summary_changed(d, "finished", report=report if isinstance(report, str) else None)
    append_log(d, "done", "run finished", "a finish row and a fresh review cover the shipped head",
               f"head {final[:12]}", f"{len(finish_rows)} finish rows")
    return 0


def record_status(run_path: Path, status: str) -> None:
    """Write a round's outcome into its run.json, recording when it ended; the other fields stay."""
    run = json.loads(run_path.read_text()) if run_path.exists() else {}
    if run.get("status") != status or not run.get("finishedAt"):  # saying it again does not make it end later
        run["finishedAt"] = now()
    run["status"] = status
    save_json(run_path, run)


def cmd_mark(args) -> int:
    """Write a round's outcome into its run.json: the coordinator's judgement of a subagent round,
    which lets a failed one hand its slug to the next executor."""
    d = slug_dir(args.slug)
    r = current_round(d)
    before = json.loads((r / "run.json").read_text()) if (r / "run.json").exists() else {}
    record_status(r / "run.json", args.status)
    append_log(d, "review", f"round {r.name}: marked {args.status} by the coordinator",
               "the coordinator judged the round's report", str(r / "run.json"), args.status)
    environ = dict(os.environ)
    if args.status == "ERROR":
        try:
            run = json.loads((r / "run.json").read_text())
            runner = str(run.get("runner") or load_agent(d).get("runner") or "")
            earlier = _parse_stamp(before.get("finishedAt")) if before.get("status") == "ERROR" else None
            _retire_ended_plan(environ, runner, earlier or dt.datetime.now(dt.timezone.utc))
        except (OSError, LoopError, ValueError):
            pass
    if _budget_config(environ) is not None:
        try:
            run = json.loads((r / "run.json").read_text())
            run.setdefault("endedAt", now())
            _record_round_cost(d, load_agent(d), r, run, [], environ)
        except Exception as exc:  # a side record: it must not change the mark
            print(f"cost not recorded: {exc}")
    if args.status == "FINISHED" and not args.no_check:
        mechanical_check(d, args.slug)
    return 0


def cmd_scrub(args) -> int:
    """Rewrite the messages of base..head without an assistant's attribution lines; trees, authors and dates stay."""
    d = slug_dir(args.slug)
    agent = load_agent(d)
    if not agent_is_local(agent):
        raise LoopError("scrub works on a local runner's branch; a pushed cloud branch needs the owner's call")
    wt, branch, base = agent["workspace"], agent["branch"], agent["baseSha"]
    if git("status", "--porcelain", cwd=wt):
        raise LoopError(f"{wt} has uncommitted changes; scrub needs a clean worktree")
    if subprocess.run(["git", "ls-remote", "--exit-code", "--heads", "origin", branch], capture_output=True).returncode == 0:
        raise LoopError(f"{branch} exists on origin; rewriting a pushed branch is the owner's call")
    old_head = git("rev-parse", "HEAD", cwd=wt)
    commits = git("rev-list", "--reverse", "--parents", f"{base}..{old_head}", cwd=wt).splitlines()
    if any(len(line.split()) != 2 for line in commits):
        raise LoopError("scrub handles a linear branch only (found a merge or a root commit)")
    parent, changed = base, 0
    for line in commits:
        sha = line.split()[0]
        message = git("log", "-1", "--format=%B", sha, cwd=wt) + "\n"
        clean = strip_attribution(message)
        changed += clean.strip() != message.strip()
        meta = dict(zip(("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE",
                         "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE"),
                        git("log", "-1", "--format=%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI", sha, cwd=wt).split("\0")))
        made = subprocess.run(["git", "commit-tree", f"{sha}^{{tree}}", "-p", parent, "-F", "-"], input=clean,
                              capture_output=True, text=True, cwd=wt, env={**os.environ, **meta})
        if made.returncode != 0:
            raise LoopError(f"git commit-tree failed for {sha}: {made.stderr.strip()}")
        parent = made.stdout.strip()
    if not changed:
        print(f"nothing to scrub on {branch} ({len(commits)} commits)")
        return 0
    if git("diff", old_head, parent, cwd=wt):
        raise LoopError("the rewritten branch differs in content; nothing was changed")
    git("update-ref", f"refs/heads/{branch}", parent, old_head, cwd=wt)
    print(f"{branch}: {old_head[:12]} -> {parent[:12]}, {changed}/{len(commits)} messages scrubbed, trees identical")
    append_log(d, "finish", f"scrubbed assistant attribution from {changed} commit message(s)",
               "commits must not name an assistant",
               f"{old_head} -> {parent} (same tree)", "scrubbed")
    return 0


def cmd_cancel(args) -> int:
    d = slug_dir(args.slug)
    agent = load_agent(d)
    _refuse_subagent(agent)
    r = current_round(d)
    run = json.loads((r / "run.json").read_text())
    if agent_is_local(agent):
        if pid_alive(run["pid"]):
            with contextlib.suppress(OSError):  # a note for a wait that sees it die; it stays RUNNING until it has
                save_json(r / "run.json", {**run, "stopRequested": now()})
            kill_tree(run["pid"])
        else:
            print(f"run {r.name} had already ended")
        record_status(r / "run.json", "CANCELLED")
        append_log(d, "dispatch", f"run {r.name}: stopped the {agent['runner']} executor", "coordinator cancelled",
                   f"pid {run['pid']}", "cancelled")
        print(f"stopped run {r.name} (pid {run['pid']})")
        return 0
    call("POST", f"/v1/agents/{agent['agentId']}/runs/{run['id']}/cancel")
    append_log(d, "dispatch", f"run {r.name}: cancelled the active run", "coordinator cancelled", f"run {run['id']}", "cancelled")
    print(f"cancelled run {run['id']}")
    return 0


def _cloud_only(agent: dict, what: str) -> None:
    if agent.get("runner") != "cloud":
        raise LoopError(f"`{what}` is a cloud-runner command; the cli runner keeps everything in {agent.get('workspace')}")


def cmd_artifacts(args) -> int:
    d = slug_dir(args.slug)
    agent = load_agent(d)
    _cloud_only(agent, "artifacts")
    items = call("GET", f"/v1/agents/{agent['agentId']}/artifacts").get("items", [])
    out_dir = current_round(d) / "artifacts"
    for it in items:
        print(f"{it.get('sizeBytes', 0):>10}  {it.get('updatedAt', '')}  {it['path']}")
        if args.download:
            from urllib.parse import quote
            link = call("GET", f"/v1/agents/{agent['agentId']}/artifacts/download?path={quote(it['path'])}")
            target = (out_dir / it["path"]).resolve()
            if out_dir.resolve() not in target.parents:
                raise LoopError(f"artifact path escapes the round folder: {it['path']}")
            target.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(link["url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp:
                target.write_bytes(resp.read())
    if args.download and items:
        print(f"downloaded to {out_dir}")
    return 0


def cmd_usage(args) -> int:
    d = slug_dir(args.slug)
    agent = load_agent(d)
    _cloud_only(agent, "usage")
    print(json.dumps(call("GET", f"/v1/agents/{agent['agentId']}/usage"), indent=2))
    return 0


def cmd_archive(args) -> int:
    d = slug_dir(args.slug)
    agent = load_agent(d)
    _cloud_only(agent, "archive")
    call("POST", f"/v1/agents/{agent['agentId']}/archive")
    append_log(d, "finish", "archived the cloud agent", "loop finished", agent["agentId"], "archived")
    print(f"archived {agent['agentId']}")
    return 0


def cmd_log(args) -> int:
    decision = args.decision
    if args.phase.strip().casefold() == "minor (deferred)":
        phase = "note"
        decision = f"minor (deferred): {args.decision}"
    else:
        phase = normalise_phase(args.phase)
    if not PHASE.fullmatch(phase) and not FINISH_PHASE.fullmatch(phase):
        corrected = "ruling" if args.phase.strip().lower().startswith("ruling") else "note"
        raise LoopError("phase must be one word ([a-z][a-z-]{1,19}); the decision is the next argument — "
                        f'write it as keryx.py log --slug {args.slug} {corrected} "{args.phase}" '
                        "WHY EVIDENCE RESULT")
    if phase == "size" and _size_letter(args.decision) is None:
        raise LoopError('a size row\'s decision must be the size the run has now, as one letter: S, M or L')
    if phase in {"answer", "next"}:
        _refuse_executor()
    if phase == "next" and args.result not in {"safe", "risk", "price"}:
        raise LoopError('a next row\'s result must be "safe", "risk" or "price"')
    taken = _named_open_followups(args.taken_from)
    if taken and os.environ.get("KERYX_EXECUTOR") == "1":
        raise LoopError("an executor may not close a follow-up")
    d = slug_dir(args.slug, must_exist=False)
    runs = state_root()
    if d.parent == runs:  # a run under .keryx/, whose folder ignores itself; a legacy run keeps its own
        ensure_ignored(runs.parent)
    rows = read_log_rows(d)
    m = REPLACES_ROW.search(decision)
    if m:
        n = int(m.group(1))
        named = next((c for i, c in rows if i == n), None)
        if not (is_ruling(args.phase, decision) and named is not None and is_ruling(named[1], named[2])):
            raise LoopError(f'"replaces row {n}" needs row {n} to exist and be a ruling, and the new row to be one')
        for i, c in rows:  # a row already replaced once stays replaced: the new ruling takes the replacer's number
            r = REPLACES_ROW.search(c[2])
            if r and int(r.group(1)) == n:
                raise LoopError(f"row {n} was already replaced by row {i}; replace row {i} instead")
    with _followups_lock() if taken else contextlib.nullcontext():
        _named_open_followups(args.taken_from)  # again under the lock: another session may just have taken one
        append_log(d, phase, decision, args.why, args.evidence, args.result)
        number = len((d / "decisions.tsv").read_text().splitlines()) - 1
        for source, row in taken:
            _close_followup(source, row, f"started as {args.slug}")
    print(f"{d / 'decisions.tsv'}  row {number}")  # the header is not a row
    if not standard_phase(phase):
        print(f"{phase} is not a standard phase", file=sys.stderr)
    if phase == "next":
        for source, row, body in _alike_followups(decision, (args.slug, number)):
            print(f"alike     {source} row {row}: {body}")
    return 0


def cmd_remember(args) -> int:
    if looks_secret(args.note):
        raise LoopError("that note looks like a credential; keryx memory never stores secrets")
    path = memory_file("repo" if args.repo else "user", dict(os.environ))
    if path is None:
        raise LoopError("--repo needs a git repository")
    if args.repo:
        ensure_ignored(path.parent)  # the note is about to live in .keryx/, which ignores itself first
        legacy = legacy_memory_file()
        if legacy is not None and legacy.is_file() and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            legacy.replace(path)  # a pre-1.2 memory moves in whole, so its notes are kept once
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text().splitlines() if path.exists() else []
    if not any(line.partition(" ")[2].partition(" ")[2] == args.note for line in existing if line.startswith("- ")):
        with path.open("a") as fh:
            fh.write(f"- {dt.date.today().isoformat()} {args.note}\n")
    print(path)
    return 0


def _repo_settings_path() -> Path:
    return main_worktree() / ".keryx" / "config.json"


def _read_repo_settings() -> dict:
    path = _repo_settings_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError as exc:
        raise LoopError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LoopError(f"{path} must hold a JSON object")
    if "ci" in data and not isinstance(data["ci"], str):
        raise LoopError(f'{path}: "ci" must be a command string')
    if "report" in data and data["report"] not in {"committed", "local"}:
        raise LoopError(f'{path}: "report" must be committed or local')
    return data


def _shown_followup_days(settings: dict) -> int:
    value = settings.get("followupDays", DEFAULT_FOLLOWUP_DAYS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return DEFAULT_FOLLOWUP_DAYS
    return value


def _repo_settings_lines(settings: dict) -> list[str]:
    ci = settings.get("ci") or "not set"
    report = settings.get("report") or "committed"
    return [f"ci      {ci}", f"report  {report}", f"followups  {_shown_followup_days(settings)} days"]


def cmd_repo(args) -> int:
    changing = args.ci is not None or args.report is not None or args.followup_days is not None
    if changing:
        _refuse_executor()
    settings = _read_repo_settings()
    if not changing:
        print("\n".join(_repo_settings_lines(settings)))
        return 0
    if args.followup_days is not None and args.followup_days < 1:
        raise LoopError("--followup-days must be at least 1")
    if args.ci is not None:
        if not args.ci.strip():
            raise LoopError("--ci needs a command")
        if looks_secret(args.ci):
            raise LoopError("that CI command looks like a credential; repository settings never store secrets")
        settings["ci"] = args.ci
    if args.report is not None:
        settings["report"] = args.report
    if args.followup_days is not None:
        settings["followupDays"] = args.followup_days
    path = _repo_settings_path()
    ensure_ignored(path.parent)
    _write_json_atomic(path, settings, ".repo-config-")
    return 0


def cmd_grant(args) -> int:
    _refuse_executor()
    environ = dict(os.environ)
    _save_grant(environ, args.action, args.value, args.source, main_worktree().name, args.repo)
    return 0


def cmd_grants(args) -> int:
    environ = dict(os.environ)
    if args.action is not None:
        if args.action not in GRANT_ACTIONS:
            raise LoopError(f"unknown grant action {args.action!r}")
        data = _read_grants(_grants_path(environ))
        print(_grant_value(data, args.action, main_worktree().name)[0])
        return 0
    print("\n".join(_grant_lines(environ, main_worktree().name)))
    return 0


def _append_owner_row(slug: str, phase: str, decision: str, why: str, evidence: str, result: str) -> tuple[Path, int]:
    folder = slug_dir(slug, must_exist=False)
    runs = state_root()
    if folder.parent == runs:
        ensure_ignored(runs.parent)
    append_log(folder, phase, decision, why, evidence, result)
    lines = (folder / "decisions.tsv").read_text().splitlines()
    return folder, len(lines) - 1


def cmd_ask(args) -> int:
    _refuse_executor()
    if not args.question.strip():
        raise LoopError("the question needs text")
    options = list(args.option)
    if args.recommend is not None:
        match = next((option for option in options
                      if option == args.recommend or option.partition(":")[0].strip() == args.recommend), None)
        if match is None:
            raise LoopError("--recommend must name one of the options")
        options.remove(match)
        options.insert(0, f"{match} (recommended)")
    options = [option.replace("|", "/") for option in options]
    evidence = " | ".join(options) if options else "-"
    folder, number = _append_owner_row(args.slug, "waiting", f"owner: {args.question}",
                                       args.blocks or "-", evidence, "open")
    print(f"{folder / 'decisions.tsv'}  row {number}")
    return 0


def cmd_answer(args) -> int:
    _refuse_executor()
    folder = slug_dir(args.slug, must_exist=False)
    wanted = list(dict.fromkeys([args.row, *args.also]))
    with _followups_lock():
        rows = read_log_rows(folder)
        open_rows = {number for number, _ in _open_questions(rows)}
        open_rows.update(number for number, _ in _open_followups(rows))
        missing = [number for number in wanted if number not in open_rows]
        if missing:
            raise LoopError(f"row {missing[0]} is not an open question or follow-up")
        append_log_rows(folder, [("answer", f"row {number}: {args.text}", "-", "-", "closed") for number in wanted])
        last = len((folder / "decisions.tsv").read_text().splitlines()) - 1
    for written in range(last - len(wanted) + 1, last + 1):
        print(f"{folder / 'decisions.tsv'}  row {written}")
    return 0


def cmd_inbox(args) -> int:
    _print_inbox(dict(os.environ), args.all, args.limit, args.old)
    return 0


# ---------------------------------------------------------------- run summary

_summary_updates = contextvars.ContextVar("summary_updates", default=None)


def _summary_changed(d: Path, event: str = "", **fields) -> None:
    updates = _summary_updates.get()
    if updates is None:  # standalone helpers have no command to publish for
        return
    change = updates.setdefault(d, {})
    if event:
        change["event"] = event
    change.update(fields)


def _summary_line(value: str, limit: int = 200) -> str:
    line = _one_line(value)
    text = _redact_urls_and_flags(line)
    # A token prefix can end in a dash immediately before a hex word.
    if _has_credential(text, summary=True):
        return "[redacted]"
    text = re.sub(r"\b(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\b", lambda m: m[0][:12], text)
    if _OPAQUE_RUN.search(text):
        return "[redacted]"
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _summary_lane(previous: dict, *, claim: bool) -> dict | None:
    def valid(session, pane):
        if not isinstance(session, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", session):
            session = None
        if not isinstance(pane, str) or not re.fullmatch(r"%[0-9]{1,199}", pane):
            pane = None
        if session or pane:
            return {"sessionId": session, "pane": pane}
        return None

    if claim:
        lane = valid(os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("TMUX_PANE"))
        if lane:
            return lane
    old = previous.get("lane")
    if isinstance(old, dict):
        return valid(old.get("sessionId"), old.get("pane"))
    return None


def _summary_review(d: Path) -> dict | None:
    valid = [(p, r) for p, r in parsed_reviews(d) if not r["problems"]]
    latest = covering_review(valid, None)
    if latest is None:
        return None
    path, review = latest
    stamp = path.stat().st_mtime_ns
    at = dt.datetime.fromtimestamp(stamp / 1e9, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"head": review["head"], "at": at, "rounds": len(valid),
            **{grade.lower(): count for grade, count in review["counts"].items()}}


def _summary_finished(d: Path, rows: list, old: dict, event: str) -> dict | None:
    record = _load_object(d / "finished.json")
    if event == "reopen" or record.get("slug") != d.name:
        return None
    # A running step can be done again by the next write. Remember the reopening until another finish.
    if (event != "finished" and old.get("v") == 1 and old.get("finished") is None
            and (d / "finished.json").stat().st_mtime_ns <= (d / "summary.json").stat().st_mtime_ns):
        return None
    head = record.get("head")
    at = record.get("finishedAt")
    if not isinstance(head, str) or not re.fullmatch(r"[a-f0-9]{7,64}", head) or not _parse_stamp(at):
        return None
    # Later shipping rows have not yet passed the gate.
    shipped = _finish_rows(rows)[:record["finishRows"]]
    if not shipped:
        return None
    return {"head": head, "at": at, "text": _summary_line(shipped[-1][2])}


def _summary_report(d: Path, root: Path, old: dict) -> str | None:
    local = d / "REPORT.md"
    if local.is_file():
        return local.relative_to(root).as_posix()
    name = rf"docs/keryx/\d{{4}}-\d{{2}}-\d{{2}}-{re.escape(d.name)}\.md"
    found = [p.relative_to(root).as_posix() for p in (root / "docs/keryx").glob(f"*-{d.name}.md")
             if re.fullmatch(name, p.relative_to(root).as_posix()) and p.is_file()]
    # The report can be drafted in the executor's checkout and committed there.
    previous = old.get("report")
    if isinstance(previous, str) and re.fullmatch(name, previous):
        found.append(previous)
    return max(found, default=None)


def _github_origin(root: Path) -> str | None:
    """Resolve the fetch URL locally. Publish only its validated owner and repository."""
    try:
        remote = git("remote", "get-url", "origin", cwd=root)
    except (LoopError, OSError, UnicodeError):
        return None
    match = re.fullmatch(
        r"(?:git@github\.com:|ssh://git@github\.com(?::22)?/|https://(?:[^@/?#\s]+@)?github\.com(?::443)?/)"
        r"([a-z0-9-]+/[a-z0-9_.-]+?)(?:\.git)?/?", remote, re.I)
    return f"https://github.com/{match[1]}" if match else None


_PULL_REF = re.compile(
    r"(?:(?P<joined>[/-]#)|(?<![\w/\\.-])"
    r"(?:(?P<base>https://github\.com/[a-z0-9-]+/[a-z0-9_.-]+)/pull/"
    r"|(?:PR|pull request)\s+#?|#))"
    r"(?P<number>[0-9]{1,6})(?(base)/?)(?![\w\\]|\.\d|[/-](?!#[0-9]))", re.I)
_NON_PULL_LABEL = re.compile(
    r"\b(?P<label>issues?|steps?|rows?)\s*[:=]?\s*$"
    r"|\b(?:colou?r|hex|background|border|fill|stroke)\s*[:=]?\s*$"
    r"|\b(?:[\w-]*shadow|border|background|outline)\s*:(?:[^;{}.]|\.(?=\d))*$|https?://\S*$", re.I)
_LIST_SEPARATOR = re.compile(r"\s*(?:,\s*(?:and\s+)?|and\s+|&\s*)", re.I)


def _pull_refs(cell: str):
    end = 0
    in_list = False
    skip = False
    for match in _PULL_REF.finditer(cell):
        start = match.start()
        if match["joined"]:
            if not end or start != end:
                continue  # A slash or dash joins adjacent references only.
        else:
            # Inspect each gap once, even in a long chain of references.
            bare = match[0].startswith("#")
            label = _NON_PULL_LABEL.search(cell, end, start) if bare else None
            continues = in_list and bare and _LIST_SEPARATOR.fullmatch(cell, end, start)
            in_list = bool(label["label"] if label else continues)
            skip = in_list or label is not None
        end = match.end()
        if not skip:
            yield match


def _mentions_pull(cells: list[str], number: int, base: str | None) -> bool:
    for cell in cells[2:]:
        for ref in _pull_refs(cell):
            if ref["base"] and (not base or ref["base"].lower() != base.lower()):
                continue
            if int(ref["number"]) == number:
                return True
    return False


def _summary_pull(rows: list, replaced: set[int], root: Path, origin) -> dict | None:
    for n, cells in reversed(rows):
        if n in replaced or cells[1] not in {"merge", "ship", "deploy", "release", "ci", "finish"}:
            continue
        refs = [ref for cell in cells[2:] for ref in _pull_refs(cell)]
        if not refs:
            continue
        numbers = {int(m["number"]) for m in refs}
        if len(numbers) != 1:
            return None
        number = numbers.pop()
        base = origin(root)
        addresses = [ref for ref in refs if ref["base"]]
        if addresses:
            if not base or any(ref["base"].lower() != base.lower() for ref in addresses):
                return None
            url = addresses[0][0].rstrip("/")
        else:
            url = f"{base}/pull/{number}" if base else None
        # Even a replaced decision tells us when the run first knew about this pull.
        at = next(c[0] for i, c in rows if i == n or _mentions_pull(c, number, base))
        return {"number": number, "url": url, "at": _summary_line(at)}
    return None


def _write_summary(d: Path, *, claim_lane: bool = True, event: str = "", report: str | None = None,
                   origin=_github_origin) -> None:
    rows = read_log_rows(d)
    if not rows:
        return
    root = d.parents[2]
    path = d / "summary.json"
    old = _load_object(path)
    steps = _steps_from_file(d / "steps.json") if (d / "steps.json").exists() else []
    replaced = _replaced_rows(rows)
    title = next((_summary_line(c[2]) for n, c in rows if n not in replaced and c[1] == "intake"), None)
    checks = [c for n, c in rows if n not in replaced and c[1] in {"check", "qa", "probe"}][-8:]
    qa = qa_file(d, roots=[d.parent])
    data = {
        "v": 1,
        "title": title,
        "repo": root.name if re.fullmatch(r"[a-zA-Z0-9._-]+", root.name) else _summary_line(root.name),
        "slug": d.name if SLUG_PATTERN.fullmatch(d.name) else _summary_line(d.name),
        "lane": _summary_lane(old, claim=claim_lane),
        "updatedAt": now(), "size": run_size(rows),
        "steps": [{"name": _summary_line(s["name"]), "state": s["status"],
                   "note": _summary_line(s.get("note", ""))} for s in steps[:40]],
        "checks": [{"kind": c[1], "text": _summary_line(c[2]), "result": _summary_line(c[5]),
                    "at": _summary_line(c[0])} for c in checks],
        "review": _summary_review(d), "qa": qa.is_file() and bool(qa.read_text().strip()),
        "report": report or _summary_report(d, root, old),
        "pull": _summary_pull(rows, replaced, root, origin),
        "finished": _summary_finished(d, rows, old, event), "waiting": len(_open_questions(rows)),
    }
    # Keep every selected step even when JSON escaping or multibyte characters fill the byte budget.
    limit = 200
    while True:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(text.encode("utf-8")) <= 32 * 1024:
            _write_atomic(path, text, ".summary-")
            return
        limit //= 2
        if not limit:
            return
        for step in data["steps"]:
            for key in ("name", "note"):
                step[key] = _summary_line(step[key], limit)


def _steps_path(slug: str) -> Path:
    return slug_dir(slug, must_exist=False) / "steps.json"


def _read_steps(slug: str) -> list[dict]:
    return _steps_from_file(_steps_path(slug))


def _steps_from_file(path: Path) -> list[dict]:
    slug = path.parent.name
    if not path.exists():
        raise LoopError(f"no steps declared for {slug!r} (run keryx.py steps --slug {slug} NAME NAME…)")
    try:
        data = json.loads(path.read_text())
    except ValueError as exc:
        raise LoopError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise LoopError(f"{path} must hold a steps object")
    steps = data["steps"]
    if not steps or not all(isinstance(step, dict) and isinstance(step.get("name"), str)
                            and step.get("status") in {"done", "running", "todo", "failed"}
                            for step in steps):
        raise LoopError(f"{path} holds an invalid step")
    return steps


def cmd_steps(args) -> int:
    names = args.names
    if len(names) < 2:
        raise LoopError("steps needs two or more names")
    if len(names) != len(set(names)):
        raise LoopError("steps need different names")
    path = _steps_path(args.slug)
    old = {step["name"]: step for step in _read_steps(args.slug)} if path.exists() else {}
    steps = []
    for name in names:
        step = old.get(name, {"name": name, "status": "todo", "note": ""})
        steps.append(step)
    save_json(path, {"steps": steps})
    _summary_changed(path.parent)
    print(path)
    return 0


def cmd_step(args) -> int:
    steps = _read_steps(args.slug)
    wanted = args.which.strip().casefold()
    matches = [(number, step) for number, step in enumerate(steps, 1)
               if (wanted == str(number)
                   or wanted == step["name"].casefold()
                   or wanted == step["name"].partition(":")[0].strip().casefold())]
    if not matches:
        raise LoopError(f"no step {args.which!r}")
    _, step = matches[0]
    step["status"] = args.status
    if args.note is not None:
        step["note"] = args.note
    path = _steps_path(args.slug)
    save_json(path, {"steps": steps})
    _summary_changed(path.parent, "reopen" if args.status == "running" else "")
    return 0


def _step_place(steps: list[dict]) -> tuple[int | None, str, str]:
    """(the current step's number or None when all are done, "3 of 7[, failed]" or "7 of 7 done", the bar)."""
    total = len(steps)
    current = next((number for number, step in enumerate(steps, 1)
                    if step["status"] in {"running", "failed"}), None)
    if current is None:
        current = next((number for number, step in enumerate(steps, 1) if step["status"] == "todo"), None)
    if current is None:
        place = f"{total} of {total} done"
    else:
        place = f"{current} of {total}" + (", failed" if steps[current - 1]["status"] == "failed" else "")
    symbols = {"done": "■", "running": "▶", "failed": "x", "todo": "·"}
    width = 2 if total > 10 else 4
    return current, place, " ".join(symbols[step["status"]] * width for step in steps)


STALE_STEP_ROWS = 5  # log rows written since the steps last changed, from which progress says so


def _stale_steps_note(slug: str) -> str | None:
    """A line for stderr when the run's log went on while its steps did not: the bar shows what was ticked,
    so steps nobody ticks leave it standing still."""
    path = _steps_path(slug)
    try:
        changed = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        steps = _read_steps(slug)
    except (OSError, LoopError):
        return None
    if all(step["status"] == "done" for step in steps):
        return None
    since = sum(1 for _, cells in read_log_rows(slug_dir(slug, must_exist=False)) if cells[0] > changed)
    if since < STALE_STEP_ROWS:
        return None
    return (f"keryx: {slug}: {since} log rows since its steps last changed: tick what started and what ended "
            f"(keryx.py step --slug {slug} <step> running|done), or the bar stands still")


def cmd_progress(args) -> int:
    """The status block that closes a message, or the whole plan (--full), from the runs' declared steps.
    The block is a two-column table whose cells stay short enough for a terminal to keep drawing it as a table
    (ROW_WIDTH), with single-word labels that cannot wrap and the open decisions as a list under it. A session
    that drives several runs names them all and gets one row with a bar per run; a session without a run gets
    the last three rows. The whole plan is a numbered list: four columns of free text are what a narrow
    terminal stacks."""
    slugs = list(dict.fromkeys(args.slug))
    if args.full:
        if len(slugs) != 1:
            raise LoopError("--full prints the plan of one run: give exactly one --slug")
        steps = _read_steps(slugs[0])
        current, place, _ = _step_place(steps)
        print(f"**The plan** · {place if current is None else 'step ' + place.partition(',')[0]}")
        print()
        for number, step in enumerate(steps, 1):
            status = step["status"]
            shown = "to do" if status == "todo" else status
            line = f"{_one_line(step['name'])} — {shown}"
            if status in {"running", "failed"}:
                line = f"**{line}**"
            note = _one_line(step.get("note") or "")
            print(f"{number}. {line}" + (f" · {note}" if note else ""))
        return 0
    if args.live is None or args.next is None:
        raise LoopError("progress needs --live TEXT and --next TEXT (or --full)")
    live, upcoming = _cell(args.live), _cell(args.next)
    texts = [("--live", live), ("--next", upcoming)]
    if args.waiting is not None:
        if slugs:
            raise LoopError("--waiting is for a session without a run: with --slug the Waiting row is the run's "
                            "own open questions (keryx.py ask)")
        texts.append(("--waiting", _cell(args.waiting)))
    for flag, text in texts:
        if _shown_width(text) > ROW_WIDTH:
            raise LoopError(f"{flag} shows {_shown_width(text)} characters; a row of the status block holds "
                            f"{ROW_WIDTH}, or the terminal stops drawing the table: say it shorter and put the "
                            "detail in the message above the block")
    rows = []
    if not slugs:
        rows.append("| Step | no run |")
        waiting, decisions = (_cell(args.waiting) if args.waiting is not None else "Nothing"), []
    else:
        runs = [(slug, _read_steps(slug)) for slug in slugs]
        waiting, decisions = _waiting([slug_dir(slug, must_exist=False) for slug in slugs])
    if len(slugs) == 1:
        steps = runs[0][1]
        current, place, bar = _step_place(steps)
        names = [_cell(step["name"].partition(":")[0]) for step in steps]
        rows.append(f"| Step | {place} · `{bar}` |")
        rows.append("|---|---|")
        rows.append(f"| **Plan** | {_plan_cell(names, current)} |")
    else:
        if slugs:
            rows.append(f"| Step | {len(slugs)} runs |")
        rows.append("|---|---|")
        for slug, steps in (runs if slugs else []):
            current, place, bar = _step_place(steps)
            cell = f"{place} · `{bar}`"
            if current is not None:
                named = f"{cell} · {_cell(steps[current - 1]['name'].partition(':')[0])}"
                cell = named if _shown_width(named) <= ROW_WIDTH else cell
            rows.append(f"| **{slug}** | {cell} |")
    rows.append(f"| **Live** | {live} |")
    environ = dict(os.environ)
    config = _budget_config(environ)
    if config is not None:
        meters = codex_meters(config, environ, dt.datetime.now(dt.timezone.utc))
        at = dt.datetime.now(dt.timezone.utc)
        entries = [executor_left(name, config, environ, at, meters) for name in ordered_ladder(config, at)]
        rows.append(f"| **Executors** | {executors_cell(entries, at)} |")
    rows.append(f"| **Waiting** | {waiting} |")
    rows.append(f"| **Next** | {upcoming} |")
    print("\n".join(rows))
    if decisions:
        print()
        print("\n".join(decisions))
    for slug in slugs:
        note = _stale_steps_note(slug)
        if note:
            print(note, file=sys.stderr)
    print("keryx: paste the block as printed, after a blank line, as the last thing in the message; never retype it",
          file=sys.stderr)
    return 0


def _cleanup_targets(ref: str | None) -> list[str]:
    if ref is not None:
        targets = [ref]
    else:
        origin = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
        targets = [origin, origin.removeprefix("origin/")] if origin else ["main"]
    targets = [target for target in targets
               if git("rev-parse", "--verify", "--quiet", f"{target}^{{commit}}", check=False)]
    if not targets:
        raise LoopError(f"cannot resolve cleanup target {ref or 'main'!r}")
    return targets


def _merged(target: str, branch: str) -> bool:
    if not git("rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}", check=False):
        return False
    if subprocess.run(["git", "merge-base", "--is-ancestor", branch, target]).returncode == 0:
        return True
    merged = subprocess.run(["git", "merge-tree", "--write-tree", target, branch],
                             capture_output=True, text=True)
    if merged.returncode != 0 or not merged.stdout.splitlines():
        return False
    return merged.stdout.splitlines()[0] == git("rev-parse", f"{target}^{{tree}}")


def _worktree_branches() -> dict[str, Path]:
    branches = {}
    where = None
    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            where = Path(line[len("worktree "):])
        elif where is not None and line.startswith("branch "):
            branch = line[len("branch "):]
            branches[branch.removeprefix("refs/heads/")] = where
    return branches


def _inside_keryx_worktrees(path: Path, main: Path) -> bool:
    resolved = path.resolve()
    root = (main / ".worktrees").resolve()
    return resolved == root or root in resolved.parents


def _operation_in_progress(workspace: Path) -> bool:
    git_dir = Path(git("rev-parse", "--git-dir", cwd=workspace))
    if not git_dir.is_absolute():
        git_dir = workspace / git_dir
    return any((git_dir / marker).exists() for marker in
               ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"))


def _cleanup_records(d: Path) -> list[tuple[Path, dict]]:
    records = []
    seen = set()
    for folder in run_folders(d):
        paths = [folder / "agent.json"] + sorted(folder.glob("agent.*.json"))
        for path in paths:
            try:
                record = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            branch = record.get("branch")
            workspace = record.get("workspace")
            if not isinstance(branch, str) or not isinstance(workspace, str):
                continue
            key = (branch, workspace)
            if key in seen:
                continue
            seen.add(key)
            records.append((folder, record))
    return records


def _round_in_flight(folder: Path) -> bool:
    round_paths = rounds(folder)
    if not round_paths:
        return False
    try:
        run = json.loads((round_paths[-1] / "run.json").read_text())
    except (OSError, ValueError):
        return False
    if run.get("status") == "DISPATCHED":
        return True
    if run.get("status") != "RUNNING":
        return False
    try:
        pid = int(run.get("pid"))
    except (TypeError, ValueError):
        return False
    return pid_alive(pid)


def _refuse_executor() -> None:
    if os.environ.get("KERYX_EXECUTOR") == "1":
        raise LoopError("an executor may not change the owner's grants, answers, repository settings or cleanup")


def cmd_cleanup(args) -> int:
    _refuse_executor()
    d = slug_dir(args.slug, must_exist=False)
    targets = _cleanup_targets(args.target)
    repository = main_worktree().name
    grant = _grant_lookup(dict(os.environ), "branch-delete", repository)
    worktree_branches = _worktree_branches()
    main = main_worktree().resolve()
    refused = False
    failed = False
    for folder, record in _cleanup_records(d):
        branch, workspace = record["branch"], record["workspace"]
        if _round_in_flight(folder):
            print(f"kept      {branch}: a round is still running")
            continue
        if branch in targets:
            print(f"kept      {branch}: the cleanup target is never deleted")
            continue
        if not git("rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}", check=False):
            print(f"gone      {branch}: already removed")
            continue
        if not any(_merged(target, branch) for target in targets):
            print(f"kept      {branch}: not merged into {' or '.join(targets)}")
            continue
        checked_out = worktree_branches.get(branch)
        if not _inside_keryx_worktrees(Path(workspace), main):
            print(f"kept      {branch}: {workspace} is not one of keryx's worktrees")
            continue
        if Path(workspace).is_dir():
            if _operation_in_progress(Path(workspace)):
                print(f"kept      {branch}: a rebase, merge or cherry-pick is in progress")
                continue
            if git("status", "--porcelain", cwd=workspace):
                print(f"kept      {branch}: uncommitted changes in {workspace}")
                continue
            if not any(_merged(target, git("rev-parse", "HEAD", cwd=workspace)) for target in targets):
                print(f"kept      {branch}: its checkout is at a commit that is not merged")
                continue
        if checked_out is not None and checked_out.resolve() != Path(workspace).resolve():
            print(f"kept      {branch}: checked out in {checked_out}")
            continue
        if grant != "allow":
            print(f"would remove  {branch} ({workspace})")
            refused = True
            continue
        if args.dry_run:
            print(f"would remove  {branch} ({workspace})")
            continue
        worktree_removed = False
        branch_removed = False
        try:
            if Path(workspace).is_dir():
                git("worktree", "remove", workspace)
            else:
                git("worktree", "prune")
            worktree_removed = True
            git("branch", "-D", branch)
            branch_removed = True
            git("update-ref", "-d", f"refs/keryx/{record.get('slug') or folder.name}")
        except LoopError as exc:
            if worktree_removed:
                print(f"removed   {branch} worktree ({workspace})")
            if branch_removed:
                print(f"removed   {branch}")
            print(f"kept      {branch}: {str(exc).splitlines()[0]}")
            failed = True
            continue
        print(f"removed   {branch} ({workspace})")
        append_log(folder, "cleanup", f"removed {branch}", "the branch was merged and its worktree clean",
                   workspace, "removed")
    if refused:
        print("branch-delete grant: ask — the owner has not allowed removing local branches")
        return 1
    if failed:
        print("cleanup did not finish: git refused a removal")
        return 1
    return 0


def cmd_recall(args) -> int:
    env = dict(os.environ)
    try:
        repository = main_worktree().name
    except LoopError:
        repository = None
    for scope, title in (("user", "user"), ("repo", "this repository")):
        path = memory_file(scope, env)
        if scope == "repo" and path is not None and not path.exists():
            legacy = legacy_memory_file()
            if legacy is not None and legacy.exists():
                path = legacy
        if path is None or not path.exists():
            continue
        print(f"# keryx memory ({title})")
        print(path.read_text().rstrip("\n"))
    settings_path = _repo_settings_path() if repository is not None else None
    if settings_path is not None and settings_path.exists():
        print("# keryx repository settings")
        print("\n".join(_repo_settings_lines(_read_repo_settings())))
    grants_title = repository or "default"
    print(f"# keryx grants ({grants_title})")
    print("\n".join(_grant_lines(env, grants_title)))
    return 0


_OUTCOME_FAILURES = {"ERROR": "error", "STALLED": "stalled", "CANCELLED": "cancelled"}


def _empty_outcome() -> dict:
    return {"slices": 0, "first_pass": 0, "rounds": 0, "error": 0, "stalled": 0, "cancelled": 0}


def _load_object(path: Path) -> dict:
    """A JSON object at path, or {} when the file is missing, unreadable or not an object."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _named(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _prompt_mode(round_dir: Path) -> str:
    """The mode text of the round's brief (see mode_text), else unknown.

    The whole remainder of the line counts, so "TESTS-ONLY then IMPLEMENT" contains IMPLEMENT.
    """
    try:
        return mode_text((round_dir / "prompt.md").read_text(errors="replace")) or "unknown"
    except OSError:
        return "unknown"


def _round_runner(run: dict, agent_runner: str | None) -> str:
    """run.json's runner, else the slug's agent.json runner, else unknown."""
    return _named(run.get("runner")) or agent_runner or "unknown"


def _is_first_pass(seen: list[tuple[str, str]]) -> bool:
    """No FIX round and no ERROR, STALLED or CANCELLED round.

    A round is QA only when the first word of its mode is QA, the same rule as round_modes, and
    then it counts as neither a FIX nor a failure. `FIX (QA findings ...)` is a FIX round.
    """
    for mode, status in seen:
        words = mode.split(None, 1)
        first = words[0].upper() if words else ""
        if first == "QA":
            continue
        if "FIX" in mode or status in _OUTCOME_FAILURES:
            return False
    return True


def _fold_slug(slug: Path, totals: dict[str, dict]) -> None:
    """Count one slug's rounds. A slice needs a FINISHED round whose mode contains IMPLEMENT and is
    attributed to the runner of the last such round."""
    try:
        if not (slug / "rounds").is_dir():
            return
        agent_runner = _named(_load_object(slug / "agent.json").get("runner"))
        seen: list[tuple[str, str, str]] = []
        for folder in rounds(slug):
            run = _load_object(folder / "run.json")
            mode = _prompt_mode(folder)
            status = run.get("status")
            status = status if isinstance(status, str) else ""
            runner = _round_runner(run, agent_runner)
            row = totals.get(runner)
            if row is None:
                row = _empty_outcome()
                totals[runner] = row
            row["rounds"] += 1
            failure = _OUTCOME_FAILURES.get(status)
            if failure:
                row[failure] += 1
            seen.append((mode, status, runner))
    except OSError:
        return
    owner = None
    for mode, status, runner in seen:
        if status == "FINISHED" and "IMPLEMENT" in mode:
            owner = runner
    if owner is None:
        return
    totals[owner]["slices"] += 1
    if _is_first_pass([(mode, status) for mode, status, _runner in seen]):
        totals[owner]["first_pass"] += 1


def _fold_runs(runs: Path, totals: dict[str, dict]) -> None:
    try:
        if not runs.is_dir():
            return
        children = list(runs.iterdir())
    except OSError:
        return
    for slug in children:
        try:
            is_dir = slug.is_dir()
        except OSError:
            continue
        if is_dir:
            _fold_slug(slug, totals)


def _outcome_line(name: str, row: dict) -> str:
    slices, first, n = row["slices"], row["first_pass"], row["rounds"]
    percent = (100 * first + slices // 2) // slices if slices else 0
    per_slice = f"{(n / slices) if slices else 0:.1f}"
    return (f"{name}  first-pass {first}/{slices} ({percent} %)  rounds {n}  "
            f"per slice {per_slice}  error {row['error']}  stalled {row['stalled']}  "
            f"cancelled {row['cancelled']}")


def cmd_outcomes(args) -> int:
    """First-pass acceptance and failures per executor, from the rounds already written.

    A slice is a slug with a FINISHED round whose mode contains IMPLEMENT. It belongs to the
    runner of its last such round. It is first-pass when no round's mode contains FIX and no
    round ended ERROR, STALLED or CANCELLED; a round whose mode is QA is ignored for that check.
    Read-only.
    """
    if args.repo:
        sources = [(path, Path(path) / ".keryx" / "runs") for path in args.repo]
    else:
        runs_root = state_root()
        sources = [(str(runs_root.parent.parent), runs_root)]
    totals: dict[str, dict] = {}
    for _label, runs in sources:
        _fold_runs(runs, totals)
    names = sorted(totals, key=lambda name: (-totals[name]["slices"], name))
    if args.json:
        print(json.dumps({"runners": {name: totals[name] for name in names},
                          "repos": [label for label, _runs in sources]}, indent=2))
        return 0
    for name in names:
        print(_outcome_line(name, totals[name]))
    return 0


def cmd_spend(args) -> int:
    """Run scripts/spend.py beside this file and return its exit code. Its flags are already parsed through."""
    script = Path(__file__).resolve().parent / "spend.py"
    extra = list(getattr(args, "spend_args", None) or [])
    completed = subprocess.run([sys.executable, "-I", str(script), *extra])
    return completed.returncode


def cmd_turn(turn_args: list[str]) -> int:
    """Replace this process with turn.py.

    The caller signals the process it started. The place lock has to live on that
    same pid, and so do the signals the command must see.
    """
    script = Path(__file__).resolve().parent / "turn.py"
    try:
        os.execv(sys.executable, [sys.executable, "-I", str(script), *turn_args])
    except OSError as exc:
        print(f"keryx: cannot run turn ({exc})", file=sys.stderr)
        return 1
    return 1


def _positive_seconds(text: str) -> int:
    """A whole number of seconds, at least 1."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of seconds") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1 second")
    return value


def main(argv=None) -> int:
    # The command after `--` may repeat any keryx flag. Argparse would treat those as ours.
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["turn"]:
        return cmd_turn(raw[1:])
    p = argparse.ArgumentParser(prog="keryx.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("preflight")
    pf.add_argument("--runner", metavar="RUNNER", default="cli",
                    help="cli, cloud, glm, subagent, or a provider declared in config.json")
    su = sub.add_parser("setup")
    su.add_argument("--executors", metavar="LIST", help="save this executor order, e.g. cli,glm,subagent")
    su.add_argument("--order", choices=["ladder", "resets"],
                    help="ladder (the saved order) or resets (the plan that resets soonest first)")
    su.add_argument("--budget", choices=["on", "off"], help="show executor quota in the status block")
    su.add_argument("--reset", action="append", default=None, metavar="RUNNER=WHEN[/EVERY]",
                    help="when RUNNER's plan resets (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ, "
                         "optionally /month or /week); RUNNER=none clears it")
    su.add_argument("--ends", action="append", default=None, metavar="RUNNER=DATE",
                    help="when RUNNER's plan ends (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ); "
                         "a date alone means 23:59:59Z that day; RUNNER=none clears it")
    su.add_argument("--detect", action="store_true", help="print one line per executor: can this machine run it?")
    su.add_argument("--research", metavar="AGENT|none",
                    help="save a research agent (codex), or none so the session researches itself")
    rs = sub.add_parser("research",
                        help="ask the research agent; with none set, the session researches the question itself")
    rs.add_argument("--slug", help="save the answer in this run and log a ground-truth row")
    rs.add_argument("--timeout", type=_positive_seconds, default=900, metavar="SECONDS",
                    help="seconds to wait for the agent (default 900)")
    rs.add_argument("question", metavar="QUESTION")
    ex = sub.add_parser("executors")
    ex.add_argument("--mode", metavar="MODE", help="with the budget on, rank by the cost of a round of this mode")
    ex.add_argument("--size", choices=["S", "M", "L"], default="M", help="the run's size (default M)")
    ex.add_argument("--slug", metavar="SLUG", help="assign this run an arm when its size is in an active trial")
    ex.add_argument("--after", metavar="RUNNER",
                    help="print the next executor after this one that is not at a usage limit (inline = the coordinator)")
    budget = sub.add_parser("budget", help="show how much quota each executor has left")
    budget.add_argument("--json", action="store_true", help="print executor budgets as JSON")
    budget.add_argument("--spend-credit", metavar="NAME",
                        help="spend this ChatGPT login's soonest-expiring reset credit (owner only)")
    outcomes = sub.add_parser("outcomes",
                              help="first-pass acceptance and failures per executor, from the rounds already written")
    outcomes.add_argument("--repo", action="append", default=[], metavar="PATH",
                          help="read PATH/.keryx/runs (no git checkout required there); repeat to add the counts")
    outcomes.add_argument("--json", action="store_true", help="print the counts as JSON")
    rm = sub.add_parser("remember")
    rm.add_argument("--repo", action="store_true", help="save for this repository only")
    rm.add_argument("note")
    sub.add_parser("recall")
    mo = sub.add_parser("models")
    mo.add_argument("--runner", choices=["cli", "cloud", "glm"], default="cli")
    grant = sub.add_parser("grant")
    grant.add_argument("action")
    grant.add_argument("value")
    grant.add_argument("--repo", action="store_true", help="save this grant for this repository only")
    grant.add_argument("--source", required=True, help="the owner's words and date")
    grants = sub.add_parser("grants")
    grants.add_argument("--action")
    ask = sub.add_parser("ask")
    ask.add_argument("--slug", default="owner-inbox")
    ask.add_argument("question")
    ask.add_argument("--option", action="append", default=[])
    ask.add_argument("--recommend")
    ask.add_argument("--blocks")
    answer = sub.add_parser("answer")
    answer.add_argument("--slug", required=True)
    answer.add_argument("row", type=int)
    answer.add_argument("text")
    answer.add_argument("--also", action="append", type=int, default=[], help="close this row with the same answer")
    inbox = sub.add_parser("inbox")
    inbox.add_argument("--all", action="store_true", help="read every repository under the configured roots")
    inbox.add_argument("--limit", type=int, default=20, help="start rows to show per repository (0 shows all)")
    inbox.add_argument("--old", action="store_true", help="also show aged, dated-ahead and deferred follow-ups")
    steps = sub.add_parser("steps")
    steps.add_argument("--slug", required=True)
    steps.add_argument("names", nargs="+", metavar="NAME")
    step = sub.add_parser("step")
    step.add_argument("--slug", required=True)
    step.add_argument("which", metavar="WHICH")
    step.add_argument("status", choices=["done", "running", "todo", "failed"])
    step.add_argument("--note")
    progress = sub.add_parser("progress")
    progress.add_argument("--slug", action="append", default=[],
                          help="the run; give it once per run when the session drives several")
    progress.add_argument("--live")
    progress.add_argument("--next")
    progress.add_argument("--waiting", help="without a run: what waits on the owner (default: Nothing)")
    progress.add_argument("--full", action="store_true")
    repo = sub.add_parser("repo")
    repo.add_argument("--ci", help="the command this repository uses for CI")
    repo.add_argument("--report", choices=["committed", "local"], help="where this repository keeps run reports")
    repo.add_argument("--followup-days", type=int,
                      help="days a safe follow-up stays in the inbox (at least 1)")
    c = sub.add_parser("create")
    c.add_argument("--slug", required=True)
    c.add_argument("--prompt-file", required=True)
    c.add_argument("--runner", metavar="RUNNER", default="cli",
                   help="cli, glm, subagent, cloud, or a provider declared in config.json")
    c.add_argument("--model")
    c.add_argument("--param", action="append", default=[], help="cloud: model parameter id=value, e.g. reasoning_effort=xhigh")
    c.add_argument("--ref", default="main")
    c.add_argument("--escalate", action="store_true",
                   help="also take over a FINISHED round: escalate to the next executor")
    c.add_argument("--mode", choices=["agent", "plan"], default="agent")
    c.add_argument("--image", action="append", default=[], help="cloud: image for the prompt")
    c.add_argument("--env", action="append", default=[], help="cli/glm: extra environment NAME=value for every run, e.g. CARGO_BUILD_JOBS=6")
    c.add_argument("--dry-run", action="store_true")
    c.add_argument("--ignore-limit", action="store_true",
                   help="skip the usage-limit and parallel-cap checks (a limit that lifted early)")
    c.add_argument("--ignore-sandbox-tools", action="store_true",
                   help="vibe: send a brief that names a tool with its own macOS sandbox anyway")
    f = sub.add_parser("followup")
    f.add_argument("--slug", required=True)
    f.add_argument("--prompt-file", required=True)
    f.add_argument("--mode", choices=["agent", "plan"], default="agent")
    f.add_argument("--ignore-limit", action="store_true",
                   help="skip the usage-limit and parallel-cap checks (a limit that lifted early)")
    f.add_argument("--ignore-sandbox-tools", action="store_true",
                   help="vibe: send a brief that names a tool with its own macOS sandbox anyway")
    w = sub.add_parser("wait")
    w.add_argument("--slug", required=True)
    w.add_argument("--timeout", type=int, default=3 * 3600)
    w.add_argument("--stall", type=int, default=STALL_S,
                   help="cli: stop a run silent this many seconds with nothing in flight and no result")
    w.add_argument("--tool-timeout", type=int, default=TOOL_S,
                   help="cli: stop a run when one tool call runs this many seconds")
    w.add_argument("--result-grace", type=int, default=RESULT_GRACE_S,
                   help="cli: seconds a run may stay alive after reporting its result")
    w.add_argument("--rate-wait", type=int, default=120,
                   help="cli: seconds to wait before retrying a provider rate limit")
    w.add_argument("--rate-retries", type=int, default=2,
                   help="cli: how many times to retry a provider rate limit")
    w.add_argument("--no-check", action="store_true",
                   help="do not print the mechanical CHECK block when the round finishes")
    for name in ("status", "fetch", "usage", "cancel", "archive", "scrub"):
        sub.add_parser(name).add_argument("--slug", required=True)
    gt = sub.add_parser("gates")
    gt.add_argument("--slug", required=True)
    gt.add_argument("--ref", help="check this commit instead of the fetched head (e.g. a subagent's branch)")
    lk = sub.add_parser("locked")
    lk.add_argument("--slug", required=True)
    lk.add_argument("--ref", help="check this commit instead of the fetched head (e.g. a subagent's branch)")
    mk = sub.add_parser("mark")
    mk.add_argument("--slug", required=True)
    mk.add_argument("--status", choices=["FINISHED", "ERROR", "STALLED", "CANCELLED"], required=True)
    mk.add_argument("--no-check", action="store_true",
                    help="do not print the mechanical CHECK block")
    lg = sub.add_parser("log")
    lg.add_argument("--slug", required=True)
    lg.add_argument("--from", action="append", default=[], dest="taken_from", metavar="SLUG:ROW",
                    help="close this open follow-up as started as this slug")
    for col in ("phase", "decision", "why", "evidence", "result"):
        lg.add_argument(col)
    rb = sub.add_parser("review-brief")
    rb.add_argument("--slug", required=True)
    rb.add_argument("--base", help="the commit the change starts from, when the slug has no executor loop")
    rb.add_argument("--head", help="the commit to review (default: the head `fetch` recorded)")
    rb.add_argument("--risk", action="store_true",
                    help="auth, money, privacy or outside calls: dispatch a second finder with a security pass")
    rb.add_argument("--hotfix", action="store_true",
                    help="a hotfix: the diff only, P0 and P1 only, on the strongest model")
    rb.add_argument("--extra", help="why another review round is needed after three")
    rep = sub.add_parser("report")
    rep.add_argument("--slug", required=True)
    rep.add_argument("--head", help="the shipped commit (default: HEAD of this checkout, the branch that ships)")
    rep.add_argument("--into", help="write the report into this checkout of the repository")
    fn = sub.add_parser("finish")
    fn.add_argument("--slug", required=True)
    fn.add_argument("--head", help="the shipped commit (default: the head `fetch` recorded)")
    fn.add_argument("--findings-only", action="store_true",
                    help="a findings-only review changes nothing, so no run report is needed")
    fn.add_argument("--qa-only", action="store_true",
                    help="a QA-only run needs its finish row and QA file, not a review or report")
    fn.add_argument("--umbrella", action="store_true",
                    help="finish when every slice has finished; the umbrella itself has no review or report")
    cleanup = sub.add_parser("cleanup")
    cleanup.add_argument("--slug", required=True)
    cleanup.add_argument("--target", help="the branch or commit the executor branches merged into (default: main)")
    cleanup.add_argument("--dry-run", action="store_true", help="print what would be removed; change nothing")
    a = sub.add_parser("artifacts")
    a.add_argument("--slug", required=True)
    a.add_argument("--download", action="store_true")
    # `turn` is dispatched before argparse (see main). This entry only lists it in --help.
    sub.add_parser("turn", help="hold one shared place for a kind, then run a command")
    # spend's own flags (--root, --since, --until, --json) pass through. A subparser with REMAINDER
    # still rejects a leading option, so parse_known_args keeps them and only spend receives them.
    sub.add_parser("spend", help="attribute token spend from local session logs", add_help=False)
    args, unknown = p.parse_known_args(argv)
    if args.cmd == "spend":
        return cmd_spend(argparse.Namespace(spend_args=unknown))
    if unknown:
        p.error("unrecognized arguments: " + " ".join(unknown))
    handler = globals()[f"cmd_{args.cmd.replace('-', '_')}"]
    try:
        # A command may append several batches, sometimes under a lock. Publish once after it returns.
        updates = {}
        token = _summary_updates.set(updates)
        try:
            return handler(args)
        finally:
            _summary_updates.reset(token)
            own_slug = None if args.cmd == "answer" else getattr(args, "slug", None)
            origin = functools.cache(_github_origin)  # A command can publish several runs in this repository.
            for folder, change in updates.items():
                with contextlib.suppress(Exception):
                    _write_summary(folder, claim_lane=folder.name == own_slug, origin=origin, **change)
    except LoopError as exc:
        print(f"keryx: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["_codex-pipe"]:
        sys.exit(_run_codex_pipe(Path(sys.argv[2]), sys.argv[3:]))
    sys.exit(main())
