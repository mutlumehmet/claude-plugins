#!/usr/bin/env python3
"""Tests for item_backlinks.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import item_backlinks as ib  # noqa: E402

LOG = """## Items

| Id | Raised | Problem | State |
|---|---|---|---|
| IT-14 | 7 Dec | Saving an arrival rule that moves fails | 7 Dec: Stage 2 Sorted |
| IT-19 | 7 Dec | Warn about moves that start no rules | 7 Dec 17:50: #5129 merged, Stage 5 On demo |

## QA

| IT-14 | amber | Given ... then the rule saves |
"""

PR = {"number": 5129, "title": "feat(automations): arrival rules may move (IT-19)",
      "body": "## What\n\nIT-19, following the earlier ask IT-14: arrival rules may move.\n\n"
              "## Before release\n\nCount rules first (IT-7 script).\n",
      "mergeCommit": {"oid": "ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12"}}


class Check(unittest.TestCase):
    def test_flags_item_named_but_not_written_back(self):
        missing, no_row = ib.check([PR], LOG, "IT-[0-9]+")
        self.assertEqual([(m[0], m[1]) for m in missing], [("IT-14", 5129)])
        self.assertEqual(no_row, [])

    def test_passes_once_the_row_names_the_pr(self):
        fixed = LOG.replace("7 Dec: Stage 2 Sorted", "7 Dec: Stage 2 Sorted. 8 Dec: delivered by #5129, Stage 6 Live")
        self.assertEqual(ib.check([PR], fixed, "IT-[0-9]+"), ([], []))

    def test_merge_sha_counts(self):
        fixed = LOG.replace("7 Dec: Stage 2 Sorted", "merge ab12cd34e, live")
        self.assertEqual(ib.check([PR], fixed, "IT-[0-9]+")[0], [])

    def test_longer_number_does_not_count(self):
        fixed = LOG.replace("7 Dec: Stage 2 Sorted", "see #51290")
        self.assertEqual([m[0] for m in ib.check([PR], fixed, "IT-[0-9]+")[0]], ["IT-14"])

    def test_lists_after_the_first_paragraph_ignored(self):
        pr = dict(PR, body="## What\n\nIT-19, following IT-14.\n\n- IT-7 unchanged\n")
        self.assertEqual([m[0] for m in ib.check([pr], LOG, "IT-[0-9]+")[0]], ["IT-14"])

    def test_later_sections_ignored_unless_whole_body(self):
        self.assertNotIn("IT-7", [m[0] for m in ib.check([PR], LOG, "IT-[0-9]+")[0]])
        _, no_row = ib.check([PR], LOG, "IT-[0-9]+", whole_body=True)
        self.assertEqual(no_row, [("IT-7", 5129)])

    def test_ids_are_word_bounded(self):
        self.assertEqual(ib.ids_in("IT-149 and xIT-14 and IT-14.", "IT-[0-9]+"), ["IT-149", "IT-14"])


class Cli(unittest.TestCase):
    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".claude").mkdir()
            (root / ".claude" / "orca-strator.json").write_text(json.dumps(
                {"repo": "o/r", "itemLog": {"file": "items.md", "idPattern": "IT-[0-9]+"}}))
            (root / "items.md").write_text(LOG)
            (root / "prs.json").write_text(json.dumps([PR]))
            run = lambda: subprocess.run([sys.executable, "-I", os.path.join(HERE, "item_backlinks.py"),
                                          "--prs-json", "prs.json"], cwd=d, capture_output=True, text=True)
            r = run()
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("MISSING IT-14 #5129", r.stdout)
            (root / "items.md").write_text(LOG.replace("Stage 2 Sorted", "delivered by #5129"))
            r = run()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            (root / ".claude" / "orca-strator.json").write_text("{}")
            self.assertEqual(run().returncode, 2)


class Hook(unittest.TestCase):
    def run_hook(self, d, message):
        data = {"tool_name": "SendMessage", "cwd": d, "tool_input": {"message": message}}
        with mock.patch.object(ib, "fetch_prs", return_value=[PR]):
            return ib.hook_main(json.dumps(data))

    def test_merge_report_held_then_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".claude").mkdir()
            (root / ".claude" / "orca-strator.json").write_text(json.dumps(
                {"repo": "o/r", "itemLog": {"file": "items.md", "section": "Items", "idPattern": "IT-[0-9]+"}}))
            (root / "items.md").write_text(LOG)
            code, why = self.run_hook(d, "merged #5129 as ab12cd3")
            self.assertEqual(code, 2)
            self.assertIn("IT-14 has no line about #5129", why)
            self.assertEqual(self.run_hook(d, "ready to merge #5129, head ab12cd3, SAFE")[0], 0)
            self.assertEqual(self.run_hook(d, "merged #5129 as ab12cd3\nBack-links: IT-14 mentioned only, not delivered")[0], 0)
            (root / "items.md").write_text(LOG.replace("7 Dec: Stage 2 Sorted", "8 Dec: delivered by #5129"))
            self.assertEqual(self.run_hook(d, "merged #5129 as ab12cd3")[0], 0)

    def test_worktree_without_config_uses_the_launch_folder(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as wt:
            root = Path(d)
            (root / ".claude").mkdir()
            (root / ".claude" / "orca-strator.json").write_text(json.dumps(
                {"repo": "o/r", "itemLog": {"file": "items.md", "idPattern": "IT-[0-9]+"}}))
            (root / "items.md").write_text(LOG)
            import session_record
            with mock.patch.object(session_record, "load", return_value={"cwd": d}):
                data = {"tool_name": "SendMessage", "cwd": wt, "session_id": "s1",
                        "tool_input": {"message": "merged #5129 as ab12cd3"}}
                with mock.patch.object(ib, "fetch_prs", return_value=[PR]):
                    self.assertEqual(ib.hook_main(json.dumps(data))[0], 2)

    def test_stop_check_holds_a_reply_merge_report(self):
        import stop_checks
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as b:
            root = Path(d)
            (root / ".claude").mkdir()
            (root / ".claude" / "orca-strator.json").write_text(json.dumps(
                {"repo": "o/r", "itemLog": {"file": "items.md", "idPattern": "IT-[0-9]+"}}))
            (root / "items.md").write_text(LOG)
            rec = {"role": "orchestrator", "stateFile": "/tmp/x.md"}
            with mock.patch.object(stop_checks, "BUDGET_DIR", Path(b)), \
                    mock.patch.object(stop_checks, "_record", return_value=rec), \
                    mock.patch.object(stop_checks, "CHECKS", (("back-links", stop_checks.check_backlinks),)), \
                    mock.patch.object(ib, "fetch_prs", return_value=[PR]):
                out = stop_checks.run({"session_id": "s1", "cwd": d, "last_assistant_message": "Merged #5129 as ab12cd3."})
                self.assertIn("IT-14 has no line about #5129", out or "")
                rec["role"] = "lane"
                self.assertIsNone(stop_checks.run({"session_id": "s1", "cwd": d,
                                                   "last_assistant_message": "Merged #5129 as ab12cd3."}))

    def test_no_project_config_lets_it_through(self):
        import reporting
        with tempfile.TemporaryDirectory() as d, mock.patch.object(reporting, "this_session", return_value=None):
            self.assertEqual(self.run_hook(d, "merged #5129 as ab12cd3"), (0, None))


class Receipts(unittest.TestCase):
    def setUp(self):
        import session_record
        self.holds = tempfile.mkdtemp()
        self.role = {"role": "lane"}
        self.patches = [mock.patch.object(ib, "RECEIPT_DIR", Path(self.holds)),
                        mock.patch.object(session_record, "load", side_effect=lambda sid: self.role)]
        for p in self.patches:
            p.start()
        self.proj = tempfile.mkdtemp()
        (Path(self.proj) / ".claude").mkdir()
        (Path(self.proj) / ".claude" / "orca-strator.json").write_text(json.dumps(
            {"repo": "o/r", "itemLog": {"file": "items.md", "idPattern": "P[0-9]+"}}))
        (Path(self.proj) / "items.md").write_text(LOG)

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def hook(self, message):
        data = {"tool_name": "SendMessage", "cwd": self.proj, "session_id": "lane1",
                "tool_input": {"message": message}}
        return ib.hook_main(json.dumps(data))

    def test_started_without_receipt_held_twice_then_passes(self):
        msg = "IT-14 started, wiring the export now"
        code, why = self.hook(msg)
        self.assertEqual(code, 2)
        self.assertIn("IT-14 reported started with no receipt", why)
        self.assertIn("hold 1 of 2", why)
        self.assertEqual(self.hook(msg)[0], 2)
        self.assertEqual(self.hook(msg), (0, None))  # at most two holds per text

    def test_start_report_forms_are_held(self):
        for msg in ("I'm building P142 next", "I've started IT-7.", "Started IT-14 at 10:00",
                    "building IT-14 now", "Lane 38 here.\nIT-14: building", "Starting PR for the export",
                    "I am now starting on P3", "GO on P142 PR A noted; building now (owner later).",
                    "Not needed for IT-9e (wording only), which is building now.",
                    "plan started (IT-18), ETA 45 min", "Lane 720 · timelines: building P73 (no push yet)"):
            self.assertEqual(self.hook(msg)[0], 2, msg)

    def test_receipts_let_it_through(self):
        for msg in ("IT-14 started, pushed lane/IT-14-export at 4a66b56b4",
                    "IT-14 started, head 4a66b56",
                    "P142 started: plan at engagement/lane-712/p142-plan.md",
                    "Building IT-14 now on branch feature/export",
                    "I'm building IT-14 on fix2/x"):
            self.assertEqual(self.hook(msg), (0, None), msg)

    def test_and_or_is_not_a_branch(self):
        self.assertTrue(ib.started_without_receipt("Started IT-14 and/or IT-15, CI/CD next", ib.GENERIC_ID))
        self.assertFalse(ib.has_receipt("and/or CI/CD"))
        self.assertTrue(ib.has_receipt("orca-fleet/parallel"))

    def test_no_false_positives(self):
        for msg in ("IT-14 not started yet, waiting on the person",
                    "I haven't started IT-14",
                    "The release started at 10:00",
                    "ready to merge #5129, head ab12cd3, SAFE",
                    "Quoting the lane:\n> IT-14 started\nnothing else",
                    "P73 moved to \"Stage 3 Building\" on the problems log",
                    "P73: Stage 3 Building",
                    "Monday shows `Working on it` for IT-14",
                    "IT-14 building control column renamed",
                    "from now on IT-14 goes to Lane 40",
                    "nothing more for you on it, IT-14 is done",
                    "check IT-14 before building the deck",
                    "IT-14 is for the building lane",
                    "Starting #2020 next",
                    "I'm now on P73",
                    "Lane 711: your brief says plan first, so I am NOT building yet. IT-91 waits.",
                    "P99 question (building the rest meanwhile)",
                    "IT-14 is not building now",
                    "IT-14 is queued behind IT-12"):
            self.assertEqual(self.hook(msg), (0, None), msg)

    def test_only_lanes_are_read(self):
        for role in ({"role": "orchestrator"}, {"role": "checker"}, {"role": "admiral"}, {}):
            self.role = role
            self.assertEqual(self.hook("Started IT-14"), (0, None), role)

    def test_stop_check_holds_a_lane_reply_without_receipt(self):
        import stop_checks
        with tempfile.TemporaryDirectory() as b:
            rec = {"role": "lane", "stateFile": "/tmp/x.md"}
            with mock.patch.object(stop_checks, "BUDGET_DIR", Path(b)), \
                    mock.patch.object(stop_checks, "_record", return_value=rec), \
                    mock.patch.object(stop_checks, "CHECKS", (("receipts", stop_checks.check_receipts),)):
                out = stop_checks.run({"session_id": "s1", "cwd": self.proj,
                                       "last_assistant_message": "Started IT-20."})
                self.assertIn("IT-20 reported started with no receipt", out or "")
                self.assertIsNone(stop_checks.run({"session_id": "s2", "cwd": self.proj,
                                                   "last_assistant_message": "Started IT-21, branch lane/IT-21-x"}))
                rec["role"] = "orchestrator"
                self.assertIsNone(stop_checks.run({"session_id": "s3", "cwd": self.proj,
                                                   "last_assistant_message": "Started IT-22."}))


if __name__ == "__main__":
    unittest.main()
