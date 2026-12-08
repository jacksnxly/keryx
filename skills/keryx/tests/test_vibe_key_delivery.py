"""How a Vibe round gets its key, and what the adapter does around it: a launcher outside the sandbox feeds the
key file into the launch's pipe once; a stand-in CLI gets the key through its credential command and nowhere else;
a home that is a link is never emptied; follow-ups refuse before a round folder exists; and a round that prints
nothing while a command runs is not taken for a stalled one."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, brief, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_vibe_runner import KEY, LADDER, VIBE, key_home, live_round, ran, said  # noqa: E402

# A stand-in for `uvx … vibe`: it does with its config what the CLI does with a credential command, and
# records what it saw in $SEEN_FILE.
STAND_IN = """#!{python}
import json, os, subprocess, sys, time, tomllib
args = sys.argv[1:]
out = args[args.index("--output-dir") + 1]
os.makedirs(out, exist_ok=True)
with open(os.path.join(os.environ["VIBE_HOME"], "config.toml"), "rb") as fh:
    config = tomllib.load(fh)
command = [p for p in config["providers"] if p["name"] == "mistral"][0]["credential_command"]
token = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
for _ in range(100):  # the feeder removes the pipe once it has written
    if not os.path.lexists(command[1]):
        break
    time.sleep(0.1)
gone = not os.path.lexists(command[1])
again = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL) if gone else None
with open(os.environ["SEEN_FILE"], "w") as fh:
    json.dump({{"token": token, "pipe_gone": gone, "second_read": [again.returncode, again.stdout] if again else None,
               "variables_holding_it": [k for k, v in os.environ.items() if token.strip() and token.strip() in v],
               "MISTRAL_API_KEY": os.environ.get("MISTRAL_API_KEY"), "argv": args}}, fh)
print(json.dumps({{"type": "message", "role": "assistant", "sessionId": "s-e2e",
                  "content": [{{"type": "text", "text": "Status: DONE"}}]}}), flush=True)
