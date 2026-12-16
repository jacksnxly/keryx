"""Trial hints and streamed served-model diagnostics on the real command path."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_trial import RUN, SLICE, TRIAL, keryx, run_keryx, trial_machine
from test_trial_served import COMPLETED, SOL, TERRA, TRACE, USAGE, WARNING, _frame
from test_field_adapter import brief
from test_keryx import _two_commit_repo


class TrialHint(unittest.TestCase):
    def test_matching_size_without_slug_prints_hint_and_keeps_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = run_keryx(tmp, trial_machine(tmp), "executors", "--mode", "IMPLEMENT", "--size", "M")
            result = run_keryx(tmp, trial_machine(tmp, trial=TRIAL), "executors", "--mode", "IMPLEMENT", "--size", "M")
            self.assertEqual(baseline.returncode, 0, baseline.stderr)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, baseline.stdout)
            self.assertEqual(result.stderr, baseline.stderr + f"trial {TRIAL['name']}: pass --slug to assign an arm\n")

    def test_trial_assigns_slice_before_a_run_folder_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, _ = _two_commit_repo(tmp)
            result = run_keryx(repo, trial_machine(tmp, trial=TRIAL), "executors", "--slug", SLICE)
            self.assertEqual(result.returncode, 0, result.stderr)
            arm = keryx.trial_arm(TRIAL, SLICE)
            self.assertEqual(result.stdout.splitlines()[0], arm)
            self.assertIn(f"trial {TRIAL['name']}: arm {arm} for {RUN}", result.stderr.splitlines())


class TrialAttribution(unittest.TestCase):
    def test_an_unrelated_prefix_run_does_not_lend_its_slug_or_trial(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = trial_machine(tmp, budget=True, trial=TRIAL)
            parent = Path(tmp) / "runs" / RUN
            parent.mkdir(parents=True)
            (parent / "decisions.tsv").write_text("ts\tphase\tdecision\twhy\tevidence\tresult\n"
                                                  "t\tsize\tM\ttest\t-\t-\n")
            standalone = parent.with_name(SLICE)
            round_dir = standalone / "rounds" / "01"
            round_dir.mkdir(parents=True)
            keryx._record_round_cost(standalone, {"runner": "cli"}, round_dir, {"status": "FINISHED"}, [], env)
            row, = keryx.cost_samples(env)
            self.assertEqual(row["slug"], SLICE)
            self.assertNotIn("trial", row)


class ServedDiagnostics(unittest.TestCase):
    def _create(self, tmp, behavior, *, agent_env=(), login=True):
        repo, _, _, head = _two_commit_repo(tmp)
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "codex"
        turn = {"type": "turn.completed", "usage": USAGE}
        fake.write_text(f"""#!{sys.executable}
import os, sys, time
from pathlib import Path

if sys.argv[1:] == ["login", "status"]:
    print("Logged in using ChatGPT")
    sys.exit(0)
if sys.argv[1:2] != ["exec"]:
    sys.exit(1)
{behavior}
print({json.dumps(turn)!r})
""")
        fake.chmod(0o755)
        provider = {"runner": "codex", "model": TERRA, "codexHome": str(Path(tmp) / "login")}
        if not login:
            key = Path(tmp) / "fixture.key"
            key.write_text("fake-fixture-only\n")
            provider = {"runner": "codex", "model": TERRA, "keyFile": str(key), "baseUrl": "https://example.invalid/v1"}
        env = trial_machine(tmp, executors=["test-provider"], providers={"test-provider": provider})
        env["PATH"] = str(bin_dir) + os.pathsep + os.defpath
        env.pop("RUST_LOG", None)
        result = run_keryx(repo, env, "create", "--slug", "diag", "--runner", "test-provider", "--ref", head,
                           "--prompt-file", brief(tmp), *agent_env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        folder = repo / ".keryx" / "runs" / "diag" / "rounds" / "01"
        return repo, env, folder

    def _wait_for(self, condition, message):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.02)
        self.fail(message)

    def _wait(self, repo, env, folder, *args):
        exit_file = folder / "exit.code"
        self._wait_for(lambda: exit_file.exists() and exit_file.read_text().endswith("\n"),
                       "the fake did not exit and finish draining stderr")
        result = run_keryx(repo, env, "wait", "--slug", "diag", *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_launch_sets_rust_log_and_honors_agent_override(self):
        default = "warn,tungstenite::protocol=trace,tungstenite::protocol::frame=off"
        for login, agent_env, expected in ((True, (), default), (False, ("--env", "RUST_LOG=error"), "error")):
            with self.subTest(login=login), tempfile.TemporaryDirectory() as tmp:
                observed = Path(tmp) / "observed-rust-log"
                behavior = f"Path({str(observed)!r}).write_text(os.environ.get('RUST_LOG', ''))"
                repo, env, folder = self._create(tmp, behavior, agent_env=agent_env, login=login)
                self._wait(repo, env, folder, "--no-check")
                self.assertEqual(observed.read_text(), expected)

    def test_stderr_filter_drains_large_trace_while_round_is_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "release"
            dump = f"{TRACE}::frame::frame: Payload: [" + "123," * 256 + "0]\n"
            span_dump = dump.replace("TRACE tungstenite", "TRACE ws_round{lane=1}: tungstenite")
            behavior = f"""for _ in range(5000):
    sys.stderr.write({dump!r})
sys.stderr.write({span_dump!r})
sys.stderr.write({WARNING!r})
sys.stderr.flush()
deadline = time.monotonic() + 10
while not Path({str(release)!r}).exists():
    if time.monotonic() >= deadline:
        sys.exit(3)
    time.sleep(0.02)"""
            repo, env, folder = self._create(tmp, behavior, login=False)
            stderr = folder / "stderr.log"
            try:
                self._wait_for(lambda: stderr.read_bytes().endswith(WARNING.encode()),
                               "the warning did not reach stderr.log while the fake was still running")
                self.assertEqual(stderr.stat().st_size, len(WARNING.encode()))
            finally:
                release.touch()
            self._wait(repo, env, folder, "--no-check")
            self.assertEqual(stderr.read_text(), WARNING)

    def test_round_exit_does_not_wait_for_a_descendants_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "release"
            child = f"""import time
from pathlib import Path
deadline = time.monotonic() + 15
while time.monotonic() < deadline and not Path({str(release)!r}).exists():
    time.sleep(0.02)
"""
            behavior = f"""import subprocess
subprocess.Popen([sys.executable, '-c', {child!r}], stdout=subprocess.DEVNULL)
sys.stderr.write({COMPLETED!r})"""
            repo, env, folder = self._create(tmp, behavior)
            try:
                out = self._wait(repo, env, folder)
                self.assertIn(f"served  {TERRA} (tier default)", out)
            finally:
                release.touch()

    def test_wait_check_reports_confirmed_missing_and_mismatched_models(self):
        warmup = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        cases = (
            (_frame("response.completed", TERRA, "auto", "completed", warmup) + COMPLETED,
             f"served  {TERRA} (tier default)"),
            ("", "served  not confirmed"),
            (_frame("response.completed", SOL, "default", "completed", USAGE),
             f"served  MISMATCH requested {TERRA}, served {SOL}"),
        )
        for stderr, mark in cases:
            with self.subTest(expected=mark), tempfile.TemporaryDirectory() as tmp:
                repo, env, folder = self._create(tmp, f"sys.stderr.write({stderr!r})")
                out = self._wait(repo, env, folder)
                self.assertIn("CHECK  diag 01 FINISHED", out)
                self.assertEqual([line.strip() for line in out.splitlines() if line.strip().startswith("served  ")],
                                 [mark])
