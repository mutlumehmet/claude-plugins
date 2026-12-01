#!/usr/bin/env python3
"""Tests for rename_self.py: the sleep mark on a session's own title, written to a temp transcript."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import names  # noqa: E402
import rename_self  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"


class RenameSelf(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        proj = os.path.join(self.dir, "projects", "-p")
        os.makedirs(proj)
        self.path = os.path.join(proj, SID + ".jsonl")
        with open(self.path, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
            f.write(json.dumps({"type": "custom-title", "customTitle": "Orchestrator clients #3", "sessionId": SID}) + "\n")
        self.rec = {"sessionId": SID, "name": "Orchestrator clients #3"}
        self.p = mock.patch.object(rename_self.reporting, "config_dirs", return_value=[self.dir])
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def run_it(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = rename_self.main(list(args), rec=self.rec)
        return code, out.getvalue()

    def last_lines(self, n=2):
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(l) for l in f.read().splitlines()[-n:]]

    def test_sleep_appends_both_title_lines(self):
        self.assertEqual(self.run_it("--sleep")[0], 0)
        a, b = self.last_lines()
        want = f"Orchestrator clients #3 {names.SLEEP}"
        self.assertEqual((a["type"], a["customTitle"], a["sessionId"]), ("custom-title", want, SID))
        self.assertEqual((b["type"], b["agentName"]), ("agent-name", want))
        self.assertEqual(self.run_it("--show")[1].strip(), want)

    def test_sleep_twice_writes_once_and_wake_clears(self):
        self.run_it("--sleep")
        size = os.path.getsize(self.path)
        self.assertIn("Already", self.run_it("--sleep")[1])
        self.assertEqual(os.path.getsize(self.path), size)
        self.run_it("--wake")
        self.assertEqual(self.last_lines()[0]["customTitle"], "Orchestrator clients #3")

    def test_cut_short_last_line_is_not_glued(self):
        with open(self.path, "a") as f:
            f.write('{"type":"user","partial')
        self.run_it("--sleep")
        with open(self.path, encoding="utf-8") as f:
            tail = f.read().splitlines()[-2:]
        self.assertTrue(all(json.loads(l)["sessionId"] == SID for l in tail))

    def test_empty_custom_title_falls_back_to_the_pid_name(self):
        with open(self.path, "a") as f:
            f.write(json.dumps({"type": "custom-title", "customTitle": "", "sessionId": SID}, separators=(",", ":")) + "\n")
        self.assertEqual(self.run_it("--sleep")[0], 0)
        self.assertEqual(self.last_lines()[0]["customTitle"], f"Orchestrator clients #3 {names.SLEEP}")

    def test_no_transcript_is_an_error(self):
        os.remove(self.path)
        self.assertEqual(self.run_it("--sleep")[0], 2)

    def test_falls_back_to_the_pid_name(self):
        with open(self.path, "w") as f:
            f.write(json.dumps({"type": "user"}) + "\n")
        self.run_it("--sleep")
        self.assertEqual(self.last_lines()[0]["customTitle"], f"Orchestrator clients #3 {names.SLEEP}")


if __name__ == "__main__":
    unittest.main()
