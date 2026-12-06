#!/usr/bin/env python3
"""Tests for state_answer.py: the state answer built only from this session's own state file.

Run: python3 -I plugins/orca-fleet/scripts/test_state_answer.py
Files go to a temporary folder; nothing in ~/.config is touched.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import state_answer as sa  # noqa: E402

TEMPLATE = Path(os.path.dirname(os.path.abspath(__file__))).parent / "templates" / "state.md"
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
NAME = "Orchestrator sync #4"

NEW_FORMAT = """# State: Orchestrator sync

## Open asks (their words)
- new | "compare the two lists" | asked 10:00 (msg aaaaaaaa) | open
- new | "rename the board" | asked 09:00 (msg bbbbbbbb) | answered 09:30

## Waiting on their yes
- "Reply yes to send the reply to the customer" | draft notes/reply.md | asked 10:10 | resumes: item-12 reply | item-12

## Work in flight
- Lane sync 5 building the nightly job | PR open | next: validator | item-13
- moved the import to the data fleet | owner: Orchestrator data #2 | item-14
- my predecessor's check | owner: Orchestrator sync #3 | item-15

## Questions to others
- Orchestrator security #1 | asked 11:00 | is the token scope enough? | to: Orchestrator security #1 | item-13
- Orchestrator data #2 | asked 11:05 | which table holds the import? | to: Orchestrator data #2 | resumes: item-16 import | item-16

## Decisions
- 2026-12-06 | yes | build it | "yes" (msg cccccccc) | item-13
"""

OLD_FORMAT = """# State: Orchestrator sync

## Open asks (their words)
- new | "check the watcher" | asked 08:00 (msg dddddddd) | open

## Waiting on their yes
- "Reply yes to switch on the check" | jobs.json stays off | asked 08:10 | item-20

## Questions to others
- Orchestrator onboarding #11 | asked 08:20 | who owns the ticket fix? | blocks item-21 | item-21
"""

NOTE = """# Handover: Orchestrator sync #3 to Orchestrator sync #4 (6 Dec, 09:00)

## Waiting on the person's yes in this window
| Asked at | The exact yes sentence | Held behind it | Channel and recipient | Open item |
|---|---|---|---|---|
| <18:20> | <"Reply yes to ..."> | <draft> | <channel> | <id> |
| 08:40 | "Reply yes to close item-30" | nothing | this window | item-30 |

