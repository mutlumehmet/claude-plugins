#!/usr/bin/env python3
"""Tests for successor.py: the new session always gets its name with -n, and by default the same
name as its Remote Control name, on every path.

Run: python3 -I plugins/orca-fleet/scripts/test_successor.py
Nothing opens: the Terminal and clipboard calls are replaced in the module.
"""

import contextlib
import io
import json
import os
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import successor  # noqa: E402


def words(line):
    """The claude command's own words, after `command claude`."""
    return shlex.split(line.split("command claude ", 1)[1])


class Command(unittest.TestCase):
    def test_name_goes_in_with_n(self):
        line = successor.command("Lane 38 #4 · page access", "/orca-fleet:join-lane note.md", "/p")
        self.assertEqual(words(line)[:4], ["-n", "Lane 38 #4 · page access",
                                           "--remote-control", "Lane 38 #4 · page access"])

    def test_name_with_quotes_stays_one_word(self):
        name = "Lane 2 · it's \"done\""
        line = successor.command(name, "go", "/p")
        self.assertEqual(words(line), ["-n", name, "--remote-control", name, "go"])

    def test_opt_out_leaves_remote_control_out(self):
        line = successor.command("Lane 3", "go", "/p", remote_control=False)
        self.assertEqual(words(line), ["-n", "Lane 3", "go"])

    def test_account_path_keeps_the_name(self):
        line = successor.command("Checker A #3", "go", "/p", "export CLAUDE_CONFIG_DIR=/seat && ")
        self.assertIn("export CLAUDE_CONFIG_DIR=/seat && ", line)
        self.assertEqual(words(line)[:2], ["-n", "Checker A #3"])

    def test_remote_control_gets_the_same_name(self):
        line = successor.command("Orchestrator v1 #4", "go", "/p", remote_control=True)
        self.assertEqual(words(line), ["-n", "Orchestrator v1 #4", "--remote-control", "Orchestrator v1 #4", "go"])


class Main(unittest.TestCase):
    PATCHED = ("account_env", "open_tab", "seat_check", "log_place")

    def setUp(self):
        self.saved = {k: getattr(successor, k) for k in self.PATCHED}
        self.real_run, self.real_argv = successor.subprocess.run, sys.argv
        successor.subprocess.run = lambda *a, **k: None  # no clipboard
        successor.open_tab = lambda line: False
        successor.account_env = lambda acc: "export CLAUDE_CONFIG_DIR=/seat && "
        successor.seat_check = lambda acc: (True, "room", {}, [])
        successor.log_place = lambda entry: None

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(successor, k, v)
        successor.subprocess.run, sys.argv = self.real_run, self.real_argv

    def run_it(self, *args):
        sys.argv = ["successor.py", "--dry-run", "--cwd", "/p", *args]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = successor.main()
        self.assertEqual(code, 0)
        lines = out.getvalue().strip().splitlines()
        self.assertTrue(lines[-1].startswith("compaction trial: "), lines[-1])
        return lines[-2]  # the command; the trial line always comes last

    def test_every_path_passes_the_name(self):
        for extra in ([], ["--account", "twin"], ["--fleet", "v1"], ["--account", "twin", "--fleet", "v1"]):
            line = self.run_it("--name", "Lane v1 5 · page access", "--prompt", "go", *extra)
            self.assertEqual(words(line)[:2], ["-n", "Lane v1 5 · page access"], extra)

    def test_remote_control_name_is_the_session_name_by_default(self):
        for extra in ([], ["--remote-control"], ["--account", "twin"], ["--fleet", "v1"]):
            line = self.run_it("--name", "Orchestrator onboarding #6", "--prompt", "go", *extra)
            self.assertEqual(words(line)[:4], ["-n", "Orchestrator onboarding #6",
                                               "--remote-control", "Orchestrator onboarding #6"], extra)

    def test_no_remote_control_opts_out(self):
        line = self.run_it("--name", "Lane 6", "--prompt", "go", "--account", "twin", "--no-remote-control")
        self.assertEqual(words(line)[:2], ["-n", "Lane 6"])
        self.assertNotIn("--remote-control", line)


