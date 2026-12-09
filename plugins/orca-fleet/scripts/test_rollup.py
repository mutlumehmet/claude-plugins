#!/usr/bin/env python3
"""Tests for successor.py --seats --rollup and rollup_check.py (the seats Stop check)."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rollup_check as rc  # noqa: E402
import successor  # noqa: E402


def row(acct, five, seven, placeable, move=False, label=None, note=""):
    return {"account": acct, "label": label, "five": five, "seven": seven, "placeable": placeable,
            "move": move, "note": note, "age": 60}


LIVE = {
    "a": [{"name": "Orchestrator x #1", "role": "orchestrator", "fleet": "x", "version": "0.5.74"},
          {"name": "Lane x 1 · build", "role": "lane", "fleet": "x", "version": "0.5.46"}],
    "b": [{"name": f"Orchestrator f{i} #1", "role": "orchestrator", "fleet": f"f{i}", "version": None} for i in range(4)],
    "c": [],
}
ROWS = [row("a", 10, 93, False, move=True, label="alex", note="7d at 93%"),
        row("b", 70, 75, False, note="7d at 75%"), row("c", 5, 5, True)]


class Block(unittest.TestCase):
    def block(self, **kw):
        args = dict(rows=ROWS, notes={"b": "FILLING: 5h 70%, +20/h. Move its busy sessions now to c"}, live=LIVE,
                    weekly_stop=70, move_at=92, max_orch=3, stale=None, installed="0.5.74")
        args.update(kw)
        return successor.rollup_block(**args)

    def test_shape_and_order(self):
        b = self.block()
        self.assertRegex(b[0], r"^SEATS 3 [0-9a-f]{8}$")
        self.assertEqual(b[-1], "END SEATS " + b[0].split()[2])
        kinds = [l.split()[0] for l in b[1:-1]]
        self.assertEqual(kinds, sorted(kinds))  # every ACTION before every SEAT
        self.assertEqual([l for l in b if l.startswith("SEAT ")][0],
                         "SEAT alex (a): 7d 93%, 5h 10%, NOT placeable (7d at 93%), 2 live (1 orchestrator)")

    def test_actions(self):
        text = "\n".join(self.block())
        self.assertIn("ACTION MOVE alex (a): 7d 93% at or over 92%", text)
        self.assertIn("Orchestrator x #1, Lane x 1 · build", text)
        self.assertIn("ACTION PAST WEEKLY STOP b: 7d 75% at or over 70%", text)
        self.assertIn("ACTION FILLING b: 5h 70%", text)
        self.assertIn("ACTION ORCHESTRATORS b: 4 over the limit of 3: move 1", text)
        self.assertIn("ACTION STALE PLUGIN Lane x 1 · build: orca-fleet 0.5.46 < 0.5.74", text)
        self.assertIn("ACTION STALE PLUGIN unknown for 4 fleet session(s)", text)
        self.assertNotIn("SEAT c", [l[:6] for l in self.block() if l.startswith("ACTION")])

    def test_none_and_fleet_filter(self):
        b = self.block(rows=[ROWS[2]], notes={}, live={"c": []})
        self.assertIn("ACTION none", b)
        text = "\n".join(self.block(fleet="x"))
        self.assertIn("fleet x", self.block(fleet="x")[0])
        self.assertNotIn("unknown for", text)  # the unknown sessions are all other fleets'

    def test_stale_skill_first(self):
        b = self.block(stale="STALE SKILL: this session loaded orca-fleet 0.5.30, installed is 0.5.74.")
        self.assertTrue(b[1].startswith("ACTION STALE: STALE SKILL"))

    def test_live_by_account(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / "cfg"
            (cfg / "sessions").mkdir(parents=True)
            (cfg / "sessions" / "1.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": "s-live",
                                                                 "name": "Orchestrator x #2"}))
            (cfg / "sessions" / "2.json").write_text(json.dumps({"pid": 999999, "sessionId": "s-dead"}))
            fr = Path(t) / "fr"
            fr.mkdir()
            (fr / "s-live.json").write_text(json.dumps({"root": "/c/orca-fleet/0.5.74"}))
            live = successor.live_by_account({"a": str(cfg)}, records_dir=t, freshness_dir=fr)
            self.assertEqual(live, {"a": [{"name": "Orchestrator x #2", "sessionId": "s-live", "fleet": "x",
                                           "role": "orchestrator", "version": "0.5.74"}]})


class Check(unittest.TestCase):
    def setUp(self):
        self.block = successor.rollup_block(ROWS, {}, LIVE, 70, 92, 3, None, "0.5.74")
        self.output = "\n".join(self.block) + "\n"
        self.orders = ("Order alex: moved Orchestrator x #1 and Lane x 1 to c.\n"
                       "Reason b: past the weekly stop, sessions idle, move at handover.\n"
                       "Order b: Orchestrator f3 #1 moves to c.\n"
                       "Reason Lane x 1 · build: reload asked.\n"
                       "Order stale: reload asked of every session.\n")

    def reply(self, block=None, orders=None):
        return "Roll-up 11:28\n\n" + "\n".join(block or self.block) + "\n\n" + (self.orders if orders is None else orders)

    def run_(self, cmd="python3 -I successor.py --seats --rollup"):
        return (cmd, self.output, time.time())

    def test_pass(self):
        self.assertIsNone(rc.check(self.reply(), self.run_()))

    def test_no_run(self):
        self.assertIn("without a fresh seat block", rc.check(self.reply(), None))

    def test_piped(self):
        for cmd in ("python3 successor.py --seats --rollup | grep MOVE",
                    "python3 successor.py --seats --rollup 2>&1 | head -20"):
            self.assertIn("filtered", rc.check(self.reply(), self.run_(cmd)), cmd)
        self.assertIsNone(rc.check(self.reply(), self.run_("cd /p && python3 successor.py --seats --rollup || true")))

    def test_line_missing(self):
        cut = [l for l in self.block if not l.startswith("ACTION MOVE")]
        self.assertIn("not whole", rc.check(self.reply(block=cut), self.run_()))

    def test_bullets_allowed(self):
        bulleted = ["- " + l for l in self.block]
        self.assertIsNone(rc.check(self.reply(block=bulleted), self.run_()))

    def test_action_without_order(self):
        r = rc.check(self.reply(orders="Order alex: moved.\n"), self.run_())
        self.assertIn("no order or reason", r)

    def test_last_run_from_transcript(self):
        with tempfile.TemporaryDirectory() as t:
            tr = Path(t) / "t.jsonl"
            now = time.time()
            at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now - 60))
            old = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now - 3600))
            lines = [
                {"type": "assistant", "timestamp": old, "message": {"content": [
                    {"type": "tool_use", "id": "t0", "name": "Bash", "input": {"command": "successor.py --seats --rollup"}}]}},
                {"type": "assistant", "timestamp": at, "message": {"content": [
                    {"type": "tool_use", "id": "t1", "name": "Bash",
                     "input": {"command": "python3 -I x/successor.py --seats --rollup --skill-version 0.5.74"}}]}},
                {"type": "user", "timestamp": at, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": self.output}]}}]
            tr.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
            got = rc.last_run(str(tr), now)
            self.assertIn("--skill-version", got[0])
            self.assertEqual(rc.block_of(got[1]), self.block)
            self.assertIsNone(rc.last_run(str(tr), now + 3600))

    def test_is_rollup(self):
        self.assertTrue(rc.is_rollup("Roll-up 10:28: three fleets"))
        self.assertTrue(rc.is_rollup("x\n" * 200 + "SEATS 3 abcd1234"))
        self.assertFalse(rc.is_rollup("Merged #12." + " " * 400 + "I will check it in the next roll-up."))

    def test_only_admiral(self):
        ctx = {"record": {"role": "orchestrator"}, "reply": lambda: "Roll-up now"}
        self.assertIsNone(rc.check_reply({}, ctx))
        ctx = {"record": {"role": "admiral"}, "reply": lambda: "Roll-up now"}
        self.assertIn("without a fresh seat block", rc.check_reply({"transcript_path": "/nonexistent"}, ctx))


if __name__ == "__main__":
    unittest.main()
