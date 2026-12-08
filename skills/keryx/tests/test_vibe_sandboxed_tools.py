"""A Vibe round runs inside a sandbox, and macOS starts no second sandbox inside one. A tool that applies its
own (SwiftPM, xcodebuild's package steps, Bazel, Chromium without --no-sandbox) fails there. keryx refuses a brief
that names such a tool before the round exists, and stops a running round at the first such failure; each time
it names the next executor."""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_vibe_runner import VIBE, key_home, live_round, ran, said  # noqa: E402

LADDER = {"executors": ["mistral-vibe-cli", "subagent"], "providers": {"mistral-vibe-cli": VIBE}}
# What the tools print when their own sandbox is refused (seen on macOS, 2026-12-04).
SWIFTPM = ("error: 'pkg': Invalid manifest (compiled with: [\"/Applications/Xcode.app/.../swiftc\"])\n"
           "sandbox-exec: sandbox_apply: Operation not permitted\n")
CHROMIUM = ("sandbox initialization failed: Operation not permitted\n"
            "[1204/142359.053804:ERROR:gpu_process_host.cc:1034] GPU process exited unexpectedly: exit_code=5\n")


def swift_brief(tmp):
    path = Path(tmp) / "swift-brief.md"
    path.write_text("Mode: IMPLEMENT\nGoal: fix the parser.\nDone when: `swift test --filter ParserTests` passes.\n")
    return str(path)


class ToolsWithTheirOwnSandbox(unittest.TestCase):
    def test_a_brief_names_one_by_its_command(self):
        named = (("Run `swift build` first.", "swift build"), ("Done when: swift test --filter A passes", "swift test"),
                 ("use swift  package resolve", "swift package"), ("then `swift run tool`", "swift run"),
                 ("xcodebuild -scheme App test", "xcodebuild"), ("bazel test //...", "bazel"),
                 ("first XcodeBuild, then `swift test`", "xcodebuild"))
        for text, tool in named:
            self.assertEqual(keryx.vibe_sandboxed_tool(text), tool, text)
        for text in ("Refactor the Swift module.", "npx playwright test", "python3 -m unittest",
                     "a swiftly built parser", "the bazelisk docs", ""):
            self.assertIsNone(keryx.vibe_sandboxed_tool(text), text)

    def test_a_tool_output_shows_the_refused_sandbox(self):
        for text in (SWIFTPM, CHROMIUM, "sandbox-exec: sandbox_apply: Operation not permitted"):
            self.assertTrue(keryx.vibe_nested_sandbox(text), text)
        for text in ("cat: vibe.key: Operation not permitted", "the sandbox is fine", "sandbox_apply ok", "", None):
            self.assertFalse(keryx.vibe_nested_sandbox(text), repr(text))


