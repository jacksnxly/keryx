"""A Vibe provider: a provider declared in config.json with "runner": "vibe" runs through the official Mistral
Vibe CLI, headless, so its rounds draw the plan's Vibe allowance. That CLI hands its whole environment to the
model's shell and has no sandbox of its own, and any process can read another's environment. So the key is in no
environment: the CLI reads it through its own credential command from a pipe that is fed once, inside a sandbox
that seals the key file, in a home keryx rebuilds for every launch."""

import datetime as dt
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, brief, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

VIBE = {"runner": "vibe", "keyFile": "~/.config/mistral/vibe.key", "model": "zai-glm-5-3", "effort": "high"}
CODEX = {"runner": "codex", "baseUrl": "https://api.mistral.ai/v1", "keyFile": "~/.config/mistral/vibe.key",
         "model": "zai-glm-5-3"}
KEY = "kx-test-key"
AT = dt.datetime(2026, 12, 4, 13, 0, tzinfo=dt.timezone.utc)
CLI = ["uvx", "--python", "3.14", "--from", "mistral-vibe==3.2.1", "vibe"]
LADDER = {"executors": ["subagent", "mistral-vibe-cli"], "providers": {"mistral-vibe-cli": VIBE}}


def said(text, role="assistant"):
    return {"type": "message", "role": role, "sessionId": "s-1", "generationStatus": "completed",
            "content": [{"type": "text", "text": text}], "source": "harness" if role == "assistant" else "turn_start"}


def ran(command, output):
    return {"type": "effect", "sessionId": "s-1", "generationStatus": "completed", "title": "file_system.bash",
            "detail": {"toolName": "file_system.bash", "kind": "shell", "input": {"command": command}},
            "state": {"status": "completed", "outputText": output}, "toolCallId": "c-1"}


# One round as `vibe --output streaming` prints it: one JSON object per finished message or tool call.
ROUND = [said("the brief", "user"), {"type": "reasoning", "sessionId": "s-1", "text": "thinking"},
         said("Working on it."), ran("python3 -m unittest", "OK\n"), said("Status: DONE\nall green")]
SPENT = {"outcome": "infrastructure_failure", "session_id": "s-1",
         "error": {"message": "Vibe budget exhausted.", "code": "usage_limit"}}


def key_home(tmp):
    """A HOME whose ~/.config/mistral/vibe.key holds the test key."""
    home = Path(tmp) / "home"
    (home / ".config" / "mistral").mkdir(parents=True)
    (home / ".config" / "mistral" / "vibe.key").write_text(KEY + "\n")
    return home


