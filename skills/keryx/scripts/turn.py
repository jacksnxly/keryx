#!/usr/bin/env python3
"""Hold one shared place, then run a command.

Sessions on one machine take turns for builds, database reads and releases.
The place is a file lock on this process, so it is free again when this process
ends, also after a crash. The command does not hold that lock.

Who waits has a ticket, KIND.N.wait, locked by the waiting process as long as it lives and rewritten at every look, so
a waiter that died holds nobody up, and one that was stopped only for SILENT seconds. The lowest number goes first, `--first` before all others. Looking,
taking a place and taking a ticket happen under KIND.queue, one process at a time.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable, Iterator
import warnings


USAGE = "keryx: usage: keryx.py turn KIND [--first] [--wait SECONDS] [--as LABEL] -- COMMAND"
_KIND = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\*")
_LOCK_NAME = re.compile(r"(?P<kind>[A-Za-z0-9][A-Za-z0-9._-]*)\.(?P<n>[1-9][0-9]*)\.lock")
_TICKET = re.compile(r"(?P<kind>[A-Za-z0-9][A-Za-z0-9._-]*)\.(?P<n>[1-9][0-9]*)\.wait")
SILENT = 60  # seconds without a look after which a waiter no longer holds up the ones behind it
STUCK = 5  # seconds one process may keep a queue's own lock before another takes over
NO_LABEL = "unknown"  # shown for a command without --as outside tmux
WHY = {"place": "no place", "memory": "too little free memory"}
_BUSY = {errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES}
_OPEN_FLAGS = os.O_CLOEXEC if hasattr(os, "O_CLOEXEC") else 0
_OPEN_FLAGS |= os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0
_FORWARDED = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class UseError(Exception):
    """The invocation is wrong; nothing should run."""


class SettingsError(Exception):
    """config.json "turns" cannot be used."""


class PlaceDenied(Exception):
    def __init__(self, memory: bool):
        self.memory = memory


class QueueBusy(Exception):
    """Somebody kept the queue's own lock for too long."""


class AlreadyWaiting(Exception):
    def __init__(self, waiter: Waiter):
        self.waiter = waiter


class CommandFailed(Exception):
    def __init__(self, code: int):
        self.code = code


class Kind:
    def __init__(self, places: int = 1, min_free_mb: int | None = None, nice: int | None = None,
                 max_mem_mb: int | None = None):
        self.places = places
        self.max_mem_mb = max_mem_mb
        self.min_free_mb = min_free_mb
        self.nice = nice


class Turns:
    def __init__(self, directory: str | None, exact: dict[str, Kind] | None, patterns: tuple[tuple[str, Kind], ...]):
        self.directory = directory
        self.exact = exact
        self.patterns = patterns


class Request:
    def __init__(self, status: bool, kind: str, wait: int, label: str | None, cmd: tuple[str, ...], first: bool = False):
        self.status = status
        self.kind = kind
        self.wait = wait
        self.label = label
        self.cmd = cmd
        self.first = first


class Waiter:
    """One ticket, as read from its file."""

    def __init__(self, number: int, data: dict[str, object]):
        self.number = number
        self.first = data.get("first") is True
        self.label = data.get("label")
        self.since = str(data.get("since", "?"))
        self.pid = str(data.get("pid", "?"))
        self.program = str(data.get("program", "?"))
        self.reason = str(data.get("reason", ""))
        beat = data.get("beat")
        self.answers = (isinstance(beat, (int, float)) and not isinstance(beat, bool)
                        and time.monotonic() - beat <= SILENT)

    def order(self) -> tuple[bool, float]:
        return not self.first, self.number


