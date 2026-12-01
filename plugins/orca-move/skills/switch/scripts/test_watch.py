#!/usr/bin/env python3
"""Tests for watch.py, the five-hour watcher. Run: python3 -I plugins/orca-move/skills/switch/scripts/test_watch.py
Nothing real is read or moved: readings, the peers list and the log live in a temp folder."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "watch.py")
spec = importlib.util.spec_from_file_location("watch", SCRIPT)
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)

NOW = time.time()
CFG = dict(watch.DEFAULTS)
FAMS = {"a": "a", "b": "a", "c": "a"}


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def rd(five=None, seven=10, reset_in=3 * 3600, age=60):
    return {"fresh": age <= watch.STALE_S, "age": age, "five": five, "seven": seven,
            "fiveReset": NOW + reset_in if five is not None else None, "why": "" if age <= watch.STALE_S else "stale"}


def sess(sid, state, used):
    return {"sessionId": sid, "title": sid, "state": state, "pid": 1, "context": {"used": used}}


SESSIONS = [sess("idle-light", "idle", 120000), sess("idle-heavy", "idle", 600000),
            sess("busy-big", "busy", 800000), sess("shell", "shell", 200000), sess("asking", "waiting", 50000)]


def run(readings, sessions=SESSIONS, log=(), serving=lambda pid: False):
    return watch.decide("a", list(sessions), readings, FAMS, list(log), NOW, CFG, serving)


def actions(head):
    return {r["session"]: r["action"] for r in head["rows"]}


class Decide(unittest.TestCase):
    def test_at_85_busy_are_asked_and_idle_light_moved(self):
        head = run({"a": rd(86), "b": rd(10), "c": rd(None)})
        self.assertEqual(actions(head), {"idle-light": "move", "idle-heavy": "wait", "busy-big": "ask",
                                         "shell": "ask", "asking": "wait"})
        self.assertEqual(head["target"], "c")  # no 5h window ranks as 0, below b's 10%
        # nothing is a forced move: busy sessions are only asked
        self.assertNotIn("move", [r["action"] for r in head["rows"] if r["session"] in ("busy-big", "shell")])

    def test_trial_session_is_never_asked_to_hand_over(self):
        head = watch.decide("a", list(SESSIONS), {"a": rd(86), "b": rd(10), "c": rd(None)}, FAMS, [], NOW, CFG,
                            lambda pid: False, trial=lambda s: s["sessionId"] == "busy-big")
        self.assertEqual(actions(head)["busy-big"], "wait")
        self.assertEqual(actions(head)["shell"], "ask")

    def test_busiest_first(self):
        head = run({"a": rd(90), "b": rd(10), "c": rd(20)})
        self.assertEqual(head["rows"][0]["session"], "busy-big")

    def test_under_85_nothing(self):
        self.assertEqual(run({"a": rd(84), "b": rd(10), "c": rd(10)})["rows"], [])

    def test_reset_soon_nothing(self):
        head = run({"a": rd(95, reset_in=44 * 60), "b": rd(10), "c": rd(10)})
        self.assertEqual(head["rows"], [])
        self.assertIn("resets in", head["verdict"])

    def test_stale_or_missing_reading_refuses(self):
        self.assertTrue(run({"a": rd(95, age=16 * 60), "b": rd(10), "c": rd(10)})["verdict"].startswith("refused"))
        missing = watch.reading("nobody-has-this", NOW)
        self.assertFalse(missing["fresh"])
        self.assertTrue(run({"a": missing, "b": rd(10), "c": rd(10)})["verdict"].startswith("refused"))

    def test_empty_session_list_is_a_failure(self):
        self.assertTrue(run({"a": rd(95), "b": rd(10), "c": rd(10)}, sessions=[])["verdict"].startswith("refused"))

    def test_a_twin_read_within_the_hour_is_a_target(self):
        self.assertEqual(run({"a": rd(95), "b": rd(5, age=50 * 60), "c": rd(None, seven=71)})["target"], "b")

    def test_target_must_be_under_its_own_limits(self):
        # b over 75% of its 5h, c over 70% weekly: no target, nothing moves or is asked
        head = run({"a": rd(95), "b": rd(80), "c": rd(None, seven=71)})
        self.assertIsNone(head["target"])
        self.assertEqual(head["rows"], [])
        # a stale twin is no target either
        self.assertIsNone(run({"a": rd(95), "b": rd(5, age=2 * 3600), "c": rd(None, seven=71)})["target"])

    def test_nothing_moves_back_within_two_hours(self):
        log = [{"at": NOW - 3600, "session": "idle-light", "action": "move"}]
        self.assertEqual(actions(run({"a": rd(95), "b": rd(5), "c": rd(5)}, log=log))["idle-light"], "stay")
        log = [{"at": NOW - 3 * 3600, "session": "idle-light", "action": "move"}]
        self.assertEqual(actions(run({"a": rd(95), "b": rd(5), "c": rd(5)}, log=log))["idle-light"], "move")

    def test_asked_once_per_window(self):
        readings = {"a": rd(95), "b": rd(5), "c": rd(5)}
        first = run(readings)
        log = [{"at": NOW, "session": "busy-big", "action": "ask", "episode": first["episode"]}]
        self.assertEqual(actions(run(readings, log=log))["busy-big"], "asked")
        # a new 5h window is a new episode: asked again
        readings["a"] = rd(95, reset_in=4 * 3600)
        self.assertEqual(actions(run(readings, log=log))["busy-big"], "ask")

    def test_a_local_server_or_heavy_context_is_never_moved(self):
        head = run({"a": rd(95), "b": rd(5), "c": rd(5)}, serving=lambda pid: True)
        self.assertEqual(actions(head)["idle-light"], "wait")

    def test_no_five_hour_window_nothing_to_watch(self):
        self.assertIn("nothing to watch", run({"a": rd(None), "b": rd(5), "c": rd(5)})["verdict"])


class WeeklyStop(unittest.TestCase):
    def test_default_is_70(self):
        self.assertEqual(watch.DEFAULTS["place_weekly_stop_percent"], 70)
        self.assertFalse(watch.placeable(rd(10, seven=70), CFG)[0])
        self.assertTrue(watch.placeable(rd(10, seven=69), CFG)[0])

    def test_config_key_moves_the_stop(self):
        cfg = dict(CFG, place_weekly_stop_percent=80)
        self.assertTrue(watch.placeable(rd(10, seven=75), cfg)[0])
        self.assertEqual(watch.placeable(rd(10, seven=80), cfg), (False, "7d at 80%"))

    def test_move_flag_at_92_by_default(self):
        self.assertEqual(watch.DEFAULTS["move_weekly_percent"], 92)
        self.assertTrue(watch.must_move(rd(10, seven=92), CFG))
        self.assertFalse(watch.must_move(rd(10, seven=91.9), CFG))
        self.assertFalse(watch.must_move(rd(10, seven=None), CFG))
        self.assertTrue(watch.must_move(rd(10, seven=85), dict(CFG, move_weekly_percent=85)))

    def test_bad_value_takes_the_default(self):
        with tempfile.TemporaryDirectory() as d:
            cfgfile = os.path.join(d, "config.yaml")
            with open(cfgfile, "w") as f:
                f.write("place_weekly_stop_percent: lots\n")
            old = watch.CONFIG
            watch.CONFIG = watch.Path(cfgfile)
            try:
                self.assertEqual(watch.read_config()["place_weekly_stop_percent"], 70)
                with open(cfgfile, "w") as f:
                    f.write("place_weekly_stop_percent: 60\n")
                self.assertEqual(watch.read_config()["place_weekly_stop_percent"], 60)
                for text, want in (("80 # raise", 80), ("72.5", 72), ("0", 70), ("-5", 70), ("150", 70)):
                    with open(cfgfile, "w") as f:
                        f.write(f"place_weekly_stop_percent: {text}\n")
                    self.assertEqual(watch.read_config()["place_weekly_stop_percent"], want, text)
            finally:
                watch.CONFIG = old


class EndToEnd(unittest.TestCase):
    """The command: reads files, runs a fake peers in the C locale, logs every action."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "quota"))
        for ident, five, seven in (("a", 90, 20), ("b", None, 10)):
            windows = {"seven_day": {"percent": seven, "resetsAt": iso(NOW + 4 * 86400)}}
            if five is not None:
                windows["five_hour"] = {"percent": five, "resetsAt": iso(NOW + 2 * 3600)}
            with open(os.path.join(self.dir, "quota", ident + ".json"), "w") as f:
                json.dump({"id": ident, "family": "a", "windows": windows, "readAt": NOW * 1000}, f)
        self.peers = os.path.join(self.dir, "peers.py")
        rows = [dict(sess("s-idle", "idle", 100000), account="a", pid=os.getpid()),
                dict(sess("s-busy", "busy", 500000), account="a", pid=os.getpid())]
        with open(self.peers, "w") as f:
            f.write("import json, os, sys\n"
                    "assert os.environ.get('LC_ALL') == 'C', 'peers must run in the C locale'\n"
                    f"print(json.dumps({rows!r}))\n")

    def run_it(self, *args):
        env = dict(os.environ, ORCA_STRATOR_DIR=self.dir, ORCA_PEERS_SCRIPT=self.peers,
                   ORCA_WATCH_ACCOUNTS=json.dumps({"a": "a", "b": "a"}))
        r = subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env, timeout=60)
        return r.returncode, r.stdout.strip()

    def test_seats_table_prints_reset_and_weekly_stop(self):
        code, out = self.run_it("seats")
        self.assertEqual(code, 0, out)
        a, b = out.splitlines()
        self.assertRegex(a, r"^a .*5h 90% .*\(resets \d\d:\d\d\) 7d 20% .*NOT placeable: 5h at 90%")
        self.assertRegex(b, r"^b .*5h · .*\(resets ·\) 7d 10% .*placeable: room")
        with open(os.path.join(self.dir, "config.yaml"), "w") as f:
            f.write("place_weekly_stop_percent: 10   # tighter for a test\n")
        code, out = self.run_it("seats")
        self.assertIn("NOT placeable: 7d at 10%", out.splitlines()[1])
        self.assertNotIn("MOVE", out)
        with open(os.path.join(self.dir, "config.yaml"), "w") as f:
            f.write("move_weekly_percent: 15\n")
        code, out = self.run_it("seats")
        a, b = out.splitlines()
        self.assertIn("MOVE: 7d at or over 15%", a)
        self.assertNotIn("MOVE", b)
        code, out = self.run_it("seats", "--json")
        self.assertEqual([r["move"] for r in json.loads(out)], [True, False])

    def test_seats_show_the_label_and_watch_takes_a_label(self):
        os.environ["ORCA_WATCH_LABELS"] = json.dumps({"a": "alpha", "b": "b"})
        try:
            code, out = self.run_it("seats")
            self.assertEqual(code, 0, out)
            a, b = out.splitlines()
            self.assertTrue(a.startswith("alpha (a) "), a)
            self.assertTrue(b.startswith("b "), b)  # no label: the id alone, as before
            code, out = self.run_it("watch", "--account", "Alpha", "--session", "s-busy", "--dry-run")
            self.assertNotIn("Unknown account", out)
            self.assertTrue(out.startswith("a: "), out)
        finally:
            del os.environ["ORCA_WATCH_LABELS"]

    def test_resolve_ignores_case_and_spaces_and_keeps_ids(self):
        names = {"work": "Work A", "workb": "beau"}
        self.assertEqual(watch.resolve("work a", names), "work")
        self.assertEqual(watch.resolve("BEAU", names), "workb")
        self.assertEqual(watch.resolve("workb", names), "workb")
        self.assertEqual(watch.resolve("nobody", names), "nobody")

    def test_busy_session_is_asked_and_logged_once(self):
        code, out = self.run_it("watch", "--account", "a", "--session", "s-busy")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("ask b"), out)
        code, out = self.run_it("watch", "--account", "a", "--session", "s-busy")
        self.assertEqual(code, 3, out)
        with open(os.path.join(self.dir, "moves", "watch.log")) as f:
            asks = [json.loads(l) for l in f if '"ask"' in l and "s-busy" in l]
        self.assertEqual(len(asks), 1)

    def test_one_session_does_not_silence_the_others(self):
        self.assertEqual(self.run_it("watch", "--account", "a", "--session", "s-idle")[0], 0)
        code, out = self.run_it("watch", "--account", "a", "--session", "s-busy")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("ask b"), out)

    def test_a_plain_watch_run_logs_nothing(self):
        self.assertEqual(self.run_it("watch", "--account", "a")[0], 0)
        self.assertEqual(self.run_it("watch", "--account", "a", "--session")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "moves", "watch.log")))
        code, out = self.run_it("watch", "--account", "a", "--session", "s-busy")
        self.assertTrue(out.endswith("ask b"), out)

    def test_no_twin_with_room_exits_4(self):
        with open(os.path.join(self.dir, "quota", "b.json"), "w") as f:
            json.dump({"id": "b", "family": "a", "readAt": (NOW - 3 * 3600) * 1000,
                       "windows": {"seven_day": {"percent": 1, "resetsAt": iso(NOW + 86400)}}}, f)
        self.assertEqual(self.run_it("watch", "--account", "a", "--session", "s-busy")[0], 4)

    def test_idle_light_session_is_moved(self):
        code, out = self.run_it("watch", "--account", "a", "--session", "s-idle", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("move b"), out)

    def test_empty_peers_list_refuses(self):
        with open(self.peers, "w") as f:
            f.write("print('[]')\n")
        code, out = self.run_it("watch", "--account", "a")
        self.assertEqual(code, 1)
        self.assertIn("listed no session", out)


if __name__ == "__main__":
    unittest.main()
