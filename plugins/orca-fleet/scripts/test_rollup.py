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
    "d": [{"name": f"Orchestrator g{i} #1", "role": "orchestrator", "fleet": f"g{i}", "version": "0.5.75"} for i in range(4)],
}
ROWS = [row("a", 10, 93, False, move=True, label="alex", note="7d at 93%"),
        row("b", 70, 60, False, note="5h at 70%"), row("c", 5, 5, True),
        row("d", 5, 75, False, note="7d at 75%"), row("e", 0, 95, False, move=True)]


class Block(unittest.TestCase):
    def block(self, **kw):
        args = dict(rows=ROWS, notes={"b": "FILLING: 5h 70%, +20/h. Move its busy sessions now to c"}, live=LIVE,
                    weekly_stop=70, move_at=92, max_orch=3, stale=None, installed="0.5.74")
        args.update(kw)
        return successor.rollup_block(**args)

    def test_shape_and_order(self):
        b = self.block()
        self.assertRegex(b[0], r"^SEATS 5 [0-9a-f]{8}$")
        self.assertEqual(b[-1], "END SEATS " + b[0].split()[2])
        kinds = [l.split()[0] for l in b[1:-1]]
        self.assertEqual(kinds, sorted(kinds))  # every ACTION before every SEAT
        self.assertEqual([l for l in b if l.startswith("SEAT ")][0],
                         "SEAT alex (a): 7d 93%, 5h 10%, NOT placeable (7d at 93%), 2 live (1 orchestrator)")

    def test_actions(self):
        text = "\n".join(self.block())
        self.assertIn("ACTION MOVE alex (a): 7d 93% at or over 92%", text)
        self.assertIn("Orchestrator x #1, Lane x 1 · build", text)
        self.assertIn("ACTION PAST WEEKLY STOP d: 7d 75% at or over 70%", text)
        self.assertNotIn("ACTION ORCHESTRATORS d", text)  # past the stop every session moves: no "stay" list
        self.assertNotIn("ACTION MOVE e", text)  # nobody on it to move
        self.assertIn("ACTION FILLING b: 5h 70%", text)
        self.assertIn("ACTION ORCHESTRATORS b: 4 live, limit 3: move these 1: Orchestrator f3 #1; stay: Orchestrator f0 #1", text)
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
        self.rows = ROWS + [row("work", 5, 74, False, note="7d at 74%")]
        self.live = dict(LIVE, work=[{"name": "Lane w 3", "role": "lane", "fleet": "w", "version": "0.5.75"}])
        self.block = successor.rollup_block(self.rows, {}, self.live, 70, 92, 3, None, "0.5.74")
        self.output = "\n".join(self.block) + "\n"
        self.orders = ("Order alex: moved Orchestrator x #1 and Lane x 1 to c.\n"
                       "Reason d: past the weekly stop, sessions idle, move at handover.\n"
                       "Order b: Orchestrator f3 #1 moves to c.\n"
                       "Order work: Lane w 3 moves to c at its next quiet point.\n"
                       "Reason Lane x 1 · build: reload asked.\n"
                       "Order stale: reload asked of every session.\n")

    AT = "2026-12-10T11:28:00Z"
    QUIET = "Roll-up 11:28\n\nalex is past the move line, its sessions are moving to c.\nfull seat check: log"

    def log(self, block=None, orders=None, at=AT):
        """Write the log file with one entry; its folder goes at the end of the test."""
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name) / "2026-12-10.md"
        self.path.write_text(f"\n## Roll-up {at}\n\n" + "\n".join(block or self.block) + "\n\n"
                             + (self.orders if orders is None else orders))
        return self.path

    def run_(self, cmd='python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/successor.py" --seats --rollup --log --skill-version 0.5.75',
             output=None):
        out = self.output if output is None else output
        return (cmd, out + f"LOGGED {self.AT} {self.path}\n", time.time())

    def verdict(self, reply=None, block=None, orders=None, cmd=None, output=None):
        self.log(block, orders)
        return rc.check(self.QUIET if reply is None else reply, self.run_(*([cmd] if cmd else []), output=output))

    def test_pass(self):
        self.assertIsNone(self.verdict())
        self.assertIsNone(self.verdict(cmd="cd /p && python3 successor.py --seats --rollup --log"))
        self.assertIsNone(self.verdict(block=["- " + l for l in self.block]))  # list marks in the log

    def test_no_run(self):
        self.assertIn("without a fresh seat block", rc.check(self.QUIET, None))

    def test_filtered_any_route(self):
        for cmd in ("python3 successor.py --seats --rollup --log | grep MOVE",
                    "python3 successor.py --seats --rollup --log 2>&1 | head -20",
                    "python3 successor.py --seats --rollup --log > /tmp/s; grep -v 'ACTION MOVE' /tmp/s",
                    "grep -v 'ACTION MOVE' <(python3 successor.py --seats --rollup --log)",
                    "python3 successor.py --seats --rollup --log && cut -c1-80 /tmp/s",
                    "echo successor.py --seats --rollup --log",
                    "python3 successor.py --seats --log"):
            self.assertIsNotNone(self.verdict(cmd=cmd), cmd)

    def test_cut_output_fails_hash(self):
        cut = "\n".join(l for l in self.block if not l.startswith("ACTION MOVE"))
        self.assertIn("no complete block", self.verdict(output=cut + "\n"))

    def test_no_log(self):
        run = ("python3 successor.py --seats --rollup", self.output, time.time())
        self.assertIn("the run had no --log", rc.check(self.QUIET, run))
        run = ("python3 successor.py --seats --rollup --log", self.output + "LOG FAILED: disk full\n", time.time())
        self.assertIn("disk full", rc.check(self.QUIET, run))
        # pasting the block in the chat no longer stands in for the log
        run = ("python3 successor.py --seats --rollup", self.output, time.time())
        self.assertIn("not in the roll-up log", rc.check(self.output + self.orders, run))

    def test_log_entry_gone(self):
        self.log(at="2026-12-10T09:28:00Z")  # an older roll-up's entry, same seats, does not count
        self.assertIn("no entry for this run", rc.check(self.QUIET, self.run_()))
        self.path.unlink()
        self.assertIn("no entry for this run", rc.check(self.QUIET, self.run_()))

    def test_orders_of_another_entry_do_not_count(self):
        self.log(orders="")
        with open(self.path, "a") as f:
            f.write("\n## Roll-up 2026-12-10T11:40:00Z\n\n" + self.output + "\n" + self.orders)
        self.assertIn("no order or reason", rc.check(self.QUIET, self.run_()))

    def test_line_missing(self):
        cut = [l for l in self.block if not l.startswith("ACTION MOVE")]
        self.assertIn("not whole", self.verdict(block=cut))

    def test_action_without_order(self):
        self.assertIn("no order or reason", self.verdict(orders="Order alex: moved.\n"))
        # an order in the chat does not answer an ACTION line: it goes in the log
        self.assertIn("no order or reason", self.verdict(reply=self.orders, orders=""))

    def test_whole_words_and_one_line_each(self):
        orders = self.orders.replace("Order work: Lane w 3 moves to c at its next quiet point.\n",
                                     "Order workb: nothing on it.\n")
        self.assertIn("ACTION PAST WEEKLY STOP work", self.verdict(orders=orders))
        orders = self.orders.replace("Order b: Orchestrator f3 #1 moves to c.\n", "")
        self.assertIn("no order or reason", self.verdict(orders=orders))

    def test_block_or_orders_in_the_chat(self):
        self.assertIn("in the chat", self.verdict(reply=self.QUIET + "\n" + self.output))
        self.assertIn("in the chat", self.verdict(reply=self.QUIET + "\n- " + self.block[-2]))
        self.assertIn("in the chat", self.verdict(reply=self.QUIET + "\n" + self.orders.splitlines()[0]))

    def test_an_asks_reason_line_may_be_in_both(self):
        ask = "Goal: staff see the new screen.\nReason: nobody can open it until it ships.\nAction: merge #1?\n"
        self.assertIsNone(self.verdict(reply=self.QUIET + "\n" + ask, orders=self.orders + ask))

    def test_log_rollup_writes_what_the_check_reads(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / ".claude" / "orca-strator.json"
            cfg.parent.mkdir()
            cfg.write_text(json.dumps({"files": {"handoffDir": "notes"}}))
            line = successor.log_rollup(self.block, cwd=t, now=0)
            path = Path(t).resolve() / "notes" / "state" / "rollup-log" / "1970-01-01.md"
            self.assertEqual(line, f"LOGGED 1970-01-01T00:00:00Z {path}")
            run = ("python3 successor.py --seats --rollup --log", self.output + line + "\n", time.time())
            self.assertIn("no order or reason", rc.check(self.QUIET, run))
            with open(path, "a") as f:
                f.write(self.orders)
            self.assertIsNone(rc.check(self.QUIET, run))
            successor.log_rollup(self.block, cwd=t, now=60)  # appended, the first entry stays
            self.assertIsNone(rc.check(self.QUIET, run))
            cfg.write_text(json.dumps({"admiral": {"files": {"rollupLog": "logs/seats"}}}))
            self.assertIn("/logs/seats/1970-01-01.md", successor.log_rollup(self.block, cwd=t, now=0))
            (Path(t) / "file").write_text("")
            cfg.write_text(json.dumps({"admiral": {"files": {"rollupLog": "file"}}}))
            self.assertIn("LOG FAILED", successor.log_rollup(self.block, cwd=t))
        with tempfile.TemporaryDirectory() as t:
            self.assertIn("LOG FAILED", successor.log_rollup(self.block, cwd=t))

    def test_read_turn_from_transcript(self):
        with tempfile.TemporaryDirectory() as t:
            tr = Path(t) / "t.jsonl"
            log = self.log(orders="")
            now = time.time()
            at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now - 60))
            old = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now - 3600))
            lines = [
                {"type": "user", "timestamp": at, "message": {"content": "/orca-fleet:admiral rollup"}},
                {"type": "assistant", "timestamp": old, "message": {"content": [
                    {"type": "tool_use", "id": "t0", "name": "Bash", "input": {"command": "successor.py --seats --rollup"}}]}},
                {"type": "assistant", "timestamp": at, "message": {"content": [
                    {"type": "tool_use", "id": "t1", "name": "Bash",
                     "input": {"command": "python3 -I x/successor.py --seats --rollup --log --skill-version 0.5.74"}}]}},
                {"type": "user", "timestamp": at, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": self.run_()[1]}]}},
                # a later placement read in the same turn is not the roll-up's run
                {"type": "assistant", "timestamp": at, "message": {"content": [
                    {"type": "tool_use", "id": "t2", "name": "Bash",
                     "input": {"command": "python3 -I x/successor.py --seats --rollup"}}]}},
                {"type": "user", "timestamp": at, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "t2", "content": self.output}]}}]
            tr.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
            runs, prompt = rc.read_turn(str(tr), now)
            self.assertEqual(len(runs), 2)  # the hour-old one is out
            self.assertIn("--skill-version", runs[0][0])
            self.assertEqual(rc.block_of(runs[0][1]), self.block)
            self.assertTrue(rc.is_rollup("", prompt))
            self.assertEqual(rc.read_turn(str(tr), now + 3600)[0], [])
            ctx = {"record": {"role": "admiral"}, "reply": lambda: "Fleets: all quiet."}
            self.assertIn("no order or reason", rc.check_reply({"transcript_path": str(tr)}, ctx))
            with open(log, "a") as f:
                f.write(self.orders)
            self.assertIsNone(rc.check_reply({"transcript_path": str(tr)}, ctx))

    def test_real_cron_shape_and_peer_message(self):
        with tempfile.TemporaryDirectory() as t:
            tr = Path(t) / "t.jsonl"
            at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
            lines = [
                {"type": "user", "timestamp": at, "message": {"content":
                    "<command-message>orca-fleet:admiral</command-message>\n<command-name>/orca-fleet:admiral"
                    "</command-name>\n<command-args>rollup (also compare the runbook)</command-args>"}},
                {"type": "user", "isMeta": True, "timestamp": at, "message": {"content": [
                    {"type": "text", "text": "Base directory for this skill: x\n# Admiral\n...\nARGUMENTS: rollup (also)"}]}},
                {"type": "user", "timestamp": at, "message": {"content":
                    "<cross-session-message from=\"uds:x\">status</cross-session-message>"}},
                {"type": "user", "isCompactSummary": True, "timestamp": at, "message": {"content": "summary"}}]
            tr.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
            runs, prompt = rc.read_turn(str(tr))
            self.assertTrue(rc.is_rollup("Fleets quiet.", prompt))
            ctx = {"record": {"role": "admiral"}, "reply": lambda: "Fleets quiet. Seats fine."}
            self.assertIn("without a fresh seat block", rc.check_reply({"transcript_path": str(tr)}, ctx))
            with open(tr, "a") as f:
                f.write(json.dumps({"type": "user", "timestamp": at, "message": {"content": "what about P12?"}}) + "\n")
            self.assertIsNone(rc.check_reply({"transcript_path": str(tr)}, ctx))  # a new typed prompt ends it

    def test_fleet_flag_refused_for_admiral(self):
        self.assertIn("filtered", self.verdict(cmd="python3 successor.py --seats --rollup --log --fleet x"))

    def test_unread_block_is_a_block(self):
        import io
        import contextlib
        import unittest.mock as um
        out = io.StringIO()
        with um.patch.object(successor, "watch_script", return_value="/nonexistent/watch.py"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with tempfile.TemporaryDirectory() as t, um.patch.object(
                    successor.session_record, "rollup_log_dir", return_value=Path(t)):
                successor.seats_main(["--rollup", "--log"])
                logged = rc.log_entry(out.getvalue())[1]
        block = rc.block_of(out.getvalue())
        self.assertTrue(block and block[1].startswith("ACTION SEATS UNREAD"), out.getvalue())
        self.assertEqual([l for l in logged if l], block)
        self.assertIsNone(self.verdict(block=block, output="\n".join(block) + "\n",
                                       orders="Reason quota: orca-quota readings fixed next.\n"))

    def test_turn_ends_at_a_stop_that_went_through(self):
        with tempfile.TemporaryDirectory() as t:
            tr = Path(t) / "t.jsonl"
            at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
            cron = {"type": "user", "timestamp": at, "message": {"content":
                    "<command-name>/orca-fleet:admiral</command-name>\n<command-args>rollup</command-args>"}}
            blocked = {"type": "system", "subtype": "stop_hook_summary", "timestamp": at,
                       "hookErrors": ["[hook 4]: Roll-up without a fresh seat block (Stop check seats, block 1 of 2.)"]}
            passed = {"type": "system", "subtype": "stop_hook_summary", "timestamp": at, "hookErrors": []}
            peer = {"type": "user", "isMeta": True, "timestamp": at, "message": {"content": [
                {"type": "text", "text": "Another Claude session sent a message: do the admiral rollup check"}]}}
            ctx = {"record": {"role": "admiral"}, "reply": lambda: "Noted, PR #12 is merged."}

            def write(*lines):
                tr.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
            write(cron, blocked)
            self.assertIsNotNone(rc.check_reply({"transcript_path": str(tr)}, ctx))  # the retry is the same turn
            write(cron, passed, peer)
            self.assertIsNone(rc.check_reply({"transcript_path": str(tr)}, ctx))  # a later peer turn is not a roll-up

    def test_seat_summary_counts_as_rollup(self):
        self.assertTrue(rc.is_rollup("Seats: worke 17% 7d, workc 75% 5h 8%, work 91", "how are the fleets?"))
        self.assertTrue(rc.is_rollup("- **Seats:** work 91, workb 81, workd 90", "hi"))
        self.assertFalse(rc.is_rollup("CI at 40% done, 2 of 5 lanes", "status?"))
        self.assertFalse(rc.is_rollup("it squeezes 8 seats into one line: `it 5h 0% · week 0%`", "is it working?"))
        self.assertFalse(rc.is_rollup("Usage is now spread across the new seats: it at 1%, tech at 0%", "ok"))

    def test_is_rollup(self):
        self.assertTrue(rc.is_rollup("Fleets quiet.", "/orca-fleet:admiral rollup"))
        self.assertTrue(rc.is_rollup("x\n" * 200 + "SEATS 3 abcd1234", "hi"))
        self.assertFalse(rc.is_rollup("I will fold that into the next roll-up at 11:28.", "what about P12?"))
        self.assertTrue(rc.is_rollup("Fleets quiet.", "full roll-up please"))
        self.assertTrue(rc.is_rollup("Fleets quiet.", "admiral rollup"))
        self.assertFalse(rc.is_rollup("Here is what each job does.", "- Admiral (me): roll-up every 2 hours at :28."))
        self.assertFalse(rc.is_rollup("Done.", "5. Admiral roll-up: leave at every 2 hours. (YES"))
        self.assertFalse(rc.is_rollup("Done.", "on the jobs here what are your saving suggestions\nroll-up every 2h"))

    def test_only_admiral_and_fail_open(self):
        ctx = {"record": {"role": "orchestrator"}, "reply": lambda: "SEATS 3 abcd1234"}
        self.assertIsNone(rc.check_reply({}, ctx))
        ctx = {"record": {"role": "admiral"}, "reply": lambda: "SEATS 3 abcd1234"}
        self.assertIsNone(rc.check_reply({"transcript_path": "/nonexistent"}, ctx))


if __name__ == "__main__":
    unittest.main()
