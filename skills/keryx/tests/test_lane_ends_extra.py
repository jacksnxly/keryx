"""Edges around a plan end: the window, a refusal --ignore-limit does not skip, and which files a switch carries."""

import contextlib
import datetime as dt
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import test_plan_end
from test_field_adapter import brief, cli, machine
from test_keryx import _two_commit_repo

UTC = dt.timezone.utc
LIMIT_TEXT = "Weekly usage limit reached. It resets in 4 days.\n"


def git_bytes(work, *args):
    out = subprocess.run(["git", *args], cwd=work, capture_output=True)
    return out.returncode, out.stdout


class LaneEndsExtra(unittest.TestCase):
    def setUp(self):
        self.box = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(self.box.cleanup)
        self.tmp = self.box.name
        self.repo, self.git, self.base, self.head = _two_commit_repo(self.tmp)
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")

    def env(self, **config):
        return machine(self.tmp, executors=["cli", "subagent"], **config)

    def failed_round(self, env, status="ERROR", text="The service refused the request."):
        return test_plan_end.PlanEnd.failed_round(self, env, status, text)

    def limits(self):
        path = Path(self.tmp) / "cfg" / "limits.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def test_setup_keeps_a_full_stamp_and_clears_one_runner(self):
        env = self.env()
        code, _, err = cli(self.repo, ["setup", "--ends", " cli = 2026-12-24T03:04:05Z ",
                                       "--ends", "subagent=2026-12-25"], env)
        self.assertEqual(code, 0, err)
        saved = json.loads(Path(env["KERYX_CONFIG"]).read_text())
        self.assertEqual(saved["ends"], {"cli": "2026-12-24T03:04:05Z", "subagent": "2026-12-25T23:59:59Z"})
        self.assertEqual(cli(self.repo, ["setup", "--ends", "cli=none"], env)[0], 0)
        self.assertEqual(json.loads(Path(env["KERYX_CONFIG"]).read_text())["ends"],
                         {"subagent": "2026-12-25T23:59:59Z"})
        for bad in ("glm=2026-12-23", "cli=2026-02-31", "cli=2026-12-23T99:00:00Z"):
            with self.subTest(bad=bad):
                code, _, err = cli(self.repo, ["setup", "--ends", bad], env)
                self.assertNotEqual(code, 0)
                self.assertIn("cli" if bad.startswith("cli") else "glm", err)
                self.assertEqual(json.loads(Path(env["KERYX_CONFIG"]).read_text())["ends"],
                                 {"subagent": "2026-12-25T23:59:59Z"})

    def test_the_end_moment_is_already_out_and_a_bad_entry_is_not(self):
        end = "2026-06-01T12:00:00Z"
        at = dt.datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
        env = self.env(ends={"cli": end, "subagent": "soon"})
        self.assertEqual(keryx_limited(env, at), {"cli": end})
        self.assertNotIn("cli", keryx_limited(env, at - dt.timedelta(seconds=1)))
        future = (dt.datetime.now(UTC) + dt.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        live = self.env(ends={"cli": future, "subagent": "soon"})
        code, out, err = cli(self.repo, ["executors"], live)
        self.assertEqual((code, out.split()), (0, ["cli", "subagent"]))
        self.assertNotIn("plan ended", err)

    def test_ignore_limit_and_followup_still_refuse_an_ended_plan(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        argv = ["create", "--slug", "s", "--runner", "cli", "--prompt-file", brief(self.tmp),
                "--ref", self.head, "--dry-run", "--ignore-limit"]
        code, _, err = cli(self.repo, argv, env)
        self.assertEqual(code, 1)
        self.assertIn("plan ended 2026-01-01T00:00:00Z", err)
        self.assertIn("next rung: subagent", err)
        self.assertFalse((self.repo / ".keryx" / "runs" / "s").exists())
        self.failed_round(env)
        code, _, err = cli(self.repo, ["followup", "--slug", "s", "--prompt-file", brief(self.tmp),
                                       "--ignore-limit"], env)
        self.assertEqual(code, 1)
        self.assertIn("plan ended 2026-01-01T00:00:00Z", err)
        self.assertIn("next rung: subagent", err)
        self.assertFalse((self.repo / ".keryx" / "runs" / "s" / "rounds" / "02").exists())

    def test_a_usage_limit_on_the_last_day_becomes_plan_ended(self):
        env = self.env(ends={"cli": test_plan_end.ends_in(5)})
        self.failed_round(env, status="RUNNING", text=LIMIT_TEXT)
        code, out, _ = cli(self.repo, ["wait", "--slug", "s"], env)
        self.assertEqual(code, 2)
        saved = self.limits()["cli"]
        self.assertEqual(saved["kind"], "plan ended")
        self.assertEqual(saved["until"], "2099-12-31T00:00:00Z")
        self.assertIn("next      keryx.py create --slug s --runner subagent --prompt-file ", out)
        self.assertIn("prompt.md", out)

    def test_a_usage_limit_before_the_last_day_stays_a_usage_limit(self):
        env = self.env(ends={"cli": test_plan_end.ends_in(48)})
        self.failed_round(env, status="RUNNING", text=LIMIT_TEXT)
        _, out, _ = cli(self.repo, ["wait", "--slug", "s"], env)
        self.assertEqual(self.limits()["cli"]["kind"], "weekly")
        self.assertNotEqual(self.limits()["cli"]["until"], "2099-12-31T00:00:00Z")
        self.assertIn("keryx.py create --slug s --runner subagent --prompt-file ", out)

    def test_the_last_day_includes_its_two_ends(self):
        end = dt.datetime(2026, 8, 1, 15, 0, tzinfo=UTC)
        env = self.env(ends={"cli": "2026-08-01T15:00:00Z"})
        import keryx
        self.assertTrue(keryx._on_plans_last_day(env, "cli", end))
        self.assertTrue(keryx._on_plans_last_day(env, "cli", end - dt.timedelta(hours=24)))
        self.assertFalse(keryx._on_plans_last_day(env, "cli", end - dt.timedelta(hours=24, seconds=1)))
        self.assertFalse(keryx._on_plans_last_day(env, "cli", end + dt.timedelta(seconds=1)))
        keryx._retire_ended_plan(env, "cli", end - dt.timedelta(hours=24, seconds=1))
        self.assertEqual(self.limits(), {})
        keryx._retire_ended_plan(env, "cli", end - dt.timedelta(hours=24))
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        self.assertEqual(self.limits()["cli"]["until"], "2099-12-31T00:00:00Z")
        self.assertIn("cli", keryx.limited_runners(env, end + dt.timedelta(seconds=1)))

    def test_no_create_line_when_nothing_follows_and_mark_retires_only_error(self):
        env = machine(self.tmp, executors=["cli"], ends={"cli": test_plan_end.ends_in(5)})
        self.failed_round(env, status="RUNNING")
        code, out, _ = cli(self.repo, ["wait", "--slug", "s"], env)
        self.assertEqual(code, 2)
        self.assertNotIn("keryx.py create", out)
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        self.assertEqual(cli(self.repo, ["executors"], env)[1].strip(), "inline")

    def test_mark_cancelled_does_not_retire_and_error_does(self):
        env = self.env(ends={"cli": test_plan_end.ends_in(5)})
        self.failed_round(env)
        self.assertEqual(cli(self.repo, ["mark", "--slug", "s", "--status", "CANCELLED"], env)[0], 0)
        self.assertEqual(self.limits(), {})
        self.assertEqual(cli(self.repo, ["mark", "--slug", "s", "--status", "ERROR"], env)[0], 0)
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        self.assertEqual(self.limits()["cli"]["until"], "2099-12-31T00:00:00Z")

    def test_expired_carries_and_stalled_leaves_the_files(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        d, work = self.failed_round(env, status="EXPIRED")
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "subagent",
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        new = Path(json.loads((d / "agent.json").read_text())["workspace"])
        self.assertEqual((new / "app.py").read_text(), "def f():\n    return 3\n")
        self.assertIn("carried   3 uncommitted files", out)
        self.assertNotIn("stay in", out)

        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        # A second slug, so the first switch is left as it is.
        d2 = self.repo / ".keryx" / "runs" / "t"
        work2 = self.repo / ".worktrees" / "cursor-t"
        self.git("worktree", "add", "-q", "-b", "cursor/t", str(work2), self.head)
        (d2 / "rounds" / "01").mkdir(parents=True)
        (d2 / "rounds" / "01" / "prompt.md").write_text("Mode: IMPLEMENT\n")
        (d2 / "rounds" / "01" / "run.json").write_text(json.dumps({"runner": "cli", "status": "STALLED"}))
        (d2 / "agent.json").write_text(json.dumps({
            "slug": "t", "runner": "cli", "workspace": str(work2), "branch": "cursor/t", "baseSha": self.head}))
        (work2 / "app.py").write_text("def f():\n    return 9\n")
        code, out, err = cli(self.repo, ["create", "--slug", "t", "--runner", "subagent",
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        new = Path(json.loads((d2 / "agent.json").read_text())["workspace"])
        self.assertEqual((new / "app.py").read_text(), "def f():\n    return 2\n")
        self.assertIn(f"1 uncommitted files stay in {work2}", out + err)
        self.assertEqual((work2 / "app.py").read_text(), "def f():\n    return 9\n")

    def test_ignored_nested_binary_and_the_old_index_stay_put(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        d, work = self.failed_round(env)
        (work / "nest").mkdir()
        (work / "nest" / "a.txt").write_text("a\n")
        (work / "nest" / "b.txt").write_text("b\n")
        (work / "blob.bin").write_bytes(b"\0\1\2\xff")
        script = work / "run.sh"
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        (work / "skip.tmp").write_text("secret\n")
        (work / "link").symlink_to("app.py")
        exclude = Path(subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"], cwd=work,
                                      capture_output=True, text=True, check=True).stdout.strip())
        if not exclude.is_absolute():
            exclude = work / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(exclude.read_text() + "skip.tmp\n" if exclude.exists() else "skip.tmp\n")
        git_dir = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=work,
                                      capture_output=True, text=True, check=True).stdout.strip())
        index_before = (git_dir / "index").read_bytes()
        branch_before = git_bytes(work, "rev-parse", "refs/heads/cursor/s")[1]
        head_before = git_bytes(work, "symbolic-ref", "HEAD")[1]
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "subagent",
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("carried   8 uncommitted files", out)
        new = Path(json.loads((d / "agent.json").read_text())["workspace"])
        self.assertEqual((new / "nest" / "a.txt").read_text(), "a\n")
        self.assertEqual((new / "nest" / "b.txt").read_text(), "b\n")
        self.assertEqual((new / "blob.bin").read_bytes(), b"\0\1\2\xff")
        self.assertTrue((new / "run.sh").stat().st_mode & stat.S_IXUSR)
        self.assertFalse((new / "skip.tmp").exists())
        self.assertTrue((new / "link").is_symlink())
        self.assertEqual(os.readlink(new / "link"), "app.py")
        self.assertEqual((git_dir / "index").read_bytes(), index_before)
        self.assertEqual(git_bytes(work, "rev-parse", "refs/heads/cursor/s")[1], branch_before)
        self.assertEqual(git_bytes(work, "symbolic-ref", "HEAD")[1], head_before)
        self.assertEqual((work / "blob.bin").read_bytes(), b"\0\1\2\xff")

    def test_a_clean_switch_and_the_same_worktree_carry_nothing(self):
        env = self.env(ends={"cli": "2026-01-01T00:00:00Z"})
        d, work = self.failed_round(env)
        subprocess.run(["git", "checkout", "--", "."], cwd=work, check=True)
        (work / "new file.py").unlink()
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "subagent",
                                         "--prompt-file", brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("carried", out)
        self.assertNotIn("stay in", out)
        new = Path(json.loads((d / "agent.json").read_text())["workspace"])
        self.assertEqual((new / "app.py").read_text(), "def f():\n    return 2\n")
        self.assertTrue((new / "CLAUDE.md").exists())

    def test_the_same_worktree_still_refuses_a_dirty_tree(self):
        env = self.env()
        _, work = self.failed_round(env)
        code, _, err = cli(self.repo, ["create", "--slug", "s", "--runner", "cli",
                                       "--prompt-file", brief(self.tmp)], env)
        self.assertNotEqual(code, 0)
        self.assertIn("uncommitted", err)
        self.assertEqual((work / "app.py").read_text(), "def f():\n    return 3\n")
        self.assertTrue((work / "new file.py").exists())

    def test_a_patch_that_does_not_apply_names_the_old_worktree(self):
        import keryx
        env = self.env()
        d, work = self.failed_round(env)
        new = self.repo / ".worktrees" / "sub-s"
        self.git("worktree", "add", "-q", "-b", "sub/s", str(new), self.head)
        (new / "app.py").unlink()
        (new / "app.py").mkdir()
        (new / "app.py" / "blocked").write_text("no\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            keryx._carry_switch(d, {"workspace": str(work), "status": "ERROR"}, new)
        text = out.getvalue()
        self.assertIn("did not apply", text)
        self.assertIn(str(work), text)
        self.assertNotIn("carried   ", text)
        self.assertTrue((new / "app.py").is_dir())
        self.assertFalse((new / "new file.py").exists())
        self.assertEqual((work / "app.py").read_text(), "def f():\n    return 3\n")
        self.assertIn(str(work), (d / "decisions.tsv").read_text())


def keryx_limited(env, at):
    import keryx
    return keryx.limited_runners(env, at)


class ARenewedPlanComesBack(unittest.TestCase):
    def test_a_new_end_or_none_lifts_the_record_of_the_last_day(self):
        for spec in ("cli=none", "cli=2098-01-01"):
            with self.subTest(spec=spec), tempfile.TemporaryDirectory() as tmp:
                repo = _two_commit_repo(tmp)[0]
                env = machine(tmp, executors=["cli", "subagent"], ends={"cli": "2026-01-01T00:00:00Z"})
                limits = Path(env["KERYX_CONFIG"]).with_name("limits.json")
                limits.write_text(json.dumps({
                    "cli": {"kind": "plan ended", "until": "2099-12-31T00:00:00Z", "recordedAt": "2026-01-01T00:00:00Z"},
                    "subagent": {"kind": "weekly", "until": "2099-12-31T00:00:00Z",
                                 "recordedAt": "2026-01-01T00:00:00Z"}}))
                self.assertEqual(cli(repo, ["setup", "--ends", spec], env)[0], 0)
                self.assertEqual(cli(repo, ["executors"], env)[1].split(), ["cli"])
                self.assertEqual(list(json.loads(limits.read_text())), ["subagent"])

    def test_the_message_names_when_it_was_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _two_commit_repo(tmp)[0]
            env = machine(tmp, executors=["cli", "subagent"])
            Path(env["KERYX_CONFIG"]).with_name("limits.json").write_text(json.dumps({"cli": {
                "kind": "plan ended", "until": "2099-12-31T00:00:00Z", "recorded": "2026-01-02T03:04:05Z"}}))
            self.assertIn("cli: plan ended 2026-01-02T03:04:05Z", cli(repo, ["executors"], env)[2])

    def test_a_usage_limit_is_not_lifted_by_a_new_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _two_commit_repo(tmp)[0]
            env = machine(tmp, executors=["cli", "subagent"])
            limits = Path(env["KERYX_CONFIG"]).with_name("limits.json")
            limits.write_text(json.dumps({"cli": {"kind": "monthly", "until": "2099-12-31T00:00:00Z",
                                                  "recordedAt": "2026-01-01T00:00:00Z"}}))
            self.assertEqual(cli(repo, ["setup", "--ends", "cli=2098-01-01"], env)[0], 0)
            self.assertEqual(cli(repo, ["executors"], env)[1].split(), ["subagent"])


if __name__ == "__main__":
    unittest.main()
