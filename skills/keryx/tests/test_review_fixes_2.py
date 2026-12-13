"""Fixes from review round 2 of efficiency-research."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import cli  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_outcomes import _agent, _round  # noqa: E402
from test_spend import _spend  # noqa: E402


class AModeThatMentionsQaIsNotAQaRound(unittest.TestCase):
    def test_a_fix_round_for_qa_findings_breaks_first_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, *_ = _two_commit_repo(tmp)
            runs = Path(tmp) / "other" / ".keryx" / "runs"
            _agent(runs, "q", "cli")
            _round(runs, "q", "01", "IMPLEMENT", "FINISHED")
            _round(runs, "q", "02", "FIX (QA findings on the real page)", "FINISHED")
            code, out, err = cli(repo, ["outcomes", "--repo", str(Path(tmp) / "other"), "--json"])
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["runners"]["cli"]["first_pass"], 0)


class NoLocalWorktreeIsNotClean(unittest.TestCase):
    def test_the_worktree_row_says_n_a_without_a_workspace(self):
        self.assertIn("n/a", keryx._worktree_line(None))


class SpendReadsTheRealRecordLayout(unittest.TestCase):
    def test_type_after_a_long_prefix_is_still_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            rec = {"parentUuid": "p" * 40, "isSidechain": False, "cwd": "/w/" + "d" * 200,
                   "sessionId": "s9", "version": "9.9.9", "gitBranch": "main", "type": "assistant",
                   "timestamp": "2026-12-10T10:00:00Z", "requestId": "rq",
                   "message": {"model": "claude-opus-5-5", "content": [],
                               "usage": {"input_tokens": 0, "output_tokens": 2}}}
            (proj / "s9.jsonl").write_text(json.dumps(rec) + "\n")
            p = _spend("--root", tmp, "--since", "2026-12-01T00:00:00Z", "--until", "2026-12-11T00:00:00Z", "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["requests"], 1)
            self.assertAlmostEqual(out["total_weighted"], 10.0)


if __name__ == "__main__":
    unittest.main()