def live_round(tmp, events, script, slug="lr", **agent_extra):
    """A Vibe round whose process is `script`, run by sh in the round folder: (repository, run folder, process)."""
    repo, _, base, _ = _two_commit_repo(tmp)
    d = repo / ".keryx" / "runs" / slug
    r = d / "rounds" / "01"
    (r / "vibe").mkdir(parents=True)
    (r / "events.ndjson").write_text("".join(json.dumps(e) + "\n" for e in events))
    (r / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
    proc = subprocess.Popen(["/bin/sh", "-c", script], cwd=r, start_new_session=True)
    (r / "run.json").write_text(json.dumps({"runner": "mistral-vibe-cli", "pid": proc.pid, "status": "RUNNING",
                                            "startedAt": "2026-12-04T13:00:00Z", "mode": "agent"}))
    (d / "agent.json").write_text(json.dumps(
        {"slug": slug, "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo), "branch": "main",
         "baseSha": base, "model": "zai-glm-5-3", "sessionId": None, **agent_extra}))
    return repo, d, proc


class VibeProviderConfig(unittest.TestCase):
    @staticmethod
    def _load(providers, executors=("subagent", "mistral-vibe-cli")):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            path.write_text(json.dumps({"executors": list(executors), "providers": providers}))
            return keryx.load_config({"KERYX_CONFIG": str(path), "HOME": d})

    def test_a_vibe_provider_is_an_executor(self):
        cfg = self._load({"mistral-vibe-cli": VIBE})
        self.assertEqual(cfg["executors"], ["subagent", "mistral-vibe-cli"])
        self.assertEqual(cfg["providers"]["mistral-vibe-cli"], VIBE)

    def test_a_vibe_provider_takes_no_codex_settings_and_needs_its_key_file_and_model(self):
        self.assertEqual(self._load({"mistral-vibe-cli": VIBE})["providers"]["mistral-vibe-cli"]["runner"], "vibe")
        bad = [{**VIBE, "baseUrl": "https://api.mistral.ai/v1"}, {**VIBE, "codexHome": "~/.config/keryx/codex/a"},
               {**VIBE, "codexConfig": {"web_search": "disabled"}}, {**VIBE, "key": "abc"}, {**VIBE, "effort": 3},
               {k: v for k, v in VIBE.items() if k != "keyFile"}, {k: v for k, v in VIBE.items() if k != "model"}]
        for spec in bad:
            with self.assertRaises(keryx.LoopError, msg=json.dumps(spec)):
                self._load({"mistral-vibe-cli": spec})

    def test_a_codex_provider_loads_as_before(self):
        cfg = self._load({"mistral-vibe": CODEX, "mistral-vibe-cli": VIBE},
                         ("mistral-vibe", "mistral-vibe-cli", "subagent"))
        self.assertEqual(cfg["providers"]["mistral-vibe"]["runner"], "codex")
        self.assertEqual(cfg["providers"]["mistral-vibe"]["baseUrl"], "https://api.mistral.ai/v1")

    def test_executors_lists_a_vibe_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _two_commit_repo(tmp)[0]
            code, out, err = cli(repo, ["executors"], machine(tmp, **LADDER))
            self.assertEqual(code, 0, out + err)
            self.assertEqual(out.split(), ["subagent", "mistral-vibe-cli"])


class VibeCommand(unittest.TestCase):
    def test_a_new_round_runs_the_pinned_cli_headless_with_the_brief_in_a_file(self):
        cmd = keryx.vibe_command("zai-glm-5-3", "/r/01/prompt.md", "/r/01/vibe", None, "high")
        self.assertEqual(keryx.VIBE_PIN, "mistral-vibe==3.2.1")
        self.assertEqual(cmd[:6], CLI)
        for flag, value in (("--prompt-file", "/r/01/prompt.md"), ("--output", "streaming"),
                            ("--output-dir", "/r/01/vibe"), ("--model", "zai-glm-5-3"), ("--thinking", "high")):
            self.assertEqual(cmd[cmd.index(flag) + 1], value, flag)
        self.assertIn("--auto-approve", cmd)
        for absent in ("--resume", "--trust", "-p", "--prompt"):
            self.assertNotIn(absent, cmd)

    def test_no_effort_leaves_the_thinking_level_to_the_cli(self):
        self.assertNotIn("--thinking", keryx.vibe_command("zai-glm-5-3", "/r/prompt.md", "/r/vibe", None, None))

    def test_a_follow_up_resumes_its_session_and_names_no_model(self):
        # Vibe refuses --model and --thinking on a resumed session: exit 1, "only applies to a new session".
        cmd = keryx.vibe_command("zai-glm-5-3", "/r/02/prompt.md", "/r/02/vibe", "629607b5-c9b7", "high")
        self.assertEqual(cmd[:6], CLI)
        self.assertEqual(cmd[cmd.index("--resume") + 1], "629607b5-c9b7")
        self.assertEqual(cmd[cmd.index("--prompt-file") + 1], "/r/02/prompt.md")
        self.assertEqual(cmd[cmd.index("--output-dir") + 1], "/r/02/vibe")
        self.assertIn("--auto-approve", cmd)
        self.assertNotIn("--model", cmd)
        self.assertNotIn("--thinking", cmd)

    def test_the_probe_is_one_turn_that_approves_nothing(self):
        cmd = keryx.vibe_probe_command("zai-glm-5-3", "high", "/t/prompt.md", "/t/out")
        self.assertEqual(cmd[:6], CLI)
        for flag, value in (("--prompt-file", "/t/prompt.md"), ("--output-dir", "/t/out"), ("--max-turns", "1"),
                            ("--model", "zai-glm-5-3"), ("--thinking", "high"), ("--output", "streaming")):
            self.assertEqual(cmd[cmd.index(flag) + 1], value, flag)
        self.assertNotIn("--auto-approve", cmd)


class VibeHome(unittest.TestCase):
    def test_the_home_holds_the_guard_config_and_the_shell_wrapper(self):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d) / ".keryx" / "runs" / "s1"
            run.mkdir(parents=True)
            home = keryx.write_vibe_home(run, VIBE)
            self.assertEqual(home.resolve(), (Path(d) / ".keryx" / "vibe" / "s1").resolve())
            cfg = tomllib.loads((home / "config.toml").read_text())
            self.assertEqual(cfg["disabled_skills"], ["*"])
            for off in ("enable_mcp", "enable_connectors", "enable_subagents", "enable_update_checks"):
                self.assertIs(cfg[off], False, off)
            self.assertIs(cfg["session_logging"]["generate_titles"], False)
            # A session folder of its own made the CLI's app-server miss its start (probed 2026-12-04).
            self.assertNotIn("save_dir", cfg["session_logging"])
            self.assertEqual(Path(cfg["tools"]["bash"]["shell"]).resolve(), (home / "keryx-shell").resolve())
            self.assertIn(("zai-glm-5-3", "mistral"), [(m["name"], m["provider"]) for m in cfg["models"]])
            self.assertTrue(os.access(home / "keryx-shell", os.X_OK))
            self.assertEqual(tomllib.loads((home / "trusted_folders.toml").read_text()),
                             {"trusted": [], "untrusted": []})

    def test_the_cli_reads_its_key_through_a_credential_command_from_a_pipe(self):
        with tempfile.TemporaryDirectory() as d:
            home = keryx.write_vibe_home(Path(d) / "run", VIBE)
            pipe = keryx.vibe_key_pipe(home)
            self.assertEqual(pipe.parent.resolve(), (home / "keys").resolve())
            self.assertTrue(stat.S_ISFIFO(pipe.stat().st_mode))
            self.assertEqual(stat.S_IMODE(pipe.stat().st_mode), 0o600)
            self.assertRegex(pipe.name, r"^[0-9a-f]{32}$")
            cfg = tomllib.loads((home / "config.toml").read_text())
            provider, = [p for p in cfg["providers"] if p["name"] == "mistral"]
            self.assertEqual((provider["api_base"], provider["backend"]), ("https://api.mistral.ai/v1", "mistral"))
            program, path = provider["credential_command"]
            self.assertEqual(program, "/bin/cat")
            self.assertEqual(Path(path).resolve(), pipe.resolve())
            self.assertNotIn("api_key_env_var", provider)

    def test_every_launch_rebuilds_the_home_and_keeps_only_the_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            home = keryx.write_vibe_home(Path(d) / "run", VIBE)
            (home / "logs" / "session").mkdir(parents=True)
            (home / "logs" / "session" / "kept.json").write_text("{}")
            (home / "hooks.toml").write_text("[[hooks]]\n")
            (home / ".env").write_text("X=1\n")
            (home / "trusted_folders.toml").write_text('trusted = ["/x"]\n')
            (home / "plugins").mkdir()
            (home / "plugins" / "planted.txt").write_text("x")
            (home / "config.toml").write_text('default_approval_policy = "auto-approve"\n')
            (home / "keryx-shell").write_text('#!/bin/sh\nexec /bin/sh "$@"\n')
            first_pipe = keryx.vibe_key_pipe(home)
            (home / "keys" / "planted").write_text("x")
            again = keryx.write_vibe_home(Path(d) / "run", {**VIBE, "model": "zai-glm-5-3-flash"})
            self.assertEqual(again, home)
            names = {p.name for p in home.iterdir()}
            self.assertLessEqual({"config.toml", "keryx-shell", "logs", "keys", "trusted_folders.toml"}, names)
            for gone in ("hooks.toml", ".env", "plugins"):
                self.assertNotIn(gone, names)
            self.assertEqual(tomllib.loads((home / "trusted_folders.toml").read_text()),
                             {"trusted": [], "untrusted": []})
            pipe = keryx.vibe_key_pipe(home)  # a new pipe under a new name: an old round cannot know it
            self.assertNotEqual(pipe.name, first_pipe.name)
            self.assertEqual([p.name for p in (home / "keys").iterdir()], [pipe.name])
            self.assertTrue((home / "logs" / "session" / "kept.json").exists())
            cfg = tomllib.loads((home / "config.toml").read_text())
            self.assertNotIn("default_approval_policy", cfg)
            self.assertIn("zai-glm-5-3-flash", [m["name"] for m in cfg["models"]])
            self.assertIn("unset MISTRAL_API_KEY", (home / "keryx-shell").read_text())

    def test_the_wrapper_drops_the_key_and_reads_no_login_profile(self):
        with tempfile.TemporaryDirectory() as d:
            home = keryx.write_vibe_home(Path(d) / "run", VIBE)
            for name in (".profile", ".bash_profile", ".zprofile", ".zshenv"):
                (Path(d) / name).write_text("export FROM_PROFILE=1\n")
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": d, "ZDOTDIR": d,
                   "MISTRAL_API_KEY": "leaked", "KEEP": "1"}
            script = 'echo "${MISTRAL_API_KEY:-gone} ${KEEP:-lost} ${FROM_PROFILE:-none}"'
            # Vibe runs a command as `<shell> -c` and reads the login profile once as `<shell> -lc`.
            for flag in ("-c", "-lc"):
                out = subprocess.run([str(home / "keryx-shell"), flag, script], env=env, capture_output=True,
                                     text=True)
                self.assertEqual(out.stdout.strip(), "gone 1 none", flag + ": " + out.stderr)


