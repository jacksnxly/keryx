"""What two fresh reviewers found in follow-ups, plan ends and turns, each pinned by a test that failed first."""

import contextlib
import datetime as dt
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
import turn  # noqa: E402
import test_executor_credits as credits  # noqa: E402
import test_followup_upkeep as upkeep  # noqa: E402
import test_plan_end as plan_end  # noqa: E402
from test_field_adapter import brief, cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

TOOL = Path(__file__).resolve().parents[1] / "scripts" / "keryx.py"
LATE = "2099-12-31T00:00:00Z"


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, check=True).stdout


class HandOver(unittest.TestCase):
    setUp, env, limits, failed_round = (plan_end.PlanEnd.setUp, plan_end.PlanEnd.env, plan_end.PlanEnd.limits,
                                        plan_end.PlanEnd.failed_round)

    def create(self, env):
        code, out, err = cli(self.repo, ["create", "--slug", "s", "--runner", "subagent", "--prompt-file",
                                         brief(self.tmp)], env)
        self.assertEqual(code, 0, out + err)
        agent = json.loads((self.repo / ".keryx" / "runs" / "s" / "agent.json").read_text())
        return Path(agent["workspace"]), out + err

    def test_an_older_checkout_never_undoes_a_commit(self):
        _, work = self.failed_round(self.env())
        git(work, "checkout", "-q", "--force", "--detach", self.base)
        git(work, "clean", "-fdq")
        (work / "scratch.txt").write_text("x\n")
        new, out = self.create(self.env())
        self.assertEqual(git(new, "status", "--porcelain").split(), ["??", "scratch.txt"], out)

    def test_git_s_whitespace_setting_does_not_change_the_files(self):
        self.git("config", "apply.whitespace", "fix")
        _, work = self.failed_round(self.env())
        (work / "notes.md").write_text("a hard break  \nnext\n")
        new, _ = self.create(self.env())
        self.assertEqual((new / "notes.md").read_text(), "a hard break  \nnext\n")

    def test_a_folder_git_cannot_read_is_named(self):
        _, work = self.failed_round(self.env())
        Path(git(work, "rev-parse", "--git-path", "index").strip()).write_bytes(b"broken")
        _, out = self.create(self.env())
        self.assertIn(str(work), out)
        self.assertIn("could not", out)

    def test_waiting_again_keeps_a_deliberate_stop(self):
        for status, code in (("CANCELLED", False), ("STALLED", False), ("CANCELLED", True)):
            with self.subTest(status=status, exit_code=code):
                self.setUp()
                env = self.env(ends={"cli": plan_end.ends_in(5)})
                d, _ = self.failed_round(env, status=status)
                if not code:
                    (d / "rounds" / "01" / "exit.code").unlink()
                cli(self.repo, ["wait", "--slug", "s"], env)
                self.assertEqual(json.loads((d / "rounds" / "01" / "run.json").read_text())["status"], status)
                self.assertEqual(self.limits(), {})

    def test_what_counts_is_when_the_round_failed_not_when_it_was_read(self):
        for status, hours_ago, retired in (("ERROR", 30, False), ("RUNNING", 30, False),
                                           ("ERROR", 1, True)):  # the last: the first wait broke off half-way
            with self.subTest(status=status, hours_ago=hours_ago):
                self.setUp()
                env = self.env(ends={"cli": plan_end.ends_in(5)})
                d, _ = self.failed_round(env, status=status)
                then = time.time() - hours_ago * 3600
                os.utime(d / "rounds" / "01" / "exit.code", (then, then))
                cli(self.repo, ["wait", "--slug", "s"], env)
                self.assertEqual("cli" in self.limits(), retired)

    def test_a_round_that_died_while_we_watched_failed_now(self):
        env = self.env(ends={"cli": plan_end.ends_in(5)})
        for alive, retired in ((True, True), (False, False)):
            with self.subTest(alive=alive):
                self.setUp()
                env = self.env(ends={"cli": plan_end.ends_in(5)})
                d, _ = self.failed_round(env, status="RUNNING")
                (d / "rounds" / "01" / "exit.code").unlink()
                then = time.time() - 30 * 3600  # its last event; how long it lived after that is known only by watching
                os.utime(d / "rounds" / "01" / "events.ndjson", (then, then))
                with mock.patch.object(keryx, "pid_alive", side_effect=[alive] + [False] * 50):
                    cli(self.repo, ["wait", "--slug", "s"], env)
                self.assertEqual("cli" in self.limits(), retired)

    def test_marking_a_failure_twice_keeps_its_time(self):
        env = self.env(ends={"subagent": plan_end.ends_in(5)})
        d = self.repo / ".keryx" / "runs" / "m"
        (d / "rounds" / "01").mkdir(parents=True)
        (d / "agent.json").write_text(json.dumps({"slug": "m", "runner": "subagent"}))
        (d / "rounds" / "01" / "run.json").write_text(json.dumps(
            {"runner": "subagent", "status": "ERROR", "finishedAt": plan_end.ends_in(-30)}))
        for _ in range(3):
            self.assertEqual(cli(self.repo, ["mark", "--slug", "m", "--status", "ERROR"], env)[0], 0)
        self.assertEqual(self.limits(), {})

    def cancel(self, d, alive):
        run = json.loads((d / "rounds" / "01" / "run.json").read_text())
        seen = {}

        def kill(pid):
            self.assertEqual(pid, run["pid"])
            seen.update(json.loads((d / "rounds" / "01" / "run.json").read_text()))
        with mock.patch.object(keryx, "pid_alive", return_value=alive), mock.patch.object(keryx, "kill_tree", kill):
            self.assertEqual(cli(self.repo, ["cancel", "--slug", "s"], self.env())[0], 0)
        return seen

    def test_a_round_being_stopped_is_not_free_until_it_has_stopped(self):
        d, _ = self.failed_round(self.env(), status="RUNNING")
        seen = self.cancel(d, alive=True)
        self.assertEqual(seen["status"], "RUNNING")
        self.assertEqual(json.loads((d / "rounds" / "01" / "run.json").read_text())["status"], "CANCELLED")
        # A wait that sees it die before `cancel` has written its status knows it was asked to stop.
        (d / "rounds" / "01" / "run.json").write_text(json.dumps(seen))
        cli(self.repo, ["wait", "--slug", "s"], self.env())
        self.assertEqual(json.loads((d / "rounds" / "01" / "run.json").read_text())["status"], "CANCELLED")

    def test_a_note_that_cannot_be_written_does_not_keep_the_executor_alive(self):
        d, _ = self.failed_round(self.env(), status="RUNNING")
        killed = []
        with mock.patch.object(keryx, "pid_alive", return_value=True), \
                mock.patch.object(keryx, "kill_tree", killed.append), \
                mock.patch.object(keryx, "save_json", side_effect=PermissionError):
            try:
                cli(self.repo, ["cancel", "--slug", "s"], self.env())
            except PermissionError:
                pass
        self.assertEqual(len(killed), 1)

    def test_a_rate_limit_on_the_last_day_is_not_retried_on_the_same_plan(self):
        env = self.env(ends={"cli": plan_end.ends_in(5)})
        self.failed_round(env, status="RUNNING")
        with mock.patch.object(keryx, "round_usage_limit", return_value={"kind": "rate", "resetsIn": "10m"}), \
                mock.patch.object(keryx, "cli_launch", side_effect=AssertionError("started again")):
            code, out, err = cli(self.repo, ["wait", "--slug", "s", "--rate-wait", "0"], env)
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        self.assertIn("--runner subagent", out)
        self.assertNotIn("then followup on this slug", out)
        self.assertRegex(out, r"cli: plan ended \d{4}-")

    def test_a_later_usage_limit_does_not_replace_the_ended_plan(self):
        env = self.env()
        at = dt.datetime.now(dt.timezone.utc)
        keryx.record_limit(env, "cli", {"kind": "plan ended", "resetsAt": LATE}, at)
        keryx.record_limit(env, "cli", {"kind": "weekly", "resetsAt": plan_end.ends_in(1)}, at)
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        keryx.clear_limit(env, "cli")  # a meter with room knows nothing about the plan
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")

    def cloud_failure(self, hours_ago, git=None, was="RUNNING"):
        env = machine(self.tmp, executors=["cloud", "subagent"], ends={"cloud": plan_end.ends_in(5)})
        d = self.repo / ".keryx" / "runs" / "c"
        (d / "rounds" / "01").mkdir(parents=True)
        (d / "rounds" / "01" / "run.json").write_text(json.dumps({"id": "r1", "status": was}))
        (d / "agent.json").write_text(json.dumps({"slug": "c", "runner": "cloud", "agentId": "a1"}))
        made = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours_ago or 0)
        ended = {"id": "r1", "status": "ERROR", **({"git": git} if git else {})}
        if hours_ago is not None:
            ended.update(createdAt=made.strftime("%Y-%m-%dT%H:%M:%S.000Z"), durationMs=60000)
        with mock.patch.object(keryx, "_request", side_effect=ConnectionError), \
                mock.patch.object(keryx, "call", return_value=ended):
            code, out, _ = cli(self.repo, ["wait", "--slug", "c"], env)
        self.assertEqual(code, 2)
        return out

    def test_a_cloud_failure_retires_the_plan_too(self):
        out = self.cloud_failure(1)
        self.assertEqual(self.limits()["cloud"]["kind"], "plan ended")
        self.assertIn("next      keryx.py create --slug c --runner subagent", out)

    def test_an_older_cloud_failure_does_not(self):
        self.cloud_failure(30)
        self.assertEqual(self.limits(), {})

    def test_a_cloud_failure_without_a_time_counts_once(self):
        self.cloud_failure(None, was="ERROR")
        self.assertEqual(self.limits(), {})

    def test_the_api_s_own_repository_spelling_is_the_same_repository(self):
        self.cloud_failure(1, {"branches": [{"repoUrl": "github.com/o/r", "branch": "b"}]})
        d = self.repo / ".keryx" / "runs" / "c"
        (d / "agent.json").write_text(json.dumps({"repo": "https://github.com/o/r"}))
        self.assertEqual(keryx.branch_of(d), "b")

    def test_a_cloud_branch_is_fetched_before_the_next_executor_starts(self):
        out = self.cloud_failure(1, {"branches": [{"repoUrl": "github.com/o/r", "branch": "b"}]})
        self.assertIn("next      keryx.py fetch --slug c && keryx.py create --slug c --runner subagent", out)

    def test_the_next_command_survives_a_folder_with_a_space(self):
        with tempfile.TemporaryDirectory(prefix="my repo ") as self.tmp:
            self.repo, self.git, self.base, self.head = _two_commit_repo(self.tmp)
            env = self.env()
            self.failed_round(env, status="RUNNING")
            out = cli(self.repo, ["wait", "--slug", "s"], env)[1]
            line = next(ln for ln in out.splitlines() if ln.startswith("next "))
            path = subprocess.run(["sh", "-c", f"for a in {line.split('--prompt-file ', 1)[1]}; do echo \"$a\"; done"],
                                  capture_output=True, text=True).stdout.splitlines()
            self.assertEqual(len(path), 1)
            self.assertTrue(Path(path[0]).exists())

    def test_an_unpadded_time_is_no_end(self):
        self.assertEqual(cli(self.repo, ["executors"], self.env(ends={"cli": "2026-1-2T3:4:5Z"}))[1].split(),
                         ["cli", "subagent"])


