"""Follow-ups people can use: a run that takes one over closes it, a finished run closes the ones its intake names,
a repeat is named when it is logged, and the inbox shows what is current and counts the rest. Nothing is deleted:
an aged-out row comes back with `inbox --old`."""

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402


def ago(days):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(days):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).strftime("%Y-%m-%d")


class Upkeep(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo, self.git, _, self.head = _two_commit_repo(t.name)
        self.env = machine(t.name)
        self.keryx("grant", "followups", "safe", "--source", "the owner, today")

    def keryx(self, *argv):
        code, out, err = cli(self.repo, list(argv), self.env)
        self.assertEqual(code, 0, out + err)
        return out + err

    def rows(self, slug, *cells):
        """Rows with a time of the test's own: (days ago, phase, decision, result)."""
        d = self.repo / ".keryx" / "runs" / slug
        d.mkdir(parents=True, exist_ok=True)
        log = d / "decisions.tsv"
        old = log.read_text() if log.exists() else "ts\tphase\tdecision\twhy\tevidence\tresult\n"
        log.write_text(old + "".join(f"{ago(a)}\t{p}\t{t}\t-\t-\t{r}\n" for a, p, t, r in cells))

    def inbox(self, *argv):
        return self.keryx("inbox", *argv)

    # closing when the work is done

    def test_a_run_that_takes_a_follow_up_over_closes_it(self):
        self.rows("old", (1, "next", "Tidy the parser", "safe"), (1, "next", "Second thing", "safe"))
        out = self.keryx("log", "--slug", "new", "intake", "Tidy the parser", "why", "evidence", "ok", "--from", "old:1")
        self.assertIn("closed    old row 1: started as new", out)
        self.assertNotIn("Tidy the parser", self.inbox())
        self.assertIn("Second thing", self.inbox())

    def test_from_must_name_an_open_follow_up(self):
        self.rows("old", (1, "intake", "x", "ok"), (1, "next", "Tidy", "safe"))
        for bad in ("old:1", "old:9", "nobody:1", "old", "old:x", "../old:2"):
            with self.subTest(bad=bad):
                code, _, _ = cli(self.repo, ["log", "--slug", "new", "intake", "a", "b", "c", "d", "--from", bad], self.env)
                self.assertEqual(code, 1)
        self.assertFalse((self.repo / ".keryx" / "runs" / "new" / "decisions.tsv").exists())

    def test_a_finished_run_closes_what_its_intake_names(self):
        self.rows("old", (3, "next", "Tidy the parser", "safe"), (3, "next", "Second thing", "safe"),
                  (3, "next", "Third thing", "safe"))
        self.rows("new", (1, "intake", "Follow-up of old row 1 and old:2: tidy", "ok"), (1, "size", "S", "-"),
                  (1, "note", "old row 3 waits for the release", "-"), (0, "finish", "shipped", "done"))
        out = self.keryx("finish", "--slug", "new", "--head", self.head)
        self.assertIn("FINISHED", out)
        self.assertIn("closed    old row 1: done in new", out)
        self.assertIn("closed    old row 2: done in new", out)
        left = self.inbox()
        self.assertNotIn("Tidy the parser", left)
        self.assertNotIn("Second thing", left)
        self.assertIn("Third thing", left)  # only named in a note
        self.assertNotIn("closed    old", self.keryx("finish", "--slug", "new", "--head", self.head))  # once

    def test_an_unfinished_run_closes_nothing(self):
        self.rows("old", (3, "next", "Tidy the parser", "safe"))
        self.rows("new", (1, "intake", "Follow-up of old row 1", "ok"), (1, "size", "S", "-"))
        code, _, _ = cli(self.repo, ["finish", "--slug", "new", "--head", self.head], self.env)
        self.assertNotEqual(code, 0)
        self.assertIn("Tidy the parser", self.inbox())

    def test_one_answer_closes_several_rows(self):
        self.rows("old", *[(1, "next", f"Thing {n}", "safe") for n in (1, 2, 3)])
        self.keryx("answer", "--slug", "old", "1", "dropped: not worth it", "--also", "3")
        self.assertEqual([line.split("  ")[-1] for line in self.inbox().splitlines() if "Thing" in line], ["Thing 2"])
        code, _, _ = cli(self.repo, ["answer", "--slug", "old", "2", "x", "--also", "9"], self.env)
        self.assertEqual(code, 1)
        self.assertIn("Thing 2", self.inbox())  # all or nothing

    # repeats

    def test_a_repeat_is_named_when_it_is_logged(self):
        self.rows("a", (2, "next", "Unusual options flow: the delayed source answers 403 and hits our rate limit", "safe"),
                  (2, "next", "Align the shutdown budget with the container stop timeout", "safe"))
        out = self.keryx("log", "--slug", "b", "next",
                         "Unusual options flow widget: find why the source answers 403 and hits our rate limit", "w", "e", "safe")
        self.assertIn("alike     a row 1", out)
        self.assertNotIn("a row 2", out)
        self.assertIn("row 1", out.splitlines()[0])  # it is still logged
        out = self.keryx("log", "--slug", "b", "next", "Rename the billing export column", "w", "e", "safe")
        self.assertNotIn("alike", out)

    # ageing out

    def test_a_safe_follow_up_ages_out_of_the_list_and_comes_back_on_request(self):
        self.rows("old", (20, "next", "Stale idea", "safe"), (20, "next", "Old risk", "risk"),
                  (20, "next", "Old price", "price"), (13, "next", "Fresh idea", "safe"))
        out = self.inbox()
        self.assertNotIn("Stale idea", out)
        for kept in ("Old risk", "Old price", "Fresh idea"):  # only the owner lets go of these
            self.assertIn(kept, out)
        self.assertIn("1 older than 14 days", out)
        self.assertIn("inbox --old", out)
        self.assertIn("Stale idea", self.inbox("--old"))

    def test_a_date_in_the_text_decides(self):
        self.rows("old", (30, "next", f"Remove the backup table on {day(5)}", "safe"),
                  (30, "next", f"Remove the second table on {day(-2)}", "safe"),
                  (30, "next", f"Seen first on {day(-60)}: slow page", "safe"))
        out = self.inbox()
        self.assertNotIn("Remove the backup table", out)
        self.assertIn("1 dated later", out)
        self.assertRegex(out, r"start  \S+/old row 2  Remove the second table")
        self.assertNotIn("slow page", out)
        self.assertIn("Remove the backup table", self.inbox("--old"))

    def test_the_repository_sets_its_own_age(self):
        (self.repo / ".keryx").mkdir(exist_ok=True)
        self.keryx("repo", "--followup-days", "30")
        self.rows("old", (20, "next", "Stale idea", "safe"))
        self.assertIn("Stale idea", self.inbox())
        self.assertNotEqual(cli(self.repo, ["repo", "--followup-days", "0"], self.env)[0], 0)

    # a list people can use

    def test_deferred_minors_are_counted_not_listed(self):
        self.rows("old", (1, "next", "minor (deferred): rename a helper", "safe"), (1, "next", "Real work", "safe"))
        out = self.inbox()
        self.assertNotIn("rename a helper", out)
        self.assertIn("1 deferred minor", out)
        self.assertIn("rename a helper", self.inbox("--old"))

    def test_the_newest_twenty_are_shown_and_every_ask(self):
        self.rows("old", *[(10 - n / 10, "next", f"Thing {n:02d}", "safe") for n in range(30)],
                  (12, "next", "Owner's call", "price"))
        out = self.inbox()
        self.assertEqual(sum("start  " in line for line in out.splitlines()), 20)
        self.assertIn("Thing 29", out)
        self.assertNotIn("Thing 09", out)
        self.assertIn("Owner's call", out)
        self.assertIn("10 more", out)
        self.assertIn("Thing 09", self.inbox("--limit", "0"))
        self.assertEqual(sum("start  " in line for line in self.inbox("--limit", "3").splitlines()), 3)

    def test_questions_are_never_hidden(self):
        self.keryx("ask", "--slug", "q", "Which colour?", "--option", "A: red")
        log = self.repo / ".keryx" / "runs" / "q" / "decisions.tsv"
        log.write_text(log.read_text().replace(log.read_text().splitlines()[1].split("\t")[0], ago(90)))
        self.assertIn("Which colour?", self.inbox("--limit", "1"))


if __name__ == "__main__":
    unittest.main()
