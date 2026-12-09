#!/usr/bin/env python3
"""Tests for system_first.py and its place in stop_checks.py."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stop_checks  # noqa: E402
import system_first as sf  # noqa: E402


class Triggers(unittest.TestCase):
    def test_handoff_with_setup_noun(self):
        self.assertTrue(sf.triggers("You'll need to create a test account for the checker on staging."))
        self.assertTrue(sf.triggers("Please open the second browser profile and sign in once."))
        self.assertTrue(sf.triggers("Can you add the role to that user?"))

    def test_guard_denial(self):
        self.assertTrue(sf.triggers("The checker's permission check refused to add it."))
        self.assertTrue(sf.triggers("It was blocked by the classifier."))

    def test_incident_shapes(self):
        for t in ("Checker I created the role, but its own safety check blocked sending the invite that creates the account.",
                  "To finish it, type allow in the Checker I window, or add the person yourself in the admin console.",
                  "Go to the admin console and create the checker account.",
                  "Create the test account in the admin page, then tell me done.",
                  "You'd need to add the env var in the dashboard.",
                  "This needs you to create a mailbox.",
                  "The classifier said no, so I sent it to another checker."):
            self.assertTrue(sf.triggers(t), t)
        self.assertTrue(sf.triggers("Add the price column on staging (or say allow in the checker's window).", box=True))

    def test_questions_and_box_options_are_not_handoffs(self):
        for t in ("Please confirm which role the new page should use.", "Could you tell me which column holds the price?",
                  "Please run /mcp and sign in to the connector again."):
            self.assertEqual(sf.triggers(t), [], t)
        self.assertEqual(sf.triggers("Invite both new users.", box=True), [], "an option is this session's own action")

    def test_label_inside_code_or_quotes_does_not_count(self):
        t = "You'll need to create a test account.\n```\nTooling: none\n```\n"
        self.assertTrue(sf.triggers(t))

    def test_plain_you_can_is_not_a_handoff(self):
        for t in ("You can search the T column in the table.", "You have five accounts on this machine.",
                  "The colour you pick tints that column's header so you can spot it."):
            self.assertEqual(sf.triggers(t), [], t)

    def test_exempt_steps(self):
        for t in ("Please paste the secret key into the env var field and click Save.",
                  "You need to reply yes to merge, then the release runs.",
                  "Please sign in with two-factor on that account.",
                  "You'll need to run `! gh auth login` to sign in."):
            self.assertEqual(sf.triggers(t), [], t)

    def test_labels_pass(self):
        base = "You'll need to create a test account for the checker.\n"
        for line in ("Tooling: Lane 7 builds the seed script (PR #40).",
                     "Why not the tooling: the vendor has no API for accounts.",
                     "Rule-required: only the owner may grant admin roles."):
            self.assertEqual(sf.triggers(base + line), [], line)

    def test_code_quotes_and_quoted_text_skipped(self):
        t = ('```\nyou need to create the account\n```\n> please add the role\n'
             'The lane wrote "you need to create the account on staging" in its note.')
        self.assertEqual(sf.triggers(t), [])

    def test_box_text_reads_options_and_previews(self):
        box = {"questions": [{"question": "How should we get the account?", "options": [
            {"label": "Extend", "description": "a lane adds it"},
            {"label": "By hand", "description": "x", "preview": "Please create the account in the admin page."}]}]}
        self.assertTrue(sf.triggers(sf.box_text(box)))


class InStop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        state = Path(self.tmp.name, "s.md")
        state.write_text("## Waiting on their yes\n")
        self.patches = [mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name, "b")),
                        mock.patch.object(stop_checks, "_record", lambda sid: {"role": "orchestrator", "stateFile": str(state)}),
                        mock.patch.object(stop_checks, "check_state", lambda d, c: None),
                        mock.patch.object(sf, "_tooling", lambda cwd: None)]
        for p in self.patches:
            p.start()
        stop_checks.CHECKS = (("state", stop_checks.check_state), ("offers", stop_checks.check_offers),
                              ("system first", stop_checks.check_system_first))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_blocks_then_shares_the_budget(self):
        run = lambda active: stop_checks.run({"session_id": "x", "stop_hook_active": active,
                                              "last_assistant_message": "Can you add the role to the test user?"})
        r = run(False)
        self.assertIn("System first", r)
        self.assertIn("name the lane", r)
        self.assertIn("block 1 of 2", r)
        self.assertIn("block 2 of 2", run(True))
        self.assertIsNone(run(True))

    def test_box_hook_for_lanes_is_silent(self):
        with mock.patch("session_record.load", lambda sid: {"role": "lane", "stateFile": "x"}):
            self.assertIsNone(sf.on_box({"session_id": "x", "tool_input": {"questions": [
                {"question": "Can you add the role?", "options": []}]}}))


class Tooling(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".claude").mkdir()
        (self.root / "tools").mkdir()
        (self.root / "tools" / "seed.sh").write_text("#!/bin/sh\n")
        self.other = self.root / "elsewhere" / "seed-accounts.mts"
        self.other.parent.mkdir()
        self.other.write_text("")
        self.p = mock.patch("session_record.project_root", lambda cwd: self.root)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def cfg(self, val):
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps({"checkers": {"setupTooling": val}}))

    def test_string_path(self):
        self.cfg("tools/seed.sh")
        self.assertEqual(sf._tooling("."), "tools/seed.sh")
        self.cfg("tools/missing.sh")
        self.assertIsNone(sf._tooling("."))

    def test_map_with_absolute_and_missing_entries(self):
        self.cfg({"demoCheckerAccounts": str(self.other), "notYet": "tools/missing.sh"})
        self.assertEqual(sf._tooling("."), f"demoCheckerAccounts ({self.other})")

    def test_bad_shapes_read_as_none(self):
        for val in ([1, 2], 5, {"a": 3}):
            self.cfg(val)
            self.assertIsNone(sf._tooling("."), val)


if __name__ == "__main__":
    unittest.main()
