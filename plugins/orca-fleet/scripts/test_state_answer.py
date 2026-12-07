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
import state_prompt_hook as sph  # noqa: E402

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

    def test_owner_in_waiting_on_their_yes_is_handed_on(self):
        text = ("## Waiting on their yes\n"
                "- 'yes, copy them' (rules into the lane skill) | offered 1 Dec | owner: a plugin PR (Admiral) | item-70\n"
                "- run the hand test | sent 1 Dec | owner: Orchestrator data #2 | item-71\n"
                "- hand test on production | owner: Alex (own test) | item-72\n"
                "- \"Reply yes to send it\" | item-73\n")
        p = self.dir / "s.md"
        p.write_text(text)
        out, _ = sa.answer(p, NAME, None, now=NOW, people={"alex"})
        waiting = self.block(out, sa.WAITING, "Source:")
        self.assertNotIn("copy them", waiting)
        self.assertNotIn("run the hand test", waiting)
        self.assertIn("hand test on production", waiting)  # the person is never handed on
        self.assertIn("Reply yes to send it", waiting)
        handed = self.block(out, "Handed on, not ours:", "(")
        self.assertIn("- a plugin PR (Admiral): 'yes, copy them'", handed)
        self.assertIn("- Orchestrator data #2: run the hand test", handed)
        self.assertEqual(sa.key_of(" owner: a plugin PR (Admiral) "), ("owner", "a plugin PR (Admiral)"))
        self.assertIsNone(sa.key_of("to: do after lunch"))


SID = "11111111-2222-3333-4444-555555555555"


