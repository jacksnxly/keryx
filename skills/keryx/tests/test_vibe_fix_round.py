"""Fixes after the coordinator's read of the second round: the feeder writes the key into a pipe and into nothing
else, a round's own model is the one its home declares, and a failed tool call's error message counts for the
stop at a refused sandbox."""

import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_vibe_runner import KEY, VIBE, key_home, live_round, said  # noqa: E402

LADDER = {"executors": ["mistral-vibe-cli", "subagent"], "providers": {"mistral-vibe-cli": VIBE}}


def failed(command, message):
    """A tool call that failed, as `vibe --output streaming` prints it: the reason is in state.error.message."""
    return {"type": "effect", "sessionId": "s-1", "generationStatus": "completed", "title": "file_system.bash",
            "detail": {"toolName": "file_system.bash", "kind": "shell", "input": {"command": command}},
            "state": {"status": "failed", "outputText": "",
                      "error": {"message": message, "code": "tool_failed", "details": None}},
            "toolCallId": "c-2"}


class TheFeederWritesIntoAPipeOnly(unittest.TestCase):
    """Whatever sits where the pipe should be, the key goes into a pipe or nowhere."""

    def _feed(self, d, target):
        key_file = Path(d) / "vibe.key"
        key_file.write_text(KEY + "\n")
        return subprocess.run(keryx.vibe_feed_command(key_file, target), capture_output=True, text=True,
                              timeout=30, stdin=subprocess.DEVNULL)

    def test_a_file_in_the_pipes_place_gets_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "pipe"
            target.write_text("planted\n")
            res = self._feed(d, target)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(target.read_text(), "planted\n")
            self.assertNotIn(KEY, res.stdout + res.stderr)

    def test_a_missing_pipe_is_not_created(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "pipe"
            res = self._feed(d, target)
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(os.path.lexists(target))
            self.assertNotIn(KEY, res.stdout + res.stderr)

    def test_a_link_to_a_file_gets_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            readable = Path(d) / "readable.txt"
            readable.write_text("")
            target = Path(d) / "pipe"
            target.symlink_to(readable)
            res = self._feed(d, target)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(readable.read_text(), "")
            self.assertNotIn(KEY, res.stdout + res.stderr)


class ARoundsOwnModel(unittest.TestCase):
    def test_the_home_declares_the_model_the_round_runs(self):
        # `create --model` may name another model than the provider's own; the CLI knows only the models its
        # config declares, and refuses an unknown one before the round starts.
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, base, _ = _two_commit_repo(tmp)
            home = key_home(tmp)
            d = repo / ".keryx" / "runs" / "om"
            r = d / "rounds" / "01"
            r.mkdir(parents=True)
            (r / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
            agent = {"slug": "om", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                     "branch": "main", "baseSha": base, "model": "zai-glm-5-3-flash", "sessionId": None}
            spawned = []

            def fake_spawn(folder, agent_, cmd, env, mode_, mcp_disabled):
                spawned.append(cmd)
                return DEAD_PID

            env = {**machine(tmp, **LADDER), "HOME": str(home)}
            with mock.patch.dict(os.environ, env), mock.patch.object(keryx, "_spawn", fake_spawn), \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                keryx.cli_launch(d, r, agent, "Mode: IMPLEMENT\nGoal: x\n", "agent")
            cmd, = spawned
            self.assertEqual(cmd[cmd.index("--model") + 1], "zai-glm-5-3-flash")
            cfg = tomllib.loads((Path(agent["configDir"]) / "config.toml").read_text())
            self.assertEqual([(m["name"], m["provider"]) for m in cfg["models"]], [("zai-glm-5-3-flash", "mistral")])


class AFailedCallCounts(unittest.TestCase):
    def test_wait_stops_at_a_failed_call_whose_error_shows_the_refused_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = [said("the brief", "user"),
                      failed("npx playwright test", "sandbox initialization failed: Operation not permitted")]
            repo, d, proc = live_round(tmp, events, "sleep 60; echo 0 > exit.code", slug="fc")
            started = time.monotonic()
            code, out, err = cli(repo, ["wait", "--slug", "fc"], machine(tmp, **LADDER))
            self.assertEqual(code, 2, out + err)
            self.assertLess(time.monotonic() - started, 30)
            proc.wait(timeout=10)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual(run["status"], "ERROR")
            self.assertEqual(run["needsOwnSandbox"]["command"], "npx playwright test")
            self.assertIn("sandbox initialization failed", run["needsOwnSandbox"]["evidence"])
            self.assertIn("next rung: subagent", out)

    def test_a_failed_call_with_another_reason_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = [said("the brief", "user"), failed("cat missing.txt", "No such file or directory"),
                      said("Status: DONE")]
            repo, d, proc = live_round(tmp, events, "echo 0 > exit.code", slug="fc")
            proc.wait(timeout=10)
            code, out, err = cli(repo, ["wait", "--slug", "fc"], machine(tmp, **LADDER))
            self.assertEqual(code, 0, out + err)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual(run["status"], "FINISHED")
            self.assertNotIn("needsOwnSandbox", run)


if __name__ == "__main__":
    unittest.main()