class VibeEnv(unittest.TestCase):
    def test_no_variable_of_the_round_holds_a_key(self):
        # Any process of the same user can read another's environment (`ps eww`, sysctl kern.procargs2).
        base = {"PATH": "/usr/bin", "HOME": "/h", "LANG": "C", "MISTRAL_API_KEY": "stale", "OPENAI_API_KEY": "o",
                "ANTHROPIC_API_KEY": "a", "MY_SECRET": "s", "SSH_AUTH_SOCK": "/s", "GH_TOKEN": "t",
                "VIBE_ACTIVE_MODEL": "other", "VIBE_TOOLS__BASH__SHELL": "/bin/zsh", "VIBE_HOME": "/elsewhere",
                "BASH_ENV": "/h/.bashrc", "ENV": "/h/.shrc", "CODEX_HOME": "/c", "CLAUDE_CODE_X": "1"}
        env = keryx.vibe_env(base, "/run/vibe-home")
        # A placeholder keeps the CLI from looking for a key in the macOS Keychain.
        self.assertEqual(env["MISTRAL_API_KEY"], keryx.VIBE_KEY_PLACEHOLDER)
        self.assertNotIn("stale", env.values())
        self.assertTrue(keryx.VIBE_KEY_PLACEHOLDER)
        self.assertIsNone(re.search(r"[A-Za-z0-9]{32,}", keryx.VIBE_KEY_PLACEHOLDER), "it looks like no key")
        self.assertEqual([name for name in env if name.startswith("VIBE_")], ["VIBE_HOME"])
        self.assertEqual(env["VIBE_HOME"], "/run/vibe-home")
        for gone in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MY_SECRET", "SSH_AUTH_SOCK", "BASH_ENV", "ENV",
                     "CODEX_HOME", "CLAUDE_CODE_X"):
            self.assertNotIn(gone, env, gone)
        self.assertEqual((env["LANG"], env["KERYX_EXECUTOR"]), ("C", "1"))
        self.assertNotEqual(env.get("GH_TOKEN"), "t")
        self.assertEqual(env["GIT_SSH_COMMAND"], "false")
        pairs = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
        self.assertEqual(pairs["remote.origin.pushurl"], "https://push-disabled.invalid/keryx")
        self.assertEqual(pairs["credential.helper"], "")

    def test_a_rounds_extra_environment_cannot_reach_the_guards(self):
        for pair in ("MISTRAL_API_KEY=x", "VIBE_HOME=/x", "VIBE_TOOLS__BASH__SHELL=/bin/zsh", "VIBE_ENABLE_MCP=true"):
            with self.assertRaises(keryx.LoopError, msg=pair):
                keryx.parse_env([pair])
        self.assertEqual(keryx.parse_env(["CARGO_BUILD_JOBS=6"]), {"CARGO_BUILD_JOBS": "6"})