def parse_args(argv: list[str]) -> Request:
    """Options before the first `--` are ours; everything after it is the command."""
    if argv in (["-h"], ["--help"]):
        print("keryx.py turn KIND [--first] [--wait SECONDS] [--as LABEL] -- COMMAND")
        print("keryx.py turn status")
        raise SystemExit(0)
    if argv == ["status"]:
        return Request(True, "", 0, None, ())
    if not argv:
        raise UseError(USAGE)
    kind = None
    wait = 3600
    label = None
    first = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--":
            cmd = tuple(argv[index + 1:])
            if kind is None or not cmd:
                raise UseError(USAGE)
            if not _KIND.fullmatch(kind):
                raise UseError(f"keryx: {kind!r} is not a kind")
            return Request(False, kind, wait, label, cmd, first)
        if arg == "--first":
            first = True
            index += 1
            continue
        if arg == "--wait":
            if index + 1 >= len(argv) or not re.fullmatch(r"[0-9]+", argv[index + 1]):
                raise UseError("keryx: --wait needs a whole number of seconds")
            wait = int(argv[index + 1])
            index += 2
            continue
        if arg == "--as":
            if index + 1 >= len(argv) or not argv[index + 1] or argv[index + 1].startswith("-"):
                raise UseError("keryx: --as needs a label")
            label = argv[index + 1]
            index += 2
            continue
        if arg.startswith("-"):
            raise UseError(f"keryx: unknown option {arg}")
        if kind is not None:
            raise UseError("keryx: one kind, then -- and the command")
        kind = arg
        index += 1
    raise UseError(USAGE)


def config_path(environ: dict[str, str]) -> Path:
    """The same file keryx.py reads, so turn and the rest of the tool share one config."""
    if environ.get("KERYX_CONFIG"):
        return Path(environ["KERYX_CONFIG"])
    if environ.get("XDG_CONFIG_HOME"):
        return Path(environ["XDG_CONFIG_HOME"]) / "keryx" / "config.json"
    home = environ.get("HOME") or str(Path.home())
    return Path(home) / ".config" / "keryx" / "config.json"