class Seats(unittest.TestCase):
    """The seat check: a fake watch.py prints the seats table; the place log goes to a temp dir."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.dir = tempfile.mkdtemp()
        self.saved = {k: getattr(successor, k) for k in ("account_env", "open_tab", "PLACE_LOG", "current_account_id")}
        self.real_run, self.real_argv = successor.subprocess.run, sys.argv
        self.env = os.environ.get("ORCA_WATCH_PY")
        self.opened = []
        successor.open_tab = lambda line: self.opened.append(line) or True
        successor.account_env = lambda acc: "export CLAUDE_CONFIG_DIR=/seat && "
        successor.current_account_id = lambda: "a"
        successor.PLACE_LOG = Path(self.dir) / "place.log"
        self.watch = os.path.join(self.dir, "watch.py")
        os.environ["ORCA_WATCH_PY"] = self.watch
        real = successor.subprocess.run
        successor.subprocess.run = lambda argv, *a, **k: real(argv, *a, **k) if argv[0] == sys.executable else None
        os.environ["TERM_PROGRAM"], self.term = "Apple_Terminal", os.environ.get("TERM_PROGRAM")

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(successor, k, v)
        successor.subprocess.run, sys.argv = self.real_run, self.real_argv
        for k, v in (("ORCA_WATCH_PY", self.env), ("TERM_PROGRAM", self.term)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def seats(self, rows):
        import json
        with open(self.watch, "w") as f:
            f.write(f"print({json.dumps(json.dumps(rows))})\n")

    @staticmethod
    def row(acc, five, placeable, age=60, note="room"):
        return {"account": acc, "five": five, "seven": 10, "age": age, "placeable": placeable, "note": note}

    def run_it(self, *args):
        sys.argv = ["successor.py", "--cwd", "/p", "--name", "Lane 7 · demo", "--prompt", "go", *args]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = successor.main()
        return code, out.getvalue() + err.getvalue()

    def log(self):
        import json
        if not successor.PLACE_LOG.exists():
            return []
        return [json.loads(x) for x in successor.PLACE_LOG.read_text().splitlines()]

    def test_full_account_is_refused_and_names_the_room(self):
        self.seats([self.row("a", 80, False, note="5h at 80%"), self.row("b", 10, True)])
        code, out = self.run_it()
        self.assertEqual(code, 3, out)
        self.assertIn("account a is full: 5h at 80%", out)
        self.assertIn("Accounts with room: b", out)
        self.assertEqual([e["decision"] for e in self.log()], ["refused"])
        self.assertEqual(self.opened, [])

    def test_account_with_room_starts_and_is_logged(self):
        self.seats([self.row("a", 50, True), self.row("b", 10, True)])
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertEqual([(e["decision"], e["account"], e["five"]) for e in self.log()], [("started", "a", 50)])

    def test_stale_reading_is_refused(self):
        self.seats([self.row("a", 10, False, age=3 * 3600, note="reading for a is 180 min old"), self.row("b", 10, True)])
        code, out = self.run_it("--account", "a")
        self.assertEqual(code, 3, out)
        self.assertIn("180 min old", out)

    def test_no_account_has_room_says_ask_the_person(self):
        self.seats([self.row("a", 90, False), self.row("b", 95, False)])
        code, out = self.run_it()
        self.assertEqual(code, 3)
        self.assertIn("No account has room: ask the person", out)

    def test_any_seat_overrides_and_is_logged(self):
        self.seats([self.row("a", 90, False)])
        code, out = self.run_it("--any-seat")
        self.assertEqual(code, 0, out)
        self.assertEqual([e["decision"] for e in self.log()], ["override"])

    def test_without_orca_move_it_starts_with_a_note(self):
        os.environ["ORCA_WATCH_PY"] = os.path.join(self.dir, "missing.py")
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("orca-move is not installed", out)

    def test_no_quota_readings_at_all_starts_with_a_note(self):
        self.seats([self.row("a", None, False, age=None, note="no fresh reading")])
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("orca-quota not set up", out)

    def test_dry_run_refuses_but_logs_nothing(self):
        self.seats([self.row("a", 80, False), self.row("b", 10, True)])
        code, out = self.run_it("--dry-run")
        self.assertEqual(code, 3)
        self.assertEqual(self.log(), [])


class FindWatch(unittest.TestCase):
    """watch_script() finds orca-move in the installed cache layout and in the source tree."""

    def make(self, *paths):
        import tempfile
        base = tempfile.mkdtemp()
        for p in paths:
            os.makedirs(os.path.join(base, os.path.dirname(p)), exist_ok=True)
            open(os.path.join(base, p), "w").close()
        return base

    def test_cache_layout_picks_the_newest_orca_move(self):
        tail = "skills/switch/scripts/watch.py"
        base = self.make("mkt/orca-fleet/0.5.14/scripts/successor.py", f"mkt/orca-move/0.4.1/{tail}",
                         f"mkt/orca-move/0.10.0/{tail}", f"mkt/orca-move/0.3.4/{tail}")
        found = successor.watch_script(os.path.join(base, "mkt/orca-fleet/0.5.14/scripts"))
        self.assertEqual(found, os.path.join(base, f"mkt/orca-move/0.10.0/{tail}"))

    def test_source_layout(self):
        tail = "skills/switch/scripts/watch.py"
        base = self.make("plugins/orca-fleet/scripts/successor.py", f"plugins/orca-move/{tail}")
        self.assertEqual(successor.watch_script(os.path.join(base, "plugins/orca-fleet/scripts")),
                         os.path.join(base, f"plugins/orca-move/{tail}"))

    def test_not_installed(self):
        base = self.make("mkt/orca-fleet/0.5.14/scripts/successor.py")
        self.assertIsNone(successor.watch_script(os.path.join(base, "mkt/orca-fleet/0.5.14/scripts")))


class StateEnv(unittest.TestCase):
    def test_env_goes_into_command(self):
        line = successor.command("Lane 38 #5", "p", "/p", extra_env={"ORCA_STATE_FILE": "/s/lane 38.md", "ORCA_ROLE": "lane"})
        self.assertIn("ORCA_ROLE=lane ORCA_STATE_FILE='/s/lane 38.md' command claude", line)

    def test_handover_sets_previous_session(self):
        import tempfile
        from unittest import mock
        with tempfile.NamedTemporaryFile(suffix=".md") as f, \
                mock.patch.object(successor.reporting, "this_session",
                                  return_value={"name": "Lane 38 #4 · page access", "sessionId": "abc"}):
            env = successor.state_env("Lane 38 #5 · page access", f.name, "v1", "/p")
            self.assertEqual(env["ORCA_PREVIOUS_SESSION"], "abc")
            self.assertEqual((env["ORCA_ROLE"], env["ORCA_FLEET"]), ("lane", "v1"))
            env = successor.state_env("Lane 39 · other work", f.name, None, "/p")
            self.assertNotIn("ORCA_PREVIOUS_SESSION", env)

    def test_rename_handover_counts(self):
        import session_record
        self.assertTrue(session_record.same_line("Lane 38 #4", "Lane v1 38 #5"))
        self.assertTrue(session_record.same_line("sprint 26 orchestrator", "Orchestrator v1 #27"))
        self.assertFalse(session_record.same_line("Orchestrator v1 #3", "Lane v1 40"))
        self.assertFalse(session_record.same_line("Lane 38 #4", "Lane 39"))
        self.assertFalse(session_record.same_line("Orchestrator v1 #3", "Orchestrator agentic #1"))
        self.assertFalse(session_record.same_line("sprint 26 orchestrator", "Orchestrator agentic #1"))
        self.assertFalse(session_record.same_line("Orchestrator #3", "Orchestrator agentic #1"))

    def test_main_dry_run_carries_env(self):
        import tempfile
        from unittest import mock
        with tempfile.NamedTemporaryFile(suffix=".md") as f, \
                mock.patch.object(successor.subprocess, "run") as run, \
                mock.patch.object(successor.reporting, "this_session", return_value=None), \
                mock.patch.object(successor, "seat_check", return_value=(None, "no reading", None, [])), \
                mock.patch.object(sys, "argv", ["successor.py", "--name", "Lane 40 · new work", "--prompt", "p",
                                                "--cwd", "/tmp", "--state-file", f.name, "--dry-run"]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(successor.main(), 0)
            self.assertIn(f"ORCA_STATE_FILE={f.name}", out.getvalue())
            self.assertIn("ORCA_ROLE=lane", out.getvalue())

    def test_trial_window_only_for_trial_roles(self):
        import tempfile, json as _j, session_record as srm
        from pathlib import Path as P
        with tempfile.TemporaryDirectory() as d:
            (P(d) / ".claude").mkdir()
            (P(d) / ".claude" / "orca-strator.json").write_text(_j.dumps(
                {"compactTrial": {"window": 550000, "roles": ["admiral"], "fleets": ["structure"]}}))
            self.assertEqual(srm.trial_window("Admiral #21", d), 550000)
            self.assertEqual(srm.trial_window("Orchestrator structure #5", d), 550000)
            self.assertIsNone(srm.trial_window("Orchestrator v1 #44", d))
            self.assertIsNone(srm.trial_window("Lane structure 680 #2 · state file", d, "structure"))
            line = successor.command("Admiral #21", "p", d, autocompact=srm.trial_window("Admiral #21", d))
            self.assertIn("--autocompact 550000 ", line)
            self.assertNotIn("--autocompact", successor.command("Lane 9", "p", d))

    def test_trial_line_in_and_out_with_reasons(self):
        import tempfile, json as _j, session_record as srm
        from pathlib import Path as P
        with tempfile.TemporaryDirectory() as d:
            cfg = P(d) / ".claude" / "orca-strator.json"
            cfg.parent.mkdir()
            cfg.write_text("{}")
            out = lambda n, f=None, pr="p": successor.trial_line(
                successor.command(n, pr, d, autocompact=srm.trial_window(n, d, f)), n, d, pr, f)
            self.assertEqual(out("Admiral #21"), "compaction trial: OUT (no compactTrial in the project config)")
            cfg.write_text(_j.dumps({"compactTrial": {"window": 550000, "roles": ["admiral"], "fleets": ["structure"]}}))
            self.assertEqual(out("Admiral #21"), "compaction trial: IN (--autocompact 550000)")
            self.assertEqual(out("Orchestrator structure #5", "structure"), "compaction trial: IN (--autocompact 550000)")
            self.assertEqual(out("Orchestrator v1 #44", "v1"), "compaction trial: OUT (its role or fleet is not listed in compactTrial)")
            # a prompt or name that mentions the flag never reads as IN
            self.assertTrue(out("Lane 9 #2", pr="restart with --autocompact 550000 please").startswith("compaction trial: OUT"))
            self.assertTrue(out("Orchestrator v1 #44", "v1", pr="--autocompact 550000").startswith("compaction trial: OUT"))
            # an orchestrator with no fleet, an old-style name: the reason says what to fix
            self.assertIn("pass --fleet", out("Orchestrator #5"))
            self.assertIn("rename it", out("sprint 18 orchestrator", "structure"))
            self.assertIn("a lane never takes part", out("Lane 9 #2", "structure"))
            cfg.write_text(_j.dumps({"compactTrial": {"window": "abc", "roles": ["admiral"]}}))
            self.assertEqual(out("Admiral #21"), "compaction trial: OUT (compactTrial window is not a positive number: fix the project config)")
            cfg.write_text('{"compactTrial": {"window": Infinity, "roles": ["admiral"]}}')
            self.assertTrue(out("Admiral #21").startswith("compaction trial: OUT (compactTrial window"))

    def test_trial_line_is_the_last_line_printed(self):
        import tempfile, json as _j
        from pathlib import Path as P
        with tempfile.TemporaryDirectory() as d:
            (P(d) / ".claude").mkdir()
            (P(d) / ".claude" / "orca-strator.json").write_text(_j.dumps(
                {"compactTrial": {"window": 550000, "roles": ["admiral"]}}))
            with mock.patch.object(sys, "argv", ["successor.py", "--name", "Admiral #23", "--cwd", d,
                                                "--prompt", "p", "--dry-run"]), \
                    mock.patch.object(successor, "seat_check", return_value=(None, "no readings", None, [])), \
                    mock.patch.object(successor, "reexec_newest", return_value=None), \
                    mock.patch.object(successor.subprocess, "run"), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(successor.main(), 0)
        self.assertEqual(out.getvalue().strip().splitlines()[-1], "compaction trial: IN (--autocompact 550000)")

    def test_trial_line_last_when_a_tab_opens(self):
        import tempfile, json as _j
        from pathlib import Path as P
        with tempfile.TemporaryDirectory() as d:
            (P(d) / ".claude").mkdir()
            (P(d) / ".claude" / "orca-strator.json").write_text(_j.dumps({"compactTrial": {"window": 550000, "roles": ["admiral"]}}))
            with mock.patch.object(sys, "argv", ["successor.py", "--name", "Admiral #23", "--cwd", d, "--prompt", "p"]), \
                    mock.patch.dict(os.environ, {"TERM_PROGRAM": "Apple_Terminal"}), \
                    mock.patch.object(successor, "seat_check", return_value=(True, "room", None, [])), \
                    mock.patch.object(successor, "reexec_newest", return_value=None), \
                    mock.patch.object(successor, "open_tab", return_value=True), \
                    mock.patch.object(successor, "log_place"), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(successor.main(), 0)
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(lines, ["Opened a new Terminal window for Admiral #23.", "compaction trial: IN (--autocompact 550000)"])

    def test_no_state_file_no_env(self):
        self.assertEqual(successor.state_env("some chat", None, None, "/nonexistent"), {})



class NewestCopy(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "cache" / "orca-fleet"
        for v in ("0.5.9", "0.5.11", "0.5.21", "0.5.22", "0.5.40", "notes"):
            (self.root / v / "scripts").mkdir(parents=True)
            for f in ("successor.py", "names.py", "reporting.py", "session_record.py"):
                (self.root / v / "scripts" / f).write_text("# stub\n")
        (self.root / "0.5.40" / ".orphaned_at").write_text("1")  # orphaned by the cache: skipped
        (self.root / "0.5.30" / "scripts").mkdir(parents=True)  # half-written: skipped
        (self.root / "0.5.30" / "scripts" / "successor.py").write_text("")
        (self.root / "0.5.31" / "scripts").mkdir(parents=True)  # missing a module: skipped
        for f in ("successor.py", "reporting.py", "session_record.py"):
            (self.root / "0.5.31" / "scripts" / f).write_text("# stub\n")

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, v):
        return str(self.root / v / "scripts" / "successor.py")

    def test_newest_is_picked_by_number_not_text(self):
        self.assertEqual(str(successor.newest_successor(self.path("0.5.11"))), self.path("0.5.22"))
        self.assertEqual(str(successor.newest_successor(self.path("0.5.9"))), self.path("0.5.22"))
        self.assertIsNone(successor.newest_successor(self.path("0.5.22")))

    def test_source_checkout_never_reexecs(self):
        self.assertIsNone(successor.newest_successor(self.path("notes")))
        self.assertIsNone(successor.newest_successor(os.path.abspath(successor.__file__)))

    def test_reexec_runs_newest_once_with_same_args(self):
        calls, env = [], {}
        argv = ["successor.py", "--name", "Admiral #22", "--dry-run"]
        with contextlib.redirect_stderr(io.StringIO()) as err, \
                mock.patch.object(successor, "log_place") as logp:
            got = successor.reexec_newest(argv, env, lambda exe, args: calls.append(args), here=self.path("0.5.11"))
        self.assertEqual(str(got), self.path("0.5.22"))
        self.assertEqual(calls[0][1:], ["-I", self.path("0.5.22"), "--name", "Admiral #22", "--dry-run"])
        self.assertEqual(env[successor.REEXEC_ENV], self.path("0.5.11"))
        self.assertIn("newer installed copy", err.getvalue())
        logp.assert_not_called()  # --dry-run writes no log line
        calls.clear()
        self.assertIsNone(successor.reexec_newest(argv, env, lambda exe, args: calls.append(args), here=self.path("0.5.11")))
        self.assertEqual(calls, [])  # the guard stops a second hop

    def test_main_switches_before_anything_else(self):
        calls = []
        with mock.patch.object(successor, "reexec_newest", side_effect=lambda: calls.append("reexec") or None), \
                mock.patch.object(successor, "watch_script", side_effect=lambda: calls.append("seats") or None), \
                mock.patch.object(sys, "argv", ["successor.py", "--seats"]), contextlib.redirect_stderr(io.StringIO()):
            successor.main()
        self.assertEqual(calls[:2], ["reexec", "seats"])

    def test_read_only_calls_write_no_log(self):
        for flag in ("--seats", "--help"):
            with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(successor, "log_place") as logp:
                successor.reexec_newest(["successor.py", flag], {}, lambda *a: None, here=self.path("0.5.21"))
            logp.assert_not_called()

    def test_reexec_logs_when_not_dry_run(self):
        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(successor, "log_place") as logp:
            successor.reexec_newest(["successor.py", "--name", "X #2"], {}, lambda *a: None, here=self.path("0.5.21"))
        self.assertEqual(logp.call_args[0][0]["event"], "reexec")


class AccountLabels(unittest.TestCase):
    """--account takes an id or its label; the id stays what the command uses."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        for k in ("one", "two"):
            os.mkdir(os.path.join(self.tmp, k))
        reg = os.path.join(self.tmp, "accounts.json")
        with open(reg, "w") as f:
            json.dump({"accounts": {"one": {"configDir": os.path.join(self.tmp, "one"), "label": "Alpha"},
                                    "two": {"configDir": os.path.join(self.tmp, "two"), "twinOf": "one"}}}, f)
        cfg = os.path.join(self.tmp, "config.yaml")
        with open(cfg, "w") as f:
            f.write(f"accounts_file: {reg}\n")
        self.saved = successor.CONFIG
        successor.CONFIG = Path(cfg)

    def tearDown(self):
        successor.CONFIG = self.saved

    def test_label_resolves_and_id_still_works(self):
        self.assertEqual(successor.resolve_account("alpha"), "one")
        self.assertEqual(successor.resolve_account("one"), "one")
        self.assertEqual(successor.resolve_account("two"), "two")
        self.assertEqual(successor.resolve_account("nobody"), "nobody")
        self.assertIn(os.path.join(self.tmp, "one"), successor.account_env(successor.resolve_account("Alpha")))


if __name__ == "__main__":
    unittest.main()

