#!/usr/bin/env python3
"""Tests for live_claim.py and its place in stop_checks.py."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_claim as lc  # noqa: E402
import stop_checks  # noqa: E402


class Triggers(unittest.TestCase):
    def test_not_live_claims_trigger(self):
        for t in ("IT-14 is not live.",
                  "The fix isn't live yet, so saving still fails.",
                  "That change is not yet released to production.",
                  "IT-14 isn't on production yet.",
                  "The arrival-rule move hasn't been built.",
                  "Saving an automation is still refused with the old banner.",
                  "It is not on production."):
            self.assertTrue(lc.triggers(t), t)

    def test_checked_line_passes(self):
        reply = ("IT-14 is not live.\n\nChecked: merged PRs naming IT-14 (#5129) compared with the production ref "
                 "(not an ancestor); searched the production ref for the old banner text (found).")
        self.assertEqual(lc.triggers(reply), [])

    def test_not_checked_opener_passes(self):
        reply = "Not checked live, from notes/items.md:80. IT-14 is not live by its row."
        self.assertEqual(lc.triggers(reply), [])
        self.assertEqual(lc.triggers("\n\n**Not checked live**, from the log row: it isn't live."), [])

    def test_opener_must_be_first(self):
        self.assertTrue(lc.triggers("IT-14 is not live. Not checked live, from notes/items.md:80."))

    def test_code_quotes_and_quote_lines_ignored(self):
        self.assertEqual(lc.triggers("Done.\n```\nerror: not live\n```"), [])
        self.assertEqual(lc.triggers("> IT-14 is not live\nThanks, noted."), [])
        self.assertEqual(lc.triggers('He wrote "the change is not live on my screen yet" this morning.'), [])

    def test_ordinary_replies_pass(self):
        for t in ("We have not built a dashboard for that.", "It is not live data.", "The talk was not live-streamed.",
                  "The e2e shard still fails on main, rerunning.", "Lock not released yet, waiting.","Merged #5129 as ab12cd3; it reaches staging with the sync.",
                  "IT-14 is live: #5129 is an ancestor of the production ref.",
                  "The release went out at 17:00 and the board is live for the team."):
            self.assertEqual(lc.triggers(t), [], t)


class StopWiring(unittest.TestCase):
    def run_stop(self, reply, record):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(stop_checks, "BUDGET_DIR", Path(d)), \
                mock.patch.object(stop_checks, "_record", return_value=record), \
                mock.patch.object(stop_checks, "CHECKS", (("not live", stop_checks.check_not_live),)):
            return stop_checks.run({"session_id": "s1", "last_assistant_message": reply})

    def test_in_checks(self):
        self.assertIn("not live", [n for n, _ in stop_checks.CHECKS])

    def test_orchestrator_blocked_then_passes(self):
        rec = {"name": "Orchestrator #3", "role": "orchestrator", "stateFile": "/tmp/x.md"}
        out = self.run_stop("IT-14 is not live.", rec)
        self.assertIn("Not-live claim without a live check", out or "")
        self.assertIsNone(self.run_stop("IT-14 is not live.\nChecked: #5129 vs the production ref; searched it.", rec))
        self.assertIsNone(self.run_stop("Not checked live, from items.md:80. IT-14 is not live.", rec))

    def test_state_answer_can_carry_the_line_after_its_first_block(self):
        rec = {"name": "Orchestrator #3", "role": "orchestrator", "stateFile": "/tmp/x.md"}
        self.assertIsNone(self.run_stop("**Waiting on you**\nNothing.\n\nNot checked live, from items.md:80.\n"
                                        "- IT-14 is not live.", rec))

    def test_lanes_and_checkers_skipped(self):
        for role in ("lane", "checker"):
            self.assertIsNone(self.run_stop("IT-14 is not live.", {"role": role, "stateFile": "/tmp/x.md"}))

    def test_session_without_record_skipped(self):
        self.assertIsNone(self.run_stop("IT-14 is not live.", {}))


if __name__ == "__main__":
    unittest.main()
