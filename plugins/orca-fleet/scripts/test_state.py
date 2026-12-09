#!/usr/bin/env python3
"""Tests for the state file pieces: transcript.py, session_record.py, state_hook.py, state_audit.py.

Run: python3 -I plugins/orca-fleet/scripts/test_state.py
Records and logs go to a temporary folder; nothing in ~/.config is touched.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import session_record as sr  # noqa: E402
import state_audit  # noqa: E402
import state_hook  # noqa: E402
import transcript  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-8888-7777-6666-555555555555"


def line(**d):
    return json.dumps(d)


def typed(uuid, text, ts, sid=SID, kind="human"):
    return line(type="user", uuid=uuid, sessionId=sid, timestamp=ts, origin={"kind": kind},
                message={"role": "user", "content": text})


LINES = [
    typed("aaaaaaaa-1", "please keep the dashboard hourly", "2026-11-30T10:00:00Z"),
    typed("bbbbbbbb-1", "<command-name>/orca-fleet:join-lane</command-name>", "2026-11-30T10:01:00Z"),
    typed("cccccccc-1", "<system-reminder>noise</system-reminder>", "2026-11-30T10:02:00Z"),
    typed("dddddddd-1", "peer text", "2026-11-30T10:03:00Z", kind="peer"),
    typed("eeeeeeee-1", "/plugin cmd", "2026-11-30T10:04:00Z", kind="plugin"),
    line(type="attachment", uuid="ffffffff-1", sessionId=SID, timestamp="2026-11-30T10:05:00Z",
         attachment={"type": "queued_command", "prompt": "meanwhile can we continue", "source_uuid": "12345678-q",
                     "origin": {"kind": "human"}, "commandMode": "prompt"}),
    line(type="attachment", uuid="ffffffff-2", sessionId=SID, timestamp="2026-11-30T10:05:30Z",
         attachment={"type": "queued_command", "prompt": "<task-notification>x", "commandMode": "task-notification"}),
    typed("abababab-1", "meanwhile can we continue", "2026-11-30T10:06:00Z"),  # queued copy, dropped
    typed("babababa-1", "yes", "2026-11-30T10:06:10Z"),
    typed("bcbcbcbc-1", "yes", "2026-11-30T10:06:20Z"),  # a second, separate yes: kept
    line(type="user", uuid="cdcdcdcd-1", sessionId=SID, timestamp="2026-11-30T10:07:00Z",
         toolUseResult={"questions": [], "answers": {"Merge #4?": "Wait for my yes"},
                        "annotations": {"Merge #4?": {"notes": "after the demo check"}}},
         message={"role": "user", "content": [{"type": "tool_result", "content": "x"}]}),
    typed("efefefef-1", "copied history of another session", "2026-11-30T10:08:00Z", sid=OTHER),
    typed("a1a1a1a1-1", "<system-reminder>r</system-reminder>\nwhy did you not ask me?", "2026-11-30T10:09:00Z"),
]


class Transcript(unittest.TestCase):
    def test_collects_only_his_messages(self):
        msgs = transcript.messages_from_lines(LINES, SID)
        self.assertEqual([m["id"] for m in msgs],
                         ["aaaaaaaa", "12345678", "babababa", "bcbcbcbc", "cdcdcdcd", "a1a1a1a1"])
        self.assertEqual([m["kind"] for m in msgs], ["typed", "queued", "typed", "typed", "button", "typed"])
        self.assertEqual(msgs[5]["text"], "why did you not ask me?")
        self.assertTrue(msgs[4]["text"].startswith("Wait for my yes (note: after the demo check)"))

    def test_since(self):
        msgs = transcript.messages_from_lines(LINES, SID, since="2026-11-30T10:06:30Z")
        self.assertEqual([m["id"] for m in msgs], ["cdcdcdcd", "a1a1a1a1"])

    def test_real_path_dedupe(self):
        with tempfile.TemporaryDirectory() as home:
            a = Path(home, ".claude", "projects", "p")
            a.mkdir(parents=True)
            Path(a, f"{SID}.jsonl").write_text("\n".join(LINES))
            os.symlink(Path(home, ".claude"), Path(home, ".claude-twin"))
            with mock.patch.object(Path, "home", return_value=Path(home)), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
                self.assertEqual(len(transcript.find_transcripts(SID)), 1)


class Names(unittest.TestCase):
    def test_base_slug_and_role(self):
        self.assertEqual(sr.base_slug("Lane v1 38 #4 · page access"), "lane-v1-38")
        self.assertEqual(sr.base_slug("Orchestrator structure #3"), "orchestrator-structure")
        self.assertEqual(sr.role_of("Lane v1 38 #4 · page access"), "lane")
        self.assertEqual(sr.role_of("Admiral #20"), "admiral")
        self.assertEqual(sr.role_of("sprint 26 orchestrator"), "solo")
        self.assertEqual(sr.role_of(None), "solo")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patches = [mock.patch.object(sr, "RECORDS_DIR", root / "records"),
                        mock.patch.object(state_hook, "LOG", root / "log.txt"),
                        mock.patch.object(state_hook, "accounts", return_value={})]
        for p in self.patches:
            p.start()
        self.project = root / "proj"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "orca-strator.json").write_text(json.dumps(
            {"files": {"handoffDir": "notes"}, "stateFile": {"standingYesKinds": ["ticket replies"]}}))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()


class StateFile(Tmp):
    def test_state_file_path_from_name(self):
        p = sr.state_file_for("Lane structure 680 #2 · state file", str(self.project))
        self.assertEqual(p, self.project.resolve() / "notes" / "state" / "lane-structure-680.md")
        self.assertIsNone(sr.state_file_for("random chat", str(self.project)))

    def test_new_from_template(self):
        with mock.patch("sys.stdout", io.StringIO()):
            state_hook.cmd_new("Lane structure 680 #1 · state file", str(self.project))
        text = (self.project / "notes" / "state" / "lane-structure-680.md").read_text()
        self.assertTrue(text.startswith("# State: Lane structure 680"))
        self.assertEqual([b for _, b in state_hook.sections(text)], [""] * 10)


def epoch(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


KINDS = ["Ticket replies"]


class StandingYes(unittest.TestCase):
    YES = f"- ticket replies | 'go ahead' (msg aaaaaaaa) | session {SID[:8]} | given 2026-11-30T10:00:00Z"

    def test_live_only_after_compact_same_session_after_fresh_start(self):
        fresh = epoch("2026-11-30T09:00:00Z")
        self.assertTrue(state_hook.yes_is_live(self.YES, SID, "compact", fresh, KINDS))
        for src in ("startup", "resume", "clear"):
            self.assertFalse(state_hook.yes_is_live(self.YES, SID, src, fresh, KINDS))

    def test_kind_not_allowed_expires(self):
        wide = f"- send every email without asking | x | session {SID[:8]} | given 2026-11-30T10:00:00Z"
        self.assertFalse(state_hook.yes_is_live(wide, SID, "compact", 0, KINDS))
        self.assertFalse(state_hook.yes_is_live(self.YES, SID, "compact", 0, []))

    def test_predecessor_yes_expires(self):
        self.assertFalse(state_hook.yes_is_live(self.YES, OTHER, "compact", 0, KINDS))

    def test_yes_before_seat_move_expires(self):
        moved = epoch("2026-11-30T11:00:00Z")  # resume after the yes reset the fresh start
        self.assertFalse(state_hook.yes_is_live(self.YES, SID, "compact", moved, KINDS))

    def test_line_without_session_or_time_expires(self):
        self.assertFalse(state_hook.yes_is_live("- ticket replies | go", SID, "compact", 0, KINDS))


STATE = f"""# State: Lane x 1

