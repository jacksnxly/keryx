"""Who gets the next place: first come, first served per kind; `--first` goes before everything that waits; `turn status`
lists who waits, since when and why; a kind with a memory setting takes one waiting command per label."""

import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import turn  # noqa: E402

KERYX = Path(__file__).resolve().parents[1] / "scripts" / "keryx.py"
KINDS = {"one": {}, "heavy": {"places": 2, "minFreeMb": 1}, "full": {"places": 2, "minFreeMb": 10 ** 9}}
LINUX = sys.platform.startswith("linux")


class Queue(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.places = self.tmp / "turns"
        config = self.tmp / "config.json"
        config.write_text(json.dumps({"executors": ["subagent"], "turns": {"dir": str(self.places), "kinds": KINDS}}))
        env = {k: v for k, v in os.environ.items() if k not in {"TMUX", "TMUX_PANE"}}
        self.env = {**env, "KERYX_CONFIG": str(config)}
        self.log = self.tmp / "log"

    def start(self, *argv):
        p = subprocess.Popen([sys.executable, str(KERYX), "turn", *argv], env=self.env, text=True, cwd=self.tmp,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, p)
        return p

    def stop(self, p):
        if p.poll() is None:
            p.kill()
        p.communicate(timeout=20)

    def turn(self, *argv):
        p = self.start(*argv)
        out, err = p.communicate(timeout=30)
        return p.returncode, out, err

    def until(self, what, message):
        end = time.monotonic() + 20
        while not what():
            self.assertLess(time.monotonic(), end, message)
            time.sleep(0.02)

    def hold(self, kind, label):
        """A command that keeps its place until its file is removed."""
        up = self.tmp / f"up-{label}"
        p = self.start(kind, "--as", label, "--", "sh", "-c", f"touch {up}; while [ -e {up} ]; do sleep 0.05; done")
        self.addCleanup(up.unlink, missing_ok=True)
        self.until(up.exists, "the holder never started")
        return p, up

    def wait(self, kind, label, *options):
        """A command that waits: returns once it has said so."""
        p = self.start(kind, *options, "--as", label, "--", "sh", "-c", f"echo {label} >> {self.log}")
        line = p.stderr.readline()
        self.assertIn("waiting", line)
        return p

    def ran(self, *waiters):
        for p in waiters:
            self.assertEqual(p.wait(timeout=30), 0)
        return self.log.read_text().split()

    def tickets(self):
        return sorted(p.name for p in self.places.glob("*.wait"))

    def test_first_come_first_served(self):
        _, up = self.hold("one", "holder")
        waiters = [self.wait("one", name) for name in "abcdef"]
        up.unlink()
        self.assertEqual(self.ran(*waiters), list("abcdef"))
        self.assertEqual(self.tickets(), [])

    def test_first_goes_before_everything_that_waits_and_stops_nothing(self):
        holder, up = self.hold("one", "holder")
        waiters = [self.wait("one", "a"), self.wait("one", "b"), self.wait("one", "fix1", "--first"),
                   self.wait("one", "fix2", "--first")]
        time.sleep(1)
        self.assertIsNone(holder.poll())
        self.assertFalse(self.log.exists())
        up.unlink()
        self.assertEqual(self.ran(*waiters), ["fix1", "fix2", "a", "b"])
        self.assertEqual(holder.wait(timeout=10), 0)

    def test_a_caller_that_does_not_read_its_output_holds_nobody_up(self):
        self.hold("one", "holder")
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        os.set_blocking(write, False)
        try:
            while True:
                os.write(write, b"x" * 4096)
        except BlockingIOError:
            pass
        os.set_blocking(write, True)
        stuck = subprocess.Popen([sys.executable, str(KERYX), "turn", "one", "--", "true"], env=self.env, cwd=self.tmp,
                                 stdin=subprocess.DEVNULL, stderr=write)
        os.close(write)
        self.addCleanup(lambda: (stuck.kill(), stuck.wait()))
        self.until(self.tickets, "it never waited")
        self.assertIn("nothing ran", self.turn("one", "--wait", "0", "--", "true")[2])
        self.wait("one", "next")
        self.assertIn("next", self.turn("status")[1])

    def test_the_queue_is_per_kind(self):
        self.hold("one", "holder")
        self.wait("one", "a")
        self.assertEqual(self.turn("heavy", "--wait", "0", "--", "true")[0], 0)

    def ticket(self, kind, number, age=0.0, held=True, **data):
        """A place in the queue as another process leaves it."""
        self.places.mkdir(exist_ok=True)
        path = self.places / f"{kind}.{number}.wait"
        path.write_text(json.dumps({"label": "other", "since": "01:02:03Z", "pid": 1, "program": "x", "first": False,
                                    "reason": "place", "beat": time.monotonic() - age, **data}))
        if held:
            fd = os.open(path, os.O_RDWR)
            self.addCleanup(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        return path

    def test_a_newcomer_does_not_overtake_even_when_a_place_is_free(self):
        self.ticket("one", 1)
        code, _, err = self.turn("one", "--wait", "0", "--", "touch", str(self.log))
        self.assertEqual(code, 75, err)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.turn("one", "--first", "--wait", "0", "--", "true")[0], 0)

    def test_a_waiter_that_died_or_stopped_answering_blocks_nobody(self):
        dead = self.ticket("one", 1, held=False)
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 0)
        self.assertFalse(dead.exists())
        frozen = self.ticket("one", 2, age=600)
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 0)
        self.assertTrue(frozen.exists())  # it keeps its turn for when it goes on
        self.ticket("one", 3, beat="soon")
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 0)

    def lock(self, name):
        """A lock another process holds; returns what lets go of it."""
        self.places.mkdir(exist_ok=True)
        fd = os.open(self.places / name, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return lambda: os.close(fd)

    def test_a_wait_that_ended_behind_the_queue_lock_runs_nothing(self):
        for wait in ("0", "1"):
            with self.subTest(wait=wait):
                let_go = self.lock("one.queue")
                late = self.start("one", "--wait", wait, "--", "touch", str(self.tmp / "ran"))
                time.sleep(3.5)
                let_go()
                self.assertEqual(late.wait(timeout=10), 75)
                self.assertFalse((self.tmp / "ran").exists())

    def test_a_process_frozen_while_it_looks_blocks_nobody_for_long(self):
        self.addCleanup(self.lock("one.queue"))
        began = time.monotonic()
        both = [self.start("one", "--wait", "40", "--", "true") for _ in range(2)]
        self.assertEqual([p.wait(timeout=30) for p in both], [0, 0])
        self.assertLess(time.monotonic() - began, 20)
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 0)

    def test_a_queue_lock_replaced_while_it_was_taken_is_taken_again(self):
        self.places.mkdir()
        path, real, taken = self.places / "one.queue", turn.try_lock, []
        def replaced_once(name):
            fd = real(name)
            if not taken:
                path.unlink()
            taken.append(fd)
            return fd
        with mock.patch.object(turn, "try_lock", replaced_once), turn.queue_lock(self.places, "one", time.monotonic() + 5):
            self.assertIsNone(real(path), "somebody else can take the lock we hold")
        self.assertEqual(len(taken), 2)

    def test_a_ticket_taken_away_before_it_was_locked_is_drawn_again(self):
        self.places.mkdir()
        real, done = fcntl.flock, []
        def swept(fd, how):  # frozen here, somebody else took the queue over and the number too
            if not done:
                done.append(fd)
                (self.places / "one.1.wait").unlink()
                self.ticket("one", 1)
            return real(fd, how)
        with mock.patch.object(turn.fcntl, "flock", swept):
            mine = turn.Ticket(self.places, "one", {})
        self.assertEqual(self.tickets(), ["one.1.wait", "one.2.wait"])
        mine.drop()
        self.assertEqual(self.tickets(), ["one.1.wait"])

    def test_a_ticket_drops_only_its_own_file(self):
        self.places.mkdir()
        mine = turn.Ticket(self.places, "one", {})
        mine.path.unlink()
        self.ticket("one", mine.number)
        mine.drop()
        self.assertEqual(self.tickets(), ["one.1.wait"])

    def test_who_lost_the_queue_lock_looks_again_before_it_waits(self):
        for name in ("heavy.1.lock", "heavy.2.lock"):
            self.addCleanup(self.lock(name))
        real, done = turn.Ticket, []
        def late(*args):  # frozen between looking for its label and drawing a ticket
            if not done:
                done.append((self.places / "heavy.queue").unlink())
                self.ticket("heavy", 1, label="lane")
            return real(*args)
        req = turn.Request(False, "heavy", 3, "lane", ("true",))
        with mock.patch.object(turn, "Ticket", late), self.assertRaises(turn.AlreadyWaiting):
            turn.wait_place(self.places, "heavy", turn.Kind(2, 1), req, "lane")
        self.assertEqual(self.tickets(), ["heavy.1.wait"])

    def test_a_free_queue_lock_is_taken_without_reading_the_file(self):
        self.places.mkdir()
        with mock.patch.object(Path, "read_bytes", side_effect=OSError(24, "Too many open files")), \
                turn.queue_lock(self.places, "one", time.monotonic()):
            pass

    def test_status_reads_what_it_may_not_write(self):
        self.addCleanup(self.lock("one.1.lock"))
        self.ticket("one", 1)
        (self.places / "one.queue").touch(0o444)
        self.assertEqual(self.turn("status")[:2], (0, "one.1: unknown\nwaiting one 1: other since 01:02:03Z pid 1 (x): no place\n"))

    def test_status_does_not_read_the_folder_again_for_every_idle_kind(self):
        self.places.mkdir()
        for n in range(200):
            (self.places / f"prod-{n}.1.lock").touch()
            (self.places / f"prod-{n}.queue").touch()
        with mock.patch.object(turn.os, "listdir", side_effect=os.listdir) as listed:
            self.assertEqual(turn.status_report(self.places), "all free\n")
        self.assertLessEqual(listed.call_count, 2)

    def look(self, kind="one", spec=None, first=False, label=None):
        """One look at the queue in this process, as `--wait 0` takes it."""
        return turn.wait_place(self.places, kind, spec or turn.Kind(), turn.Request(False, kind, 0, label, ("true",), first), label)

    def test_who_is_not_next_leaves_the_places_alone(self):
        self.ticket("one", 1, reason="memory")
        with mock.patch.object(turn, "take_place", side_effect=AssertionError("it locked a place")), \
                self.assertRaises(turn.PlaceDenied) as denied:
            self.look()
        self.assertTrue(denied.exception.memory)  # it waits for what the one before it waits for

    def test_a_look_that_took_too_long_runs_nothing(self):
        self.places.mkdir()
        slow = lambda *a, **kw: time.sleep(1.2) or []
        with mock.patch.object(turn, "read_queue", slow), self.assertRaises(turn.PlaceDenied):
            self.look()
        self.assertFalse(turn.lock_is_held(self.places / "one.1.lock"))

    def test_a_dead_ticket_is_not_locked_while_it_is_removed(self):
        dead = self.ticket("one", 1, held=False)
        real = Path.unlink
        def unlink(path, **kw):
            if path == dead:
                self.assertFalse(turn.lock_is_held(path), "frozen here it would pass for a live one")
            return real(path, **kw)
        with mock.patch.object(Path, "unlink", unlink):
            self.assertEqual(turn.read_queue(self.places, "one", sweep=True), [])
        self.assertFalse(dead.exists())

    def test_a_number_that_is_taken_but_not_listed_is_passed_over(self):
        self.ticket("one", 1)  # as Build.1.wait is for build where names ignore case
        with mock.patch.object(turn, "ticket_numbers", return_value=[]):
            mine = turn.Ticket(self.places, "one", {})
        self.assertEqual(mine.number, 2)
        mine.drop()

    @unittest.skipIf(os.geteuid() == 0, "root may list every folder")
    def test_a_folder_that_cannot_be_listed_has_places_but_no_queue(self):
        self.places.mkdir()
        self.places.chmod(0o300)
        self.addCleanup(self.places.chmod, 0o700)
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 0)

    def test_a_short_wait_takes_over_a_lock_that_was_stuck_before_it_came(self):
        self.addCleanup(self.lock("one.queue"))
        path = self.places / "one.queue"
        path.write_text(f"{4242:>10} {time.monotonic() - 2:>20.6f}\n")
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 75)
        path.write_text(f"{4242:>10} {time.monotonic() - 30:>20.6f}\n")
        self.assertEqual(self.turn("one", "--wait", "0", "--", "true")[0], 0)
        self.assertEqual(path.read_text(), "")  # let go: nobody's time is left to be taken for the next one's

    def test_a_label_in_another_encoding_breaks_neither_status_nor_the_command(self):
        _, up = self.hold("one", "holder")
        waiter = self.start("one", "--as", b"caf\xe9", "--", "true")
        self.assertIn("waiting", waiter.stderr.readline())
        code, out, err = self.turn("status")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("waiting one 1: caf? since", out)
        up.unlink()
        self.assertEqual(waiter.wait(timeout=20), 0)

    def test_a_waiter_whose_ticket_was_removed_draws_a_new_one(self):
        _, up = self.hold("one", "holder")
        waiter = self.wait("one", "a")
        (self.places / "one.1.wait").unlink()
        self.ticket("one", 1, label="b")  # somebody else has the number by now
        self.until(lambda: self.tickets() == ["one.1.wait", "one.2.wait"], "it waits unseen")
        self.assertIn("waiting one 2: a since", self.turn("status")[1])
        (self.places / "one.1.wait").unlink()
        up.unlink()
        self.assertEqual(self.ran(waiter), ["a"])
        self.assertEqual(self.tickets(), [])

    def test_no_place_is_held_while_memory_is_checked(self):
        self.places.mkdir()
        def free(_):
            self.assertFalse(turn.lock_is_held(self.places / "one.1.lock"), "frozen here it would keep the place")
            return True
        with mock.patch.object(turn, "memory_ok", free):
            fd, _ = self.look()
        turn.release(fd)

    def test_a_frozen_waiter_still_counts_for_its_label(self):
        for label in ("lane", "lane-b"):
            self.hold("heavy", label)
        self.ticket("heavy", 1, age=600, label="lane", pid=4242)
        code, _, err = self.turn("heavy", "--as", "lane", "--", "true")
        self.assertEqual(code, 75)
        self.assertIn("(pid 4242, not answering)", err)

    def test_a_lane_may_be_called_unknown(self):
        for label in ("lane", "lane-b"):
            self.hold("heavy", label)
        self.start("heavy", "--", "true").stderr.readline()  # nameless, shown as unknown
        self.wait("heavy", "unknown")
        self.assertEqual(self.turn("heavy", "--as", "unknown", "--", "true")[0], 75)

    def test_status_sees_a_command_that_stops_waiting_and_starts(self):
        ticket = self.ticket("one", 1)
        let_go = self.lock("one.queue")
        status = self.start("status")
        time.sleep(1)
        self.addCleanup(self.lock("one.1.lock"))
        ticket.unlink()
        let_go()
        self.assertEqual(status.communicate(timeout=10)[0], "one.1: unknown\n")

    def test_a_ticket_that_cannot_be_written_is_an_error_not_a_lost_turn(self):
        self.hold("one", "holder")
        script = ("import os, resource, sys; resource.setrlimit(resource.RLIMIT_FSIZE, (100, 100)); "
                  "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])")
        run = subprocess.run([sys.executable, "-c", script, str(KERYX), "turn", "one", "--wait", "3", "--", "true"],
                             env=self.env, cwd=self.tmp, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("cannot write", run.stderr)
        self.assertEqual(self.tickets(), [])

    def test_a_waiter_keeps_showing_that_it_is_alive(self):
        self.hold("one", "holder")
        self.wait("one", "a")
        def beat():
            with contextlib.suppress(ValueError):  # read in the middle of a write
                return json.loads((self.places / "one.1.wait").read_text())["beat"]
        first = beat()
        self.until(lambda: (beat() or 0) >= (first or 0) + 1, "it stopped telling")

    def test_a_waiter_that_leaves_gives_up_its_turn(self):
        _, up = self.hold("one", "holder")
        killed, ended = self.wait("one", "killed"), self.wait("one", "ended")
        last = self.wait("one", "last")
        killed.kill()
        ended.send_signal(signal.SIGTERM)
        self.assertEqual(ended.wait(timeout=10), 143)
        self.assertEqual(self.turn("one", "--wait", "1", "--", "true")[0], 75)
        self.assertEqual(self.tickets(), ["one.3.wait"])
        up.unlink()
        self.assertEqual(self.ran(last), ["last"])

    def test_status_lists_who_waits_since_when_and_why(self):
        self.hold("one", "holder")
        self.wait("one", "a")
        self.wait("one", "fix", "--first")
        code, out, err = self.turn("status")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), 3, out)
        self.assertRegex(lines[0], r"^one\.1: holder since \d\d:\d\d:\d\dZ pid \d+ \(sh\)$")
        self.assertRegex(lines[1], r"^waiting one 1: fix since \d\d:\d\d:\d\dZ pid \d+ \(sh\), --first: no place$")
        self.assertRegex(lines[2], r"^waiting one 2: a since \d\d:\d\d:\d\dZ pid \d+ \(sh\): no place$")

    @unittest.skipUnless(LINUX, "no reading of free memory here")
    def test_status_says_when_memory_is_the_reason(self):
        self.wait("full", "a")
        out = self.turn("status")[1]
        self.assertRegex(out, r"^waiting full 1: a since \S+ pid \d+ \(sh\): too little free memory\n$")

    def test_status_marks_a_waiter_that_does_not_answer_and_leaves_out_a_dead_one(self):
        self.ticket("one", 1, age=600, label="frozen")
        self.ticket("one", 2, held=False)
        self.assertEqual(self.turn("status")[1], "waiting one 1: frozen since 01:02:03Z pid 1 (x): not answering, skipped\n")

    def test_one_waiting_command_per_label_where_memory_counts(self):
        ups = [self.hold("heavy", "lane")[1], self.hold("heavy", "lane-b")[1]]  # what runs does not count
        first = self.wait("heavy", "lane")
        for extra in ([], ["--first"], ["--wait", "0"]):
            with self.subTest(extra=extra):
                began = time.monotonic()
                code, _, err = self.turn("heavy", *extra, "--as", "lane", "--", "touch", str(self.tmp / "ran"))
                self.assertEqual(code, 75)
                self.assertLess(time.monotonic() - began, 10)
                self.assertRegex(err, rf"^keryx: lane already waits for heavy since \d\d:\d\d:\d\dZ \(pid {first.pid}\)")
                self.assertIn("nothing ran", err)
        other = self.wait("heavy", "lane-c")
        nameless = [self.start("heavy", "--", "true") for _ in range(2)]
        for p in nameless:
            self.assertIn("waiting", p.stderr.readline())
        for up in ups:
            up.unlink()
        self.assertEqual(sorted(self.ran(first, other)), ["lane", "lane-c"])
        self.assertEqual([p.wait(timeout=30) for p in nameless], [0, 0])
        self.assertFalse((self.tmp / "ran").exists())

    def test_other_kinds_take_several_waiting_commands_of_one_label(self):
        _, up = self.hold("one", "holder")
        waiters = [self.wait("one", "lane"), self.wait("one", "lane")]
        up.unlink()
        self.assertEqual(self.ran(*waiters), ["lane", "lane"])

    def test_two_commands_of_one_label_run_side_by_side_when_places_are_free(self):
        for _ in range(3):
            pair = [self.start("heavy", "--as", "lane", "--", "sleep", "0.5") for _ in range(2)]
            self.assertEqual([p.wait(timeout=30) for p in pair], [0, 0])

    def test_many_at_once_keep_to_the_places_and_leave_nothing_behind(self):
        script = f"echo + >> {self.log}; sleep 0.2; echo - >> {self.log}"
        crowd = [self.start("heavy", "--as", f"l{n}", *(["--first"] if n % 4 == 0 else []), "--", "sh", "-c", script)
                 for n in range(12)]
        self.assertEqual([p.wait(timeout=60) for p in crowd], [0] * 12)
        running = most = 0
        for mark in self.log.read_text().split():
            running += 1 if mark == "+" else -1
            most = max(most, running)
        self.assertEqual((running, most), (0, 2))
        self.assertEqual(self.tickets(), [])
        self.assertEqual(self.turn("status")[1], "all free\n")


if __name__ == "__main__":
    unittest.main()
