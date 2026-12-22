#!/usr/bin/env python3
"""Hold one shared place, then run a command.

Sessions on one machine take turns for builds, database reads and releases.
The place is a file lock on this process, so it is free again when this process
ends, also after a crash. The command does not hold that lock.
"""

from __future__ import annotations

import datetime as dt
import errno
import fcntl
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import warnings


USAGE = "keryx: usage: keryx.py turn KIND [--wait SECONDS] [--as LABEL] -- COMMAND"
_KIND = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\*")
_LOCK_NAME = re.compile(r"(?P<kind>[A-Za-z0-9][A-Za-z0-9._-]*)\.(?P<n>[1-9][0-9]*)\.lock")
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
    def __init__(self, status: bool, kind: str, wait: int, label: str | None, cmd: tuple[str, ...]):
        self.status = status
        self.kind = kind
        self.wait = wait
        self.label = label
        self.cmd = cmd


def parse_args(argv: list[str]) -> Request:
    """Options before the first `--` are ours; everything after it is the command."""
    if argv in (["-h"], ["--help"]):
        print("keryx.py turn KIND [--wait SECONDS] [--as LABEL] -- COMMAND")
        print("keryx.py turn status")
        raise SystemExit(0)
    if argv == ["status"]:
        return Request(True, "", 0, None, ())
    if not argv:
        raise UseError(USAGE)
    kind = None
    wait = 3600
    label = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--":
            cmd = tuple(argv[index + 1:])
            if kind is None or not cmd:
                raise UseError(USAGE)
            if not _KIND.fullmatch(kind):
                raise UseError(f"keryx: {kind!r} is not a kind")
            return Request(False, kind, wait, label, cmd)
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


def poll_interval(elapsed: float) -> float:
    """A short wait should notice a free place quickly; later polls spread out."""
    if elapsed < 5:
        return 0.2
    return random.uniform(2, 4)


def wait_place(directory: Path, kind: str, spec: Kind, wait: float) -> tuple[int, int]:
    started = time.monotonic()
    deadline = started + wait
    announced = memory = False
    while True:
        if announced and time.monotonic() > deadline + 1:  # woke far too late: the wait is over, free place or not
            raise PlaceDenied(memory)
        if memory_ok(spec.min_free_mb):
            got = take_place(directory, kind, spec.places)
            reason = None if got is not None else "place"
        else:
            got = None
            reason = "memory"
        memory = reason == "memory"
        if got is not None:
            return got
        now = time.monotonic()
        if now >= deadline:
            raise PlaceDenied(reason == "memory")
        if not announced:
            print(f"keryx: waiting for {'free memory' if reason == 'memory' else f'a {kind} place'}",
                  file=sys.stderr, flush=True)
            announced = True
        time.sleep(min(poll_interval(now - started), deadline - now))


def session_label() -> str:
    """The tmux window when this shell is inside tmux; otherwise the holder is unknown."""
    if not os.environ.get("TMUX"):
        return "unknown"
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
        return "unknown"
    lines = proc.stdout.splitlines()
    if proc.returncode != 0 or len(lines) != 1 or not lines[0].strip():
        return "unknown"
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
    safe = label.replace("\r", " ").replace("\n", " ").strip() or "unknown"
    program = Path(cmd[0]).name or cmd[0]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%SZ")
    prefix = f"{safe} since {stamp} pid ".encode()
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


def status_report(directory: Path) -> str:
    rows: list[tuple[str, int, str]] = []
    try:
        names = list(directory.iterdir())
    except OSError:
        return "all free\n"
    for path in names:
        match = _LOCK_NAME.fullmatch(path.name)
        if match is None or not lock_is_held(path):
            continue
        kind = match.group("kind")
        number = int(match.group("n"))
        info = directory / f"{kind}.{number}.info"
        try:
            lines = info.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        body = lines[0] if lines and lines[0].strip() else "unknown"
        rows.append((kind, number, f"{kind}.{number}: {body}"))
    if not rows:
        return "all free\n"
    rows.sort(key=lambda item: (item[0], item[1]))
    return "\n".join(item[2] for item in rows) + "\n"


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
        try:
            fd, place = wait_place(directory, kind, spec, req.wait)
        except PlaceDenied as denied:
            if denied.memory:
                print("keryx: no place in time: not enough free memory; nothing ran", file=sys.stderr)
            else:
                print("keryx: no place in time; nothing ran", file=sys.stderr)
            return 75
        label = req.label if req.label is not None else session_label()
        info = directory / f"{kind}.{place}.info"
        launch["on"] = True
        proc = start_command(req.cmd, spec.nice, info, label, spec.max_mem_mb)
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
