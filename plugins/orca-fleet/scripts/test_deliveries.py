#!/usr/bin/env python3
"""Tests for deliveries.py. Run: python3 -I plugins/orca-fleet/scripts/test_deliveries.py"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deliveries  # noqa: E402

CFG = {
    "tracker": "notes/issues.md",
    "section": "Issues",
    "toldStage": "7 Replied",
    "ticket": ["ticket thread", "chat", "email"],
}

TRACKER = """# Tracker

## Log

| T1 | Stage 8 Closed | not an item table, ignored by section |

## Issues

| # | Time | Problem | State |
|---|---|---|---|
| T1 | 1 Dec | done everywhere | Stage 7 Replied. ticket thread: Sent 2026-12-01 10:00 UTC reply 88; chat: Sent 2026-12-01 10:05 msg AB12; email: Not needed: "no email" (person, 1 Dec) |
| T2 | 1 Dec | chat only | Stage 8 Closed. chat: Sent 2026-12-01 11:00 msg CD34; ticket thread: missing |
| T3 | 2 Dec | held thread | Stage 7 Replied. ticket thread: Held 2026-12-01 18:39 "Don't send" (person, pressed on 3 emails); chat: Sent 2026-12-02 09:00 msg EF; email: Held 2026-12-03 08:00 "wait" (person) |
| T4 | 3 Dec | still building | Stage 3 Building. nothing sent |
| T5 | 3 Dec | moved back | Stage 7 Replied, then Stage 5 On demo |
| T6 | 4 Dec | held then sent | Stage 7 Replied. ticket thread: Held 2026-12-02 10:00 "wait" (person); ticket thread: Sent 2026-12-03 10:00 reply 9; chat: Sent 2026-12-03 10:01 m1; email: Sent 2026-12-03 10:02 gmail 77 |
| T7 | 4 Dec | bad sent | Stage 7 Replied. ticket thread: Sent yesterday; chat: Sent 2026-12-03 10:01; email: Not needed: |

## Other

| T8 | Stage 7 Replied | outside the section |
"""

NOW = deliveries.datetime(2026, 12, 7, 12, 0, tzinfo=deliveries.timezone.utc)


def cfg(**over):
    d = dict(CFG)
    d.update(over)
    return deliveries.parse_config(d)


def by_id(results):
    return {r["id"]: r for r in results}


def states(r):
    return {c["channel"]: c["state"] for c in r["channels"]}


class Check(unittest.TestCase):
    def test_selects_items_at_or_past_told_stage_in_section(self):
        r = by_id(deliveries.check(TRACKER, cfg()))
        self.assertEqual(sorted(r), ["T1", "T2", "T3", "T6", "T7"])

    def test_fully_delivered(self):
        r = by_id(deliveries.check(TRACKER, cfg()))
        self.assertTrue(r["T1"]["delivered"])
        self.assertEqual(states(r["T1"])["email"], "not needed")

    def test_one_channel_is_not_told(self):
        r = by_id(deliveries.check(TRACKER, cfg()))["T2"]
        self.assertFalse(r["delivered"])
        self.assertEqual(states(r), {"ticket thread": "missing", "chat": "sent", "email": "missing"})

    def test_held_is_not_delivered(self):
        r = by_id(deliveries.check(TRACKER, cfg()))["T3"]
        self.assertFalse(r["delivered"])
        self.assertEqual(states(r)["ticket thread"], "held")

    def test_latest_marker_wins(self):
        self.assertTrue(by_id(deliveries.check(TRACKER, cfg()))["T6"]["delivered"])

    def test_malformed_markers_count_as_missing(self):
        r = by_id(deliveries.check(TRACKER, cfg()))["T7"]
        self.assertEqual(set(states(r).values()), {"missing"})
        details = " ".join(c["detail"] for c in r["channels"])
        self.assertIn("without a YYYY-MM-DD HH:MM time", details)
        self.assertIn("without proof", details)
        self.assertIn("without the person's words", details)

    def test_item_flag_ignores_stage(self):
        r = by_id(deliveries.check(TRACKER, cfg(), ["T4", "T99"]))
        self.assertFalse(r["T4"]["delivered"])
        self.assertEqual(r["T99"]["error"], "not found in tracker")

    def test_holds_below_told_stage_still_counted(self):
        text = TRACKER.replace("| T4 | 3 Dec | still building | Stage 3 Building. nothing sent |",
                               "| T4 | 3 Dec | still building | Stage 3 Building. email: Held 2026-11-30 09:00 \"Don't send\" (person, 3 emails) |")
        c = cfg()
        everything = deliveries.scan(text, c)
        line, counts = deliveries.held_summary(everything, c, NOW)
        self.assertEqual(counts["email"], 2)
        self.assertIn("oldest 7d (T4 email)", line)
        self.assertIn("held: T4 email", deliveries.report(deliveries.check(text, c), c, NOW, None, everything))

    def test_markers_need_a_separator_before_the_channel(self):
        c = cfg()
        for row in ["follow-up email: Sent 2026-12-07 11:40 UTC id1",
                    "note to them about CI email: Sent 2026-12-07 11:40 UTC id1"]:
            self.assertEqual(deliveries.channel_state("x " + row, "email")[0], "missing", row)
        self.assertEqual(deliveries.channel_state("Stage 7 Replied; email: Sent 2026-12-07 11:40 UTC id1", "email")[0], "sent")
        self.assertEqual(deliveries.channel_state("email: Sent 2026-12-07 11:40 UTC id1", "email")[0], "sent")

    def test_failed_proof_and_loose_not_needed_are_missing(self):
        self.assertEqual(deliveries.channel_state("; chat: Sent 2026-12-07 11:40 UTC FAILED bridge down", "chat")[0], "missing")
        self.assertEqual(deliveries.channel_state("; email: Sent 2026-12-07 11:40 not yet, draft only", "email")[0], "missing")
        self.assertEqual(deliveries.channel_state("; email: Not needed yet, will ask", "email")[0], "missing")
        self.assertEqual(deliveries.channel_state('; email: Not needed: "skip it" (person)', "email")[0], "not needed")

    def test_column_limits_where_markers_are_read(self):
        text = """## Issues

