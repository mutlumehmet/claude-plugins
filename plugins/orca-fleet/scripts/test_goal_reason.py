#!/usr/bin/env python3
"""Tests for goal_reason.py (the five parts check on question boxes)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import goal_reason as gr  # noqa: E402

FULL = ("Context: the sales team needs the new screen by Monday. Why asking: two layouts fit. "
        "Concept: a layout is how the screen is arranged. Suggestion: the list layout. Blocks: nothing, "
        "building on the suggestion. Which layout?")
TWO = "Context: the new screen for Monday is built. Why asking: two layouts fit. Which layout?"
PREVIEW = "Concept: a layout is how the screen is arranged. Suggestion: the list, it scans faster. Blocks: the demo."
OLD = "Goal: the sales team uses the new screen on Monday. Reason: staff cannot see it today. Action: merge #123, approve?"
BARE = "Merge #123 now?"


def q(text, options=None):
    return {"question": text, "header": "Layout", "options": options or [], "multiSelect": False}


def box(*questions):
    return {"questions": [x if isinstance(x, dict) else q(x) for x in questions]}


def opts(*labels, preview=""):
    return [{"label": l, "description": "d", "preview": preview if i == 0 else ""} for i, l in enumerate(labels)]


class Missing(unittest.TestCase):
    def test_full_text_passes(self):
        self.assertEqual(gr.missing(FULL), [])

    def test_three_parts_may_sit_in_the_preview(self):
        self.assertEqual(gr.missing(TWO, PREVIEW), [])
        self.assertEqual(gr.missing(TWO), ["concept", "suggestion", "blocks"])

    def test_context_and_why_must_be_in_the_question(self):
        self.assertEqual(gr.missing("Which layout?", "Context: x. Why asking: y. " + PREVIEW), ["context", "why asking"])

    def test_goal_and_reason_still_count_as_labels(self):
        self.assertEqual(gr.missing(OLD, yes_no=True), [])
        self.assertEqual(gr.missing("The goal is a working screen; merge #123, because staff cannot see it?", yes_no=True), [])

    def test_plain_yes_no_needs_two_parts(self):
        self.assertEqual(gr.missing(BARE, yes_no=True), ["context", "why asking"])
        self.assertEqual(gr.missing("Goal: the new screen on Monday. Merge #123?", yes_no=True), ["why asking"])

    def test_recommended_option_preview_is_read(self):
        question = q(TWO, [{"label": "Grid", "preview": ""}, {"label": "List (Recommended)", "preview": PREVIEW}])
        self.assertEqual(gr.box_misses(box(question)), [])
        question = q(TWO, opts("List", "Grid", preview=PREVIEW))
        self.assertEqual(gr.box_misses(box(question)), [])
        question = q(TWO, [{"label": "List"}, {"label": "Grid", "preview": PREVIEW}])
        self.assertEqual(len(gr.box_misses(box(question))), 1)

    def test_yes_no_detection(self):
        self.assertTrue(gr.is_yes_no(q("Context: x. Why asking: y. Reply yes to merge #12?")))
        self.assertTrue(gr.is_yes_no(q("Rule-required: merge #12. Context: x. Why: y.")))
        self.assertTrue(gr.is_yes_no(q("Context: x. Why: y. Merge #12?",
                                       opts("Merge #12 yourself when every check passes", "Wait for my yes"))))
        self.assertTrue(gr.is_yes_no(q("x", opts("Yes, send it", "No"))))
        self.assertFalse(gr.is_yes_no(q("x", opts("List", "Grid"))))
        self.assertFalse(gr.is_yes_no(q("x", opts("Yes", "No", "Later"))))
        self.assertFalse(gr.is_yes_no(q("x", opts("Send the draft as is", "Send a shorter version"))))
        self.assertFalse(gr.is_yes_no(q("x", opts("Do the full migration", "Do only the schema"))))
        self.assertTrue(gr.is_yes_no(q("x", opts('"Merge #52 yourself"', "Wait for my yes"))))

    def test_each_question_is_checked(self):
        self.assertEqual([m[0] for m in gr.box_misses(box(FULL, BARE))], [BARE])

    def test_cli(self):
        self.assertEqual(gr.main(["--text", FULL]), 0)
        self.assertEqual(gr.main(["--text", TWO, "--preview", PREVIEW]), 0)
        self.assertEqual(gr.main(["--text", OLD, "--yes-no"]), 0)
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
        data = {"session_id": "s1", "tool_input": box(TWO)}
        r = gr.on_box(data)
        self.assertIn("five parts", r)
        self.assertIn("no concept, no suggestion, no blocks", r)
        self.assertIn("Example:", r)
        self.assertIsNotNone(gr.on_box(data))
        self.assertIsNone(gr.on_box(data))

    def test_good_box_passes_and_spends_nothing(self):
        self.assertIsNone(gr.on_box({"session_id": "s2", "tool_input": box(FULL)}))
        self.assertIsNone(gr.on_box({"session_id": "s2", "tool_input": box(q(OLD, opts("Yes", "No")))}))
        self.assertEqual(gr._box_count("s2"), 0)

    def test_lanes_and_checkers_are_checked_now(self):
        for role in ("lane", "checker", "admiral", "solo"):
            with mock.patch("session_record.load", lambda sid, r=role: {"role": r, "stateFile": "x"}):
                self.assertIsNotNone(gr.on_box({"session_id": "s-" + role, "tool_input": box(BARE)}), role)

    def test_checker_without_state_file_is_checked(self):
        with mock.patch("session_record.load", lambda sid: {"role": "checker"}):
            self.assertIsNotNone(gr.on_box({"session_id": "s6", "tool_input": box(BARE)}))

    def test_sessions_without_state_or_id_are_silent(self):
        with mock.patch("session_record.load", lambda sid: {"role": "orchestrator"}):
            self.assertIsNone(gr.on_box({"session_id": "s4", "tool_input": box(BARE)}))
        with mock.patch("session_record.load", lambda sid: {"role": "unknown", "stateFile": "x"}):
            self.assertIsNone(gr.on_box({"session_id": "s5", "tool_input": box(BARE)}))
        self.assertIsNone(gr.on_box({"tool_input": box(BARE)}))


if __name__ == "__main__":
    unittest.main()
