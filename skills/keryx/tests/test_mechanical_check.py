"""A finished local round prints one CHECK block from wait, and a broken lock does not change the exit code."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

FAILED = [{"type": "thread.started", "thread_id": "t-1"}, {"type": "turn.started"},
          {"type": "turn.failed", "error": {"message": "exceeded retry limit, last status: 429 Too Many Requests"}}]
DONE = [{"type": "thread.started", "thread_id": "t-1"}, {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "i", "type": "agent_message", "text": "Status: DONE"}},
        {"type": "turn.completed"}]
ID = ["-c", "user.email=t@t", "-c", "user.name=t"]


def _round(folder, events, code):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "events.ndjson").write_text("".join(json.dumps(event) + "\n" for event in events))
    (folder / "exit.code").write_text(f"{code}\n")
    (folder / "run.json").write_text(json.dumps(
        {"runner": "mv", "pid": DEAD_PID, "status": "RUNNING", "startedAt": "2026-11-11T00:00:00Z",
         "mode": "agent"}))


def _running(tmp, slug="wc"):
    """A codex round that is still RUNNING, with a rate-limit failure already on disk."""
    repo, _, base, head = _two_commit_repo(tmp)
    d = repo / ".keryx" / "runs" / slug
    _round(d / "rounds" / "01", FAILED, 1)
    (d / "rounds" / "01" / "prompt.md").write_text("Mode: IMPLEMENT\nGoal: x\n")
    (d / "agent.json").write_text(json.dumps(
        {"slug": slug, "runner": "mv", "runnerKind": "codex", "workspace": str(repo), "branch": "main",
         "baseSha": base, "model": "m", "sessionId": None}))
    return repo, d, base, head


def _subagent(tmp, slug="wc"):
    repo = _two_commit_repo(tmp)[0]
    env = machine(tmp)
    brief = Path(tmp) / "brief.md"
    brief.write_text("Mode: IMPLEMENT\nGoal: x\n")
    code, _, err = cli(repo, ["log", "--slug", slug, "size", "M", "slice", "-", "-"], env)
    assert code == 0, err
    code, _, err = cli(repo, ["create", "--slug", slug, "--runner", "subagent", "--prompt-file", str(brief)], env)
    assert code == 0, err
    d = repo / ".keryx" / "runs" / slug
    agent = json.loads((d / "agent.json").read_text())
    return repo, env, d, Path(agent["workspace"])


class WaitPrintsTheCheck(unittest.TestCase):
    def test_wait_prints_a_check_block_and_no_check_skips_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, d, _, head = _running(tmp)

            def fake_launch(folder, r, agent, prompt, mode):
                _round(r, DONE, 0)
                return DEAD_PID

            with mock.patch.object(keryx, "cli_launch", fake_launch):
                code, out, err = cli(repo, ["wait", "--slug", "wc", "--rate-wait", "0"], machine(tmp))
            self.assertEqual(code, 0, out + err)
            self.assertIn("CHECK", out)
            self.assertIn(head[:12], out)
            self.assertIn("re-run the tests in", out)
            log = (d / "decisions.tsv").read_text()
            self.assertIn("fetched", log)
            self.assertIn("gate check", log)
            self.assertNotIn(" | ", out[out.index("CHECK"):])

        with tempfile.TemporaryDirectory() as tmp:
            repo, d, _, _ = _running(tmp)

            def fake_launch(folder, r, agent, prompt, mode):
                _round(r, DONE, 0)
                return DEAD_PID

            with mock.patch.object(keryx, "cli_launch", fake_launch):
                code, out, err = cli(repo, ["wait", "--slug", "wc", "--no-check", "--rate-wait", "0"], machine(tmp))
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("CHECK", out)
            self.assertNotIn("fetched", (d / "decisions.tsv").read_text())

    def test_a_changed_lock_is_named_and_wait_still_returns_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, d, _, _ = _running(tmp)
            (d / "locked").mkdir()
            (d / "locked" / "01.json").write_text(json.dumps(
                {"path": "app.py", "block": "def missing():\n    return 0"}))

            def fake_launch(folder, r, agent, prompt, mode):
                _round(r, DONE, 0)
                return DEAD_PID

            with mock.patch.object(keryx, "cli_launch", fake_launch):
                code, out, err = cli(repo, ["wait", "--slug", "wc", "--rate-wait", "0"], machine(tmp))
            self.assertEqual(code, 0, out + err)
            self.assertIn("CHANGED", out)
            self.assertIn("app.py", out)
            self.assertEqual(json.loads((d / "rounds" / "02" / "run.json").read_text())["status"], "FINISHED")
            self.assertIn("locked-test check", (d / "decisions.tsv").read_text())

    def test_a_missing_locked_file_is_named_and_wait_still_returns_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, d, _, _ = _running(tmp)
            (d / "locked").mkdir()
            (d / "locked" / "01.json").write_text(json.dumps({"path": "no-such.py", "block": "x"}))

            def fake_launch(folder, r, agent, prompt, mode):
                _round(r, DONE, 0)
                return DEAD_PID

            with mock.patch.object(keryx, "cli_launch", fake_launch):
                code, out, err = cli(repo, ["wait", "--slug", "wc", "--rate-wait", "0"], machine(tmp))
            self.assertEqual(code, 0, out + err)
            self.assertIn("MISSING", out)
            self.assertIn("no-such.py", out)


class CheckSurvivesABrokenRound(unittest.TestCase):
    def test_a_missing_worktree_skips_the_check_and_keeps_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, wt = _subagent(tmp)
            subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)], check=True)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertIn("CHECK skipped:", out)
            self.assertEqual(json.loads((d / "rounds" / "01" / "run.json").read_text())["status"], "FINISHED")

    def test_a_slug_with_no_base_skips_the_check_and_keeps_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, _ = _subagent(tmp)
            agent = json.loads((d / "agent.json").read_text())
            del agent["baseSha"]
            (d / "agent.json").write_text(json.dumps(agent))
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertIn("CHECK skipped:", out)
            self.assertIn("LoopError", out)
            self.assertEqual(json.loads((d / "rounds" / "01" / "run.json").read_text())["status"], "FINISHED")
            self.assertFalse((d / "head.txt").exists())

    def test_a_slice_reads_its_parents_locks(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, _, _ = _subagent(tmp, "big-api")
            runs = repo / ".keryx" / "runs"
            (runs / "big" / "locked").mkdir(parents=True)
            (runs / "big" / "PLAN.md").write_text("## Slices\n- big-api: owns the API\n")
            (runs / "big" / "locked" / "01.json").write_text(json.dumps(
                {"path": "app.py", "block": "def f():\n    return 2"}))
            code, out, err = cli(repo, ["mark", "--slug", "big-api", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertIn("1/1 intact", out)

    def test_the_diff_line_is_only_the_shortstat(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, _, wt = _subagent(tmp)
            for n in range(40):
                (wt / f"f{n}.txt").write_text("x\n")
            subprocess.run(["git", "-C", str(wt), "add", "."], check=True)
            subprocess.run(["git", "-C", str(wt), *ID, "commit", "-q", "-m", "feat: many"], check=True)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            block = out[out.index("CHECK"):]
            diff_lines = [line for line in block.splitlines() if line.strip().startswith("diff")]
            self.assertEqual(len(diff_lines), 1)
            self.assertIn("files changed", diff_lines[0])
            self.assertNotIn(" | ", block)

    def test_a_gate_file_is_named_in_the_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, _, wt = _subagent(tmp)
            (wt / ".importlinter").write_text("[importlinter]\n")
            subprocess.run(["git", "-C", str(wt), "add", ".importlinter"], check=True)
            subprocess.run(["git", "-C", str(wt), *ID, "commit", "-q", "-m", "chore: gate"], check=True)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertIn("GATE .importlinter", out)


class TrailerWording(unittest.TestCase):
    def test_one_commit_is_singular_and_zero_is_none(self):
        self.assertEqual(keryx._trailer_line(0), "none")
        self.assertEqual(keryx._trailer_line(1),
                         "1 commit with an attribution line — run keryx.py scrub")
        self.assertEqual(keryx._trailer_line(2),
                         "2 commits with an attribution line — run keryx.py scrub")


if __name__ == "__main__":
    unittest.main()
