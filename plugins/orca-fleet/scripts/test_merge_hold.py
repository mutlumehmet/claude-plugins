#!/usr/bin/env python3
"""Tests for merge_hold.py (the merge hold hook) and the fleets.py lock parts it relies on (job locks,
passes, seat moves). Run: python3 -I plugins/orca-fleet/scripts/test_merge_hold.py"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "merge_hold.py")
FLEETS = os.path.join(HERE, "fleets.py")
REPO = "example/app"


class Base(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.mkdtemp()
        self.records = tempfile.mkdtemp()
        self.project = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.project, ".claude"))
        with open(os.path.join(self.project, ".claude", "orca-strator.json"), "w") as f:
            json.dump({"repo": REPO}, f)

    def env(self, session=None, name=None):
        e = dict(os.environ, ORCA_FLEETS_DIR=self.store, ORCA_RECORDS_DIR=self.records)
        for k in ("ORCA_FLEETS_TEST_SESSION", "ORCA_FLEETS_TEST_NAME"):
            e.pop(k, None)
        if session:
            e["ORCA_FLEETS_TEST_SESSION"] = session
        if name:
            e["ORCA_FLEETS_TEST_NAME"] = name
        return e

    def fleets(self, *args, session="s1", name=None, project=None):
        r = subprocess.run([sys.executable, "-I", FLEETS, "--project", project or self.project, *args],
                           capture_output=True, text=True, env=self.env(session, name), timeout=20)
        return r.returncode, (r.stdout + r.stderr).strip()

    def hook(self, command, session="s9", name="Lane Z", tool="Bash"):
        payload = {"tool_name": tool, "tool_input": {"command": command}, "session_id": session, "cwd": self.project}
        r = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env(None, name), timeout=20)
        return r.returncode, r.stderr

    def lock_file(self):
        dirs = [d for d in os.listdir(self.store) if os.path.isfile(os.path.join(self.store, d, "merge.lock"))]
        return os.path.join(self.store, dirs[0], "merge.lock")

    def seat_copy(self, new, old):
        with open(os.path.join(self.records, f"{new}.json"), "w") as f:
            json.dump({"sessionId": new, "copiedFrom": old}, f)


class Hook(Base):
    def test_no_lock_lets_every_merge_through(self):
        self.assertEqual(self.hook("gh pr merge 12")[0], 0)

    def test_holder_passes_other_refused_with_the_way_out(self):
        self.fleets("lock", "take", "--by", "Lane A", "--pr", "12", session="sa")
        self.assertEqual(self.hook("gh pr merge 12 --squash", session="sa")[0], 0)
        code, err = self.hook("gh pr merge 12 --squash", session="sb")
        self.assertEqual(code, 2)
        self.assertIn("held by Lane A", err)
        self.assertIn("for #12", err)
        self.assertIn("min left", err)
        self.assertIn("lock pass --pr 12", err)
        self.assertIn(self.project, err)  # the lock's own project, for the pass

    def test_expired_lock_never_blocks(self):
        self.fleets("lock", "take", "--by", "Lane A", "--ttl", "0", session="sa")
        self.assertEqual(self.hook("gh pr merge 12", session="sb")[0], 0)

    def test_job_lock_refuses_every_session_even_one_named_like_it(self):
        self.assertEqual(self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold", session="sa")[0], 0)
        for sess, name in (("sa", "Lane A"), ("sb", "Demo hold"), ("admiral", "Admiral #1")):
            code, err = self.hook("gh pr merge 12", session=sess, name=name)
            self.assertEqual(code, 2, (sess, name))
            self.assertIn("job demo-hold", err)

    def test_lock_for_another_repo_is_ignored_only_when_the_command_names_the_repo(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        self.assertEqual(self.hook("gh pr merge 5 --repo other/tool")[0], 0)
        self.assertEqual(self.hook("gh pr merge https://github.com/other/tool/pull/5")[0], 0)
        self.assertEqual(self.hook(f"gh pr merge 5 --repo {REPO}")[0], 2)
        self.assertEqual(self.hook("gh pr merge 5")[0], 2)  # repo not named: unknown, blocks
        self.assertEqual(self.hook("cd ../tool && gh pr merge 5 --repo other/tool")[0], 2)
        self.assertEqual(self.hook("GH_REPO=other/tool gh pr merge 5 --repo other/tool")[0], 2)
        self.assertEqual(self.hook("gh pr merge --repo=github.com/Other/Tool.git 5")[0], 0)
        self.assertEqual(self.hook("gh pr merge -R EXAMPLE/APP 5")[0], 2)

    def test_lock_with_no_repo_blocks_every_repo(self):
        bare = tempfile.mkdtemp()
        self.fleets("lock", "take", "--by", "Lane A", session="sa", project=bare)
        self.assertEqual(self.hook("gh pr merge 5 --repo other/tool", session="sb")[0], 2)

    def test_pass_opens_exactly_one_pr_once(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        self.assertEqual(self.fleets("lock", "pass", "--pr", "12", "--by", "Lane A")[0], 2)  # no words
        self.assertEqual(self.fleets("lock", "pass", "--pr", "12", "--words", "  ", "--by", "Lane A")[0], 2)
        code, out = self.fleets("lock", "pass", "--pr", "12", "--words", "yes merge 12 now", "--by", "Lane A")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hook("gh pr merge 13 --repo example/app")[0], 2)  # another PR
        self.assertEqual(self.hook("gh pr merge 12")[0], 2)  # repo unknown: a pass never opens it
        code, err = self.hook("gh pr merge 12")
        self.assertIn("add --repo", err)
        self.assertEqual(self.hook("gh pr merge 12 --repo example/app")[0], 0)
        self.assertEqual(self.hook("gh pr merge 12 --repo example/app")[0], 2)  # spent
        log = os.path.join(os.path.dirname(self.lock_file()), "passes.log")
        with open(log) as f:
            events = [json.loads(x) for x in f]
        self.assertEqual([e["event"] for e in events], ["created", "used"])
        self.assertEqual(events[0]["words"], "yes merge 12 now")
        self.assertIn("used", self.fleets("lock", "passes")[1])

    def test_every_command_form_is_refused(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        forms = [
            "gh pr merge 12",
            "gh pr merge 12 --auto --squash",
            "gh api -X PUT repos/example/app/pulls/12/merge",
            "gh api --method PUT /repos/example/app/pulls/12/merge",
            "gh api -XPUT repos/example/app/pulls/12/merge",
            "gh api --method=PUT https://api.github.com/repos/example/app/pulls/12/merge",
            "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
            "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {}) { clientMutationId } }'",
            "gh api graphql -f query='mutation { enqueuePullRequest(input: {}) { clientMutationId } }'",
            'bash -c "gh pr merge 12"',
            "sh -lc 'gh pr merge 12'",
            'eval "gh pr merge 12"',
            "timeout 300 gh pr merge 12",
            "env FOO=1 gh pr merge 12",
            "sudo gh pr merge 12",
            "/opt/homebrew/bin/gh pr merge 12",
            "echo 12 | xargs gh pr merge",
            "bash <<EOF\ngh pr merge 12\nEOF",
            "python3 -c \"import os; os.system('gh pr merge 12')\"",
            "echo 'gh pr merge 12' | sh",
            "git fetch && gh pr merge 12 --squash --delete-branch --match-head-commit abc123",
        ]
        for f in forms:
            self.assertEqual(self.hook(f)[0], 2, f)

    def test_unreadable_targets_fail_closed(self):
        """Validator run on the diff: placeholders, variables, backticks, a URL against --repo (S9-1713)."""
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        for c in ("gh api -X PUT 'repos/{owner}/{repo}/pulls/5/merge'",
                  "gh api -X PUT repos/:owner/:repo/pulls/5/merge",
                  "gh api -X PUT repos/$O/app/pulls/5/merge",
                  "R=other; gh pr merge 5 --repo $R/tool",
                  'gh pr merge 5 --repo "${OWNER}/tool"',
                  "echo `gh pr merge 5 --repo example/app`",
                  "Q='mutation{mergePullRequest(input:{})}'; gh api graphql -f query=\"$Q\"",
                  'gh api graphql -f query="$(cat q.graphql)"',
                  "gh pr merge --repo other/tool https://github.com/example/app/pull/5",
                  'Q=$(cat m.graphql); gh api graphql -f query="${Q}"',
                  'gh api graphql -F query="${QUERY}" -F id=PR_x',
                  'echo "it\'s `gh pr merge 5 --repo example/app`"'):
            self.assertEqual(self.hook(c)[0], 2, c)
        self.assertEqual(self.hook("gh pr merge --repo example/app https://github.com/example/app/pull/5")[0], 2)
        self.assertEqual(self.hook("gh pr merge --repo other/tool https://github.com/other/tool/pull/5")[0], 0)

    def test_a_pass_opens_only_its_own_projects_lock(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        other = tempfile.mkdtemp()
        self.fleets("lock", "take", "--by", "Lane A", session="sa", project=other)
        self.fleets("lock", "pass", "--pr", "5", "--repo", "example/app", "--words", "yes 5", "--by", "Lane A",
                    project=other)
        self.assertEqual(self.hook("gh pr merge 5 --repo example/app")[0], 2)  # the job lock has no pass
        self.fleets("lock", "pass", "--pr", "5", "--words", "yes 5", "--by", "Lane A")
        self.assertEqual(self.hook("gh pr merge 5 --repo example/app")[0], 0)  # both projects passed
        self.assertEqual(self.hook("gh pr merge 5 --repo example/app")[0], 2)  # both spent

    def test_one_pass_one_merge_even_twice_in_one_command(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        self.fleets("lock", "pass", "--pr", "5", "--words", "yes 5", "--by", "Lane A")
        code, err = self.hook("gh pr merge 5 --repo example/app && gh pr merge 5 --repo example/app --auto")
        self.assertEqual(code, 2, err)
        self.assertIn("same PR twice", err)
        self.assertEqual(self.hook("gh pr merge 5 --repo example/app")[0], 0)  # the pass was not spent by it

    def test_validator_sweep_forms_block(self):
        """Sweep on 0483c0b (S9-1713): variables, here-strings, process substitution, eval, wrappers."""
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        for c in ('gh api -XPUT "repos/example/app/pulls/$N/merge"',
                  'gh api -XPUT "repos/example/app/pulls/${N}/merge"',
                  'gh api -X "$M" repos/example/app/pulls/5/merge',
                  'P=repos/example/app/pulls/5/merge; gh api -X PUT "$P"',
                  "gh api https://api.github.com/graphql -f query=@/no/such/q.graphql",
                  "gh api /graphql -f query='mutation{mergePullRequest(input:{}){clientMutationId}}'",
                  'a=(pr merge 5); gh "${a[@]}"',
                  'c="pr merge"; gh $c 5',
                  'f(){ gh "$@"; }; f pr merge 5',
                  "gh pr $'merge' 5",
                  "bash <<< 'gh pr merge 5'",
                  'sh <<<"gh pr merge 5"',
                  "bash <(echo 'gh pr merge 5')",
                  "source <(echo 'gh pr merge 5')",
                  'eval "$(echo gh pr merge 5)"',
                  "eval $(printf 'gh pr merge %s' 5)",
                  "arch -arm64 gh pr merge 5",
                  "parallel gh pr merge ::: 5",
                  "flock /tmp/x gh pr merge 5",
                  "script -q /dev/null gh pr merge 5"):
            self.assertEqual(self.hook(c)[0], 2, c)
        self.assertEqual(self.hook("gh api graphql -F owner=\"$OWNER\" -f query='query($owner:String!){repository(owner:$owner,name:\"x\"){id}}'")[0], 0)

    def test_ordinary_reads_with_dollars_backticks_or_names_still_run(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        for c in ("gh api graphql -f query='query($n:String!){repository(owner:\"a\",name:$n){id}}' -F n=app",
                  "git commit -m 'docs: run `gh pr merge 5` after review'",
                  "gh pr view 5; grep -rn mergePullRequest src/"):
            self.assertEqual(self.hook(c)[0], 0, c)

    def test_graphql_from_a_file(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        q = os.path.join(self.project, "m.graphql")
        with open(q, "w") as f:
            f.write("mutation { mergePullRequest(input: {}) { clientMutationId } }")
        self.assertEqual(self.hook(f"gh api graphql -F query=@{q}")[0], 2)
        with open(q, "w") as f:
            f.write("query { viewer { login } }")
        self.assertEqual(self.hook(f"gh api graphql -F query=@{q}")[0], 0)
        self.assertEqual(self.hook("gh api graphql -F query=@/no/such/file")[0], 2)  # unreadable: blocks

    def test_not_merges_pass_while_held(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        for c in ("gh pr view 12", "gh pr checks 12", "gh api repos/example/app/pulls/12/merge",
                  'git commit -m "gh pr merge 12"', "echo gh pr merge 12", "grep 'gh pr merge' notes.md",
                  "cat <<EOF\ngh pr merge 12\nEOF", "gh pr merge 12 --disable-auto", "ls"):
            self.assertEqual(self.hook(c)[0], 0, c)

    def test_seat_moved_session_passes_its_own_lock(self):
        self.fleets("lock", "take", "--by", "Lane A", session="old")
        self.seat_copy("new", "old")
        self.assertEqual(self.hook("gh pr merge 12", session="new")[0], 0)
        self.assertEqual(self.hook("gh pr merge 12", session="other")[0], 2)

    def test_old_sessionless_lock_passes_by_name(self):
        path_dir = tempfile.mkdtemp(dir=self.store)
        with open(os.path.join(path_dir, "merge.lock"), "w") as f:
            json.dump({"by": "Lane A", "session": None, "expiresAt": int(time.time()) + 600}, f)
        self.assertEqual(self.hook("gh pr merge 12", name="Lane A")[0], 0)
        self.assertEqual(self.hook("gh pr merge 12", name="Lane B")[0], 2)

    def test_malformed_lock_and_other_tools_are_ignored(self):
        d = tempfile.mkdtemp(dir=self.store)
        with open(os.path.join(d, "merge.lock"), "w") as f:
            f.write("{not json")
        self.assertEqual(self.hook("gh pr merge 12")[0], 0)
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        self.assertEqual(self.hook("gh pr merge 12", tool="Read")[0], 0)

    def test_an_internal_error_lets_the_command_through(self):
        r = subprocess.run([sys.executable, "-I", HOOK], input="{not json", capture_output=True, text=True,
                           env=self.env(), timeout=20)
        self.assertEqual(r.returncode, 0)
        self.assertIn("failed", r.stderr)


class Locks(Base):
    def test_show_keeps_its_first_line_and_adds_job_and_repo_on_line_two(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold", "--ttl", "60")
        lines = self.fleets("lock", "show")[1].splitlines()
        self.assertRegex(lines[0], r"^Held by Demo hold, \d+ min left\.$")
        self.assertEqual(lines[1], f"Job: demo-hold. Repo: {REPO}.")

    def test_job_lock_records_no_session_and_only_its_job_takes_or_frees_it(self):
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold", session="sa")
        with open(self.lock_file()) as f:
            held = json.load(f)
        self.assertIsNone(held["session"])
        self.assertEqual(held["job"], "demo-hold")
        self.assertEqual(held["repo"], REPO)
        self.assertEqual(self.fleets("lock", "take", "--by", "Demo hold", session="sa")[0], 1)  # same name, no job
        self.assertEqual(self.fleets("lock", "take", "--job", "other", "--by", "Demo hold")[0], 1)
        self.assertEqual(self.fleets("lock", "release", "--by", "Demo hold", session="sa")[0], 1)
        self.assertEqual(self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")[0], 0)  # renews
        self.assertEqual(self.fleets("lock", "release", "--job", "demo-hold", "--by", "Demo hold")[0], 0)
        self.assertEqual(self.fleets("lock", "show")[1], "Free.")

    def test_same_name_from_another_session_cannot_overwrite(self):
        self.fleets("lock", "take", "--by", "Lane A", session="sa")
        self.assertEqual(self.fleets("lock", "take", "--by", "Lane A", session="sb")[0], 1)
        self.assertEqual(self.fleets("lock", "take", "--job", "demo-hold", "--by", "Lane A")[0], 1)

    def test_seat_moved_session_retakes_and_releases_its_lock(self):
        self.fleets("lock", "take", "--by", "Lane A", session="old")
        self.seat_copy("new", "old")
        self.assertEqual(self.fleets("lock", "take", "--by", "Lane A", session="new")[0], 0)
        self.assertEqual(self.fleets("lock", "release", "--by", "Lane A", session="new")[0], 0)

    def test_break_refuses_a_live_job_lock(self):
        self.fleets("register", "admiral", session="adm")
        self.fleets("lock", "take", "--job", "demo-hold", "--by", "Demo hold")
        code, out = self.fleets("lock", "break", "--by", "Admiral", session="adm")
        self.assertEqual(code, 1)
        self.assertIn("never broken", out)
        self.fleets("lock", "take", "--by", "Lane A", "--ttl", "0", session="sa")  # job lock still held
        self.assertIn("Job: demo-hold", self.fleets("lock", "show")[1])

    def test_break_still_frees_a_session_lock(self):
        self.fleets("register", "admiral", session="adm")
        self.fleets("lock", "take", "--by", "Lane A", session="sa")
        self.assertEqual(self.fleets("lock", "break", "--by", "Admiral", session="adm")[0], 0)

    def test_lock_take_help_lists_job(self):
        r = subprocess.run([sys.executable, "-I", FLEETS, "lock", "take", "--help"], capture_output=True, text=True,
                           env=self.env(), timeout=20)
        self.assertIn("--job", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
