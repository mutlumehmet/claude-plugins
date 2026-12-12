#!/usr/bin/env python3
"""Tests for alerts.py (the alert gate) and its OVERDUE line in rollup_check.py."""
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
import alerts  # noqa: E402
import rollup_check  # noqa: E402

CMD = "node tools/drift.mjs drift --alerts"
CHECK = {"name": "drift", "command": CMD, "owner": "orchestrator", "kind": "stage",
         "keptWords": ["revision", "stage back"], "overdueHours": 4}
# The six rows a drift check printed on the round that logged them as "expected, no stage corrections".
DRIFT = "\n".join([
    "drift: 6 open rows",
    "ACTION drift:T1:stage6-unserved-101 stage revision not recorded: T1 at stage 6 has unserved #101",
    "ACTION drift:T2:stage6-unserved-102 stage revision not recorded: T2 at stage 6 has unserved #102",
    "ACTION drift:T3:stage6-unserved-103 stage revision not recorded: T3 at stage 6 has unserved #103",
    "ACTION drift:T4:stage6-unserved-104 stage revision not recorded: T4 at stage 6 has unserved #104",
    "ACTION drift:T5:stage6-unserved-105 stage revision not recorded: T5 at stage 6 has unserved #105",
    "ACTION drift:T6:stage6-unserved-106 stage revision not recorded: T6 at stage 6 has unserved #106",
])
LOGGED_AS_EXPECTED = ("- 21:13 UTC issue loop: drift: new rows only merged-not-released round-2 PRs (T1 #101, "
                      "T2 #102, T3 #103, T4 #104) and T5/T6 round 1 served with round 2 open: expected, "
                      "no stage corrections. Nothing to tell the person.")
RULE = ["# Feedback rules", "", "## Revisions", "A merged fix that reopens a ticket records Round+1 and moves the",
        "stage back to the build stage.", "", "## Other", "Nothing about it here.", "", "", "", "", "end"]


def transcript(path, prompt, command, output, reply="Round done."):
    lines = [
        {"type": "user", "message": {"content": prompt}, "timestamp": "2026-12-11T21:10:00Z"},
        {"type": "assistant", "timestamp": "2026-12-11T21:11:00Z",
         "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": command}}]}},
        {"type": "user", "timestamp": "2026-12-11T21:12:00Z",
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": output}]}},
        {"type": "assistant", "timestamp": "2026-12-11T21:13:00Z", "message": {"content": [{"type": "text", "text": reply}]}},
    ]
    Path(path).write_text("\n".join(json.dumps(x) for x in lines) + "\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".claude").mkdir()
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps({"alertChecks": [CHECK]}))
        (self.root / "rules.md").write_text("\n".join(RULE) + "\n")
        self.state = self.root / "state.md"
        self.tx = self.root / "t.jsonl"
        self.store = mock.patch.object(alerts, "STORE_DIR", self.root / "store")
        self.store.start()

    def tearDown(self):
        self.store.stop()
        self.tmp.cleanup()

    def stop(self, state_text, prompt="<command-name>/loop</command-name> issue loop", command=CMD, output=DRIFT,
             name="Orchestrator fleet #3"):
        self.state.write_text(state_text)
        transcript(self.tx, prompt, command, output)
        rec = {"name": name, "role": "orchestrator" if "Orchestrator" in name else "lane",
               "stateFile": str(self.state)}
        return alerts.check_reply({"cwd": str(self.root), "transcript_path": str(self.tx)}, {"record": rec})


class Parse(unittest.TestCase):
    def test_rows_and_seat_lines(self):
        rows = alerts.parse(DRIFT + "\nACTION MOVE work: 7d 93%\nACTION STALE: x\nACTION none\n")
        self.assertEqual([r["id"] for r in rows][:2], ["drift:T1:stage6-unserved-101", "drift:T2:stage6-unserved-102"])
        self.assertEqual(len(rows), 6)  # successor.py's upper-case seat lines are not alert rows
        self.assertEqual(rows[0]["kind"], "stage")


