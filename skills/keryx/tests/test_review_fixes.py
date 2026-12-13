"""Fixes from the fresh review of efficiency-research: the CHECK block shows uncommitted work, and spend can measure
requests per background command across the window's edge."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402,F401
from test_field_adapter import cli  # noqa: E402
from test_spend import _fixture, _spend  # noqa: E402
from test_wait_check import _subagent_round  # noqa: E402


class CheckBlockShowsUncommittedWork(unittest.TestCase):
    def test_an_uncommitted_file_is_named_in_the_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, head = _subagent_round(tmp)
            wt = Path(json.loads((d / "agent.json").read_text())["workspace"])
            (wt / "impl.py").write_text("x = 1\n")
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertIn("CHECK", out)
            self.assertIn("1 uncommitted", out)

    def test_a_clean_worktree_says_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, head = _subagent_round(tmp)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertRegex(out, r"worktree\s+clean")


class SpendRequestsPerBackgroundCommand(unittest.TestCase):
    def test_background_commands_carry_requests_and_their_median(self):
        with tempfile.TemporaryDirectory() as tmp:
            _fixture(Path(tmp))
            p = _spend("--root", tmp, "--since", "2026-12-01T00:00:00Z", "--until", "2026-12-11T00:00:00Z", "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            wait = json.loads(p.stdout)["background_commands"]["keryx-wait"]
            self.assertEqual(wait["requests"], 1)
            self.assertEqual(wait["median_requests"], 1)

    def test_a_command_started_before_the_window_still_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            _fixture(Path(tmp))
            p = _spend("--root", tmp, "--since", "2026-12-10T10:30:00Z", "--until", "2026-12-11T00:00:00Z", "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["background_commands"]["keryx-wait"]["episodes"], 1)
            self.assertNotIn("unlinked", out["background_commands"])
            self.assertNotIn("human", out["triggers"])

    def test_a_replayed_user_record_is_one_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _fixture(root)
            proj = root / "proj-a"
            lines = (proj / "s1.jsonl").read_text().splitlines(keepends=True)
            human = json.loads(lines[1])
            human["uuid"] = "u-human"
            lines[1] = json.dumps(human) + "\n"
            (proj / "s1.jsonl").write_text("".join(lines))
            replay = dict(human, sessionId="s2")
            (proj / "s2.jsonl").write_text(json.dumps(replay) + "\n")
            p = _spend("--root", tmp, "--since", "2026-12-01T00:00:00Z", "--until", "2026-12-11T00:00:00Z", "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            human_row = json.loads(p.stdout)["triggers"]["human"]
            self.assertEqual(human_row["episodes"], 1)
            self.assertAlmostEqual(human_row["weighted"], 320.0)


class SubagentRunJsonFromCreate(unittest.TestCase):
    def test_create_writes_runner_subagent_into_run_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, head = _subagent_round(tmp)
            run = json.loads((d / "rounds" / "01" / "run.json").read_text())
            self.assertEqual(run["runner"], "subagent")


if __name__ == "__main__":
    unittest.main()
