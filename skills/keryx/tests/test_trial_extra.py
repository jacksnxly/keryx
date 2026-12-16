"""Trial hints and streamed served-model diagnostics on the real command path."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_trial import RUN, SLICE, TRIAL, keryx, run_keryx, trial_machine
from test_trial_served import COMPLETED, SERVED, SOL, TERRA, TRACE, USAGE, WARNING, _frame
from test_field_adapter import LIMITED, brief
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
            parent = repo / ".keryx" / "runs" / RUN
            parent.mkdir(parents=True)
            (parent / "PLAN.md").write_text(f"Slice: {SLICE}\n")
            result = run_keryx(repo, trial_machine(tmp, trial=TRIAL), "executors", "--slug", SLICE)
            self.assertEqual(result.returncode, 0, result.stderr)
            arm = keryx.trial_arm(TRIAL, RUN)
            self.assertEqual(result.stdout.splitlines()[0], arm)
            self.assertIn(f"trial {TRIAL['name']}: arm {arm} for {RUN}", result.stderr.splitlines())
            self.assertTrue((parent / "trial.json").is_file())
            own_record = parent.with_name(SLICE) / "trial.json"
            original = own_record.read_bytes()
            self.assertEqual(json.loads(original)["run"], RUN)

            logged = run_keryx(repo, trial_machine(tmp, trial=TRIAL), "log", "--slug", SLICE, "size", "M", "test", "-", "-")
            self.assertEqual(logged.returncode, 0, logged.stderr)
            result = run_keryx(repo, trial_machine(tmp, trial=TRIAL), "executors", "--slug", SLICE)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"trial {TRIAL['name']}: arm {arm} for {RUN}", result.stderr.splitlines())
            self.assertEqual(own_record.read_bytes(), original)


class TrialSelection(unittest.TestCase):
    def test_trial_arm_hashes_the_exact_slug(self):
        self.assertEqual(keryx.trial_arm(TRIAL, "terra-executor-trial"), "subagent")
        self.assertEqual(keryx.trial_arm(TRIAL, SLICE), "cli")

    def test_seed_changes_some_assignments(self):
        slugs = [f"run{i}" for i in range(32)]
        changed = {**TRIAL, "seed": "another-seed"}
        self.assertNotEqual([keryx.trial_arm(TRIAL, slug) for slug in slugs],
                            [keryx.trial_arm(changed, slug) for slug in slugs])

    def test_selection_outside_a_repository_reports_it_cannot_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            slug = "terra-executor-trial"
            result = run_keryx(tmp, trial_machine(tmp, trial=TRIAL), "executors", "--size", "M", "--slug", slug)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"trial {TRIAL['name']}: arm {keryx.trial_arm(TRIAL, slug)} for {slug}",
                          result.stderr.splitlines())
            self.assertIn("(not recorded: no repository)", result.stderr)
            self.assertFalse((Path(tmp) / ".keryx").exists())

    def test_hyphenated_run_gets_one_assignment_before_its_folder_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, _ = _two_commit_repo(tmp)
            slug = "terra-executor-trial"
            path = repo / ".keryx" / "runs" / slug / "trial.json"
            trial = {**TRIAL, "seed": "terra-2026-12-16"}
            expected = keryx.trial_arm(trial, slug)
            env = trial_machine(tmp, trial=trial)
            result = run_keryx(repo, env, "executors", "--size", "M", "--slug", slug)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"trial {trial['name']}: arm {expected} for {slug}", result.stderr.splitlines())
            self.assertEqual((repo / ".keryx" / ".gitignore").read_text(), "*\n")
            record = path.read_bytes()
            assignment = json.loads(record)
            self.assertIsNotNone(keryx._parse_stamp(assignment["assignedAt"]))
            self.assertEqual(assignment, {"name": trial["name"], "arm": expected, "seed": trial["seed"],
                                          "run": slug, "assignedAt": assignment["assignedAt"]})
            os.utime(path, (1_000_000_000, 1_000_000_000))
            stamp = path.stat().st_mtime_ns

            changed = {**trial, "arms": list(reversed(trial["arms"]))}
            env = trial_machine(tmp, trial=changed)
            result = run_keryx(repo, env, "executors", "--size", "M", "--slug", slug)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[0], expected)
            self.assertEqual(path.read_bytes(), record)
            self.assertEqual(path.stat().st_mtime_ns, stamp)

    def test_hotfix_followup_and_its_planned_slice_share_the_followups_arm(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, _ = _two_commit_repo(tmp)
            trial = {**TRIAL, "seed": "terra-2026-12-16"}
            env = trial_machine(tmp, trial=trial)
            runs = repo / ".keryx" / "runs"
            for slug, phase, decision in (("hf", "intake", "lane hotfix"),
                                          ("hf", "followup", "hf-root: the lasting fix"), ("hf-root", "size", "M")):
                result = run_keryx(repo, env, "log", "--slug", slug, phase, decision, "test", "-", "-")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            (runs / "hf-root" / "PLAN.md").write_text("Slice: hf-root-a\n")

            arm = keryx.trial_arm(trial, "hf-root")
            for slug in ("hf-root", "hf-root-a"):
                result = run_keryx(repo, env, "executors", "--size", "M", "--slug", slug)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[0], arm)
                self.assertIn(f"trial {trial['name']}: arm {arm} for hf-root", result.stderr.splitlines())
            self.assertFalse((runs / "hf" / "trial.json").exists())
            self.assertEqual(json.loads((runs / "hf-root" / "trial.json").read_text())["arm"], arm)


class ServedTraceBoundaries(unittest.TestCase):
    def test_warning_that_quotes_received_message_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "served.jsonl"
            warning = "warning: could not parse tungstenite::protocol: Received message metadata\n"
            quoted = COMPLETED.replace("TRACE tungstenite", "TRACE adapter::diagnostics: tungstenite")
            self.assertEqual(keryx.served_filter([warning, quoted], path), [warning, quoted])
            self.assertFalse(path.exists())

    def test_multiline_trace_and_malformed_frame_leave_no_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "served.jsonl"
            warning = "2026-12-16T13:50:53.953985Z WARN adapter: retrying\n"
            outside = "payload: ordinary diagnostic\n"
            lines = [outside, f"{TRACE}::frame::frame: received frame\n", "<FRAME>\n", "final: true\n", "reserved: 0 0 0\n",
                     "opcode: TEXT\n", "length: 6\n", "payload length: 6\n", "payload: 0x7b227479706522\n", " \n",
                     f"{TRACE}: Received message {{invalid-json}}\n", warning, outside]
            self.assertEqual(keryx.served_filter(lines, path), [outside, warning, outside])
            self.assertFalse(path.exists())

    def test_span_prefixed_received_message_is_recorded(self):
        for prefix in ("a{b=c}:d:", "ws_round:"):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "served.jsonl"
                trace = COMPLETED.replace("TRACE tungstenite", f"TRACE {prefix} tungstenite")
                self.assertEqual(keryx.served_filter([trace], path), [])
                self.assertEqual([json.loads(line) for line in path.read_text().splitlines()], [SERVED])

    def test_multiline_received_message_is_dropped_until_next_log_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "served.jsonl"
            boundary = "2026-12-16T13:50:53.953985Z WARN adapter: retrying\n"
            lines = [f"{TRACE}: Received message {{\n", '  "type": "response.completed",\n',
                     '  "response": {"output": ["synthetic frame body"]}\n', "}\n",
                     "warning: continuation without a timestamp\n", boundary, WARNING]
            self.assertEqual(keryx.served_filter(lines, path), [boundary, WARNING])
            self.assertFalse(path.exists())

    def test_complete_received_message_does_not_consume_payload_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "served.jsonl"
            created = _frame("response.created", TERRA, "default", "in_progress", None)
            ordinary = "payload: ordinary diagnostic\n"
            self.assertEqual(keryx.served_filter([created, ordinary, COMPLETED, ordinary], path),
                             [ordinary, ordinary])
            self.assertEqual([json.loads(line) for line in path.read_text().splitlines()], [SERVED])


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
    def _machine(self, tmp, behavior, *, login=True, **config):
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
print('{{"type":"thread.started","thread_id":"trial-session"}}')
{behavior}
print({json.dumps(turn)!r})
""")
        fake.chmod(0o755)
        provider = {"runner": "codex", "model": TERRA, "codexHome": str(Path(tmp) / "login")}
        if not login:
            key = Path(tmp) / "fixture.key"
            key.write_text("fake-fixture-only\n")
            provider = {"runner": "codex", "model": TERRA, "keyFile": str(key), "baseUrl": "https://example.invalid/v1"}
        settings = {"executors": ["test-provider"], "providers": {"test-provider": provider}, **config}
        env = trial_machine(tmp, **settings)
        env["PATH"] = str(bin_dir) + os.pathsep + os.defpath
        env.pop("RUST_LOG", None)
        return repo, env, head

    def _launch(self, tmp, repo, env, head, slug, *agent_env):
        result = run_keryx(repo, env, "create", "--slug", slug, "--runner", "test-provider", "--ref", head,
                           "--prompt-file", brief(tmp), *agent_env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return repo / ".keryx" / "runs" / slug / "rounds" / "01"

    def _create(self, tmp, behavior, *, agent_env=(), login=True, slug="diag", **config):
        repo, env, head = self._machine(tmp, behavior, login=login, **config)
        folder = self._launch(tmp, repo, env, head, slug, *agent_env)
        return repo, env, folder

    def _log(self, repo, env, slug, phase, decision):
        result = run_keryx(repo, env, "log", "--slug", slug, phase, decision, "test", "-", "-")
        self.assertEqual(result.returncode, 0, result.stderr)

    def _select(self, repo, env, slug):
        result = run_keryx(repo, env, "executors", "--size", "M", "--slug", slug)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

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
        result = run_keryx(repo, env, "wait", "--slug", folder.parents[1].name, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_wait_costs_exclude_unassigned_and_unavailable_runs(self):
        for select in (False, True):
            with self.subTest(select=select), tempfile.TemporaryDirectory() as tmp:
                trial = {**TRIAL, "arms": ["subagent", "test-provider"]}
                repo, env, folder = self._create(tmp, "pass", slug=RUN, login=False, budget=True, trial=trial,
                                                 executors=["subagent", "test-provider"])
                logged = run_keryx(repo, env, "log", "--slug", RUN, "size", "M", "test", "-", "-")
                self.assertEqual(logged.returncode, 0, logged.stderr)
                if select:
                    limits = Path(env["KERYX_CONFIG"]).with_name("limits.json")
                    limits.write_text(json.dumps({"subagent": LIMITED["cli"]}))
                    listed = run_keryx(repo, env, "executors", "--size", "M", "--slug", RUN)
                    self.assertEqual(listed.returncode, 0, listed.stderr)
                    self.assertIn(f"arm subagent unavailable — {RUN} not in the trial", listed.stderr)
                self._wait(repo, env, folder, "--no-check")
                row, = keryx.cost_samples(env)
                self.assertEqual(row["size"], "M")
                self.assertNotIn("trial", row)
                path = folder.parents[1] / "trial.json"
                if select:
                    record = json.loads(path.read_text())
                    self.assertEqual(record["excluded"], "arm subagent unavailable")
                else:
                    self.assertFalse(path.exists())

    def test_prepared_slice_retains_its_selection_through_create_and_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = {**TRIAL, "arms": ["subagent", "test-provider"]}
            repo, env, head = self._machine(tmp, "pass", login=False, budget=True, trial=trial,
                                            executors=trial["arms"])
            self._log(repo, env, RUN, "size", "M")
            self._log(repo, env, RUN, "plan", f"dispatched {SLICE}")
            runs = repo / ".keryx" / "runs"
            prep = runs / SLICE / "rounds-in"
            prep.mkdir(parents=True)
            (prep / "brief.md").write_text("Mode: IMPLEMENT\n")

            before = self._select(repo, env, SLICE)
            folder = self._launch(tmp, repo, env, head, SLICE)
            self._wait(repo, env, folder, "--no-check")
            after = self._select(repo, env, SLICE)
            self.assertEqual(before.stdout, after.stdout)
            self.assertEqual(after.stdout.splitlines()[0], "subagent")
            row, = keryx.cost_samples(env)
            self.assertEqual(row["slug"], RUN)
            self.assertEqual(row["trial"], {"name": trial["name"], "arm": "subagent"})

    def test_excluded_slice_does_not_inherit_the_run_selection_in_its_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = {**TRIAL, "arms": ["subagent", "test-provider"]}
            repo, env, head = self._machine(tmp, "pass", login=False, budget=True, trial=trial,
                                            executors=trial["arms"])
            a, b = f"{RUN}-a", f"{RUN}-b"
            self._log(repo, env, RUN, "size", "M")
            self._log(repo, env, RUN, "plan", f"dispatched {a} and {b}")
            runs = repo / ".keryx" / "runs"
            self.assertEqual(self._select(repo, env, a).stdout.splitlines()[0], "subagent")
            first = self._launch(tmp, repo, env, head, a)
            self._wait(repo, env, first, "--no-check")
            root_record = (runs / RUN / "trial.json").read_bytes()

            limits = Path(env["KERYX_CONFIG"]).with_name("limits.json")
            limits.write_text(json.dumps({"subagent": LIMITED["cli"]}))
            self.assertIn(f"arm subagent unavailable — {b} not in the trial", self._select(repo, env, b).stderr)
            second = self._launch(tmp, repo, env, head, b)
            self._wait(repo, env, second, "--no-check")
            follow = run_keryx(repo, env, "followup", "--slug", a, "--prompt-file", brief(tmp))
            self.assertEqual(follow.returncode, 0, follow.stdout + follow.stderr)
            self._wait(repo, env, first.with_name("02"), "--no-check")

            first_row, excluded_row, next_row = keryx.cost_samples(env)
            self.assertNotIn("trial", excluded_row)
            expected = {"name": trial["name"], "arm": "subagent"}
            self.assertEqual(first_row["trial"], expected)
            self.assertEqual(next_row["trial"], expected)
            self.assertEqual((runs / RUN / "trial.json").read_bytes(), root_record)
            record_path = runs / b / "trial.json"
            exclusion = json.loads(record_path.read_text())
            self.assertIsNotNone(keryx._parse_stamp(exclusion["at"]))
            self.assertEqual(exclusion, {"name": trial["name"], "excluded": "arm subagent unavailable",
                                         "run": RUN, "at": exclusion["at"]})

            self.assertIn(f"arm subagent unavailable — {RUN} stays assigned, falling back",
                          self._select(repo, env, RUN).stderr)
            self.assertEqual((runs / RUN / "trial.json").read_bytes(), root_record)
            config = Path(env["KERYX_CONFIG"])
            settings = json.loads(config.read_text())
            settings["trial"]["arms"].reverse()
            config.write_text(json.dumps(settings))
            limits.unlink()
            self.assertEqual(self._select(repo, env, b).stdout.splitlines()[0], "subagent")
            enrolled = json.loads(record_path.read_text())
            self.assertEqual({key: enrolled[key] for key in expected}, expected)
            self.assertNotIn("excluded", enrolled)

    def test_relisting_in_flight_round_keeps_assignment_when_arm_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "release"
            behavior = f"""deadline = time.monotonic() + 10
while not Path({str(release)!r}).exists():
    if time.monotonic() >= deadline:
        sys.exit(3)
    time.sleep(0.02)"""
            trial = {**TRIAL, "arms": ["test-provider", "subagent"]}
            repo, env, head = self._machine(tmp, behavior, login=False, budget=True, trial=trial,
                                            executors=trial["arms"])
            self._log(repo, env, RUN, "size", "M")
            self.assertEqual(self._select(repo, env, RUN).stdout.splitlines()[0], "test-provider")
            path = repo / ".keryx" / "runs" / RUN / "trial.json"
            original = path.read_bytes()
            folder = self._launch(tmp, repo, env, head, RUN)
            try:
                limits = Path(env["KERYX_CONFIG"]).with_name("limits.json")
                limits.write_text(json.dumps({"test-provider": LIMITED["cli"]}))
                selected = self._select(repo, env, RUN)
                self.assertFalse((folder / "exit.code").exists())
            finally:
                release.touch()
            self._wait(repo, env, folder, "--no-check")
            row, = keryx.cost_samples(env)
            self.assertEqual(row.get("trial"), {"name": trial["name"], "arm": "test-provider"})
            self.assertIn(f"trial {trial['name']}: arm test-provider unavailable — {RUN} stays assigned, falling back",
                          selected.stderr.splitlines())
            self.assertEqual(selected.stdout.splitlines(), ["subagent"])
            self.assertEqual(path.read_bytes(), original)

    def test_slice_selection_keeps_parent_exclusion_and_hashes_the_run_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = {**TRIAL, "arms": ["subagent", "test-provider"]}
            repo, env, head = self._machine(tmp, "pass", login=False, budget=True, trial=trial,
                                            executors=trial["arms"])
            self._log(repo, env, RUN, "size", "M")
            self._log(repo, env, RUN, "plan", f"dispatched {SLICE}")
            runs = repo / ".keryx" / "runs"
            limits = Path(env["KERYX_CONFIG"]).with_name("limits.json")
            limits.write_text(json.dumps({"subagent": LIMITED["cli"]}))
            self.assertIn(f"arm subagent unavailable — {RUN} not in the trial", self._select(repo, env, RUN).stderr)
            path = runs / RUN / "trial.json"
            excluded = path.read_bytes()
            parent_round = self._launch(tmp, repo, env, head, RUN)

            limits.unlink()
            config = Path(env["KERYX_CONFIG"])
            settings = json.loads(config.read_text())
            settings["trial"]["arms"].reverse()
            config.write_text(json.dumps(settings))
            selected = self._select(repo, env, SLICE)
            self._wait(repo, env, parent_round, "--no-check")
            row, = keryx.cost_samples(env)
            self.assertNotIn("trial", row)
            self.assertEqual(path.read_bytes(), excluded)
            arm = keryx.trial_arm(settings["trial"], RUN)
            self.assertEqual(selected.stdout.splitlines()[0], arm)
            self.assertEqual(json.loads((runs / SLICE / "trial.json").read_text())["arm"], arm)

    def test_resized_round_outside_trial_sizes_has_no_trial_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = {**TRIAL, "arms": ["test-provider"]}
            repo, env, head = self._machine(tmp, "pass", login=False, budget=True, trial=trial)
            self._log(repo, env, RUN, "size", "M")
            self._select(repo, env, RUN)
            folder = self._launch(tmp, repo, env, head, RUN)
            self._log(repo, env, RUN, "size", "L")
            result = run_keryx(repo, env, "executors", "--size", "L", "--slug", RUN)
            self.assertEqual(result.returncode, 0, result.stderr)
            self._wait(repo, env, folder, "--no-check")
            row, = keryx.cost_samples(env)
            self.assertEqual(row["size"], "L")
            self.assertNotIn("trial", row)

    def test_previous_trial_record_is_replaced_and_costed_under_active_trial(self):
        cases = (("old", ["test-provider"]), ("new", ["test-provider"]), ("old", ["test-provider", "subagent"]))
        for saved_name, arms in cases:
            with self.subTest(saved_name=saved_name, arms=arms), tempfile.TemporaryDirectory() as tmp:
                trial = {**TRIAL, "name": "new", "arms": arms}
                repo, env, head = self._machine(tmp, "pass", login=False, budget=True, trial=trial,
                                                executors=["subagent", "test-provider"])
                self._log(repo, env, RUN, "size", "M")
                path = repo / ".keryx" / "runs" / RUN / "trial.json"
                path.write_text(json.dumps({"name": saved_name, "arm": "subagent", "run": RUN, "seed": "old-seed",
                                            "assignedAt": "2026-12-16T13:00:00Z"}))

                selected = self._select(repo, env, RUN)
                self.assertEqual(selected.stdout.splitlines()[0], "test-provider")
                self.assertIn(f"trial new: arm test-provider for {RUN}", selected.stderr.splitlines())
                folder = self._launch(tmp, repo, env, head, RUN)
                self._wait(repo, env, folder, "--no-check")
                row, = keryx.cost_samples(env)
                self.assertEqual(row["trial"], {"name": "new", "arm": "test-provider"})
                self.assertEqual(json.loads(path.read_text())["name"], "new")

    def test_existing_slug_record_takes_precedence_over_the_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, _ = _two_commit_repo(tmp)
            env = trial_machine(tmp, trial=TRIAL)
            self._log(repo, env, RUN, "plan", f"dispatched {SLICE}")
            runs = repo / ".keryx" / "runs"
            self.assertEqual(keryx.trial_arm(TRIAL, RUN), "subagent")
            path = runs / SLICE / "trial.json"
            path.parent.mkdir()
            path.write_text(json.dumps({"name": TRIAL["name"], "arm": "cli", "run": RUN, "seed": TRIAL["seed"],
                                        "assignedAt": "2026-12-16T13:00:00Z"}))

            result = self._select(repo, env, SLICE)
            self.assertEqual(result.stdout.splitlines()[0], "cli")
            self.assertIn(f"trial {TRIAL['name']}: arm cli for {RUN}", result.stderr.splitlines())
            self.assertEqual(json.loads((runs / RUN / "trial.json").read_text())["arm"], "cli")

    def test_wait_cost_reads_the_assignment_even_after_the_arms_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = {**TRIAL, "arms": ["subagent", "test-provider"]}
            repo, env, folder = self._create(tmp, "pass", slug=RUN, login=False, budget=True, trial=trial,
                                             executors=["subagent", "test-provider"])
            logged = run_keryx(repo, env, "log", "--slug", RUN, "size", "M", "test", "-", "-")
            self.assertEqual(logged.returncode, 0, logged.stderr)
            assigned = run_keryx(repo, env, "executors", "--size", "M", "--slug", RUN)
            self.assertEqual(assigned.returncode, 0, assigned.stderr)
            self.assertEqual(assigned.stdout.splitlines()[0], "subagent")
            config = Path(env["KERYX_CONFIG"])
            settings = json.loads(config.read_text())
            settings["trial"]["arms"].reverse()
            config.write_text(json.dumps(settings))

            self._wait(repo, env, folder, "--no-check")
            row, = keryx.cost_samples(env)
            self.assertEqual(row["runner"], "test-provider")
            self.assertEqual(row["trial"], {"name": trial["name"], "arm": "subagent"})

    def test_assignment_in_current_state_does_not_hide_a_legacy_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            trial = {**TRIAL, "arms": ["test-provider"]}
            repo, env, folder = self._create(tmp, "pass", slug=RUN, login=False, budget=True, trial=trial)
            self._log(repo, env, RUN, "size", "M")
            exit_file = folder / "exit.code"
            self._wait_for(lambda: exit_file.exists() and exit_file.read_text().endswith("\n"),
                           "the fake did not exit before moving the legacy fixture")
            legacy = repo / ".git" / "cursor-loop" / RUN
            legacy.parent.mkdir()
            modern = folder.parents[1]
            modern.rename(legacy)

            assigned = run_keryx(repo, env, "executors", "--size", "M", "--slug", RUN)
            self.assertEqual(assigned.returncode, 0, assigned.stderr)
            self.assertTrue((modern / "trial.json").is_file())
            self.assertEqual((legacy / "trial.json").read_bytes(), (modern / "trial.json").read_bytes())
            self._wait(repo, env, legacy / "rounds" / "01", "--no-check")
            row, = keryx.cost_samples(env)
            self.assertEqual(row["trial"], {"name": trial["name"], "arm": "test-provider"})

    def test_wait_retries_stderr_only_rate_limit_immediately_after_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "first-attempt"
            trace = _frame("response.created", TERRA, "default", "in_progress", None)
            diagnostic = "exceeded retry limit, last status: 429 Too Many Requests\n"
            behavior = f"""marker = Path({str(marker)!r})
if not marker.exists():
    marker.touch()
    sys.stderr.write({(trace + diagnostic)!r})
    sys.exit(1)"""
            repo, env, folder = self._create(tmp, behavior, login=False)
            out = self._wait(repo, env, folder, "--rate-retries", "1", "--rate-wait", "0", "--no-check")
            self.assertEqual((folder / "stderr.log").read_text(), diagnostic)
            self.assertIn("RATE_LIMIT  rate limit; retrying as run 02 in 0s", out)
            failed = json.loads((folder / "run.json").read_text())
            retried = json.loads((folder.with_name("02") / "run.json").read_text())
            self.assertEqual(failed["usageLimit"]["kind"], "rate")
            self.assertEqual(retried["status"], "FINISHED")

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
                self.assertIn(f"  {'served':<8}  {TERRA} (tier default)", out.splitlines())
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
                label, value = mark.split("  ", 1)
                served, = [line for line in out.splitlines() if line.lstrip().startswith("served  ")]
                worktree, = [line for line in out.splitlines() if line.startswith("  worktree  ")]
                self.assertEqual(served, f"  {label:<{len(worktree.split()[0])}}  {value}")