class Gate(Base):
    def test_replay_round_logged_as_expected_is_blocked(self):
        reason = self.stop(LOGGED_AS_EXPECTED + "\n")
        self.assertIsNotNone(reason)
        self.assertIn("drift:T4:stage6-unserved-104", reason)
        self.assertIn("'Expected' is not a reason", reason)

    def test_real_kept_lines_pass(self):
        kept = "\n".join(f"- Kept: {r['id']} because rules.md:4" for r in alerts.parse(DRIFT))
        self.assertIsNone(self.stop("## Kept alert rows\n" + kept + "\n"))

    def test_receipts_pass(self):
        rows = "\n".join(f"- {r['id']}: Round+1 recorded, stage back | to: Lane 7" for r in alerts.parse(DRIFT))
        self.assertIsNone(self.stop(rows + "\n"))

    def test_fake_file_line_is_blocked(self):
        kept = "\n".join(f"- Kept: {r['id']} because rules/made-up.md:12" for r in alerts.parse(DRIFT))
        reason = self.stop(kept + "\n")
        self.assertIsNotNone(reason)
        self.assertIn("does not exist", reason)

    def test_line_past_end_and_wrong_line_are_blocked(self):
        ids = [r["id"] for r in alerts.parse(DRIFT)]
        past = "\n".join(f"- Kept: {i} because rules.md:400" for i in ids)
        self.assertIn("past the end", self.stop(past + "\n"))
        wrong = "\n".join(f"- Kept: {i} because rules.md:12" for i in ids)  # far from the Revisions lines
        self.assertIn("does not name", self.stop(wrong + "\n"))

    def test_citing_the_state_file_is_blocked(self):
        ids = [r["id"] for r in alerts.parse(DRIFT)]
        text = "stage revision note\n" + "\n".join(f"- Kept: {i} because state.md:1" for i in ids)
        self.assertIn("state file itself", self.stop(text + "\n"))

    def test_not_a_round_or_not_the_owner_passes(self):
        self.assertIsNone(self.stop("", prompt="what is the state of item 9?", command="git status", output="clean"))
        self.assertIsNone(self.stop("", name="Lane fleet 4 #2 · build"))

    def test_rows_from_an_earlier_run_still_count_in_a_status_round(self):
        self.stop("- Kept: none\n")  # the loop's own run stores the six rows
        reason = self.stop("", prompt="conduct status", command="git status", output="clean")
        self.assertIsNotNone(reason)

    def test_only_a_real_run_drops_rows(self):
        self.stop("")
        self.assertIsNotNone(self.stop("", output="drift: 0 open rows"))  # turn output only adds
        self.assertIsNotNone(self.stop("", command=CMD + " | head -0", output=""))
        cfg = json.loads((self.root / ".claude" / "orca-strator.json").read_text())
        alerts.refresh(self.root, cfg, force=True, runner=lambda c, r: ([], False))
        self.assertIsNone(self.stop("", command="git status", output="clean", prompt="conduct status"))

    def test_excuse_or_bare_mention_is_not_a_receipt(self):
        ids = " ".join(r["id"] for r in alerts.parse(DRIFT))
        self.assertIsNotNone(self.stop(f"- {ids} expected, no corrections\n"))
        self.assertIsNotNone(self.stop(f"- {ids}\n"))
        kept = "\n".join(f"- Kept: {r['id']} because expected" for r in alerts.parse(DRIFT))
        self.assertIsNotNone(self.stop(kept + "\n"))

    def test_casual_loop_word_is_not_a_round(self):
        self.assertIsNone(self.stop("", prompt="keep me in the loop on the release", command="git status",
                                    output="clean"))