class PromptHook(unittest.TestCase):
    """state_prompt_hook.py: the state block at the prompt, the Stop check, the loop cap."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "state.md"
        self.state.write_text(NEW_FORMAT)
        self.rec = {"sessionId": SID, "name": NAME, "stateFile": str(self.state), "cwd": str(self.dir)}
        self.patches = [mock.patch.object(sph, "MARKER_DIR", self.dir / "markers"),
                        mock.patch.object(sa.sr, "load", side_effect=lambda sid: self.rec if sid == SID else {}),
                        mock.patch.object(sa.reporting, "this_session", side_effect=AssertionError("no ps walk"))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def prompt(self, text, sid=SID):
        return sph.on_prompt({"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": text,
                              "cwd": str(self.dir)})

    def stop(self, reply, sid=SID):
        return sph.on_stop({"hook_event_name": "Stop", "session_id": sid, "cwd": str(self.dir),
                            "last_assistant_message": reply})

    def expected(self):
        out, _ = sa.answer(self.state, NAME, None)
        return out

    def test_prompt_match(self):
        for p in ("Where are we? Give me a status in plain English, in the same language as before",
                  "what's the state?", "What is the state", "what are we waiting on?", "where are we", "Status",
                  "status.", "What\u2019s the state?", "/answer-buttons:status", "what's the status?",
                  "Where do we stand?"):
            self.assertTrue(sph.is_status_prompt(p), p)
        for p in ("status of PR 12?", "what's the state of the build?", "fix the status page", "",
                  "we are where we were", None, "Where are we? I think the deploy broke, check it",
                  "where are we on the import?"):
            self.assertFalse(sph.is_status_prompt(p), p)

    def test_status_prompt_injects_block_and_marker(self):
        out = self.prompt("what's the state?")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("verbatim", ctx)
        self.assertIn("\n\n" + sa.WAITING + "\n- ", ctx)
        self.assertIn("- \"Reply yes to send the reply", ctx)
        self.assertTrue(sph.marker_path(SID).is_file())

    def test_no_record_or_other_prompt_is_a_no_op(self):
        self.assertIsNone(self.prompt("where are we?", sid="no-such-session"))
        self.assertFalse(sph.marker_path("no-such-session").exists())
        self.rec = {"sessionId": SID, "name": "some solo session"}
        self.assertIsNone(self.prompt("where are we?"))
        self.assertFalse(sph.marker_path(SID).exists())
        self.rec = {"sessionId": SID, "name": NAME, "stateFile": str(self.state)}
        self.assertIsNone(self.prompt("build the next page"))
        self.assertIsNone(self.stop("Done."))  # no marker: never blocks

    def test_other_prompt_clears_marker(self):
        self.prompt("where are we?")
        self.assertTrue(sph.marker_path(SID).exists())
        self.prompt("thanks, carry on")
        self.assertFalse(sph.marker_path(SID).exists())

    def test_check_pass(self):
        self.prompt("where are we?")
        self.assertIsNone(self.stop(self.expected() + "\n\n**In progress**\n- x"))
        self.assertFalse(sph.marker_path(SID).exists())

    def test_check_fail_blocks_then_caps(self):
        self.prompt("where are we?")
        bad = "**In short:** all fine.\n**Waiting on you**\n- another fleet's merge"
        r1 = self.stop(bad)
        self.assertIn("State answer check failed", r1)
        self.assertIn("Block 1 of 2", r1)
        r2 = self.stop(bad)
        self.assertIn("Block 2 of 2", r2)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(self.stop(bad))  # never more than MAX_BLOCKS per prompt
        self.assertFalse(sph.marker_path(SID).exists())
        self.assertIsNone(self.stop(bad))

    def test_new_prompt_resets_the_cap(self):
        self.prompt("where are we?")
        self.stop("wrong")
        self.stop("wrong")
        self.prompt("where are we?")
        self.assertIn("Block 1 of 2", self.stop("wrong"))

    def test_unreadable_reply_passes(self):
        self.prompt("where are we?")
        self.assertIsNone(sph.on_stop({"session_id": SID, "transcript_path": str(self.dir / "missing.jsonl")}))
        self.assertFalse(sph.marker_path(SID).exists())

    def test_reply_from_transcript(self):
        self.prompt("where are we?")
        t = self.dir / "t.jsonl"
        lines = [{"type": "user", "message": {"content": "where are we?"}},
                 {"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me look."},
                                                               {"type": "tool_use", "name": "Bash"}]}},
                 {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}},
                 {"type": "assistant", "message": {"content": [{"type": "text", "text": self.expected()}]}}]
        t.write_text("\n".join(__import__("json").dumps(l) for l in lines))
        self.assertEqual(sph.last_reply(str(t)), self.expected())
        self.assertIsNone(sph.on_stop({"session_id": SID, "transcript_path": str(t)}))

    def test_state_file_changed_during_turn(self):
        self.prompt("where are we?")
        given = self.expected()
        self.state.write_text(NEW_FORMAT + "\n## Waiting on their yes\n- \"Reply yes to ship it\" | resumes: item-90\n")
        self.assertIsNone(self.stop(given))  # the block given at the prompt still counts

    def test_check_fails_on_added_waiting_rows(self):
        self.prompt("where are we?")
        exp = self.expected().splitlines()
        i = next(k for k, l in enumerate(exp) if l.startswith("Source: "))
        reply = "\n".join(exp[:i] + ["- Orchestrator data #2 merge of PR 9 (their fleet)"] + exp[i:])
        r = self.stop(reply)
        self.assertIn("added that are not in this session's state answer", r)
        self.assertIn("added", sa.check(reply, self.expected()))
        empty, _ = sa.answer(self._write(""), NAME, None)
        self.assertIn("added", sa.check(sa.NOTHING + "\n- another fleet's ask", empty))

    def _write(self, text):
        p = self.dir / "other.md"
        p.write_text(text)
        return p

    def test_marker_ttl(self):
        self.prompt("where are we?")
        m = sph.read_marker(SID)
        m["at"] -= sph.MARKER_TTL + 5
        sph.write_marker(SID, m)
        self.assertIsNone(self.stop("wrong"))
        self.assertFalse(sph.marker_path(SID).exists())
        self.assertLessEqual(sph.MARKER_TTL, 30 * 60)

    def test_stop_without_marker_imports_nothing(self):
        with mock.patch.dict(sys.modules, {"state_answer": None}):  # an import would raise
            self.assertIsNone(self.stop("anything"))

    def big_state(self, n, width):
        rows = "".join(f"- row {i:03d} " + "x" * width + f" | resumes: item-{i}\n" for i in range(n))
        self.state.write_text("## Waiting on their yes\n" + rows + "## Work in flight\n"
                              + "".join(f"- step {i} " + "y" * 800 + "\n" for i in range(60)))

    def test_over_cap_keeps_waiting_block_only(self):
        self.big_state(5, 100)
        full = self.expected()
        self.assertGreater(len(full), 10000)
        ctx = self.prompt("where are we?")["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), sph.CONTEXT_CAP)
        self.assertIn("- row 004", ctx)
        self.assertNotIn("step 1", ctx)
        self.assertIn(f"run state_answer.py --session {SID}", ctx)
        injected = sph.read_marker(SID)["expected"]
        self.assertIsNone(self.stop(injected + "\n**In progress**\n- x"))

    def test_over_cap_shortens_long_rows(self):
        self.big_state(20, 1000)
        ctx = self.prompt("where are we?")["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), sph.CONTEXT_CAP)
        injected = sph.read_marker(SID)["expected"]
        rows = [l for l in injected.splitlines() if l.startswith("- row")]
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(len(r) <= sa.ROW_MAX and r.endswith(sa.TRUNC) for r in rows))
        self.assertIsNone(self.stop(injected))
        self.prompt("where are we?")
        full = self.expected()  # the full rows also pass: they start with the shortened ones
        self.assertIsNone(self.stop(full))
        self.prompt("where are we?")
        self.assertIn("left out", self.stop("\n".join(injected.splitlines()[:5])))

    def test_over_cap_drops_rows_that_do_not_fit(self):
        self.big_state(60, 1000)
        ctx = self.prompt("where are we?")["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), sph.CONTEXT_CAP)
        injected = sph.read_marker(SID)["expected"]
        self.assertRegex(injected, r"- \(\d+ more Waiting on you row\(s\) not shown: run state_answer.py --session ")
        self.assertIsNone(self.stop(injected))

    def test_main_never_crashes(self):
        for stdin in ("", "not json", "[]", '{"hook_event_name": "Stop"}', '{"hook_event_name": "UserPromptSubmit"}'):
            with mock.patch.object(sys, "stdin", io.StringIO(stdin)), contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(sph.main(), 0)
        with mock.patch.object(sph, "on_prompt", side_effect=RuntimeError("boom")), \
                mock.patch.object(sys, "stdin", io.StringIO('{"session_id": "x", "prompt": "status"}')), \
                contextlib.redirect_stderr(io.StringIO()) as e:
            self.assertEqual(sph.main(), 0)
        self.assertIn("boom", e.getvalue())

    def test_main_blocks_with_exit_2(self):
        self.prompt("where are we?")
        stdin = '{"hook_event_name": "Stop", "session_id": "%s", "last_assistant_message": "nope"}' % SID
        with mock.patch.object(sys, "stdin", io.StringIO(stdin)), contextlib.redirect_stderr(io.StringIO()) as e:
            self.assertEqual(sph.main(), 2)
        self.assertIn("State answer check failed", e.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=1)
