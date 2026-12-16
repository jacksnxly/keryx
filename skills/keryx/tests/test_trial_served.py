"""Locked trial tests for served-model records and cost attribution."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_trial import RUN, SLICE, TRIAL, keryx, run_keryx, trial_machine
from test_field_adapter import brief
from test_keryx import _two_commit_repo

TERRA = "gpt-6.1-terra"
SOL = "gpt-6.2-sol"
USAGE = {"input_tokens": 16778, "output_tokens": 5, "total_tokens": 16783}
TRACE = "2026-12-16T13:50:52.953985Z TRACE tungstenite::protocol"
FRAME_DUMPS = [
    f"{TRACE}::frame::frame: Parsed headers [129, 126]\n",
    f"{TRACE}::frame::frame: Payload: [123, 34, 116, 121, 112, 101, 34]\n",
]
WARNING = "warning: connection closed\n"


def _frame(event, model, tier, status, usage):
    payload = {"type": event, "response": {"model": model, "service_tier": tier, "status": status, "usage": usage}}
    return f"{TRACE}: Received message {json.dumps(payload, separators=(',', ':'))}\n"


COMPLETED = _frame("response.completed", TERRA, "default", "completed", USAGE)
FAILED = _frame("response.failed", SOL, "default", "failed", None)
SERVED = {"event": "response.completed", "model": TERRA, "serviceTier": "default",
          "status": "completed", "usage": USAGE}


def _fake_codex(tmp, stderr_lines, exit_code):
    bin_dir = Path(tmp) / "bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / "codex"
    turn = json.dumps({"type": "turn.completed", "usage": USAGE})
    script.write_text(f"""#!{sys.executable}
import sys

if sys.argv[1:] == ["login", "status"]:
    print("Logged in using ChatGPT")
    sys.exit(0)
if sys.argv[1:2] != ["exec"]:
    sys.exit(1)
sys.stderr.write({''.join(stderr_lines)!r})
print({turn!r})
sys.exit({exit_code})
""")
    script.chmod(0o755)
    return f"{bin_dir}{os.pathsep}{os.defpath}"


def _json_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class ServedFilter(unittest.TestCase):
    def test_served_filter_writes_terminal_frames_and_keeps_the_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "served.jsonl"
            kept = keryx.served_filter([*FRAME_DUMPS, COMPLETED, FAILED, WARNING], path)
            self.assertEqual(kept, [WARNING])
            self.assertEqual(_json_lines(path), [
                SERVED,
                {"event": "response.failed", "model": SOL, "serviceTier": "default", "status": "failed", "usage": None},
            ])


class ServedRounds(unittest.TestCase):
    def _machine(self, tmp, **config):
        providers = {
            "codex-sol": {"runner": "codex", "codexHome": str(Path(tmp) / "sol"), "model": SOL},
            "codex-terra": {"runner": "codex", "codexHome": str(Path(tmp) / "terra"), "model": TERRA},
        }
        return trial_machine(tmp, executors=list(providers), providers=providers, **config)

    def _finished_round(self, tmp, repo, head, env, slug, exit_code, stderr_lines):
        env = {**env, "PATH": _fake_codex(tmp, stderr_lines, exit_code)}
        created = run_keryx(repo, env, "create", "--slug", slug, "--runner", "codex-sol", "--ref", head,
                            "--prompt-file", brief(tmp))
        self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
        folder = repo / ".keryx" / "runs" / slug / "rounds" / "01"
        exit_file = folder / "exit.code"
        # Only call wait on a completed fixture so it never inspects a timed-out process tree.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if exit_file.exists() and exit_file.read_text().endswith("\n"):
                break
            time.sleep(0.02)
        else:
            self.fail(f"the fake executor did not record an exit for {slug}")
        self.assertEqual(exit_file.read_text().strip(), str(exit_code))
        waited = run_keryx(repo, env, "wait", "--slug", slug, "--no-check", "--rate-retries", "0")
        self.assertEqual(waited.returncode, 2 if exit_code else 0, waited.stdout + waited.stderr)
        self.assertEqual(json.loads((folder / "run.json").read_text())["exit"], exit_code)
        return folder

    def test_codex_round_records_served_frame_and_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, head = _two_commit_repo(tmp)
            folder = self._finished_round(tmp, repo, head, self._machine(tmp), RUN, 3,
                                          [*FRAME_DUMPS, COMPLETED, WARNING])
            served_path = folder / "served.jsonl"
            self.assertTrue(served_path.is_file(), "the round did not write served.jsonl")
            self.assertEqual(_json_lines(served_path), [SERVED])
            stderr = (folder / "stderr.log").read_text()
            self.assertNotIn("Received message", stderr)
            self.assertIn(WARNING, stderr)

    def test_cost_rows_record_folded_slug_trial_arm_and_served_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, head = _two_commit_repo(tmp)
            trial = {**TRIAL, "arms": ["codex-terra", "codex-sol"]}
            env = self._machine(tmp, budget=True, trial=trial)
            for slug, phase, decision in ((RUN, "size", "M"), (RUN, "plan", f"dispatched {SLICE}"),
                                          ("outside", "size", "S")):
                logged = run_keryx(repo, env, "log", "--slug", slug, phase, decision, "test", "-", "-")
                self.assertEqual(logged.returncode, 0, logged.stdout + logged.stderr)

            assigned = run_keryx(repo, env, "executors", "--size", "M", "--slug", SLICE)
            self.assertEqual(assigned.returncode, 0, assigned.stdout + assigned.stderr)
            self._finished_round(tmp, repo, head, env, SLICE, 0, [COMPLETED])
            self._finished_round(tmp, repo, head, env, "outside", 0, [])
            trial_row, outside_row = _json_lines(Path(env["KERYX_CONFIG"]).with_name("costs.jsonl"))
            self.assertEqual(trial_row.get("slug"), RUN, "the cost row is missing the folded run slug")
            self.assertEqual(trial_row["runner"], "codex-sol")
            self.assertEqual(trial_row["trial"], {"name": trial["name"], "arm": "codex-terra"})
            self.assertEqual(trial_row["servedModels"], [TERRA])
            self.assertEqual(trial_row["serviceTiers"], ["default"])
            self.assertEqual(outside_row["slug"], "outside")
            self.assertNotIn("trial", outside_row)
            self.assertEqual(outside_row["servedModels"], [])


if __name__ == "__main__":
    unittest.main()
