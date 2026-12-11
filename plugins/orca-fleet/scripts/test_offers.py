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
        self.assertEqual(offers.find_offers("I will reply to the reviewer and send the fix. Say that to the owner and they will see. "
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

    def test_contractions_do_not_enter_the_key(self):
        st = "## Waiting on their yes\n- go: build the tag panel now | resumes: prototype\n"
        self.assertEqual(offers.unrecorded("Reply go and I'll build the tag panel now.", st), [])

    def test_wrong_row_does_not_record(self):
        st = ("## Waiting on their yes\n- yes to merge PR #13 | resumes: merge 13\n"
              "- keep the old banner | resumes: banner\n- yesterday: delete the imported test rows | owner: reviewer\n")
        for reply in ("Reply yes to merge PR #12.", "Reply yes to keep it that way.",
                      "Reply yes to delete the 40 imported deals."):
            self.assertEqual(len(offers.unrecorded(reply, st)), 1, reply)

    def test_quoted_word_or_tail_and_key_forms(self):
        self.assertEqual(len(offers.find_offers('Reply "yes" to build the panel.')), 1)
        self.assertEqual(len(offers.find_offers("Reply yes if you want it added to the guide.")), 1)
        self.assertEqual(len(offers.find_offers("Reply yes for the lane to undo the rename.")), 1)
        st = ("## Waiting on their yes\n* yes to all four (resumes: recs)\n"
              "- build the tag panel now\n  **owner:** lane 3\n")
        self.assertEqual(offers.unrecorded("Reply **yes to all four**, or say which to change.", st), [])
        self.assertEqual(offers.unrecorded("Reply yes to build the tag panel now.", st), [])

    SAVED = "## Waiting on their yes\n- {}Reply **yes to the release merge hold** whenever you like | what: hold merges | {}\n"

    def test_reworded_repeat_with_the_same_bold_phrase_is_recorded(self):
        for done in ("", "DONE 23:52 their yes. "):
            st = self.SAVED.format(done, "resumes: merge hold")
            for reply in ("Reply **yes to the release merge hold** and it will include the 60-minute cap.",
                          "Reply **Yes to the release merge-hold** for a quieter afternoon.",
                          "Still open. Say **yes to the `release` merge hold** if you want every lane to pause."):
                self.assertEqual(len(offers.find_offers(reply)), 1, reply)
                self.assertEqual(offers.unrecorded(reply, st), [], reply)

    def test_new_bold_phrase_still_blocks(self):
        st = self.SAVED.format("", "resumes: merge hold")
        for reply in ("Reply **yes to the weekend merge hold** and I start it.",
                      "Reply **yes to the release merge holder** and I start it.",
                      "Reply **yes to the release merge hold and the deploy freeze** for both.",
                      "Reply **no to the release merge hold** and I drop it.",
                      "Reply **yes to the release merge hold** and I merge #12."):
            self.assertEqual(len(offers.unrecorded(reply, st)), 1, reply)
        both = "Reply **yes to the release merge hold** to start. Reply **yes to the seat tidy up** and I close them."
        self.assertEqual([o["phrase"][3] for o in offers.unrecorded(both, st)], ["seat"])

    def test_a_longer_saved_phrase_does_not_cover_a_shorter_new_one(self):
        for saved, new in (("run the release dry run", "run the release"), ("the release merge hold", "the release merge"),
                           ("delete the test rows report", "delete the test rows")):
            for row in (f"- **yes to {saved}** | resumes: h", f"- DONE yes to {saved} | resumes: h",
                        f"- Reply yes to {saved} and I start. | resumes: h", f"- yes to {new}\n  {saved} | resumes: h"):
                self.assertEqual(len(offers.unrecorded(f"Reply **yes to {new}** and I do it.",
                                                       "## Waiting on their yes\n" + row + "\n")), 1, (row, new))

    def test_a_phrase_counts_bold_quoted_or_ending_a_field(self):
        for row in ("Reply **yes to the\n  tag panel** and I start | resumes: x", "DONE their 'yes to the tag panel' | resumes: x",
                    'DONE "Yes to the tag panel" at 10:00 | resumes: x', "Reply yes to the tag panel. | resumes: x",
                    "yes to the tag panel\n  **owner:** lane 3"):
            self.assertEqual(offers.unrecorded("Reply **yes to the tag panel** when ready.", f"## Waiting on their yes\n- {row}\n"), [], row)

    def test_ids_are_whole_ids(self):
        st = "## Waiting on their yes\n- **yes to merge when green** PR 31 | lane 733 | AB-31 | asked 10 Dec 12:05, 44 | resumes: h\n"
        for tail in ("merge #12", "merge PR #12", "merge PRs 31 and 44", "close lanes 733 and 764", "fix AB-12", "merge PR 733 and #44"):
            self.assertEqual(len(offers.unrecorded(f"Reply **yes to merge when green** and I {tail}.", st)), 1, tail)
        for tail in ("merge #31", "merge PR 31 within 60 minutes", "wait for lane 733", "fix AB-31", "check the M4 on UTF-8"):
            self.assertEqual(offers.unrecorded(f"Reply **yes to merge when green** and I {tail}.", st), [], tail)

    def test_bold_phrase_row_needs_a_key_a_waiting_heading_and_one_field(self):
        reply = "Reply **yes to the release merge hold** and I start it."
        self.assertEqual(len(offers.unrecorded(reply, self.SAVED.format("", "asked 10:00"))), 1)
        self.assertEqual(len(offers.unrecorded(reply, "## Decisions\n- yes to the release merge hold | resumes: x\n")), 1)
        self.assertEqual(len(offers.unrecorded(reply, "## Waiting on their yes\n- yes to the release | merge hold | resumes: x\n")), 1)

    def test_bold_phrase_with_a_number_or_dot(self):
        st = "## Waiting on their yes\n- yes to merge #12 (tool 0.5.8) | resumes: merge\n"
        self.assertEqual(offers.unrecorded("Reply **yes to merge #12 (tool 0.5.8)** and I will.", st), [])
        self.assertEqual(len(offers.unrecorded("Reply **yes to merge #1** and I will.", st)), 1)
        self.assertEqual(len(offers.unrecorded("Reply **yes to merge #13 (tool 0.5.8)** and I will.", st)), 1)

    def test_no_bold_or_a_general_phrase_falls_back_to_the_sentence(self):
        st = "## Waiting on their yes\n- yes to rename the status column | resumes: rename\n- yes to go | owner: x\n"
        for reply in ("Reply yes to rename the status column.", "Reply **yes** to rename the status column."):
            self.assertIsNone(offers.find_offers(reply)[0]["phrase"])
            self.assertEqual(offers.unrecorded(reply, st), [], reply)
        for reply in ("Reply **yes** to delete the status rows.", "Reply yes to delete the status rows.",
                      "Reply **yes to it** and I delete the status rows.", "Reply **yes to go** and I delete the rows."):
            self.assertIsNone(offers.find_offers(reply)[0]["phrase"], reply)
            self.assertEqual(len(offers.unrecorded(reply, st)), 1, reply)

    def test_prose_is_not_a_key(self):
        st = "## Waiting on their yes\n- yes to rename the column, then go to: lunch\n"
        self.assertEqual(len(offers.unrecorded("Reply yes to rename the column.", st)), 1)

    def test_state_block_rows_are_not_offers(self):
        self.assertEqual(offers.find_offers("- Reply yes to move rows to x (no resumes: key yet)"), [])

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
        miss2, _ = offers.audit_turns(ts, STATE + "- 7 Dec | yes: ship the tag panel today | answered\n")
        self.assertEqual(miss2, [], "an answered offer moved to Decisions, with no key, counts")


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

    def test_passing_stops_write_nothing(self):
        self.assertIsNone(self.stop("Merged, nothing to ask."))
        self.assertFalse(stop_checks._budget_path("abc").exists())

    def test_recorded_offer_and_no_offer_pass(self):
        self.assertIsNone(self.stop("Reply yes to merge #12 when CI is green."))
        self.assertIsNone(self.stop("Merged, nothing to ask."))

    def test_reworded_repeat_passes_the_stop_and_a_new_phrase_blocks(self):
        self.state.write_text(STATE.replace("## Decisions", "- **yes to the tag panel** | DONE | resumes: panel\n## Decisions"))
        self.assertIsNone(self.stop("Reply **yes to the tag panel** whenever it suits."))
        self.assertIn("bold yes phrase", self.stop("Reply **yes to the tag filter** whenever it suits, or to keep it."))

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
