#!/usr/bin/env python3
"""Tests for fleets.py (lock, claims, project key). Run: python3 -I plugins/orca-fleet/scripts/test_fleets.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "fleets.py")


class Fleets(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.mkdtemp()
        self.project = tempfile.mkdtemp()

    def run_it(self, *args, session="s1", name=None):
        env = dict(os.environ, ORCA_FLEETS_DIR=self.store, ORCA_FLEETS_TEST_SESSION=session)
        if name:  # act as a session with this title (the lane itself, for unpark)
            env["ORCA_FLEETS_TEST_NAME"] = name
        r = subprocess.run([sys.executable, "-I", SCRIPT, "--project", self.project, *args],
                           capture_output=True, text=True, env=env, timeout=20)
        return r.returncode, (r.stdout + r.stderr).strip()

    def test_lock_take_and_release(self):
        self.assertEqual(self.run_it("lock", "show")[1], "Free.")
        self.assertEqual(self.run_it("lock", "take", "--by", "v1 orchestrator #1", "--pr", "12")[0], 0)
        code, out = self.run_it("lock", "take", "--by", "agentic orchestrator #1", session="s2")
        self.assertEqual(code, 1)
        self.assertIn("Held by v1 orchestrator #1 for #12", out)
        # typing the holder's name is not enough: the lock belongs to the session
        self.assertEqual(self.run_it("lock", "release", "--by", "v1 orchestrator #1", session="s2")[0], 1)
        self.assertEqual(self.run_it("lock", "release", "--by", "v1 orchestrator #1")[0], 0)
        self.assertEqual(self.run_it("lock", "take", "--by", "agentic orchestrator #1", session="s2")[0], 0)

    def test_successor_orchestrator_releases_its_fleets_lock(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", session="old")
        self.run_it("lock", "take", "--by", "v1 orchestrator #26", "--fleet", "v1", session="old")
        self.assertEqual(self.run_it("register", "orchestrator", "--fleet", "v1", "--takeover", session="new")[0], 0)
        self.assertEqual(self.run_it("lock", "release", "--by", "v1 orchestrator #27", session="new")[0], 0)

    def test_seat_move_copy_keeps_the_fleet_asleep(self):
        recs = tempfile.mkdtemp()
        with open(os.path.join(recs, "o1-copy.json"), "w") as f:
            json.dump({"sessionId": "o1-copy", "copiedFrom": "o1"}, f)
        self.run_it("register", "orchestrator", "--fleet", "v1", session="o1")
        self.run_it("sleep", "--fleet", "v1", session="o1")
        old = os.environ.get("ORCA_RECORDS_DIR")
        os.environ["ORCA_RECORDS_DIR"] = recs
        try:
            code, out = self.run_it("register", "orchestrator", "--fleet", "v1", "--takeover", session="o1-copy")
        finally:
            if old is None:
                os.environ.pop("ORCA_RECORDS_DIR", None)
            else:
                os.environ["ORCA_RECORDS_DIR"] = old
        self.assertEqual(code, 0)
        self.assertNotIn("awake now", out)
        self.assertRegex(self.run_it("list", session="o1-copy")[1], r"v1\s+asleep\s")

    def test_numbers_compare_by_value(self):
        self.assertEqual(self.run_it("claim", "migration", "198", "--by", "A")[0], 0)
        code, out = self.run_it("claim", "migration", "0198", "--by", "B")
        self.assertEqual(code, 1)
        self.assertIn("taken by A", out)

    def test_retire_needs_admiral_or_own_orchestrator(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", session="o1")
        self.assertEqual(self.run_it("retire", "--fleet", "v1", session="lane")[0], 1)
        self.assertEqual(self.run_it("retire", "--fleet", "v1", session="o1")[0], 0)

    def test_sleep_and_wake(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", "--label", "build", session="o1")
        self.assertEqual(self.run_it("sleep", "--fleet", "v1", session="lane")[0], 1)  # only its orchestrator or the Admiral
        self.assertEqual(self.run_it("sleep", "--fleet", "v1", session="o1")[0], 0)
        self.assertRegex(self.run_it("list", session="o1")[1], r"v1\s+asleep\s")
        code, out = self.run_it("list", "--json", session="o1")
        self.assertIn('"asleep"', out)
        self.assertEqual(self.run_it("wake", "--fleet", "v1", session="o1")[0], 0)
        self.assertRegex(self.run_it("list", session="o1")[1], r"v1\s+running\s")
        self.assertEqual(self.run_it("sleep", "--fleet", "nope", session="o1")[0], 1)
        self.run_it("sleep", "--fleet", "v1", session="o1")
        self.assertRegex(self.run_it("list", session="o1")[1], r"v1\s+asleep\s.*since \d")
        self.run_it("register", "orchestrator", "--fleet", "v1", session="o1")  # the same session after a seat move
        self.assertRegex(self.run_it("list", session="o1")[1], r"v1\s+asleep\s")
        code, out = self.run_it("register", "orchestrator", "--fleet", "v1", "--takeover", session="o2")
        self.assertIn("awake now", out)
        self.assertRegex(self.run_it("list", session="o2")[1], r"v1\s+running\s")  # a successor runs it awake
        self.run_it("retire", "--fleet", "v1", session="o2")
        self.assertEqual(self.run_it("sleep", "--fleet", "v1", session="o2")[0], 1)  # closed: nothing to sleep

    def test_park_unpark_and_list(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", "--label", "build", session="o1")
        self.assertEqual(self.run_it("parked")[1], "No parked lanes.")
        code, out = self.run_it("park", "--lane", "Lane v1 38 #4 \u00b7 page access", "--note", "notes/lane-v1-38.md",
                                "--wake", "the person answers the layout question", session="lane")
        self.assertEqual(code, 0, out)
        self.assertIn("(fleet v1)", out)  # the fleet comes from the name when --fleet is left out
        self.run_it("park", "--lane", "Lane 7 #2", "--fleet", "docs", "--note", "n7.md", "--wake", "next sprint")
        self.run_it("park", "--lane", "Lane 9 #1", "--note", "n9.md", "--wake", "the person asks")
        out = self.run_it("list")[1]
        self.assertRegex(out, r"v1\s+running[^\n]*\n\s+parked: Lane v1 38 #4 \u00b7 page access\s+since \d")
        self.assertIn('wakes on: "the person answers the layout question"', out)
        self.assertRegex(out, r"docs\s+\(not registered\)\n\s+parked: Lane 7 #2")
        self.assertRegex(out, r"no fleet\s+\(Admiral or independent\)\n\s+parked: Lane 9 #1")
        rows = json.loads(self.run_it("parked", "--json")[1])
        self.assertEqual(rows["v1"][0]["note"], "notes/lane-v1-38.md")
        self.assertEqual(self.run_it("parked", "--fleet", "docs")[1].count("parked:"), 1)
        # A handover or a new label is the same lane: re-parking replaces, unparking matches it
        out = self.run_it("park", "--lane", "Lane v1 38 #5 \u00b7 access", "--note", "n2.md", "--wake", "w")[1]
        self.assertIn("Replaced the earlier row", out)
        self.assertEqual(self.run_it("parked", "--fleet", "v1")[1].count("parked:"), 1)
        code, out = self.run_it("unpark", "--lane", "Lane v1 38 #6 \u00b7 access", name="Lane v1 38 #6 \u00b7 access")
        self.assertEqual(code, 0)
        self.assertIn("Unparked Lane v1 38 #5", out)
        self.assertNotIn("Lane v1 38", self.run_it("list")[1])
        self.assertIn("not on the parked list", self.run_it("unpark", "--lane", "Lane v1 38 #6")[1])

    def test_same_lane_name_in_two_fleets_keeps_two_rows(self):
        self.run_it("park", "--lane", "Lane 4 #2", "--fleet", "v1", "--note", "a.md", "--wake", "wa")
        self.run_it("park", "--lane", "Lane 4 #3", "--fleet", "docs", "--note", "b.md", "--wake", "wb")
        rows = json.loads(self.run_it("parked", "--json")[1])
        self.assertEqual((rows["v1"][0]["note"], rows["docs"][0]["note"]), ("a.md", "b.md"))
        code, out = self.run_it("unpark", "--lane", "Lane 4 #4")
        self.assertEqual(code, 1)  # ambiguous without a fleet
        self.assertIn("pass --fleet", out)
        self.assertEqual(self.run_it("unpark", "--lane", "Lane 4 #4", "--fleet", "docs", name="Lane 4 #4")[0], 0)
        self.assertEqual(list(json.loads(self.run_it("parked", "--json")[1])), ["v1"])
        self.assertEqual(self.run_it("unpark", "--lane", "Lane 4 #4", name="Lane 4 #4")[0], 0)  # one row left: the base finds it

    def test_fleet_flag_must_match_the_name_and_admiral_is_no_fleet(self):
        code, out = self.run_it("park", "--lane", "Lane v1 5 #1", "--fleet", "docs", "--note", "n", "--wake", "w")
        self.assertEqual(code, 2)
        self.assertIn("carries fleet v1", out)
        self.assertEqual(self.run_it("park", "--lane", "Lane admiral 7 #1", "--note", "n", "--wake", "w")[0], 0)
        self.assertEqual(list(json.loads(self.run_it("parked", "--json")[1])), [""])  # no fleet
        self.assertRegex(self.run_it("list")[1], r"no fleet\s+\(Admiral or independent\)\n\s+parked: Lane admiral 7")
        self.assertEqual(self.run_it("unpark", "--lane", "Lane admiral 7 #2", name="Lane admiral 7 #2")[0], 0)

    def test_wake_text_stays_on_one_quoted_line(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", session="o1")
        self.run_it("park", "--lane", "Lane v1 2", "--note", "n.md", "--wake", "after merge\n  v1   running   x")
        out = self.run_it("list")[1]
        self.assertEqual(len([l for l in out.splitlines() if "running" in l and not l.strip().startswith("parked:")]), 1)
        self.assertIn('wakes on: "after merge v1 running x"', out)

    def test_unpark_is_a_no_op_when_not_parked(self):
        code, out = self.run_it("unpark", "--lane", "Lane v1 9 #3")
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out)

    def test_another_session_must_retire_every_work_item_before_unparking(self):
        note = os.path.join(self.project, "lane-v1-12.md")
        with open(note, "w") as f:
            f.write("# Handoff: Lane v1 12 #3\n\n## Where the work is\n"
                    "- Worktree: ~/wt/lane-12, branch lane-12-tags, pushed: yes\n"
                    "- Open PR: #41, CI green, validator SAFE\n\n"
                    "## Done when\n- not a work item\n\n"
                    "### Where the work is (second change)\n1. Draft PR #44 for the filters\n")
        self.run_it("park", "--lane", "Lane v1 12 #3 \u00b7 tags", "--note", "lane-v1-12.md", "--wake", "w")
        # another session, no --retire: refused, and every unaccounted item is listed
        code, out = self.run_it("unpark", "--lane", "Lane v1 12", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1, out)
        self.assertIn("not your lane", out)
        for item in ("Worktree: ~/wt/lane-12", "Open PR: #41", "Draft PR #44"):
            self.assertIn(item, out)
        self.assertNotIn("not a work item", out)  # only items under "Where the work is"
        # some items retired, one left: still refused, and only the one left is listed
        code, out = self.run_it("unpark", "--lane", "Lane v1 12", "--retire", "worktree=dropped by the person",
                                "--retire", "#41=merged #41", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1, out)
        self.assertIn("Draft PR #44", out)
        self.assertNotIn("Open PR: #41", out)
        # a --retire that names no item, or has no destination, is refused too
        code, out = self.run_it("unpark", "--lane", "Lane v1 12", "--retire", "#99=merged #99",
                                session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1)
        self.assertIn("matches: #99", out)
        self.assertEqual(self.run_it("unpark", "--lane", "Lane v1 12", "--retire", "#41=",
                                     session="o1", name="Orchestrator v1 #4")[0], 2)
        # a short key that matches several items accounts for none of them
        code, out = self.run_it("unpark", "--lane", "Lane v1 12", "--retire", "#4=merged #4", "--retire",
                                "worktree=dropped by the person", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1, out)
        self.assertIn("matches 2 items", out)
        self.assertIn("Lane v1 12 #3", self.run_it("parked")[1])  # nothing was dropped
        # every item accounted for: unparked, and the accounts are printed
        code, out = self.run_it("unpark", "--lane", "Lane v1 12", "--retire", "worktree=dropped by the person",
                                "--retire", "#41=merged #41", "--retire", "#44=Lane v1 15 holds it",
                                session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 0, out)
        self.assertIn("Retired: worktree=dropped by the person", out)
        self.assertNotIn("Lane v1 12", self.run_it("parked")[1])

    def test_a_whole_item_text_names_that_item_alone_and_repeats_count_once(self):
        with open(os.path.join(self.project, "terse.md"), "w") as f:
            f.write("## Where the work is\n- PR #4\n- PR #41\n\n## Where the work is\n- PR #41\n")
        self.run_it("park", "--lane", "Lane v1 16 #1", "--note", "terse.md", "--wake", "w")
        code, out = self.run_it("unpark", "--lane", "Lane v1 16", "--retire", "PR #4=merged #4",
                                "--retire", "PR #41=Lane v1 17 holds it", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 0, out)

    def test_a_note_with_no_parsed_items_needs_it_said_out_loud(self):
        with open(os.path.join(self.project, "odd.md"), "w") as f:
            f.write("# Handoff\n\n**Where the work is**\n\nPR #50 open, CI green.\n\n"
                    "```\n# not a heading\n```\n| Branch | Pushed |\n|---|---|\n| lane-14 | yes |\n\n## Done when\n- x\n")
        with open(os.path.join(self.project, "empty.md"), "w") as f:
            f.write("# Handoff\n\n## In flight\nnothing\n")
        self.run_it("park", "--lane", "Lane v1 14 #1", "--note", "odd.md", "--wake", "w")
        code, out = self.run_it("unpark", "--lane", "Lane v1 14", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1, out)
        for item in ("PR #50 open", "| lane-14 | yes |"):  # prose and table rows count, fences do not end it
            self.assertIn(item, out)
        self.assertEqual(self.run_it("unpark", "--lane", "Lane v1 14", "--no-work-items",
                                     session="o1", name="Orchestrator v1 #4")[0], 2)
        # --note is only a fallback: it never replaces a readable note
        self.assertEqual(self.run_it("unpark", "--lane", "Lane v1 14", "--note", "empty.md", "--no-work-items",
                                     session="o1", name="Orchestrator v1 #4")[0], 2)
        self.run_it("park", "--lane", "Lane v1 15 #1", "--note", "empty.md", "--wake", "w")
        code, out = self.run_it("unpark", "--lane", "Lane v1 15", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1)
        self.assertIn("--no-work-items", out)
        code, out = self.run_it("unpark", "--lane", "Lane v1 15", "--no-work-items", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 0, out)

    def test_lane_itself_unparks_without_retire_and_unreadable_note_refuses_others(self):
        self.run_it("park", "--lane", "Lane v1 13 #1", "--note", "missing.md", "--wake", "w")
        code, out = self.run_it("unpark", "--lane", "Lane v1 13", session="o1", name="Orchestrator v1 #4")
        self.assertEqual(code, 1)
        self.assertIn("Cannot read the handoff note", out)
        code, out = self.run_it("unpark", "--lane", "Lane v1 13 #2 \u00b7 new label", name="Lane v1 13 #2 \u00b7 new label")
        self.assertEqual(code, 0, out)
        self.assertNotIn("Retired", out)

    def test_rows_from_0_5_33_are_rekeyed(self):
        store = os.path.join(self.store)
        self.run_it("list")  # creates the project directory
        d = [os.path.join(store, x) for x in os.listdir(store)][0]
        with open(os.path.join(d, "directory.json"), "w") as f:
            json.dump({"fleets": {}, "admiral": None, "parked": {"Lane v1 3": {
                "name": "Lane v1 3 #1", "fleet": "v1", "note": "n", "wake": "w", "since": 1}}}, f)
        self.assertIn("Lane v1 3 #1", self.run_it("parked", "--fleet", "v1")[1])
        self.assertIn("Unparked Lane v1 3 #1", self.run_it("unpark", "--lane", "Lane v1 3 #2", name="Lane v1 3 #2")[1])

    def test_closing_a_fleet_keeps_its_parked_lanes(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", session="o1")
        self.run_it("park", "--lane", "Lane v1 3 #1", "--note", "n.md", "--wake", "w", session="o1")
        self.run_it("sleep", "--fleet", "v1", session="o1")
        self.assertRegex(self.run_it("list")[1], r"v1\s+asleep[^\n]*\n\s+parked: Lane v1 3 #1")
        self.run_it("retire", "--fleet", "v1", session="o1")
        self.assertRegex(self.run_it("list")[1], r"v1\s+closed[^\n]*\n\s+parked: Lane v1 3 #1")

    def test_park_needs_note_and_wake(self):
        self.assertEqual(self.run_it("park", "--lane", "Lane 1", "--note", " ", "--wake", "w")[0], 2)
        self.assertEqual(self.run_it("park", "--lane", "Lane 1", "--fleet", "Bad Id", "--note", "n", "--wake", "w")[0], 2)

    def test_expired_lock_can_be_taken(self):
        self.assertEqual(self.run_it("lock", "take", "--by", "a", "--ttl", "0")[0], 0)
        code, out = self.run_it("lock", "take", "--by", "b")
        self.assertEqual(code, 0)
        self.assertIn("expired lock from a", out)

    def test_claims_do_not_collide(self):
        self.assertEqual(self.run_it("claim", "migration", "0198", "--by", "Lane 38")[0], 0)
        self.assertEqual(self.run_it("claim", "migration", "0198", "--by", "Lane 38")[0], 0)
        code, out = self.run_it("claim", "migration", "0198", "--by", "Lane 40")
        self.assertEqual(code, 1)
        self.assertIn("taken by Lane 38", out)

    def test_next_skips_claimed_and_floor(self):
        self.assertEqual(self.run_it("next", "migration", "--floor", "197", "--by", "x", "--width", "4")[1], "0198")
        self.assertEqual(self.run_it("next", "migration", "--floor", "197", "--by", "y", "--width", "4")[1], "0199")
        self.assertEqual(self.run_it("next", "migration", "--floor", "250", "--by", "z", "--width", "4")[1], "0251")

    def test_unclaim_by_claimant_orchestrator_or_admiral_only(self):
        self.run_it("register", "orchestrator", "--fleet", "v1", session="o1")
        self.run_it("register", "admiral", session="adm")
        self.assertEqual(self.run_it("next", "migration", "--floor", "197", "--by", "Lane 3", "--fleet", "v1",
                                     "--width", "4", session="lane3")[1], "0198")
        self.run_it("next", "migration", "--floor", "197", "--by", "Lane 4", "--fleet", "v1", "--width", "4", session="lane4")
        self.run_it("next", "migration", "--floor", "197", "--by", "Lane 5", "--fleet", "v1", "--width", "4", session="lane5")
        # another lane, even typing the claimant's name, may not
        code, out = self.run_it("unclaim", "migration", "0198", "--by", "Lane 3", session="lane9")
        self.assertEqual(code, 1)
        self.assertIn("claimed by Lane 3", out)
        self.assertEqual(self.run_it("unclaim", "migration", "198", "--by", "Lane 3", session="lane3")[0], 0)
        self.assertEqual(self.run_it("unclaim", "migration", "0199", "--by", "v1 orchestrator", session="o1")[0], 0)
        self.assertEqual(self.run_it("unclaim", "migration", "0200", "--by", "Admiral", session="adm")[0], 0)
        self.assertIn("No open claim", self.run_it("unclaim", "migration", "0200", "--by", "Admiral", session="adm")[1])
        # claims ignores released ones; --all shows them; the record keeps releasedAt
        self.assertEqual(self.run_it("claims", "migration")[1], "No claims.")
        self.assertIn("released", self.run_it("claims", "--all")[1])
        data = json.loads(self.run_it("claims", "--json", "--all")[1])
        self.assertTrue(data["migration"]["0198"]["releasedAt"])
        # next never hands out a released (merged) number again; only an explicit claim retakes one
        self.assertEqual(self.run_it("next", "migration", "--floor", "197", "--by", "Lane 6", "--width", "4",
                                     session="lane6")[1], "0201")
        self.assertEqual(self.run_it("next", "migration", "--floor", "197", "--by", "Lane 8", "--width", "4",
                                     session="lane8")[1], "0202")
        self.assertEqual(self.run_it("claim", "migration", "0199", "--by", "Lane 7", session="lane7")[0], 0)
        # retaking a released number warns and keeps who released it
        code, out = self.run_it("claim", "migration", "0198", "--by", "Lane 9", session="lane9")
        self.assertEqual(code, 0)
        self.assertIn("was released by Lane 3", out)
        data = json.loads(self.run_it("claims", "--json", "--all")[1])
        self.assertEqual(data["migration"]["0198"]["by"], "Lane 9")
        self.assertEqual(data["migration"]["0198"]["previous"][0]["by"], "Lane 3")

    def test_list_empty_and_retire_unknown(self):
        self.assertIn("Admiral: none", self.run_it("list")[1])
        self.assertEqual(self.run_it("retire", "--fleet", "nope")[0], 1)

    def test_projects_are_separate(self):
        self.run_it("lock", "take", "--by", "a")
        other = tempfile.mkdtemp()
        env = dict(os.environ, ORCA_FLEETS_DIR=self.store, ORCA_FLEETS_TEST_SESSION="s1")
        r = subprocess.run([sys.executable, "-I", SCRIPT, "--project", other, "lock", "show"],
                           capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(r.stdout.strip(), "Free.")


    # ---------- closing: the active account dir is also matched by the ~/.claude-* glob ----------

    def fake_home(self):
        """Four account dirs; the active one (CLAUDE_CONFIG_DIR) holds a live session record whose
        pid is this test process, plus one account dir that is a symlink to another."""
        home = tempfile.mkdtemp()
        for name in (".claude", ".claude-a", ".claude-b", ".claude-c"):
            os.makedirs(os.path.join(home, name, "sessions"))
        os.symlink(os.path.join(home, ".claude-b"), os.path.join(home, ".claude-d"))
        # A sleep child: its command line can never contain "claude", so close never signals it
        self.child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.child.kill)
        rec = {"pid": self.child.pid, "sessionId": "target-1", "name": "Lane 7 #1 · demo", "cwd": self.project}
        with open(os.path.join(home, ".claude-b", "sessions", f"{self.child.pid}.json"), "w") as f:
            json.dump(rec, f)
        return home

    def close_from(self, home, seat, target):
        env = dict(os.environ, ORCA_FLEETS_DIR=self.store, ORCA_FLEETS_TEST_SESSION="closer", HOME=home,
                   CLAUDE_CONFIG_DIR=os.path.join(home, seat))
        r = subprocess.run([sys.executable, "-I", SCRIPT, "--project", self.project, "close", target,
                            "--by", "test"], capture_output=True, text=True, env=env, timeout=20)
        return r.returncode, (r.stdout + r.stderr).strip()

    def test_close_finds_one_session_from_every_account(self):
        home = self.fake_home()
        for seat in (".claude", ".claude-a", ".claude-b", ".claude-c", ".claude-d"):
            for target in ("Lane 7 #1 · demo", "target-1", str(self.child.pid)):
                code, out = self.close_from(home, seat, target)
                # Found exactly once; it then refuses only because the pid is this test, not Claude Code.
                self.assertNotIn("match", out, (seat, target))
                self.assertNotIn("No live session", out, (seat, target))
                self.assertIn("does not look like Claude Code", out, (seat, target))
                self.assertEqual(code, 1)
        self.assertIsNone(self.child.poll())

    def test_config_dirs_lists_each_real_folder_once(self):
        home = self.fake_home()
        code = ("import sys, os; sys.path.insert(0, %r); import reporting; "
                "print(' '.join(os.path.realpath(d) for d in reporting.config_dirs()))" % HERE)
        env = dict(os.environ, HOME=home, CLAUDE_CONFIG_DIR=os.path.join(home, ".claude-b"))
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, env=env).stdout.split()
        self.assertEqual(len(out), 4, out)
        self.assertEqual(len(out), len(set(out)))

    # ---------- merge lock: which project, and a refused take ----------

    def git_repo(self, with_config):
        root = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", root], check=True)
        if with_config:
            os.makedirs(os.path.join(root, ".claude"))
            with open(os.path.join(root, ".claude", "orca-strator.json"), "w") as f:
                f.write("{}")
        return os.path.realpath(root)

    def run_in(self, cwd, *args, session="s1", launch=None):
        env = dict(os.environ, ORCA_FLEETS_DIR=self.store, ORCA_FLEETS_TEST_SESSION=session)
        if launch:
            env["ORCA_FLEETS_TEST_CWD"] = launch
        r = subprocess.run([sys.executable, "-I", SCRIPT, *args], cwd=cwd, capture_output=True, text=True,
                           env=env, timeout=20)
        return r.returncode, (r.stdout + r.stderr).strip()

    def test_lock_follows_the_project_not_a_worktree_of_another_repo(self):
        project = self.git_repo(with_config=True)
        other = self.git_repo(with_config=False)  # e.g. a worktree of the app repo
        self.assertEqual(self.run_in(project, "lock", "take", "--by", "Lane 1", launch=project)[0], 0)
        code, out = self.run_in(other, "lock", "show", launch=project)
        self.assertIn("Held by Lane 1", out)
        self.assertEqual(self.run_in(other, "lock", "release", "--by", "Lane 1", launch=project)[0], 0)
        self.assertEqual(self.run_in(project, "lock", "show", launch=project)[1], "Free.")

    def test_release_from_the_wrong_project_says_where_the_lock_is(self):
        project = self.git_repo(with_config=True)
        other = self.git_repo(with_config=False)
        self.run_in(project, "lock", "take", "--by", "Lane 1")
        code, out = self.run_in(other, "lock", "release", "--by", "Lane 1")  # no launch folder known
        self.assertEqual(code, 1)
        self.assertNotIn("Already free", out)
        self.assertIn("holds one by Lane 1", out)
        self.assertIn("Held by Lane 1", self.run_in(project, "lock", "show")[1])

    def test_release_does_not_point_at_a_namesake_in_another_project(self):
        project = self.git_repo(with_config=True)
        other = self.git_repo(with_config=True)
        self.run_in(project, "lock", "take", "--by", "Lane 1", session="sx")
        code, out = self.run_in(other, "lock", "release", "--by", "Lane 1", session="sy")
        self.assertEqual((code, out), (0, "Already free."))

    def test_release_without_a_session_record_still_points_at_the_lock(self):
        project = self.git_repo(with_config=True)
        other = self.git_repo(with_config=False)
        self.run_in(project, "lock", "take", "--by", "Lane 1", session="sx")
        home = tempfile.mkdtemp()  # no account dirs: this session's record cannot be found
        env = {k: v for k, v in os.environ.items() if k not in ("ORCA_FLEETS_TEST_SESSION", "CLAUDE_CONFIG_DIR")}
        env.update(ORCA_FLEETS_DIR=self.store, HOME=home)
        r = subprocess.run([sys.executable, "-I", SCRIPT, "lock", "release", "--by", "Lane 1"], cwd=other,
                           capture_output=True, text=True, env=env, timeout=20)
        out = (r.stdout + r.stderr).strip()
        self.assertEqual(r.returncode, 1, out)
        self.assertNotIn("Already free", out)
        self.assertIn("holds one by Lane 1", out)
        r = subprocess.run([sys.executable, "-I", SCRIPT, "lock", "release", "--by", "Lane 9"], cwd=other,
                           capture_output=True, text=True, env=env, timeout=20)
        self.assertIn("record was not found", r.stdout)

    def test_two_processes_of_one_session_are_told_to_close_by_pid(self):
        home = self.fake_home()
        twin = subprocess.Popen(["sleep", "60"])
        self.addCleanup(twin.kill)
        rec = {"pid": twin.pid, "sessionId": "target-1", "name": "Lane 7 #1 · demo", "cwd": self.project}
        with open(os.path.join(home, ".claude-a", "sessions", f"{twin.pid}.json"), "w") as f:
            json.dump(rec, f)
        code, out = self.close_from(home, ".claude", "Lane 7 #1 · demo")
        self.assertEqual(code, 2)
        self.assertIn("2 processes run one session", out)
        self.assertIn(f"pid {twin.pid}", out)
        code, out = self.close_from(home, ".claude", str(twin.pid))
        self.assertIn("does not look like Claude Code", out)

    def test_refused_take_stops_a_scripted_merge(self):
        self.run_it("lock", "take", "--by", "Lane A", "--pr", "5")
        env = dict(os.environ, ORCA_FLEETS_DIR=self.store, ORCA_FLEETS_TEST_SESSION="s2")
        take = f"{sys.executable} -I {SCRIPT} --project {self.project} lock take --by 'Lane B'"
        r = subprocess.run(["bash", "-c", f"{take} && echo MERGED"], capture_output=True, text=True, env=env)
        self.assertNotIn("MERGED", r.stdout)
        self.assertNotEqual(r.returncode, 0)
        # and the piped form at least shows the refusal as its last line
        r = subprocess.run(["bash", "-c", f"{take} 2>/dev/null | tail -1"], capture_output=True, text=True, env=env)
        self.assertTrue(r.stdout.strip().startswith("REFUSED: lock NOT taken"), r.stdout)


if __name__ == "__main__":
    unittest.main()
