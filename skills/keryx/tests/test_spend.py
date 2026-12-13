"""keryx spend: where the Claude tokens go, from the local session logs. Counts and labels only."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SPEND = Path(__file__).resolve().parents[1] / "scripts" / "spend.py"


def _line(**rec):
    return json.dumps(rec) + "\n"


def _assistant(ts, rid, usage, *, model="claude-opus-5-5", side=False, content=None):
    return _line(type="assistant", timestamp=ts, sessionId="s1", requestId=rid, isSidechain=side,
                 message={"model": model, "role": "assistant", "usage": usage,
                          "content": content or [{"type": "text", "text": "x"}]})


def _user(ts, content, side=False):
    return _line(type="user", timestamp=ts, sessionId="s1", isSidechain=side,
                 message={"role": "user", "content": content})


def _fixture(root: Path) -> None:
    proj = root / "proj-a"
    (proj / "s1" / "subagents").mkdir(parents=True)
    bash = [{"type": "tool_use", "id": "tu1", "name": "Bash",
             "input": {"command": "python3 skills/keryx/scripts/keryx.py wait --slug s", "run_in_background": True}}]
    (proj / "s1.jsonl").write_text("".join([
        _assistant("2026-11-01T09:00:00Z", "r0", {"input_tokens": 999999, "output_tokens": 999999}),
        _user("2026-12-10T10:00:00Z", "please fix the secret bug"),
        _assistant("2026-12-10T10:00:05Z", "r1", {"input_tokens": 10, "cache_read_input_tokens": 1000,
                                                   "cache_creation_input_tokens": 0, "output_tokens": 1}),
        _assistant("2026-12-10T10:00:06Z", "r1", {"input_tokens": 10, "cache_read_input_tokens": 1000,
                                                   "cache_creation_input_tokens": 0, "output_tokens": 2},
                   content=bash),
        _user("2026-12-10T10:00:07Z", [{"type": "tool_result", "tool_use_id": "tu1", "content": "started"}]),
        _assistant("2026-12-10T10:00:08Z", "r2", {"input_tokens": 0, "cache_read_input_tokens": 0,
                                                   "cache_creation_input_tokens": 100, "output_tokens": 0,
                                                   "cache_creation": {"ephemeral_5m_input_tokens": 0,
                                                                      "ephemeral_1h_input_tokens": 100}}),
        _user("2026-12-10T11:00:00Z", [{"type": "text", "text":
              "<task-notification><task-id>b1</task-id><tool-use-id>tu1</tool-use-id>"
              "<status>completed</status></task-notification>"}]),
        _assistant("2026-12-10T11:00:05Z", "r3", {"input_tokens": 0, "cache_read_input_tokens": 2000,
                                                   "cache_creation_input_tokens": 0, "output_tokens": 2}),
        _user("2026-12-10T12:00:00Z", [{"type": "text", "text":
              '<cross-session-message from="uds:/tmp/x.sock" from-name="Orchestrator" from-mode="bypass">'
              "private notice text</cross-session-message>"}]),
        _assistant("2026-12-10T12:00:05Z", "r4", {"input_tokens": 0, "cache_read_input_tokens": 3000,
                                                   "cache_creation_input_tokens": 40, "output_tokens": 0}),
    ]))
    (proj / "s1" / "subagents" / "agent-a1.jsonl").write_text(
        _assistant("2026-12-10T10:30:00Z", "r5", {"input_tokens": 0, "output_tokens": 10},
                   model="claude-sonnet-5-5", side=True))


def _spend(*args):
    return subprocess.run([sys.executable, "-I", str(SPEND), *args], capture_output=True, text=True)


class SpendAttributesWeightedTokens(unittest.TestCase):
    def test_totals_triggers_commands_and_senders(self):
        with tempfile.TemporaryDirectory() as tmp:
            _fixture(Path(tmp))
            p = _spend("--root", tmp, "--since", "2026-12-01T00:00:00Z", "--until", "2026-12-11T00:00:00Z",
                       "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["requests"], 5)
            self.assertAlmostEqual(out["total_weighted"], 910.0)
            self.assertAlmostEqual(out["main_weighted"], 880.0)
            self.assertAlmostEqual(out["subagent_weighted"], 30.0)
            self.assertAlmostEqual(out["models"]["opus"], 880.0)
            self.assertAlmostEqual(out["models"]["sonnet"], 30.0)
            t = out["triggers"]
            self.assertEqual((t["human"]["episodes"], t["human"]["requests"]), (1, 2))
            self.assertAlmostEqual(t["human"]["weighted"], 320.0)
            self.assertAlmostEqual(t["background-exit"]["weighted"], 210.0)
            self.assertAlmostEqual(t["cross-session"]["weighted"], 350.0)
            self.assertEqual(out["background_commands"]["keryx-wait"]["episodes"], 1)
            self.assertAlmostEqual(out["background_commands"]["keryx-wait"]["weighted"], 210.0)
            self.assertEqual(out["senders"]["Orchestrator"]["episodes"], 1)
            self.assertAlmostEqual(out["senders"]["Orchestrator"]["weighted"], 350.0)

    def test_never_prints_message_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            _fixture(Path(tmp))
            for extra in ([], ["--json"]):
                p = _spend("--root", tmp, "--since", "2026-12-01T00:00:00Z", "--until", "2026-12-11T00:00:00Z",
                           *extra)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("cross-session", p.stdout)
                for secret in ("secret bug", "private notice", "keryx.py wait --slug"):
                    self.assertNotIn(secret, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