## Open asks (their words)
- new | please keep the dashboard hourly | asked 10:00 (msg aaaaaaaa) | open

## Waiting on their yes
<!-- nothing -->

## Standing yeses
{StandingYes.YES}

## Reviewed, no ask
- msg cdcdcdcd checked 10:10
"""


class Render(unittest.TestCase):
    def test_only_open_sections_and_yes_split(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(STATE)
        try:
            out = state_hook.render(f.name, SID, "startup", 0)
            self.assertIn("## Open asks", out)
            self.assertNotIn("Waiting on their yes", out)
            self.assertIn("Expired standing yeses", out)
            self.assertNotIn("LIVE", out)
            live = state_hook.render(f.name, SID, "compact", epoch("2026-11-30T09:00:00Z"), kinds=KINDS)
            self.assertIn("LIVE", live)
            capped = state_hook.render(f.name, SID, "startup", 0, cap=120)
            self.assertIn("Cut for space", capped)
        finally:
            os.unlink(f.name)

    LONG = ("## Open asks\n" + "".join(f"- new | ask number {i} with some words to fill the line | open\n" for i in range(200))
            + "\n## Waiting on their yes\n- Reply yes to merge #9 | PR 9 | asked 10:00 | resumes: merge\n"
            + "- Reply yes to send the draft | draft.md | asked 10:05 | resumes: email\n"
            + "\n## Work in flight\n- build the gate | pushed | open PR | S9-1\n  continued detail line\n"
            + "- DONE old step | merged | none | S9-0\n"
            + "\n## Decisions\n- 7 Dec | scope | only BTL | his words (msg abcd1234) | S9-2\n"
            + "\n## Rules learned\n- ask before email | his words (msg abcd1235) | skill x\n")

    def render_long(self, source="compact", cap=state_hook.CAP):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(self.LONG)
        try:
            return state_hook.render(f.name, SID, source, 0, cap=cap), f.name
        finally:
            os.unlink(f.name)

    def test_priority_order_and_newest_open_asks_first(self):
        out, _ = self.render_long()
        order = [out.index(h) for h in ("## Waiting on their yes", "## Work in flight", "## Decisions",
                                        "## Rules learned", "## Open asks (newest first)")]
        self.assertEqual(order, sorted(order))
        self.assertLess(out.index("ask number 199"), out.index("ask number 198"))
        self.assertIn("continued detail line", out)
        self.assertNotIn("DONE old step", out)

    def test_cut_is_named_and_waiting_never_cut(self):
        out, path = self.render_long(cap=1600)
        self.assertIn("Reply yes to merge #9", out)
        self.assertIn("Reply yes to send the draft", out)
        self.assertIn("Cut for space: ", out)
        self.assertRegex(out, r"Open asks \(newest first\): \d+ row\(s\)")
        self.assertIn(f"Read {path} for the rest", out)
        tiny, _ = self.render_long(cap=700)
        self.assertIn("Reply yes to merge", tiny)
        self.assertIn("Reply yes to send", tiny)

    def test_compaction_tells_session_to_read_whole_file(self):
        out, path = self.render_long("compact")
        self.assertIn("read the whole file", out)
        start, _ = self.render_long("startup")
        self.assertNotIn("read the whole file", start)

    def test_every_section_shows_its_newest_rows_before_old_asks(self):
        out, _ = self.render_long(cap=2400)
        for h in ("Waiting on their yes", "Work in flight", "Decisions", "Rules learned", "Open asks"):
            self.assertIn(f"## {h}", out)
        self.assertIn("ask number 199", out)
        self.assertNotIn("ask number 0 ", out)

    def test_output_stays_under_hook_limit(self):
        big = self.LONG.replace("## Waiting on their yes\n", "## Waiting on their yes\n" + "".join(
            f"- Reply yes to item {i} | {'detail ' * 60} | resumes: x\n" for i in range(40)))
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(big)
        try:
            out = state_hook.render(f.name, SID, "compact", 0)
        finally:
            os.unlink(f.name)
        self.assertLess(len(out), 10000)
        for i in range(40):
            self.assertIn(f"Reply yes to item {i} ", out)

    def test_newest_first_reads_dates_for_prepended_files(self):
        pre = ("## Open asks\n- new | 7 Dec newest ask | open\n- new | 6 Dec middle | open\n- new | 29 Nov oldest | open\n"
               "\n## Decisions\n- 30 Nov | old | x\n- 7 Dec | new | y\n- [DONE 4 Dec] 3 Dec | x | moved\n")
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(pre)
        try:
            out = state_hook.render(f.name, SID, "startup", 0)
        finally:
            os.unlink(f.name)
        self.assertLess(out.index("7 Dec newest"), out.index("29 Nov oldest"))
        self.assertLess(out.index("7 Dec | new"), out.index("30 Nov | old"))
        self.assertNotIn("[DONE 4 Dec]", out)
        self.assertIn("1 closed row(s) left out", out)

    def render_text(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(text)
        try:
            return state_hook.render(f.name, SID, "startup", 0)
        finally:
            os.unlink(f.name)

    def test_waiting_row_with_a_bracket_is_never_dropped(self):
        out = self.render_text("## Waiting on their yes\n- Reply yes to ship part 2 (part 1 [DONE 3 Dec]) | resumes: ship\n"
                               "\n## Decisions\n- 7 Dec | see [DONE later] in text | kept\n- (moved 7 Dec) [ANSWERED 7 Dec] old | gone\n")
        self.assertIn("Reply yes to ship part 2", out)
        self.assertIn("see [DONE later] in text", out)
        self.assertNotIn("[ANSWERED 7 Dec] old", out)

    def test_newest_first_across_the_year_turn(self):
        for rows in (("2 Jan", "28 Dec", "30 Nov"), ("2027-01-02", "2026-12-28", "2026-11-30")):
            text = "## Open asks\n" + "".join(f"- {d} | ask {d} | open\n" for d in rows)
            out = self.render_text(text)
            self.assertLess(out.index(f"ask {rows[0]}"), out.index(f"ask {rows[2]}"), rows)
            text = "## Open asks\n" + "".join(f"- {d} | ask {d} | open\n" for d in rows[::-1])
            out = self.render_text(text)
            self.assertLess(out.index(f"ask {rows[0]}"), out.index(f"ask {rows[2]}"), rows)

    def test_default_cap_keeps_every_section_header(self):
        out, _ = self.render_long()
        for h in ("Waiting on their yes", "Work in flight", "Decisions", "Rules learned", "Open asks"):
            self.assertIn(f"## {h}", out)


class Hook(Tmp):
    def run_hook(self, source, env, pid_name="Lane structure 680 #1 · state file", pid_sid=None):
        stdin = json.dumps({"session_id": SID, "source": source, "cwd": str(self.project)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value={"name": pid_name, "sessionId": pid_sid or SID}):
            return state_hook.run_hook(stdin, env)

    def test_env_sets_state_file_and_record(self):
        sf = self.project / "s.md"
        sf.write_text(STATE)
        out = self.run_hook("startup", {"ORCA_STATE_FILE": str(sf), "ORCA_ROLE": "lane", "ORCA_FLEET": "structure",
                                        "ORCA_PREVIOUS_SESSION": OTHER})
        rec = sr.load(SID)
        self.assertEqual((rec["stateFile"], rec["role"], rec["fleet"], rec["previousSessionId"]),
                         (str(sf), "lane", "structure", OTHER))
        self.assertIn("Open asks", out["hookSpecificOutput"]["additionalContext"])

    def test_name_fallback_and_worktree_kept(self):
        sf = self.project / "notes" / "state" / "lane-structure-680.md"
        sf.parent.mkdir(parents=True)
        sf.write_text(STATE)
        sr.update(SID, worktree={"path": "/wt", "branch": "b"})
        self.run_hook("resume", {})
        rec = sr.load(SID)
        self.assertEqual(rec["stateFile"], str(sf.resolve()))
        self.assertEqual(rec["worktree"], {"path": "/wt", "branch": "b"})
        self.assertEqual(rec["role"], "lane")

    def test_compact_keeps_fresh_start(self):
        sf = self.project / "s.md"
        sf.write_text(STATE)
        self.run_hook("startup", {"ORCA_STATE_FILE": str(sf)})
        sr.update(SID, lastFreshStartAt=int(epoch("2026-11-30T09:00:00Z")))
        out = self.run_hook("compact", {})
        self.assertEqual(sr.load(SID)["lastFreshStartAt"], int(epoch("2026-11-30T09:00:00Z")))
        self.assertIn("LIVE", out["hookSpecificOutput"]["additionalContext"])
        out = self.run_hook("resume", {})
        self.assertNotIn("LIVE", out["hookSpecificOutput"]["additionalContext"])

    def test_solo_session_silent(self):
        self.assertIsNone(self.run_hook("startup", {}, pid_name="some chat"))
        self.assertEqual(sr.load(SID)["role"], "solo")

    def test_ancestor_pid_record_not_taken(self):
        sf = self.project / "notes" / "state" / "lane-structure-680.md"
        sf.parent.mkdir(parents=True)
        sf.write_text(STATE)
        self.assertIsNone(self.run_hook("startup", {}, pid_sid=OTHER))
        self.assertEqual(sr.load(SID)["role"], "solo")

    def test_not_utf8_state_file(self):
        sf = self.project / "s.md"
        sf.write_bytes(b"## Open asks (their words)\n- caf\xe9\n")
        out = self.run_hook("startup", {"ORCA_STATE_FILE": str(sf)})
        self.assertIn("Open asks", out["hookSpecificOutput"]["additionalContext"])

    def test_clear_links_to_session_before(self):
        sf = self.project / "s.md"
        sf.write_text(STATE)
        sr.update(OTHER, pid=4242, stateFile=str(sf), role="lane", name="Lane x 1")
        stdin = json.dumps({"session_id": SID, "source": "clear", "cwd": str(self.project)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value={"name": "Lane x 1", "sessionId": OTHER, "pid": 4242}):
            out = state_hook.run_hook(stdin, {"ORCA_PREVIOUS_SESSION": "stale"})
        rec = sr.load(SID)
        self.assertEqual((rec["previousSessionId"], rec["stateFile"]), (OTHER, str(sf)))
        self.assertIn("Open asks", out["hookSpecificOutput"]["additionalContext"])

    def test_headless_child_does_not_take_parent_pid(self):
        stdin = json.dumps({"session_id": SID, "source": "startup", "cwd": str(self.project)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value={"name": "Lane x 1", "sessionId": OTHER, "pid": 777}):
            state_hook.run_hook(stdin, {})
        self.assertNotIn("pid", sr.load(SID))

    def test_compactions_counted_and_autocompact_recorded(self):
        stdin = lambda src: json.dumps({"session_id": SID, "source": src, "cwd": str(self.project)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value={"name": "Admiral #9", "sessionId": SID, "pid": 55}), \
                mock.patch.object(state_hook, "autocompact_of", return_value=550000):
            state_hook.run_hook(stdin("startup"), {})
            state_hook.run_hook(stdin("compact"), {})
            state_hook.run_hook(stdin("compact"), {})
        rec = sr.load(SID)
        self.assertEqual((rec["autocompact"], rec["compactions"]), (550000, 2))

    def test_trial_window_survives_a_resume_without_the_flag(self):
        stdin = lambda src: json.dumps({"session_id": SID, "source": src, "cwd": str(self.project)})
        who = {"name": "Admiral #9", "sessionId": SID, "pid": 55}
        with mock.patch.object(state_hook.reporting, "this_session", return_value=who):
            with mock.patch.object(state_hook, "autocompact_of", return_value=550000):
                state_hook.run_hook(stdin("startup"), {})
            with mock.patch.object(state_hook, "autocompact_of", return_value=None):
                state_hook.run_hook(stdin("resume"), {})
        rec = sr.load(SID)
        self.assertEqual((rec["autocompact"], rec["trialWindow"]), (None, 550000))

    def test_trial_report_is_answers_from_config(self):
        import trial_report
        cfg = self.project / ".claude" / "orca-strator.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        old = cfg.read_text() if cfg.exists() else None
        data = json.loads(old) if old else {}
        data["compactTrial"] = {"window": 550000, "roles": ["admiral"], "fleets": ["structure"]}
        cfg.write_text(json.dumps(data))
        self.assertEqual(trial_report.in_trial("Admiral #3", str(self.project)), 550000)
        self.assertEqual(trial_report.in_trial("Orchestrator structure #4", str(self.project)), 550000)
        self.assertIsNone(trial_report.in_trial("Lane structure 680 #2", str(self.project)))

    def test_lane_never_gets_a_trial_window(self):
        stdin = json.dumps({"session_id": SID, "source": "startup", "cwd": str(self.project)})
        who = {"name": "Lane structure 9 #2", "sessionId": SID, "pid": 55}
        with mock.patch.object(state_hook.reporting, "this_session", return_value=who), \
                mock.patch.object(state_hook, "autocompact_of", return_value=550000):
            state_hook.run_hook(stdin, {})
        self.assertNotIn("trialWindow", sr.load(SID))
        self.assertIsNone(sr.trial_session_window("Lane structure 9 #2", str(self.project), {"trialWindow": 550000}))

    def test_config_decides_over_the_record(self):
        cfg = self.project / ".claude" / "orca-strator.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(cfg.read_text()) if cfg.exists() else {}
        data.pop("compactTrial", None)
        cfg.write_text(json.dumps(data))
        self.assertIsNone(sr.trial_session_window("Admiral #3", str(self.project), {"trialWindow": 550000}))
        data["compactTrial"] = {"window": "abc", "roles": ["admiral"]}
        cfg.write_text(json.dumps(data))
        self.assertIsNone(sr.trial_window("Admiral #3", str(self.project)))

    def test_trial_compactions_and_start_recorded(self):
        stdin = lambda src: json.dumps({"session_id": SID, "source": src, "cwd": str(self.project)})
        who = {"name": "Admiral #9", "sessionId": SID, "pid": 55}
        with mock.patch.object(state_hook.reporting, "this_session", return_value=who):
            with mock.patch.object(state_hook, "autocompact_of", return_value=None):
                state_hook.run_hook(stdin("startup"), {})
                state_hook.run_hook(stdin("compact"), {})  # before the trial: not counted in it
            with mock.patch.object(state_hook, "autocompact_of", return_value=550000):
                state_hook.run_hook(stdin("resume"), {})
                state_hook.run_hook(stdin("compact"), {})
        rec = sr.load(SID)
        self.assertEqual((rec["compactions"], rec["trialCompactions"]), (2, 1))
        self.assertTrue(rec["trialSince"])

    def _trial_cfg(self, **extra):
        cfg = self.project / ".claude" / "orca-strator.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(cfg.read_text()) if cfg.exists() else {}
        data["compactTrial"] = dict({"window": 550000, "roles": ["admiral"], "fleets": ["structure"]}, **extra)
        cfg.write_text(json.dumps(data))

    def test_trial_limits_defaults_and_bad_values(self):
        self._trial_cfg()
        self.assertEqual(sr.trial_limits(str(self.project)), (8, 7))
        self._trial_cfg(maxCompactions=5, days=3)
        self.assertEqual(sr.trial_limits(str(self.project)), (5, 3))
        self._trial_cfg(maxCompactions="x", days=-2)
        self.assertEqual(sr.trial_limits(str(self.project)), (8, 7))

    def test_trial_end_is_total_across_sessions_or_days(self):
        import trial_report
        self._trial_cfg()
        start = "2026-12-01T09:00:00+00:00"
        t0 = transcript.parse_time(start).timestamp()
        r = [{"trialSince": start, "trial_compactions": 5}, {"trialSince": "2026-12-02T09:00:00+00:00", "trial_compactions": 2}]
        e = trial_report.end_state(r, str(self.project), now=t0 + 2 * 86400)
        self.assertEqual((e["total"], e["day"], e["ended"]), (7, 3, False))
        self.assertIn("running, compactions 7 of 8 in total, day 3 of 7", trial_report.end_line(e))
        r[1]["trial_compactions"] = 3  # 8 in total: ends though each session is below 8
        e = trial_report.end_state(r, str(self.project), now=t0 + 2 * 86400)
        self.assertTrue(e["ended"])
        self.assertIn("ENDED", trial_report.end_line(e))
        r[1]["trial_compactions"] = 0
        e = trial_report.end_state(r, str(self.project), now=t0 + 7 * 86400)
        self.assertEqual((e["ended"], e["reason"]), (True, "7 days have passed"))
        e = trial_report.end_state([], str(self.project))
        self.assertFalse(e["started"] or e["ended"])
        self.assertIn("Not started", trial_report.end_line(e))

    def test_old_record_counts_all_compactions(self):
        import trial_report
        self.assertEqual(trial_report.trial_compactions({"trialWindow": 550000, "compactions": 3}), 3)
        self.assertEqual(trial_report.trial_compactions({"trialWindow": 550000, "compactions": 3, "trialSince": "x"}), 0)
        self.assertEqual(trial_report.trial_compactions({"autocompact": 200000, "compactions": 9}), 0)

    def test_old_trial_record_keeps_its_count_after_a_compaction(self):
        import trial_report
        sr.save({"sessionId": SID, "name": "Admiral #9", "cwd": str(self.project), "trialWindow": 550000,
                 "compactions": 3, "startedAt": 1700000000})
        stdin = json.dumps({"session_id": SID, "source": "compact", "cwd": str(self.project)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value={"name": "Admiral #9", "sessionId": SID, "pid": 55}):
            state_hook.run_hook(stdin, {})
        rec = sr.load(SID)
        self.assertEqual((rec["compactions"], rec["trialCompactions"], rec["trialSince"]), (4, 4, 1700000000))
        self.assertEqual(trial_report.trial_compactions(rec), 4)

    def test_old_trial_record_keeps_its_count_after_a_resume(self):
        import trial_report
        sr.save({"sessionId": SID, "name": "Admiral #9", "cwd": str(self.project), "trialWindow": 550000, "compactions": 3})
        stdin = lambda src: json.dumps({"session_id": SID, "source": src, "cwd": str(self.project)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value={"name": "Admiral #9", "sessionId": SID, "pid": 55}), \
                mock.patch.object(state_hook, "autocompact_of", return_value=550000):
            state_hook.run_hook(stdin("resume"), {})
            self.assertEqual(trial_report.trial_compactions(sr.load(SID)), 3)
            state_hook.run_hook(stdin("compact"), {})
        self.assertEqual(trial_report.trial_compactions(sr.load(SID)), 4)

    def test_report_total_from_records_this_project_and_trial_only(self):
        import trial_report
        self._trial_cfg()
        other = Path(self.tmp.name) / "other"
        (other / ".claude").mkdir(parents=True)
        (other / ".claude" / "orca-strator.json").write_text("{}")
        now = int(datetime.now(timezone.utc).timestamp())
        base = {"cwd": str(self.project), "trialWindow": 550000, "trialSince": now - 3600}
        sr.save(dict(base, sessionId=SID, name="Admiral #9", trialCompactions=5))
        sr.save(dict(base, sessionId=OTHER, name="Orchestrator structure #4", trialCompactions=2))
        sr.save({"sessionId": "aaaaaaaa-0000-0000-0000-000000000001", "name": "Lane structure 9 #2",
                 "cwd": str(self.project), "autocompact": 200000, "compactions": 9})
        sr.save(dict(base, sessionId="aaaaaaaa-0000-0000-0000-000000000002", name="Admiral #1",
                     cwd=str(other), trialCompactions=8, trialSince=now - 30 * 86400))
        r = trial_report.rows(0, str(self.project))
        self.assertEqual(sorted(x["name"] for x in r), ["Admiral #9", "Lane structure 9 #2", "Orchestrator structure #4"])
        e = trial_report.end_state(r, str(self.project))
        self.assertEqual((e["total"], e["day"], e["ended"]), (7, 1, False))
        sr.save(dict(base, sessionId=OTHER, name="Orchestrator structure #4", trialCompactions=3))
        e = trial_report.end_state(trial_report.rows(0, str(self.project)), str(self.project))
        self.assertTrue(e["ended"])  # 5 + 3 = 8 in total, though each is below 8
        self.assertIn("ENDED", trial_report.end_line(e))

    def test_ended_shows_even_without_a_start(self):
        import trial_report
        self._trial_cfg()
        e = trial_report.end_state([{"trial_compactions": 8}], str(self.project))
        self.assertTrue(e["ended"] and not e["started"])
        self.assertIn("ENDED", trial_report.end_line(e))

    def test_trial_limits_overflow_and_bool(self):
        self._trial_cfg(maxCompactions=float("inf"), days=True)
        self.assertEqual(sr.trial_limits(str(self.project)), (8, 7))

    def test_trial_report_rejects_a_bad_since(self):
        import trial_report
        with mock.patch.object(sys, "argv", ["trial_report.py", "--since", "nonsense"]), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(trial_report.main(), 2)
        self.assertIn("not a date", err.getvalue())

    def test_print_mode_ignores_env(self):
        sf = self.project / "s.md"
        sf.write_text(STATE)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            out = self.run_hook("startup", {"ORCA_STATE_FILE": str(sf)}, pid_name="some chat")
        self.assertIsNone(out)

    def test_bad_stdin_logged_not_raised(self):
        with mock.patch("sys.stdin", io.StringIO("not json")), mock.patch("sys.argv", ["state_hook.py"]), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(state_hook.main(), 0)
        self.assertIn("hook failed", state_hook.LOG.read_text())


class Audit(Tmp):
    def reader(self, lines):
        return lambda sid, since: transcript.messages_from_lines(lines, sid, since)

    def test_missing_and_no_ask(self):
        res = state_audit.audit({"sessionId": SID}, STATE, None, self.reader(LINES))
        self.assertEqual(res["messages"], 6)
        self.assertEqual(sorted(m["id"] for m in res["missing"]), ["12345678", "a1a1a1a1", "babababa", "bcbcbcbc"])
        self.assertEqual([m["id"] for m in res["no_ask"]], ["cdcdcdcd"])

    def test_handover_gap_audited(self):
        prev_lines = [typed("77777777-1", "do not forget the reminder", "2026-11-30T09:30:00Z", sid=OTHER)]
        sr.update(OTHER, lastAuditAt=int(epoch("2026-11-30T09:00:00Z")))
        rec = {"sessionId": SID, "previousSessionId": OTHER, "startedAt": int(epoch("2026-11-30T09:45:00Z"))}
        res = state_audit.audit(rec, STATE, None, self.reader(LINES + prev_lines))
        self.assertIn("77777777", [m["id"] for m in res["missing"]])


class Launcher(unittest.TestCase):
    def test_picks_newest_version(self):
        with tempfile.TemporaryDirectory() as home:
            for v in ("0.5.9", "0.5.14"):
                d = Path(home, ".claude-x", "plugins", "cache", "m", "orca-fleet", v, "scripts")
                d.mkdir(parents=True)
                (d / "state_hook.py").write_text(f"print('{v}')\n")
            launcher = Path(home, "launcher.py")
            launcher.write_text(state_hook.LAUNCHER_BODY)
            import subprocess
            env = dict(os.environ, HOME=home)
            env.pop("CLAUDE_CONFIG_DIR", None)
            env.pop("CLAUDE_CODE_PLUGIN_DIRS", None)
            out = subprocess.run([sys.executable, str(launcher)], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(out.stdout.strip(), "0.5.14")



class CopiedSession(Tmp):
    """A seat move through "Copy to <account> and continue": the same process switches to a new
    session id with a "(Branch)" title; no SessionStart fires, so the next prompt catches it."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        self.patch2 = [mock.patch.object(state_hook.reporting, "REPORTING_DIR", root / "reporting"),
                       mock.patch.object(state_hook.reporting, "RECORDS_DIR", root / "records"),
                       mock.patch.object(state_hook, "still_running", return_value=False),
                       mock.patch.object(state_hook, "other_copy_running", return_value=False),
                       mock.patch.object(state_hook.reporting, "config_dirs", return_value=[]),
                       mock.patch.object(state_hook, "reregister", return_value="Registered (test).")]
        self.rereg = self.patch2[-1]
        for p_ in self.patch2:
            p_.start()
        self.sf = self.project / "orch.md"
        self.sf.write_text(STATE)
        sr.update(OTHER, name="Orchestrator structure #7", role="orchestrator", fleet="structure",
                  stateFile=str(self.sf))
        state_hook.reporting.record({"sessionId": OTHER}, {"line": "admiral", "fleet": "structure"})
        self.dir = root / "proj-transcripts"
        self.dir.mkdir()
        (self.dir / f"{OTHER}.jsonl").write_text(line(type="session-owner", accountUuid="seat-e", sessionId=OTHER) + "\n")
        self.tr = self.dir / f"{SID}.jsonl"
        self.tr.write_text("\n".join([
            line(type="session-owner", accountUuid="seat-g", sessionId=SID),
            line(type="derived-from", v=1, sessionId=SID, sessions=[{"type": "claude_code_session", "id": OTHER, "via": "branch"}]),
        ]) + "\n")

    def tearDown(self):
        for p_ in self.patch2:
            p_.stop()
        super().tearDown()

    def pid(self, name="/orca-fleet:conduct (Branch)", former=True, kind="interactive"):
        r = {"name": name, "sessionId": SID, "pid": 4242, "kind": kind}
        if former:
            r["formerNames"] = [{"name": "Orchestrator structure #7", "sessionId": OTHER}]
        return r

    def prompt(self, pid_rec=None):
        stdin = json.dumps({"session_id": SID, "transcript_path": str(self.tr)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value=pid_rec or self.pid()):
            return state_hook.run_prompt_hook(stdin)

    def start(self, source, pid_rec=None):
        stdin = json.dumps({"session_id": SID, "source": source, "cwd": str(self.project), "transcript_path": str(self.tr)})
        with mock.patch.object(state_hook.reporting, "this_session", return_value=pid_rec or self.pid()):
            return state_hook.run_hook(stdin, {})

    def test_first_prompt_after_the_copy_adopts(self):
        out = self.prompt()
        rec = sr.load(SID)
        self.assertEqual((rec["name"], rec["role"], rec["fleet"], rec["stateFile"], rec["copiedFrom"]),
                         ("Orchestrator structure #7", "orchestrator", "structure", str(self.sf), OTHER))
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("/rename Orchestrator structure #7", ctx)
        self.assertIn(str(self.sf), ctx)
        line_ = json.loads((state_hook.reporting.REPORTING_DIR / f"{SID}.json").read_text())
        self.assertEqual(line_["fleet"], "structure")
        self.assertEqual(state_hook.reporting.identity(self.pid())["name"], "Orchestrator structure #7")
        self.assertIsNone(self.prompt())  # told once

    def test_numbered_title_and_derived_from_fallback(self):
        self.prompt(self.pid(name="first prompt (Branch 4)", former=False))
        self.assertEqual(sr.load(SID)["copiedFrom"], OTHER)

    def test_a_solo_record_from_an_earlier_compaction_still_adopts(self):
        sr.update(SID, name="/orca-fleet:conduct (Branch)", role="solo")
        self.prompt()
        self.assertEqual(sr.load(SID)["role"], "orchestrator")

    def test_session_start_adopts_and_later_starts_keep_the_name(self):
        out = self.start("compact")
        self.assertIn("/rename", out["hookSpecificOutput"]["additionalContext"])
        out = self.start("compact")
        self.assertEqual(sr.load(SID)["name"], "Orchestrator structure #7")
        self.assertNotIn("/rename", out["hookSpecificOutput"]["additionalContext"])

    def test_a_person_rename_wins(self):
        self.prompt()
        self.start("resume", self.pid(name="Orchestrator structure #8"))
        self.assertEqual(sr.load(SID)["name"], "Orchestrator structure #8")

    def test_same_account_branch_keeps_its_own_identity(self):
        (self.dir / f"{OTHER}.jsonl").write_text(line(type="session-owner", accountUuid="seat-g", sessionId=OTHER) + "\n")
        self.assertIsNone(self.prompt())
        self.assertNotIn("copiedFrom", sr.load(SID))

    def test_original_still_running(self):
        with mock.patch.object(state_hook, "still_running", return_value=True):
            self.assertIsNone(self.prompt())

    def test_headless_child_and_plain_titles_skip(self):
        self.assertIsNone(self.prompt(self.pid(kind="sdk")))
        self.assertIsNone(self.prompt(self.pid(name="some chat")))

    def test_second_live_copy_and_handover_successor_skip(self):
        sr.update("aaaaaaaa-0000-0000-0000-000000000000", copiedFrom=OTHER, pid=os.getpid())
        self.assertIsNone(self.prompt())
        os.remove(sr.path_for("aaaaaaaa-0000-0000-0000-000000000000"))
        sr.update("bbbbbbbb-0000-0000-0000-000000000000", previousSessionId=OTHER, name="Orchestrator structure #8")
        self.assertIsNone(self.prompt())

    def test_copy_takes_the_pid_and_a_second_copy_is_refused(self):
        sr.update(OTHER, pid=4242)
        self.prompt()
        self.assertEqual(sr.load(SID)["pid"], 4242)
        self.assertNotIn("pid", sr.load(OTHER))
        self.assertEqual(sr.load(SID)["cwd"], sr.load(OTHER).get("cwd"))
        # a second live process copied from the same original, whose record has not adopted yet
        two = "cccccccc-0000-0000-0000-000000000000"
        sr.update(SID, pid=os.getpid())
        pid2 = dict(self.pid(), sessionId=two, pid=99999999)
        self.assertIsNone(state_hook.copy_origin(two, pid2, None))
        with mock.patch.object(state_hook, "other_copy_running", return_value=True):
            sr.update(SID, copiedFrom=None, pid=None)
            self.assertIsNone(state_hook.copy_origin(SID, self.pid(), str(self.tr)))

    def test_title_restored_lanes_repointed_orchestrator_reregistered(self):
        lane = "dddddddd-0000-0000-0000-000000000000"
        sr.update(lane, name="Lane structure 9 · thing", role="lane")
        state_hook.reporting.record({"sessionId": lane}, {"kind": "orchestrator", "name": "Orchestrator structure #7",
                                                          "address": "uds:/old.sock", "session": OTHER, "fleet": "structure"})
        pid = dict(self.pid(), messagingSocketPath="/tmp/cc-socks/4242.sock")
        out = self.prompt(pid)["hookSpecificOutput"]["additionalContext"]
        rows = [json.loads(l) for l in self.tr.read_text().splitlines()]
        self.assertIn({"type": "custom-title", "customTitle": "Orchestrator structure #7", "sessionId": SID}, rows)
        moved = json.loads((state_hook.reporting.REPORTING_DIR / f"{lane}.json").read_text())
        self.assertEqual((moved["session"], moved["address"]), (SID, "uds:/tmp/cc-socks/4242.sock"))
        self.assertIn("Lane structure 9", out)
        self.assertIn("Registered (test).", out)
        self.assertIn("uds:/tmp/cc-socks/4242.sock", out)

    def test_lane_copy_finds_its_reporter_current_address(self):
        sr.update(OTHER, name="Lane structure 9 · thing", role="lane", fleet="structure", stateFile=str(self.sf))
        orch_old, orch_new = "eeeeeeee-0000-0000-0000-000000000000", "ffffffff-0000-0000-0000-000000000000"
        state_hook.reporting.record({"sessionId": OTHER}, {"kind": "orchestrator", "name": "Orchestrator structure #7",
                                                           "address": "uds:/dead.sock", "session": orch_old, "fleet": "structure"})
        sr.update(orch_new, copiedFrom=orch_old, name="Orchestrator structure #7")
        sess = Path(self.tmp.name) / "cfg" / "sessions"
        sess.mkdir(parents=True)
        (sess / "1.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": orch_new,
                                                 "name": "/orca-fleet:conduct (Branch)", "messagingSocketPath": "/tmp/cc-socks/77.sock"}))
        with mock.patch.object(state_hook.reporting, "config_dirs", return_value=[str(sess.parent)]):
            out = self.prompt(self.pid(name="Branched session (Branch 2)"))["hookSpecificOutput"]["additionalContext"]
        line_ = json.loads((state_hook.reporting.REPORTING_DIR / f"{SID}.json").read_text())
        self.assertEqual((line_["session"], line_["address"]), (orch_new, "uds:/tmp/cc-socks/77.sock"))
        self.assertIn("uds:/tmp/cc-socks/77.sock", out)
        self.assertNotIn("Registered (test).", out)  # a lane is not registered

    def test_an_old_session_opened_again_is_not_adopted(self):
        with mock.patch.object(state_hook, "registry_holder", return_value="12345678-0000-0000-0000-000000000000"):
            self.assertIsNone(self.prompt())  # the fleet is registered to another session (its successor)
        with mock.patch.object(state_hook, "newer_live", return_value=True):
            self.assertIsNone(self.prompt())  # a later #n of the same name runs
        with mock.patch.object(state_hook, "registry_holder", return_value=OTHER):
            self.assertIsNotNone(self.prompt())  # the registry still names the original: a real move

    def test_a_handed_over_lane_is_not_adopted(self):
        sr.update(OTHER, name="Lane structure 9 #2 · thing", role="lane", fleet="structure", stateFile=str(self.sf))
        sr.update("99999999-0000-0000-0000-000000000000", name="Lane structure 9 #3 · thing", role="lane")  # closed successor
        self.assertIsNone(self.prompt())
        self.assertFalse(state_hook.newer_recorded("Lane structure 9 #3 · thing", "x"))

    def test_newer_live_compares_name_base_and_number(self):
        sess = Path(self.tmp.name) / "cfg2" / "sessions"
        sess.mkdir(parents=True)
        (sess / "1.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": "x" * 8, "name": "Orchestrator v1 #45"}))
        with mock.patch.object(state_hook.reporting, "config_dirs", return_value=[str(sess.parent)]):
            self.assertTrue(state_hook.newer_live("Orchestrator v1 #44"))
            self.assertTrue(state_hook.newer_live("Orchestrator v1 #45 \U0001F4A4"))
            self.assertFalse(state_hook.newer_live("Orchestrator v1 #46"))
            self.assertFalse(state_hook.newer_live("Orchestrator v1 #44", me=os.getpid()))
        self.assertTrue(sr.is_branch_title("first prompt (Branch 5) \U0001F4A4"))

    def test_copied_from_skips_rows_naming_itself(self):
        tr = self.dir / "c.jsonl"
        tr.write_text(line(type="derived-from", sessionId=SID, sessions=[
            {"id": OTHER, "via": "branch"}, {"id": SID, "via": "fork"}, {"id": "x", "via": "subprocess"}]) + "\n")
        self.assertEqual(sr.copied_from(str(tr)), OTHER)
        self.assertTrue(sr.is_branch_title("/orca-fleet:join-lane (Branch)"))
        self.assertFalse(sr.is_branch_title("Lane v1 38 #4 · branch fix"))

if __name__ == "__main__":
    unittest.main()
