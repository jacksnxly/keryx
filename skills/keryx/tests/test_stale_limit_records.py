"""A usage-limit record can lift early: the owner resets a Codex login by hand (or spends a reset credit) and the
login's meter shows room before the recorded time. create, followup and the plain executors listing then read that
login's meter afresh, drop the record the meter disproves and use the runner, as the chooser already does. Seen in the
field on 2026-12-04: after the owner reset both logins by hand at about 13:15Z, create and followup refused them, and
named the subagent as the next rung, until `executors --mode` happened to read the meters."""

import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_executor_choice import LOGIN, meter  # noqa: E402


def _stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class _Machine(unittest.TestCase):
    """A config folder of the test's own with two Codex logins and the subagent; codex-a has a 5-hour limit on record
    that resets four hours from now. keryx must never read or clear the real ~/.config/keryx."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        cfg = root / "cfg" / "config.json"
        cfg.parent.mkdir(parents=True)
        providers = {name: {**LOGIN, "codexHome": str(root / "codex" / name)} for name in ("codex-a", "codex-b")}
        cfg.write_text(json.dumps({"executors": ["codex-a", "codex-b", "subagent"], "providers": providers}))
        self.env = {"KERYX_CONFIG": str(cfg), "HOME": str(root)}
        self.config = keryx.load_config(self.env)
        self.now = dt.datetime.now(dt.timezone.utc)
        self.until = _stamp(self.now + dt.timedelta(hours=4))
        keryx.record_limit(self.env, "codex-a", {"kind": "5 hour", "resetsAt": self.until}, self.now)

    def tearDown(self):
        self._tmp.cleanup()

    def limited(self):
        return keryx.limited_runners(self.env, dt.datetime.now(dt.timezone.utc))

    def refuse(self, runner, reading):
        with mock.patch.object(keryx, "read_codex_meter", return_value=reading) as read:
            keryx._refuse_limited_runner(self.config, runner, self.env)
        return read

    def executors(self, reading, after=None):
        args = SimpleNamespace(mode=None, size="M", after=after)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(keryx, "read_codex_meter", return_value=reading) as read, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = keryx.cmd_executors(args)
        self.assertEqual(code, 0)
        return out.getvalue().split(), err.getvalue(), read


class CreateAndFollowup(_Machine):
    def test_a_login_whose_meter_shows_room_is_used_and_its_record_dropped(self):
        read = self.refuse("codex-a", meter(12, 15))
        read.assert_called_once()
        self.assertNotIn("codex-a", self.limited())

    def test_a_used_up_window_keeps_the_refusal(self):
        with self.assertRaisesRegex(keryx.LoopError, r"codex-a is at its usage limit until " + self.until):
            self.refuse("codex-a", meter(100, 15))
        self.assertEqual(self.limited().get("codex-a"), self.until)

    def test_a_reached_limit_keeps_the_refusal_even_with_room_in_every_window(self):
        reached = {**meter(12, 15), "reached": "workspace_member_credits_depleted"}
        with self.assertRaises(keryx.LoopError):
            self.refuse("codex-a", reached)
        self.assertIn("codex-a", self.limited())

    def test_a_failed_read_keeps_the_refusal(self):
        with self.assertRaises(keryx.LoopError):
            self.refuse("codex-a", None)
        self.assertIn("codex-a", self.limited())

    def test_a_reading_without_a_readable_window_keeps_the_refusal(self):
        """Such a reading says nothing about the room: the record stays until a reading disproves it."""
        blank = {"minutes": 300, "usedPercent": None, "resetsAt": None}
        week = {"minutes": 10080, "usedPercent": 15, "resetsAt": None}
        for name, windows in {"no window": [], "no percentage": [blank], "one of two": [blank, week]}.items():
            with self.subTest(name):
                with self.assertRaisesRegex(keryx.LoopError, r"codex-a is at its usage limit until " + self.until):
                    self.refuse("codex-a", {**meter(12, 15), "windows": windows})
                self.assertIn("codex-a", self.limited())

    def test_a_runner_that_is_not_a_login_is_refused_without_a_read(self):
        keryx.record_limit(self.env, "subagent", {"kind": "5 hour", "resetsAt": self.until}, self.now)
        with mock.patch.object(keryx, "read_codex_meter", return_value=meter(0, 0)) as read:
            with self.assertRaises(keryx.LoopError):
                keryx._refuse_limited_runner(self.config, "subagent", self.env)
        read.assert_not_called()
        self.assertIn("subagent", self.limited())

    def test_a_runner_without_a_record_is_never_read(self):
        read = self.refuse("codex-b", meter(100, 100))
        read.assert_not_called()

    def test_a_fresh_cached_reading_from_before_the_reset_does_not_decide(self):
        # The cache keeps a reading for ten minutes; the one taken when the limit hit says 100 %.
        cache = Path(self.env["KERYX_CONFIG"]).parent / "meters.json"
        home = keryx.codex_login_home(self.config["providers"]["codex-a"], self.env)
        cache.write_text(json.dumps({"codex-a": {"read": _stamp(self.now), "home": str(home),
                                                 "meter": meter(100, 15)}}))
        self.refuse("codex-a", meter(3, 15))
        self.assertNotIn("codex-a", self.limited())


class ExecutorsListing(_Machine):
    def test_the_plain_listing_puts_a_login_back_once_its_meter_shows_room(self):
        names, err, read = self.executors(meter(12, 15))
        self.assertEqual(names, ["codex-a", "codex-b", "subagent"])
        self.assertNotIn("codex-a: usage limit", err)
        self.assertNotIn("codex-a", self.limited())

    def test_the_plain_listing_leaves_out_a_login_still_at_its_limit(self):
        names, err, read = self.executors(meter(100, 15))
        self.assertEqual(names, ["codex-b", "subagent"])
        self.assertIn(f"codex-a: usage limit until {self.until}", err)

    def test_the_plain_listing_leaves_out_a_login_whose_reading_has_no_window(self):
        names, err, read = self.executors({**meter(12, 15), "windows": []})
        self.assertEqual(names, ["codex-b", "subagent"])
        self.assertIn(f"codex-a: usage limit until {self.until}", err)

    def test_the_next_rung_after_a_limit_skips_no_login_whose_record_lifted(self):
        keryx.clear_limit(self.env, "codex-a")
        keryx.record_limit(self.env, "codex-b", {"kind": "5 hour", "resetsAt": self.until}, self.now)
        names, err, read = self.executors(meter(12, 15), after="codex-a")
        self.assertEqual(names, ["codex-b"])
        self.assertNotIn("codex-b", self.limited())


if __name__ == "__main__":
    unittest.main()
