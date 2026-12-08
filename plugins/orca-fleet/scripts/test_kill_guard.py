#!/usr/bin/env python3
"""Tests for kill_guard.py."""
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kill_guard as kg  # noqa: E402


class Check(unittest.TestCase):
    def test_refused(self):
        for cmd in ('pkill -f "cat" -P $$',
                    "pkill -f cat",
                    "pkill cat",
                    "killall -m cat",
                    "pkill -f Applications",
                    "pkill -f node",
                    "pkill -f claude",
                    "pkill -9 -f Chrome",
                    "killall Slack",
                    "pkill -f 'next dev' -9",
                    "pkill",
                    "sudo pkill -f Docker",
                    "cd /x && pkill -f cat; echo done",
                    'bash -c "pkill -f cat -P 1"',
                    "kill -9 $(pgrep -f cat)",
                    "kill `pgrep python`",
                    "pgrep -f server | xargs kill",
                    "ps aux | grep cat | awk '{print $2}' | xargs kill -9",
                    "echo x | xargs pkill -f cat"):
            self.assertIsNotNone(kg.check(cmd), cmd)

    def test_allowed(self):
        for cmd in ("kill 12345",
                    "kill -9 12345",
                    "kill -TERM 4242 4243",
                    "kill $!",
                    "kill %1",
                    "kill $PID",
                    'pkill -f "next dev -p 3100 -H 127.0.0.1"',
                    "pkill -HUP -f 'my-unique-worker --port 9911'",
                    'git commit -m "add kill guard: pkill -f cat is refused"',
                    "grep -n pkill scripts/*.py",
                    "ls",
                    ""):
            self.assertIsNone(kg.check(cmd), cmd)

    def test_option_value_is_not_a_pattern(self):
        self.assertIsNone(kg.check("pkill -P 4242 -f 'my-unique-worker --port 9911'"))
        self.assertIn("after the pattern", kg.check("pkill -f 'my-unique-worker' -P 4242"))


class Hook(unittest.TestCase):
    def run_hook(self, data):
        err = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(data))), mock.patch.object(sys, "stderr", err):
            return kg.main(), err.getvalue()

    def test_blocks_with_exit_2(self):
        code, err = self.run_hook({"tool_name": "Bash", "tool_input": {"command": 'pkill -f "cat" -P $$'}})
        self.assertEqual(code, 2)
        self.assertIn("TaskStop", err)

    def test_lets_others_through(self):
        for data in ({"tool_name": "Bash", "tool_input": {"command": "kill 4242"}},
                     {"tool_name": "TaskStop", "tool_input": {"task_id": "b1"}},
                     {"tool_name": "Bash", "tool_input": {"command": "pkill -f 'unbalanced"}}):
            code, _ = self.run_hook(data)
            self.assertEqual(code, 2 if "unbalanced" in json.dumps(data) else 0, data)

    def test_own_error_fails_open(self):
        with mock.patch.object(kg, "check", side_effect=RuntimeError("x")):
            code, err = self.run_hook({"tool_name": "Bash", "tool_input": {"command": "pkill -f cat"}})
        self.assertEqual(code, 0)
        self.assertIn("failed", err)


if __name__ == "__main__":
    unittest.main()
