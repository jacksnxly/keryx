"""Edge cases around closing follow-ups and what the inbox keeps back.

The locked file covers the shapes the plan names. These cover a bad name in a batch, a hash reference,
the age boundary, and a repeat that only shares an ordinary word."""

import datetime as dt
import subprocess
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


class FollowUpEdges(unittest.TestCase):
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
        d = self.repo / ".keryx" / "runs" / slug
        d.mkdir(parents=True, exist_ok=True)
        log = d / "decisions.tsv"
        old = log.read_text() if log.exists() else "ts\tphase\tdecision\twhy\tevidence\tresult\n"
        log.write_text(old + "".join(f"{ago(a)}\t{p}\t{t}\t-\t-\t{r}\n" for a, p, t, r in cells))

    def log_text(self, slug):
        return (self.repo / ".keryx" / "runs" / slug / "decisions.tsv").read_text()

    def test_one_bad_from_writes_nothing(self):
        self.rows("old", (1, "next", "Keep me", "safe"), (1, "next", "And me", "safe"))
        before = self.log_text("old")
        code, _, _ = cli(self.repo, ["log", "--slug", "new", "intake", "a", "b", "c", "d",
                                     "--from", "old:1", "--from", "old:9"], self.env)
        self.assertEqual(code, 1)
        self.assertFalse((self.repo / ".keryx" / "runs" / "new" / "decisions.tsv").exists())
        self.assertEqual(self.log_text("old"), before)

    def test_several_from_rows_close_once_each(self):
        self.rows("old", (1, "next", "Keep me", "safe"), (1, "next", "And me", "safe"))
        out = self.keryx("log", "--slug", "new", "intake", "a", "b", "c", "d",
                         "--from", "old:1", "--from", "old:1", "--from", "old:2")
        self.assertIn("closed    old row 1: started as new", out)
        self.assertIn("closed    old row 2: started as new", out)
        self.assertEqual(self.log_text("old").count("\tanswer\t"), 2)

    def test_finish_closes_a_hash_reference_and_ignores_a_note(self):
        self.rows("old", (1, "next", "Hash thing", "safe"), (1, "next", "Note thing", "safe"))
        self.rows("new", (1, "intake", "Shipped old#1", "ok"), (1, "size", "S", "-"),
                  (1, "note", "old row 2 stays", "-"), (0, "finish", "shipped", "done"))
        out = self.keryx("finish", "--slug", "new", "--head", self.head)
        self.assertIn("closed    old row 1: done in new", out)
        self.assertNotIn("old row 2", out)
        self.assertIn("Note thing", self.keryx("inbox"))
        self.assertNotIn("Hash thing", self.keryx("inbox"))

    def test_also_writes_neither_row_when_one_is_missing(self):
        self.rows("old", (1, "next", "Thing 1", "safe"), (1, "next", "Thing 2", "safe"))
        before = self.log_text("old")
        code, _, _ = cli(self.repo, ["answer", "--slug", "old", "1", "dropped", "--also", "9"], self.env)
        self.assertEqual(code, 1)
        self.assertEqual(self.log_text("old"), before)
        self.assertIn("Thing 1", self.keryx("inbox"))

    def test_a_near_copy_is_named_and_a_shared_ordinary_word_is_not(self):
        original = "Unusual options flow: the delayed source answers 403 and hits our rate limit"
        self.rows("a", (1, "next", original, "safe"))
        near = self.keryx("log", "--slug", "b", "next", original + " today", "w", "e", "safe")
        self.assertIn("alike     a row 1", near)
        self.assertNotIn("alike     b row", near)
        plain = self.keryx("log", "--slug", "b", "next", "Raise the rate limit for the export", "w", "e", "safe")
        self.assertNotIn("alike", plain)

    def test_at_most_three_repeats_are_named(self):
        text = "alpha beta gamma delta epsilon zeta"
        self.rows("a", *[(1, "next", text, "safe") for _ in range(4)])
        out = self.keryx("log", "--slug", "b", "next", text, "w", "e", "safe")
        self.assertEqual(sum(line.startswith("alike     ") for line in out.splitlines()), 3)
        self.assertIn("row 1", out.splitlines()[0])

    def test_fourteen_days_stays_and_a_risk_dated_ahead_stays(self):
        self.rows("old", (13.5, "next", "Edge idea", "safe"), (15, "next", "Past idea", "safe"),
                  (40, "next", f"Price the launch on {day(10)}", "risk"),
                  (40, "next", f"Ship the export on {day(-3)}", "safe"),
                  (40, "next", f"Ship the archive on {day(-20)}", "safe"))
        out = self.keryx("inbox")
        self.assertIn("Edge idea", out)
        self.assertNotIn("Past idea", out)
        self.assertIn("Price the launch", out)
        self.assertIn("Ship the export", out)
        self.assertNotIn("Ship the archive", out)
        self.assertIn("2 older than 14 days", out)
        self.assertIn("Ship the archive", self.keryx("inbox", "--old"))

    def test_one_day_is_the_shortest_age_the_repository_can_set(self):
        self.keryx("repo", "--followup-days", "1")
        self.rows("old", (2, "next", "Two days", "safe"), (0.5, "next", "Half a day", "safe"))
        out = self.keryx("inbox")
        self.assertNotIn("Two days", out)
        self.assertIn("Half a day", out)
        self.assertIn("1 older than 1 day", out)
        self.assertNotEqual(cli(self.repo, ["repo", "--followup-days", "-3"], self.env)[0], 0)

    def test_an_executor_cannot_close_a_follow_up_by_naming_it(self):
        self.rows("old", (1, "next", "Keep me", "safe"))
        before = self.log_text("old")
        code, _, err = cli(self.repo, ["log", "--slug", "new", "intake", "a", "b", "c", "d", "--from", "old:1"],
                           {**self.env, "KERYX_EXECUTOR": "1"})
        self.assertEqual(code, 1)
        self.assertIn("executor", err)
        self.assertEqual(self.log_text("old"), before)
        self.assertFalse((self.repo / ".keryx" / "runs" / "new" / "decisions.tsv").exists())

    def test_showing_old_rows_does_not_rewrite_them(self):
        self.rows("old", (20, "next", "Stale idea", "safe"), (1, "next", "Owner's call", "price"))
        before = self.log_text("old")
        out = self.keryx("inbox", "--limit", "1")
        self.assertIn("Owner's call", out)
        self.assertNotIn("Stale idea", out)
        self.keryx("inbox", "--old")
        self.assertEqual(self.log_text("old"), before)


class ARewordedRepeatIsNamed(unittest.TestCase):
    def test_two_wordings_of_one_task_are_alike_and_a_neighbour_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            env = machine(tmp)
            for slug, text in (("a", "Per-region cap for the checker (north back under a cap), tests first, level from data"),
                               ("b", "Start date field in the incident form"),
                               ("c", "checker: smaller pages for the export")):
                self.assertEqual(cli(repo, ["log", "--slug", slug, "next", text, "w", "e", "safe"], env)[0], 0)
            code, out, err = cli(repo, ["log", "--slug", "d", "next",
                                        "checker: take north back in when the per-region rate cap is live", "w", "e",
                                        "safe"], env)
            self.assertEqual(code, 0, out + err)
            self.assertRegex(out, r"(?m)^alike     a row 1: ")
            self.assertNotRegex(out, r"(?m)^alike     [bc] row")


if __name__ == "__main__":
    unittest.main()
