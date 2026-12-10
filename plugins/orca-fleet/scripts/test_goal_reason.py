#!/usr/bin/env python3
"""Tests for goal_reason.py (the goal and reason first check on question boxes)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import goal_reason as gr  # noqa: E402

GOOD = "Goal: the sales team uses the new screen on Monday. Reason: staff cannot see it today. Action: merge #123, approve?"
BARE = "Merge #123 now?"


def box(*questions):
    return {"questions": [{"question": q, "header": "Merge", "options": [], "multiSelect": False} for q in questions]}


class Missing(unittest.TestCase):
    def test_labelled_and_sentence_forms_pass(self):
        self.assertEqual(gr.missing(GOOD), [])
        self.assertEqual(gr.missing("The goal is a working new screen on Monday; merge #123 now, because staff cannot see it?"), [])

    def test_bare_action_misses_both(self):
        self.assertEqual(gr.missing(BARE), ["goal", "reason"])
        self.assertEqual(gr.missing("Goal: the new screen on Monday. Merge #123?"), ["reason"])
        self.assertEqual(gr.missing("Merge #123, because staff cannot see it?"), ["goal"])
        self.assertEqual(gr.missing("Goal: the new screen on Monday. Why: staff cannot see it. Merge #123?"), [])

    def test_only_the_question_text_counts(self):
        tool_input = box(BARE)
        tool_input["questions"][0]["options"] = [{"label": "Yes", "description": "Goal: x. Reason: y.", "preview": "Goal: x. Reason: y."}]
        self.assertEqual(len(gr.box_misses(tool_input)), 1)

    def test_each_question_is_checked(self):
        self.assertEqual([m[0] for m in gr.box_misses(box(GOOD, BARE))], [BARE])

    def test_cli(self):
        self.assertEqual(gr.main(["--text", GOOD]), 0)
        self.assertEqual(gr.main(["--text", BARE]), 1)


class Hook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(gr, "BOX_DIR", Path(self.tmp.name)),
                        mock.patch("session_record.load", lambda sid: {"role": "orchestrator", "stateFile": "x"})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_refuses_twice_then_lets_through(self):
        data = {"session_id": "s1", "tool_input": box(BARE)}
        r = gr.on_box(data)
        self.assertIn("goal and reason first", r)
        self.assertIn("Example:", r)
        self.assertIsNotNone(gr.on_box(data))
        self.assertIsNone(gr.on_box(data))

    def test_good_box_passes_and_spends_nothing(self):
        self.assertIsNone(gr.on_box({"session_id": "s2", "tool_input": box(GOOD)}))
        self.assertEqual(gr._box_count("s2"), 0)

    def test_lanes_and_sessions_without_state_are_silent(self):
        with mock.patch("session_record.load", lambda sid: {"role": "lane", "stateFile": "x"}):
            self.assertIsNone(gr.on_box({"session_id": "s3", "tool_input": box(BARE)}))
        with mock.patch("session_record.load", lambda sid: {"role": "orchestrator"}):
            self.assertIsNone(gr.on_box({"session_id": "s4", "tool_input": box(BARE)}))
        self.assertIsNone(gr.on_box({"tool_input": box(BARE)}))


if __name__ == "__main__":
    unittest.main()
