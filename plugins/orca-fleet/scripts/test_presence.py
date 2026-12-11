#!/usr/bin/env python3
"""Tests for presence.py (a question box opens only while the person is in the window)."""

import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import presence as pr  # noqa: E402

NOW = 1765478400.0


def iso(minutes_ago):
    return datetime.fromtimestamp(NOW - minutes_ago * 60, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def typed(minutes_ago, text="can you check the PR?"):
    return {"type": "user", "timestamp": iso(minutes_ago), "message": {"content": text}}


def peer(minutes_ago):
    return {"type": "user", "timestamp": iso(minutes_ago), "origin": {"kind": "peer"}, "isMeta": True,
            "message": {"content": "<cross-session-message from=\"uds:x\">ready to merge #5</cross-session-message>"}}


def turn_end(minutes_ago):
    return {"type": "system", "subtype": "turn_duration", "timestamp": iso(minutes_ago)}


def box(text="Context: the screen. Why asking: two layouts fit. Which layout?"):
    return {"questions": [{"question": text, "header": "Q", "options": [], "multiSelect": False}]}


class Presence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.root = t / "proj"
        (self.root / ".claude").mkdir(parents=True)
        self.cfg = {"questionsLog": "the questions command", "decisions": "the Questions list in the wiki"}
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(self.cfg))
        self.tx = t / "t.jsonl"
        self.role = mock.patch.object(pr, "_role", lambda sid: "lane")
        self.role.start()

    def tearDown(self):
        self.role.stop()
        self.tmp.cleanup()

    def write(self, *entries):
        self.tx.write_text("".join(json.dumps(e) + "\n" for e in entries))

    def ask(self, tool_input=None, cwd=None):
        return pr.on_box({"session_id": "s1", "cwd": str(cwd or self.root), "transcript_path": str(self.tx),
                          "tool_input": tool_input or box()}, now=NOW)

    def test_refused_twenty_minutes_after_last_input(self):
        self.write(turn_end(40), typed(20), peer(5), turn_end(4), peer(1))
        r = self.ask()
        self.assertIn("not in this window", r)
        self.assertIn("20 minutes ago", r)
        self.assertIn("the Questions list in the wiki", r)
        self.assertIn("Rule-required: merge #N", r)
        self.assertIn("recommended answer", r)

    def test_shown_two_minutes_after(self):
        self.write(typed(30), turn_end(29), typed(2), peer(1))
        self.assertIsNone(self.ask())

    def test_box_answer_queued_input_and_slash_command_count(self):
        self.write(typed(60), {"type": "user", "timestamp": iso(3), "toolUseResult": {"answers": {"q": "List"}},
                               "message": {"content": [{"type": "tool_result", "content": "List"}]}})
        self.assertIsNone(self.ask())
        self.write(typed(60), {"type": "attachment", "timestamp": iso(3), "attachment": {
            "type": "queued_command", "prompt": "and the PR?", "origin": {"kind": "human"}}})
        self.assertIsNone(self.ask())
        self.write(typed(60), {"type": "user", "timestamp": iso(3), "message": {
            "content": "<command-name>/context</command-name>"}})
        self.assertIsNone(self.ask())

    def test_cron_fired_command_is_not_presence_but_a_button_is(self):
        self.write(typed(90), {"type": "system", "subtype": "scheduled_task_fire", "timestamp": iso(2),
                    "prompt": "/orca-fleet:conduct status"}, {"type": "file-history-snapshot"},
                   {"type": "user", "timestamp": iso(2), "message": {
                       "content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}})
        self.assertIn("90 minutes ago", self.ask())
        self.write(typed(90), {"type": "user", "timestamp": iso(2), "turnOrigin": "scheduled",
                               "scheduledFireId": "f1", "message": {"content": "check the inbox"}})
        self.assertIn("90 minutes ago", self.ask())
        self.write(typed(90), {"type": "user", "timestamp": iso(2), "origin": {
            "kind": "plugin", "name": "buttons", "asUser": True}, "message": {"content": "Status?"}})
        self.assertIsNone(self.ask())

    def test_rule_required_opens_either_way(self):
        self.write(typed(90), peer(1))
        self.assertIsNone(self.ask(box("Rule-required: merge #1234. Context: x. Why asking: y. Merge?")))
        self.assertIsNone(self.ask(box("Rule-required: email the reporter. Context: x. Why: y. Send?")))
        self.assertIsNotNone(self.ask(box("Rule-required: merge. Context: x. Why asking: y. Merge?")))
        self.assertIsNotNone(self.ask(box("Rule-required: something. Context: x. Why: y.")))

    def test_no_default_still_needs_presence_and_says_so(self):
        self.write(typed(90))
        r = self.ask(box("No default: it deletes data. Context: x. Why asking: y. Delete?"))
        self.assertIn("never built on", r)
        self.write(typed(1))
        self.assertIsNone(self.ask(box("No default: it deletes data. Context: x. Why asking: y. Delete?")))

    def test_fails_open(self):
        self.assertIsNone(self.ask())  # no transcript file
        self.tx.write_text("")
        self.assertIsNone(self.ask())  # empty transcript
        self.write({"type": "user", "message": {"content": "hi"}})
        self.assertIsNone(self.ask())  # no timestamp on their input
        self.assertIsNone(pr.on_box({"cwd": str(self.root), "tool_input": box()}))  # no transcript path

    def test_no_input_of_theirs_is_refused(self):
        self.write(peer(50), turn_end(49), peer(2))
        self.assertIn("no input from them", self.ask())

    def test_project_without_the_key_is_untouched(self):
        self.write(typed(90))
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps({"rules": "rules.md"}))
        self.assertIsNone(self.ask())
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        self.assertIsNone(self.ask(cwd=other))

    def test_only_fleet_roles(self):
        self.write(typed(90))
        for role, refused in (("checker", True), ("orchestrator", True), ("admiral", True), ("solo", False), (None, False)):
            with mock.patch.object(pr, "_role", lambda sid, r=role: r):
                self.assertEqual(self.ask() is not None, refused, role)

    def test_hook_main_exit_codes(self):
        self.write(typed(1))
        data = json.dumps({"session_id": "s1", "cwd": str(self.root), "transcript_path": str(self.tx),
                           "tool_input": box()})
        with mock.patch.object(sys, "stdin", io.StringIO(data)), mock.patch.object(sys, "argv", ["presence.py"]), \
                mock.patch.object(pr.time, "time", lambda: NOW):
            self.assertEqual(pr.main(), 0)
        self.write(typed(30))
        with mock.patch.object(sys, "stdin", io.StringIO(data)), mock.patch.object(sys, "argv", ["presence.py"]), \
                mock.patch.object(pr.time, "time", lambda: NOW), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(pr.main(), 2)
        with mock.patch.object(sys, "stdin", io.StringIO("not json")), mock.patch.object(sys, "argv", ["presence.py"]), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(pr.main(), 0)


if __name__ == "__main__":
    unittest.main()
