"""A plan with an end date: from that moment its executor is left out everywhere, a failed round on its last day
retires it at once, and the next executor carries on from the work the failed round had not committed."""

import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import brief, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

UTC = dt.timezone.utc


def ends_in(hours):
    return (dt.datetime.now(UTC) + dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


class PlanEnd(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name
        self.repo, self.git, self.base, self.head = _two_commit_repo(self.tmp)
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")

    def env(self, **config):
        return machine(self.tmp, executors=["cli", "subagent"], **config)

    def limits(self):
        path = Path(self.tmp) / "cfg" / "limits.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def test_setup_saves_and_clears_an_end(self):
        env = self.env()
        self.assertEqual(cli(self.repo, ["setup", "--ends", "cli=2026-12-23"], env)[0], 0)
        saved = json.loads(Path(env["KERYX_CONFIG"]).read_text())
        self.assertEqual(saved["ends"], {"cli": "2026-12-23T23:59:59Z"})  # a date alone is its whole last day
        self.assertEqual(saved["executors"], ["cli", "subagent"])
        self.assertEqual(cli(self.repo, ["setup", "--ends", "cli=none"], env)[0], 0)
        self.assertNotIn("cli", json.loads(Path(env["KERYX_CONFIG"]).read_text()).get("ends", {}))
        for bad in ("cli=soon", "cli", "=2026-12-23", "nobody=2026-12-23"):
            with self.subTest(bad=bad):
                self.assertNotEqual(cli(self.repo, ["setup", "--ends", bad], env)[0], 0)

    def test_an_ended_plan_is_left_out_and_refused(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        code, out, err = cli(self.repo, ["executors"], env)
        self.assertEqual((code, out.split()), (0, ["subagent"]))
        self.assertIn("cli: plan ended 2026-01-01T00:00:00Z", err)
        self.assertEqual(cli(self.repo, ["executors", "--after", "codex-x"], env)[1].split()[0], "subagent")
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "cli", "--ref", self.head,
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 1)
        self.assertIn("plan ended", out + err)
        self.assertIn("next rung: subagent", out + err)
        self.assertFalse((self.repo / ".keryx" / "runs" / "s" / "rounds").exists())

    def test_a_plan_still_running_is_used(self):
        env = self.env(ends={"cli": ends_in(48)})
        self.assertEqual(cli(self.repo, ["executors"], env)[1].split(), ["cli", "subagent"])

    def test_a_malformed_end_is_no_end(self):
        for ends in ({"cli": "soon"}, {"cli": 5}, [], "x"):
            with self.subTest(ends=ends):
                self.assertEqual(cli(self.repo, ["executors"], self.env(ends=ends))[1].split(), ["cli", "subagent"])

    def failed_round(self, env, status="ERROR", text="The service refused the request."):
        """A cli round that ended by itself with exit code 1 and left one change, one new and one deleted file."""
        d = self.repo / ".keryx" / "runs" / "s"
        work = self.repo / ".worktrees" / "cursor-s"
        (self.repo / ".keryx").mkdir(exist_ok=True)
        (self.repo / ".keryx" / ".gitignore").write_text("*\n")
        self.git("worktree", "add", "-q", "-b", "cursor/s", str(work), self.head)
        r = d / "rounds" / "01"
        r.mkdir(parents=True)
        (r / "prompt.md").write_text("Mode: IMPLEMENT\n")
        (r / "events.ndjson").write_text("")
        (r / "stderr.log").write_text(text + "\n")
        (r / "exit.code").write_text("1\n")
        (r / "run.json").write_text(json.dumps({"runner": "cli", "status": status, "pid": 2 ** 22 + 7, "mode": "agent",
                                                "startedAt": "2026-12-20T00:00:00Z"}))
        (d / "agent.json").write_text(json.dumps({
            "slug": "s", "runner": "cli", "workspace": str(work), "branch": "cursor/s", "baseSha": self.head,
            "baseRef": "main", "model": "m", "sessionId": None, "createdAt": "2026-12-20T00:00:00Z", "env": {}}))
        (work / "app.py").write_text("def f():\n    return 3\n")
        (work / "new file.py").write_text("x = 1\n")
        (work / "CLAUDE.md").unlink()
        return d, work

    def test_a_failure_on_the_last_day_retires_the_plan(self):
        env = self.env(ends={"cli": ends_in(5)})
        self.failed_round(env, status="RUNNING")
        code, out, _ = cli(self.repo, ["wait", "--slug", "s"], env)
        self.assertEqual(code, 2)
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        self.assertIn("keryx.py create --slug s --runner subagent", out)
        self.assertEqual(cli(self.repo, ["executors"], env)[1].split(), ["subagent"])

    def test_a_failure_before_the_last_day_does_not(self):
        env = self.env(ends={"cli": ends_in(48)})
        self.failed_round(env, status="RUNNING")
        _, out, _ = cli(self.repo, ["wait", "--slug", "s"], env)
        self.assertEqual(self.limits(), {})
        self.assertIn("keryx.py create --slug s --runner subagent", out)

    def test_the_next_executor_gets_the_uncommitted_work(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        d, work = self.failed_round(env)
        before = subprocess.run(["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True).stdout
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "subagent",
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        new = Path(json.loads((d / "agent.json").read_text())["workspace"])
        self.assertNotEqual(new, work)
        self.assertEqual((new / "app.py").read_text(), "def f():\n    return 3\n")
        self.assertEqual((new / "new file.py").read_text(), "x = 1\n")
        self.assertFalse((new / "CLAUDE.md").exists())
        self.assertIn("carried   3 uncommitted files", out)
        self.assertIn("carried 3 uncommitted files", (d / "decisions.tsv").read_text())
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=new, capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, self.head)  # carried as uncommitted work, never as a commit
        after = subprocess.run(["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True).stdout
        self.assertEqual(after, before)  # the failed executor's folder is left exactly as it was

    def test_a_cancelled_round_carries_nothing_but_says_so(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        d, work = self.failed_round(env, status="CANCELLED")
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "subagent",
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        new = Path(json.loads((d / "agent.json").read_text())["workspace"])
        self.assertEqual((new / "app.py").read_text(), "def f():\n    return 2\n")
        self.assertIn(f"3 uncommitted files stay in {work}", out + err)


if __name__ == "__main__":
    unittest.main()
