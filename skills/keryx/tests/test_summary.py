"""A display can follow a run using only its public summary."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import brief, cli, machine  # noqa: E402
from test_field_finish import CLEAN, state  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402


class Summary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo, self.git, self.base, self.head = _two_commit_repo(tmp.name)
        self.env = machine(tmp.name)
        self.prompt = brief(tmp.name)
        self.d = state(self.repo, "demo").resolve()
        self.path = self.d / "summary.json"
        env = mock.patch.dict(os.environ, self.env, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for key in ("CLAUDE_CODE_SESSION_ID", "TMUX_PANE", "KERYX_EXECUTOR"):
            os.environ.pop(key, None)

    def call(self, cmd, *args, env=None, code=0):
        status, out, err = cli(self.repo, [cmd, "--slug", "demo", *args], env)
        self.assertEqual(status, code, out + err)
        return out

    def summary(self):
        self.assertTrue(self.path.exists(), "missing run summary")
        return json.loads(self.path.read_text())

    def test_format_and_plan(self):
        self.call("steps", "Build", "Test")
        self.assertFalse(self.path.exists())
        self.call("log", "size", "M", "-", "-", "-")
        data = self.summary()
        self.assertEqual(data, dict(v=1, repo=self.repo.name, slug="demo", size="M", lane=None,
                                    updatedAt=data["updatedAt"], checks=[], review=None, qa=False,
                                    report=None, finished=None, title=None, pull=None, waiting=0, steps=[
                                        dict(name="Build", state="todo", note=""),
                                        dict(name="Test", state="todo", note="")]))
        self.assertRegex(data["updatedAt"], r"^\d{4}-.*Z$")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.call("steps", "Build", "Test", "Ship")
        self.assertEqual(len(self.summary()["steps"]), 3)
        for status in ("running", "failed", "done"):
            self.call("step", "1", status, "--note", "first\npart")
            self.assertEqual(self.summary()["steps"][0], dict(name="Build", state=status, note="first part"))

    def assert_pull(self, number, url, *, row):
        at = keryx.read_log_rows(self.d)[row][1][0]
        self.assertEqual(self.summary()["pull"], dict(number=number, url=url, at=at))

    def test_pull_time_includes_replaced_rows_in_any_phase(self):
        self.git("remote", "add", "origin", "git@github.com:cloudlet/pebble.git")
        url = "https://github.com/cloudlet/pebble/pull/42"
        stamps = [f"2031-02-03T04:05:{n:02d}Z" for n in range(6)]
        with mock.patch.object(keryx, "now", side_effect=stamps):
            keryx.append_log_rows(self.d, [
                ("intake", "issue #42", "-", "-", "-"),
                ("review", "https://github.com/cloudlet/stone/pull/42", "-", "-", "-"),
                ("ship", "PR 24", "-", "-", "-"),
                ("review", "compared", "-", url, "-"),
                ("ruling", "replaces row 4", "-", "-", "-"),
                ("merge", "PR 42", "-", "-", "ok")])
        keryx._write_summary(self.d)
        self.assertEqual(self.summary()["pull"], dict(number=42, url=url, at=stamps[3]))

    def test_pull_time_follows_the_selected_number_without_origin(self):
        with mock.patch.object(keryx, "now", side_effect=[
                "2031-02-03T04:05:01Z", "2031-02-03T04:05:02Z", "2031-02-03T04:05:03Z"]):
            keryx.append_log_rows(self.d, [
                ("ship", "PR 14", "-", "-", "-"),
                ("plan", "watch", "-", "-", "#25"),
                ("ci", "PR 25", "-", "-", "ok")])
        keryx._write_summary(self.d)
        self.assert_pull(25, None, row=1)

    def test_title_uses_first_active_intake_decision(self):
        keryx.append_log_rows(self.d, [
            ("intake", "Old scope", "-", "-", "-"),
            ("ruling", "replaces row 1", "-", "-", "-"),
            ("intake", "  Sort\n  pebbles  ", "why", "evidence", "ok"),
            ("intake", "Later scope", "-", "-", "-")])
        keryx._write_summary(self.d)
        self.assertEqual(self.summary()["title"], "Sort pebbles")

    def test_title_redacts_secret_names(self):
        self.call("log", "intake", "Check API_KEY: x", "-", "-", "-")
        self.assertEqual(self.summary()["title"], "[redacted]")

    def test_pull_phases_and_columns(self):
        for phase, column, ref, number in [
                ("merge", 0, "PR 7", 7), ("ship", 1, "PR #23", 23),
                ("deploy", 2, "pull request 456", 456), ("release", 3, "(#5678)", 5678),
                ("ci", 0, "PR 67890", 67890), ("finish", 1, "#789012", 789012)]:
            with self.subTest(phase=phase):
                cells = ["-", "-", "-", "-"]
                cells[column] = ref
                keryx.append_log_rows(self.d, [(phase, *cells)])
                keryx._write_summary(self.d)
                self.assert_pull(number, None, row=-1)

    def test_pull_uses_only_this_runs_latest_active_shipping_row(self):
        keryx.append_log_rows(state(self.repo, "other"), [("merge", "#55", "-", "-", "-")])
        keryx.append_log_rows(self.d, [
            ("ship", "#21", "-", "-", "-"), ("merge", "PR 32", "-", "-", "#32"),
            ("ci", "PR 43", "-", "-", "-"), ("ruling", "replaces row 3", "-", "-", "-"),
            ("review", "#54", "-", "-", "-"), ("finish", "row 65", "-", "-", "-")])
        keryx._write_summary(self.d)
        self.assert_pull(32, None, row=1)

    def test_pull_ignores_non_references(self):
        for text in ("row 12", "issue #12", "step #12", "word#12", "xPR 12", "#12px",
                     "out/#12/file", "bin/PR 12", "#1234567", "#123abc", "v2.3#12",
                     "#12.3", "PR 12.4", "https://example.org/a/b/pull/12"):
            with self.subTest(text=text):
                keryx.append_log_rows(self.d, [("ship", text, "-", "-", "-")])
                keryx._write_summary(self.d)
                self.assertIsNone(self.summary()["pull"])

    def test_pull_skips_labelled_lists_before_a_real_reference(self):
        labels = ("closes issues #4", "steps #3 and #4", "rows #7",
                  "issues #4, #5 and #6", "Steps: #3, #4, and #5")
        for number, label in enumerate(labels, 12):
            with self.subTest(label=label):
                keryx.append_log_rows(self.d, [("ship", f"{label}. Merged as #{number}", "-", "-", "-")])
                keryx._write_summary(self.d)
                self.assert_pull(number, None, row=-1)

    def test_joined_pair_blocks_fallback_but_a_path_does_not(self):
        for pair in ("PR #12/#13", "#12/#13", "PR #12-#13", "#12-#13"):
            with self.subTest(pair=pair):
                self.call("log", "ship", "#21", "-", "-", "-")
                self.assertEqual(self.summary()["pull"]["number"], 21)
                self.call("log", "merge", pair, "-", "-", "-")
                self.assertIsNone(self.summary()["pull"])
        self.call("log", "ship", "a/#12", "-", "-", "-")
        self.assertIsNone(self.summary()["pull"])

    def test_style_declaration_ends_before_next_sentence(self):
        for text, number in (("Outline: three parts. Merged as #12", 12),
                             ("Border: solid #123. PR landed as #13", 13),
                             ("background: #123456. Merged as #14", 14),
                             ("box-shadow: 0 0 2px #123. See #15", 15)):
            with self.subTest(text=text):
                keryx.append_log_rows(self.d, [("merge", text, "-", "-", "-")])
                keryx._write_summary(self.d)
                self.assert_pull(number, None, row=-1)

    def test_pull_conflict_stops_at_deciding_row(self):
        self.call("log", "ship", "#41", "-", "-", "-")
        self.call("log", "merge", "PR 52", "-", "-", "pull request 63")
        self.assertIsNone(self.summary()["pull"])

    def test_pull_address_must_match_origin(self):
        self.git("remote", "add", "origin", "git@github.com:cloudlet/pebble.git")
        url = "https://github.com/cloudlet/pebble/pull/47"
        self.call("log", "merge", "PR #47", "-", url, "-")
        self.assert_pull(47, url, row=0)
        for foreign in ("cloudlet/stone", "rainbow/pebble"):
            with self.subTest(foreign=foreign):
                self.call("log", "ship", f"https://github.com/{foreign}/pull/98", "-", "-", "-")
                self.assertIsNone(self.summary()["pull"])

    def test_pull_link_from_origin(self):
        for remote in ("git@github.com:cloudlet/pebble", "ssh://git@github.com/cloudlet/pebble.git",
                       "https://github.com/cloudlet/pebble", "https://sample:dummy@github.com/cloudlet/pebble.git",
                       "https://elsewhere.example/cloudlet/pebble.git", "invalid"):
            with self.subTest(remote=remote):
                self.git("config", "remote.origin.url", remote)
                self.call("log", "ci", "passed (#81)", "-", "-", "-")
                url = "https://github.com/cloudlet/pebble/pull/81" if "github.com" in remote else None
                self.assertNotIn("dummy", self.path.read_text())
                self.assert_pull(81, url, row=0)

    def test_pull_origin_failure_is_local_and_best_effort(self):
        keryx.append_log_rows(self.d, [("merge", "PR 76", "-", "-", "-")] * 10)
        with mock.patch("subprocess.run", side_effect=OSError) as run:
            keryx._write_summary(self.d)
        self.assertLessEqual(run.call_count, 1)
        self.assert_pull(76, None, row=0)

    def test_pull_survives_reopen(self):
        self.call("log", "size", "S", "-", "-", "-")
        self.call("steps", "Build", "Test")
        self.call("log", "finish", "merged PR 82", "-", "-", "ok")
        self.call("finish", "--head", self.head)
        self.call("step", "1", "running")
        self.assertIsNone(self.summary()["finished"])
        at = next(c[0] for _, c in keryx.read_log_rows(self.d) if c[1] == "finish")
        self.assertEqual(self.summary()["pull"], dict(number=82, url=None, at=at))

    def test_lane_last_writer_and_bad_cache(self):
        self.call("ask", "Ready?", env={"CLAUDE_CODE_SESSION_ID": "a" * 81, "TMUX_PANE": "%１"})
        self.assertIsNone(self.summary()["lane"])
        self.assertEqual(self.summary()["waiting"], 1)
        self.path.write_text("{")
        self.call("ask", "Ship?", env={"CLAUDE_CODE_SESSION_ID": "a-1_b", "TMUX_PANE": "%12"})
        self.assertEqual(self.summary()["lane"], {"sessionId": "a-1_b", "pane": "%12"})
        self.call("log", "note", "started", "-", "-", "-", env={"CLAUDE_CODE_SESSION_ID": "b", "TMUX_PANE": "1"})
        self.call("log", "note", "x", "-", "-", "-", env={"CLAUDE_CODE_SESSION_ID": "x/y"})
        self.assertEqual(self.summary()["lane"], {"sessionId": "b", "pane": None})
        self.call("answer", "1", "yes")
        self.assertEqual(self.summary()["waiting"], 1)
        self.call("answer", "2", "yes")
        self.assertEqual(self.summary()["waiting"], 0)
        self.assertEqual(self.summary()["lane"], {"sessionId": "b", "pane": None})

    def test_answer_preserves_both_runs_lanes(self):
        owner = {"CLAUDE_CODE_SESSION_ID": "a", "TMUX_PANE": "%1"}
        helper = {"CLAUDE_CODE_SESSION_ID": "b", "TMUX_PANE": "%2"}
        self.call("ask", "Ready?", env=owner)
        code, out, err = cli(self.repo, ["ask", "--slug", "other", "Ship?"], helper)
        self.assertEqual(code, 0, out + err)
        self.call("answer", "1", "yes", env=helper)
        self.assertEqual(self.summary()["waiting"], 0)
        self.assertEqual(self.summary()["lane"], {"sessionId": "a", "pane": "%1"})
        other = json.loads((state(self.repo, "other") / "summary.json").read_text())
        self.assertEqual(other["lane"], {"sessionId": "b", "pane": "%2"})

    def test_finish_closes_a_followup_without_claiming_its_source(self):
        def run(slug, session, cmd, *args):
            env = {"CLAUDE_CODE_SESSION_ID": session}
            code, out, err = cli(self.repo, [cmd, "--slug", slug, *args], env)
            self.assertEqual(code, 0, out + err)
            return out

        run("parent", "a", "log", "next", "Ship it", "-", "-", "safe")
        run("child", "b", "log", "intake", "Ships parent#1", "-", "-", "ok")
        run("child", "b", "log", "size", "S", "-", "-", "ok")
        run("child", "b", "log", "finish", "shipped", "-", "-", "ok")
        out = run("child", "b", "finish", "--head", self.head)
        self.assertIn("closed    parent row 1", out)
        for slug, session in (("parent", "a"), ("child", "b")):
            data = json.loads((state(self.repo, slug) / "summary.json").read_text())
            self.assertEqual(data["lane"], {"sessionId": session, "pane": None})

    def test_first_summary_on_a_followup_source_has_no_lane(self):
        self.call("log", "next", "Ship it", "-", "-", "safe")
        self.path.unlink()
        code, out, err = cli(self.repo, ["log", "--slug", "child", "intake", "Ship it", "-", "-", "ok",
                                         "--from", "demo:1"], {"TMUX_PANE": "%7"})
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(self.summary()["lane"])

    def test_first_summary_on_answer_has_no_lane(self):
        self.call("ask", "Ready?")
        self.path.unlink()
        self.call("answer", "1", "yes", env={"TMUX_PANE": "%2"})
        self.assertIsNone(self.summary()["lane"])

    def test_waiting_counts_only_this_log(self):
        self.call("ask", "Ready?")
        (self.d / "PLAN.md").write_text("## Slices\n- demo-api: owns the API\n")
        code, out, err = cli(self.repo, ["ask", "--slug", "demo-api", "Ship?"])
        self.assertEqual(code, 0, out + err)
        self.call("log", "note", "reviewed", "-", "-", "-")
        self.assertEqual(self.summary()["waiting"], 1)
        self.call("answer", "1", "yes")
        self.assertEqual(self.summary()["waiting"], 0)

    def test_full_commit_ids_in_checks(self):
        self.call("log", "check", f"tested {self.head}", "-", "-", f"base {self.base}")
        check = self.summary()["checks"][-1]
        self.assertEqual(check["text"], f"tested {self.head[:12]}")
        self.assertEqual(check["result"], f"base {self.base[:12]}")

    def test_commit_ids_in_steps_and_finish(self):
        head = "Ab12" * 16
        self.call("log", "size", "S", "-", "-", "-")
        self.call("steps", f"Build ({head})", "Test")
        self.call("step", "1", "done", "--note", f"{self.head} checked")
        self.call("log", "finish", f"shipped {head}", "-", "-", "ok")
        self.call("finish", "--head", self.head)
        data = self.summary()
        self.assertEqual(data["steps"][0]["name"], f"Build ({head[:12]})")
        self.assertEqual(data["steps"][0]["note"], f"{self.head[:12]} checked")
        self.assertEqual(data["finished"]["text"], f"shipped {head[:12]}")

    def test_folder_names_in_the_summary(self):
        for repo, slug, expected in (("Repo_1." + "a" * 36, "b" * 61, True),
                                     ("task-summary-for-the-display", "fix-disk-usage-report-on-node", True),
                                     ("a" * 36 + "!", "b" * 62, False)):
            with self.subTest(repo=repo, slug=slug):
                folder = state(self.repo.parent / repo, slug)
                folder.mkdir(parents=True)
                keryx.append_log_rows(folder, [("size", "S", "-", "-", "ok")])
                keryx._write_summary(folder)
                data = json.loads((folder / "summary.json").read_text())
                self.assertEqual((data["repo"], data["slug"]),
                                 (repo, slug) if expected else ("[redacted]", "[redacted]"))

    def test_summary_token_prefix_boundaries(self):
        token = "sk" + "-" + "x" * 21
        for line in ("task-summary-for-the-display", "fix-disk-usage-report-on-node", "1" + token):
            with self.subTest(line=line):
                self.assertEqual(keryx._summary_line(line), line)
        for before in ("", " ", "=", "'", "(", "_"):
            with self.subTest(before=before):
                self.assertEqual(keryx._summary_line(before + token), "[redacted]")

    def test_summary_keeps_ordinary_words_and_hides_secret_names(self):
        for name in ("monkey", "keyboard", "tokenizer", "tokenizerConfig", "secretary", "keyboards", "Turkey", "keynote"):
            for sep in (": ", "="):
                with self.subTest(name=name, sep=sep):
                    line = name + sep + "fixed"
                    self.assertEqual(keryx._summary_line(line), line)
        for name in ("API_KEY", "apiKey", "DB_PASSWORD", "client-secret", "accessToken", "key",
                     "keys", "apikeys", "accessTokens", "db.secrets", "passwords", "passwds",
                     "passphrase", "passphrases", "userCredential", "client_credentials",
                     "PGPASSWORD", "NPM_AUTHTOKEN", "DJANGO_SECRETKEY", "privatekey", "API_KEY2", "sshkey",
                     "KEYFILE", "mypasswd", "tokenValue", "keyId"):
            for sep in (": ", "="):
                with self.subTest(name=name, sep=sep):
                    self.assertEqual(keryx._summary_line(name + sep + "x"), "[redacted]")

    def test_only_standalone_commit_ids_are_shortened(self):
        token = "gh" + "p_" + "z" * 24
        self.call("log", "check", f"{self.head} and {token}", "-", "-", "ok")
        self.call("log", "check", "prefix" + self.head, "-", "-", "ok")
        self.call("log", "check", "sk" + "-" + self.head, "-", "-", "ok")
        self.call("log", "check", self.base, "-", "-", "ok")
        self.assertEqual([row["text"] for row in self.summary()["checks"]],
                         ["[redacted]", "[redacted]", "[redacted]", self.base[:12]])

    def test_older_log_findings_and_report(self):
        self.d.mkdir(parents=True)
        keryx.append_log_rows(self.d, [(kind, str(i), "-", "-", "pass")
                                       for i, kind in enumerate(["qa", "check", "probe"] * 4)])
        self.path.unlink(missing_ok=True)
        self.call("review-brief", "--base", self.base, "--head", self.head)
        self.assertEqual(len(self.summary()["checks"]), 8)
        review = self.d / "review"
        (review / "a.findings.md").write_text(CLEAN.format(head=self.base))
        (review / "b.findings.md").write_text(CLEAN.format(head=self.head).replace(
            "none", "\n- first — P1 — 0.9\n- second - P2 - .7"))
        (review / "c.findings.md").write_text("bad")
        qa = self.d / "qa" / "QA.md"
        qa.parent.mkdir()
        qa.write_text("checked")
        self.call("report")
        data = self.summary()
        self.assertTrue(data["qa"])
        self.assertRegex(data["review"]["at"], r"^\d{4}-.*Z$")
        self.assertEqual(data["report"], str(next((self.repo / "docs/keryx").glob("*-demo.md")).relative_to(self.repo)))
        self.assertEqual(data["review"], dict(head=self.head, at=data["review"]["at"],
                                              p0=0, p1=1, p2=1, p3=0, rounds=2))
        self.assertEqual(data["checks"][0]["text"], "4")
        self.assertEqual(data["checks"][-1], dict(kind="probe", text="11", at=data["checks"][-1]["at"],
                                                  result="pass"))

    def test_only_finish_closes_and_new_work_reopens(self):
        self.call("log", "size", "S", "-", "-", "-")
        self.call("finish", "--head", self.head, code=1)
        self.call("log", "finish", "shipped", "-", "-", "ok")
        self.assertIsNone(self.summary()["finished"])
        self.call("steps", "Build", "Test")
        self.assertIn("FINISHED  demo", self.call("finish", "--head", self.head))
        finished = self.summary()["finished"]
        self.assertEqual(finished, dict(head=self.head, at=finished["at"], text="shipped"))
        self.path.unlink()
        self.call("log", "cleanup", "removed", "-", "-", "-")
        self.assertEqual(self.summary()["finished"], finished)
        self.call("step", "1", "running")
        self.assertIsNone(self.summary()["finished"])
        self.call("step", "1", "done")
        self.assertIsNone(self.summary()["finished"])
        self.call("finish", "--head", self.head)
        self.assertTrue(self.summary()["finished"])
        self.call("create", "--runner", "subagent", "--prompt-file", self.prompt)
        self.assertIsNone(self.summary()["finished"])
        self.call("mark", "--status", "FINISHED", "--no-check", env={"TMUX_PANE": "%3"})
        self.assertEqual(self.summary()["lane"]["pane"], "%3")
        with mock.patch("os.replace", wraps=os.replace) as replace:
            self.call("status")
            self.assertFalse(any(Path(c.args[1]) == self.path for c in replace.call_args_list))
        self.call("fetch", env={"TMUX_PANE": "%4"})
        self.assertEqual(self.summary()["lane"]["pane"], "%4")
        self.assertFalse((self.d / "rounds/01/summary.json").exists())

    def test_readers_and_failed_publication(self):
        self.call("log", "size", "L", "-", "-", "-")
        self.summary()
        old = self.path.read_bytes()
        for argv in (["progress", "--slug", "demo"], ["inbox"], ["grants"], ["executors"]):
            with mock.patch("os.replace", wraps=os.replace) as replace:
                cli(self.repo, argv, {"TMUX_PANE": "%9"})
                self.assertFalse(any(Path(c.args[1]) == self.path for c in replace.call_args_list))
        with mock.patch("os.replace", side_effect=PermissionError) as replace:
            status, out, err = cli(self.repo, ["log", "--slug", "demo", "size", "S", "-", "-", "-"])
        self.assertEqual((status, out, err), (0, f"{self.d / 'decisions.tsv'}  row 2\n", ""))
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(Path(replace.call_args.args[0]).parent, self.d)
        self.assertEqual(self.path.read_bytes(), old)
        self.assertFalse(list(self.d.glob("*.tmp")))
        with mock.patch("tempfile.mkstemp", side_effect=PermissionError("unwritable folder")):
            self.call("log", "size", "M", "-", "-", "-")
        self.assertEqual(self.path.read_bytes(), old)

    def test_text_and_byte_limits(self):
        value = "gh" + "p_" + "z" * 24
        self.call("log", "check", "test " + value, "-", "-", "a" * 10 + " " + "界 " * 120)
        self.call("steps", *(str(i) + " 🍂" * 150 for i in range(60)))
        self.call("step", "1", "running", "--note=--token=" + value)
        data = self.summary()
        self.assertLessEqual(self.path.stat().st_size, 32768)
        self.assertNotIn(value, self.path.read_text())
        self.assertTrue(0 < len(data["steps"]) <= 40)
        self.assertTrue(data["checks"][0]["result"].endswith("…"))
        for item in data["steps"] + data["checks"]:
            for text in item.values():
                self.assertLessEqual(len(text), 200)
                self.assertEqual(text.splitlines(), [text] if text else [])

    def test_large_run_without_extra_git(self):
        self.d.mkdir(parents=True)
        keryx.append_log_rows(self.d, [("check", str(i), "-", "-", "pass") for i in range(2000)])
        self.path.unlink(missing_ok=True)
        review = self.d / "review"
        review.mkdir()
        for n in range(40):
            (review / f"{n:02d}.findings.md").write_text(CLEAN.format(head=self.head))
        with mock.patch.object(keryx, "git", side_effect=AssertionError), mock.patch.object(
                keryx, "slug_dir", return_value=self.d):
            start = time.monotonic()
            self.call("steps", "One", "Two")
            elapsed = time.monotonic() - start
        self.assertEqual(self.summary()["review"]["rounds"], 40)
        self.assertEqual(self.summary()["checks"][-1]["text"], "1999")
        self.assertLess(elapsed, 0.7)

    def test_documented_format(self):
        skill = Path(__file__).resolve().parents[1]
        self.assertIn("summary.json", (skill / "references/finish.md").read_text())
        changes = (skill.parents[1] / "CHANGELOG.md").read_text()
        self.assertIn("summary.json", changes.partition("## Unreleased")[2].split("\n## ")[0])
