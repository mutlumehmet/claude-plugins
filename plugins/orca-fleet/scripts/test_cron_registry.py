#!/usr/bin/env python3
"""Tests for cron_registry.py: the on-disk copy of each session's crons.

Run: python3 -I plugins/orca-fleet/scripts/test_cron_registry.py
Files go to a temporary folder; nothing in ~/.config is touched.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cron_registry as cr  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"


def create(cid="abcd1234", cron="7 * * * *", recurring=True, prompt="/status", response=None):
    return {"session_id": SID, "tool_name": "CronCreate",
            "tool_input": {"cron": cron, "prompt": prompt, "recurring": recurring},
            "tool_response": response if response is not None else f"Scheduled recurring job {cid} (every hour)"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.p = [mock.patch.object(cr, "BASE", base), mock.patch.object(cr, "CRONS_DIR", base / "crons"),
                  mock.patch.object(cr, "LOG", base / "logs" / "cron-registry.log"),
                  mock.patch.object(cr, "session_name", lambda sid: ("Lane 7 · import", "/cfg"))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()


class HookTests(Base):
    def test_create_writes_entry(self):
        self.assertEqual(cr.handle(create()), "added")
        d = cr.load(SID)
        self.assertEqual(d["name"], "Lane 7 · import")
        self.assertEqual([c["id"] for c in d["crons"]], ["abcd1234"])
        self.assertEqual(d["crons"][0]["cron"], "7 * * * *")

    def test_one_shot_response_and_long_prompt(self):
        cr.handle(create(cid="", response="Scheduled one-shot task 9f9f9f9f at 13:09", recurring=False,
                         prompt="x" * 500))
        c = cr.load(SID)["crons"][0]
        self.assertEqual(c["id"], "9f9f9f9f")
        self.assertFalse(c["recurring"])
        self.assertEqual(len(c["prompt"]), cr.PROMPT_CHARS)

    def test_dict_response_id(self):
        cr.handle(create(response={"id": "deadbeef", "humanSchedule": "hourly"}))
        self.assertEqual(cr.load(SID)["crons"][0]["id"], "deadbeef")

    def test_no_id_is_logged_not_written(self):
        self.assertEqual(cr.handle(create(response="something else")), "no id")
        self.assertFalse(cr.path_for(SID).exists())

    def test_delete_removes_and_empty_file_goes(self):
        cr.handle(create(cid="aaaaaaaa"))
        cr.handle(create(cid="bbbbbbbb"))
        cr.handle({"session_id": SID, "tool_name": "CronDelete", "tool_input": {"id": "aaaaaaaa"}})
        self.assertEqual([c["id"] for c in cr.load(SID)["crons"]], ["bbbbbbbb"])
        cr.handle({"session_id": SID, "tool_name": "CronDelete", "tool_input": {"id": "bbbbbbbb"}})
        self.assertFalse(cr.path_for(SID).exists())

    def test_same_id_twice_is_one_entry(self):
        cr.handle(create(cid="aaaaaaaa"))
        cr.handle(create(cid="aaaaaaaa", cron="9 * * * *"))
        crons = cr.load(SID)["crons"]
        self.assertEqual(len(crons), 1)
        self.assertEqual(crons[0]["cron"], "9 * * * *")

    def test_other_tools_ignored(self):
        self.assertEqual(cr.handle({"session_id": SID, "tool_name": "Bash", "tool_input": {}}), "ignored")

    def test_main_never_fails_on_bad_input(self):
        with mock.patch.object(sys, "stdin", io.StringIO("not json")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cr.main([]), 0)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("hook error", cr.LOG.read_text())


class ReaderTests(Base):
    def test_dead_session_is_gone_and_pruned(self):
        cr.handle(create())
        self.assertEqual(cr.read_all(live={}), [])
        self.assertTrue(cr.path_for(SID).exists())
        cr.read_all(live={}, prune=True)
        self.assertFalse(cr.path_for(SID).exists())

    def test_live_session_listed_with_live_name(self):
        cr.handle(create())
        rows = cr.read_all(live={SID: {"name": "Lane 7 #2 · import"}})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Lane 7 #2 · import")
        self.assertEqual(rows[0]["sessionId"], SID)

    def test_fired_one_shot_dropped(self):
        made = datetime(2026, 12, 6, 10, 0)
        with mock.patch.object(cr.time, "time", return_value=made.timestamp()):
            cr.handle(create(cid="cccccccc", cron="30 11 6 12 *", recurring=False))
        live = {SID: {"name": "x"}}
        self.assertEqual(len(cr.read_all(live=live, now=datetime(2026, 12, 6, 11, 0))), 1)
        self.assertEqual(cr.read_all(live=live, now=datetime(2026, 12, 6, 12, 0)), [])

    def test_cron_from_earlier_process_dropped(self):
        with mock.patch.object(cr.time, "time", return_value=1000.0):
            cr.handle(create(cid="aaaaaaaa"))
        with mock.patch.object(cr.time, "time", return_value=5000.0):
            cr.handle(create(cid="bbbbbbbb"))
        rows = cr.read_all(live={SID: {"name": "x", "startedAt": 3000 * 1000}}, now=datetime.fromtimestamp(6000))
        self.assertEqual([r["id"] for r in rows], ["bbbbbbbb"])

    def test_recurring_expires_after_30_days(self):
        made = datetime(2026, 11, 1, 10, 0)
        with mock.patch.object(cr.time, "time", return_value=made.timestamp()):
            cr.handle(create(cid="aaaaaaaa"))
        live = {SID: {"name": "x"}}
        self.assertEqual(len(cr.read_all(live=live, now=datetime(2026, 11, 30, 10, 0))), 1)
        self.assertEqual(cr.read_all(live=live, now=datetime(2026, 12, 2, 10, 0)), [])

    def test_max_age_from_response(self):
        made = datetime(2026, 12, 1, 10, 0)
        with mock.patch.object(cr.time, "time", return_value=made.timestamp()):
            cr.handle(create(cid="aaaaaaaa", response="Scheduled recurring job aaaaaaaa. Auto-expires after 7 days."))
        c = cr.load(SID)["crons"][0]
        self.assertEqual(c["maxAgeMs"], 7 * 86400 * 1000)
        live = {SID: {"name": "x"}}
        self.assertEqual(len(cr.read_all(live=live, now=datetime(2026, 12, 7, 10, 0))), 1)
        self.assertEqual(cr.read_all(live=live, now=datetime(2026, 12, 9, 10, 0)), [])

    def test_durable_survives_new_process(self):
        with mock.patch.object(cr.time, "time", return_value=1000.0):
            ev = create(cid="aaaaaaaa")
            ev["tool_input"]["durable"] = True
            cr.handle(ev)
            cr.handle(create(cid="bbbbbbbb"))
        rows = cr.read_all(live={SID: {"name": "x", "startedAt": 3000 * 1000}}, now=datetime.fromtimestamp(4000))
        self.assertEqual([r["id"] for r in rows], ["aaaaaaaa"])
        self.assertTrue(rows[0]["durable"])

    def test_durable_from_result_only(self):
        cr.handle(create(cid="aaaaaaaa", response={"id": "aaaaaaaa", "durable": True, "humanSchedule": "hourly"}))
        self.assertTrue(cr.load(SID)["crons"][0]["durable"])
        cr.handle(create(cid="bbbbbbbb", response={"id": "bbbbbbbb", "durable": False}))
        self.assertFalse(cr.load(SID)["crons"][1]["durable"])

    def test_prune_removes_orphan_lock_but_not_held_one(self):
        cr.handle(create())
        cr.handle({"session_id": SID, "tool_name": "CronDelete", "tool_input": {"id": "abcd1234"}})
        lock = cr.CRONS_DIR / f"{SID}.lock"
        self.assertTrue(lock.exists())
        self.assertFalse(cr.path_for(SID).exists())
        with cr._Lock("held-session"):
            cr.read_all(live={}, prune=True)
            self.assertTrue((cr.CRONS_DIR / "held-session.lock").exists())
        self.assertFalse(lock.exists())

    def test_list_output(self):
        cr.handle(create())
        with mock.patch.object(cr, "live_sessions", return_value={SID: {"name": "Lane 7"}}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            cr.main(["--list", "--json"])
        self.assertEqual(json.loads(out.getvalue())[0]["id"], "abcd1234")


class LiveTests(unittest.TestCase):
    def test_live_sessions_needs_running_pid(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "sessions"))
            Path(d, "sessions", "1.json").write_text(json.dumps({"sessionId": "live", "pid": os.getpid()}))
            Path(d, "sessions", "2.json").write_text(json.dumps({"sessionId": "dead", "pid": 999999}))
            with mock.patch.object(cr, "config_dirs", return_value=[d]):
                self.assertEqual(set(cr.live_sessions()), {"live"})


class PidReuseTests(unittest.TestCase):
    def test_reused_pid_is_not_live(self):
        rec = {"sessionId": "s", "pid": os.getpid(), "procStart": "Sun Dec  6 18:54:03 2026"}
        with mock.patch.object(cr, "_proc_start", return_value="Mon Dec 7 01:00:00 2026"):
            self.assertFalse(cr._same_process(rec))
        with mock.patch.object(cr, "_proc_start", return_value="Sun Dec 6 18:54:03 2026"):
            self.assertTrue(cr._same_process(rec))

    def test_own_start_matches_ps_format(self):
        start = cr._proc_start(os.getpid())
        self.assertRegex(start, r"^\w{3} \w{3} \d+ \d\d:\d\d:\d\d \d{4}$")


class ConcurrencyTests(unittest.TestCase):
    def test_parallel_hook_runs_keep_every_entry(self):
        n = 30
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cron_registry.py")
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, HOME=d, ORCA_STRATOR_HOME=os.path.join(d, "orca"))
            env.pop("CLAUDE_CONFIG_DIR", None)
            procs = []
            for i in range(n):
                ev = create(cid=f"{i:08x}")
                p = subprocess.Popen([sys.executable, "-I", script], stdin=subprocess.PIPE, env=env)
                procs.append((p, json.dumps(ev).encode()))
            for p, data in procs:
                p.stdin.write(data)
                p.stdin.close()
            for p, _ in procs:
                self.assertEqual(p.wait(timeout=30), 0)
            saved = json.loads(Path(d, "orca", "crons", f"{SID}.json").read_text())
            self.assertEqual(sorted(c["id"] for c in saved["crons"]), sorted(f"{i:08x}" for i in range(n)))


if __name__ == "__main__":
    unittest.main(verbosity=1)
