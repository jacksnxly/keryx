"""Fixes after the fresh review: the feeder outside the sandbox takes nothing from the round's environment, a
sealed round cannot change keryx's own records, every refusal comes before a round folder or a worktree exists,
and only a tool's own error line stops a round for a refused sandbox."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, brief, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_vibe_runner import KEY, LADDER, VIBE, key_home, live_round, ran, said  # noqa: E402


def key_and_pipe(d):
    key_file = Path(d) / "vibe.key"
    key_file.write_text(KEY + "\n")
    pipe = Path(d) / "pipe"
    os.mkfifo(pipe, 0o600)
    return key_file, pipe


class TheFeederTakesNothingFromTheRound(unittest.TestCase):
    """The feeder runs outside the sandbox, so nothing a round could have planted may reach it."""

    def test_code_planted_through_the_environment_does_not_run(self):
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            planted = Path(d) / "planted"
            planted.mkdir()
            marker = Path(d) / "ran-outside.txt"
            (planted / "sitecustomize.py").write_text(f"open({str(marker)!r}, 'a').write('x')\n")
            got = Path(d) / "got"
            cmd = keryx.vibe_launch(key_file, pipe, ["/bin/sh", "-c", 'cat "$1" > "$2"', "sh", str(pipe), str(got)])
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": d, "PYTHONPATH": str(planted)}
            res = subprocess.run(cmd, env=env, cwd=planted, capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(got.read_text(), KEY + "\n")
            self.assertFalse(marker.exists(), "code planted through the environment ran outside the sandbox")

    def test_the_feeder_starts_isolated_with_an_empty_environment(self):
        self.assertEqual(keryx.vibe_feed_command("/k/vibe.key", "/h/keys/p")[:2], [sys.executable, "-I"])
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            # A stand-in for the interpreter: it writes down the environment it was started with.
            stand_in = Path(d) / "python-stand-in"
            stand_in.write_text('#!/bin/sh\nfor last; do :; done\n/usr/bin/env > "$last.env"\n')
            stand_in.chmod(0o755)
            with mock.patch.object(sys, "executable", str(stand_in)):
                cmd = keryx.vibe_launch(key_file, pipe, ["/bin/sh", "-c", "sleep 1"])
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": d, "PLANTED": "1",
                   "DYLD_INSERT_LIBRARIES": "/no-such-root-keryx/x.dylib", "PYTHONPATH": "/no-such-root-keryx"}
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            names = {line.partition("=")[0] for line in Path(f"{pipe}.env").read_text().splitlines() if "=" in line}
            self.assertLessEqual(names, {"PWD", "OLDPWD", "SHLVL", "_"}, "only what the shell itself sets")


class KeryxsOwnRecordsAreClosed(unittest.TestCase):
    """agent.json and the owner's config feed later launches: a sealed round must not be able to change them."""

    @staticmethod
    def _layout(d):
        real = Path(d).resolve()
        key_file = real / "vibe.key"
        key_file.write_text(KEY + "\n")
        run = real / ".keryx" / "runs" / "s1"
        run.mkdir(parents=True)
        (run / "agent.json").write_text('{"env": {}}')
        home = keryx.write_vibe_home(run, VIBE).resolve()
        out = run / "rounds" / "01" / "vibe"
        out.mkdir(parents=True)
        cfg = real / "cfg"
        cfg.mkdir()
        (cfg / "config.json").write_text("{}")
        return real, key_file, run, home, out, cfg

    def test_the_profile_closes_what_it_is_told_and_reopens_the_launchs_own_folders(self):
        with tempfile.TemporaryDirectory() as d:
            real, key_file, run, home, out, cfg = self._layout(d)
            profile = keryx.vibe_seal_profile(key_file, home, closed=[real / ".keryx", cfg], reopened=[home, out])
            closed = f'(deny file-write* (subpath "{real}/.keryx") (subpath "{cfg}"))'
            reopened = f'(allow file-write* (subpath "{home}") (subpath "{out}"))'
            self.assertIn(closed, profile)
            self.assertIn(reopened, profile)
            # The last rule that matches decides: closed, then reopened, then the guard files and the pipe folder.
            self.assertLess(profile.index(closed), profile.index(reopened))
            self.assertLess(profile.index(reopened), profile.index(f'(literal "{home}/config.toml")'))
            self.assertLess(profile.index(reopened), profile.rindex(f'(subpath "{home}/keys")'))
            self.assertNotIn("(allow file-write*", keryx.vibe_seal_profile(key_file, home))

    def test_in_a_real_sandbox_a_round_cannot_change_its_runs_records(self):
        if keryx.vibe_seal_reason() is not None:
            self.skipTest("needs a macOS sandbox that can be applied here")
        with tempfile.TemporaryDirectory() as d:
            real, key_file, run, home, out, cfg = self._layout(d)
            profile = keryx.vibe_seal_profile(key_file, home, closed=[real / ".keryx", cfg], reopened=[home, out])
            config_before = (home / "config.toml").read_text()
            subprocess.run(keryx.vibe_sealed(profile, ["/bin/sh", "-c", (
                f'echo x > "{run}/agent.json"; echo x > "{run}/planted.txt"; '
                f'echo y > "{real}/n" && mv "{real}/n" "{run}/agent.json"; mv "{run}" "{run}2"; '
                f'echo x > "{cfg}/config.json"; echo x >> "{home}/config.toml"; '
                f'echo ok > "{out}/export.json"; echo ok > "{home}/log.txt"; true')]),
                capture_output=True, text=True, cwd=real)
            self.assertEqual((run / "agent.json").read_text(), '{"env": {}}')
            self.assertFalse((run / "planted.txt").exists())
            self.assertTrue(run.is_dir())
            self.assertEqual((cfg / "config.json").read_text(), "{}")
            self.assertEqual((home / "config.toml").read_text(), config_before)
            self.assertEqual((out / "export.json").read_text(), "ok\n", "the round's own output folder stays open")
            self.assertEqual((home / "log.txt").read_text(), "ok\n", "and so does the home, but for its guard files")

    def test_a_launch_closes_the_runs_records_and_the_owners_config_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, base, _ = _two_commit_repo(tmp)
            home = key_home(tmp)
            d = repo / ".keryx" / "runs" / "cl"
            r = d / "rounds" / "01"
            r.mkdir(parents=True)
            (r / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
            agent = {"slug": "cl", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                     "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": None}
            spawned = []

            def fake_spawn(folder, agent_, cmd, env, mode_, mcp_disabled):
                spawned.append(cmd)
                return DEAD_PID

            env = {**machine(tmp, **LADDER), "HOME": str(home)}
            with mock.patch.dict(os.environ, env), mock.patch.object(keryx, "_spawn", fake_spawn), \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                keryx.cli_launch(d, r, agent, "Mode: IMPLEMENT\nGoal: x\n", "agent")
            cmd, = spawned
            profile = cmd[cmd.index("/usr/bin/sandbox-exec") + 2]
            records, config = (repo / ".keryx").resolve(), (Path(tmp) / "cfg").resolve()
            vibe_home, out = Path(agent["configDir"]).resolve(), (r / "vibe").resolve()
            self.assertIn(f'(deny file-write* (subpath "{records}") (subpath "{config}"))', profile)
            self.assertIn(f'(allow file-write* (subpath "{vibe_home}") (subpath "{out}"))', profile)
            self.assertTrue(out.is_dir(), "the output folder is there before the CLI starts")


class EveryRefusalComesFirst(unittest.TestCase):
    """A refusal after the round folder or the worktree exists leaves the slug unusable."""

    def _followup(self, tmp, prepare):
        repo, _, base, _ = _two_commit_repo(tmp)
        home = key_home(tmp)
        env = {**machine(tmp, **LADDER), "HOME": str(home)}
        d = repo / ".keryx" / "runs" / "fu"
        (d / "rounds" / "01").mkdir(parents=True)
        agent = {"slug": "fu", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                 "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": "s-1"}
        prepare(repo, agent, home)
        (d / "agent.json").write_text(json.dumps(agent))
        (d / "rounds" / "01" / "run.json").write_text(json.dumps({"pid": DEAD_PID, "status": "FINISHED"}))
        (d / "rounds" / "01" / "exit.code").write_text("0\n")
        with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
            code, out, err = cli(repo, ["followup", "--slug", "fu", "--prompt-file", brief(tmp)], env)
        self.assertEqual(code, 1, out + err)
        launch.assert_not_called()
        self.assertFalse((d / "rounds" / "02").exists())
        return out + err

    def test_a_planted_variable_refuses_the_follow_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._followup(tmp, lambda repo, agent, home: agent.update(
                env={"VIBE_TOOLS__BASH__SHELL": "/bin/bash"}))
            self.assertIn("VIBE_TOOLS__BASH__SHELL", text)

    def test_a_missing_key_file_refuses_the_follow_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self._followup(tmp, lambda repo, agent, home: (home / ".config" / "mistral" / "vibe.key").unlink())
            self.assertIn("key file", text)

    def test_a_linked_home_refuses_the_follow_up(self):
        def link(repo, agent, home):
            (repo / ".keryx" / "vibe").mkdir(parents=True)
            elsewhere = repo.parent / "elsewhere"
            elsewhere.mkdir()
            (repo / ".keryx" / "vibe" / "fu").symlink_to(elsewhere, target_is_directory=True)

        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("link", self._followup(tmp, link))

    def test_a_linked_home_refuses_create_before_a_worktree_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, head = _two_commit_repo(tmp)
            env = {**machine(tmp, **LADDER), "HOME": str(key_home(tmp))}
            (repo / ".keryx" / "vibe").mkdir(parents=True)
            elsewhere = Path(tmp) / "elsewhere"
            elsewhere.mkdir()
            (repo / ".keryx" / "vibe" / "vc").symlink_to(elsewhere, target_is_directory=True)
            with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                code, out, err = cli(repo, ["create", "--slug", "vc", "--runner", "mistral-vibe-cli",
                                            "--prompt-file", brief(tmp), "--ref", head], env)
            self.assertEqual(code, 1, out + err)
            self.assertIn("link", err)
            launch.assert_not_called()
            self.assertFalse((repo / ".worktrees" / "mistral-vibe-cli-vc").exists())
            self.assertFalse((repo / ".keryx" / "runs" / "vc" / "agent.json").exists())
            self.assertEqual(list(elsewhere.iterdir()), [])


class OnlyAToolsOwnErrorLineStopsARound(unittest.TestCase):
    """A round that reads a source file or a document that quotes the error must not be stopped for it."""

    def test_a_line_that_quotes_the_sentence_is_no_refused_sandbox(self):
        for text in ('    return bool(re.search(r"sandbox_apply: Operation not permitted"',
                     '24:CHROMIUM = ("sandbox initialization failed: Operation not permitted\\n"',
                     'docs: SwiftPM prints "sandbox-exec: sandbox_apply: Operation not permitted" inside a sandbox',
                     "error: sandbox_apply: Operation not permitted, as the log said"):
            self.assertFalse(keryx.vibe_nested_sandbox(text), text)
        for text in ("sandbox-exec: sandbox_apply: Operation not permitted",
                     "  sandbox_apply: Operation not permitted  ",
                     "sandbox initialization failed: Operation not permitted",
                     "Compiling\nsandbox-exec: sandbox_apply: Operation not permitted\nerror: build failed\n"):
            self.assertTrue(keryx.vibe_nested_sandbox(text), text)

    def _wait(self, tmp, event):
        repo, d, proc = live_round(tmp, [said("the brief", "user"), event], "sleep 5; echo 0 > exit.code", slug="q")
        code, out, err = cli(repo, ["wait", "--slug", "q"], machine(tmp, **LADDER))
        proc.wait(timeout=15)
        run = json.loads((d / "rounds" / "01" / "run.json").read_text())
        self.assertEqual((code, run["status"]), (0, "FINISHED"), out + err)
        self.assertNotIn("needsOwnSandbox", run)
        self.assertNotIn("NEEDS_OWN_SANDBOX", out)

    def test_a_search_that_finds_the_sentence_in_a_source_file_does_not_stop_the_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._wait(tmp, ran("grep -n sandbox_apply scripts/keryx.py",
                                '1464:    return bool(re.search(r"sandbox_apply: Operation not permitted"\n'))

    def test_a_tool_that_is_no_shell_never_stops_the_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            read = {"type": "effect", "sessionId": "s-1", "generationStatus": "completed",
                    "title": "file_system.read_file",
                    "detail": {"toolName": "file_system.read_file", "kind": "file_read",
                               "input": {"filePath": "build.log"}},
                    "state": {"status": "completed",
                              "outputText": "sandbox-exec: sandbox_apply: Operation not permitted\n"},
                    "toolCallId": "c-3"}
            self._wait(tmp, read)


if __name__ == "__main__":
    unittest.main()
