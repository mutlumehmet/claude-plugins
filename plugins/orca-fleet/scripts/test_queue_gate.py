#!/usr/bin/env python3
"""Tests for queue_gate.py. Run: python3 -I plugins/orca-fleet/scripts/test_queue_gate.py (no network)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import queue_gate as qg  # noqa: E402

CFG = {"itemLog": {"file": "items.md", "idPattern": "IT-[0-9]+"},
       "fleets": {"onboarding": {"label": "New users"}}}

# A lane in the middle of a long rewrite, shaped like the 11 Dec 2026 23:35 case: one started row for
# its own job, older rows that mention items it already told, and nothing about the items ordered.
BUSY_STATE = """# State: Lane 33 #3 · ticket replies

## Work in flight
<!-- - <plan or step> | status | next step | <id> -->
- IT-900 ticket pages rewrite, 103 rows | started 23:30Z | lane/IT-900-pages 4a666ed16 | building row 40 of 103
- IT-155 told on the checker's PASS | thread sent | to: Orchestrator onboarding #11
- TOLD 02:46 IT-81 (and IT-83, IT-99 asked of the board lane) | read back
- DONE IT-150 withdrawn to Lane 30

## Drafts not sent
- IT-1 is mentioned here but this is not work in flight
"""

IDLE_STATE = """# State: Lane 35 · stage audit

