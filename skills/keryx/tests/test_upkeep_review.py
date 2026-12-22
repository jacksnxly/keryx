"""What two fresh reviewers found in follow-ups, plan ends and turns, each pinned by a test that failed first."""

import datetime as dt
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

    def test_reading_an_old_failure_again_retires_nothing(self):
        env = self.env(ends={"cli": plan_end.ends_in(5)})
        self.failed_round(env, status="ERROR")
        cli(self.repo, ["wait", "--slug", "s"], env)
        self.assertEqual(self.limits(), {})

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

    def test_a_later_usage_limit_does_not_replace_the_ended_plan(self):
        env = self.env()
        at = dt.datetime.now(dt.timezone.utc)
        keryx.record_limit(env, "cli", {"kind": "plan ended", "resetsAt": LATE}, at)
        keryx.record_limit(env, "cli", {"kind": "weekly", "resetsAt": plan_end.ends_in(1)}, at)
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")
        keryx.clear_limit(env, "cli")  # a meter with room knows nothing about the plan
        self.assertEqual(self.limits()["cli"]["kind"], "plan ended")

    def test_a_cloud_failure_retires_the_plan_too(self):
        env = machine(self.tmp, executors=["cloud", "subagent"], ends={"cloud": plan_end.ends_in(5)})
        d = self.repo / ".keryx" / "runs" / "c"
        (d / "rounds" / "01").mkdir(parents=True)
        (d / "rounds" / "01" / "run.json").write_text(json.dumps({"id": "r1", "status": "RUNNING"}))
        (d / "agent.json").write_text(json.dumps({"slug": "c", "runner": "cloud", "agentId": "a1"}))
        with mock.patch.object(keryx, "_request", side_effect=ConnectionError), \
                mock.patch.object(keryx, "call", return_value={"id": "r1", "status": "ERROR"}):
            self.assertEqual(cli(self.repo, ["wait", "--slug", "c"], env)[0], 2)
        self.assertEqual(self.limits()["cloud"]["kind"], "plan ended")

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
        for text in ("Fix legacy_old:1", "Fix x.old:1", "see http://h/old:1", "after elsewhere/old row 1"):
            with self.subTest(text=text):
                self.setUp()
                self.assertIn("FINISHED", self.finished(text))
                self.assertNotIn("done in", self.log_of("old"))

    def test_the_inbox_s_own_spelling_is_a_reference(self):
        self.assertIn("closed    old row 1", self.finished(f"Do {self.repo.name}/old row 1"))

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
                self.assertRaises(turn.PlaceDenied):
            turn.wait_place(Path("/x"), "k", turn.Kind(), 1)


if __name__ == "__main__":
    unittest.main()
