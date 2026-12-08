#!/usr/bin/env python3
"""Tests for waiting_list.py and its place in stop_checks."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stop_checks  # noqa: E402
import state_answer  # noqa: E402
import waiting_list as wl  # noqa: E402

STATE = """# State: Orchestrator alpha #3

## Waiting on their yes
- Merge yes for PR #41, head abc1234 | resumes: item 41
- Reply yes to rename the board column | resumes: board rename

## Work in flight (newest first)
- Release dry run for item 52 | to: Orchestrator beta #2
- Importer fix for item 60 | owner: Orchestrator gamma #5
"""


class Bullets(unittest.TestCase):
    def test_reads_lists_after_the_header_only(self):
        r = "Done.\n\n**Still open for you:**\n- Merge yes for PR #41\n- Importer fix for item 60\n\nOther:\n- x"
        self.assertEqual(wl.waiting_bullets(r), ["Merge yes for PR #41", "Importer fix for item 60"])

    def test_phrase_in_prose_is_not_a_header(self):
        self.assertEqual(wl.waiting_bullets("This step needs you to read the brief. Done today:\n\n- shipped #95"), [])

    def test_header_forms(self):
        for h in ("**Waiting on you:** two decisions before part 2:", "Waiting on you (2):",
                  "What's still waiting on you (one line each):", "Three things still need you:",
                  "Waiting on you, in order:", "Still waiting on you here:", "Waiting on you to do:",
                  "I'm still waiting on you for:", "What's waiting on you is unchanged:",
                  "Nothing else is new. These are waiting on you:"):
            self.assertEqual(wl.waiting_bullets(h + "\n- Approve the logo"), ["Approve the logo"], h)
        for h in ("Nothing needs you this round:", "Lane 7 is building; none needs you now:",
                  "Nothing is waiting on you."):
            self.assertEqual(wl.waiting_bullets(h + "\n- Approve the logo"), [], h)

    def test_fenced_and_quoted_lists_are_not_read(self):
        self.assertEqual(wl.waiting_bullets("```\nWaiting on you\n- a b c d\n```"), [])


class Problems(unittest.TestCase):
    def test_own_resumes_row_passes(self):
        r = "Waiting on you:\n- Merge yes for PR #41, head abc1234\n- Reply yes to rename the board column"
        self.assertEqual(wl.problems(r, STATE), [])

    def test_other_fleets_item_blocks(self):
        bad = wl.problems("Also needs you:\n- Importer fix for item 60", STATE)
        self.assertEqual(len(bad), 1)
        self.assertIn("not a wait of this session", bad[0][1])
        self.assertTrue(wl.problems("Waiting on you:\n- Release dry run for item 52", STATE))

    def test_unknown_item_and_wrong_number_block(self):
        self.assertTrue(wl.problems("Waiting on you:\n- Approve the new logo", STATE))
        self.assertTrue(wl.problems("Waiting on you:\n- Merge yes for PR #42", STATE))

    def test_reworded_own_bullet_and_person_owned_row_pass(self):
        self.assertEqual(wl.problems("Waiting on you:\n- **Board column rename:** reply yes", STATE), [])
        st = STATE + "\n## Waiting on their yes\n- Test the date face on demo | owner: Pat | resumes: A12\n"
        r = "Waiting on you:\n- Test the date face on demo"
        self.assertEqual(wl.problems(r, st, people={"pat"}), [])
        self.assertTrue(wl.problems(r, st))

    def test_nothing_and_no_list_pass(self):
        self.assertEqual(wl.problems("**Waiting on you**: Nothing is waiting on this session.", STATE), [])
        self.assertEqual(wl.problems("Waiting on you:\n- Nothing is waiting on this session", STATE), [])
        self.assertEqual(wl.problems("All merged, carrying on.", STATE), [])

    def test_state_answer_output_passes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "s.md")
            p.write_text(STATE)
            text, _ = state_answer.answer(p)
        self.assertEqual(wl.problems(text, STATE), [])


class InStopChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        state = Path(self.tmp.name, "state.md")
        state.write_text(STATE)
        self.rec = {"role": "orchestrator", "name": "Orchestrator alpha #3", "stateFile": str(state)}
        self.patches = [mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name, "budget")),
                        mock.patch.object(stop_checks, "_record", lambda sid: self.rec),
                        mock.patch.object(stop_checks, "check_state", lambda d, c: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def run_stop(self, reply):
        return stop_checks.run({"session_id": "abc", "last_assistant_message": reply})

    def test_checked_without_a_state_question(self):
        reason = self.run_stop("PR merged.\n\nStill open for you:\n- Importer fix for item 60")
        self.assertIn("Stop check waiting list", reason)
        self.assertIsNone(self.run_stop("PR merged.\n\nStill open for you:\n- Merge yes for PR #41"))

    def test_admiral_lane_and_checker_skipped(self):
        for role in ("admiral", "lane", "checker"):
            self.rec["role"] = role
            self.assertIsNone(self.run_stop("Waiting on you:\n- Importer fix for item 60"), role)


if __name__ == "__main__":
    unittest.main()