class DispatchRefusesSuchABrief(unittest.TestCase):
    def _create(self, tmp, *extra, runner="mistral-vibe-cli"):
        repo, _, _, head = _two_commit_repo(tmp)
        env = {**machine(tmp, **LADDER), "HOME": str(key_home(tmp))}
        self.launched = []

        def fake_launch(folder, r, agent, prompt, mode):
            self.launched.append(agent.get("ignoreSandboxTools"))
            return DEAD_PID

        with mock.patch.object(keryx, "cli_launch", fake_launch), \
                mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
            code, out, err = cli(repo, ["create", "--slug", "sw", "--runner", runner, "--prompt-file",
                                        swift_brief(tmp), "--ref", head, *extra], env)
        return repo, code, out, err

    def test_create_refuses_before_a_worktree_exists_and_names_the_next_executor(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, code, out, err = self._create(tmp)
            self.assertEqual(code, 1, out + err)
            self.assertIn("swift test", err)
            self.assertIn("next rung: subagent", err)
            self.assertIn("--ignore-sandbox-tools", err)
            self.assertEqual(self.launched, [])
            self.assertFalse((repo / ".worktrees" / "mistral-vibe-cli-sw").exists())
            self.assertFalse((repo / ".keryx" / "runs" / "sw" / "agent.json").exists())

    def test_the_round_can_be_sent_anyway(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, code, out, err = self._create(tmp, "--ignore-sandbox-tools")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(self.launched, [True])
            agent = json.loads((repo / ".keryx" / "runs" / "sw" / "agent.json").read_text())
            self.assertIs(agent["ignoreSandboxTools"], True)

    def test_another_executor_takes_the_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, code, out, err = self._create(tmp, "--dry-run", runner="subagent")
            self.assertEqual(code, 0, out + err)

    def test_followup_refuses_before_it_opens_a_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, base, _ = _two_commit_repo(tmp)
            env = {**machine(tmp, **LADDER), "HOME": str(key_home(tmp))}
            d = repo / ".keryx" / "runs" / "fu"
            (d / "rounds" / "01").mkdir(parents=True)
            (d / "agent.json").write_text(json.dumps(
                {"slug": "fu", "runner": "mistral-vibe-cli", "runnerKind": "vibe", "workspace": str(repo),
                 "branch": "main", "baseSha": base, "model": "zai-glm-5-3", "sessionId": "s-1"}))
            (d / "rounds" / "01" / "run.json").write_text(json.dumps({"pid": DEAD_PID, "status": "FINISHED"}))
            (d / "rounds" / "01" / "exit.code").write_text("0\n")
            argv = ["followup", "--slug", "fu", "--prompt-file", swift_brief(tmp)]
            with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                code, out, err = cli(repo, argv, env)
                self.assertEqual(code, 1, out + err)
                launch.assert_not_called()
                self.assertIn("swift test", err)
                self.assertIn("next rung: subagent", err)
                self.assertFalse((d / "rounds" / "02").exists())
                code, out, err = cli(repo, argv + ["--ignore-sandbox-tools"], env)
                self.assertEqual(code, 0, out + err)
                launch.assert_called_once()
            self.assertIs(json.loads((d / "agent.json").read_text())["ignoreSandboxTools"], True)


class ARunningRoundStopsAtARefusedSandbox(unittest.TestCase):
    def test_wait_stops_the_round_and_names_the_next_executor(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = [said("the brief", "user"), ran("swift build", SWIFTPM)]
            repo, d, proc = live_round(tmp, events, "sleep 60; echo 0 > exit.code", slug="ns")
            started = time.monotonic()
            code, out, err = cli(repo, ["wait", "--slug", "ns"], machine(tmp, **LADDER))
            self.assertEqual(code, 2, out + err)
            self.assertLess(time.monotonic() - started, 30, "stopped at the failure, not after the round's 60 s")
            proc.wait(timeout=10)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual(run["status"], "ERROR")
            self.assertEqual(run["needsOwnSandbox"]["command"], "swift build")
            self.assertIn("sandbox_apply: Operation not permitted", run["needsOwnSandbox"]["evidence"])
            self.assertIn("NEEDS_OWN_SANDBOX", out)
            self.assertIn("next rung: subagent", out)
            self.assertIn("swift build", (d / "rounds" / "01" / "result.md").read_text())

    def test_a_round_that_got_past_it_finishes_as_usual(self):
        # The model found its own way (`swift build --disable-sandbox`): the round's own exit decides.
        with tempfile.TemporaryDirectory() as tmp:
            events = [said("the brief", "user"), ran("swift build", SWIFTPM),
                      ran("swift build --disable-sandbox", "Build complete!\n"), said("Status: DONE")]
            repo, d, proc = live_round(tmp, events, "echo 0 > exit.code", slug="ns")
            proc.wait(timeout=10)
            code, out, err = cli(repo, ["wait", "--slug", "ns"], machine(tmp, **LADDER))
            self.assertEqual(code, 0, out + err)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual(run["status"], "FINISHED")
            self.assertNotIn("needsOwnSandbox", run)

    def test_a_round_sent_anyway_is_not_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = [said("the brief", "user"), ran("swift build", SWIFTPM)]
            repo, d, proc = live_round(tmp, events, "sleep 5; echo 0 > exit.code", slug="ns", ignoreSandboxTools=True)
            code, out, err = cli(repo, ["wait", "--slug", "ns"], machine(tmp, **LADDER))
            proc.wait(timeout=10)
            self.assertEqual(code, 0, out + err)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual(run["status"], "FINISHED")
            self.assertNotIn("NEEDS_OWN_SANDBOX", out)


if __name__ == "__main__":
    unittest.main()