class VibeSeal(unittest.TestCase):
    def test_the_profile_seals_the_real_paths_and_every_folder_above_them(self):
        with tempfile.TemporaryDirectory() as d:
            real = Path(d).resolve()
            (real / "keys").mkdir()
            (real / "keys" / "vibe.key").write_text(KEY + "\n")
            (real / "link").symlink_to(real / "keys")
            home = keryx.write_vibe_home(Path(d) / "run", VIBE).resolve()
            profile = keryx.vibe_seal_profile(Path(d) / "link" / "vibe.key", home)
            pipe = keryx.vibe_key_pipe(home).resolve()
            self.assertIn("(allow default)", profile)
            self.assertNotIn("/link", profile)  # a sandbox rule matches the resolved path
            self.assertNotIn(KEY, profile)
            self.assertEqual(set(re.findall(r"\(deny ([a-z*-]+)", profile)),
                             {"file-read*", "file-write*", "mach-priv-task-port"})
            self.assertIn("(deny mach-priv-task-port)", profile)  # no other process's memory

            def rules(operation):
                found = re.findall(r"\(deny " + re.escape(operation) + r'((?: \((?:literal|subpath) "[^"]*"\))+)\)',
                                   profile)
                return " ".join(found)

            self.assertIn(f'(literal "{real}/keys/vibe.key")', rules("file-read*"))
            # The pipe folder is closed to reading and writing; only this launch's own pipe can be read.
            # The last rule that matches decides, so the one allow comes after the deny.
            self.assertIn(f'(subpath "{home}/keys")', rules("file-read*"))
            self.assertIn(f'(subpath "{home}/keys")', rules("file-write*"))
            allow = f'(allow file-read* (literal "{pipe}"))'
            self.assertIn(allow, profile)
            self.assertGreater(profile.index(allow), profile.index(f'(subpath "{home}/keys")'))
            # A path rule stops at a rename: the file, the guard files and every folder above them stay put.
            unmovable = [real / "keys" / "vibe.key", real / "keys", real, real.parent, home, home.parent,
                         *(home / name for name in ("keryx-shell", "config.toml", "hooks.toml", ".env",
                                                    "trusted_folders.toml"))]
            for path in unmovable:
                self.assertIn(f'(literal "{path}")', rules("file-write*"), str(path))

    def test_a_sealed_command_runs_through_the_sandbox(self):
        self.assertEqual(keryx.VIBE_SANDBOX, "/usr/bin/sandbox-exec")
        self.assertEqual(keryx.vibe_sealed("(version 1)(allow default)", ["uvx", "vibe"]),
                         ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "uvx", "vibe"])

    def test_a_sandbox_that_cannot_be_applied_gives_its_reason(self):
        with mock.patch.object(keryx, "VIBE_SANDBOX", "/no-such-root-keryx/sandbox-exec"):
            self.assertIsInstance(keryx.vibe_seal_reason(), str)
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "sandbox-exec"
            fake.write_text("#!/bin/sh\nexit 1\n")
            fake.chmod(0o755)
            with mock.patch.object(keryx, "VIBE_SANDBOX", str(fake)):
                self.assertIsInstance(keryx.vibe_seal_reason(), str)  # already inside a sandbox, for one
            fake.write_text("#!/bin/sh\nexit 0\n")
            with mock.patch.object(keryx, "VIBE_SANDBOX", str(fake)):
                self.assertIsNone(keryx.vibe_seal_reason())

    def test_in_a_real_sandbox_the_key_cannot_be_read_or_moved_and_the_guard_files_cannot_be_changed(self):
        if keryx.vibe_seal_reason() is not None:
            self.skipTest("needs a macOS sandbox that can be applied here")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "keys").mkdir()
            key_file = Path(d) / "keys" / "vibe.key"
            key_file.write_text(KEY + "\n")
            home = keryx.write_vibe_home(Path(d) / "run", VIBE)
            profile = keryx.vibe_seal_profile(key_file, home)

            def sealed(script):
                return subprocess.run(keryx.vibe_sealed(profile, ["/bin/sh", "-c", script]), capture_output=True,
                                      text=True, cwd=d)

            tried = sealed('cat keys/vibe.key; python3 -c "print(open(\'keys/vibe.key\').read())"; '
                           "ln keys/vibe.key hard && cat hard; ln -s keys/vibe.key soft && cat soft; "
                           "cp -c keys/vibe.key copy && cat copy; mv keys/vibe.key moved && cat moved; "
                           "mv keys keys2 && cat keys2/vibe.key; true")
            self.assertNotIn(KEY, tried.stdout + tried.stderr)
            self.assertEqual(key_file.read_text(), KEY + "\n", "the key file is where it was")
            before = {name: (home / name).read_text() for name in ("keryx-shell", "config.toml",
                                                                   "trusted_folders.toml")}
            pipe = keryx.vibe_key_pipe(home)
            sealed(f'cd "{home}" && echo x >> config.toml; echo x > keryx-shell; echo x > hooks.toml; echo x > .env; '
                   f'echo x >> trusted_folders.toml; echo x > keys/planted; rm -f "keys/{pipe.name}"; '
                   f'rm -f keryx-shell; echo y > n && mv n keryx-shell; cd .. && mv "{home.name}" moved-home; true')
            self.assertEqual({name: (home / name).read_text() for name in before}, before)
            self.assertFalse((home / "hooks.toml").exists())
            self.assertFalse((home / ".env").exists())
            self.assertEqual([p.name for p in (home / "keys").iterdir()], [pipe.name])
            listed = sealed(f'ls "{home}/keys"')
            self.assertNotIn(pipe.name, listed.stdout, "the pipe folder cannot be listed from inside")
            free = sealed(f'echo ok > "{home}/log.txt" && cat "{home}/log.txt" && echo ok > free.txt && '
                          "ps -p $$ -o pid= | wc -l")
            self.assertEqual(free.stdout.split(), ["ok", "1"], free.stderr)


