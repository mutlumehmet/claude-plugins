#!/usr/bin/env python3
"""Tests for ask_gate.py and its line in state_audit.py.

Run: python3 -I plugins/orca-fleet/scripts/test_ask_gate.py
Records go to a temporary folder; nothing in ~/.config is touched.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask_gate as ag  # noqa: E402
import session_record as sr  # noqa: E402
import state_audit  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc).timestamp()
SID = "11111111-2222-3333-4444-555555555555"


def iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def state(*rows, head="Waiting on their yes"):
    return "# State: Orchestrator alpha\n\n## " + head + "\n" + "\n".join(rows) + "\n\n## Work in flight\n- building X\n"


COMPLETE = ("- Reply yes to switch the nightly job on | what: switch the nightly job on | "
            "step: set the flag, then run the release | asked: decisions/123 | last told: {t} | resumes: job")
INCOMPLETE = "- Reply yes to switch the nightly job on | asked 2026-12-07T08:37Z | resumes: job"


class Rows(unittest.TestCase):
    def test_complete_recent_row_passes(self):
        self.assertEqual(ag.held_rows(state(COMPLETE.format(t=iso(NOW - 3600))), now=NOW), [])

    def test_incomplete_row_lists_missing_keys(self):
        held = ag.held_rows(state(INCOMPLETE), now=NOW)
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]["missing"], ["what", "step", "asked", "last told"])

    def test_stale_row(self):
        held = ag.held_rows(state(COMPLETE.format(t=iso(NOW - 25 * 3600))), now=NOW)
        self.assertEqual(len(held), 1)
        self.assertTrue(held[0]["stale"])
        self.assertEqual(held[0]["missing"], [])
        self.assertIn("25 h ago", ag.describe(held[0], NOW))

    def test_hours_setting(self):
        row = COMPLETE.format(t=iso(NOW - 5 * 3600))
        self.assertEqual(len(ag.held_rows(state(row), now=NOW, hours=4)), 1)
        self.assertEqual(ag.held_rows(state(row), now=NOW, hours=6), [])

    def test_bad_time_is_missing(self):
        held = ag.held_rows(state(COMPLETE.format(t="yesterday")), now=NOW)
        self.assertTrue(held and "not a UTC time" in held[0]["missing"][0])

    def test_skipped_rows(self):
        rows = ["- DONE: Reply yes to old thing | asked 2026-11-01T10:00Z",
                "- the export | owner: Orchestrator beta",
                "- to: Lane 4 | asked 2026-12-01T10:00Z | which column",
                "- <exact yes sentence> | what waits"]
        self.assertEqual(ag.held_rows(state(*rows), now=NOW), [])

    def test_other_sections_ignored(self):
        self.assertEqual(ag.held_rows(state(INCOMPLETE, head="Work in flight"), now=NOW), [])

    def test_time_formats(self):
        for t in ("2026-12-10T11:00Z", "2026-12-10T11:00:00Z", "2026-12-10 11:00", "2026-12-10 11:00 UTC",
                  "2026-12-10T11:00+00:00"):
            self.assertEqual(ag.parse_time(t), NOW - 3600, t)
        self.assertIsNone(ag.parse_time("~11:00"))


class Hook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.rec_dir = root / "records"
        self.rec_dir.mkdir()
        self.proj = root / "proj"
        (self.proj / ".claude").mkdir(parents=True)
        (self.proj / ".claude" / "orca-strator.json").write_text(json.dumps({"files": {"stateDir": "state"}}))
        (self.proj / "state").mkdir()
        self.state = self.proj / "state" / "orchestrator-alpha.md"
        self.p = mock.patch.object(sr, "RECORDS_DIR", self.rec_dir)
        self.p.start()
        self.base_dir = root / "baseline"
        self.b = mock.patch.object(ag, "BASELINE_DIR", self.base_dir)
        self.b.start()
        self.seed_baseline()
        sr.save({"sessionId": SID, "name": "Orchestrator alpha", "stateFile": str(self.state)})

    def seed_baseline(self, keys_by_file=None):
        """Write the project's install snapshot as if taken before this test's rows existed."""
        self.base_dir.mkdir(exist_ok=True)
        files = {os.path.realpath(k): v for k, v in (keys_by_file or {}).items()}
        ag._snapshot_path(self.proj, self.base_dir).write_text(json.dumps({"installedAt": 1, "files": files}))

    def tearDown(self):
        self.b.stop()
        self.p.stop()
        self.tmp.cleanup()

    def run_hook(self, tool, tool_input):
        data = {"session_id": SID, "cwd": str(self.proj), "tool_name": tool, "tool_input": tool_input}
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = ag.run_hook(json.dumps(data))
        return code, buf.getvalue()

    def assert_blocks(self, tool, ti):
        self.state.write_text(state(INCOMPLETE))
        code, msg = self.run_hook(tool, ti)
        self.assertEqual(code, 2, (tool, ti))
        self.assertIn("missing what, step, asked, last told", msg)
        self.state.write_text(state(COMPLETE.format(t=iso(time.time() - 30 * 3600))))
        code, msg = self.run_hook(tool, ti)
        self.assertEqual(code, 2, (tool, ti, "stale"))
        self.assertIn("over 24 h", msg)
        self.state.write_text(state(COMPLETE.format(t=iso(time.time() - 600))))
        self.assertEqual(self.run_hook(tool, ti)[0], 0, (tool, ti, "fresh"))

    def test_blocks_conduct_sleep(self):
        self.assert_blocks("Skill", {"skill": "orca-fleet:conduct", "args": "sleep"})

    def test_blocks_hand_over(self):
        self.assert_blocks("Skill", {"skill": "orca-fleet:hand-over", "args": "start"})
        self.assert_blocks("Skill", {"skill": "hand-over"})

    def test_blocks_release(self):
        self.assert_blocks("Bash", {"command": "gh workflow run release.yml -f dry_run=false"})

    def test_blocks_park(self):
        self.assert_blocks("Bash", {"command": 'python3 -I "/x/scripts/fleets.py" park --lane "Lane 3"'})

    def test_release_commands_from_config(self):
        (self.proj / ".claude" / "orca-strator.json").write_text(json.dumps(
            {"files": {"stateDir": "state"}, "askGate": {"releaseCommands": [r"\bmake ship\b"], "maxAgeHours": 48}}))
        self.state.write_text(state(COMPLETE.format(t=iso(time.time() - 30 * 3600))))
        self.assertEqual(self.run_hook("Bash", {"command": "make ship"})[0], 0)  # 30 h is under 48 h
        self.state.write_text(state(INCOMPLETE))
        self.assertEqual(self.run_hook("Bash", {"command": "make ship"})[0], 2)
        self.assertEqual(self.run_hook("Bash", {"command": "gh workflow run release.yml"})[0], 0)

    def test_other_calls_pass(self):
        self.state.write_text(state(INCOMPLETE))
        for tool, ti in (("Skill", {"skill": "orca-fleet:conduct", "args": "status"}),
                         ("Skill", {"skill": "orca-fleet:join-lane"}),
                         ("Bash", {"command": "gh workflow run ci.yml"}),
                         ("Bash", {"command": "python3 fleets.py list"}),
                         ("Read", {"file_path": "/x"})):
            self.assertEqual(self.run_hook(tool, ti)[0], 0, (tool, ti))

    def test_fails_open(self):
        self.assertEqual(ag.run_hook("not json"), 0)
        self.state.unlink(missing_ok=True)
        self.assertEqual(self.run_hook("Skill", {"skill": "orca-fleet:hand-over"})[0], 0)
        with mock.patch.object(ag, "held_rows", side_effect=RuntimeError("boom")):
            self.state.write_text(state(INCOMPLETE))
            code, msg = self.run_hook("Skill", {"skill": "orca-fleet:hand-over"})
        self.assertEqual(code, 0)
        self.assertIn("failed open", msg)

    def test_no_record_passes(self):
        data = {"session_id": "nobody", "cwd": str(self.proj), "tool_name": "Skill",
                "tool_input": {"skill": "orca-fleet:hand-over"}}
        self.assertEqual(ag.run_hook(json.dumps(data)), 0)

    def test_rollup_oldest_first(self):
        self.state.write_text(state(INCOMPLETE, COMPLETE.format(t=iso(time.time() - 600))))
        (self.proj / "state" / "orchestrator-beta.md").write_text(
            "# State: Orchestrator beta\n\n## Waiting on their yes\n- Reply yes to newer | asked 2026-12-09T08:00Z\n")
        rows, older = ag.rollup(str(self.proj), 24)
        self.assertEqual(older, [])
        self.assertEqual([r[2] for r in rows], ["Orchestrator alpha", "Orchestrator beta"])
        self.assertLess(rows[0][0], rows[1][0])

    def test_install_snapshot(self):
        """One snapshot per project at the first run: rows there then are exempt; a row added or
        edited later, and every row of a file created after the snapshot, is judged."""
        for f in self.base_dir.iterdir():
            f.unlink()
        self.state.write_text(state(INCOMPLETE))
        self.assertEqual(self.run_hook("Skill", {"skill": "orca-fleet:hand-over"})[0], 0)
        self.state.write_text(state(INCOMPLETE, "- Reply yes to a new thing | asked 2026-12-10T09:00Z"))
        code, msg = self.run_hook("Skill", {"skill": "orca-fleet:hand-over"})
        self.assertEqual(code, 2)
        self.assertIn("new thing", msg)
        self.assertNotIn("nightly", msg)
        self.state.write_text(state(INCOMPLETE.replace("resumes: job", "resumes: job | what: x")))
        self.assertEqual(self.run_hook("Skill", {"skill": "orca-fleet:hand-over"})[0], 2)
        self.state.write_text(state(INCOMPLETE))
        rows, older = ag.rollup(str(self.proj), 24)
        self.assertEqual(rows, [])
        self.assertEqual([r[2] for r in older], ["Orchestrator alpha"])

    def test_new_file_after_snapshot_is_judged(self):
        """The incident shape in a session started after the snapshot: no exemption, blocked."""
        for f in self.base_dir.iterdir():
            f.unlink()
        self.state.write_text(state(INCOMPLETE))
        ag.snapshot(str(self.proj))  # the project's first run, before the new session exists
        new = self.proj / "state" / "lane-new.md"
        new.write_text(state("- Reply yes to send X | deferred to a later release"))
        sid2 = "22222222-2222-3333-4444-555555555555"
        sr.save({"sessionId": sid2, "name": "Lane new", "stateFile": str(new)})
        data = {"session_id": sid2, "cwd": str(self.proj), "tool_name": "Skill",
                "tool_input": {"skill": "orca-fleet:hand-over"}}
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ag.run_hook(json.dumps(data)), 2)
        self.assertEqual(self.run_hook("Skill", {"skill": "orca-fleet:hand-over"})[0], 0)  # old file: exempt
        rows, older = ag.rollup(str(self.proj), 24)
        self.assertEqual([r[2] for r in rows], ["Orchestrator alpha"])  # its # State: heading
        self.assertIn("Orchestrator alpha", [r[2] for r in older])
        self.assertTrue(all("lane-new" in r[1] for r in rows))

    def test_told_sets_time(self):
        self.state.write_text(state(COMPLETE.format(t="2026-12-01T10:00Z")))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ag.main_told(str(self.state), "nightly job on | what"), 0)
        held = ag.held_rows(self.state.read_text())
        self.assertEqual(held, [])
        self.assertEqual(self.state.read_text().count("last told:"), 1)


class Audit(unittest.TestCase):
    def test_audit_prints_missing_ask_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.md"
            p.write_text(state(INCOMPLETE))
            args = mock.Mock(session=SID, state_file=str(p), since=None, mark=False, json=False)
            out = io.StringIO()
            with mock.patch.object(sr, "RECORDS_DIR", Path(d) / "rec"), \
                    mock.patch.object(ag, "BASELINE_DIR", Path(d) / "base"), \
                    mock.patch.object(state_audit, "BASELINE_DIR", Path(d) / "tbase"), \
                    mock.patch.object(state_audit.transcript, "his_messages", lambda sid, frm: []), \
                    mock.patch.object(state_audit.transcript, "turns", lambda sid, frm: []), \
                    contextlib.redirect_stdout(out):
                code = state_audit.one(args)
            self.assertEqual(code, 1)
            self.assertIn("MISSING ASK KEYS", out.getvalue())
            self.assertIn("1 incomplete waiting row(s)", out.getvalue())

    def test_incomplete_row_is_missing(self):
        res = state_audit.audit({"sessionId": SID}, state(INCOMPLETE), None, lambda sid, frm: [], None)
        self.assertEqual(len(res["incomplete_waiting"]), 1)
        res = state_audit.audit({"sessionId": SID}, state(COMPLETE.format(t=iso(time.time()))), None,
                                lambda sid, frm: [], None)
        self.assertEqual(res["incomplete_waiting"], [])
        self.assertEqual(res["stale_waiting"], [])


if __name__ == "__main__":
    unittest.main()
