"""Edge cases around `keryx.py turn` that the locked file does not cover."""

import json
import os
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

KERYX = Path(__file__).resolve().parents[1] / "scripts" / "keryx.py"
KINDS = {"heavy": {"places": 2, "nice": 5}, "dbread": {}, "prod-*": {}}


def default_signals():
    """A suite started in the background of a shell script ignores SIGINT, and `turn` keeps what is ignored."""
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)


class TurnExtra(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.config({"dir": str(self.tmp / "turns"), "kinds": KINDS})

    def config(self, turns):
        self.write_config({"executors": ["subagent"], "turns": turns} if turns is not None else {"executors": ["subagent"]})

    def write_config(self, data):
        path = self.tmp / "config.json"
        path.write_text(json.dumps(data))
        env = {key: value for key, value in os.environ.items() if key not in {"TMUX", "TMUX_PANE"}}
        self.env = {**env, "KERYX_CONFIG": str(path), "XDG_RUNTIME_DIR": str(self.tmp)}

    def start(self, *argv, stdin=None):
        proc = subprocess.Popen(
            [sys.executable, str(KERYX), "turn", *argv], env=self.env, text=True, cwd=self.tmp,
            stdin=subprocess.DEVNULL if stdin is None else stdin,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=default_signals,
        )
        self.addCleanup(lambda: self.stop(proc))
        return proc

    def stop(self, proc):
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream is not None and not stream.closed:
                stream.close()

    def turn(self, *argv, given=None):
        proc = self.start(*argv, stdin=subprocess.PIPE)
        out, err = proc.communicate(given, timeout=30)
        return proc.returncode, out, err

    def hold(self, kind, label="holder"):
        ready = self.tmp / f"ready-{label}"
        quoted = shlex.quote(str(ready))
        proc = self.start(kind, "--as", label, "--", "sh", "-c",
                          f"touch {quoted}; while [ -e {quoted} ]; do sleep 0.05; done")
        self.addCleanup(lambda: ready.unlink(missing_ok=True))
        end = time.monotonic() + 15
        while not ready.exists():
            self.assertIsNone(proc.poll(), "the holder ended before it ran")
            self.assertLess(time.monotonic(), end, "the holder never started")
            time.sleep(0.02)
        return proc, ready

    def test_fast_poll_starts_within_a_second_of_a_free_place(self):
        _, ready = self.hold("dbread")
        waiter = self.start("dbread", "--wait", "20", "--", "echo", "go")
        time.sleep(0.4)
        self.assertIsNone(waiter.poll(), "gave up while the place was still taken")
        ready.unlink()
        out, err = waiter.communicate(timeout=1.8)
        self.assertEqual((waiter.returncode, out.strip()), (0, "go"), err)

    def test_a_place_freed_after_five_seconds_still_runs(self):
        _, ready = self.hold("dbread")
        waiter = self.start("dbread", "--wait", "30", "--", "echo", "later")
        time.sleep(5.3)
        self.assertIsNone(waiter.poll(), "gave up during the slow poll")
        ready.unlink()
        out, err = waiter.communicate(timeout=8)
        self.assertEqual((waiter.returncode, out.strip()), (0, "later"), err)
        self.assertIn("waiting", err)

    def test_signals_stop_the_command_and_become_its_exit_code(self):
        for sig, code in ((signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)):
            with self.subTest(sig=sig):
                late = self.tmp / f"late-{sig}"
                proc = self.start("dbread", "--", "sh", "-c",
                                  f"echo $$ > {shlex.quote(str(self.tmp / f'pid-{sig}'))}; "
                                  f"touch {shlex.quote(str(self.tmp / f'up-{sig}'))}; "
                                  f"sleep 30; touch {shlex.quote(str(late))}")
                end = time.monotonic() + 15
                while not (self.tmp / f"up-{sig}").exists():
                    self.assertIsNone(proc.poll(), "the command ended before it ran")
                    self.assertLess(time.monotonic(), end, "the command never started")
                    time.sleep(0.02)
                proc.send_signal(sig)
                proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, code)
                pid = int((self.tmp / f"pid-{sig}").read_text())
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
                time.sleep(0.3)
                self.assertFalse(late.exists())

    def test_a_signal_while_waiting_does_not_run_the_command(self):
        self.hold("dbread")
        ran = self.tmp / "ran"
        proc = self.start("dbread", "--wait", "30", "--", "touch", str(ran))
        self.assertIn("waiting", proc.stderr.readline())  # from here on it handles signals itself
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 143)
        self.assertFalse(ran.exists())

    def test_default_wait_does_not_give_up_immediately(self):
        self.hold("dbread")
        proc = self.start("dbread", "--", "true")
        time.sleep(2)
        self.assertIsNone(proc.poll(), "the default wait gave up inside 2 seconds")

    def test_the_last_wait_wins_and_options_can_swap_order(self):
        self.hold("dbread", "busy")
        started = time.monotonic()
        code, _, err = self.turn("dbread", "--wait", "30", "--wait", "0", "--", "true")
        self.assertEqual(code, 75, err)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn("nothing ran", err)
        # Kind, --wait and --as may sit in any order before `--`. The place is still taken.
        code, out, err = self.turn("--as", "swapped", "--wait", "0", "dbread", "--", "echo", "ok")
        self.assertEqual(code, 75, err)
        self.assertEqual(out, "")

    def test_label_is_the_tmux_window_only_inside_tmux(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        tmux = bindir / "tmux"
        tmux.write_text("#!/bin/sh\nprintf '%s\\n' 'from-tmux'\n")
        tmux.chmod(0o755)
        self.env = {**self.env, "PATH": f"{bindir}{os.pathsep}{self.env.get('PATH', '')}"}
        proc, ready = self._hold_default_label()
        code, out, err = self.turn("status")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"^dbread\.1: unknown since \d\d:\d\d:\d\dZ pid \d+ \(sh\)\n$")
        self.assertNotIn("from-tmux", out)
        ready.unlink()
        proc.communicate(timeout=10)
        self.env["TMUX"] = "/tmp/tmux-0"
        proc, ready = self._hold_default_label()
        code, out, err = self.turn("status")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"^dbread\.1: from-tmux since \d\d:\d\d:\d\dZ pid \d+ \(sh\)\n$")
        ready.unlink()
        proc.communicate(timeout=10)
        _, ready = self.hold("dbread", "explicit")
        code, out, err = self.turn("status")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"^dbread\.1: explicit since \d\d:\d\d:\d\dZ pid \d+ \(sh\)\n$")

    def _hold_default_label(self):
        ready = self.tmp / "ready-default"
        quoted = shlex.quote(str(ready))
        proc = self.start("dbread", "--", "sh", "-c", f"touch {quoted}; while [ -e {quoted} ]; do sleep 0.05; done")
        end = time.monotonic() + 15
        while not ready.exists():
            self.assertIsNone(proc.poll(), "the holder ended before it ran")
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)
        return proc, ready

    def test_tmux_does_not_read_the_commands_input(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        tmux = bindir / "tmux"
        tmux.write_text("#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' 'from-tmux'\n")
        tmux.chmod(0o755)
        self.env = {**self.env, "TMUX": "/tmp/tmux-0", "PATH": f"{bindir}{os.pathsep}{self.env.get('PATH', '')}"}
        code, out, err = self.turn("dbread", "--", "cat", given="in")
        self.assertEqual((code, out), (0, "in"), err)

    def test_longer_prefix_and_exact_name_have_their_own_places(self):
        self.config({"dir": str(self.tmp / "turns"), "kinds": {
            "p-*": {"places": 1}, "prod-*": {"places": 2}, "prod-api": {"places": 1},
        }})
        self.assertEqual(self.turn("prod", "--wait", "0", "--", "true")[0], 64)
        self.assertEqual(self.turn("xprod-api", "--wait", "0", "--", "true")[0], 64)
        self.hold("prod-www", "web-a")
        self.assertEqual(self.turn("prod-www", "--wait", "0", "--", "true")[0], 0)
        self.hold("prod-www", "web-b")
        self.assertEqual(self.turn("prod-www", "--wait", "0", "--", "true")[0], 75)
        self.assertEqual(self.turn("p-job", "--wait", "0", "--", "true")[0], 0)
        self.hold("prod-api", "api")
        self.assertEqual(self.turn("prod-api", "--wait", "0", "--", "true")[0], 75)

    def test_two_holders_are_place_one_and_two(self):
        self.hold("heavy", "one")
        self.hold("heavy", "two")
        code, out, err = self.turn("status")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"^heavy\.1: one since \d\d:\d\d:\d\dZ pid \d+ \(sh\)\n"
                              r"heavy\.2: two since \d\d:\d\d:\d\dZ pid \d+ \(sh\)\n$")
        self.assertNotEqual(subprocess.run(["flock", "-n", str(self.tmp / "turns" / "heavy.2.lock"), "true"]).returncode, 0)

    def test_the_command_does_not_inherit_the_lock_and_the_place_frees_after(self):
        if not Path("/proc/self/fd").is_dir():
            self.skipTest("needs /proc")
        gate = self.tmp / "gate"
        gate.write_text("hold")
        report = self.tmp / "fds"
        lock = self.tmp / "turns" / "dbread.1.lock"
        script = (
            "import os, pathlib, sys, time\n"
            "lines=[]\n"
            "for entry in pathlib.Path('/proc/self/fd').iterdir():\n"
            "    try:\n"
            "        lines.append(os.readlink(entry))\n"
            "    except OSError:\n"
            "        lines.append('')\n"
            "pathlib.Path(sys.argv[1]).write_text('\\n'.join(lines))\n"
            "while pathlib.Path(sys.argv[2]).exists():\n"
            "    time.sleep(0.05)\n"
        )
        proc = self.start("dbread", "--as", "scan", "--", sys.executable, "-c", script, str(report), str(gate))
        end = time.monotonic() + 15
        while not report.exists():
            self.assertIsNone(proc.poll(), "the command ended before it listed its fds")
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)
        self.assertNotIn(str(lock), report.read_text().splitlines())
        self.assertTrue(any("pipe:" in line for line in report.read_text().splitlines()))
        self.assertNotEqual(subprocess.run(["flock", "-n", str(lock), "true"]).returncode, 0)
        gate.unlink()
        proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(subprocess.run(["flock", "-n", str(lock), "true"]).returncode, 0)
        code, out, _ = self.turn("status")
        self.assertEqual((code, out), (0, "all free\n"))
        self.assertFalse((self.tmp / "turns" / "dbread.1.info").exists())

    def test_nice_is_applied_when_the_process_may_lower_itself(self):
        parent = os.getpriority(os.PRIO_PROCESS, 0)
        code, out, err = self.turn("heavy", "--wait", "0", "--", sys.executable, "-c",
                                   "import os; print(os.getpriority(os.PRIO_PROCESS, 0))")
        self.assertEqual(code, 0, err)
        expect = 5 if parent <= 5 or os.geteuid() == 0 else parent
        self.assertEqual(int(out.strip()), expect)

    def test_command_stderr_passes_through(self):
        code, out, err = self.turn("dbread", "--", "sh", "-c", "echo out; echo err >&2; exit 3")
        self.assertEqual((code, out.strip(), err.strip()), (3, "out", "err"))

    def test_directory_mode_and_temp_fallback(self):
        self.config({"dir": str(self.tmp / "turns"), "kinds": {"build": {}}})
        self.assertEqual(self.turn("build", "--wait", "0", "--", "true")[0], 0)
        self.assertEqual(stat.S_IMODE((self.tmp / "turns").stat().st_mode), 0o700)
        fallback = self.tmp / "fallback"
        fallback.mkdir()
        self.write_config({"executors": ["subagent"]})
        self.env.pop("XDG_RUNTIME_DIR", None)
        self.env["TMPDIR"] = str(fallback)
        self.env["TEMP"] = str(fallback)
        self.env["TMP"] = str(fallback)
        self.assertEqual(self.turn("other", "--wait", "0", "--", "true")[0], 0)
        place = fallback / f"keryx-turns-{os.getuid()}"
        self.assertEqual(stat.S_IMODE(place.stat().st_mode), 0o700)
        self.assertTrue((place / "other.1.lock").is_file())

    def test_a_small_memory_floor_still_runs(self):
        self.config({"dir": str(self.tmp / "turns"), "kinds": {"heavy": {"minFreeMb": 1}}})
        code, _, err = self.turn("heavy", "--wait", "0", "--", "true")
        self.assertEqual(code, 0, err)

    def test_bad_shapes_name_turns_and_do_not_run(self):
        ran = self.tmp / "ran"
        cases = (
            {"turns": []},
            {"turns": {"kinds": {"*": {}}}},
            {"turns": {"kinds": {"heavy": {"places": True}}}},
            {"turns": {"kinds": {"heavy": {"minFreeMb": -1}}}},
            {"turns": {"kinds": {"heavy": {"nice": "5"}}}},
            {"turns": {"dir": str(self.tmp / "turns"), "extra": 1}},
        )
        for data in cases:
            with self.subTest(data=data):
                self.write_config({"executors": ["subagent"], **data})
                code, _, err = self.turn("heavy", "--", "touch", str(ran))
                self.assertEqual(code, 1, err)
                self.assertIn("turns", err)
                self.assertFalse(ran.exists())