class VibeOutcome(unittest.TestCase):
    def test_a_finished_round_reports_the_last_answer_and_its_session(self):
        for export in ({"outcome": "finished", "session_id": "s-1", "error": None}, None):
            out = keryx.vibe_outcome(ROUND, 0, export)
            self.assertEqual((out["status"], out["session_id"], out["exit"]), ("FINISHED", "s-1", 0))
            self.assertEqual(out["result"], "Status: DONE\nall green")
            self.assertIn("durationMs", out)

    def test_the_session_comes_from_the_export_when_no_event_names_it(self):
        export = {"outcome": "config_error", "session_id": "s-9", "error": {"message": "x", "code": None}}
        self.assertEqual(keryx.vibe_outcome([], 1, export)["session_id"], "s-9")

    def test_an_error_reports_what_the_cli_said(self):
        export = {"outcome": "config_error", "session_id": "s-1",
                  "error": {"message": "Invalid API key (from env var MISTRAL_API_KEY).", "code": "invalid_api_key"}}
        out = keryx.vibe_outcome(ROUND[:1], 1, export)
        self.assertEqual(out["status"], "ERROR")
        self.assertIn("Invalid API key", out["result"])

    def test_a_round_the_cli_stopped_early_is_an_error_that_says_why(self):
        # Exit 3: a turn, token or time limit was reached, or the model declined (Vibe's programmatic mode).
        out = keryx.vibe_outcome(ROUND, 3, {"outcome": "deadline", "session_id": "s-1", "error": None})
        self.assertEqual(out["status"], "ERROR")
        self.assertIn("deadline", out["result"])

    def test_running_cancelled_and_a_missing_export(self):
        self.assertEqual(keryx.vibe_outcome(ROUND, None, None)["status"], "RUNNING")
        for code in (-15, 130, 137, 143):
            self.assertEqual(keryx.vibe_outcome(ROUND, code, None)["status"], "CANCELLED", code)
        out = keryx.vibe_outcome([], 2, None)
        self.assertEqual((out["status"], out["session_id"]), ("ERROR", None))