with open(os.path.join(out, "export.json"), "w") as fh:
    json.dump({{"outcome": "finished", "session_id": "s-e2e", "error": None,
               "usage": {{"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 2}}}}, fh)
"""
# A stand-in for the sandbox that seals nothing: sandbox-exec -p <profile> <command…>
PASS_THROUGH = '#!/bin/sh\nshift 2\nexec "$@"\n'


def key_and_pipe(d):
    key_file = Path(d) / "vibe.key"
    key_file.write_text("  " + KEY + "\n\n")
    pipe = Path(d) / "pipe"
    os.mkfifo(pipe, 0o600)
    return key_file, pipe


class TheLauncherFeedsThePipeOnce(unittest.TestCase):
    def test_the_command_reads_the_key_once_and_keeps_its_own_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            got = Path(d) / "got"
            reader = ('cat "$1" > "$2"; i=0; while [ -e "$1" ] && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i+1)); done; '
                      '[ -e "$1" ] && echo still > "$2.still"; exit 7')
            cmd = keryx.vibe_launch(key_file, pipe, ["/bin/sh", "-c", reader, "sh", str(pipe), str(got)])
            self.assertEqual([part for part in cmd if KEY in part], [], "the key is in no argument")
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 7, res.stderr)
            self.assertEqual(got.read_text(), KEY + "\n", "one bearer token alone on one line")
            self.assertFalse((Path(d) / "got.still").exists(), "the pipe is gone once it has been read")
            self.assertFalse(os.path.lexists(pipe))

    def test_a_command_that_never_reads_leaves_no_feeder_and_no_pipe(self):
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            res = subprocess.run(keryx.vibe_launch(key_file, pipe, ["/bin/sh", "-c", "exit 3"]),
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 3, res.stderr)
            self.assertFalse(os.path.lexists(pipe))
            time.sleep(0.5)
            listing = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
            self.assertNotIn(str(pipe), listing, "nothing is left waiting to hand the key to a later reader")

    def test_the_feeder_is_one_process_that_gets_only_paths(self):
        with tempfile.TemporaryDirectory() as d:
            key_file, pipe = key_and_pipe(d)
            feed = keryx.vibe_feed_command(key_file, pipe)
            self.assertEqual(feed[0], sys.executable)
            self.assertEqual(feed[-2:], [str(key_file), str(pipe)])
            self.assertEqual([part for part in feed if KEY in part], [])
            reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)  # a reader lets the feeder's open through
            try:
                feeder = subprocess.Popen(feed, stdin=subprocess.DEVNULL)
                self.assertEqual(feeder.wait(timeout=30), 0)
                self.assertEqual(os.read(reader, 4096), (KEY + "\n").encode())
            finally:
                os.close(reader)
            self.assertFalse(os.path.lexists(pipe))


class ARoundEndToEnd(unittest.TestCase):
    """`create` and `wait` with a stand-in CLI and a stand-in sandbox: nothing in the launch path is mocked."""

    def test_the_cli_gets_the_key_through_its_credential_command_and_nowhere_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, head = _two_commit_repo(tmp)
            home = key_home(tmp)
            tools = Path(tmp) / "bin"
            tools.mkdir()
            for name, text in (("uvx", STAND_IN.format(python=sys.executable)), ("sandbox-exec", PASS_THROUGH)):
                (tools / name).write_text(text)
                (tools / name).chmod(0o755)
            seen = Path(tmp) / "seen.json"
            env = {**machine(tmp, **LADDER), "HOME": str(home),
                   "PATH": f"{tools}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}"}
            with mock.patch.object(keryx, "VIBE_SANDBOX", str(tools / "sandbox-exec")):
                code, out, err = cli(repo, ["create", "--slug", "e2e", "--runner", "mistral-vibe-cli",
                                            "--prompt-file", brief(tmp), "--ref", head,
                                            "--env", f"SEEN_FILE={seen}"], env)
                self.assertEqual(code, 0, out + err)
            code, out, err = cli(repo, ["wait", "--slug", "e2e"], env)
            self.assertEqual(code, 0, out + err)
            saw = json.loads(seen.read_text())
            self.assertEqual(saw["token"], KEY + "\n")
            self.assertEqual(saw["variables_holding_it"], [])
            self.assertEqual(saw["MISTRAL_API_KEY"], keryx.VIBE_KEY_PLACEHOLDER)
            self.assertEqual([part for part in saw["argv"] if KEY in part], [])
            self.assertTrue(saw["pipe_gone"])
            self.assertNotEqual(saw["second_read"][0], 0, "a second read gets nothing")
            self.assertEqual(saw["second_read"][1], "")
            d = repo / ".keryx" / "runs" / "e2e"
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual((run["status"], run["sessionId"]), ("FINISHED", "s-e2e"))
            self.assertEqual((d / "rounds" / "01" / "result.md").read_text(), "Status: DONE")
            self.assertEqual(list((repo / ".keryx" / "vibe" / "e2e" / "keys").iterdir()), [])
            written = "".join(p.read_text(errors="replace") for p in (repo / ".keryx").rglob("*") if p.is_file())
            self.assertNotIn(KEY, written, "the key is never written under .keryx")


class AHomeThatIsALink(unittest.TestCase):
    def test_it_is_refused_before_anything_is_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d) / ".keryx" / "runs" / "s1"
            run.mkdir(parents=True)
            precious = Path(d) / "precious"
            precious.mkdir()
            (precious / "keep.txt").write_text("keep")
            (Path(d) / ".keryx" / "vibe").mkdir()
            (Path(d) / ".keryx" / "vibe" / "s1").symlink_to(precious, target_is_directory=True)
            with self.assertRaisesRegex(keryx.LoopError, "link"):
                keryx.write_vibe_home(run, VIBE)
            self.assertEqual((precious / "keep.txt").read_text(), "keep")
            self.assertEqual([p.name for p in precious.iterdir()], ["keep.txt"])

    def test_a_linked_folder_above_the_home_is_refused_too(self):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d) / ".keryx" / "runs" / "s1"
            run.mkdir(parents=True)
            elsewhere = Path(d) / "elsewhere"
            (elsewhere / "s1").mkdir(parents=True)
            (elsewhere / "s1" / "keep.txt").write_text("keep")
            (Path(d) / ".keryx" / "vibe").symlink_to(elsewhere, target_is_directory=True)
            with self.assertRaisesRegex(keryx.LoopError, "link"):
                keryx.write_vibe_home(run, VIBE)
            self.assertEqual((elsewhere / "s1" / "keep.txt").read_text(), "keep")


class FollowUpsRefuseBeforeARoundExists(unittest.TestCase):
    def _followup(self, tmp, *extra, reason=None):
        repo, _, base, _ = _two_commit_repo(tmp)
        env = {**machine(tmp, **LADDER), "HOME": str(key_home(tmp))}
        d = repo / ".keryx" / "runs" / "fu"
        (d / "rounds" / "01").mkdir(parents=True)
        (d / "agent.json").write_text(json.dumps(
            {"slug": "fu", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
             "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": "s-1"}))
        (d / "rounds" / "01" / "run.json").write_text(json.dumps({"pid": DEAD_PID, "status": "FINISHED"}))
        (d / "rounds" / "01" / "exit.code").write_text("0\n")
        with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                mock.patch.object(keryx, "vibe_seal_reason", lambda: reason):
            code, out, err = cli(repo, ["followup", "--slug", "fu", "--prompt-file", brief(tmp), *extra], env)
        return d, code, out + err, launch

    def test_plan_mode_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, code, text, launch = self._followup(tmp, "--mode", "plan")
            self.assertEqual(code, 1, text)
            self.assertIn("plan", text)
            launch.assert_not_called()
            self.assertFalse((d / "rounds" / "02").exists())

    def test_a_missing_sandbox_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, code, text, launch = self._followup(tmp, reason="no sandbox on this machine")
            self.assertEqual(code, 1, text)
            self.assertIn("no sandbox on this machine", text)
            launch.assert_not_called()
            self.assertFalse((d / "rounds" / "02").exists())

    def test_a_plain_follow_up_opens_its_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, code, text, launch = self._followup(tmp)
            self.assertEqual(code, 0, text)
            launch.assert_called_once()
            self.assertTrue((d / "rounds" / "02" / "prompt.md").exists())


class ARoundThatSaysNothing(unittest.TestCase):
    """The CLI prints a tool call only when it has ended, so a long command looks like silence: for a Vibe
    round, silence counts against the limit of one tool call (an hour), not the ten silent minutes."""

    def _wait(self, tmp, silent_for, script):
        events = [said("the brief", "user"), ran("cargo build", "Compiling\n")]
        repo, d, proc = live_round(tmp, events, script)
        then = time.time() - silent_for
        os.utime(d / "rounds" / "01" / "events.ndjson", (then, then))
        code, out, err = cli(repo, ["wait", "--slug", "lr"], machine(tmp, **LADDER))
        proc.wait(timeout=15)
        return code, out + err, json.loads((d / "rounds" / "01" / "run.json").read_text())

    def test_twenty_silent_minutes_are_a_command_at_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, text, run = self._wait(tmp, 20 * 60, "sleep 4; echo 0 > exit.code")
            self.assertEqual(code, 0, text)
            self.assertEqual(run["status"], "FINISHED")

    def test_silence_past_the_limit_of_one_tool_call_stops_the_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, text, run = self._wait(tmp, 61 * 60, "sleep 60; echo 0 > exit.code")
            self.assertEqual(code, 4, text)
            self.assertEqual(run["status"], "STALLED")


if __name__ == "__main__":
    unittest.main()
