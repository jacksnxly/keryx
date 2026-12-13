#!/usr/bin/env python3
"""Attribute token spend from local session logs. Output counts and labels only."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
from statistics import median


MODEL_FACTORS = {"opus": 1.0, "sonnet": 0.6, "haiku": 0.2}
TOKEN_WEIGHTS = {
    "input": 1.0,
    "cache_read": 0.1,
    "cache_write_5m": 1.25,
    "cache_write_1h": 2.0,
    "output": 5.0,
}
RECORD_TYPE = re.compile(rb'"type"\s*:\s*"(?:user|assistant)"')
CROSS_SESSION = re.compile(r'<cross-session-message(?=\s|>)[^>]*>')
SENDER = re.compile(r'''\sfrom-name\s*=\s*(?:"([^"]*)"|'([^']*)')''')
TASK_NOTIFICATION = re.compile(r'<task-notification(?=\s|>)[^>]*>')
TASK_RESULT = re.compile(r'<result(?=\s|>)[^>]*>')
TOOL_USE_ID = re.compile(r'<tool-use-id>([^<]+)</tool-use-id>')
COMMAND_CLASSES = (
    ("keryx-wait", re.compile(r'\bkeryx\.py["\x27]?\s+(?:--\S+\s+\S+\s+)*wait\b')),
    ("ci-watch", re.compile(r'\bgh\s+(?:run\s+watch|pr\s+checks)\b')),
    ("sleep-timer", re.compile(r'^(?:sleep|while|until)\b|\b(?:while|until)\b[^;\n]*[;\n]\s*do\b')),
    ("build-test", re.compile(r'\b(?:pytest|unittest|cargo|npm|pnpm|npx|xcodebuild|make|go\s+test|vitest|jest)\b')),
    ("remote", re.compile(r'\b(?:ssh|scp|rsync|kubectl)\b')),
    ("sleep-timer", re.compile(r'\bsleep\s+\d')),
)


@dataclass(slots=True)
class Episode:
    trigger: str
    sender: str | None = None
    tool_use_id: str | None = None
    background_command: str = "unlinked"
    requests: int = 0
    weighted: float = 0.0
    uuid: str | None = None


@dataclass(slots=True)
class Request:
    session: str
    model: str
    subagent: bool
    tokens: tuple[int, int, int, int, int]
    episode: Episode | None


def iso_time(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def timestamp(value):
    if isinstance(value, str):
        try:
            return iso_time(value)
        except (ValueError, OverflowError):
            pass
    return None


def default_roots():
    home = Path.home()
    return [home / ".claude" / "projects", *(path / "projects" for path in home.glob(".claude-*"))]


def log_files(roots, since):
    seen = set()
    for root in roots:
        for folder, dirs, names in os.walk(root):
            dirs.sort()
            for name in sorted(names):
                if not name.endswith(".jsonl"):
                    continue
                path = Path(folder, name)
                try:
                    info = path.stat()
                except OSError:
                    continue
                if info.st_mtime < since or not stat.S_ISREG(info.st_mode):
                    continue
                identity = (info.st_dev, info.st_ino)
                if identity not in seen:
                    seen.add(identity)
                    yield path


def classify_episode(record, content):
    if isinstance(content, list):
        if all(isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
            return None
        content = "\n".join(
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        )
    content = content if isinstance(content, str) else ""
    if record.get("isCompactSummary") is True or content.startswith("This session is being continued"):
        return Episode("compaction")
    cross_session = CROSS_SESSION.search(content)
    if cross_session:
        sender = SENDER.search(cross_session.group())
        name = (sender[1] or sender[2] or "")[:40] if sender else None
        return Episode("cross-session", sender=name)
    notification = TASK_NOTIFICATION.search(content)
    if notification:
        body = content[notification.end():].partition("</task-notification>")[0]
        if TASK_RESULT.search(body):
            return Episode("subagent-result")
        tool_use_id = TOOL_USE_ID.search(body)
        return Episode("background-exit", tool_use_id=tool_use_id[1] if tool_use_id else None)
    if record.get("turnOrigin") == "scheduled":
        return Episode("scheduled")
    if "hasn't heard from you" in content or "hasn’t heard from you" in content:
        return Episode("nudge")
    return Episode("human" if content.strip() else "other")


def bash_commands(content, commands):
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("name") != "Bash":
            continue
        tool_use_id, tool_input = block.get("id"), block.get("input")
        if not isinstance(tool_use_id, str) or not isinstance(tool_input, dict):
            continue
        command = tool_input.get("command")
        if isinstance(command, str):
            command = command.lstrip()
            commands[tool_use_id] = next(
                (label for label, pattern in COMMAND_CLASSES if pattern.search(command)), "other"
            )


def token_counts(usage):
    def count(source, key):
        value = source.get(key)
        return value if type(value) is int and 0 <= value < 2**63 else 0

    creation = usage.get("cache_creation")
    if isinstance(creation, dict) and (
        creation.get("ephemeral_5m_input_tokens") is not None
        or creation.get("ephemeral_1h_input_tokens") is not None
    ):
        write_5m = count(creation, "ephemeral_5m_input_tokens")
        write_1h = count(creation, "ephemeral_1h_input_tokens")
    else:
        write_5m, write_1h = count(usage, "cache_creation_input_tokens"), 0
    return (
        count(usage, "input_tokens"),
        count(usage, "cache_read_input_tokens"),
        write_5m,
        write_1h,
        count(usage, "output_tokens"),
    )


def iter_records(lines):
    for line in lines:
        prefix = line[:60]
        if not RECORD_TYPE.search(prefix):
            # In native logs, type can follow the full message object.
            if not prefix.lstrip().startswith(b'{"parentUuid"'):
                continue
            if b'"type":"assistant"' not in line and b'"type":"user"' not in line:
                continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict) or record.get("type") not in ("user", "assistant"):
            continue
        yield record


def in_window(record, since, until):
    moment = timestamp(record.get("timestamp"))
    return moment is not None and since <= moment < until


def scan_file(lines, since, until, subagent_path, session, requests, anonymous, episodes):
    current_episode = None
    file_episodes = []
    commands = {}
    for record in iter_records(lines):
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        subagent = subagent_path or record.get("isSidechain") is True
        # Link a background exit to its Bash even when that Bash started before --since.
        # The record itself is still not counted.
        if record["type"] == "assistant" and not subagent:
            bash_commands(content, commands)
        if not in_window(record, since, until):
            continue
        if record["type"] == "user":
            if not subagent:
                episode = classify_episode(record, content)
                if episode is not None:
                    uuid = record.get("uuid")
                    if isinstance(uuid, str) and uuid:
                        episode.uuid = uuid
                    file_episodes.append(episode)
                    current_episode = episode
            continue
        usage = message.get("usage")
        if not isinstance(usage, dict):
            continue
        model, session_id = message.get("model"), record.get("sessionId")
        request = Request(
            session_id if isinstance(session_id, str) and session_id else session,
            model if isinstance(model, str) and model else "(unknown)",
            subagent,
            token_counts(usage),
            None if subagent else current_episode,
        )
        request_id = record.get("requestId")
        if isinstance(request_id, str) and request_id:
            previous = requests.get(request_id)
            if previous is None or request.tokens[-1] > previous.tokens[-1]:
                requests[request_id] = request
        else:
            anonymous.append(request)
    for episode in file_episodes:
        if episode.tool_use_id is not None:
            episode.background_command = commands.get(episode.tool_use_id, "unlinked")
    episodes.extend(file_episodes)


def collapse_replayed_episodes(episodes):
    """A user uuid that already started an episode is one episode, including a replay from another file.

    Keep the copy that has requests attributed to it, else the first seen. Requests attributed
    to the dropped copy stay on the kept one.
    """
    chosen = {}
    index = {}
    result = []
    for episode in episodes:
        uuid = episode.uuid
        if not uuid:
            result.append(episode)
            continue
        prior = chosen.get(uuid)
        if prior is None:
            chosen[uuid] = episode
            index[uuid] = len(result)
            result.append(episode)
            continue
        if episode.requests > prior.requests:
            episode.requests += prior.requests
            episode.weighted += prior.weighted
            result[index[uuid]] = episode
            chosen[uuid] = episode
        else:
            prior.requests += episode.requests
            prior.weighted += episode.weighted
    return result


def scan(roots, since, until):
    requests, anonymous, episodes = {}, [], []
    for path in log_files(roots, since.timestamp()):
        subagent_path = "subagents" in path.parts[:-1]
        session = path.stem
        if subagent_path:
            session = path.parts[path.parts.index("subagents") - 1]
        try:
            with path.open("rb") as lines:
                scan_file(lines, since, until, subagent_path, session, requests, anonymous, episodes)
        except OSError:
            continue
    return (*requests.values(), *anonymous), episodes


def episode_tables(episodes):
    triggers = defaultdict(lambda: {"episodes": 0, "requests": 0, "weighted": 0.0, "small": 0})
    trigger_counts = defaultdict(list)
    background_commands = defaultdict(lambda: {"episodes": 0, "requests": 0, "weighted": 0.0})
    background_counts = defaultdict(list)
    senders = defaultdict(lambda: {"episodes": 0, "weighted": 0.0})
    for episode in episodes:
        trigger = triggers[episode.trigger]
        trigger["episodes"] += 1
        trigger["requests"] += episode.requests
        trigger["weighted"] += episode.weighted
        trigger["small"] += episode.requests <= 3
        trigger_counts[episode.trigger].append(episode.requests)
        if episode.trigger == "background-exit":
            command = background_commands[episode.background_command]
            command["episodes"] += 1
            command["requests"] += episode.requests
            command["weighted"] += episode.weighted
            background_counts[episode.background_command].append(episode.requests)
        if episode.sender is not None:
            sender = senders[episode.sender]
            sender["episodes"] += 1
            sender["weighted"] += episode.weighted
    for label, counts in trigger_counts.items():
        triggers[label]["median_requests"] = median(counts)
    for label, counts in background_counts.items():
        background_commands[label]["median_requests"] = median(counts)
    return dict(triggers), dict(background_commands), dict(senders)


def summarize(requests, episodes, since, until):
    models = dict.fromkeys(MODEL_FACTORS, 0.0)
    kinds = dict.fromkeys(TOKEN_WEIGHTS, 0.0)
    other_models = Counter()
    sessions, contexts = set(), []
    count = 0
    main_weighted = subagent_weighted = 0.0
    for request in requests:
        model = request.model.lower()
        family = next((name for name in MODEL_FACTORS if name in model), None)
        if family is None:
            other_models[request.model] += 1
            continue
        count += 1
        sessions.add(request.session)
        weighted = 0.0
        for (kind, weight), tokens in zip(TOKEN_WEIGHTS.items(), request.tokens):
            contribution = tokens * weight * MODEL_FACTORS[family]
            kinds[kind] += contribution
            weighted += contribution
        models[family] += weighted
        if request.subagent:
            subagent_weighted += weighted
        else:
            main_weighted += weighted
            contexts.append(sum(request.tokens[:-1]))
        if request.episode is not None:
            request.episode.requests += 1
            request.episode.weighted += weighted

    contexts.sort()
    triggers, background_commands, senders = episode_tables(collapse_replayed_episodes(episodes))
    return {
        "window": {"since": since.isoformat(), "until": until.isoformat()},
        "requests": count,
        "sessions": len(sessions),
        "total_weighted": main_weighted + subagent_weighted,
        "main_weighted": main_weighted,
        "subagent_weighted": subagent_weighted,
        "models": models,
        "kinds": kinds,
        "triggers": triggers,
        "background_commands": background_commands,
        "senders": senders,
        "context": {
            "median": median(contexts) if contexts else 0,
            "p90": contexts[round(0.9 * (len(contexts) - 1))] if contexts else 0,
        },
        "other_models": dict(other_models),
    }


def print_report(report):
    print(f"{report['total_weighted']:,.1f} weighted tokens | {report['sessions']:,} sessions | "
          f"{report['requests']:,} API requests | {report['main_weighted']:,.1f} main | "
          f"{report['subagent_weighted']:,.1f} subagent")
    for title, key in (("Triggers", "triggers"), ("Background commands", "background_commands"),
                       ("Top 10 senders", "senders")):
        print(f"\n{title}")
        show_requests = key in ("triggers", "background_commands")
        show_small = key == "triggers"
        if show_small:
            heading = "Episodes   Requests        Weighted    Small"
        elif show_requests:
            heading = "Episodes   Requests        Weighted"
        else:
            heading = "Episodes        Weighted"
        print(f"{'Label':<24} {heading}")
        rows = sorted(report[key].items(), key=lambda row: (-row[1]["weighted"], row[0]))
        if key == "senders":
            rows = rows[:10]
        for label, row in rows:
            if key == "senders":
                label = json.dumps(label)[1:-1]
            print(f"{label:<24} {row['episodes']:>8,}", end="")
            if show_requests:
                print(f"   {row['requests']:>8,}", end="")
            print(f"   {row['weighted']:>13,.1f}", end="")
            if show_small:
                print(f"   {row['small']:>6,}", end="")
            print()

    for title, key in (("Models", "models"), ("Token kinds", "kinds")):
        print(f"\n{title} (weighted)")
        for label, weighted in sorted(report[key].items(), key=lambda row: -row[1]):
            print(f"{label:<24} {weighted:>13,.1f}")
    for model, count in sorted(report["other_models"].items(), key=lambda row: (-row[1], row[0])):
        print(f"Other model {json.dumps(model)}   {count:,} requests")
    context = report["context"]
    print(f"\nMain context per request | median {context['median']:,} | p90 {context['p90']:,}")
    print(f"Window {report['window']['since']} to {report['window']['until']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=Path, metavar="DIR")
    parser.add_argument("--since", metavar="ISO")
    parser.add_argument("--until", metavar="ISO")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    since = timestamp(args.since) if args.since is not None else now - timedelta(days=7)
    until = timestamp(args.until) if args.until is not None else now
    if since is None or until is None:
        parser.error("--since and --until must be ISO timestamps")
    if until < since:
        parser.error("--until must be at or after --since")
    roots = [root.expanduser() for root in args.root] if args.root else default_roots()
    requests, episodes = scan(roots, since, until)
    report = summarize(requests, episodes, since, until)
    if args.json:
        print(json.dumps(report))
    else:
        print_report(report)


if __name__ == "__main__":
    main()
