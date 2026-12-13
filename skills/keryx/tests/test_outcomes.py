"""keryx outcomes: first-pass acceptance and failures per executor, from the rounds keryx already writes."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402,F401
from test_field_adapter import cli  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402


def _round(runs: Path, slug: str, nn: str, mode: str, status: str, runner: str | None = None) -> None:
    r = runs / slug / "rounds" / nn
    r.mkdir(parents=True)
    (r / "prompt.md").write_text(f"Mode: {mode}\nGoal: x\n")
    run = {"status": status, "startedAt": "2026-12-10T10:00:00Z"}
    if runner:
        run["runner"] = runner
    (r / "run.json").write_text(json.dumps(run))


def _agent(runs: Path, slug: str, runner: str) -> None:
    (runs / slug).mkdir(parents=True, exist_ok=True)
    (runs / slug / "agent.json").write_text(json.dumps({"slug": slug, "runner": runner}))


def _fixture(other: Path) -> None:
    runs = other / ".keryx" / "runs"
    _agent(runs, "a", "cli")
    _round(runs, "a", "01", "TESTS-ONLY then IMPLEMENT", "FINISHED")
    _agent(runs, "b", "cli")
    _round(runs, "b", "01", "IMPLEMENT", "FINISHED")
    _round(runs, "b", "02", "FIX", "FINISHED")
    _agent(runs, "c", "subagent")                       # escalated: round 01 ran on cli and errored
    _round(runs, "c", "01", "IMPLEMENT", "ERROR", runner="cli")
    _round(runs, "c", "02", "IMPLEMENT", "FINISHED")
    _agent(runs, "d", "cli")                            # still running: rounds count, no accepted slice yet
    _round(runs, "d", "01", "IMPLEMENT", "RUNNING")


class OutcomesPerRunner(unittest.TestCase):
    def test_first_pass_rounds_and_errors_per_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, *_ = _two_commit_repo(tmp)
            other = Path(tmp) / "other"
            _fixture(other)
            code, out, err = cli(repo, ["outcomes", "--repo", str(other), "--json"])
            self.assertEqual(code, 0, out + err)
            runners = json.loads(out)["runners"]
            self.assertEqual(runners["cli"]["slices"], 2)
            self.assertEqual(runners["cli"]["first_pass"], 1)
            self.assertEqual(runners["cli"]["rounds"], 5)
            self.assertEqual(runners["cli"]["error"], 1)
            self.assertEqual(runners["subagent"]["slices"], 1)
            self.assertEqual(runners["subagent"]["first_pass"], 0)
            self.assertEqual(runners["subagent"]["rounds"], 1)
            self.assertEqual(runners["subagent"]["error"], 0)

    def test_table_names_each_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, *_ = _two_commit_repo(tmp)
            other = Path(tmp) / "other"
            _fixture(other)
            code, out, err = cli(repo, ["outcomes", "--repo", str(other)])
            self.assertEqual(code, 0, out + err)
            self.assertIn("cli", out)
            self.assertIn("subagent", out)
            self.assertIn("1/2", out)


class SubagentRoundsNameTheirRunner(unittest.TestCase):
    def test_a_dispatched_subagent_round_records_runner_subagent(self):
        src = Path(keryx.__file__).read_text()
        self.assertNotIn('save_json(r / "run.json", {"status": "DISPATCHED", "startedAt": now()})', src)
        self.assertIn('"runner": "subagent"', src)


if __name__ == "__main__":
    unittest.main()
