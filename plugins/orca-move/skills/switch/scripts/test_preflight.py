#!/usr/bin/env python3
"""Tests for move.py preflight: which MCP gaps block a move, which only warn, and folder trust.

Run: python3 -I plugins/orca-move/skills/switch/scripts/test_preflight.py
Seats are temp folders; `claude mcp list` is replaced by a stub, so no real seat is read or written.
"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("move", os.path.join(HERE, "move.py"))
move = importlib.util.module_from_spec(spec)
spec.loader.exec_module(move)

saved_mcp_health = move.mcp_health
SID = "11111111-0000-4000-8000-000000000000"
PARENT = "22222222-0000-4000-8000-000000000000"
FORMER = "33333333-0000-4000-8000-000000000000"
NOTION = "claude.ai Notion"


def call(tool):
    return json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "toolu_1", "name": tool, "input": {}}]}}, separators=(",", ":"))


class Base(unittest.TestCase):
    PATCHED = ("accounts", "mcp_health", "read_config", "SEATS_SEEN", "MOVES", "this_session", "live_records")

    def setUp(self):
        self.saved = {k: getattr(move, k) for k in self.PATCHED}
        self.root = Path(os.path.realpath(tempfile.mkdtemp()))
        self.src, self.dst = self.root / "src", self.root / "dst"
        self.proj = self.src / "projects" / "-p"
        self.proj.mkdir(parents=True)
        self.dst.mkdir()
        (self.dst / "projects").symlink_to(self.src / "projects")  # twins share their transcripts
        self.cwd = str(self.root / "work")
        os.makedirs(self.cwd)
        self.seat(self.src, {})
        self.seat(self.dst, {})
        move.accounts = lambda: {"src": {"dir": str(self.src), "family": "f"},
                                 "dst": {"dir": str(self.dst), "family": "f"}}
        self.health = {str(self.src): {}, str(self.dst): {}}
        move.mcp_health = lambda d, cwd: self.health[d]
        self.config = {}
        move.read_config = lambda: self.config
        move.SEATS_SEEN = self.root / "seats-seen"
        move.SEATS_SEEN.write_text("dst\n")
        move.MOVES = self.root / "moves"

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(move, k, v)

    def seat(self, d, projects):
        (d / ".claude.json").write_text(json.dumps({"oauthAccount": {"x": 1}, "projects": projects}))

    def transcript(self, sid, *lines):
        (self.proj / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")

    def check(self, recs=None):
        recs = [{"sessionId": SID}] if recs is None else recs
        return move.preflight_checks("src", "dst", [self.cwd], sessions=recs)


class McpGaps(Base):
    def setUp(self):
        super().setUp()
        self.seat(self.src, {self.cwd: {"hasTrustDialogAccepted": True}})
        self.seat(self.dst, {self.cwd: {"hasTrustDialogAccepted": True}})

    def test_a_server_the_source_does_not_list_is_only_noted(self):
        self.health[str(self.dst)] = {"claude.ai Canva": "auth"}
        self.transcript(SID, call("mcp__claude_ai_Canva__make"))
        todo, fixed = self.check()
        self.assertEqual(todo, [])
        self.assertTrue(any(f.startswith("note: ") and "Canva" in f for f in fixed))
        self.assertEqual(move.warned(fixed), [])

    def test_b_unused_server_needing_sign_in_only_warns_and_reaches_the_note(self):
        self.health[str(self.src)] = {NOTION: "ok", "claude.ai Wispr Flow": "ok"}
        self.health[str(self.dst)] = {NOTION: "ok", "claude.ai Wispr Flow": "auth"}
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        todo, fixed = self.check()
        self.assertEqual(todo, [])
        self.assertEqual(move.warned(fixed), ["claude.ai Wispr Flow"])
        # go writes them into the move note's MCP servers section
        note = move.MOVES / f"{SID}.md"
        move.MOVES.mkdir()
        note.write_text("# Move note\n\n## Crons\nnone\n")
        move.note_unsigned(note, "dst", move.warned(fixed))
        text = note.read_text()
        self.assertIn("## MCP servers\nnot working on dst at the move", text)
        self.assertIn("claude.ai Wispr Flow", text)
        move.note_unsigned(note, "dst", move.warned(fixed))
        self.assertEqual(note.read_text().count("not working on dst"), 1)

    def test_b2_move_all_note_keeps_both_lists(self):
        move.MOVES.mkdir()
        note = move.MOVES / "n.md"
        note.write_text("# Move note\n\n## MCP servers\nmulti-gmail\n")
        move.note_unsigned(note, "dst", ["claude.ai Wispr Flow"])
        self.assertEqual(note.read_text().split("## MCP servers\n")[1].splitlines()[1], "multi-gmail")

    def test_c_a_server_the_session_called_still_refuses(self):
        self.health[str(self.src)] = {NOTION: "ok"}
        self.health[str(self.dst)] = {NOTION: "auth"}
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        todo, fixed = self.check()
        self.assertEqual(len(todo), 1)
        self.assertIn("sign in once on dst: claude.ai Notion", todo[0])
        self.assertEqual(move.warned(fixed), [])

    def test_c_failing_and_missing_servers_follow_the_same_rule(self):
        self.health[str(self.src)] = {"multi-gmail": "ok", "supabase-staging": "ok", "sentry": "ok"}
        self.health[str(self.dst)] = {"multi-gmail": "failed", "sentry": "failed"}
        self.transcript(SID, call("mcp__multi-gmail__gmail_search"), call("mcp__supabase-staging__execute_sql"))
        todo, fixed = self.check()
        self.assertEqual(len(todo), 2)
        self.assertIn("failing on dst but working on src: multi-gmail", todo[0])
        self.assertIn("missing on dst, working on src: supabase-staging", todo[1])
        self.assertEqual(move.warned(fixed), ["sentry"])

    def test_c2_a_call_in_a_fork_parent_or_a_former_id_counts(self):
        self.health[str(self.src)] = {NOTION: "ok"}
        self.health[str(self.dst)] = {NOTION: "auth"}
        fork = json.dumps({"type": "user", "forkedFrom": {"sessionId": PARENT, "messageUuid": "m"}},
                          separators=(",", ":"))
        self.transcript(SID, fork, call("mcp__claude-in-chrome__navigate"))
        self.transcript(PARENT, call("mcp__claude_ai_Notion__notion-search"))
        self.assertEqual(len(self.check()[0]), 1)
        self.transcript(SID, call("mcp__claude-in-chrome__navigate"))
        self.assertEqual(self.check()[0], [])
        self.transcript(FORMER, call("mcp__claude_ai_Notion__notion-search"))
        self.assertEqual(len(self.check([{"sessionId": SID, "formerNames": [{"sessionId": FORMER}]}])[0]), 1)

    def test_c3_a_call_in_a_subagent_counts(self):
        self.health[str(self.src)] = {"claude.ai Vercel": "ok"}
        self.health[str(self.dst)] = {"claude.ai Vercel": "auth"}
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        sub = self.proj / SID / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-1.jsonl").write_text(call("mcp__claude_ai_Vercel__list_deployments") + "\n")
        self.assertEqual(len(self.check()[0]), 1)

    def test_d_mcp_always_needed_blocks(self):
        self.health[str(self.src)] = {"claude.ai Wispr Flow": "ok"}
        self.health[str(self.dst)] = {"claude.ai Wispr Flow": "auth"}
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        self.config = {"mcp_always_needed": "sentry, claude.ai Wispr Flow"}
        self.assertEqual(len(self.check()[0]), 1)

    def test_e_source_listing_fails_refuses(self):
        self.health[str(self.src)] = None
        self.health[str(self.dst)] = {NOTION: "auth"}
        todo, _ = self.check()
        self.assertEqual(len(todo), 1)
        self.assertIn("could not run `claude mcp list` as src", todo[0])

    def test_e_a_missing_fork_parent_or_unreadable_transcript_keeps_every_gap_a_to_do(self):
        self.health[str(self.src)] = {"claude.ai Wispr Flow": "ok"}
        self.health[str(self.dst)] = {"claude.ai Wispr Flow": "auth"}
        fork = json.dumps({"type": "user", "forkedFrom": {"sessionId": PARENT, "messageUuid": "m"}},
                          separators=(",", ":"))
        self.transcript(SID, fork, call("mcp__claude_ai_Notion__notion-fetch"))
        self.assertIsNone(move.used_tools(str(self.src), {"sessionId": SID}))  # parent transcript gone
        self.assertEqual(len(self.check()[0]), 1)
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        self.assertEqual(len(self.check([{"sessionId": SID, "formerNames": [{"sessionId": FORMER}]}])[0]), 1)
        sub = self.proj / SID / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-1.jsonl").mkdir()  # a "file" that cannot be read
        self.assertIsNone(move.used_tools(str(self.src), {"sessionId": SID}))

    def test_e_a_listing_that_exits_non_zero_is_unreadable(self):
        saved = move.subprocess.run
        move.subprocess.run = lambda *a, **k: type("R", (), {"returncode": 1, "stdout": "", "stderr": "Configuration error"})()
        try:
            self.assertIsNone(saved_mcp_health(str(self.src), self.cwd))
        finally:
            move.subprocess.run = saved

    def test_e_no_transcript_or_no_sessions_keeps_every_gap_a_to_do(self):
        self.health[str(self.src)] = {"claude.ai Wispr Flow": "ok"}
        self.health[str(self.dst)] = {"claude.ai Wispr Flow": "auth"}
        self.assertEqual(len(self.check()[0]), 1)  # no transcript written
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        self.assertEqual(len(move.preflight_checks("src", "dst", [self.cwd])[0]), 1)  # no sessions given

    def test_tool_prefix_matches_real_names(self):
        for server, prefix in ((NOTION, "claude_ai_Notion"), ("claude.ai monday.com", "claude_ai_monday_com"),
                               ("claude.ai Wispr Flow", "claude_ai_Wispr_Flow"), ("supabase-staging", "supabase-staging"),
                               ("plugin:playwright:playwright", "plugin_playwright_playwright")):
            self.assertEqual(move.tool_prefix(server), f"mcp__{prefix}__")


class Scope(Base):
    """preflight from inside a session checks that session; --all and move-all check every one."""

    def setUp(self):
        super().setUp()
        self.other = str(self.root / "other")
        os.makedirs(self.other)
        self.seat(self.src, {self.cwd: {"hasTrustDialogAccepted": True}})
        self.seat(self.dst, {self.cwd: {"hasTrustDialogAccepted": True}})
        self.me = {"pid": 1, "sessionId": SID, "cwd": self.cwd}
        self.them = {"pid": 2, "sessionId": PARENT, "cwd": self.other}
        move.this_session = lambda d: self.me
        move.live_records = lambda d: [self.me, self.them]
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.src)
        self.transcript(SID, call("mcp__claude_ai_Notion__notion-fetch"))
        self.transcript(PARENT, call("mcp__claude_ai_Notion__notion-fetch"))

    def tearDown(self):
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        super().tearDown()

    def run_it(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = move.preflight("dst", **kw)
        return code, out.getvalue()

    def test_f_this_session_ignores_another_sessions_untrusted_folder(self):
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("this session only", out)

    def test_f_all_reports_it(self):
        code, out = self.run_it(all_sessions=True)
        self.assertEqual(code, 1)
        self.assertIn(f"{self.other} is not trusted on dst", out)

    def test_f_another_seat_checks_every_session(self):
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.root / "elsewhere")
        code, out = self.run_it(account="src")
        self.assertEqual(code, 1)
        self.assertIn("every live session of src (2)", out)

    def test_f_move_all_refusal_names_all(self):
        saved = (move.alive, move.this_session)
        move.alive = lambda pid, start=None: True
        move.this_session = lambda d: None
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = move.move_all("dst", account="src", wait=0)
        finally:
            move.alive, move.this_session = saved
        self.assertEqual(code, 1)
        self.assertIn("move.py preflight dst --account src --all --fix", out.getvalue())


class Trust(Base):
    """A folder counts as trusted when it or a parent folder is, as Claude Code does (2.1.346)."""

    def setUp(self):
        super().setUp()
        self.top = str(self.root / "beaumont")
        self.sub = os.path.join(self.top, "engagement", "support-loop", ".state")
        os.makedirs(self.sub)

    def trust_lines(self, cwd, fix=False):
        todo, fixed = move.preflight_checks("src", "dst", [cwd], fix=fix, health=False)
        return [t for t in todo if "trusted" in t], fixed

    def test_g_subfolder_of_a_trusted_folder_on_the_target_is_trusted(self):
        self.seat(self.dst, {self.top: {"hasTrustDialogAccepted": True}})
        self.assertEqual(self.trust_lines(self.sub)[0], [])

    def test_g_a_sibling_with_a_longer_name_is_not_covered(self):
        sibling = self.top + "-x"
        os.makedirs(sibling)
        self.seat(self.dst, {self.top: {"hasTrustDialogAccepted": True}})
        lines, _ = self.trust_lines(sibling)
        self.assertEqual(len(lines), 1)
        self.assertIn("is not trusted on dst (nor on src)", lines[0])

    def test_g_a_folder_nothing_covers_still_gets_the_line(self):
        self.seat(self.dst, {self.top: {"hasTrustDialogAccepted": True}})
        outside = str(self.root / "elsewhere")
        os.makedirs(outside)
        self.assertEqual(len(self.trust_lines(outside)[0]), 1)

    def test_g_home_and_above_never_count(self):
        inside = os.path.join(str(move.HOME), "some", "folder")
        self.assertIsNone(move.trusted_at({str(move.HOME): {"hasTrustDialogAccepted": True}}, inside))
        self.assertIsNone(move.trusted_at({os.path.dirname(str(move.HOME)): {"hasTrustDialogAccepted": True}}, inside))
        self.assertEqual(move.trusted_at({os.path.join(str(move.HOME), "some"): {"hasTrustDialogAccepted": True}}, inside),
                         os.path.join(str(move.HOME), "some"))

    def test_g_trusted_on_the_source_through_a_parent_is_copied_by_fix(self):
        self.seat(self.src, {self.top: {"hasTrustDialogAccepted": True}})
        lines, _ = self.trust_lines(self.sub)
        self.assertEqual(len(lines), 1)
        self.assertIn(f"{self.top} (which covers {self.sub}) is not trusted on dst", lines[0])
        lines, fixed = self.trust_lines(self.sub, fix=True)
        self.assertEqual(lines, [])
        self.assertTrue(json.loads((self.dst / ".claude.json").read_text())["projects"][self.top]["hasTrustDialogAccepted"])


if __name__ == "__main__":
    unittest.main()
