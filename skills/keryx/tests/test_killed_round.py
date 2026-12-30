"""A round whose whole process group was killed (out of memory, a reboot) leaves no exit code. It has ended: read as
RUNNING it blocked the hand-over for good, because only an ended round may change hands."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from test_field_adapter import cli, machine  # noqa: E402
from test_field_finish import log, state  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402

CALL = {"type": "tool_call", "subtype": "started", "call_id": "a"}
DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "Status: DONE", "duration_ms": 5}


class AKilledRoundHasEnded(unittest.TestCase):
    def wait(self, tmp, events):
        repo = _two_commit_repo(tmp)[0]
        env = machine(tmp, executors=["cli", "subagent"])
        log(repo, "s", "intake", "task", env=env)
        d = state(repo, "s")
        r = d / "rounds" / "01"
        r.mkdir(parents=True)
        gone = subprocess.Popen(["true"])
        gone.wait()
        (d / "agent.json").write_text(json.dumps(
            {"slug": "s", "runner": "cli", "workspace": str(repo), "branch": "main", "baseSha": "x"}))
        (r / "run.json").write_text(json.dumps({"runner": "cli", "pid": gone.pid, "status": "RUNNING"}))
        (r / "prompt.md").write_text("Mode: IMPLEMENT\n")
        (r / "events.ndjson").write_text("".join(json.dumps(e) + "\n" for e in events))
        summary = d / "summary.json"
        summary.unlink(missing_ok=True)
        code, out, err = cli(repo, ["wait", "--slug", "s", "--no-check"], env)
        self.assertTrue(summary.exists(), "an ended round must refresh the run summary")
        self.assertIsNone(json.loads(summary.read_text())["finished"])
        return code, out + err, json.loads((r / "run.json").read_text())["status"]

    def test_without_a_report_it_is_an_error_and_the_next_command_is_printed(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, status = self.wait(tmp, [CALL])
            self.assertEqual((code, status), (2, "ERROR"), out)
            self.assertRegex(out, r"(?m)^next +keryx.py create --slug s --runner subagent ")

    def test_after_its_report_it_is_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, status = self.wait(tmp, [CALL, DONE])
            self.assertEqual((code, status), (0, "FINISHED"), out)


if __name__ == "__main__":
    unittest.main()
