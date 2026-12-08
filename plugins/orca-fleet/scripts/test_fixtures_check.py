#!/usr/bin/env python3
"""Tests for fixtures_check.py."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fixtures_check as fc  # noqa: E402

FIX = {"pilot-session": {"records": ["a1b2c3 (case A)", "d4e5f6 (case B)"], "ready": ["x"],
                         "oneWay": ["freeze", "publish", "status past sign-off"]},
       "old-demo": ["a1b2c3 (case A)"]}


class Check(unittest.TestCase):
    def test_one_way_on_a_fixture_stops(self):
        hits = fc.check(FIX, "a1b2c3", "Freeze the appraisal on case A")
        self.assertEqual([h[0] for h in hits], ["pilot-session"])
        self.assertTrue(fc.check(FIX, "d4e5f6", "publish the deck"))

    def test_email_and_delete_always_count(self):
        self.assertEqual({h[0] for h in fc.check(FIX, "a1b2c3", "delete the test rows")}, {"pilot-session", "old-demo"})

    def test_two_way_or_other_record_passes(self):
        self.assertEqual(fc.check(FIX, "a1b2c3", "edit the notes field"), [])
        self.assertEqual(fc.check(FIX, "ffff00", "freeze it"), [])

    def test_short_id_prefix(self):
        self.assertTrue(fc.check(FIX, "a1b2c3d4-full-uuid", "freeze"))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, ".claude").mkdir()
            Path(d, ".claude", "orca-strator.json").write_text(json.dumps({"fixtures": FIX}))
            self.assertEqual(fc.main(["--record", "a1b2c3", "--action", "freeze", "--project", d]), 1)
            self.assertEqual(fc.main(["--record", "a1b2c3", "--action", "rename", "--project", d]), 0)
            self.assertEqual(fc.main(["--record", "x", "--action", "y", "--project", "/"]), 2)


if __name__ == "__main__":
    unittest.main()