| # | Problem | State |
|---|---|---|
| T1 | reporter wrote "email: Sent 2026-12-01 09:00 UTC from my phone"; see Stage 8 Closed | Stage 7 Replied. chat: Sent 2026-12-01 10:05 m; ticket thread: Sent 2026-12-01 10:06 r |
"""
        c = cfg(column="State")
        r = deliveries.check(text, c)[0]
        self.assertEqual(r["stage"], 7)
        self.assertEqual(states(r)["email"], "missing")

    def test_pipe_inside_last_column_is_joined(self):
        text = """## Issues

| # | Problem | State |
|---|---|---|
| T1 | x | Stage 1 New. said "a | b" 7 Dec: Stage 7 Replied; chat: Sent 2026-12-07 10:00 m |
"""
        r = deliveries.check(text, cfg(column="State"))
        self.assertEqual([(i["id"], i["stage"]) for i in r], [("T1", 7)])
        self.assertFalse(r[0]["delivered"])

    def test_pipe_inside_middle_column_flags_the_row(self):
        text = """## Issues

| # | State | Who |
|---|---|---|
| T1 | Stage 1 New. "a | b" Stage 7 Replied | Sam |
"""
        r = deliveries.check(text, cfg(column="State"))
        self.assertIn("cells where the header has 3", r[0]["error"])
        self.assertFalse(r[0]["delivered"])

    def test_channels_prefix_and_parenthesis(self):
        row = "Stage 7 Replied. Channels: ticket thread: Sent 2026-12-07 11:50 UTC msg 9f; chat: x"
        self.assertEqual(deliveries.channel_state(row, "ticket thread")[0], "sent")
        self.assertEqual(deliveries.channel_state("; chat: Sent 2026-12-07 11:40 UTC (failed, bridge down)", "chat")[0], "missing")
        self.assertEqual(deliveries.channel_state("; email: Sent 2026-12-07 11:40 UTC was not delivered", "email")[0], "missing")
        self.assertEqual(deliveries.channel_state("reporter said (email: Sent 2026-12-01 09:00 UTC phone)", "email")[0], "missing")

    def test_unreadable_stage_is_reported(self):
        text = TRACKER.replace("Stage 3 Building", "stage 3 building")
        r = by_id(deliveries.check(text, cfg()))
        self.assertEqual(r["T4"]["error"], "no readable stage")
        self.assertFalse(r["T4"]["delivered"])

    def test_held_summary(self):
        line, counts = deliveries.held_summary(deliveries.check(TRACKER, cfg()), cfg(), NOW)
        self.assertEqual(counts, {"ticket thread": 1, "chat": 0, "email": 1})
        self.assertIn("oldest 5d (T3 ticket thread)", line)

    def test_no_holds(self):
        res = deliveries.check(TRACKER, cfg(), ["T1"])
        self.assertEqual(deliveries.held_summary(res, cfg(), NOW)[0], "Held sends: none")

    def test_report_opens_with_held_line_and_names_channels(self):
        text = deliveries.report(deliveries.check(TRACKER, cfg()), cfg(), NOW)
        self.assertTrue(text.startswith("Held sends:"))
        self.assertIn("T2 (stage 8): ticket thread MISSING", text)
        self.assertIn("chat sent", text)

    def test_custom_stage_pattern(self):
        c = cfg(stagePattern=r"(?:\bStage|\bREOPENED to) (\d+) [A-Z]")
        text = TRACKER.replace("Stage 5 On demo", "Stage 5 On demo; REOPENED to 7 Replied")
        self.assertIn("T5", by_id(deliveries.check(text, c)))

    def test_word_only_told_stage(self):
        c = cfg(toldStage="Replied", stagePattern=r"\bStage \d+ (\w+)")
        r = by_id(deliveries.check(TRACKER, c))
        self.assertIn("T1", r)
        self.assertNotIn("T4", r)

    def test_no_section_reads_whole_file(self):
        c = cfg(section=None)
        self.assertIn("T8", by_id(deliveries.check(TRACKER, c)))


class Config(unittest.TestCase):
    def test_needs_a_kind(self):
        with self.assertRaises(deliveries.ConfigError):
            deliveries.parse_config({"tracker": "x", "toldStage": "7"})

    def test_several_kinds_need_id_patterns(self):
        with self.assertRaises(deliveries.ConfigError):
            deliveries.parse_config({"tracker": "x", "toldStage": "7", "a": ["chat"], "b": ["email"]})
        c = deliveries.parse_config({"tracker": "x", "toldStage": "7", "a": ["chat"], "b": ["email"],
                                     "idPattern": {"a": "^A", "b": "^B"}})
        self.assertEqual(deliveries.kind_of("B3", c), "b")

    def test_missing_section(self):
        with self.assertRaises(deliveries.ConfigError):
            deliveries.check(TRACKER, cfg(section="Nope"))


class Cli(unittest.TestCase):
    def run_cli(self, deliv, args):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".claude"))
            os.makedirs(os.path.join(d, "notes"))
            with open(os.path.join(d, ".claude", "orca-strator.json"), "w") as f:
                json.dump({"deliveries": deliv} if deliv is not None else {}, f)
            with open(os.path.join(d, "notes", "issues.md"), "w") as f:
                f.write(TRACKER)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = deliveries.main(["check", "--project", d, "--now", "2026-12-07T12:00"] + args)
            return code, out.getvalue(), err.getvalue()

    def test_exit_1_when_any_missing(self):
        code, out, _ = self.run_cli(CFG, [])
        self.assertEqual(code, 1)
        self.assertIn("5 checked, 3 not delivered", out)

    def test_exit_0_when_all_delivered(self):
        code, out, _ = self.run_cli(CFG, ["--item", "T1", "T6"])
        self.assertEqual(code, 0, out)

    def test_exit_2_without_config(self):
        code, _, err = self.run_cli(None, [])
        self.assertEqual(code, 2)
        self.assertIn("no `deliveries` key", err)

    def test_exit_2_when_nothing_was_read(self):
        code, _, err = self.run_cli(dict(CFG, stagePattern=r"\bPhase (\d+)"), [])
        self.assertEqual(code, 2)
        self.assertIn("no item has a readable stage", err)
        code, _, err = self.run_cli(dict(CFG, idPattern="^ZZ"), [])
        self.assertEqual(code, 2)

    def test_json(self):
        code, out, _ = self.run_cli(CFG, ["--json", "--item", "T3"])
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data["held"]["ticket thread"], 1)


if __name__ == "__main__":
    unittest.main()
