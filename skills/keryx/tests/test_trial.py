"""Locked trial tests for assignment, executor listing, and config validation."""

import collections
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import LIMITED, machine  # noqa: E402

RUN = "trialrun"
SLICE = "trialrun-check"
TRIAL = {"name": "trial-test", "arms": ["subagent", "cli"], "sizes": ["M"],
         "seed": "trial-seed", "until": "2099-01-01"}


def run_keryx(repo, env, *argv):
    return subprocess.run([sys.executable, keryx.__file__, *argv], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=20)


def trial_machine(tmp, **config):
    return {**os.environ, "HOME": tmp, "GIT_ALLOW_PROTOCOL": "", **machine(tmp, **config)}


class TrialAssignment(unittest.TestCase):
    def test_trial_arm_is_stable_across_slices(self):
        # With this seed the raw digests of RUN and SLICE select different arms.
        arm = keryx.trial_arm(TRIAL, RUN)
        self.assertEqual(arm, "subagent")
        self.assertEqual(keryx.trial_arm(TRIAL, RUN), arm)
        self.assertEqual(keryx.trial_arm(TRIAL, SLICE), arm)

    def test_trial_arm_balances_two_arms(self):
        counts = collections.Counter(keryx.trial_arm(TRIAL, f"synthetic{i}") for i in range(1000))
        self.assertCountEqual(counts.keys(), TRIAL["arms"])
        for arm, count in counts.items():
            self.assertTrue(450 <= count <= 550, f"{arm} was assigned {count} of 1000 slugs")


class TrialExecutors(unittest.TestCase):
    def test_executors_reorders_only_for_active_matching_trial(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = trial_machine(tmp, trial=TRIAL)
            active = run_keryx(tmp, env, "executors", "--size", "M", "--slug", RUN)
            self.assertEqual(active.returncode, 0, active.stderr)
            arm = keryx.trial_arm(TRIAL, RUN)
            self.assertEqual(active.stdout.splitlines(), [arm, "cli"])
            self.assertIn(f"trial {TRIAL['name']}: arm {arm} for {RUN}", active.stderr.splitlines())

            for label, size, config in (
                ("other size", "S", {"trial": TRIAL}),
                ("expired", "M", {"trial": {**TRIAL, "until": "2000-01-01"}}),
                ("no trial", "M", {}),
            ):
                with self.subTest(case=label):
                    env = trial_machine(tmp, **config)
                    args = ("executors", "--size", size)
                    baseline = run_keryx(tmp, env, *args)
                    with_slug = run_keryx(tmp, env, *args, "--slug", RUN)
                    self.assertEqual(baseline.returncode, 0, baseline.stderr)
                    self.assertEqual(with_slug.returncode, 0, with_slug.stderr)
                    self.assertEqual(with_slug.stdout, baseline.stdout)
                    self.assertEqual(with_slug.stderr, baseline.stderr)

    def test_executors_reports_an_unavailable_trial_arm(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The selected arm is subagent for RUN and this seed.
            env = trial_machine(tmp)
            limits_path = Path(env["KERYX_CONFIG"]).with_name("limits.json")
            limits_path.write_text(json.dumps({"subagent": LIMITED["cli"]}))
            baseline = run_keryx(tmp, env, "executors", "--size", "M")
            self.assertEqual(baseline.returncode, 0, baseline.stderr)
            self.assertEqual(baseline.stdout.splitlines(), ["cli"])

            env = trial_machine(tmp, trial=TRIAL)
            limited = run_keryx(tmp, env, "executors", "--size", "M", "--slug", RUN)
            self.assertEqual(limited.returncode, 0, limited.stderr)
            self.assertEqual(limited.stdout, baseline.stdout)
            self.assertIn(f"trial {TRIAL['name']}: arm subagent unavailable — {RUN} not in the trial",
                          limited.stderr.splitlines())

    def test_config_refuses_malformed_trials_and_names_the_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            for field, value in (("arms", []), ("arms", ["cli", "unknown-runner"]), ("until", "2026-02-30")):
                with self.subTest(field=field, value=value):
                    env = trial_machine(tmp, trial={**TRIAL, field: value})
                    result = run_keryx(tmp, env, "executors")
                    self.assertNotEqual(result.returncode, 0, f"accepted invalid trial.{field}: {value!r}")
                    self.assertIn("trial", result.stderr)
                    self.assertIn(field, result.stderr)


if __name__ == "__main__":
    unittest.main()
