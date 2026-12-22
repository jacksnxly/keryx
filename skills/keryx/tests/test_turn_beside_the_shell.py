"""Where the command has to behave like the shell helper that shares its locks: whose window it names, a hang-up its
caller chose to ignore, a folder somebody else set up, and the names of kinds."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "scripts" / "keryx.py"


class BesideTheShell(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.dir = self.tmp / "places"
        self.dir.mkdir()
        (self.tmp / "config.json").write_text(json.dumps({"turns": {"dir": str(self.dir), "kinds": {"prod-*": {}}}}))
        self.env = {**os.environ, "KERYX_CONFIG": str(self.tmp / "config.json")}
        self.env.pop("TMUX", None)

    def argv(self, *args):
        return [sys.executable, str(TOOL), "turn", *args]

    def test_the_label_is_this_pane_s_window_not_the_one_in_view(self):
        fake = self.tmp / "bin"
        fake.mkdir()
        (fake / "tmux").write_text('#!/bin/sh\ncase "$*" in *"-t %7"*) echo my-lane;; *) echo in-view;; esac\n')
        (fake / "tmux").chmod(0o755)
        env = {**self.env, "TMUX": "/x,1,0", "TMUX_PANE": "%7", "PATH": f"{fake}:{self.env['PATH']}"}
        info = self.dir / "prod-a.1.info"
        run = subprocess.run(self.argv("prod-a", "--", "cat", str(info)), env=env, capture_output=True, text=True,
                             timeout=20)
        self.assertRegex(run.stdout, r"^my-lane since ", run.stderr)

    def test_a_hang_up_the_caller_ignores_does_not_stop_the_command(self):
        done = self.tmp / "done"
        started = self.tmp / "started"
        run = subprocess.Popen(self.argv("prod-a", "--", "sh", "-c", f"touch {started}; sleep 1; touch {done}"),
                               env=self.env, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        end = time.monotonic() + 15
        while not started.exists() and time.monotonic() < end:
            time.sleep(0.05)
        run.send_signal(signal.SIGHUP)
        self.assertEqual(run.wait(timeout=20), 0)
        self.assertTrue(done.exists())

    def test_an_existing_folder_keeps_its_permissions(self):
        self.dir.chmod(0o775)
        self.assertEqual(subprocess.run(self.argv("prod-a", "--", "true"), env=self.env, timeout=20).returncode, 0)
        self.assertEqual(self.dir.stat().st_mode & 0o777, 0o775)

    def test_a_kind_may_hold_a_dot_and_shows_in_the_status(self):
        run = subprocess.run(self.argv("prod-a.b", "--", *self.argv("status")), env=self.env, capture_output=True,
                             text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"(?m)^prod-a\.b\.1: ")


if __name__ == "__main__":
    unittest.main()