class Refusals(Base):
    def test_nonzero_exit_without_rows_is_a_row(self):
        check = dict(CHECK, command="echo 'blocked: see notes (fix X first)'; exit 2")
        rows, keep = alerts.run_check(check, self.root)
        self.assertTrue(keep)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "drift:check:exit2")
        self.assertEqual(rows[0]["kind"], "read")
        self.assertIn("blocked", rows[0]["text"])

    def test_rows_and_clean_exit_pass_through(self):
        self.assertEqual(alerts.run_check(dict(CHECK, command="exit 0"), self.root), ([], False))
        rows, keep = alerts.run_check(dict(CHECK, command="printf '%s\\n' 'ACTION drift:X1:s2 stage x'; exit 3"),
                                      self.root)
        self.assertEqual(([r["id"] for r in rows], keep), (["drift:X1:s2"], False))

    def test_failed_run_keeps_rows_and_their_clock(self):
        cfg = json.loads((self.root / ".claude" / "orca-strator.json").read_text())
        rows = alerts.parse(DRIFT)
        alerts.refresh(self.root, cfg, now=1000, force=True, runner=lambda c, r: (rows, False))
        alerts.refresh(self.root, cfg, now=2000, force=True,
                       runner=lambda c, r: (alerts._failed(c, "exit2", "could not check"), True))
        store = alerts.load_store(self.root)["drift"]["rows"]
        self.assertEqual(store[rows[0]["id"]]["firstSeen"], 1000)
        self.assertIn("drift:check:exit2", store)

    def test_output_thrown_away_is_not_run(self):
        reason = self.stop("", command=CMD + " >/dev/null 2>&1; echo $?", output="3")
        self.assertIn("thrown away", reason)
        self.assertIn("thrown away", self.stop("", command="exec >/dev/null; " + CMD, output=""))
        acked = "\n".join(f"- {r['id']} sent | to: Lane 7" for r in alerts.parse(DRIFT)) + "\n"
        self.assertIsNone(self.stop(acked, command=CMD + " 2>/dev/null"))  # stderr only
        self.assertIsNone(self.stop(acked, command=CMD + "\necho hi >/dev/null"))  # a later line
        self.assertIsNone(self.stop("\n".join(f"- {r['id']} sent | to: Lane 7" for r in alerts.parse(DRIFT)) + "\n",
                                    command=CMD + " | tee /tmp/x"))


class Discard(unittest.TestCase):
    def test_rerun_after_discard_clears(self):
        self.assertEqual(alerts.discarded([(CMD + " >/dev/null", ""), (CMD, DRIFT)], [CHECK]), [])
        self.assertEqual(alerts.discarded([(CMD, DRIFT), (CMD + " &>/dev/null", "")], [CHECK]), ["drift"])


