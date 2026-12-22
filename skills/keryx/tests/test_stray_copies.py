"""macOS leaves a binary `._name` beside each file it copies to another disk. A run folder that moved machines is full
of them: they are no review round, no findings and no lock."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from test_field_adapter import cli, machine  # noqa: E402
from test_field_finish import log, state  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

STRAY = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \xa3\xff"


class StrayCopiesAreNotRunFiles(unittest.TestCase):
    def test_reviews_and_locks_ignore_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, run, base, head = _two_commit_repo(tmp)
            env = machine(tmp)
            log(repo, "s", "intake", "task", env=env)
            d = state(repo, "s")
            (d / "review").mkdir()
            (d / "locked").mkdir()
            (d / "rounds" / "01").mkdir(parents=True)
            for n in range(3):
                (d / "review" / f"._{n}aaaaaaaaaaa..{n}bbbbbbbbbbb.findings.md").write_bytes(STRAY)
            (d / "locked" / "._01.json").write_bytes(STRAY)
            shown = run("show", "--name-only", "--format=", head).split()[0]
            (d / "locked" / "01.json").write_text(json.dumps(
                {"path": shown, "block": run("show", f"{head}:{shown}")}))
            code, out, err = cli(repo, ["review-brief", "--slug", "s", "--base", base, "--head", head], env)
            self.assertEqual(code, 0, out + err)
            (d / "agent.json").write_text(json.dumps(
                {"slug": "s", "runner": "cli", "workspace": str(repo), "branch": "main", "baseSha": base}))
            code, out, err = cli(repo, ["locked", "--slug", "s", "--ref", head], env)
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("._", out)
            code, out, err = cli(repo, ["finish", "--slug", "s", "--head", head], env)
            self.assertIn("NOT FINISHED", out, err)


if __name__ == "__main__":
    unittest.main()