class Credits(unittest.TestCase):
    def test_no_credit_is_spent_on_a_plan_that_ended(self):
        case = credits.SpendWhenNothingFits()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(case.CONFIG, {"ends": {"codex-a": "2026-01-01T00:00:00Z"}}):
            _, _, err, consume = case._run(tmp, "allow")
            consume.assert_not_called()
            self.assertNotIn("--spend-credit", err)


class FollowUps(unittest.TestCase):
    setUp, keryx, rows, inbox = (upkeep.Upkeep.setUp, upkeep.Upkeep.keryx, upkeep.Upkeep.rows, upkeep.Upkeep.inbox)

    def log_of(self, slug):
        return (self.repo / ".keryx" / "runs" / slug / "decisions.tsv").read_text()

    def finished(self, intake, env=None, started=None):
        self.rows("old", (1, "next", "Tidy", "safe"))
        self.rows("new", (0, "intake", intake, "ok"), (0, "size", "S", "-"), (0, "finish", "merged", "live"))
        if started:
            path = self.repo / ".keryx" / "runs" / "new" / "decisions.tsv"
            lines = path.read_text().splitlines()
            lines[1] = started + lines[1][lines[1].index("\t"):]
            path.write_text("\n".join(lines) + "\n")
        try:
            return cli(self.repo, ["finish", "--slug", "new", "--head", "HEAD"], {**self.env, **(env or {})})[1]
        except ValueError:
            return ""

    def test_part_of_a_longer_name_is_no_reference(self):
        for text in ("Fix legacy_old:1", "Fix x.old:1", "see http://h/old:1", "https://ci.example/jobs?image=old:1", "image=old:1",
                     "after elsewhere/old row 1"):
            with self.subTest(text=text):
                self.setUp()
                self.assertIn("FINISHED", self.finished(text))
                self.assertNotIn("done in", self.log_of("old"))

    def test_the_inbox_s_own_spelling_is_a_reference(self):
        self.assertIn("closed    old row 1", self.finished(f"Do {self.repo.name}/old row 1"))

    def test_the_inbox_s_spelling_counts_in_a_folder_with_a_space(self):
        with mock.patch.object(keryx, "main_worktree", return_value=self.repo.with_name("my repo")):
            self.assertEqual(keryx._followups_named_in("Do my repo/old row 1, then other/old row 2"), [("old", 1)])

    def test_a_link_s_label_is_a_reference(self):
        with mock.patch.object(keryx, "main_worktree", return_value=self.repo):  # the tests may run outside a checkout
            self.assertEqual(keryx._followups_named_in("Fix [old:1](https://ci.example/job:2)"), [("old", 1)])

    def test_a_run_from_before_keryx_1_2_is_claimed_once_too(self):
        self.rows("old", (1, "next", "Tidy", "safe"))
        legacy = self.repo / ".git" / "cursor-loop"
        (self.repo / ".keryx" / "runs").rename(legacy)
        self.assertNotIsInstance(self.locked(), contextlib.nullcontext)

    def locked(self):
        before = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, before)
        return keryx._followups_lock()

    def test_a_refused_answer_leaves_a_fresh_checkout_clean(self):
        self.assertEqual(cli(self.repo, ["answer", "--slug", "absent", "1", "yes"], self.env)[0], 1)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_a_reference_in_the_evidence_counts(self):
        self.rows("old", (1, "next", "Tidy", "safe"))
        self.keryx("log", "--slug", "new", "intake", "Tidy the parser", "asked", "old row 1", "ok")
        self.rows("new", (0, "size", "S", "-"), (0, "finish", "merged", "live"))
        self.assertIn("closed    old row 1", self.keryx("finish", "--slug", "new", "--head", "HEAD"))

    def test_an_executor_s_finish_closes_nothing(self):
        self.finished("Do old:1", env={"KERYX_EXECUTOR": "1"})
        self.assertNotIn("done in", self.log_of("old"))

    def test_a_finish_that_breaks_closes_nothing(self):
        self.finished("Do old:1", started="yesterday")
        self.assertNotIn("done in", self.log_of("old"))

    def test_what_waits_for_the_owner_never_ages_out(self):
        self.keryx("grant", "followups", "none", "--source", "the owner, today")
        self.rows("a", (40, "next", "Old but nobody answered", "safe"),
                  (1, "next", "Choose a treatment (deferred revenue)", "price"))
        out = self.inbox()
        self.assertIn("Old but nobody answered", out)
        self.assertIn("Choose a treatment", out)

    def test_a_risk_never_ages_out_even_when_it_may_start(self):
        self.keryx("grant", "followups", "all", "--source", "the owner, today")
        self.rows("a", (40, "next", "An old risk", "risk"))
        self.assertIn("An old risk", self.inbox())

    def test_one_follow_up_is_claimed_once(self):
        self.rows("old", (1, "next", "Tidy", "safe"))
        env = {**os.environ, **self.env}
        started = [subprocess.Popen([sys.executable, str(TOOL), "log", "--slug", f"n{i}", "intake", "Tidy", "w", "e", "r",
                                     "--from", "old:1"], cwd=self.repo, env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL) for i in range(8)]
        self.assertEqual(sorted(p.wait(timeout=60) for p in started), [0] + [1] * 7)
        self.assertEqual(self.log_of("old").count("started as"), 1)

    def test_a_batch_that_cannot_be_written_leaves_no_row_closed(self):
        self.rows("a", (1, "next", "One", "safe"), (1, "next", "Two", "safe"))
        before = self.log_of("a")
        code = ("import resource, signal, sys; signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
                f"resource.setrlimit(resource.RLIMIT_FSIZE, ({len(before) + 80}, {len(before) + 80})); "
                f"sys.path.insert(0, {str(TOOL.parent)!r}); import keryx; "
                "sys.exit(keryx.main(['answer', '--slug', 'a', '1', 'dropped for good', '--also', '2']))")
        run = subprocess.run([sys.executable, "-B", "-c", code], cwd=self.repo, env={**os.environ, **self.env},
                             capture_output=True, text=True, timeout=30)
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertEqual(self.log_of("a"), before)


    def test_a_row_waits_while_another_session_writes(self):
        """A short write is taken back under the log's own lock, so it can never take somebody else's row with it."""
        import fcntl
        self.rows("a", (1, "next", "One", "safe"))
        with (self.repo / ".keryx" / "runs" / "a" / "decisions.tsv").open("ab") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX)
            other = subprocess.Popen([sys.executable, str(TOOL), "log", "--slug", "a", "note", "Two", "w", "e", "r"],
                                     cwd=self.repo, env={**os.environ, **self.env}, stdout=subprocess.DEVNULL)
            with self.assertRaises(subprocess.TimeoutExpired):
                other.wait(timeout=2)
            self.assertNotIn("Two", self.log_of("a"))
        self.assertEqual(other.wait(timeout=30), 0)
        self.assertIn("Two", self.log_of("a"))


