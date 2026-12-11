#!/usr/bin/env python3
"""Tests for lane_load.py. Run: python3 -I plugins/orca-fleet/scripts/test_lane_load.py (no network)."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lane_load as ll  # noqa: E402

SHA_A = "abc1234def5678abc1234def5678abc1234def56"
SHA_B = "0f1e2d3c4b5a69780f1e2d3c4b5a69780f1e2d3c"


class FakeGit:
    def __init__(self, heads=(), changed=None, commits=(), base_files=()):
        self._heads, self._changed, self._commits = list(heads), dict(changed or {}), set(commits)
        self._base = list(base_files)

    def base_files(self):
        return self._base

    def heads(self):
        return [("f" * 40, "main")] + self._heads

    def changed(self, sha):
        return self._changed.get(sha, [])

    def has_commit(self, sha):
        return any(c.startswith(sha) for c in self._commits)


def project(orders, states=None, cfg=None):
    d = tempfile.mkdtemp()
    root = Path(d)
    (root / ".claude").mkdir()
    config = {"files": {"orders": "notes/orders.md", "handoffDir": "notes"}}
    config.update(cfg or {})
    (root / ".claude" / "orca-strator.json").write_text(json.dumps(config))
    (root / "notes" / "state").mkdir(parents=True)
    (root / "notes" / "orders.md").write_text("# Orders\n\n" + orders)
    for name, rows in (states or {}).items():
        slug = name.lower().replace(" ", "-")
        (root / "notes" / "state" / f"{slug}.md").write_text(
            f"# State: {name}\n\n## Work in flight\n" + "".join(f"- {r}\n" for r in rows) + "\n## Drafts not sent\n")
    return root, config


def run(root, cfg, git, claims=None, now=None):
    return ll.analyse(cfg, root, git, claims, now=now)


class LaneLoad(unittest.TestCase):
    def test_over_cap(self):
        root, cfg = project("- IT-13 a | lane: Lane 38 | files: app/a.ts\n"
                            "- IT-14 b | lane: Lane 38 | files: app/b.ts\n"
                            "- IT-15 c | lane: Lane 38 | files: app/c.ts\n",
                            {"Lane 38": ["IT-13 started 10:00, branch lane/IT-13-a " + SHA_A[:9]]})
        git = FakeGit([(SHA_A, "lane/IT-13-a")])
        lines, action = run(root, cfg, git)
        self.assertTrue(action)
        self.assertIn("OVER CAP Lane 38: 2 queued (cap 0): IT-14, IT-15", "\n".join(lines))
        cfg["maxQueuedBuildsPerLane"] = 1
        lines, action = run(root, cfg, git)
        self.assertIn("OVER CAP Lane 38: 2 queued (cap 1): IT-14, IT-15", "\n".join(lines))
        cfg["maxQueuedBuildsPerLane"] = 2
        lines, action = run(root, cfg, git)
        self.assertFalse(action, lines)

    def test_default_cap_zero_counts_only_undecided_orders(self):
        # nothing started: the first order is the lane's next build, not a queued one
        root, cfg = project("- IT-16 a | lane: Lane 39 | files: app/a.ts\n")
        self.assertFalse(run(root, cfg, FakeGit())[1])
        # a busy lane: an order with an allowed reason to wait is decided, one without is over the cap
        root, cfg = project("- IT-13 a | lane: Lane 38 | files: app/a.ts\n"
                            "- IT-14 b | lane: Lane 38 | files: app/b.ts | waits: budget\n",
                            {"Lane 38": ["IT-13 started 10:00, branch lane/IT-13-a " + SHA_A[:9]]})
        git = FakeGit([(SHA_A, "lane/IT-13-a")])
        lines, action = run(root, cfg, git)
        self.assertFalse(action, lines)
        root, cfg = project("- IT-13 a | lane: Lane 38 | files: app/a.ts\n"
                            "- IT-14 b | lane: Lane 38 | files: app/b.ts | waits: lane is busy\n",
                            {"Lane 38": ["IT-13 started 10:00, branch lane/IT-13-a " + SHA_A[:9]]})
        lines, action = run(root, cfg, git)
        self.assertIn("OVER CAP Lane 38: 1 queued (cap 0): IT-14", "\n".join(lines))

    def test_not_started_is_not_started(self):
        for row in ("IT-1 plan | not started, waiting on yes", "PARKED 2 Dec, successor not started",
                    "IT-2 not yet started", "IT-3 never started", "IT-5 hasn't started", "IT-6 Not  started",
                    "IT-7 not-started", "IT-8 has not started"):
            self.assertIsNone(ll.STARTED.search(row), row)
        self.assertIsNotNone(ll.STARTED.search("IT-4 started 10:00, building"))

    def test_started_without_receipt(self):
        root, cfg = project("- IT-20 x | lane: Lane 40 | files: app/x.ts\n",
                            {"Lane 40": ["IT-20 started 11:00, building the export"]})
        lines, action = run(root, cfg, FakeGit())
        self.assertTrue(action)
        self.assertIn("NO RECEIPT Lane 40 IT-20", "\n".join(lines))

    def test_receipt_by_remote_branch_with_the_item_id(self):
        root, cfg = project("- IT-20 x | lane: Lane 40 | files: app/x.ts\n",
                            {"Lane 40": ["IT-20 started 11:00, building the export"]})
        git = FakeGit([(SHA_B, "feature/it-20-export")], {SHA_B: ["app/x.ts"]})
        lines, action = run(root, cfg, git)
        self.assertFalse(action, lines)
        self.assertNotIn("NO RECEIPT", "\n".join(lines))
        self.assertNotIn("OVERLAP", "\n".join(lines))  # its own branch is not an overlap

    def test_receipt_by_quoted_sha(self):
        root, cfg = project("- IT-21 y | lane: Lane 41 | files: app/y.ts\n",
                            {"Lane 41": ["IT-21 started, pushed " + SHA_B[:8]]})
        git = FakeGit([(SHA_B, "lane41/other-name")])
        lines, action = run(root, cfg, git)
        self.assertFalse(action, lines)
        # a sha known only locally also counts
        lines, action = run(root, cfg, FakeGit(commits=[SHA_B]))
        self.assertFalse(action, lines)

    def test_overlap_found_then_decided(self):
        orders = "- IT-30 z | lane: Lane 42 | files: app/invoices/, lib/csv.ts\n"
        git = FakeGit([(SHA_A, "lane/IT-9-ledger")], {SHA_A: ["app/invoices/page.tsx", "README.md"]})
        root, cfg = project(orders)
        lines, action = run(root, cfg, git)
        self.assertTrue(action)
        self.assertIn("OVERLAP IT-30 app/invoices/page.tsx with lane/IT-9-ledger", "\n".join(lines))
        root, cfg = project("- IT-30 z | lane: Lane 42 | files: app/invoices/ | stack on lane/IT-9-ledger\n")
        lines, action = run(root, cfg, git)
        self.assertFalse(action, lines)
        root, cfg = project("- IT-30 z | lane: Lane 42 | files: app/invoices/ | waits: overlap with lane/IT-9-ledger\n")
        self.assertFalse(run(root, cfg, git)[1])

    def test_unknown_wait_reason(self):
        root, cfg = project("- IT-40 a | lane: Lane 43 | files: a.ts | waits: the lane is busy\n"
                            "- IT-41 b | files: b.ts | waits: single-writer: local-supabase\n"
                            "- IT-42 c | files: c.ts | waits: single-writer: merge-lock\n"
                            "- IT-43 d | files: d.ts | waits: hold: switch-over freeze (rules 25 Nov)\n"
                            "- IT-44 e | files: e.ts | waits: budget\n",
                            cfg={"singleWriter": [{"name": "local-supabase", "why": "one local stack"}]})
        lines, action = run(root, cfg, FakeGit())
        text = "\n".join(lines)
        self.assertTrue(action)
        self.assertIn("UNKNOWN WAIT IT-40: waits: the lane is busy", text)
        for ok in ("IT-41", "IT-42", "IT-43", "IT-44"):
            self.assertNotIn(f"UNKNOWN WAIT {ok}", text)
        cfg.pop("singleWriter")
        self.assertIn("UNKNOWN WAIT IT-41", "\n".join(run(root, cfg, FakeGit())[0]))

    def test_abandoned_claim(self):
        root, cfg = project("")
        now = time.time()
        claims = {"migration": {
            "0198": {"by": "Lane 3", "at": now - 30 * 3600},                       # abandoned
            "0199": {"by": "Lane 4", "at": now - 30 * 3600},                       # backed by a branch file
            "0200": {"by": "Lane 5", "at": now - 2 * 3600},                        # too young
            "0197": {"by": "Lane 2", "at": now - 40 * 3600, "releasedAt": now},    # released
        }, "lane": {"38": {"by": "x", "at": now - 99 * 3600}}}
        git = FakeGit([(SHA_A, "lane/IT-50-cols")], {SHA_A: ["drizzle/migrations/0199_cols.sql"]})
        lines, action = run(root, cfg, git, claims, now)
        text = "\n".join(lines)
        self.assertTrue(action)
        self.assertIn("ABANDONED CLAIM migration 0198 by Lane 3", text)
        for v in ("0199", "0200", "0197", " 38 "):
            self.assertNotIn(f"ABANDONED CLAIM migration {v.strip()}", text)
        self.assertNotIn("ABANDONED CLAIM lane", text)

    def test_merged_means_a_migration_file_on_main_not_any_file(self):
        root, cfg = project("")
        now = time.time()
        claims = {"migration": {"0259": {"by": "Lane 3", "at": now - 30 * 3600},
                                "0260": {"by": "Lane 4", "at": now - 30 * 3600},
                                "0593": {"by": "Lane 5", "at": now - 30 * 3600}}}
        git = FakeGit(base_files=["docs/adr/0259-client-spv.md", "drizzle/migrations/0260_cols.sql",
                                  "docs/adr/0593-limits-declared-in-migrations.md"])
        text = "\n".join(run(root, cfg, git, claims, now)[0])
        self.assertIn("ABANDONED CLAIM migration 0259", text)      # an ADR with that number is not a migration
        self.assertNotIn("ABANDONED CLAIM migration 0260", text)   # merged
        self.assertIn("ABANDONED CLAIM migration 0593", text)      # "migrations" in an ADR name is not the folder

    def test_merged_claim_is_not_abandoned(self):
        root, cfg = project("")
        now = time.time()
        claims = {"migration": {"0247": {"by": "Lane 3", "at": now - 50 * 3600},
                                "0248": {"by": "Lane 4", "at": now - 50 * 3600},
                                "200": {"by": "Lane 5", "at": now - 50 * 3600}}}
        git = FakeGit(base_files=["drizzle/migrations/0247_cols.sql", "drizzle/migrations/0200_x.sql", "drizzle/migrations/meta/_journal.json"])
        lines, action = run(root, cfg, git, claims, now)
        text = "\n".join(lines)
        self.assertNotIn("0247", text)  # merged: reported nowhere
        self.assertNotIn("migration 200 ", text)  # unpadded claim, padded file
        self.assertIn("ABANDONED CLAIM migration 0248", text)

    def test_clean_fleet_exits_0(self):
        """End to end on a temp repo with a local bare origin: real git, no network."""
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@e", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   ORCA_FLEETS_DIR=tempfile.mkdtemp(), ORCA_FLEETS_TEST_SESSION="t1")
        g = lambda *a, cwd: subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True, check=True)
        bare = tempfile.mkdtemp()
        g("init", "--bare", "-q", "-b", "main", bare, cwd=bare)
        root, cfg = project("- IT-60 a | lane: Lane 44 | files: app/a.ts\n",
                            {"Lane 44": ["IT-60 started, branch lane/IT-60-a"]})
        (root / ".gitignore").write_text("")
        g("init", "-q", "-b", "main", str(root), cwd=str(root))
        g("add", "-A", cwd=str(root))
        g("commit", "-q", "-m", "init", cwd=str(root))
        g("remote", "add", "origin", bare, cwd=str(root))
        g("push", "-q", "origin", "main", cwd=str(root))
        g("checkout", "-q", "-b", "lane/IT-60-a", cwd=str(root))
        (root / "app").mkdir()
        (root / "app" / "a.ts").write_text("x\n")
        g("add", "-A", cwd=str(root))
        g("commit", "-q", "-m", "a", cwd=str(root))
        g("push", "-q", "origin", "lane/IT-60-a", cwd=str(root))
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "lane_load.py"), "--project", str(root), "--fetch"],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Nothing needs action.", r.stdout)


class Checkers(unittest.TestCase):
    POOL = [("Checker A #1 \u00b7 demo", "busy"), ("Checker B #2", "idle"), ("Checker C #1", "idle")]

    def check(self, queue=(), handed=(), pool=None, cfg=None, error=None, others=()):
        return ll.analyse_checkers(cfg or {}, list(queue), list(handed), self.POOL if pool is None else pool, error, others)

    @staticmethod
    def flags(lines):
        return [l for l in lines if l.startswith(("CHECKER", "QUEUE"))]

    def test_uneven_names_the_idle_and_the_tail(self):
        lines, action = self.check(handed=[(f"IT-{i}", "Checker A") for i in range(1, 6)])
        self.assertTrue(action)
        self.assertIn("CHECKER UNEVEN Checker A #1 \u00b7 demo holds 5 (cap 2), idle: Checker B #2, Checker C #1: "
                      "move the tail (IT-3, IT-4, IT-5)", lines)
        self.assertEqual(lines[-1], "QA queue 5, checkers busy 1 / idle 2")

    def test_balanced_prints_no_flag(self):
        lines, action = self.check(queue=[("IT-1", "Checker A #1"), ("IT-2", "Checker B"), ("IT-3", "Checker B")])
        self.assertFalse(action)
        self.assertEqual(self.flags(lines), [])
        self.assertEqual(lines[-1], "QA queue 3, checkers busy 2 / idle 1")

    def test_empty_queue(self):
        self.assertEqual(self.check(), (["QA queue 0, checkers busy 1 / idle 2"], False))

    def test_at_the_cap_is_even(self):
        self.assertFalse(self.check(handed=[("IT-1", "Checker A"), ("IT-2", "Checker A")])[1])

    def test_over_the_cap_with_nobody_idle_is_not_uneven(self):
        pool = [("Checker A", "busy"), ("Checker B", "busy"), ("Checker C", "waiting")]
        lines, action = self.check(handed=[(f"IT-{i}", "Checker A") for i in range(5)], pool=pool)
        self.assertFalse(action, lines)

    def test_cap_from_config_and_a_bad_value(self):
        handed = [(f"IT-{i}", "Checker A") for i in range(1, 4)]
        self.assertFalse(self.check(handed=handed, cfg={"checkers": {"maxQueuedPerChecker": 3}})[1])
        self.assertTrue(self.check(handed=handed, cfg={"checkers": {"maxQueuedPerChecker": "x"}})[1])

    def test_short_past_three_per_checker(self):
        nine = [(f"IT-{i}", None) for i in range(9)]
        busy = [(n, "busy") for n, _ in self.POOL]
        self.assertFalse(self.check(queue=nine, pool=busy)[1])
        lines, action = self.check(queue=nine + [("IT-9", None)], pool=busy)
        self.assertTrue(action)
        self.assertEqual(self.flags(lines), ["CHECKER SHORT queue 10, live 3"])

    def test_no_checker_at_all_is_short(self):
        self.assertIn("CHECKER SHORT queue 1, live 0", self.check(queue=[("IT-1", None)], pool=[])[0])

    def test_an_item_in_both_sources_counts_once_and_a_dead_claim_is_free(self):
        lines, action = self.check(queue=[("IT-1", None), ("IT-2", "Checker Z #4")], handed=[("IT-1", "Checker A")])
        self.assertTrue(action)
        self.assertEqual(lines, ["not live IT-2: Checker Z #4", "CHECKER IDLE Checker B #2, Checker C #1: free items IT-2",
                                 "QA queue 2, checkers busy 1 / idle 2"])

    def test_the_check_in_hand_is_never_the_tail(self):
        lines, _ = self.check(queue=[("IT-1", None), ("IT-2", None), ("IT-3", "Checker A")],
                              handed=[("IT-1", "Checker A"), ("IT-2", "Checker A")])
        self.assertIn("move the tail (IT-2)", "\n".join(lines))

    def test_a_dead_claim_does_not_beat_a_live_hand_over(self):
        lines, action = self.check(queue=[("IT-1", "Checker Z")], handed=[("IT-1", "Checker A")])
        self.assertFalse(action, lines)
        self.assertEqual(lines, ["QA queue 1, checkers busy 1 / idle 2"])

    def test_a_live_claim_outside_the_pool_is_taken(self):
        for who in ("Lane 697 #2", "Checker F #1"):  # a lane testing, or one fleet's own checker
            lines, action = self.check(queue=[("IT-1", who)], others=["Lane 697 #2 \u00b7 x", "Checker F #1 \u00b7 y"])
            self.assertEqual((lines, action), (["QA queue 1, checkers busy 1 / idle 2"], False))

    def test_free_items_with_nobody_idle_are_only_listed(self):
        lines, action = self.check(queue=[("IT-1", None)], pool=[("Checker A", "busy")])
        self.assertFalse(action)
        self.assertIn("free items: IT-1", lines)

    def test_unreadable_queue_needs_action(self):
        lines, action = self.check(error="exit 1: boom")
        self.assertTrue(action)
        self.assertIn("QUEUE UNREADABLE exit 1: boom", lines)
        self.assertEqual(lines[-1], "QA queue ?, checkers busy 1 / idle 2")

    def test_reads_the_queue_command(self):
        root, _ = project("")
        (root / "q.txt").write_text("Queue (2):\n- IT-1 red: no result\n- IT-2 new | checker: Checker A #3\nEnd: none\n")
        self.assertEqual(ll.read_queue("cat q.txt", root), ([("IT-1", None), ("IT-2", "Checker A #3")], None))
        self.assertEqual(ll.read_queue(None, root), ([], None))
        self.assertEqual(ll.read_queue(r"printf -- '- IT-1 \377\n'", root)[0], [("IT-1", None)])  # not UTF-8
        self.assertIn("exit 3", ll.read_queue("exit 3", root)[1])

    def test_reads_checker_fields_on_order_lines(self):
        root, cfg = project("- IT-1 check | checker: Checker A\n- DONE IT-2 | checker: Checker A\n"
                            "- IT-3 build | lane: Lane 4\n<!-- - IT-4 x | checker: Checker A -->\n",
                            cfg={"admiral": {"files": {"orders": "notes/admiral.md"}}})
        (root / "notes" / "admiral.md").write_text("- IT-5 check | checker: Checker B\n")
        self.assertEqual(ll.read_handed(cfg, root), [("IT-1", "Checker A"), ("IT-5", "Checker B")])

    def test_pool_is_this_projects_shared_checkers(self):
        root, _ = project("")
        other, _ = project("")
        rec = lambda sid, name, status, cwd=root: {"sessionId": sid, "pid": 1, "name": name, "status": status,
                                                   "cwd": str(cwd)}
        recs = [rec("1", "Checker A #1 \u00b7 demo", "idle"), rec("2", "Lane 3", "idle"),
                rec("3", "Checker B", "busy", other), rec("4", "Checker C", "idle"), rec("5", "Checker D", "waiting"),
                rec("6", "Checker A #2", "busy")]
        with mock.patch.object(ll.fleets, "live_sessions", return_value=recs), \
                mock.patch.object(ll.fleets, "reporting_of", side_effect=lambda s: {"fleet": "v1"} if s == "4" else {}):
            self.assertEqual(ll.pool_checkers(root), ([("Checker A #2", "busy"), ("Checker D", "waiting")],
                                                      ["Lane 3", "Checker C"]))


if __name__ == "__main__":
    unittest.main()
