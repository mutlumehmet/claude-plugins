#!/usr/bin/env python3
"""Tests for move.py move-all: which sessions it ends, and that a dry run changes nothing.

Run: python3 -I plugins/orca-move/skills/switch/scripts/test_move_all.py
Nothing real is ended or typed: the process, Terminal and clock calls are replaced in the module.
"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("move", os.path.join(HERE, "move.py"))
move = importlib.util.module_from_spec(spec)
spec.loader.exec_module(move)


def rec(pid, status, waiting=None, name=None):
    r = {"pid": pid, "sessionId": f"{pid:08d}-0000-4000-8000-000000000000", "kind": "interactive",
         "status": status, "name": name or f"S{pid}", "cwd": "/p"}
    if waiting:
        r["waitingFor"] = waiting
    return r


class Labels(unittest.TestCase):
    """A label is a display name: it resolves to the account id; ids keep working unchanged."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        dirs = {k: os.path.join(self.tmp, k) for k in ("one", "two", "three")}
        for d in dirs.values():
            os.mkdir(d)
        reg = os.path.join(self.tmp, "accounts.json")
        Path(reg).write_text(json.dumps({"accounts": {
            "one": {"configDir": dirs["one"], "label": "Alpha"},
            "two": {"configDir": dirs["two"], "twinOf": "one", "label": "same"},
            "three": {"configDir": dirs["three"], "twinOf": "one", "label": "Same"}}}))
        self.saved = move.read_config
        move.read_config = lambda: {"accounts_file": reg}

    def tearDown(self):
        move.read_config = self.saved

    def test_label_and_id_reach_the_same_account(self):
        self.assertEqual(move.resolve("alpha"), "one")
        self.assertEqual(move.resolve(" ALPHA "), "one")
        self.assertEqual(move.resolve("one"), "one")
        self.assertEqual(move.label("one"), "Alpha")

    def test_unknown_or_shared_label_is_left_alone(self):
        self.assertEqual(move.resolve("nobody"), "nobody")
        self.assertEqual(move.resolve("same"), "same")  # two accounts carry it: no guess

    def test_an_id_wins_over_a_label_that_copies_it(self):
        accs = move.accounts()
        accs["two"]["label"] = "one"
        self.assertEqual(move.resolve("one", accs), "one")

    def test_no_label_shows_the_id(self):
        accs = move.accounts()
        accs["one"]["label"] = "one"
        self.assertEqual(move.label("one", accs), "one")


class Decide(unittest.TestCase):
    def test_idle_moves(self):
        self.assertEqual(move.decide(rec(1, "idle"), False)[0], "move")

    def test_waiting_on_the_limit_moves(self):
        self.assertEqual(move.decide(rec(1, "waiting", "usage limit reached"), False)[0], "move")

    def test_waiting_with_the_account_at_its_limit_moves(self):
        self.assertEqual(move.decide(rec(1, "waiting", "input needed"), True)[0], "move")

    def test_permission_prompt_is_skipped(self):
        self.assertEqual(move.decide(rec(1, "waiting", "dialog open"), False)[0], "skip")
        # even at the limit: the prompt waits for the person
        self.assertEqual(move.decide(rec(1, "waiting", "dialog open"), True)[0], "skip")

    def test_permission_prompt_moves_with_force(self):
        self.assertEqual(move.decide(rec(1, "waiting", "dialog open"), False, force=True)[0], "move")

    def test_question_moves_and_asks_again(self):
        what, why = move.decide(rec(1, "waiting", "input needed"), False)
        self.assertEqual(what, "move")
        self.assertIn("asks again", why)

    def test_busy_waits(self):
        self.assertEqual(move.decide(rec(1, "busy"), False)[0], "wait")
        self.assertEqual(move.decide(rec(1, "busy"), True)[0], "wait")

    def test_background_shell_waits_below_the_limit_and_moves_at_it(self):
        self.assertEqual(move.decide(rec(1, "shell"), False)[0], "wait")
        self.assertEqual(move.decide(rec(1, "shell"), True)[0], "move")


class StopHook(unittest.TestCase):
    """G7: a session asked to exit for a move stops its background work first."""
    SID = "1a2b3c4d-0000-4000-8000-000000000000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = move.MOVES
        move.MOVES = Path(self.tmp.name)

    def tearDown(self):
        move.MOVES = self.old
        self.tmp.cleanup()

    def run_hook(self, tasks):
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            move.stop_hook(json.dumps({"session_id": self.SID, "background_tasks": tasks}))
        return out.getvalue()

    def test_no_move_pending_only_records_the_task_list(self):
        self.assertEqual(self.run_hook([{"id": "b1", "type": "shell", "command": "pnpm dev"}]), "")
        self.assertTrue((move.MOVES / "1a2b3c4d.bg").exists())
        self.run_hook([])
        self.assertFalse((move.MOVES / "1a2b3c4d.bg").exists())

    def test_move_pending_blocks_twice_and_writes_the_note(self):
        (move.MOVES / "1a2b3c4d.exit").write_text(self.SID + "\n")
        tasks = [{"id": "b1", "type": "shell", "command": "pnpm dev"}, {"id": "b2", "type": "monitor", "description": "CI wait"}]
        out = json.loads(self.run_hook(tasks))
        self.assertEqual(out["decision"], "block")
        self.assertIn("TaskStop", out["reason"])
        note = (move.MOVES / f"{self.SID}.md").read_text()
        self.assertIn("## Background work stopped for the move", note)
        self.assertIn("- b1 (shell): pnpm dev", note)
        self.assertIn("- b2 (monitor): CI wait", note)
        self.assertTrue(self.run_hook(tasks))
        self.assertEqual(note.count("- b1 (shell)"), (move.MOVES / f"{self.SID}.md").read_text().count("- b1 (shell)"))
        self.assertEqual(self.run_hook(tasks), "")  # never traps the session: the third time it lets go
        self.assertEqual(self.run_hook([]), "")
        move.clear_stop_state(self.SID[:8])  # a retried move (go, or the helper's end) starts afresh
        self.assertTrue(self.run_hook(tasks))