class QaTitle(unittest.TestCase):
    def test_a_qa_round_named_in_the_title_is_no_fix(self):
        mode = keryx.mode_text("# Brief 02 (QA): verify FIX handling\n")
        self.assertTrue(keryx._is_first_pass([("IMPLEMENT", "FINISHED"), (mode, "FINISHED")]))
        self.assertFalse(keryx._is_first_pass([("IMPLEMENT", "FINISHED"), ("FIX (QA findings)", "FINISHED")]))


class Turns(unittest.TestCase):
    def test_a_signal_during_the_launch_reaches_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = (f"import os, signal, sys; from pathlib import Path; sys.path.insert(0, {str(TOOL.parent)!r}); "
                      "import turn; real = turn.start_command\n"
                      "def slow(*a):\n    p = real(*a); print(p.pid, flush=True); os.kill(os.getpid(), signal.SIGTERM); return p\n"
                      "turn.start_command = slow\n"
                      f"sys.exit(turn.run(Path({tmp!r}), 'k', turn.Kind(), turn.Request(False, 'k', 0, 'me', "
                      "('sleep', '20'))))")
            run = subprocess.run([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, timeout=30)
            self.assertEqual(run.returncode, 143)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(run.stdout.split()[0]), 0)

    def test_a_waiter_that_woke_too_late_runs_nothing(self):
        clock = [0.0]
        free = []

        def sleep(_):
            clock[0] += 3
            free.append((9, 1))
        with mock.patch.object(turn.time, "monotonic", lambda: clock[0]), mock.patch.object(turn.time, "sleep", sleep), \
                mock.patch.object(turn, "take_place", lambda *a: free[0] if free else None), \
                tempfile.TemporaryDirectory() as tmp, self.assertRaises(turn.PlaceDenied):
            turn.wait_place(Path(tmp), "k", turn.Kind(), turn.Request(False, "k", 1, "me", ("true",)), "me")


if __name__ == "__main__":
    unittest.main()
