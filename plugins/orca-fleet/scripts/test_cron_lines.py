#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cron_lines as cl  # noqa: E402


class Schedule(unittest.TestCase):
    def test_minute_field_is_hourly(self):
        self.assertEqual(cl.schedule("13,43"), "13,43 * * * *")
        self.assertEqual(cl.schedule("4"), "4 * * * *")

    def test_full_cron_kept(self):
        self.assertEqual(cl.schedule("27 */2 * * *"), "27 */2 * * *")

    def test_absent(self):
        self.assertIsNone(cl.schedule(None))
        self.assertIsNone(cl.schedule(""))

    def test_bad(self):
        for v in ["27 */2 * *", "every hour", "1; rm"]:
            with self.assertRaises(ValueError):
                cl.schedule(v)


class Orchestrator(unittest.TestCase):
    def test_old_shape_keeps_both(self):
        rows = cl.orchestrator_crons({"crons": {"status": "13,43", "nudge": "4,19"}})
        self.assertEqual(rows, [("status", "13,43 * * * *", "/orca-fleet:conduct status"),
                                ("nudge", "4,19 * * * *", "/orca-fleet:conduct nudge")])

    def test_new_shape_no_nudge(self):
        rows = cl.orchestrator_crons({"crons": {"status": "27 */2 * * *"}})
        self.assertEqual(rows, [("status", "27 */2 * * *", "/orca-fleet:conduct status")])

    def test_no_config_defaults_status_only(self):
        self.assertEqual(cl.orchestrator_crons({}),
                         [("status", "13,43 * * * *", "/orca-fleet:conduct status")])

    def test_fleet_overlay_and_null_nudge(self):
        cfg = {"crons": {"status": "13", "nudge": "4"},
               "fleets": {"a": {"crons": {"status": "16 */2 * * *", "nudge": None}},
                          "b": {"crons": {"status": "20"}}}}
        self.assertEqual(cl.orchestrator_crons(cfg, "a"),
                         [("status", "16 */2 * * *", "/orca-fleet:conduct status --fleet a")])
        self.assertEqual(cl.orchestrator_crons(cfg, "b"),
                         [("status", "20 * * * *", "/orca-fleet:conduct status --fleet b"),
                          ("nudge", "4 * * * *", "/orca-fleet:conduct nudge --fleet b")])

    def test_unknown_fleet(self):
        with self.assertRaises(KeyError):
            cl.orchestrator_crons({"fleets": {"a": {}}}, "zz")


class Admiral(unittest.TestCase):
    def test_minute_and_full(self):
        self.assertEqual(cl.admiral_crons({}), [("rollup", "28 * * * *", "/orca-fleet:admiral rollup")])
        self.assertEqual(cl.admiral_crons({"admiral": {"crons": {"rollup": "28 */2 * * *"}}}),
                         [("rollup", "28 */2 * * *", "/orca-fleet:admiral rollup")])


class Cli(unittest.TestCase):
    def test_cli_json_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-I", str(HERE / "cron_lines.py"), "admiral", "--root", d],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            (Path(d) / ".claude").mkdir()
            (Path(d) / ".claude" / "orca-strator.json").write_text(json.dumps(
                {"fleets": {"x": {"crons": {"status": "7 */2 * * *"}}}}))
            r = subprocess.run([sys.executable, "-I", str(HERE / "cron_lines.py"), "orchestrator",
                                "--fleet", "x", "--root", d, "--json"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout),
                             [{"name": "status", "cron": "7 */2 * * *",
                               "prompt": "/orca-fleet:conduct status --fleet x"}])


if __name__ == "__main__":
    unittest.main()
