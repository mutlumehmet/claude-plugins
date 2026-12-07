#!/usr/bin/env python3
"""Tests for answer_first_hook.py, with synthetic transcripts.

Run: python3 -I plugins/orca-fleet/scripts/test_answer_first_hook.py
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "answer_first_hook.py")

LONG = "Here is the answer in full. " * 20  # well over 300 characters
SHORT = "Yes, it is."


def user(text, **extra):
    return {"type": "user", "message": {"role": "user", "content": text}, **extra}


def assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def tool_use():
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {}}]}}


def tool_result(**extra):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t0", "content": "ok"}]}, **extra}


def box_answer(notes=None):
    tur = {"answers": {"Merge it?": "Wait"}}
    if notes is not None:
        tur["annotations"] = {"Merge it?": {"notes": notes}}
    return tool_result(toolUseResult=tur)


class Hook(unittest.TestCase):
    def run_hook(self, entries=None, raw_lines=None, stdin=None, tool="AskUserQuestion"):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.jsonl")
            with open(path, "w") as f:
                for e in entries or []:
                    f.write(json.dumps(e) + "\n")
                for line in raw_lines or []:
                    f.write(line + "\n")
            payload = stdin if stdin is not None else json.dumps(
                {"tool_name": tool, "transcript_path": path, "hook_event_name": "PreToolUse"})
            p = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True, text=True)
        return p.returncode, p.stderr

    def test_question_long_answer_then_box_blocks(self):
        code, err = self.run_hook([user("Why did the build fail?"), assistant(LONG)])
        self.assertEqual(code, 2)
        self.assertIn("Answer-first", err)

    def test_text_split_across_entries_and_tool_calls_counts(self):
        code, _ = self.run_hook([user("what is left?"), assistant(LONG[:200]), tool_use(), tool_result(),
                                 assistant(LONG[:200])])
        self.assertEqual(code, 2)

    def test_question_short_answer_allows(self):
        code, err = self.run_hook([user("Is it merged?"), assistant(SHORT)])
        self.assertEqual((code, err), (0, ""))

    def test_no_question_allows(self):
        code, _ = self.run_hook([user("Build the page."), assistant(LONG)])
        self.assertEqual(code, 0)

    def test_question_only_in_a_link_allows(self):
        code, _ = self.run_hook([user("See https://example.com/board?item=3 and build it."), assistant(LONG)])
        self.assertEqual(code, 0)

    def test_earlier_question_in_a_previous_turn_allows(self):
        code, _ = self.run_hook([user("Why?"), assistant(SHORT), user("Go ahead."), assistant(LONG)])
        self.assertEqual(code, 0)

    def test_box_notes_with_question_block(self):
        code, _ = self.run_hook([user("Start."), box_answer("why not the other option?"), assistant(LONG)])
        self.assertEqual(code, 2)

    def test_box_answer_without_question_allows(self):
        code, _ = self.run_hook([user("What now?"), box_answer(), assistant(LONG)])
        self.assertEqual(code, 0)

    def test_queued_message_counts_as_input(self):
        queued = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "and the tests?",
                                                       "origin": {"kind": "human"}}}
        code, _ = self.run_hook([user("Build it."), queued, assistant(LONG)])
        self.assertEqual(code, 2)

    def test_notification_and_meta_lines_are_not_the_person(self):
        code, _ = self.run_hook([user("Why is it red?"), assistant(LONG),
                                 user("<task-notification>done?</task-notification>"),
                                 user("Caveat?", isMeta=True),
                                 user("Plugin says hi", origin={"kind": "plugin"})])
        self.assertEqual(code, 2)

    def test_subagent_text_is_not_counted(self):
        side = assistant(LONG)
        side["isSidechain"] = True
        code, _ = self.run_hook([user("Why?"), side, assistant(SHORT)])
        self.assertEqual(code, 0)

    def test_other_tool_allows(self):
        code, _ = self.run_hook([user("Why?"), assistant(LONG)], tool="Bash")
        self.assertEqual(code, 0)

    def test_malformed_stdin_allows(self):
        self.assertEqual(self.run_hook(stdin="not json {")[0], 0)
        self.assertEqual(self.run_hook(stdin="[1, 2]")[0], 0)
        self.assertEqual(self.run_hook(stdin="")[0], 0)

    def test_missing_transcript_allows(self):
        code, _ = self.run_hook(stdin=json.dumps({"tool_name": "AskUserQuestion",
                                                  "transcript_path": "/nonexistent/t.jsonl"}))
        self.assertEqual(code, 0)

    def test_malformed_lines_are_skipped(self):
        self.assertEqual(self.run_hook(raw_lines=["{broken", "[]", "42"])[0], 0)
        code, _ = self.run_hook([user("Why?"), assistant(LONG)], raw_lines=["{broken"])
        self.assertEqual(code, 2)

    def test_odd_shapes_allow(self):
        code, _ = self.run_hook([{"type": "user", "message": None}, {"type": "assistant", "message": {"content": 5}}])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