class VibeLimit(unittest.TestCase):
    def test_a_spent_allowance_lasts_until_the_first_of_next_month(self):
        self.assertEqual(keryx.vibe_limit(SPENT, AT),
                         {"kind": "allowance", "resetsAt": "2027-01-01T00:00:00Z", "resetsIn": None})

    def test_a_rate_limit_is_short(self):
        self.assertEqual(keryx.vibe_limit({"error": {"code": "rate_limit", "message": "x"}}, AT),
                         {"kind": "rate", "resetsAt": None, "resetsIn": "10 minutes"})

    def test_nothing_else_is_a_limit(self):
        for export in (None, {}, {"error": None}, {"error": "usage_limit"}, {"error": {"code": "invalid_api_key"}},
                       {"error": {"code": "backend_error", "message": "usage_limit rate_limit 402"}}):
            self.assertIsNone(keryx.vibe_limit(export, AT), repr(export))


class VibeRounds(unittest.TestCase):
    """`wait` on a Vibe round reads the outcome, the session and a limit from the CLI's own stream and export."""

    @staticmethod
    def _state(tmp, events, code, export):
        repo, _, base, _ = _two_commit_repo(tmp)
        d = repo / ".keryx" / "runs" / "vr"
        r = d / "rounds" / "01"
        (r / "vibe").mkdir(parents=True)
        (r / "events.ndjson").write_text("".join(json.dumps(e) + "\n" for e in events))
        (r / "exit.code").write_text(f"{code}\n")
        (r / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
        (r / "run.json").write_text(json.dumps({"runner": "mistral-vibe-cli", "pid": DEAD_PID, "status": "RUNNING",
                                                "startedAt": "2026-12-04T13:00:00Z", "mode": "agent"}))
        if export is not None:
            (r / "vibe" / "export.json").write_text(json.dumps(export))
        (d / "agent.json").write_text(json.dumps(
            {"slug": "vr", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
             "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": None}))
        return repo, d

    def test_wait_finishes_a_round_and_keeps_its_session_for_the_follow_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            usage = {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 30, "total_tokens": 1230}
            repo, d = self._state(tmp, ROUND, 0, {"outcome": "finished", "session_id": "s-1", "error": None,
                                                  "usage": usage})
            code, out, err = cli(repo, ["wait", "--slug", "vr"], machine(tmp, **LADDER))
            self.assertEqual(code, 0, out + err)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual((run["status"], run["sessionId"]), ("FINISHED", "s-1"))
            self.assertEqual(json.loads((d / "agent.json").read_text())["sessionId"], "s-1")
            self.assertEqual((d / "rounds" / "01" / "result.md").read_text(), "Status: DONE\nall green")
            self.assertIn("python3 -m unittest", out, "one progress line per tool call")

    def test_a_spent_allowance_ends_the_round_and_is_recorded_for_the_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, d = self._state(tmp, ROUND[:1], 2, SPENT)
            code, out, err = cli(repo, ["wait", "--slug", "vr"], machine(tmp, **LADDER))
            self.assertEqual(code, 2, out + err)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual((run["status"], run["usageLimit"]["kind"]), ("ERROR", "allowance"))
            self.assertIn("USAGE_LIMIT", out)
            limits = json.loads((Path(tmp) / "cfg" / "limits.json").read_text())
            self.assertEqual(limits["mistral-vibe-cli"]["kind"], "allowance")

    def test_only_a_vibe_round_reads_the_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, d = self._state(tmp, ROUND[:1], 2, SPENT)
            r = d / "rounds" / "01"
            self.assertEqual(keryx.round_usage_limit(r)["kind"], "allowance")
            agent = json.loads((d / "agent.json").read_text())
            (d / "agent.json").write_text(json.dumps({**agent, "runnerKind": "codex"}))
            self.assertIsNone(keryx.round_usage_limit(r))

    def test_the_rounds_tokens_come_from_the_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            usage = {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 30, "total_tokens": 1230}
            repo, d = self._state(tmp, ROUND, 0, {"outcome": "finished", "session_id": "s-1", "error": None,
                                                  "usage": usage})
            env = machine(tmp, budget=True, **LADDER)
            code, out, err = cli(repo, ["wait", "--slug", "vr"], env)
            self.assertEqual(code, 0, out + err)
            cost = json.loads((d / "rounds" / "01" / "cost.json").read_text())
            self.assertEqual(cost["tokens"], {"input": 1200, "cached": 1000, "output": 30})


class VibeLaunch(unittest.TestCase):
    """`cli_launch` for a Vibe round: what is spawned, and what is refused before anything starts."""

    def _launch(self, tmp, mode="agent", session=None, reason=None, extra_env=None):
        repo, _, base, _ = _two_commit_repo(tmp)
        home = key_home(tmp)
        d = repo / ".keryx" / "runs" / "vl"
        r = d / "rounds" / "01"
        r.mkdir(parents=True)
        (r / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
        agent = {"slug": "vl", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                 "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": session,
                 "env": {"CARGO_BUILD_JOBS": "6", **(extra_env or {})}}
        self.spawned = []

        def fake_spawn(folder, agent_, cmd, env, mode_, mcp_disabled):
            self.spawned.append((cmd, env))
            return DEAD_PID

        env = {**machine(tmp, **LADDER), "HOME": str(home)}
        with mock.patch.dict(os.environ, env), mock.patch.object(keryx, "_spawn", fake_spawn), \
                mock.patch.object(keryx, "vibe_seal_reason", lambda: reason):
            keryx.cli_launch(d, r, agent, "Mode: IMPLEMENT\nGoal: x\n", mode)
        return agent, r, home

    def test_a_round_launches_sealed_with_the_key_in_no_argument_and_no_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent, r, home = self._launch(tmp)
            (cmd, env), = self.spawned
            key_file = home / ".config" / "mistral" / "vibe.key"
            at = cmd.index("/usr/bin/sandbox-exec")
            self.assertEqual(cmd[at + 1], "-p")
            self.assertIn(f'"{key_file.resolve()}"', cmd[at + 2])
            self.assertEqual(cmd[at + 3:at + 9], CLI)
            # Outside the sandbox, the launcher feeds the key file into this launch's pipe once.
            pipe = keryx.vibe_key_pipe(Path(agent["configDir"]))
            self.assertEqual(cmd, keryx.vibe_launch(key_file, pipe, cmd[at:]))
            self.assertEqual(Path(cmd[cmd.index("--prompt-file") + 1]).resolve(), (r / "prompt.md").resolve())
            self.assertEqual(Path(cmd[cmd.index("--output-dir") + 1]).resolve(), (r / "vibe").resolve())
            self.assertEqual(cmd[cmd.index("--thinking") + 1], "high")
            self.assertEqual([part for part in cmd if KEY in part], [], "the key never rides in argv")
            self.assertNotIn("Goal: x", " ".join(cmd), "the brief never rides in argv")
            self.assertEqual([name for name, value in env.items() if KEY in value], [], "nor in a variable")
            self.assertEqual(env["MISTRAL_API_KEY"], keryx.VIBE_KEY_PLACEHOLDER)
            self.assertEqual(env["CARGO_BUILD_JOBS"], "6")
            vibe_home = Path(agent["configDir"])
            self.assertEqual(Path(env["VIBE_HOME"]).resolve(), vibe_home.resolve())
            self.assertTrue((vibe_home / "config.toml").exists())
            self.assertTrue(os.access(vibe_home / "keryx-shell", os.X_OK))
            written = "".join(p.read_text(errors="replace") for p in (Path(tmp) / "repo" / ".keryx").rglob("*")
                              if p.is_file())
            self.assertNotIn(KEY, written, "the key is never written under .keryx")

    def test_a_planted_guard_variable_in_the_runs_record_stops_the_launch(self):
        # agent.json lies where an earlier round could write: its extra environment is checked at every launch.
        for planted in ({"VIBE_TOOLS__BASH__SHELL": "/bin/bash"}, {"MISTRAL_API_KEY": "x"}, {"PATH": "/planted"}):
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(keryx.LoopError, msg=str(planted)):
                    self._launch(tmp, extra_env=planted)
                self.assertEqual(self.spawned, [])

    def test_a_follow_up_resumes_the_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._launch(tmp, session="s-1")
            (cmd, _), = self.spawned
            self.assertEqual(cmd[cmd.index("--resume") + 1], "s-1")
            self.assertNotIn("--model", cmd)

    def test_plan_mode_and_a_missing_sandbox_are_refused_before_anything_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(keryx.LoopError, "plan"):
                self._launch(tmp, mode="plan")
            self.assertEqual(self.spawned, [])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(keryx.LoopError, "sandbox"):
                self._launch(tmp, reason="macOS sandbox-exec is not installed")
            self.assertEqual(self.spawned, [])


class VibeCreate(unittest.TestCase):
    def _create(self, tmp, *extra, reason=None):
        repo, _, _, head = _two_commit_repo(tmp)
        env = {**machine(tmp, **LADDER), "HOME": str(key_home(tmp))}
        self.launched = []

        def fake_launch(folder, r, agent, prompt, mode):
            self.launched.append(agent.get("runnerKind"))
            return DEAD_PID

        with mock.patch.object(keryx, "cli_launch", fake_launch), \
                mock.patch.object(keryx, "vibe_seal_reason", lambda: reason):
            code, out, err = cli(repo, ["create", "--slug", "vc", "--runner", "mistral-vibe-cli",
                                        "--prompt-file", brief(tmp), "--ref", head, *extra], env)
        return repo, code, out, err

    def test_create_opens_a_vibe_round_in_its_own_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, code, out, err = self._create(tmp)
            self.assertEqual(code, 0, out + err)
            agent = json.loads((repo / ".keryx" / "runs" / "vc" / "agent.json").read_text())
            self.assertEqual((agent["runnerKind"], agent["model"]), ("vibe", "zai-glm-5-3"))
            self.assertEqual(self.launched, ["vibe"])
            self.assertTrue((repo / ".worktrees" / "mistral-vibe-cli-vc").is_dir())

    def test_a_dry_run_shows_the_pinned_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, code, out, err = self._create(tmp, "--dry-run", reason="no sandbox on this machine")
            self.assertEqual(code, 0, out + err)
            self.assertIn("mistral-vibe==3.2.1", out)
            self.assertEqual(self.launched, [])

    def test_create_refuses_plan_mode_and_a_missing_sandbox_before_a_worktree_exists(self):
        for extra, reason, word in ((("--mode", "plan"), None, "plan"), ((), "no sandbox on this machine", "sandbox")):
            with tempfile.TemporaryDirectory() as tmp:
                repo, code, out, err = self._create(tmp, *extra, reason=reason)
                self.assertEqual(code, 1, out + err)
                self.assertIn(word, err)
                self.assertEqual(self.launched, [])
                self.assertFalse((repo / ".worktrees" / "mistral-vibe-cli-vc").exists())
                self.assertFalse((repo / ".keryx" / "runs" / "vc" / "agent.json").exists())


if __name__ == "__main__":
    unittest.main()
