"""The part of a Vibe launch that runs outside the sandbox takes nothing a round could have planted: no program
found through the round's PATH, and the feeder exactly as keryx defines it. And a keryx config folder that would
close the round's own worktree is refused before anything exists."""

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
from test_field_adapter import DEAD_PID, brief, cli  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_vibe_runner import KEY, VIBE, key_home  # noqa: E402


def key_and_pipe(d):
    key_file = Path(d) / "vibe.key"
    key_file.write_text(KEY + "\n")
    pipe = Path(d) / "pipe"
    os.mkfifo(pipe, 0o600)
    return key_file, pipe


# A reader that never hangs: it holds the pipe open without waiting for a writer, and gives up after ten seconds.
READER = ("import os, sys, time\n"
          "fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK)\n"
          "data, end = b'', time.time() + 10\n"
          "while time.time() < end and not data.endswith(b'\\n'):\n"
          "    try:\n"
          "        data += os.read(fd, 4096)\n"
          "    except BlockingIOError:\n"
          "        pass\n"
          "    time.sleep(0.05)\n"
          "open(sys.argv[2], 'wb').write(data)\n")


def planted_tools(d):
    """A folder of programs a round could have left first on the PATH; each one leaves a mark when it runs."""
    tools = Path(d) / "planted-bin"
    tools.mkdir()
    marker = Path(d) / "ran-outside.txt"
    for name in ("env", "rm", "kill", "wait", "cat", "sh", "python3", "sandbox-exec"):
        (tools / name).write_text(f'#!/bin/sh\necho {name} >> "{marker}"\n')
        (tools / name).chmod(0o755)
    return tools, marker


class TheLauncherUsesNoProgramFromThePath(unittest.TestCase):
    def test_a_launch_runs_none_of_the_programs_planted_on_the_path(self):
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            tools, marker = planted_tools(d)
            got = Path(d) / "got"
            cmd = keryx.vibe_launch(key_file, pipe, [sys.executable, "-c", READER, str(pipe), str(got)])
            env = {"PATH": f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": d}
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(got.read_text(), KEY + "\n")
            self.assertFalse(os.path.lexists(pipe))
            self.assertFalse(marker.exists(), "a program planted on the PATH ran outside the sandbox")

    def test_cleaning_up_after_a_command_that_never_read_runs_none_of_them_either(self):
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            tools, marker = planted_tools(d)
            env = {"PATH": f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": d}
            res = subprocess.run(keryx.vibe_launch(key_file, pipe, ["/bin/sh", "-c", "exit 3"]), env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 3, res.stderr)
            self.assertFalse(os.path.lexists(pipe), "the launcher itself removes a pipe nobody read")
            self.assertFalse(marker.exists(), "a program planted on the PATH ran outside the sandbox")

    def test_the_launcher_starts_the_feeder_exactly_as_keryx_defines_it(self):
        # One definition of the feeder (isolated mode included), not a second spelling inside the launcher.
        sealed = ["/usr/bin/sandbox-exec", "-p", "x", "uvx"]
        cmd = keryx.vibe_launch("/k/vibe.key", "/h/keys/p", sealed)
        feed = keryx.vibe_feed_command("/k/vibe.key", "/h/keys/p")
        self.assertEqual(cmd[:2], ["/bin/sh", "-c"])
        found = [i for i in range(len(cmd)) if cmd[i:i + len(feed)] == feed]
        self.assertEqual(len(found), 1, "the feeder's own words, as vibe_feed_command gives them")
        self.assertEqual(cmd[found[0] + len(feed):], sealed)


class AConfigFolderAroundTheWorktree(unittest.TestCase):
    """A Vibe round closes the folder of the keryx config to writing. When that folder holds the round's own
    worktree (a config file kept in the repository, a relative KERYX_CONFIG), the round could write nothing:
    keryx says so before a worktree or a round folder exists."""

    @staticmethod
    def _machine(tmp):
        repo, _, base, head = _two_commit_repo(tmp)
        config = repo / "keryx-config.json"
        config.write_text(json.dumps({"executors": ["mistral-vibe-cli", "subagent"],
                                      "providers": {"mistral-vibe-cli": VIBE}}))
        return repo, base, head, {"KERYX_CONFIG": str(config), "HOME": str(key_home(tmp))}

    def test_create_refuses_before_a_worktree_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head, env = self._machine(tmp)
            with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                code, out, err = cli(repo, ["create", "--slug", "cf", "--runner", "mistral-vibe-cli",
                                            "--prompt-file", brief(tmp), "--ref", head], env)
            self.assertEqual(code, 1, out + err)
            self.assertIn("keryx config", err)
            self.assertIn("worktree", err)
            launch.assert_not_called()
            self.assertFalse((repo / ".worktrees" / "mistral-vibe-cli-cf").exists())
            self.assertFalse((repo / ".keryx" / "runs" / "cf" / "agent.json").exists())

    def test_followup_refuses_before_it_opens_a_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head, env = self._machine(tmp)
            d = repo / ".keryx" / "runs" / "cf"
            (d / "rounds" / "01").mkdir(parents=True)
            (d / "agent.json").write_text(json.dumps(
                {"slug": "cf", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                 "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": "s-1"}))
            (d / "rounds" / "01" / "run.json").write_text(json.dumps({"pid": DEAD_PID, "status": "FINISHED"}))
            (d / "rounds" / "01" / "exit.code").write_text("0\n")
            with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                code, out, err = cli(repo, ["followup", "--slug", "cf", "--prompt-file", brief(tmp)], env)
            self.assertEqual(code, 1, out + err)
            self.assertIn("keryx config", err)
            launch.assert_not_called()
            self.assertFalse((d / "rounds" / "02").exists())

    def test_a_launch_refuses_as_the_last_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head, env = self._machine(tmp)
            d = repo / ".keryx" / "runs" / "cf"
            r = d / "rounds" / "01"
            r.mkdir(parents=True)
            (r / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
            agent = {"slug": "cf", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                     "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": None}
            with mock.patch.dict(os.environ, env), mock.patch.object(keryx, "_spawn") as spawn, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                with self.assertRaisesRegex(keryx.LoopError, "keryx config"):
                    keryx.cli_launch(d, r, agent, "Mode: IMPLEMENT\nGoal: x\n", "agent")
            spawn.assert_not_called()

    def test_a_config_folder_of_its_own_is_no_obstacle(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base, head, env = self._machine(tmp)
            apart = Path(tmp) / "cfg"
            apart.mkdir()
            (apart / "config.json").write_text((repo / "keryx-config.json").read_text())
            env = {**env, "KERYX_CONFIG": str(apart / "config.json")}
            with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                code, out, err = cli(repo, ["create", "--slug", "ok", "--runner", "mistral-vibe-cli",
                                            "--prompt-file", brief(tmp), "--ref", head], env)
            self.assertEqual(code, 0, out + err)
            launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