## Sent to other sessions, not yet confirmed
| What (open item id) | Sent to | Sent at | Receiver state then | Confirmed? |
|---|---|---|---|---|
| item-31 ticket fix | Orchestrator onboarding #11 | 08:45 | busy | no |
"""


class Answer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_on(self, text, name=NAME, note=None):
        p = self.dir / "state.md"
        p.write_text(text)
        n = None
        if note is not None:
            n = self.dir / "handoff-orchestrator-sync-3.md"
            n.write_text(note)
        out, code = sa.answer(p, name, n, now=NOW)
        self.assertTrue(out.splitlines()[0].startswith(sa.WAITING), out)
        return out, code

    @staticmethod
    def block(out, start, end):
        lines = out.splitlines()
        i = next(k for k, l in enumerate(lines) if l.startswith(start))
        j = next((k for k, l in enumerate(lines) if k > i and l.startswith(end)), len(lines))
        return "\n".join(lines[i:j])

    def test_question_sent_to_another_fleet_is_never_waiting_on_you(self):
        out, _ = self.run_on(NEW_FORMAT)
        waiting = self.block(out, sa.WAITING, "Source:")
        self.assertNotIn("token scope", waiting)
        self.assertNotIn("which table", waiting)
        sent = self.block(out, "Sent to other sessions:", "Handed on")
        self.assertIn("- Sent to Orchestrator security #1: asked 11:00 | is the token scope enough? | item-13, "
                      "our work continues", sent)
        self.assertIn("Sent to Orchestrator data #2:", sent)
        self.assertIn("our work stops at item-16 import", sent)

    def test_row_with_resumes_is_waiting_on_you(self):
        out, code = self.run_on(NEW_FORMAT)
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], sa.WAITING)
        self.assertIn("Reply yes to send the reply to the customer", lines[1])
        self.assertIn("(our item-12 reply stops until you answer)", lines[1])
        self.assertTrue(lines[2].startswith("Source: "))
        self.assertIn("2026-12-06 12:00 UTC", lines[2])

    def test_owner_rows_and_closed_rows(self):
        out, _ = self.run_on(NEW_FORMAT)
        handed = self.block(out, "Handed on, not ours:", "(")
        self.assertIn("- Orchestrator data #2: moved the import to the data fleet | item-14", handed)
        self.assertNotIn("predecessor", handed)  # the same line's earlier #n is ours
        self.assertIn("my predecessor's check", self.block(out, "**In hand**", "Sent to"))
        self.assertNotIn("rename the board", out)
        self.assertIn("(1 answered, done or closed row(s) left out)", out)
        self.assertNotIn("build it", out)  # decisions are not part of the answer

    def test_order_of_blocks(self):
        out, _ = self.run_on(NEW_FORMAT)
        idx = [out.index(s) for s in (sa.WAITING, "Source:", "**In hand**", "Sent to other sessions:",
                                      "Handed on, not ours:")]
        self.assertEqual(idx, sorted(idx))

    def test_empty_file(self):
        out, code = self.run_on("")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], sa.NOTHING)
        self.assertIn("**In hand**\n- nothing recorded", out)
        self.assertIn("Sent to other sessions:\n- none", out)
        self.assertIn("Handed on, not ours:\n- none", out)

    def test_template_alone_is_empty(self):
        out, _ = self.run_on(TEMPLATE.read_text().replace("<name base>", "Orchestrator sync"))
        self.assertEqual(out.splitlines()[0], sa.NOTHING)
        self.assertIn("- nothing recorded", out)
        self.assertIn("Sent to other sessions:\n- none", out)

    def test_old_format_file(self):
        out, _ = self.run_on(OLD_FORMAT)
        self.assertEqual(out.splitlines()[0], sa.NOTHING)  # no resumes: key, nothing blocks
        in_hand = self.block(out, "**In hand**", "Sent to")
        self.assertIn("- Asked: new | \"check the watcher\"", in_hand)
        self.assertIn("Yes asked, our work continues without it: \"Reply yes to switch on the check\"", in_hand)
        sent = self.block(out, "Sent to other sessions:", "Handed on")
        self.assertIn("- Sent to Orchestrator onboarding #11: asked 08:20 | who owns the ticket fix? | "
                      "blocks item-21 | item-21, our work continues", sent)

    def test_own_name_from_heading(self):
        p = self.dir / "s.md"
        p.write_text(NEW_FORMAT)
        out, _ = sa.answer(p, None, None, now=NOW)
        self.assertIn("my predecessor's check", self.block(out, "**In hand**", "Sent to"))

    def test_handoff_note_rows(self):
        out, _ = self.run_on(OLD_FORMAT, note=NOTE)
        self.assertEqual(out.splitlines()[0], sa.NOTHING)
        self.assertIn("handoff-orchestrator-sync-3.md read", out.splitlines()[1])
        self.assertIn("\"Reply yes to close item-30\"", self.block(out, "**In hand**", "Sent to"))
        self.assertNotIn("Reply yes to ...", out)  # template example rows are skipped
        self.assertNotIn("Asked at", out)  # header rows are skipped
        self.assertIn("- Sent to Orchestrator onboarding #11: item-31 ticket fix | 08:45 | busy | no",
                      self.block(out, "Sent to other sessions:", "Handed on"))

    def test_unreadable_state_file(self):
        out, code = sa.answer(self.dir / "missing.md", NAME, None, now=NOW)
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith(sa.WAITING + ": not known"))

    def test_no_state_file_for_this_session(self):
        buf = io.StringIO()
        with mock.patch.object(sa.reporting, "this_session", return_value=None), \
                mock.patch.object(sys, "argv", ["state_answer.py", "--cwd", str(self.dir)]), \
                contextlib.redirect_stdout(buf):
            code = sa.main()
        self.assertEqual(code, 1)
        self.assertTrue(buf.getvalue().startswith(sa.WAITING + ": not known"))

    def test_main_reads_only_its_own_record(self):
        own = self.dir / "own.md"
        own.write_text(NEW_FORMAT)
        other = self.dir / "other.md"
        other.write_text(OLD_FORMAT)
        buf = io.StringIO()
        with mock.patch.object(sa.reporting, "this_session", return_value={"sessionId": "abc", "name": NAME}), \
                mock.patch.object(sa.sr, "load", return_value={"stateFile": str(own)}), \
                mock.patch.object(sys, "argv", ["state_answer.py", "--cwd", str(self.dir)]), \
                contextlib.redirect_stdout(buf):
            code = sa.main()
        self.assertEqual(code, 0)
        self.assertIn(str(own), buf.getvalue())
        self.assertNotIn("check the watcher", buf.getvalue())

    def test_newest_handoff_matches_only_own_slug(self):
        root = self.dir
        (root / ".claude").mkdir()
        (root / ".claude" / "orca-strator.json").write_text('{"files": {"handoffDir": "notes"}}')
        notes = root / "notes"
        notes.mkdir()
        for i, n in enumerate(["handoff-lane-v1-3-2.md", "handoff-lane-v1-38-9.md", "handoff-lane-v1-3-3.md"]):
            (notes / n).write_text("x")
            os.utime(notes / n, (1000 + i, 1000 + i))
        got = sa.newest_handoff(None, "Lane v1 3 #4 · page access", str(root))
        self.assertEqual(got.name, "handoff-lane-v1-3-3.md")


if __name__ == "__main__":
    unittest.main(verbosity=1)
