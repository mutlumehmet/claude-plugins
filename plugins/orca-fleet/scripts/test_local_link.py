#!/usr/bin/env python3
"""Tests for local_link.py."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_link as ll  # noqa: E402

CMD = "cd ~/code/app && pnpm local:open"


def transcript(path, commands, at=None):
    at = at or time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    lines = [{"type": "user", "timestamp": at, "message": {"content": "go"}, "origin": {"kind": "human"}}]
    for c in commands:
        lines.append({"type": "assistant", "timestamp": at,
                      "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": c}}]}})
    Path(path).write_text("\n".join(json.dumps(l) for l in lines) + "\n")


class Links(unittest.TestCase):
    def test_found(self):
        for t in ("open http://localhost:3100/clients", "go to localhost:3000", "at 127.0.0.1:54321 now",
                  "https://localhost:8443", "http://[::1]:3100/x", "0.0.0.0:3100", "LOCALHOST:3100"):
            self.assertTrue(ll.local_links(t), t)

    def test_not_found(self):
        for t in ("ssh -L 3100:localhost:3100 mini", "ssh -L 127.0.0.1:3100:localhost:3100 mini",
                  "ssh -L3100:localhost:3100 mini", "the localhost cookie", "demo.example.com:443",
                  "port 3100 is busy", "use 127.0.0.1 not localhost"):
            self.assertFalse(ll.local_links(t), t)

    def test_core_and_ran(self):
        self.assertEqual(ll.command_core(CMD), "pnpm local:open")
        self.assertTrue(ll.ran_preview(["cd /x && pnpm   local:open /clients"], CMD))
        self.assertFalse(ll.ran_preview(["pnpm local:open --stop"], CMD))
        self.assertFalse(ll.ran_preview(["pnpm dev -p 3100"], CMD))
        self.assertFalse(ll.ran_preview(['grep -rn "pnpm local:open" docs'], CMD))
        self.assertTrue(ll.ran_preview(["pnpm local:open --port 3101 /x"], "cd /a &&  pnpm  local:open"))


class Reply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".claude").mkdir()
        self.tr = self.root / "t.jsonl"
        self.p = mock.patch("session_record.project_root", lambda cwd: str(self.root))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def cfg(self, preview=True):
        d = {"preview": {"open": CMD}} if preview else {}
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(d))

    def run_check(self, reply):
        return ll.check_reply({"cwd": str(self.root), "transcript_path": str(self.tr)}, {"reply": lambda: reply})

    def test_blocked_without_the_command(self):
        self.cfg()
        transcript(self.tr, ["pnpm dev -p 3100"])
        why = self.run_check("Open http://localhost:3100/clients and sign in")
        self.assertIn("pnpm local:open", why)

    def test_passes_after_the_command(self):
        self.cfg()
        transcript(self.tr, ["cd ~/code/app && pnpm local:open /clients"])
        self.assertIsNone(self.run_check("Open http://localhost:3100/api/dev/local-session?next=/clients"))

    def test_old_run_does_not_count(self):
        self.cfg()
        transcript(self.tr, ["pnpm local:open /clients"], at="2020-01-01T00:00:00.000Z")
        self.assertIsNotNone(self.run_check("http://localhost:3100/x"))

    def test_long_turn_counts_the_command_time(self):
        self.cfg()
        old = "2020-01-01T00:00:00.000Z"
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        lines = [{"type": "user", "timestamp": old, "message": {"content": "go"}},
                 {"type": "assistant", "timestamp": now,
                  "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pnpm local:open /x"}}]}}]
        self.tr.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
        self.assertIsNone(self.run_check("http://localhost:3100/api/dev/local-session?next=/x"))

    def test_no_preview_key_says_so(self):
        self.cfg(preview=False)
        transcript(self.tr, [])
        self.assertIn("no signed-in local tool yet", self.run_check("see localhost:3100"))

    def test_no_fleet_config_skips(self):
        transcript(self.tr, [])
        self.assertIsNone(self.run_check("see localhost:3100"))

    def test_send_hook(self):
        self.cfg()
        transcript(self.tr, [])
        data = {"session_id": "s-test-local", "cwd": str(self.root), "transcript_path": str(self.tr),
                "tool_name": "SendMessage", "tool_input": {"to": "x", "message": "look at localhost:3100/a"}}
        with mock.patch.object(ll, "BOX_DIR", self.root / "b"):
            err = io.StringIO()
            with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(data))), mock.patch.object(sys, "stderr", err):
                self.assertEqual(ll.main(), 2)
            for _ in range(2):  # budget: two refusals in the window, then through
                ll.on_send(data)
            self.assertIsNone(ll.on_send(data))


if __name__ == "__main__":
    unittest.main()
