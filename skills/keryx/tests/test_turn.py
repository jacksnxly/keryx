"""`keryx.py turn KIND -- COMMAND`: sessions on one machine take turns for builds, database reads and releases.
A place is a file lock, so it is free again when the command ends, also after a crash."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

KERYX = Path(__file__).resolve().parents[1] / "scripts" / "keryx.py"
KINDS = {"heavy": {"places": 2, "nice": 5}, "dbread": {}, "prod-*": {}}


class Turn(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.config({"dir": str(self.tmp / "turns"), "kinds": KINDS})

    def config(self, turns):
        path = self.tmp / "config.json"
        path.write_text(json.dumps({"executors": ["subagent"], **({"turns": turns} if turns else {})}))
        self.env = {**os.environ, "KERYX_CONFIG": str(path), "XDG_RUNTIME_DIR": str(self.tmp)}

    def start(self, *argv, **kw):
        return subprocess.Popen([sys.executable, str(KERYX), "turn", *argv], env=self.env, text=True, cwd=self.tmp,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)

    def turn(self, *argv, given=None):
        p = self.start(*argv, stdin=subprocess.PIPE)
        out, err = p.communicate(given, timeout=30)
        return p.returncode, out, err

    def hold(self, kind, label="holder"):
        """A command that holds a place until its file is removed; returns (process, that file)."""
        ready = self.tmp / f"ready-{label}"
        p = self.start(kind, "--as", label, "--", "sh", "-c", f"touch {ready}; while [ -e {ready} ]; do sleep 0.05; done")
        self.addCleanup(lambda: (ready.unlink(missing_ok=True), p.communicate(timeout=20)))
        end = time.monotonic() + 15
        while not ready.exists():
            self.assertIsNone(p.poll(), "the holder ended before it ran")
            self.assertLess(time.monotonic(), end, "the holder never started")
            time.sleep(0.02)
        return p, ready

    def test_the_commands_exit_code_and_input_and_output_pass_through(self):
        self.assertEqual(self.turn("dbread", "--", "sh", "-c", "exit 7")[0], 7)
        code, out, _ = self.turn("dbread", "--as", "x", "--", "cat", given="in")
        self.assertEqual((code, out), (0, "in"))
        self.assertEqual(self.turn("dbread", "--", "sh", "-c", "kill -9 $$")[0], 137)

    def test_the_commands_own_options_are_not_read(self):
        code, out, _ = self.turn("dbread", "--", "echo", "--wait", "--as", "--", "x")
        self.assertEqual((code, out.strip()), (0, "--wait --as -- x"))

    def test_no_more_commands_than_places_run_at_once(self):
        self.hold("heavy", "one")
        self.hold("heavy", "two")
        ran = self.tmp / "ran"
        code, _, err = self.turn("heavy", "--wait", "1", "--", "touch", str(ran))
        self.assertEqual(code, 75)
        self.assertIn("nothing ran", err)
        self.assertFalse(ran.exists())

    def test_a_waiting_command_runs_when_a_place_is_freed(self):
        _, ready = self.hold("dbread")
        waiter = self.start("dbread", "--wait", "20", "--", "echo", "mine")
        time.sleep(0.5)
        self.assertIsNone(waiter.poll())
        ready.unlink()
        out, err = waiter.communicate(timeout=20)
        self.assertEqual((waiter.returncode, out.strip()), (0, "mine"))
        self.assertIn("waiting", err)

    def test_kinds_do_not_block_each_other(self):
        self.hold("prod-api")
        self.assertEqual(self.turn("prod-www", "--wait", "1", "--", "true")[0], 0)

    def test_status_names_the_holders(self):
        self.assertEqual(self.turn("status"), (0, "all free\n", ""))
        self.hold("dbread", "lane-a")
        code, out, _ = self.turn("status")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^dbread\.1: lane-a since \S+Z pid \d+ \(sh\)\n$")

    def test_a_terminated_wrapper_stops_its_command_and_frees_the_place(self):
        late = self.tmp / "late"
        p = self.start("dbread", "--", "sh", "-c", f"touch {self.tmp}/up; sleep 3; touch {late}")
        end = time.monotonic() + 15
        while not (self.tmp / "up").exists():
            self.assertIsNone(p.poll(), "the command ended before it ran")
            self.assertLess(time.monotonic(), end, "the command never started")
            time.sleep(0.02)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=10)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.turn("dbread", "--wait", "2", "--", "true")[0], 0)
        time.sleep(3)
        self.assertFalse(late.exists())

    def test_a_shell_script_with_flock_shares_the_same_places(self):
        self.hold("dbread")
        lock = self.tmp / "turns" / "dbread.1.lock"
        self.assertNotEqual(subprocess.run(["flock", "-n", str(lock), "true"]).returncode, 0)

    def test_wrong_use_is_refused_before_anything_runs(self):
        for argv in (["nonsense", "--", "true"], ["heavy"], ["heavy", "--"], ["../x", "--", "true"],
                     ["heavy", "--nope", "--", "true"], ["heavy", "--wait", "soon", "--", "true"], []):
            with self.subTest(argv=argv):
                self.assertEqual(self.turn(*argv)[0], 64)
        self.assertEqual(self.turn("dbread", "--", "/no/such/command")[0], 127)

    def test_too_little_free_memory_waits(self):
        self.config({"dir": str(self.tmp / "turns"), "kinds": {"heavy": {"minFreeMb": 10 ** 9}}})
        code, _, err = self.turn("heavy", "--wait", "0", "--", "true")
        if sys.platform.startswith("linux"):
            self.assertEqual(code, 75)
            self.assertIn("memory", err)
        else:  # no reading, no limit
            self.assertEqual(code, 0)

    def test_without_settings_every_kind_has_one_place(self):
        self.config(None)
        self.hold("build")
        self.assertEqual(self.turn("build", "--wait", "0", "--", "true")[0], 75)
        self.assertEqual(self.turn("other", "--wait", "0", "--", "true")[0], 0)

    def test_bad_settings_are_named(self):
        for turns in ({"kinds": {"heavy": {"places": 0}}}, {"kinds": []}, {"dir": 5}, {"kinds": {"a b": {}}}):
            with self.subTest(turns=turns):
                self.config(turns)
                code, _, err = self.turn("heavy", "--", "true")
                self.assertEqual(code, 1)
                self.assertIn("turns", err)


if __name__ == "__main__":
    unittest.main()