class Fleets(Base):
    def setUp(self):
        super().setUp()
        cfg = {"alertChecks": [CHECK], "fleets": {
            "ops": {"alertChecks": [dict(CHECK, owner="orchestrator", keptWords=["ops rule"])]},
            "web": {"alertChecks": [dict(CHECK, name="links", command="node tools/links.mjs")]}}}
        self.cfg = cfg
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(cfg))

    def test_fleet_checks_are_merged_and_override_by_name(self):
        every = alerts.checks(self.cfg)
        self.assertEqual(sorted(alerts.key(c) for c in every), ["drift", "ops/drift", "web/links"])
        ops = alerts.checks(self.cfg, fleet="ops")
        self.assertEqual([alerts.key(c) for c in ops], ["ops/drift"])  # replaces the top-level drift
        web = alerts.checks(self.cfg, fleet="web")
        self.assertEqual(sorted(alerts.key(c) for c in web), ["drift", "web/links"])
        self.assertEqual([alerts.key(c) for c in alerts.checks(self.cfg, fleet=None)], ["drift"])

    def test_owner_must_be_in_the_checks_fleet(self):
        ops_check = alerts.checks(self.cfg, fleet="ops")[0]
        self.assertTrue(alerts.owns(ops_check, {"name": "Orchestrator ops #2", "role": "orchestrator", "fleet": "ops"}))
        self.assertFalse(alerts.owns(ops_check, {"name": "Orchestrator web #4", "role": "orchestrator", "fleet": "web"}))

    def test_fleet_rows_gate_only_that_fleet(self):
        reason = self.stop("", name="Orchestrator ops #2")
        self.assertIsNotNone(reason)
        cfg = self.cfg
        rows = alerts.overdue(self.root, cfg, now=time.time() + 5 * 3600)
        self.assertEqual({r[1] for r in rows}, {"orchestrator@ops"})
        self.assertIn("ops/drift", alerts.load_store(self.root))

    def test_other_fleet_and_no_fleet_sessions_are_not_held_by_fleet_rows(self):
        self.stop("", name="Orchestrator ops #2")  # stores ops/drift rows
        cfg = json.loads((self.root / ".claude" / "orca-strator.json").read_text())
        cfg["alertChecks"] = []  # only the fleets' own checks remain
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(cfg))
        self.assertIsNone(self.stop("", name="Orchestrator web #4", command="git status", output="clean",
                                    prompt="conduct status"))
        self.assertIsNone(self.stop("", name="Solo helper", command="git status", output="clean",
                                    prompt="conduct status"))

    def test_copies_never_share_acks(self):
        rows = alerts.parse(DRIFT)
        alerts.refresh(self.root, self.cfg, now=1000, force=True,
                       runner=lambda c, r: (rows if c["name"] == "drift" else [], False))
        acked = "\n".join(f"- {r['id']} fixed, stage moved | to: Lane 2" for r in rows) + "\n"
        self.assertIsNone(self.stop(acked, name="Orchestrator web #4"))  # web acks the top-level copy
        late = alerts.overdue(self.root, self.cfg, now=time.time() + 9 * 3600)
        self.assertEqual({r[1] for r in late}, {"orchestrator@ops"})  # ops's own copy stays overdue

    def test_top_level_copy_stays_for_no_fleet_owners_when_every_fleet_replaces_it(self):
        cfg = {"alertChecks": [dict(CHECK, owner="admiral")],
               "fleets": {"ops": {"alertChecks": [CHECK]}, "web": {"alertChecks": [CHECK]}}}
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(cfg))
        self.assertEqual(sorted(alerts.key(c) for c in alerts.checks(cfg)), ["drift", "ops/drift", "web/drift"])
        self.state.write_text("")
        transcript(self.tx, "conduct status", CMD, DRIFT)
        rec = {"name": "Admiral #3", "role": "admiral", "stateFile": str(self.state)}
        self.assertIsNotNone(alerts.check_reply({"cwd": str(self.root), "transcript_path": str(self.tx)},
                                                {"record": rec}))
        alerts.refresh(self.root, cfg, force=True, runner=lambda c, r: ([], False))  # resolved: run clears it
        transcript(self.tx, "conduct status", "git status", "clean")
        self.assertIsNone(alerts.check_reply({"cwd": str(self.root), "transcript_path": str(self.tx)},
                                             {"record": rec}))

    def test_two_fleets_own_checks_never_share_acks(self):
        cfg = {"fleets": {"ops": {"alertChecks": [dict(CHECK, command="node a.mjs")]},
                          "web": {"alertChecks": [dict(CHECK, command="node b.mjs")]}}}
        (self.root / ".claude" / "orca-strator.json").write_text(json.dumps(cfg))
        rows = [{"id": "drift:T1:x", "kind": "stage", "text": "board"}]
        alerts.refresh(self.root, cfg, now=1000, force=True, runner=lambda c, r: (rows, False))
        self.assertIsNone(self.stop("- drift:T1:x fixed | to: Lane 2\n", name="Orchestrator ops #2",
                                    command="node a.mjs", output="ACTION drift:T1:x stage board"))
        late = alerts.overdue(self.root, cfg, now=time.time() + 9 * 3600)
        self.assertEqual([(r[0], r[1]) for r in late], [("drift:T1:x", "orchestrator@web")])

    def test_kept_words_come_from_the_fleet_entry(self):
        (self.root / "ops.md").write_text("# ops\n\nThe ops rule lets these wait.\n")
        kept = "\n".join(f"- Kept: {r['id']} because ops.md:3" for r in alerts.parse(DRIFT))
        self.assertIsNone(self.stop(kept + "\n", name="Orchestrator ops #2"))


class Overdue(Base):
    def test_overdue_after_hours_and_named_in_rollup(self):
        self.stop("")  # stores the rows, none acked
        root = self.root
        cfg = json.loads((root / ".claude" / "orca-strator.json").read_text())
        self.assertEqual(alerts.overdue(root, cfg), [])
        later = time.time() + 5 * 3600
        rows = alerts.overdue(root, cfg, now=later)
        self.assertEqual(len(rows), 6)
        with mock.patch.object(alerts, "overdue", lambda r, c, now=None: rows):
            reason = rollup_check.overdue_reason("Roll-up: all fleets healthy.", {"cwd": str(root)})
            self.assertIn("OVERDUE", reason)
            named = " ".join(r[0] for r in rows)
            self.assertIsNone(rollup_check.overdue_reason("Overdue: " + named, {"cwd": str(root)}))

    def test_acked_rows_are_not_overdue(self):
        kept = "\n".join(f"- Kept: {r['id']} because rules.md:4" for r in alerts.parse(DRIFT))
        self.stop(kept + "\n")
        cfg = json.loads((self.root / ".claude" / "orca-strator.json").read_text())
        self.assertEqual(alerts.overdue(self.root, cfg, now=time.time() + 9 * 3600), [])


if __name__ == "__main__":
    unittest.main()
