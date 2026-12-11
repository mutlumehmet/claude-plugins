#!/usr/bin/env python3
"""Tests for freshness.py and the hand-typed time check of state_audit.py."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import freshness as fr  # noqa: E402
import state_audit  # noqa: E402
import stop_checks  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.root = t / "proj"
        (self.root / ".claude").mkdir(parents=True)
        (self.root / "orders").mkdir()
        self.cfg = {"fleets": {"f1": {"files": {"orders": "orders/f1.md"}}},
                    "admiral": {"files": {"orders": "orders/admiral.md"}},
                    "rulesFiles": {"*": ["CLAUDE.md"], "lane": ["@fleetOrders"],
                                   "orchestrator": ["@fleetOrders", "@admiralOrders"]},
                    "freshnessPlugins": ["orca-move"]}
        self.write_cfg()
        (self.root / "CLAUDE.md").write_text("rule one\nrule two\n")
        (self.root / "orders" / "f1.md").write_text("# Orders\n\nold order\n")
        (self.root / "orders" / "admiral.md").write_text("# Admiral\n")
        self.cfgdir = t / "cfg"
        (self.cfgdir / "plugins").mkdir(parents=True)
        self.plugroot = t / "cache" / "orca-fleet" / "0.5.73"
        (self.plugroot / "scripts").mkdir(parents=True)
        self.here = str(self.plugroot / "scripts" / "freshness.py")
        self.set_installed({"orca-fleet": "0.5.73", "orca-move": "0.4.7"})
        self.env = {"CLAUDE_CONFIG_DIR": str(self.cfgdir), "ORCA_ROLE": "lane", "ORCA_FLEET": "f1"}
        self.patches = [mock.patch.object(fr, "STATE_DIR", t / "state"),
                        mock.patch.object(fr, "BLOB_DIR", t / "state" / "blobs"),
                        mock.patch.object(fr, "session_info", lambda sid, env=None: (
                            self.env.get("ORCA_ROLE"), self.env.get("ORCA_FLEET"), self.started))]
        self.started = time.time() - 3600
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def write_cfg(self):
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(self.cfg))

    def set_installed(self, versions, updated="2026-01-01T00:00:00.000Z"):
        plugins = {f"{n}@market": [{"scope": "user", "version": v, "lastUpdated": updated}]
                   for n, v in versions.items()}
        (self.cfgdir / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": plugins}))

    def call(self, event="UserPromptSubmit", source=None, sid="s1", here=None, transcript=None):
        data = {"session_id": sid, "hook_event_name": event, "cwd": str(self.root)}
        if source:
            data["source"] = source
        if transcript:
            data["transcript_path"] = transcript
        return fr.run(data, here=here or self.here, env=self.env)


class Rules(Base):
    def test_silent_first_then_silent_on_no_change(self):
        self.assertEqual(self.call("SessionStart", "startup"), (None, []))
        self.assertEqual(self.call(), (None, []))
        self.assertEqual(self.call(), (None, []))
        self.assertFalse(fr.ack_path("s1").exists())

    def test_first_prompt_without_start_is_silent(self):
        self.assertEqual(self.call(), (None, []))

    def test_change_injects_diff_once(self):
        self.call("SessionStart", "startup")
        (self.root / "orders" / "f1.md").write_text("# Orders\n\nnew order\nold order\n")
        text, names = self.call()
        self.assertIn("RULES CHANGED orders/f1.md:", text)
        self.assertIn("+ new order", text)
        self.assertNotIn("- old order", text)
        self.assertIn("Ack:", text)
        self.assertEqual(names, ["orders/f1.md"])
        self.assertEqual(self.call(), (None, []))

    def test_removed_lines(self):
        self.call("SessionStart", "startup")
        (self.root / "CLAUDE.md").write_text("rule one\n")
        text, _ = self.call()
        self.assertIn("- rule two", text)

    def test_role_filters_files(self):
        self.call("SessionStart", "startup")
        (self.root / "orders" / "admiral.md").write_text("# Admiral\nnew\n")
        self.assertEqual(self.call(), (None, []))  # a lane does not watch the admiral orders
        self.env["ORCA_ROLE"] = "orchestrator"
        self.call(sid="s2")  # baseline for an orchestrator
        (self.root / "orders" / "admiral.md").write_text("# Admiral\nnew\nnewer\n")
        text, _ = self.call(sid="s2")
        self.assertIn("RULES CHANGED orders/admiral.md", text)

    def test_default_rules_without_key(self):
        del self.cfg["rulesFiles"]
        self.write_cfg()
        self.assertEqual(fr.rules_files(self.cfg, "lane", "f1"), ["CLAUDE.md", "orders/f1.md"])
        self.assertEqual(fr.rules_files(self.cfg, "admiral", None), ["CLAUDE.md", "orders/admiral.md"])
        self.assertEqual(fr.rules_files(self.cfg, "solo", None), ["CLAUDE.md"])

    def test_diff_cap(self):
        self.call("SessionStart", "startup")
        (self.root / "CLAUDE.md").write_text("rule one\n" + "".join(f"line {i}\n" for i in range(60)) + "rule two\n")
        text, _ = self.call()
        self.assertLessEqual(sum(1 for l in text.splitlines() if l.startswith("  + ")), fr.DIFF_CAP)
        self.assertIn("40 more changed line(s)", text)

    def test_startup_rebaselines_silently(self):
        self.call("SessionStart", "startup")
        (self.root / "CLAUDE.md").write_text("changed\n")
        self.assertEqual(self.call("SessionStart", "clear"), (None, []))

    def test_compact_and_resume_report(self):
        self.call("SessionStart", "startup")
        (self.root / "CLAUDE.md").write_text("changed\n")
        text, _ = self.call("SessionStart", "compact")
        self.assertIn("RULES CHANGED CLAUDE.md", text)
        (self.root / "CLAUDE.md").write_text("changed again\n")
        text, _ = self.call("SessionStart", "resume")
        self.assertIn("RULES CHANGED CLAUDE.md", text)

    def test_own_edit_is_silent(self):
        self.call("SessionStart", "startup")
        tr = Path(self.tmp.name) / "t.jsonl"
        target = self.root / "orders" / "f1.md"
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 1))
        tr.write_text(json.dumps({"type": "assistant", "timestamp": at, "message": {"content": [
            {"type": "tool_use", "name": "Edit", "input": {"file_path": str(target)}}]}}) + "\n")
        target.write_text("# Orders\n\nmy own edit\n")
        self.assertEqual(self.call(transcript=str(tr)), (None, []))

    def test_lost_blob(self):
        self.call("SessionStart", "startup")
        for p in fr.BLOB_DIR.iterdir():
            p.unlink()
        (self.root / "CLAUDE.md").write_text("changed\n")
        text, _ = self.call()
        self.assertIn("read the file again", text)


class Plugins(Base):
    def test_stale_self(self):
        old = Path(self.tmp.name) / "cache" / "orca-fleet" / "0.5.46" / "scripts" / "freshness.py"
        text, names = self.call(here=str(old))
        self.assertIn("STALE PLUGIN orca-fleet 0.5.46 < 0.5.73", text)
        self.assertIn("/reload-plugins", text)
        self.assertEqual(names, ["orca-fleet"])
        self.assertEqual(self.call(here=str(old)), (None, []))  # told once per installed version
        self.set_installed({"orca-fleet": "0.5.74", "orca-move": "0.4.7"})
        text, _ = self.call(here=str(old))
        self.assertIn("0.5.46 < 0.5.74", text)

    def test_other_plugin_after_startup_snapshot(self):
        self.call("SessionStart", "startup")
        self.set_installed({"orca-fleet": "0.5.73", "orca-move": "0.4.8"})
        text, _ = self.call()
        self.assertIn("STALE PLUGIN orca-move 0.4.7 < 0.4.8", text)

    def test_other_plugin_without_snapshot_uses_start_time(self):
        self.set_installed({"orca-fleet": "0.5.74", "orca-move": "0.4.8"},
                           updated=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()))
        text, _ = self.call()  # this session runs 0.5.73: it did not reload, so start time decides
        self.assertIn("STALE PLUGIN orca-move (updated", text)
        self.started = time.time() + 10
        self.assertEqual(self.call(sid="s9")[1], ["orca-fleet"])  # orca-move loaded after its update

    def test_reload_resnapshots(self):
        self.call("SessionStart", "startup")
        self.set_installed({"orca-fleet": "0.5.74", "orca-move": "0.4.8"})
        new = Path(self.tmp.name) / "cache" / "orca-fleet" / "0.5.74" / "scripts" / "freshness.py"
        self.assertEqual(self.call(here=str(new)), (None, []))  # the folder moved: plugins reloaded

    def test_parent_project_entry_ignored(self):
        plugins = {"orca-fleet@m": [{"scope": "user", "version": "0.5.75", "lastUpdated": "2026-01-01T00:00:00Z"},
                                    {"scope": "project", "version": "0.5.45", "projectPath": str(self.root.parent)}],
                   "orca-move@m": [{"scope": "user", "version": "0.4.7"},
                                   {"scope": "project", "version": "0.4.9", "projectPath": str(self.root)}]}
        (self.cfgdir / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": plugins}))
        got = fr.installed(["orca-fleet", "orca-move"], str(self.root / "sub"), self.env, str(self.root))
        self.assertEqual(got["orca-fleet"]["version"], "0.5.75")
        self.assertEqual(got["orca-move"]["version"], "0.4.9")  # a project entry for this root wins
        self.call("SessionStart", "startup")
        text, _ = self.call()
        self.assertIn("STALE PLUGIN orca-fleet 0.5.73 < 0.5.75", text)

    def test_first_run_on_current_version_snapshots_others(self):
        self.set_installed({"orca-fleet": "0.5.73", "orca-move": "0.4.8"},
                           updated=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()))
        self.assertEqual(self.call(), (None, []))  # it runs the installed orca-fleet: it just (re)loaded
        self.set_installed({"orca-fleet": "0.5.73", "orca-move": "0.4.9"})
        text, _ = self.call()
        self.assertIn("STALE PLUGIN orca-move 0.4.8 < 0.4.9", text)

    def test_stale_text_says_who_types_it(self):
        old = Path(self.tmp.name) / "cache" / "orca-fleet" / "0.5.46" / "scripts" / "freshness.py"
        text, _ = self.call(here=str(old))
        self.assertIn("ask the person to type /reload-plugins", text)
        self.assertIn("/orca-move:switch", text)

    def test_older(self):
        self.assertTrue(fr.older("0.5.9", "0.5.10"))
        self.assertFalse(fr.older("0.5.10", "0.5.9"))
        self.assertTrue(fr.older("abc1234", "def5678"))
        self.assertFalse(fr.older("abc1234", "abc1234"))


class Ack(Base):
    def setUp(self):
        super().setUp()
        self.call("SessionStart", "startup")
        (self.root / "CLAUDE.md").write_text("changed\n")
        self.call()

    def stop(self, reply, active=False):
        return stop_checks.run({"session_id": "s1", "last_assistant_message": reply, "stop_hook_active": active})

    def test_blocks_without_ack_then_passes(self):
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            r = self.stop("Done with the work.")
            self.assertIn("Freshness Ack missing", r)
            self.assertIn("CLAUDE.md", r)
            self.assertIsNone(self.stop("Done.\nAck: CLAUDE.md changed, following the new rule.", active=True))
            self.assertFalse(fr.ack_path("s1").exists())
            self.assertIsNone(self.stop("Next reply, no ack needed."))

    def test_ack_must_name_the_change(self):
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            self.assertIn("Freshness Ack missing", self.stop("Ack: noted."))
            self.assertIsNone(self.stop("**Ack:** claude.md read", active=True))

    def test_fails_open_after_two_blocks(self):
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            self.assertTrue(self.stop("no"))
            self.assertTrue(self.stop("no", active=True))
            self.assertIsNone(self.stop("no", active=True))
            self.assertFalse(fr.ack_path("s1").exists())

    def test_marker_without_change_never_blocks(self):
        fr.ack_path("s1").unlink()
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            self.assertIsNone(self.stop("anything"))


class QuietAck(Base):
    """A turn the person did not open: the Ack goes to a log through --ack, not into the reply."""

    def setUp(self):
        super().setUp()
        self.call("SessionStart", "startup")
        (self.root / "CLAUDE.md").write_text("changed\n")
        self.call()
        self.tx = Path(self.tmp.name) / "t.jsonl"

    def transcript(self, *entries):
        self.tx.write_text("".join(json.dumps(e) + "\n" for e in entries))
        return str(self.tx)

    @staticmethod
    def said(text):
        return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}

    def peer_turn(self):
        return self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "origin": {"kind": "peer"}, "isMeta": True,
             "message": {"content": "<cross-session-message from=\"uds:x\">plan received</cross-session-message>"}},
            self.said("Structure fleet: plan received, nothing for you."))

    def person_turn(self):
        return self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "message": {"content": "what changed?"}},
            self.said("The rules file changed."))

    def stop(self, reply, tx, active=False):
        return stop_checks.run({"session_id": "s1", "last_assistant_message": reply, "stop_hook_active": active,
                                "transcript_path": tx})

    def test_opened_by_person(self):
        self.assertFalse(fr.opened_by_person(self.peer_turn()))
        self.assertTrue(fr.opened_by_person(self.person_turn()))
        self.assertTrue(fr.opened_by_person(self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "message": {"content": "<command-name>/context</command-name>"}})))
        self.assertTrue(fr.opened_by_person(self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "done"}},
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "and the PR?",
                                                  "origin": {"kind": "human"}}})))
        self.assertIsNone(fr.opened_by_person(str(Path(self.tmp.name) / "missing.jsonl")))
        self.assertIsNone(fr.opened_by_person(""))

    def test_cron_fired_command_is_not_the_person(self):
        cron = self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
            {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}},
            self.said("Status round done."))
        self.assertFalse(fr.opened_by_person(cron))
        for between in ({"type": "file-history-snapshot"}, {"type": "system", "subtype": "informational"},
                        {"type": "bridge-session"}):
            real = self.transcript(
                {"type": "system", "subtype": "turn_duration"},
                {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
                {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
                between,
                {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}},
                {"type": "user", "message": {"content": [{"type": "text", "text": "skill text"}]}, "isMeta": True})
            self.assertFalse(fr.opened_by_person(real), between)
        queued = self.transcript(  # the fire lands mid-turn; a peer turn runs first, then the cron's
            self.said("working"),
            {"type": "system", "subtype": "turn_duration"},
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
            {"type": "user", "origin": {"kind": "peer"}, "isMeta": True, "message": {"content": "hi"}},
            self.said("ok"),
            {"type": "system", "subtype": "turn_duration"},
            {"type": "last-prompt"}, {"type": "custom-title"},
            {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}})
        self.assertFalse(fr.opened_by_person(queued))
        marked = self.transcript(  # current transcripts mark the run itself
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "turnOrigin": "scheduled", "scheduledFireId": "f1",
             "message": {"content": "check the inbox"}})
        self.assertFalse(fr.opened_by_person(marked))
        two_crons = self.transcript(  # status and nudge fire together on one command
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct nudge"},
            {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}},
            self.said("done"),
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>nudge</command-args>"}})
        self.assertFalse(fr.opened_by_person(two_crons))
        typed_by_person = self.transcript(  # turnOrigin human wins over a queued fire for the same command
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
            {"type": "user", "turnOrigin": "human",
             "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}})
        self.assertTrue(fr.opened_by_person(typed_by_person))
        typed_after = self.transcript(
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
            self.said("Status round done."),
            {"type": "system", "subtype": "turn_duration"},
            {"type": "file-history-snapshot"},
            {"type": "user", "message": {"content": "<command-name>/context</command-name>"}})
        self.assertTrue(fr.opened_by_person(typed_after))
        same_command_later = self.transcript(
            {"type": "system", "subtype": "scheduled_task_fire", "prompt": "/orca-fleet:conduct status"},
            {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}},
            self.said("Status round done."),
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "message": {"content": "<command-message>orca-fleet:conduct</command-message><command-args>status</command-args>"}})
        self.assertTrue(fr.opened_by_person(same_command_later))

    def test_image_only_message_is_the_person(self):
        img = [{"type": "image", "source": {"type": "base64", "data": "x"}}]
        pasted = self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "turnOrigin": "human", "origin": {"kind": "human"}, "message": {"content": img}})
        self.assertTrue(fr.opened_by_person(pasted))
        queued = self.transcript(
            self.said("working"),
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "origin": {"kind": "peer"}, "isMeta": True, "message": {"content": "hi"}},
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": img}, "origin": {"kind": "human"}})
        self.assertTrue(fr.opened_by_person(queued))
        summary = self.transcript(
            {"type": "system", "subtype": "compact_boundary"},
            {"type": "user", "turnOrigin": "human", "isCompactSummary": True, "message": {"content": img}})
        self.assertFalse(fr.opened_by_person(summary))

    def test_button_pressed_for_the_person_counts(self):
        button = self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "origin": {"kind": "plugin", "name": "buttons", "asUser": True},
             "message": {"content": "Where are we? Give me a status."}},
            self.said("Status."))
        self.assertTrue(fr.opened_by_person(button))
        plugin = self.transcript(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "origin": {"kind": "plugin", "name": "inbox"}, "message": {"content": "a comment"}})
        self.assertFalse(fr.opened_by_person(plugin))

    def test_main_takes_flags_in_any_order(self):
        import io
        env = {"CLAUDE_CODE_SESSION_ID": "s1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "stdout", io.StringIO()):
            with mock.patch.object(sys, "argv", ["freshness.py", "--session", "s1", "--ack", "CLAUDE.md: ok"]):
                self.assertEqual(fr.main(), 0)
        self.assertFalse(fr.ack_path("s1").exists())
        with mock.patch.object(sys, "stderr", io.StringIO()):
            with mock.patch.object(sys, "argv", ["freshness.py", "--session", "s1"]):
                self.assertEqual(fr.main(), 2)
            with mock.patch.object(sys, "argv", ["freshness.py", "--bogus"]):
                self.assertEqual(fr.main(), 2)

    def test_peer_turn_block_points_to_ack_cli(self):
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            r = self.stop("Structure fleet: plan received, nothing for you.", self.peer_turn())
            self.assertIn("--ack", r)
            self.assertIn("not opened by the person", r)

    def test_person_turn_block_asks_for_reply_line(self):
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            r = self.stop("The rules file changed.", self.person_turn())
            self.assertIn("Add one line starting 'Ack:'", r)
            self.assertNotIn("not opened by the person", r)

    def test_ack_cli_logs_and_clears_then_stop_passes(self):
        code, msg = fr.ack_cli("CLAUDE.md: following the new rule", "s1", now=1765000000)
        self.assertEqual(code, 0, msg)
        self.assertFalse(fr.ack_path("s1").exists())
        log = (fr.STATE_DIR / fr.ACK_LOG_NAME).read_text()
        self.assertIn("s1 Ack: CLAUDE.md: following the new rule", log)
        self.assertIn("2025-12-06T05:46:40Z", log)
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            self.assertIsNone(self.stop("Structure fleet: plan received, nothing for you.", self.peer_turn()))

    def test_ack_cli_must_name_the_change(self):
        code, msg = fr.ack_cli("noted", "s1")
        self.assertEqual(code, 1)
        self.assertIn("CLAUDE.md", msg)
        self.assertTrue(fr.ack_path("s1").exists())

    def test_ack_cli_needs_session_and_text(self):
        self.assertEqual(fr.ack_cli("CLAUDE.md: ok", None)[0], 2)
        self.assertEqual(fr.ack_cli("   ", "s1")[0], 2)

    def test_ack_line_in_reply_still_passes_in_peer_turn(self):
        with mock.patch.object(stop_checks, "BUDGET_DIR", Path(self.tmp.name) / "budget"):
            self.assertIsNone(self.stop("ok\nAck: CLAUDE.md read", self.peer_turn()))

    def test_injected_text_names_the_quiet_route(self):
        (self.root / "CLAUDE.md").write_text("changed again\n")
        text, _ = self.call()
        self.assertIn("--ack", text)


class Timing(Base):
    def test_silent_run_under_budget(self):
        for i in range(27):
            (self.root / "orders" / f"x{i}.md").write_text("line\n" * 2000)
        self.cfg["rulesFiles"]["lane"] = ["@fleetOrders"] + [f"orders/x{i}.md" for i in range(27)]
        self.write_cfg()
        self.call("SessionStart", "startup")
        t0 = time.time()
        self.assertEqual(self.call(), (None, []))
        self.assertLess(time.time() - t0, 0.2)


class HandTypedTime(unittest.TestCase):
    def test_finds_approx_times_outside_comments(self):
        text = ("# State\n<!-- - row | ~10:25 -->\n- done | 2026-12-09T09:26:25Z\n- event | ~10:25 UTC\n"
                "- commit at ~ 18:35\n- size ~12 rows\n- took ~0.07 s, ~1.75 MB, ~10.25%\n- ran ~4h45\n"
                "- not a time ~25:10 or ~10:75\n- at ~9:05\n- lasted ~1:30 h, ~0:45 min\n")
        found = [n for n, _ in state_audit.hand_typed_times(text)]
        self.assertEqual(found, [4, 5, 10])

    def test_baseline_spares_old_rows(self):
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "state.md")
            old = "- old row | ~10:25\n"
            base = state_audit.time_baseline(path, old, base_dir=t)
            self.assertEqual(state_audit.hand_typed_times(old, base), [])
            new = old + "- new row | ~11:40\n"
            base = state_audit.time_baseline(path, new, base_dir=t)  # the first call's record stands
            self.assertEqual([n for n, _ in state_audit.hand_typed_times(new, base)], [2])

    def test_audit_counts_them(self):
        rec = {"sessionId": "s1", "role": "lane"}
        res = state_audit.audit(rec, "- a | ~09:30 |", reader=lambda sid, frm: [], turn_reader=None)
        self.assertEqual(len(res["hand_typed_times"]), 1)


if __name__ == "__main__":
    unittest.main()