def _whole(value: object, label: str, minimum: int | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SettingsError(f"turns: {label} must be a whole number")
    if minimum is not None and value < minimum:
        raise SettingsError(f"turns: {label} must be a whole number of at least {minimum}")
    return value


def _parse_kind(name: object, spec: object) -> Kind:
    if not isinstance(name, str) or not (_KIND.fullmatch(name) or _PATTERN.fullmatch(name)):
        raise SettingsError(f"turns: kind {name!r} is not a name")
    if not isinstance(spec, dict):
        raise SettingsError(f"turns: kind {name!r} must be an object")
    unknown = sorted(set(spec) - {"places", "minFreeMb", "maxMemMb", "nice"})
    if unknown:
        raise SettingsError(f"turns: kind {name!r} has unknown settings {', '.join(unknown)}")
    places = _whole(spec["places"], f"kind {name!r} places", 1) if "places" in spec else 1
    min_free = _whole(spec["minFreeMb"], f"kind {name!r} minFreeMb", 0) if "minFreeMb" in spec else None
    nice = _whole(spec["nice"], f"kind {name!r} nice", None) if "nice" in spec else None
    max_mem = _whole(spec["maxMemMb"], f"kind {name!r} maxMemMb", 1) if "maxMemMb" in spec else None
    return Kind(places, min_free, nice, max_mem)


def parse_turns(raw: object) -> Turns:
    if not isinstance(raw, dict):
        raise SettingsError('turns: "turns" must be an object')
    unknown = sorted(set(raw) - {"dir", "kinds"})
    if unknown:
        raise SettingsError(f"turns: unknown settings {', '.join(unknown)}")
    directory = raw.get("dir")
    if "dir" in raw and (not isinstance(directory, str) or not directory):
        raise SettingsError('turns: "dir" must be a path')
    if "kinds" not in raw:
        return Turns(directory if isinstance(directory, str) else None, None, ())
    kinds = raw["kinds"]
    if not isinstance(kinds, dict):
        raise SettingsError('turns: "kinds" must be an object')
    exact: dict[str, Kind] = {}
    patterns: list[tuple[str, Kind]] = []
    for name, spec in kinds.items():
        kind = _parse_kind(name, spec)
        if isinstance(name, str) and name.endswith("*"):
            patterns.append((name[:-1], kind))
        else:
            exact[str(name)] = kind
    patterns.sort(key=lambda item: len(item[0]), reverse=True)
    return Turns(directory if isinstance(directory, str) else None, exact, tuple(patterns))


def load_turns(environ: dict[str, str]) -> Turns:
    """No `turns` key means every kind has one place. A broken `turns` value is refused."""
    path = config_path(environ)
    if not path.is_file():
        return Turns(None, None, ())
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SettingsError(f"turns: cannot read {path} ({exc})") from None
    if not isinstance(data, dict):
        raise SettingsError('turns: config must be a JSON object')
    if "turns" not in data:
        return Turns(None, None, ())
    return parse_turns(data["turns"])


def resolve(turns: Turns, kind: str) -> Kind:
    """With `kinds` set, only a named kind or a `prefix-*` pattern may run."""
    if turns.exact is None:
        return Kind()
    found = turns.exact.get(kind)
    if found is not None:
        return found
    for prefix, spec in turns.patterns:
        if kind.startswith(prefix):
            return spec
    raise UseError(f"keryx: {kind!r} is not a turns kind")


def locate_dir(turns: Turns, environ: dict[str, str]) -> Path:
    """Configured dir, else the runtime dir, else a private directory under the temp dir."""
    if turns.directory is not None:
        return Path(turns.directory)
    runtime = environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "keryx-turns"
    return Path(tempfile.gettempdir()) / f"keryx-turns-{os.getuid()}"


def ensure_dir(path: Path, configured: bool) -> None:
    """A directory made here is private. One the owner named keeps the permissions it has; the default one has a name
    anybody can guess, so it must be this user's own."""
    try:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        if not configured:
            if path.is_symlink() or path.stat().st_uid != os.getuid():
                raise SettingsError(f"turns: {path} belongs to somebody else; set \"dir\"")
            os.chmod(path, 0o700)
    except OSError as exc:
        raise SettingsError(f"turns: cannot create {path} ({exc})") from None


def mem_available_kib(path: str = "/proc/meminfo") -> int | None:
    """KiB of MemAvailable, or None where this system does not report it."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1])
                except ValueError:
                    return None
    return None


def memory_ok(min_free_mb: int | None) -> bool:
    """A missing MemAvailable reading means the limit does not apply."""
    if min_free_mb is None:
        return True
    available = mem_available_kib()
    if available is None:
        return True
    return available >= min_free_mb * 1024


def try_lock(path: Path) -> int | None:
    """Non-blocking exclusive flock, the same lock the shell helper takes."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | _OPEN_FLAGS, 0o600)
    except OSError as exc:
        raise SettingsError(f"turns: cannot open {path} ({exc})") from None
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError as exc:
            if exc.errno == errno.EINTR:
                continue
            os.close(fd)
            if exc.errno in _BUSY:
                return None
            raise SettingsError(f"turns: cannot lock {path} ({exc})") from None


def release(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def take_place(directory: Path, kind: str, places: int) -> tuple[int, int] | None:
    for number in range(1, places + 1):
        fd = try_lock(directory / f"{kind}.{number}.lock")
        if fd is not None:
            return fd, number
    return None


def _still_there(fd: int, path: Path) -> bool:
    """Whether the open file is the one `path` names now, not one that was removed or replaced since."""
    try:
        return os.path.samestat(os.fstat(fd), os.stat(path))
    except OSError:
        return False


def _lock_holder(path: Path) -> tuple[int, bytes] | None:
    """What tells one hold of a queue lock from the next: the file, and what its holder wrote into it."""
    try:
        return path.stat().st_ino, path.read_bytes()
    except OSError:
        return None


def _held_since(mark: bytes) -> float | None:
    try:
        return float(mark.split()[1])
    except (IndexError, ValueError):
        return None


@contextlib.contextmanager
def queue_lock(directory: Path, kind: str, until: float) -> Iterator[Callable[[], bool]]:
    """One process at a time looks at a kind's queue. Held for a moment only, never while waiting.

    A process frozen in that moment would block the kind, so after STUCK seconds of one and the same hold the lock file
    is replaced. A holder that wakes up later finds out by calling what this yields. The places have locks of their own,
    so the worst it can do is start out of order.
    """
    path = directory / f"{kind}.queue"
    seen, since = None, time.monotonic()
    while True:
        fd = try_lock(path)
        if fd is not None:
            if _still_there(fd, path):
                break
            release(fd)  # replaced while we took it
        now = time.monotonic()
        if now >= until:
            raise QueueBusy
        holder = _lock_holder(path)
        if holder != seen:
            seen, since = holder, now
        stamp = _held_since(holder[1]) if holder is not None else None  # so a short wait need not see all of STUCK
        if holder is not None and now - (since if stamp is None else min(since, stamp)) > STUCK:
            with contextlib.suppress(OSError):
                path.unlink()
        time.sleep(0.01)
    try:
        with contextlib.suppress(OSError):
            os.pwrite(fd, f"{os.getpid():>10} {time.monotonic():>20.6f}\n".encode(), 0)
        yield lambda: _still_there(fd, path)
    finally:
        with contextlib.suppress(OSError):
            os.ftruncate(fd, 0)
        release(fd)


def ticket_numbers(directory: Path, kind: str) -> list[int]:
    try:
        names = os.listdir(directory)
    except PermissionError:  # places can be locked by name there, but nobody can see a queue
        return []
    found = [_TICKET.fullmatch(name) for name in names]
    return sorted(int(m.group("n")) for m in found if m is not None and m.group("kind") == kind)


def read_queue(directory: Path, kind: str, sweep: bool) -> list[Waiter]:
    """Everybody alive who waits for `kind`, next one first. `sweep` removes the tickets of the dead."""
    waiters = []
    for number in ticket_numbers(directory, kind):
        path = directory / f"{kind}.{number}.wait"
        if sweep:
            with contextlib.suppress(OSError):
                fd = os.open(path, os.O_RDWR | _OPEN_FLAGS)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # refused while its owner lives
                    fcntl.flock(fd, fcntl.LOCK_UN)  # frozen with it, this process would make the dead look alive
                    if _still_there(fd, path):
                        path.unlink()
                    continue
                finally:
                    os.close(fd)
        elif not lock_is_held(path):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        waiters.append(Waiter(number, data if isinstance(data, dict) else {}))
    return sorted(waiters, key=Waiter.order)


class Ticket:
    """This process's own turn in the queue. Made and rewritten under the queue lock."""

    def __init__(self, directory: Path, kind: str, facts: dict[str, object]):
        self.facts = facts
        self.number = 0
        while True:
            # Never the same number twice: a file system that ignores case has files this kind does not list.
            self.number = max([self.number, *ticket_numbers(directory, kind)]) + 1
            self.path = directory / f"{kind}.{self.number}.wait"
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR | _OPEN_FLAGS, 0o600)
                fcntl.flock(self.fd, fcntl.LOCK_EX)
                if _still_there(self.fd, self.path):
                    return
                os.close(self.fd)  # taken for a dead one's before it was locked
            except FileExistsError:
                pass
            except OSError as exc:
                raise SettingsError(f"turns: cannot write {self.path} ({exc})") from None

    def write(self, reason: str) -> None:
        text = (json.dumps({**self.facts, "reason": reason, "beat": round(time.monotonic(), 1)}) + "\n").encode()
        try:
            if os.pwrite(self.fd, text, 0) != len(text):
                raise OSError("only a part was written")
            os.ftruncate(self.fd, len(text))
        except OSError as exc:
            raise SettingsError(f"turns: cannot write {self.path} ({exc})") from None

    def drop(self) -> None:
        if _still_there(self.fd, self.path):
            self.path.unlink(missing_ok=True)
        release(self.fd)


def try_place(directory: Path, kind: str, spec: Kind) -> tuple[tuple[int, int] | None, str]:
    """A place, or what is missing. Memory first: nothing may take time between locking a place and using it."""
    if not memory_ok(spec.min_free_mb):
        return None, "memory"
    return take_place(directory, kind, spec.places), "place"


def wait_place(directory: Path, kind: str, spec: Kind, req: Request, label: str | None) -> tuple[int, int]:
    started = time.monotonic()
    deadline = started + req.wait
    one_per_label = (spec.min_free_mb is not None or spec.max_mem_mb is not None) and label is not None
    facts = {"label": label, "since": _clock(), "pid": os.getpid(), "program": _program(req.cmd),
             "first": req.first}
    ticket: Ticket | None = None
    reason = "place"
    announced = False
    try:
        while True:
            try:
                with queue_lock(directory, kind, deadline + 1) as held:
                    if time.monotonic() > deadline + 1:  # looks far too late: the wait is over, free place or not
                        raise PlaceDenied(reason == "memory")
                    if ticket is not None and not _still_there(ticket.fd, ticket.path):  # removed: nobody sees us wait
                        release(ticket.fd)
                        ticket = None
                    queue = [w for w in read_queue(directory, kind, sweep=True)
                             if ticket is None or w.number != ticket.number]
                    mine = (not req.first, ticket.number if ticket is not None else float("inf"))
                    before = [w for w in queue if w.answers and w.order() < mine]
                    # Only the next one touches the places: frozen with one, any other would keep it from the next.
                    got, reason = (None, before[0].reason or "place") if before else try_place(directory, kind, spec)
                    if got is not None:
                        if time.monotonic() > deadline + 1:
                            release(got[0])
                            raise PlaceDenied(False)
                        if ticket is not None:  # inside the lock: nobody sees this command wait and run
                            ticket.drop()
                            ticket = None
                        return got
                    if ticket is None and one_per_label:
                        for waiter in queue:
                            if waiter.label == label:
                                raise AlreadyWaiting(waiter)
                    now = time.monotonic()
                    if now >= deadline:
                        raise PlaceDenied(reason == "memory")
                    if ticket is None:
                        ticket = Ticket(directory, kind, facts)
                        ticket.write(reason)
                        if not held():  # somebody took over while we were frozen: our look at the queue is out of date
                            ticket.drop()
                            ticket = None
                            continue
                    else:
                        ticket.write(reason)
            except QueueBusy:
                raise PlaceDenied(reason == "memory") from None
            if not announced:  # outside the lock: a caller that does not read this must not hold up the others
                said = "free memory" if reason == "memory" else f"a {kind} place"
                print(f"keryx: waiting for {said}{f', {len(before)} ahead' if before else ''}", file=sys.stderr, flush=True)
                announced = True
            time.sleep(min(0.2 if now - started < 5 else 0.5, max(0.0, deadline - now)))
    finally:
        if ticket is not None:
            ticket.drop()


def _clock() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%SZ")


def _one_line(label: str | None) -> str | None:
    """Fit for a line of status: no line break, and nothing that UTF-8 cannot hold."""
    text = (label or "").encode("utf-8", "replace").decode("utf-8")
    return text.replace("\r", " ").replace("\n", " ").strip() or None


def _program(cmd: tuple[str, ...]) -> str:
    return _one_line(Path(cmd[0]).name or cmd[0]) or "?"


def session_label() -> str | None:
    """The tmux window when this shell is inside tmux; otherwise there is none."""
    if not os.environ.get("TMUX"):
        return None
    # Without a pane tmux answers for the window somebody is looking at, which is another session's.
    pane = os.environ.get("TMUX_PANE")
    target = ["-t", pane] if pane else []
    try:
        proc = subprocess.run(
            ["tmux", "display-message", "-p", *target, "#W"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = proc.stdout.splitlines()
    if proc.returncode != 0 or len(lines) != 1 or not lines[0].strip():
        return None
    return lines[0].strip()


def memory_box(limit_mb: int) -> tuple[str, ...]:
    """The words in front of a command that must not use more than `limit_mb`: a systemd scope of its own, killed at
    the limit (exit 137). No swap and no softer limit below it: with a MemoryHigh= the kernel slowed a runaway command
    down so far that it held its place instead of dying. Empty where there is no user manager."""
    run = ("systemd-run", "--user", "--scope", "--quiet", "--collect")
    try:
        works = subprocess.run([*run, "true"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ()
    return (*run, "-p", f"MemoryMax={limit_mb}M", "-p", "MemorySwapMax=0") if works.returncode == 0 else ()


def start_command(cmd: tuple[str, ...], nice: int | None, info: Path, label: str,
                  max_mem_mb: int | None = None) -> subprocess.Popen:
    """Start the command in its own session and without this process's lock.

    The lock stays here, so the place is freed when this process ends and not
    while the command is still running. Signals can then reach every process
    the command starts. The holder line is written before exec, so a waiter
    that sees the command has started can already read who holds the place.
    """
    program = _program(cmd)
    prefix = f"{label} since {_clock()} pid ".encode()
    suffix = f" ({program})\n".encode()
    info_path = os.fsencode(info)
    # A command that does not exist stays outside the box, so it fails with its own message and code.
    if max_mem_mb is not None and shutil.which(cmd[0]):
        box = memory_box(max_mem_mb)
        if not box:
            print("keryx: no memory limit: systemd-run does not work here", file=sys.stderr, flush=True)
        cmd = (*box, *cmd)

    def prepare() -> None:
        if nice is not None:
            try:
                os.setpriority(os.PRIO_PROCESS, 0, nice)
            except OSError:
                pass
        fd = os.open(info_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | _OPEN_FLAGS, 0o600)
        try:
            os.write(fd, prefix + str(os.getpid()).encode() + suffix)
        finally:
            os.close(fd)

    try:
        # preexec_fn warns on newer interpreters; the child still has to record the holder before exec.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return subprocess.Popen(cmd, start_new_session=True, close_fds=True, preexec_fn=prepare)
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            print(f"keryx: command not found: {cmd[0]}", file=sys.stderr)
            raise CommandFailed(127) from None
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EISDIR):
            print(f"keryx: cannot run {cmd[0]}", file=sys.stderr)
            raise CommandFailed(126) from None
        raise


def lock_is_held(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_RDONLY | _OPEN_FLAGS)
    except OSError:
        return False
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno == errno.EINTR:
                    continue
                return exc.errno in _BUSY
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            return False
    finally:
        os.close(fd)


def _places(names: list[str]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for m in map(_LOCK_NAME.fullmatch, names):
        if m is not None:
            found.setdefault(m.group("kind"), []).append(int(m.group("n")))
    return found


def _holders(directory: Path, kind: str, numbers: list[int]) -> list[str]:
    rows = []
    for number in sorted(numbers):
        if not lock_is_held(directory / f"{kind}.{number}.lock"):
            continue
        try:
            lines = (directory / f"{kind}.{number}.info").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        rows.append(f"{kind}.{number}: {lines[0] if lines and lines[0].strip() else NO_LABEL}")
    return rows


def _waiting(directory: Path, kind: str) -> list[str]:
    rows = []
    for place, w in enumerate(read_queue(directory, kind, sweep=False), 1):
        why = WHY.get(w.reason, WHY["place"]) if w.answers else "not answering, skipped"
        rows.append(f"waiting {kind} {place}: {w.label or NO_LABEL} since {w.since} pid {w.pid} ({w.program})"
                    f"{', --first' if w.first else ''}: {why}")
    return rows


def status_report(directory: Path) -> str:
    """Who holds a place, then who waits, next one first."""
    try:
        names = os.listdir(directory)
    except OSError:
        return "all free\n"
    places = _places(names)
    queues = {m.group("kind") for m in map(_TICKET.fullmatch, names) if m is not None}
    holding: list[str] = []
    waiting: list[str] = []
    for kind in sorted({*places, *queues}):
        if kind not in queues:
            holding += _holders(directory, kind, places[kind])
            continue
        # Both lists in one hold of the queue lock, the waiters first: a command that goes from waiting to running
        # meanwhile is in one of them.
        try:
            with queue_lock(directory, kind, time.monotonic() + 2):
                rows = _waiting(directory, kind)
                held = _holders(directory, kind, _places(os.listdir(directory)).get(kind, []))
        except (QueueBusy, SettingsError):  # it can still be read
            rows = _waiting(directory, kind)
            held = _holders(directory, kind, _places(os.listdir(directory)).get(kind, []))
        holding += held
        waiting += rows
    return "\n".join([*holding, *waiting] or ["all free"]) + "\n"


def _finish(code: int) -> int:
    """128+signal when the command was killed, otherwise its own status."""
    if code < 0:
        return 128 + (-code)
    return code


def run(directory: Path, kind: str, spec: Kind, req: Request) -> int:
    pending: dict[str, subprocess.Popen | int | None] = {"proc": None, "sig": None}
    launch: dict[str, object] = {"on": False, "sig": None}

    def on_signal(signum: int, _frame) -> None:
        # No child yet: stop waiting and do not start the command. Otherwise the
        # command has to see the signal, or it keeps the work going after we die.
        pending["sig"] = signum
        if launch["on"]:  # the command may exist already: it gets the signal as soon as we know its pid
            launch["sig"] = signum
            return
        proc = pending["proc"]
        if not isinstance(proc, subprocess.Popen):
            raise KeyboardInterrupt
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signum)
            except OSError:
                pass

    # A signal the caller already ignores (nohup) stays ignored, here and in the command.
    saved = {sig: signal.signal(sig, on_signal) for sig in _FORWARDED if signal.getsignal(sig) != signal.SIG_IGN}
    fd: int | None = None
    info: Path | None = None
    try:
        label = _one_line(req.label if req.label is not None else session_label())
        try:
            fd, place = wait_place(directory, kind, spec, req, label)
        except AlreadyWaiting as twin:
            w = twin.waiter
            print(f"keryx: {label} already waits for {kind} since {w.since} (pid {w.pid}"
                  f"{'' if w.answers else ', not answering'}); nothing ran"
                  f"{'; stop that one to go first' if req.first and not w.first else ''}", file=sys.stderr)
            return 75
        except PlaceDenied as denied:
            if denied.memory:
                print("keryx: no place in time: not enough free memory; nothing ran", file=sys.stderr)
            else:
                print("keryx: no place in time; nothing ran", file=sys.stderr)
            return 75
        info = directory / f"{kind}.{place}.info"
        launch["on"] = True
        proc = start_command(req.cmd, spec.nice, info, label or NO_LABEL, spec.max_mem_mb)
        pending["proc"] = proc
        launch["on"] = False
        signaled = launch["sig"]
        if isinstance(signaled, int) and proc.poll() is None:
            try:
                os.killpg(proc.pid, signaled)
            except OSError:
                pass
        return _finish(proc.wait())
    except CommandFailed as exc:
        return exc.code
    except KeyboardInterrupt:
        signaled = pending["sig"]
        return 128 + (int(signaled) if isinstance(signaled, int) else signal.SIGINT)
    finally:
        if info is not None:
            info.unlink(missing_ok=True)
        if fd is not None:
            release(fd)
        for sig, old in saved.items():
            signal.signal(sig, old)


def main(argv: list[str] | None = None) -> int:
    try:
        req = parse_args(list(sys.argv[1:] if argv is None else argv))
        turns = load_turns(os.environ)
        directory = locate_dir(turns, os.environ)
        if req.status:
            text = "all free\n" if not directory.is_dir() else status_report(directory)
            sys.stdout.write(text)
            return 0
        spec = resolve(turns, req.kind)
        ensure_dir(directory, turns.directory is not None)
        return run(directory, req.kind, spec, req)
    except UseError as exc:
        print(exc, file=sys.stderr)
        return 64
    except SettingsError as exc:
        print(f"keryx: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
