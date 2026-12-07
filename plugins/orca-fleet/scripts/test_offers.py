#!/usr/bin/env python3
"""Tests for offers.py, stop_checks.py and the offers part of state_audit."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import offers  # noqa: E402
import stop_checks  # noqa: E402
import transcript  # noqa: E402

STATE = """# State
## Waiting on their yes
- Reply yes to merge #12 when CI is green | PR 12 | asked 10:00 | resumes: merge 12
- Reply yes to send the draft to the reviewer | draft.md | asked 10:05
## Decisions
- 7 Dec | keep the old banner | their words
"""


class Find(unittest.TestCase):
    def test_finds_reply_and_say_offers(self):
        got = offers.find_offers("Done. Reply yes to restart the worker for that check. Say go and I'll log it.")
        self.assertEqual([o["word"] for o in got], ["yes", "go"])
        self.assertEqual(got[0]["key"][:3], ["restart", "worker", "check"])

    def test_reply_to_someone_is_not_an_offer(self):
        self.assertEqual(offers.find_offers("I will reply to Louise and send the fix. Say that to Ryan and he will see. "
                                             "The reply has to name the file. Reply go back to Replied until fixed."), [])

    def test_skips_fences_quotes_and_quoted_text(self):
        reply = ('The lane wrote "Reply yes to publish the deck" in its report.\n'
                 "> Reply yes to delete the rows\n"
                 "```\nReply yes to send the email\n```\n")
        self.assertEqual(offers.find_offers(reply), [])

    def test_recorded_needs_a_keyed_row(self):
        self.assertEqual(offers.unrecorded("Reply yes to merge #12 when CI is green.", STATE), [])
        miss = offers.unrecorded("Reply yes to send the draft to the reviewer.", STATE)
        self.assertEqual(len(miss), 1, "the draft row has no resumes:/to:/owner: key")
        self.assertEqual(len(offers.unrecorded("Reply yes to rename the column.", STATE)), 1)

    def test_word_and_half_the_key_also_records(self):
        st = "## Waiting on their yes\n- go: build the tag panel prototype | resumes: prototype\n"
        self.assertEqual(offers.unrecorded("Reply go and I'll build the tag panel now.", st), [])

    def test_why_build(self):
        t = {"prompt": "why we need the tiers button?", "tools": ["Read", "Edit"], "commands": []}
        self.assertTrue(offers.built_after_why(t))
        t2 = {"prompt": "why we need the tiers button?", "tools": ["Read", "Bash"], "commands": ["git status"]}
        self.assertFalse(offers.built_after_why(t2))
        t3 = {"prompt": "why did you skip it?", "tools": ["Edit"], "commands": []}
        self.assertFalse(offers.built_after_why(t3), "a question about the session, not the product")


def line(**kw):
    return json.dumps(kw)


LINES = [
    line(type="user", sessionId="s1", timestamp="2026-12-07T10:00:00Z", uuid="u1", origin={"kind": "human"},
         message={"content": "why don't we show the tags?"}),
    line(type="assistant", sessionId="s1", timestamp="2026-12-07T10:00:05Z",
         message={"content": [{"type": "tool_use", "name": "Edit", "input": {}}]}),
    line(type="user", sessionId="s1", timestamp="2026-12-07T10:00:06Z",
         message={"content": [{"type": "tool_result", "content": "ok"}]}),
    line(type="assistant", sessionId="s1", timestamp="2026-12-07T10:00:09Z",
         message={"content": [{"type": "text", "text": "Changed it. Reply yes to ship the tag panel today."}]}),
    line(type="user", sessionId="s1", timestamp="2026-12-07T10:05:00Z", uuid="u2", origin={"kind": "human"},
         message={"content": "status"}),
    line(type="assistant", sessionId="s1", timestamp="2026-12-07T10:05:03Z",
         message={"content": [{"type": "text", "text": "All quiet."}]}),
]


class Turns(unittest.TestCase):
    def test_turns_and_audit(self):
        ts = transcript.turns_from_lines(LINES, "s1")
        self.assertEqual(len(ts), 2)
        self.assertEqual(ts[0]["tools"], ["Edit"])
        self.assertIn("Reply yes to ship", ts[0]["final"])
        miss, why = offers.audit_turns(ts, STATE)
        self.assertEqual(len(miss), 1)
        self.assertEqual(len(why), 1)
        miss2, _ = offers.audit_turns(ts, STATE + "- Reply yes to ship the tag panel today | resumes: ship\n")
        self.assertEqual(miss2, [], "a recorded offer in any section counts once answered")


class Stop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name, "state.md")
        self.state.write_text(STATE)
        self.p = mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name, "budget"))
        self.p.start()
        self.rec = {"role": "orchestrator", "name": "Orchestrator x #1", "stateFile": str(self.state)}
        self.r = mock.patch.object(stop_checks, "_record", lambda sid: self.rec)
        self.r.start()
        self.s = mock.patch.object(stop_checks, "check_state", lambda d, c: None)
        self.s.start()
        stop_checks.CHECKS = (("state", stop_checks.check_state), ("offers", stop_checks.check_offers))

    def tearDown(self):
        self.p.stop(), self.r.stop(), self.s.stop()
        self.tmp.cleanup()

    def stop(self, reply, active=False):
        return stop_checks.run({"session_id": "abc", "last_assistant_message": reply, "stop_hook_active": active})

    def test_blocks_unrecorded_offer_then_gives_up_after_budget(self):
        r1 = self.stop("Reply yes to rename the column now.")
        self.assertIn("Offer not recorded", r1)
        self.assertIn("block 1 of 2", r1)
        self.assertIn("block 2 of 2", self.stop("Reply yes to rename the column now.", active=True))
        self.assertIsNone(self.stop("Reply yes to rename the column now.", active=True))
        self.assertIn("block 1 of 2", self.stop("Reply yes to rename the column now."), "a new stop resets")

    def test_recorded_offer_and_no_offer_pass(self):
        self.assertIsNone(self.stop("Reply yes to merge #12 when CI is green."))
        self.assertIsNone(self.stop("Merged, nothing to ask."))

    def test_lanes_checkers_and_unregistered_pass(self):
        for rec in ({"role": "lane", "stateFile": str(self.state)}, {"name": "Checker H #2", "stateFile": str(self.state)},
                    {}, {"role": "orchestrator"}):
            self.rec = rec
            self.assertIsNone(self.stop("Reply yes to rename the column now."), rec)

    def test_a_crashing_check_fails_open(self):
        stop_checks.CHECKS = (("boom", lambda d, c: 1 / 0),)
        self.assertIsNone(self.stop("Reply yes to rename the column now."))


if __name__ == "__main__":
    unittest.main()