class Relink(unittest.TestCase):
    """G8: a copied session asks the mod for /rename and /remote-control with its kept name."""
    SID = "1a2b3c4d-0000-4000-8000-000000000000"
    OLD = "9f9f9f9f-0000-4000-8000-000000000000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (move.MOVES, move.RECORDS, move.this_session, move.read_config)
        move.MOVES = root / "moves"
        move.RECORDS = str(root / "records")
        (root / "records").mkdir()
        (root / "records" / f"{self.OLD}.json").write_text(json.dumps({"name": "Lane v1 3 #2 \u00b7 x"}))
        move.read_config = lambda: {}

    def tearDown(self):
        move.MOVES, move.RECORDS, move.this_session, move.read_config = self.saved
        self.tmp.cleanup()

    def run_it(self, rec):
        import io, contextlib
        move.this_session = lambda cfg: rec
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            move.relink(self.tmp.name)
        f = move.MOVES / f"{self.SID[:8]}.rc"
        return out.getvalue(), (json.loads(f.read_text()) if f.exists() else None)

    def test_copy_gets_rename_and_remote_control(self):
        out, ask = self.run_it({"sessionId": self.SID, "name": "/orca-fleet:conduct (Branch 4)", "nameSource": "user",
                                "formerNames": [{"name": "x", "sessionId": self.OLD}]})
        self.assertEqual(ask, {"sessionId": self.SID, "name": "Lane v1 3 #2 \u00b7 x", "rename": True, "remoteControl": True})
        self.assertIn("/remote-control Lane v1 3 #2", out)

    def test_a_branch_name_in_the_copys_own_record_is_skipped(self):
        (Path(move.RECORDS) / f"{self.SID}.json").write_text(json.dumps({"name": "/orca-fleet:conduct (Branch 4)"}))
        _, ask = self.run_it({"sessionId": self.SID, "name": "/orca-fleet:conduct (Branch 4)", "nameSource": "user",
                              "formerNames": [{"name": "x", "sessionId": self.OLD}]})
        self.assertEqual((ask["name"], ask["rename"]), ("Lane v1 3 #2 \u00b7 x", True))

    def test_linked_and_named_does_nothing(self):
        out, ask = self.run_it({"sessionId": self.SID, "name": "Lane v1 3 #2 \u00b7 x", "nameSource": "user",
                                "bridgeSessionId": "session_1"})
        self.assertIsNone(ask)
        self.assertIn("Nothing to do", out)

    def test_same_id_move_is_not_relinked(self):
        move.MOVES.mkdir(parents=True, exist_ok=True)
        (move.MOVES / f"{self.SID}.md").write_text("# move note\n")
        out, ask = self.run_it({"sessionId": self.SID, "name": "Lane v1 3 #2 \u00b7 x", "nameSource": "user",
                                "bridgeSessionId": "session_1"})
        self.assertIsNone(ask)
        # same id but not linked: Remote Control is still asked for, never a rename
        _, ask = self.run_it({"sessionId": self.SID, "name": "something else", "nameSource": "auto"})
        self.assertEqual((ask["rename"], ask["remoteControl"]), (False, True))

    def test_named_but_unlinked_only_relinks(self):
        _, ask = self.run_it({"sessionId": self.SID, "name": "Lane v1 3 #2 \u00b7 x", "nameSource": "user"})
        self.assertEqual((ask["rename"], ask["remoteControl"]), (False, True))


class Limited(unittest.TestCase):
    def setUp(self):
        self.q = Path(tempfile.mkdtemp())
        move.QUOTA = self.q

    def write(self, percent, reset):
        w = {"percent": percent}
        if reset is not None:
            w["resetsAt"] = reset.isoformat().replace("+00:00", "Z")
        (self.q / "a.json").write_text(json.dumps({"windows": {"five_hour": w}}))

    def test_no_reading_is_not_limited(self):
        self.assertFalse(move.limited("a"))

    def test_full_window_with_reset_ahead_is_limited(self):
        self.write(100, datetime.now(timezone.utc) + timedelta(hours=1))
        self.assertTrue(move.limited("a"))

    def test_full_window_already_reset_is_not_limited(self):
        self.write(100, datetime.now(timezone.utc) - timedelta(minutes=1))
        self.assertFalse(move.limited("a"))

    def test_below_full_is_not_limited(self):
        self.write(99, datetime.now(timezone.utc) + timedelta(hours=1))
        self.assertFalse(move.limited("a"))


