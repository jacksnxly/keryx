"""`maxMemMb`: a kind's command gets its own memory box, so a runaway build dies alone. Linux with systemd only."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import turn  # noqa: E402
from test_field_adapter import machine  # noqa: E402

TOOL = Path(__file__).resolve().parents[1] / "scripts" / "keryx.py"
HOG = "x = bytearray(400 * 1024 * 1024); print('survived')"


class Memory(unittest.TestCase):
    def hold(self, limit, *command, path=None):
        with tempfile.TemporaryDirectory() as tmp:
            kinds = {"heavy": {"maxMemMb": limit} if limit is not None else {}}
            env = {**dict(turn.os.environ), **machine(tmp, turns={"dir": tmp + "/places", "kinds": kinds})}
            if path is not None:
                env["PATH"] = path
            Path(tmp, "places").mkdir()
            return subprocess.run([sys.executable, str(TOOL), "turn", "heavy", "--", *command], env=env,
                                  capture_output=True, text=True, timeout=60)

    @unittest.skipUnless(turn.memory_box(64), "no systemd user manager here")
    def test_a_command_over_its_limit_is_killed(self):
        self.assertEqual(self.hold(None, sys.executable, "-c", HOG).stdout, "survived\n")
        run = self.hold(96, sys.executable, "-c", HOG)
        self.assertEqual((run.returncode, run.stdout), (137, ""))

    @unittest.skipUnless(turn.memory_box(64), "no systemd user manager here")
    def test_the_command_keeps_its_exit_code_and_a_missing_one_says_so(self):
        self.assertEqual(self.hold(256, "sh", "-c", "exit 7").returncode, 7)
        run = self.hold(256, "no-such-command-keryx")
        self.assertEqual(run.returncode, 127)
        self.assertIn("command not found", run.stderr)

    def test_without_systemd_it_runs_and_says_there_is_no_limit(self):
        with tempfile.TemporaryDirectory() as empty:
            run = self.hold(96, sys.executable, "-c", "print('ran')", path=empty)
        self.assertEqual((run.returncode, run.stdout), (0, "ran\n"), run.stderr)
        self.assertIn("no memory limit", run.stderr)

    def test_the_setting_is_a_whole_number(self):
        for bad in (0, "12", 1.5, True):
            with self.subTest(bad=bad):
                run = self.hold(bad, "true")
                self.assertNotEqual(run.returncode, 0)
                self.assertIn("maxMemMb", run.stderr)

    def test_the_box_holds_the_limit(self):
        with mock.patch.object(turn.subprocess, "run", return_value=mock.Mock(returncode=0)):
            box = turn.memory_box(12288)
        self.assertEqual(box[0], "systemd-run")
        self.assertIn("MemoryMax=12288M", box)
        self.assertIn("MemorySwapMax=0", box)
        self.assertNotIn("MemoryHigh", " ".join(box))  # it makes a runaway crawl instead of ending it


if __name__ == "__main__":
    unittest.main()
