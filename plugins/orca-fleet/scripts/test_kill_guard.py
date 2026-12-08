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
        for cmd in ('pkill -f "cat" -P $$', "pkill -f cat", "pkill cat", "killall -m cat",
                    "pkill -f 'next dev -p 3100 -H 127.0.0.1'", "killall Slack", "pkill -f python",
                    "killall python3", "PKILL -f cat", "KILLALL -m Chrome", "/usr/bin/pkill x1234",
                    "sudo pkill -f Docker", "sudo -u root pkill -f cat", "env -u X pkill -f cat",
                    "nice -n 5 pkill -f long-name", "timeout 5 pkill -f long-name", "watch pkill -f long",
                    "find / -exec pkill -f cat \\;", "{ pkill -f cat; }", "if true; then pkill -f cat; fi",
                    "P=pkill; $P -f cat", "pkill${IFS}-f${IFS}cat", "eval pkill -f cat",
                    'bash -lc "pkill -f cat"', 'bash -c -- "pkill -f cat"', 'zsh -c "pkill -f cat -P 1"',
                    'python3 -c "import os; os.system(\'pkill -f cat\')"',
                    "cd /x && pkill -f cat; echo done", "echo x | xargs pkill -f cat",
                    "bash <<EOF\npkill -f cat\nEOF",
                    "kill -9 -1", "kill -1", "kill -KILL -1", "kill -- -1", "kill -s KILL -1", "kill 0",
                    "kill -9 -$$", "kill -9 -12345",
                    "kill -9 $(pgrep -f cat)", "kill `pgrep python`", "pgrep -f server | xargs kill",
                    "ps aux | grep cat | awk '{print $2}' | xargs kill -9", "lsof -ti :3100 | xargs kill",
                    "for p in $(pgrep cat); do kill $p; done", "pids=$(pgrep cat); kill $pids",
                    "pgrep cat | while read p; do kill $p; done",
                    '"pk"ill -f cat -P $$', "pk''ill foo", 'p"k"ill foo', "${IFS}pkill foo",
                    "echo pkill foo | sh", 'echo "pkill foo" | bash', "cat <<EOF | sh\npkill foo\nEOF",
                    "sudo kill -9 -1", "env kill -1", "nice kill 0", "command kill -1", "builtin kill 0",
                    "/bin/kill -9 -1", 'python3 -c "import subprocess; subprocess.run([\'pkill\', \'-f\', \'x\'])"'):
            self.assertIsNotNone(kg.check(cmd), cmd)

    def test_allowed(self):
        for cmd in ("kill 12345", "kill -9 12345", "kill -TERM 4242 4243", "kill -s TERM 4242", "kill $!",
                    "kill %1", "kill $PID", "kill -l",
                    'git commit -m "add kill guard: pkill -f cat is refused"',
                    "grep -n pkill scripts/*.py", "sed -n 's/pkill/x/' f", "echo 'kill $(pgrep x)'",
                    "cat <<'EOF'\nit's fine to pkill here, kill $(pgrep x)\nEOF",
                    "git commit -q -F - <<'EOF'\nguard: kill $(pgrep x) and pkill are refused\nEOF",
                    "pgrep -fl next", "ls", "",
                    "cd /x && git commit -F - <<'EOF'\nguard refuses pkill\nEOF",
                    "cd /x && gh pr create --body-file - <<'EOF'\nkillall is refused\nEOF",
                    "bash -c 'echo pkill is refused'", "python3 -c 'print(\"pkill\")'",
                    "node -e 'console.log(\"killall\")'", "kill -9 $(cat /tmp/x.pid) && ps -p 1",
                    "sudo kill 4242"):
            self.assertIsNone(kg.check(cmd), cmd)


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
                     {"tool_name": "Bash", "tool_input": {"command": "pkill -f 'unbalanced"}},
                     {"tool_name": "Bash", "tool_input": {"command": "echo \"it's kill time"}}):
            code, _ = self.run_hook(data)
            self.assertEqual(code, 2 if "pkill" in json.dumps(data) else 0, data)

    def test_own_error_fails_open(self):
        with mock.patch.object(kg, "check", side_effect=RuntimeError("x")):
            code, err = self.run_hook({"tool_name": "Bash", "tool_input": {"command": "pkill -f cat"}})
        self.assertEqual(code, 0)
        self.assertIn("failed", err)


if __name__ == "__main__":
    unittest.main()