class MoveAll(unittest.TestCase):
    """The whole command on fake accounts: src and dst are twins, sessions are files on disk."""

    PATCHED = ("MOVES", "QUOTA", "REPORTING", "TERM_WAIT_S", "accounts", "alive", "send_term", "open_window",
               "resumed_pid", "read_config", "preflight_checks", "ps", "this_session")

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(move, k, v)
        move.time.sleep = self.sleep

    def setUp(self):
        self.saved = {k: getattr(move, k) for k in self.PATCHED}
        self.sleep = move.time.sleep
        root = Path(tempfile.mkdtemp())
        self.src, self.dst = root / "src", root / "dst"
        (self.src / "sessions").mkdir(parents=True)
        self.dst.mkdir()
        move.MOVES = root / "moves"
        move.QUOTA = root / "quota"
        move.REPORTING = root / "reporting"
        move.TERM_WAIT_S = 2
        self.ended, self.typed, self.live = [], [], set()
        move.accounts = lambda: {"src": {"dir": str(self.src), "family": "f"},
                                 "dst": {"dir": str(self.dst), "family": "f"}}
        move.alive = lambda pid, start=None: pid in self.live
        move.send_term = lambda pid: (self.ended.append(pid), self.live.discard(pid))
        move.open_window = lambda script: (self.typed.append(str(script)), True)[1]
        move.resumed_pid = lambda sid, tdir: 1
        move.read_config = lambda: {}
        move.preflight_checks = lambda *a, **k: ([], [])
        move.ps = lambda pid, fields: "ttys001" if fields == "tty=" else ""
        move.this_session = lambda d: None
        move.time.sleep = lambda s: None

    def add(self, r):
        (self.src / "sessions" / f"{r['pid']}.json").write_text(json.dumps(r))
        self.live.add(r["pid"])

    def run_it(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = move.move_all("dst", account="src", **kw)
        return code, out.getvalue()

    def test_dry_run_changes_nothing(self):
        self.add(rec(11, "idle"))
        self.add(rec(12, "waiting", "dialog open"))
        code, out = self.run_it(dry=True, wait=0)
        self.assertEqual(code, 0)
        self.assertIn("would move S11: idle", out)
        self.assertIn("skipped S12", out)
        self.assertEqual(self.ended, [])
        self.assertEqual(self.typed, [])
        self.assertFalse(move.MOVES.exists())

    def test_moves_idle_skips_prompt_and_stays_busy(self):
        self.add(rec(11, "idle"))
        self.add(rec(12, "waiting", "dialog open"))
        self.add(rec(13, "busy"))
        code, out = self.run_it(wait=0)
        self.assertEqual(self.ended, [11])
        self.assertEqual(self.typed, [str(move.MOVES / "00000011.sh")])
        script = move.MOVES / "00000011.sh"
        self.assertIn(" claude --remote-control --resume 00000011-", script.read_text())
        self.assertNotIn(" -n ", script.read_text())  # an automatic name stays automatic
        self.assertIn(f"CLAUDE_CONFIG_DIR={self.dst}", script.read_text())
        self.assertTrue((move.MOVES / "00000011-0000-4000-8000-000000000000.md").exists())
        self.assertIn("skipped S12", out)
        self.assertIn("skipped S13: still busy", out)
        self.assertIn("running on dst: S11", out)
        self.assertIn("done: 1 moved, 2 skipped.", out)

    def test_a_named_session_reopens_with_its_name(self):
        r = rec(14, "idle", name="Orchestrator v2 #7")
        r["nameSource"] = "user"
        self.add(r)
        self.run_it(wait=0)
        body = (move.MOVES / "00000014.sh").read_text(encoding="utf-8")
        self.assertIn(" claude -n 'Orchestrator v2 #7' --remote-control 'Orchestrator v2 #7' --resume 00000014-", body)

    def test_busy_that_goes_idle_within_the_wait_is_moved(self):
        r = rec(13, "busy")
        self.add(r)
        calls = {"n": 0}
        real_reread = move.reread

        def reread(d, x):
            calls["n"] += 1
            if calls["n"] >= 2:
                (self.src / "sessions" / "13.json").write_text(json.dumps(dict(r, status="idle")))
            return real_reread(d, x)
        move.reread = reread
        try:
            code, out = self.run_it(wait=30)
        finally:
            move.reread = real_reread
        self.assertEqual(self.ended, [13])
        self.assertIn("moved S13", out)

    def test_force_moves_a_permission_prompt(self):
        self.add(rec(12, "waiting", "dialog open"))
        self.run_it(wait=0, force=True)
        self.assertEqual(self.ended, [12])

    def test_assume_limited_moves_background_shells(self):
        self.add(rec(14, "shell"))
        _, out = self.run_it(wait=0)
        self.assertEqual(self.ended, [])
        self.run_it(wait=0, assume_limited=True)
        self.assertEqual(self.ended, [14])

    def test_a_session_that_will_not_exit_is_reported_not_typed(self):
        self.add(rec(15, "idle"))
        move.send_term = lambda pid: self.ended.append(pid)  # stays alive
        clock = {"t": 1000.0}

        def tick():
            clock["t"] += 1
            return clock["t"]
        real_time = move.time.time
        move.time.time = tick
        try:
            _, out = self.run_it(wait=0)
        finally:
            move.time.time = real_time
        self.assertEqual(self.typed, [])
        self.assertIn("skipped S15: still running", out)

    def test_refuses_a_target_outside_the_family(self):
        move.accounts = lambda: {"src": {"dir": str(self.src), "family": "f"},
                                 "dst": {"dir": str(self.dst), "family": "g"}}
        code, out = self.run_it(wait=0)
        self.assertEqual(code, 1)
        self.assertIn("not a twin", out)

    def test_waiting_on_a_question_moves_with_a_reask_section(self):
        self.add(rec(16, "waiting", "input needed"))
        self.run_it(wait=0)
        self.assertEqual(self.ended, [16])
        note = (move.MOVES / "00000016-0000-4000-8000-000000000000.md").read_text()
        self.assertIn("## Re-ask on arrival", note)
        self.assertIn("AskUserQuestion", note)
        self.assertIn("## MCP servers", note)

    def test_an_idle_session_gets_no_reask(self):
        self.add(rec(11, "idle"))
        self.run_it(wait=0)
        note = (move.MOVES / "00000011-0000-4000-8000-000000000000.md").read_text()
        self.assertNotIn("Re-ask", note)

    def test_refuses_while_preflight_lists_anything(self):
        self.add(rec(11, "idle"))
        move.preflight_checks = lambda *a, **k: (["sign in once on dst: miro."], [])
        code, out = self.run_it(wait=0)
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        self.assertEqual(self.ended, [])
        code, out = self.run_it(wait=0, skip_preflight=True)
        self.assertEqual(self.ended, [11])

    def test_a_window_not_seen_on_the_target_is_reported(self):
        self.add(rec(11, "idle"))
        move.resumed_pid = lambda sid, tdir: None
        clock = {"t": 1000.0}

        def tick():
            clock["t"] += 5
            return clock["t"]
        real_time = move.time.time
        move.time.time = tick
        try:
            _, out = self.run_it(wait=0)
        finally:
            move.time.time = real_time
        self.assertIn("NOT SEEN on dst", out)


class Resume(unittest.TestCase):
    def setUp(self):
        self.real_read_config, self.real_ps = move.read_config, move.ps
        self.real_read_seat = move.read_seat

    def tearDown(self):
        move.read_config, move.ps, move.read_seat = self.real_read_config, self.real_ps, self.real_read_seat

    def test_ps_runs_in_the_c_locale(self):
        self.assertEqual(move.C_ENV["LC_ALL"], "C")
        seen = {}
        real_run = move.subprocess.run

        def run(cmd, **kw):
            seen["env"] = kw.get("env")
            return real_run(["true"], capture_output=True, text=True)
        move.subprocess.run = run
        try:
            move.ps(os.getpid(), "lstart=")
        finally:
            move.subprocess.run = real_run
        self.assertEqual(seen["env"]["LC_ALL"], "C")

    def test_trial_window_from_config_enrols_a_session_with_no_record(self):
        import tempfile, json as _j
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".claude"))
            with open(os.path.join(d, ".claude", "orca-strator.json"), "w") as f:
                _j.dump({"compactTrial": {"window": 550000, "roles": ["admiral"], "fleets": ["structure"]}}, f)
            sub = os.path.join(d, "x")
            os.makedirs(sub)
            self.assertEqual(move.config_trial_window("Admiral #20", sub), 550000)
            self.assertEqual(move.config_trial_window("Orchestrator structure #4", d), 550000)
            self.assertIsNone(move.config_trial_window("Orchestrator v1 #9", d))
            self.assertIsNone(move.config_trial_window("Lane structure 680 #2 \u00b7 state file", d))
            self.assertIsNone(move.config_trial_window("Admiral #20", "/"))
            real = move.record_autocompact
            try:
                move.record_autocompact = lambda sid: None
                self.assertIn("--autocompact 550000 --resume nore", move.resume_body(d, "/seat", "nore", name="Admiral #20"))
                self.assertNotIn("--autocompact", move.resume_body(d, "/seat", "nore", name="Lane 4"))
            finally:
                move.record_autocompact = real

    def test_body_keeps_the_trial_autocompact_window(self):
        import tempfile, json as _j
        move.read_config = lambda: {}
        recs = {"abc": {"name": "Admiral #20", "trialWindow": 550000},
                "lane": {"name": "Lane structure 680 #2 \u00b7 state file", "trialWindow": 550000},
                "orch": {"name": "Orchestrator #3", "fleet": "structure"}}
        real = move._record
        try:
            move._record = lambda sid: recs.get(sid, {})
            # no project config anywhere above /p: the record decides, for the Admiral only
            self.assertIn("--autocompact 550000 --resume abc", move.resume_body("/p", "/seat", "abc"))
            self.assertNotIn("--autocompact", move.resume_body("/p", "/seat", "xyz"))
            self.assertNotIn("--autocompact", move.resume_body("/p", "/seat", "lane"))
            with tempfile.TemporaryDirectory() as d:
                os.makedirs(os.path.join(d, ".claude"))
                cfg = os.path.join(d, ".claude", "orca-strator.json")
                with open(cfg, "w") as f:
                    _j.dump({"rules": "x"}, f)
                # a config without compactTrial stops the trial, whatever the record says
                self.assertNotIn("--autocompact", move.resume_body(d, "/seat", "abc"))
                with open(cfg, "w") as f:
                    _j.dump({"compactTrial": {"window": 550000, "fleets": ["structure"]}}, f)
                # an old-style orchestrator name takes its fleet from the record
                self.assertIn("--autocompact 550000", move.resume_body(d, "/seat", "orch", name="Orchestrator #3"))
                with open(cfg, "w") as f:
                    _j.dump({"compactTrial": {"window": "abc", "roles": ["admiral"]}}, f)
                self.assertNotIn("--autocompact", move.resume_body(d, "/seat", "abc"))
                with open(cfg, "w") as f:
                    _j.dump([1, 2], f)
                self.assertNotIn("--autocompact", move.resume_body(d, "/seat", "abc"))
        finally:
            move._record = real

    def test_name_shapes_match_orca_fleet(self):
        t = {"window": 550000, "roles": ["admiral"], "fleets": ["structure"]}
        for name, want in [("Admiral#21", 550000), ("Orchestrator structure # 5", 550000),
                           ("orchestrator structure #5", None), ("Orchestrator structure #5 \u00b7 roll up", 550000),
                           ("Admiral #21 \u00b7 roll up", 550000), ("sprint 26 orchestrator", None),
                           ("Checker A #17", None), ("", None), (None, None)]:
            self.assertEqual(move._config_window(name, t), want, name)

    def test_body_sources_the_env_file_and_adds_chrome(self):
        move.read_config = lambda: {"resume_env_file": "/x/secrets.env"}
        body = move.resume_body("/p", "/seat", "abc", chrome=True)
        self.assertTrue(body.startswith("[ -f /x/secrets.env ] && { set -a; . /x/secrets.env; set +a; }; cd /p"))
        self.assertIn(" claude --chrome --remote-control --resume abc '/orca-move:after-move'", body)

    def test_body_without_config_is_plain(self):
        move.read_config = lambda: {}
        body = move.resume_body("/p", "/seat", "abc")
        self.assertRegex(body, r"^cd /p && export CLAUDE_CONFIG_DIR=/seat && export CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG=1 && exec python3 -I \S+/autocopy\.py claude --remote-control --resume abc '/orca-move:after-move'\n$")


    def test_account_dialog_true_leaves_the_box_on(self):
        saved = move.read_config
        move.read_config = lambda: {"account_dialog": "true"}
        try:
            self.assertNotIn("DISABLE_ACCOUNT_DIALOG", move.resume_body("/p", "/seat", "abc"))
        finally:
            move.read_config = saved

    def test_chrome_follows_the_old_process_or_the_source_seat(self):
        move.read_seat = lambda d: {}
        move.ps = lambda pid, f: "claude --chrome --resume x"
        self.assertTrue(move.wants_chrome(1, "/s"))
        move.ps = lambda pid, f: "claude --resume x"
        self.assertFalse(move.wants_chrome(1, "/s"))
        move.read_seat = lambda d: {"claudeInChromeDefaultEnabled": True}
        self.assertTrue(move.wants_chrome(1, "/s"))
        move.ps = lambda pid, f: "claude --no-chrome"
        self.assertFalse(move.wants_chrome(1, "/s"))

    def test_body_keeps_the_session_name(self):
        move.read_config = lambda: {}
        body = move.resume_body("/p", "/seat", "abc", chrome=True, name="Lane 38 #4 \u00b7 it's \"done\"")
        name = "Lane 38 #4 \u00b7 it's \"done\""
        self.assertEqual(move.shlex.split(body.split("exec ", 1)[1].split(" claude ", 1)[0] and "claude " + body.split(" claude ", 1)[1])[:6],
                         ["claude", "--chrome", "-n", name, "--remote-control", name])

    def test_named_session_gets_its_remote_control_name_by_default(self):
        move.read_config = lambda: {}
        body = move.resume_body("/p", "/seat", "abc", name="Orchestrator onboarding #5")
        self.assertIn(" claude -n 'Orchestrator onboarding #5' --remote-control 'Orchestrator onboarding #5'"
                      " --resume abc", body)

    def test_config_can_leave_the_remote_control_name_out(self):
        move.read_config = lambda: {"remote_control_name": "false"}
        body = move.resume_body("/p", "/seat", "abc", name="Lane 4")
        self.assertIn(" claude -n 'Lane 4' --remote-control --resume abc", body)
        body = move.resume_body("/p", "/seat", "abc", name="Lane 4", remote_control=True)
        self.assertIn(" claude -n 'Lane 4' --remote-control 'Lane 4' --resume abc", body)

    def test_body_names_remote_control_too(self):
        move.read_config = lambda: {}
        body = move.resume_body("/p", "/seat", "abc", name="Admiral #16", remote_control=True)
        self.assertIn(" claude -n 'Admiral #16' --remote-control 'Admiral #16' --resume abc", body)
        body = move.resume_body("/p", "/seat", "abc", remote_control=True)
        self.assertIn(" claude --remote-control --resume abc", body)

    def test_name_is_one_safe_line(self):
        self.assertEqual(move.clean_name("a\nb\x07c  d"), "a b c d")
        self.assertIsNone(move.clean_name("  \n "))
        self.assertIsNone(move.clean_name(None))
        self.assertEqual(len(move.clean_name("x" * 500)), 200)

    def test_remote_control_follows_the_old_process(self):
        move.ps = lambda pid, f: "claude --remote-control --resume x"
        self.assertTrue(move.wants_remote_control(1))
        move.ps = lambda pid, f: "claude --resume x --remote-control-session-name-prefix h"
        self.assertFalse(move.wants_remote_control(1))

    def test_resume_answers_the_account_copy_box_unless_turned_off(self):
        old = move.read_config
        try:
            move.read_config = lambda: {}
            self.assertRegex(move.resume_body("/p", "/t", "s1"), r"exec python3 -I '?[^ ]*autocopy\.py'? claude ")
            move.read_config = lambda: {"auto_copy": "false"}
            self.assertIn("exec claude --remote-control --resume s1", move.resume_body("/p", "/t", "s1"))
        finally:
            move.read_config = old

    def test_every_resume_line_carries_remote_control(self):
        old = move.read_config
        try:
            move.read_config = lambda: {}
            body = move.resume_body("/p", "/t", "s1", chrome=True, name="Lane 3 #1 \u00b7 x")
            self.assertIn("--remote-control 'Lane 3 #1 \u00b7 x'", body)
            body = move.resume_body("/p", "/t", "s1", chrome=True, name=None)  # an unnamed session
            self.assertIn("--remote-control --resume", body)
            move.read_config = lambda: {"remote_control_name": "false"}
            self.assertIn("--remote-control --resume", move.resume_body("/p", "/t", "s1", name="N"))
            move.read_config = lambda: {"remote_control": "false"}
            self.assertNotIn("--remote-control", move.resume_body("/p", "/t", "s1", name="N"))
            self.assertIn("--remote-control N --resume", move.resume_body("/p", "/t", "s1", name="N", remote_control=True))
        finally:
            move.read_config = old

    def test_session_name_of_a_seat_move_copy_is_its_kept_name(self):
        d = Path(tempfile.mkdtemp())
        sid = "33333333-0000-4000-8000-000000000000"
        (d / "records").mkdir()
        (d / "records" / f"{sid}.json").write_text(json.dumps(
            {"sessionId": sid, "copiedFrom": "x", "name": "Orchestrator structure #7"}))
        old = move.RECORDS
        move.RECORDS = str(d / "records")
        try:
            r = {"sessionId": sid, "name": "/orca-fleet:conduct (Branch 4)", "nameSource": "user"}
            self.assertEqual(move.session_name(r, str(d)), "Orchestrator structure #7")
            r = {"sessionId": "44444444-0000-4000-8000-000000000000", "name": "Branched session (Branch)",
                 "nameSource": "user"}
            self.assertEqual(move.session_name(r, str(d)), "Branched session (Branch)")  # no record: unchanged
        finally:
            move.RECORDS = old

    def test_move_all_note_lists_what_was_saved(self):
        d = Path(tempfile.mkdtemp())
        sid = "55555555-0000-4000-8000-000000000000"
        (d / "records").mkdir()
        (d / "records" / f"{sid}.json").write_text(json.dumps({"sessionId": sid, "stateFile": str(d / "nope.md")}))
        old = move.RECORDS
        move.RECORDS = str(d / "records")
        try:
            self.assertIn("no state file recorded", move.saved_text(sid))
            sf = d / "s.md"
            sf.write_text("x\n")
            (d / "records" / f"{sid}.json").write_text(json.dumps({"sessionId": sid, "stateFile": str(sf)}))
            out = move.saved_text(sid)
            self.assertIn(f"state file: {sf}", out)
            self.assertIn("last commit:", out)
            self.assertIn("treat as UNCOMMITTED CHANGES", out)  # a temp folder is no git repository
            import subprocess
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            subprocess.run(["git", "-C", str(d), "add", "s.md"], check=True)
            subprocess.run(["git", "-C", str(d), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "s"], check=True)
            self.assertIn("no uncommitted changes", move.saved_text(sid))
            sf.write_text("y\n")
            self.assertIn("UNCOMMITTED CHANGES at the move", move.saved_text(sid))
            self.assertIn("## Saved before the move", move.note_text({"sessionId": sid, "name": "Lane 1"}, "a", "b"))
        finally:
            move.RECORDS = old

    def test_session_name_prefers_a_set_name_then_the_transcript(self):
        d = Path(tempfile.mkdtemp())
        sid = "11111111-0000-4000-8000-000000000000"
        (d / "projects" / "-p").mkdir(parents=True)
        rows = [{"type": "user", "message": "hi"},
                {"type": "custom-title", "customTitle": "Old name", "sessionId": sid},
                {"type": "custom-title", "customTitle": "Lane 2 #3 \u00b7 page access", "sessionId": sid}]
        (d / "projects" / "-p" / f"{sid}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        r = {"sessionId": sid, "name": "Set by hand", "nameSource": "user"}
        self.assertEqual(move.session_name(r, str(d)), "Set by hand")
        r = {"sessionId": sid, "name": "host-polished-kahn", "nameSource": "derived"}
        self.assertEqual(move.session_name(r, str(d)), "Lane 2 #3 \u00b7 page access")
        r = {"sessionId": "22222222-0000-4000-8000-000000000000", "name": "host-polished-kahn", "nameSource": "derived"}
        self.assertIsNone(move.session_name(r, str(d)))

    def test_session_name_keeps_the_sleep_mark_across_a_move(self):
        d = Path(tempfile.mkdtemp())
        sid = "33333333-0000-4000-8000-000000000000"
        (d / "projects" / "-p").mkdir(parents=True)
        rows = [{"type": "custom-title", "customTitle": "Orchestrator clients #3", "sessionId": sid},
                {"type": "custom-title", "customTitle": "Orchestrator clients #3 \U0001F4A4", "sessionId": sid}]
        (d / "projects" / "-p" / f"{sid}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        r = {"sessionId": sid, "name": "Orchestrator clients #3", "nameSource": "user"}
        self.assertEqual(move.session_name(r, str(d)), "Orchestrator clients #3 \U0001F4A4")
        self.assertEqual(move._role_and_fleet("Orchestrator clients #3 \U0001F4A4"), ("orchestrator", "clients"))
        r = {"sessionId": sid, "name": "Something else", "nameSource": "user"}
        self.assertEqual(move.session_name(r, str(d)), "Something else")  # a different set name still wins
        # resumed asleep (pid name carries the mark), then woken: the next move drops the mark
        with open(d / "projects" / "-p" / f"{sid}.jsonl", "a") as f:
            f.write(json.dumps({"type": "custom-title", "customTitle": "Orchestrator clients #3", "sessionId": sid}) + "\n")
        r = {"sessionId": sid, "name": "Orchestrator clients #3 \U0001F4A4", "nameSource": "user"}
        self.assertEqual(move.session_name(r, str(d)), "Orchestrator clients #3")


class Preflight(unittest.TestCase):
    """Two fake seats on disk; the MCP health check is replaced."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.s, self.t = root / "s", root / "t"
        self.s.mkdir()
        self.t.mkdir()
        self.saved = (move.accounts, move.mcp_health, move.read_config, move.SEATS_SEEN)
        move.accounts = lambda: {"s": {"dir": str(self.s), "family": "f"}, "t": {"dir": str(self.t), "family": "f"}}
        self.health = {}
        move.mcp_health = lambda d, cwd: dict(self.health.get(d, {}))
        move.read_config = lambda: {}
        move.SEATS_SEEN = root / "seats-seen"
        self.src = {"oauthAccount": {"emailAddress": "a@example.com"}, "mcpServers": {"m1": {"command": "x"}},
                    "projects": {"/p": {"hasTrustDialogAccepted": True, "enabledMcpjsonServers": ["db"]}},
                    "claudeInChromeDefaultEnabled": True, "hasCompletedClaudeInChromeOnboarding": True,
                    "chromeExtension": {"pairedDeviceId": "d"}, "cachedChromeExtensionInstalled": True}
        (self.s / ".claude.json").write_text(json.dumps(self.src))

    def tearDown(self):
        move.accounts, move.mcp_health, move.read_config, move.SEATS_SEEN = self.saved

    def seat(self, data):
        (self.t / ".claude.json").write_text(json.dumps(data))

    def test_a_ready_seat_is_clean(self):
        self.seat(self.src)
        self.assertEqual(move.preflight_checks("s", "t", ["/p"]), ([], []))

    def test_not_logged_in_is_listed_and_not_fixed(self):
        self.seat({k: v for k, v in self.src.items() if k != "oauthAccount"})
        todo, fixed = move.preflight_checks("s", "t", ["/p"], fix=True)
        self.assertEqual(len(todo), 1)
        self.assertIn("not logged in", todo[0])
        self.assertNotIn("oauthAccount", json.loads((self.t / ".claude.json").read_text()))

    def test_fix_copies_settings_but_never_the_login(self):
        self.seat({"oauthAccount": {"emailAddress": "b@example.com"}})
        todo, _ = move.preflight_checks("s", "t", ["/p"])
        self.assertEqual(len(todo), 3)  # servers, project, chrome
        todo, fixed = move.preflight_checks("s", "t", ["/p"], fix=True)
        self.assertEqual(todo, [])
        self.assertEqual(len(fixed), 3)
        got = json.loads((self.t / ".claude.json").read_text())
        self.assertEqual(got["oauthAccount"]["emailAddress"], "b@example.com")
        self.assertIn("m1", got["mcpServers"])
        self.assertTrue(got["projects"]["/p"]["hasTrustDialogAccepted"])
        self.assertEqual(got["projects"]["/p"]["enabledMcpjsonServers"], ["db"])
        self.assertTrue(got["claudeInChromeDefaultEnabled"])
        self.assertEqual(move.preflight_checks("s", "t", ["/p"]), ([], []))

    def test_only_servers_that_work_on_the_source_need_a_sign_in(self):
        self.seat(self.src)
        self.health = {str(self.s): {"miro": "ok", "canva": "auth"}, str(self.t): {"miro": "auth", "canva": "auth"}}
        todo, _ = move.preflight_checks("s", "t", ["/p"])
        self.assertEqual(len(todo), 1)
        self.assertIn("sign in once on t: miro.", todo[0])
        self.assertIn("command claude", todo[0])

    def test_a_new_seat_runs_the_hook_once_with_fix(self):
        self.seat(self.src)
        mark = self.t / "hook-ran"
        move.read_config = lambda: {"after_new_seat": f"touch {mark}"}
        todo, _ = move.preflight_checks("s", "t", ["/p"])
        self.assertIn("new seat", todo[0])
        self.assertFalse(mark.exists())
        todo, fixed = move.preflight_checks("s", "t", ["/p"], fix=True)
        self.assertEqual(todo, [])
        self.assertTrue(mark.exists())
        mark.unlink()
        self.assertEqual(move.preflight_checks("s", "t", ["/p"], fix=True), ([], []))
        self.assertFalse(mark.exists())

    def test_a_connector_missing_on_either_side_is_reported(self):
        self.seat(self.src)
        self.health = {str(self.s): {"claude.ai Gmail": "ok", "miro": "ok"},
                       str(self.t): {"miro": "ok", "extra-tool": "ok"}}
        todo, fixed = move.preflight_checks("s", "t", ["/p"])
        self.assertEqual(len(todo), 1)
        self.assertIn("missing on t, working on s: claude.ai Gmail", todo[0])
        self.assertTrue(any(f.startswith("note: t has servers s does not: extra-tool") for f in fixed))
        # a server that fails on the source is not a gap the move makes
        self.health[str(self.s)]["claude.ai Gmail"] = "auth"
        self.assertEqual(move.preflight_checks("s", "t", ["/p"])[0], [])


class TranscriptCrons(unittest.TestCase):
    """move-all lists a session's crons and the sessions it messaged from its transcript."""

    def setUp(self):
        self.cfg = Path(tempfile.mkdtemp())
        (self.cfg / "projects" / "-p").mkdir(parents=True)
        self.sid = "11111111-0000-4000-8000-000000000000"

    def write(self, entries):
        with open(self.cfg / "projects" / "-p" / f"{self.sid}.jsonl", "w") as f:
            for at, content in entries:
                f.write(json.dumps({"timestamp": at, "message": {"content": content}}) + "\n")

    @staticmethod
    def use(i, name, inp):
        return [{"type": "tool_use", "id": i, "name": name, "input": inp}]

    @staticmethod
    def result(i, text):
        return [{"type": "tool_result", "tool_use_id": i, "content": text}]

    def test_live_crons_minus_deleted_since_process_start(self):
        t0, t1 = "2026-11-29T10:00:00.000Z", "2026-11-29T12:00:00.000Z"
        self.write([
            (t0, self.use("a", "CronCreate", {"cron": "1 * * * *", "prompt": "/old", "recurring": True})),
            (t0, self.result("a", "Scheduled recurring job aaaaaaaa (Every hour)")),
            (t1, self.use("b", "CronCreate", {"cron": "7 * * * *", "prompt": "/status", "recurring": True})),
            (t1, self.result("b", "Scheduled recurring job bbbbbbbb (Every hour)")),
            (t1, self.use("c", "CronCreate", {"cron": "9 13 * * *", "prompt": "/once", "recurring": False})),
            (t1, self.result("c", [{"type": "text", "text": "Scheduled one-shot task cccccccc (9 13 * * *). It will fire once then auto-delete."}])),
            (t1, self.use("g", "CronCreate", {"cron": "0 9 31 12 *", "prompt": "/remind", "recurring": False})),
            (t1, self.result("g", "Scheduled one-shot task dddddddd (0 9 31 12 *). It will fire once then auto-delete.")),
            (t1, self.use("h", "CronCreate", {"cron": "0 9 1 1 *", "prompt": "/fired", "recurring": False})),
            (t1, self.result("h", "Scheduled one-shot task eeeeeeee (0 9 1 1 *). It will fire once then auto-delete.")),
            (t1, self.use("d", "CronDelete", {"id": "cccccccc"})),
            (t1, self.use("e", "SendMessage", {"to": "uds:/tmp/x.sock", "message": "hi"})),
            (t1, self.use("f", "SendMessage", {"to": "main", "message": "hi"})),
        ])
        start = datetime(2026, 11, 29, 11, tzinfo=timezone.utc).timestamp() * 1000
        crons, sent = move.transcript_events(str(self.cfg), self.sid, start, now=datetime(2026, 11, 30, 9))
        # aaaa was before this process, cccc deleted; dddd (31 Dec) and eeee (1 Jan, so next year) pending
        self.assertEqual(sorted(c["id"] for c in crons), ["bbbbbbbb", "dddddddd", "eeeeeeee"])
        self.assertEqual(sent, ["uds:/tmp/x.sock"])
        rec = {"sessionId": self.sid, "name": "Lane 3 #1 · demo", "startedAt": start}
        saved = move.reporting_of
        move.reporting_of = lambda sid: {"kind": "orchestrator", "name": "Orch #2", "address": "uds:/tmp/o.sock"}
        try:
            note = move.note_text(rec, "s", "t", str(self.cfg))
        finally:
            move.reporting_of = saved
        self.assertIn("- `7 * * * *`, recurring, prompt: /status", note)
        self.assertNotIn("unknown", note.split("## Background work")[0])
        self.assertIn("Orch #2 (uds:/tmp/o.sock)", note)
        self.assertIn("uds:/tmp/x.sock", note)

    def test_a_one_shot_runs_the_first_time_after_it_was_made(self):
        made = datetime(2026, 12, 30, 12).timestamp() * 1000
        jan = {"cron": "0 9 2 1 *", "recurring": False, "at": made}
        self.assertFalse(move.fired(jan, datetime(2026, 12, 31, 9)))
        self.assertTrue(move.fired(jan, datetime(2027, 1, 2, 10)))
        dec = {"cron": "0 9 30 12 *", "recurring": False, "at": datetime(2026, 12, 29, 12).timestamp() * 1000}
        self.assertFalse(move.fired(dec, datetime(2026, 12, 30, 8)))
        self.assertTrue(move.fired(dec, datetime(2027, 1, 2, 10)))
        self.assertFalse(move.fired({"cron": "0 9 2 1 *", "recurring": True, "at": made}, datetime(2030, 1, 1)))

    def test_no_transcript_says_unknown(self):
        note = move.note_text({"sessionId": self.sid, "startedAt": 0}, "s", "t", str(self.cfg))
        self.assertIn("## Crons\nunknown", note)


class SelfMove(unittest.TestCase):
    """The helper after this session's own exit: a new window unless it already reopened."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.saved = {k: getattr(move, k) for k in ("MOVES", "alive", "resume_running", "resumed_pid",
                                                     "open_window", "SELF_GRACE_S", "WAIT_START_S")}
        move.MOVES = root
        move.alive = lambda pid, start=None: False
        move.SELF_GRACE_S = 0
        move.WAIT_START_S = 0
        self.opened = []
        move.open_window = lambda s: (self.opened.append(s), True)[1]
        move.resumed_pid = lambda sid, d: None
        (root / "abcdef12.json").write_text(json.dumps({"session": "abcdef12-x", "pid": 9, "to": "t", "toDir": "/t",
                                                        "script": str(root / "abcdef12.sh"), "line": "sh x"}))

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(move, k, v)

    def test_opens_a_new_window_after_the_exit(self):
        move.resume_running = lambda sid: False
        move.helper("abcdef12-x")
        self.assertEqual(len(self.opened), 1)

    def test_does_nothing_when_already_reopened_by_hand(self):
        move.SELF_GRACE_S = 5
        move.resume_running = lambda sid: True
        move.helper("abcdef12-x")
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