## Work in flight
"""

ORDER_2335 = ("stage corrections, all 17, first: IT-1 IT-4 IT-62 IT-83 IT-99 IT-101 IT-132 IT-154 "
              "(record round 2 as a revision), then IT-84 IT-85 stage mismatch md vs board")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def lane(self, state, status="busy", fleet="onboarding", name="Lane onboarding 33 #3 · ticket replies"):
        p = Path(self.tmp.name) / f"{abs(hash(state))}.md"
        p.write_text(state)
        return (name, status, {"role": "lane", "fleet": fleet, "stateFile": str(p)})

    def decide(self, msg, target, sender="orchestrator", cfg=CFG):
        return qg.decide(msg, sender, target, cfg)


class Refused(Base):
    def test_replay_2335_busy_lane_refused(self):
        why = self.decide(ORDER_2335, self.lane(BUSY_STATE))
        self.assertIsNotNone(why)
        self.assertIn("busy", why)
        self.assertIn("IT-1,", why)
        self.assertIn("Start a new lane", why)
        self.assertNotIn("IT-155", why)

    def test_idle_by_peers_but_started_row_for_another_item(self):
        why = self.decide("please take IT-77 next", self.lane(BUSY_STATE, status="idle"))
        self.assertIsNotNone(why)
        self.assertIn("started: IT-900", why)

    def test_admiral_is_gated_too(self):
        self.assertIsNotNone(self.decide("take IT-77", self.lane(BUSY_STATE), sender="admiral"))

    def test_free_text_wait_is_not_a_reason(self):
        self.assertIsNotNone(self.decide("take IT-77\nwaits: lane is busy", self.lane(BUSY_STATE)))
        self.assertIsNotNone(self.decide("take IT-77\nKept serial because the lane knows it", self.lane(BUSY_STATE)))

    def test_done_row_is_not_current_work(self):
        self.assertIsNotNone(self.decide("reopen IT-150", self.lane(BUSY_STATE)))

    def test_id_outside_work_in_flight_is_not_current_work(self):
        self.assertIsNotNone(self.decide("do IT-1", self.lane(BUSY_STATE)))

    def test_mention_further_along_a_log_row_is_history(self):
        # the real miss: the busy lane's log rows mentioned some of the ordered items in passing
        why = self.decide("stage corrections first: IT-83 IT-99", self.lane(BUSY_STATE))
        self.assertIn("IT-83, IT-99", why)

    def test_led_by_current_item_but_adding_new_work(self):
        why = self.decide("IT-900 and stage corrections: IT-77 IT-78 IT-79", self.lane(BUSY_STATE))
        self.assertIn("IT-77, IT-78, IT-79, which are not", why)
        self.assertIsNotNone(self.decide("IT-77 IT-900 fix both", self.lane(BUSY_STATE)))

    def test_one_new_build_behind_the_current_item_is_refused(self):
        for m in ("IT-900 looks good. Next, take IT-62 after it", "thanks for IT-900, now build IT-62",
                  "IT-900: rebase, and IT-62 merged so do it next", "IT-900 done, IT-62 answered: build the fix"):
            self.assertIsNotNone(self.decide(m, self.lane(BUSY_STATE)), m)
        for m in ("IT-900: rebase on main, IT-899 merged first", "IT-900: also the archived rows, IT-84 is done",
                  "IT-900 ok; IT-61 PASS on demo"):
            self.assertIsNone(self.decide(m, self.lane(BUSY_STATE)), m)

    def test_led_message_gets_the_rephrase_hint(self):
        why = self.decide("IT-900: rebase now that IT-80 merged", self.lane(BUSY_STATE))
        self.assertIn("own item IT-900", why)
        self.assertIn("say it as news", why)

    def test_log_row_led_by_told_is_not_current(self):
        self.assertIsNotNone(self.decide("redo IT-81 please", self.lane(BUSY_STATE + "- TOLD 01:00 IT-81 to orch\n")))

    def test_hold_and_overlap_must_be_exact(self):
        for w in ("hold: lane is busy", "hold: release freeze", "overlapping is fine", "overlap",
                  "hold: lane is busy (11 Dec)", "hold: freeze until 25 Nov", "overlap a/b", "hold: lane#busy"):
            self.assertIsNotNone(self.decide(f"take IT-77\nwaits: {w}", self.lane(BUSY_STATE)), w)

    def test_not_started_rows_do_not_make_an_idle_lane_busy(self):
        state = ("# State: Lane 36\n\n## Work in flight\n- IT-1 plan | not started, waiting on yes\n"
                 "- PARKED 2 Dec, successor not started\n")
        self.assertIsNone(self.decide("take IT-77", self.lane(state, status="idle")))
        self.assertIsNotNone(self.decide("take IT-77", self.lane(state, status="busy")))


class Allowed(Base):
    def test_idle_lane(self):
        self.assertIsNone(self.decide(ORDER_2335, self.lane(IDLE_STATE, status="idle")))

    def test_same_item_as_current_work(self):
        self.assertIsNone(self.decide("IT-900: skip the archived rows", self.lane(BUSY_STATE)))

    def test_item_leading_an_open_row_is_current(self):
        self.assertIsNone(self.decide("IT-155 thread got a reply, read it", self.lane(BUSY_STATE)))

    def test_waits_overlap(self):
        self.assertIsNone(self.decide("take IT-77\nwaits: overlap with lane/IT-900-pages", self.lane(BUSY_STATE)))

    def test_one_current_item_makes_it_about_the_lanes_work(self):
        self.assertIsNone(self.decide("IT-155 thread got a reply, read it", self.lane(BUSY_STATE)))

    def test_answers_with_other_dash_numbers_are_not_orders(self):
        for m in ("Answer to your question: ADR-0342 Fork B says keep it", "the file is UTF-8, use pbpaste",
                  "hash with SHA-256", "copy BTL-04 subject line exactly"):
            self.assertIsNone(self.decide(m, self.lane(BUSY_STATE)), m)

    def test_unreadable_or_empty_state_lets_it_through(self):
        name, status, rec = self.lane(BUSY_STATE)
        self.assertIsNone(self.decide("take IT-77", (name, status, dict(rec, stateFile="/nonexistent/x.md"))))
        self.assertIsNone(self.decide("IT-77: also cover the docs", self.lane(IDLE_STATE, status="busy")))

    def test_lane_with_no_fleet_takes_the_top_level_cap(self):
        cfg = {"itemLog": CFG["itemLog"], "fleets": {"a": {"maxQueuedBuildsPerLane": 2}, "b": {}}}
        self.assertIsNotNone(self.decide("take IT-77", self.lane(BUSY_STATE, fleet=None), cfg=cfg))
        cfg["maxQueuedBuildsPerLane"] = 1
        self.assertIsNone(self.decide("take IT-77", self.lane(BUSY_STATE, fleet=None), cfg=cfg))

    def test_gate_id_pattern(self):
        cfg = dict(CFG, queueGate={"idPattern": "IT-[0-9]+|OPS-[0-9]+"})
        self.assertIsNotNone(self.decide("take OPS-7 next", self.lane(BUSY_STATE), cfg=cfg))
        self.assertIsNone(self.decide("take OPS-7 next", self.lane(BUSY_STATE)))

    def test_other_allowed_waits(self):
        for w in ("budget", "seat", "hold: release freeze (rules.md:40)", "hold: freeze https://example.com/rules#freeze",
                  "single-writer: merge-lock", "overlap with lane/IT-900-pages"):
            self.assertIsNone(self.decide(f"take IT-77\nwaits: {w}", self.lane(BUSY_STATE)), w)

    def test_configured_single_writer(self):
        cfg = dict(CFG, singleWriter=[{"name": "ticket-board", "why": "one writer"}])
        self.assertIsNone(self.decide("take IT-77\nwaits: single-writer: ticket-board", self.lane(BUSY_STATE), cfg=cfg))
        self.assertIsNotNone(self.decide("take IT-77\nwaits: single-writer: other", self.lane(BUSY_STATE), cfg=cfg))

    def test_reply_with_no_id(self):
        self.assertIsNone(self.decide("Close now", self.lane(BUSY_STATE)))
        self.assertIsNone(self.decide("orders updated", self.lane(BUSY_STATE)))

    def test_fyi(self):
        self.assertIsNone(self.decide("FYI: IT-77 went live in the release", self.lane(BUSY_STATE)))

    def test_lane_sender_not_gated(self):
        self.assertIsNone(self.decide("take IT-77", self.lane(BUSY_STATE), sender="lane"))

    def test_target_not_a_lane(self):
        t = ("Checker H #4 · demo checks", "busy", {"role": "checker", "stateFile": ""})
        self.assertIsNone(self.decide("check IT-77", t))
        self.assertIsNone(self.decide("check IT-77", None))

    def test_switched_off(self):
        self.assertIsNone(self.decide("take IT-77", self.lane(BUSY_STATE), cfg=dict(CFG, queueGate=False)))

    def test_project_that_chose_a_queue(self):
        cfg = dict(CFG, maxQueuedBuildsPerLane=1)
        self.assertIsNone(self.decide("take IT-77", self.lane(BUSY_STATE), cfg=cfg))
        cfg = {"itemLog": CFG["itemLog"], "fleets": {"onboarding": {"maxQueuedBuildsPerLane": 2}}}
        self.assertIsNone(self.decide("take IT-77", self.lane(BUSY_STATE), cfg=cfg))
        cfg = {"itemLog": CFG["itemLog"], "maxQueuedBuildsPerLane": 1, "fleets": {"onboarding": {"maxQueuedBuildsPerLane": 0}}}
        self.assertIsNotNone(self.decide("take IT-77", self.lane(BUSY_STATE), cfg=cfg))

    def test_generic_id_without_item_log(self):
        cfg = {"fleets": {"onboarding": {}}}
        self.assertIsNotNone(self.decide("build S9-1702 next", self.lane(BUSY_STATE), cfg=cfg))


class Hook(Base):
    def run_hook(self, msg, role="orchestrator", target=None, cfg=CFG):
        data = {"tool_name": "SendMessage", "session_id": "s1", "cwd": self.tmp.name,
                "tool_input": {"to": "uds:/tmp/cc-socks/1.sock", "message": msg}}
        with mock.patch.object(qg, "sender_role", return_value=role), \
                mock.patch.object(qg, "load_config", return_value=(Path(self.tmp.name), cfg)), \
                mock.patch.object(qg, "find_target", return_value=target):
            return qg.hook_main(json.dumps(data))

    def test_hook_refuses_with_exit_2(self):
        code, why = self.run_hook(ORDER_2335, target=self.lane(BUSY_STATE))
        self.assertEqual(code, 2)
        self.assertIn("Queue gate", why)

    def test_hook_lets_through(self):
        self.assertEqual(self.run_hook(ORDER_2335, target=self.lane(IDLE_STATE, status="idle")), (0, None))
        self.assertEqual(self.run_hook(ORDER_2335, role="lane", target=self.lane(BUSY_STATE)), (0, None))
        self.assertEqual(self.run_hook(ORDER_2335, target=self.lane(BUSY_STATE), cfg={}), (0, None))

    def test_other_tools_ignored(self):
        self.assertEqual(qg.hook_main(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})), (0, None))

    def test_main_never_breaks_a_send(self):
        with mock.patch.object(qg, "hook_main", side_effect=RuntimeError("boom")), \
                mock.patch("sys.stdin") as stdin:
            stdin.read.return_value = "{}"
            self.assertEqual(qg.main([]), 0)


class FindTarget(unittest.TestCase):
    def test_by_socket_and_by_name(self):
        live = [{"sessionId": "a", "pid": 1, "name": "Lane 33 #3 · ticket replies", "status": "busy",
                 "messagingSocketPath": "/tmp/cc-socks/1.sock"},
                {"sessionId": "b", "pid": 2, "name": "Lane 35 · stage audit", "status": "idle",
                 "messagingSocketPath": "/tmp/cc-socks/2.sock"}]
        import fleets
        import session_record as sr
        with mock.patch.object(fleets, "live_sessions", return_value=live), \
                mock.patch.object(sr, "load", return_value={"role": "lane"}):
            self.assertEqual(qg.find_target("uds:/tmp/cc-socks/1.sock")[:2], ("Lane 33 #3 · ticket replies", "busy"))
            self.assertEqual(qg.find_target("Lane 35 · stage audit")[:2], ("Lane 35 · stage audit", "idle"))
            self.assertIsNone(qg.find_target("a1b2c3d4e5"))
            self.assertIsNone(qg.find_target(""))


if __name__ == "__main__":
    unittest.main()
