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
- ANSWERED 09:30 | "rename the board" | asked 09:00 (msg bbbbbbbb)
- Done when: the board shows both lists | 2 of 3 lines hold | item-13
- closed PR #5 and opened #6, still open | item-17
- answered partly, waits on the rest | resumes: item-18 rest | item-18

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
        row = next(l for l in lines if "Reply yes to send the reply" in l)
        self.assertIn("(our item-12 reply stops until you answer)", row)
        self.assertLess(lines.index(row), next(i for i, l in enumerate(lines) if l.startswith("Source: ")))
        self.assertIn("2026-12-06 12:00 UTC", self.block(out, "Source:", "**In hand**"))

    def test_owner_rows_and_closed_rows(self):
        out, _ = self.run_on(NEW_FORMAT)
        handed = self.block(out, "Handed on, not ours:", "(")
        self.assertIn("- Orchestrator data #2: moved the import to the data fleet | item-14", handed)
        self.assertNotIn("predecessor", handed)  # the same line's earlier #n is ours
        self.assertIn("my predecessor's check", self.block(out, "**In hand**", "Sent to"))
        self.assertNotIn("rename the board", out)
        self.assertIn("(1 done, answered or closed row(s) left out)", out)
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
        waiting = self.block(out, sa.WAITING, "Source:")
        self.assertEqual(out.splitlines()[0], sa.WAITING)  # a keyless yes still owed is waiting on you
        self.assertIn("- \"Reply yes to switch on the check\" | jobs.json stays off | asked 08:10 | item-20 "
                      + sa.NO_KEY, waiting)
        self.assertNotIn("continues without it", out)
        in_hand = self.block(out, "**In hand**", "Sent to")
        self.assertIn("- Asked: new | \"check the watcher\"", in_hand)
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
        self.assertIn("handoff-orchestrator-sync-3.md read", self.block(out, "Source:", "**In hand**"))
        self.assertIn("\"Reply yes to close item-30\"", self.block(out, sa.WAITING, "Source:"))
        self.assertNotIn("Reply yes to ...", out)  # template example rows are skipped
        self.assertNotIn("Asked at", out)  # header rows are skipped
        self.assertIn("- Sent to Orchestrator onboarding #11: item-31 ticket fix | 08:45 | busy | no",
                      self.block(out, "Sent to other sessions:", "Handed on"))

    def test_closed_filter_only_status_word_first(self):
        out, _ = self.run_on(NEW_FORMAT)
        self.assertIn("Done when: the board shows both lists", self.block(out, "**In hand**", "Sent to"))
        self.assertIn("closed PR #5 and opened #6, still open", self.block(out, "**In hand**", "Sent to"))
        self.assertIn("answered partly, waits on the rest", self.block(out, sa.WAITING, "Source:"))
        for first in ("DONE merged", "ANSWERED: yes", "Closed ~10:00", "Resolved: by #6", "DROPPED"):
            self.assertTrue(sa.is_closed([first], {}), first)
        for first in ("Done when x", "done later", "closed PR #5", "Closedown plan", "Answered partly"):
            self.assertFalse(sa.is_closed([first], {}), first)
        self.assertFalse(sa.is_closed(["DONE merged"], {"resumes": "item-1"}))

    def test_closed_count_only_printed_sections(self):
        out, _ = self.run_on("## Decisions\n- DONE x\n## Work in flight\n- DONE y\n")
        self.assertIn("(1 done, answered or closed row(s) left out)", out)

    def test_owner_person_with_resumes_is_waiting(self):
        text = "## Work in flight\n- pick the import date | owner: the person | resumes: item-40 import\n" \
               "- choose the name | owner: Alex | resumes: item-41\n"
        out, _ = self.run_on(text)
        p = self.dir / "s.md"
        p.write_text(text)
        out, _ = sa.answer(p, NAME, None, now=NOW, people={"alex"})
        waiting = self.block(out, sa.WAITING, "Source:")
        self.assertIn("pick the import date (our item-40 import stops", waiting)
        self.assertIn("choose the name (our item-41 stops", waiting)
        self.assertIn("Handed on, not ours:\n- none", out)

    def test_key_only_as_whole_short_field(self):
        text = "## Work in flight\n- to: do after lunch | tidy the notes | item-50\n" \
               "- check \"to: Lane 4\" wording | item-51\n" \
               "- to: \"Lane 4\" | item-52\n"
        out, _ = self.run_on(text)
        self.assertEqual(out.splitlines()[0], sa.NOTHING)
        self.assertIn("Sent to other sessions:\n- none", out)
        in_hand = self.block(out, "**In hand**", "Sent to")
        self.assertIn("to: do after lunch | tidy the notes", in_hand)
        self.assertEqual(sa.key_of(" to: Lane v1 4 #2 "), ("to", "Lane v1 4 #2"))
        self.assertIsNone(sa.key_of("resumes: is it ok?"))

    def test_keys_on_continuation_lines(self):
        text = "## Waiting on their yes\n- \"Reply yes to send it\" | draft x.md\n" \
               "  | resumes: item-60 send\n" \
               "## Questions to others\n- asked 10:00 | which table?\n    to: Orchestrator data #2\n"
        out, _ = self.run_on(text)
        self.assertIn("(our item-60 send stops until you answer)", self.block(out, sa.WAITING, "Source:"))
        self.assertNotIn(sa.NO_KEY, out)
        self.assertIn("- Sent to Orchestrator data #2: asked 10:00 | which table?, our work continues", out)

    def test_in_hand_cap(self):
        text = "## Work in flight\n" + "".join(f"- step {i}\n" for i in range(20))
        out, _ = self.run_on(text)
        in_hand = self.block(out, "**In hand**", "Sent to")
        self.assertIn("- step 14", in_hand)
        self.assertNotIn("- step 15", in_hand)
        self.assertIn("(5 more in ", in_hand)

    def test_check_mode(self):
        out, _ = self.run_on(NEW_FORMAT)
        self.assertIsNone(sa.check(out + "\n\nfollow-up text", out))
        self.assertIn("first line", sa.check("Blocking: Orchestrator x\n" + out, out))
        self.assertIn("left out", sa.check(sa.WAITING + "\nSource: x", out))
        self.assertIn("empty", sa.check("", out))
        empty, _ = self.run_on("")
        self.assertIsNone(sa.check(empty, empty))
        self.assertIsNotNone(sa.check(sa.WAITING + ": none really", empty))

    def test_check_cli(self):
        own = self.dir / "own.md"
        own.write_text(NEW_FORMAT)
        reply = self.dir / "reply.md"
        reply.write_text("Blocking first\n")
        buf = io.StringIO()
        with mock.patch.object(sa.reporting, "this_session", return_value={"sessionId": "abc", "name": NAME}), \
                mock.patch.object(sa.sr, "load", return_value={"stateFile": str(own)}), \
                mock.patch.object(sys, "argv", ["state_answer.py", "--check", str(reply), "--cwd", str(self.dir)]), \
                contextlib.redirect_stdout(buf):
            code = sa.main()
        self.assertEqual(code, 1)
        self.assertTrue(buf.getvalue().startswith("REJECTED"))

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
