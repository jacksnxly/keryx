"""When an executor round ends FINISHED, keryx runs the mechanical check itself and prints one CHECK block, so the
coordinator wakes to judge instead of typing fetch, locked and gates."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402,F401
from test_field_adapter import cli, machine  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

ID = ["-c", "user.email=t@t", "-c", "user.name=t"]


def _subagent_round(tmp):
    repo = _two_commit_repo(tmp)[0]
    env = machine(tmp)
    brief = Path(tmp) / "brief.md"
    brief.write_text("Mode: IMPLEMENT\nGoal: x\n")
    assert cli(repo, ["log", "--slug", "wc", "size", "M", "slice", "-", "-"], env)[0] == 0
    code, out, err = cli(repo, ["create", "--slug", "wc", "--runner", "subagent", "--prompt-file", str(brief)], env)
    assert code == 0, err
    d = repo / ".keryx" / "runs" / "wc"
    wt = Path(json.loads((d / "agent.json").read_text())["workspace"])
    (wt / "test_app.py").write_text("def test_f():\n    assert True\n")
    subprocess.run(["git", "-C", str(wt), "add", "test_app.py"], check=True)
    subprocess.run(["git", "-C", str(wt), *ID, "commit", "-q", "-m",
                    "feat: f\n\nCo-Authored-By: Claude <noreply@anthropic.com>"], check=True)
    head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()
    (d / "locked").mkdir(exist_ok=True)
    (d / "locked" / "01.json").write_text(json.dumps({"path": "test_app.py", "block": "def test_f():"}))
    return repo, env, d, head


class MarkFinishedRunsTheMechanicalCheck(unittest.TestCase):
    def test_finished_prints_one_check_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, head = _subagent_round(tmp)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED"], env)
            self.assertEqual(code, 0, out + err)
            self.assertIn("CHECK", out)
            self.assertIn(head[:12], out)
            self.assertIn("1/1 intact", out)
            self.assertIn("no gate file changed", out)
            self.assertIn("1 commit with an attribution line", out)
            self.assertEqual((d / "head.txt").read_text().strip(), head)

    def test_a_failed_round_prints_no_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, head = _subagent_round(tmp)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "ERROR"], env)
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("CHECK", out)

    def test_no_check_skips_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, env, d, head = _subagent_round(tmp)
            code, out, err = cli(repo, ["mark", "--slug", "wc", "--status", "FINISHED", "--no-check"], env)
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("CHECK", out)


class SpendIsAKeryxCommand(unittest.TestCase):
    def test_keryx_spend_runs_the_spend_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _two_commit_repo(tmp)[0]
            empty = Path(tmp) / "logs"
            empty.mkdir()
            p = subprocess.run([sys.executable, str(Path(keryx.__file__)), "spend", "--root", str(empty), "--json"],
                               cwd=repo, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads(p.stdout)["requests"], 0)


if __name__ == "__main__":
    unittest.main()
