#!/usr/bin/env python3
"""Tests for ledger_check.py. Run: python3 -I plugins/orca-fleet/scripts/test_ledger_check.py"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger_check  # noqa: E402

LEGACY = """# Ledger

## Old rows

| Merged | PR | What changes | Verdict |
|---|---|---|---|
| 1 Dec | #10 | Button colour | PASS on staging |
"""

NEW_HEADER = """
## Rows

| PR | Merged | What to check, where | Source | Compared | Checked by | Result |
|---|---|---|---|---|---|---|
"""


def ledger(*rows, legacy=True):
    return (LEGACY if legacy else "# Ledger\n") + NEW_HEADER + "".join(r + "\n" for r in rows)


GOOD = "| #11 | 7 Dec | Sheet header | design/sheet-v1.html | shots/11-src.png vs shots/11-live.png | Checker A | pass |"


class Check(unittest.TestCase):
    def test_good_row_passes_and_legacy_is_counted(self):
        code, out = ledger_check.run_check(ledger(GOOD))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["passes_checked"], 1)
        self.assertEqual(out["legacy_passes"], 1)

    def test_blank_source_fails(self):
        code, out = ledger_check.run_check(ledger("| #12 | 7 Dec | x |  | a vs b | C | pass |"))
        self.assertEqual(code, 1)
        self.assertIn("Source is blank", out["problems"][0]["problem"])

    def test_placeholder_source_fails(self):
        code, _ = ledger_check.run_check(ledger("| #12 | 7 Dec | x | <design> | a vs b | C | PASS |"))
        self.assertEqual(code, 1)

    def test_pr_body_source_fails(self):
        for src in ("PR body", "the PR description", "#2051", "PR #2051", "pull request text", "see PR",
                    "see PR #12", "the pull request", "per the PR", "PR 12 description",
                    "https://github.com/o/r/pull/12", "row text", "expected result in the row"):
            code, out = ledger_check.run_check(ledger(f"| #12 | 7 Dec | x | {src} | a vs b | C | pass |"))
            self.assertEqual(code, 1, src)
            self.assertIn("pull request or the row", out["problems"][0]["problem"], src)

    def test_source_mentioning_the_pr_at_all_fails(self):
        for src in ("the person's words, chat 7 Dec 09:12 (also see PR #12)", "the PR's description",
                    "what the PR says", "PR #12 summary section", "PR checklist", "PR #12 test plan", "GitHub PR"):
            code, _ = ledger_check.run_check(ledger(f"| #12 | 7 Dec | x | {src} | a vs b | C | pass |"))
            self.assertEqual(code, 1, src)

    def test_real_sources_are_fine(self):
        for src in ("the person's words, chat 7 Dec 09:12", "design/sheet-v1.html", "ticket T-29 report + screenshot",
                    "https://example.com/design/abc", "sample workbook, tab Costs",
                    "ticket #482 original report + screenshot", "issue #7 as reported"):
            code, out = ledger_check.run_check(ledger(f"| #12 | 7 Dec | x | {src} | a vs b | C | pass |"))
            self.assertEqual(code, 0, (src, out))

    def test_blank_compared_fails(self):
        code, out = ledger_check.run_check(ledger("| #12 | 7 Dec | x | design.html | - | C | pass |"))
        self.assertEqual(code, 1)
        self.assertIn("Compared is blank", out["problems"][0]["problem"])

    def test_weak_compared_fails(self):
        for c in ("yes", "none taken", "OK", "looks right", "visual check", "identical", "see screenshot"):
            code, out = ledger_check.run_check(ledger(f"| #12 | 7 Dec | x | design.html | {c} | C | pass |"))
            self.assertEqual(code, 1, c)

    def test_pass_spellings_are_gated(self):
        for r in ("**PASS**", "full PASS", "Passed on staging", "\u2705", "OK", "\u2705 pass", "\u2713",
                  "passing", "green", "LGTM", "verified", "pass (no fail seen)", "pass, dialog open as designed",
                  "pass: was blocked earlier, now fine", "PASS, pending nothing", "CHECKED by A: PASS"):
            code, _ = ledger_check.run_check(ledger(f"| #12 | 7 Dec | x |  |  | C | {r} |"))
            self.assertEqual(code, 1, r)

    def test_partly_is_not_a_pass(self):
        code, out = ledger_check.run_check(ledger("| #12 | 7 Dec | x |  |  | C | partly pass: 2 of 3 |"))
        self.assertEqual(code, 0, out)

    def test_unescaped_pipe_is_reported(self):
        code, out = ledger_check.run_check(ledger("| #12 | 7 Dec | run `a | b` | design.html | a vs b | C | pass |"))
        self.assertEqual(code, 1)
        self.assertIn("more cells than the header", out["problems"][0]["problem"])

    def test_escaped_pipe_is_fine(self):
        code, out = ledger_check.run_check(ledger("| #12 | 7 Dec | run `a \\| b` | design.html | a vs b | C | pass |"))
        self.assertEqual(code, 0, out)

    def test_fail_and_open_rows_are_not_gated(self):
        code, out = ledger_check.run_check(ledger("| #12 | 7 Dec | x |  |  | C | fail: header misaligned |",
                                                  "| #13 | 7 Dec | y |  |  |  |  |"))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["passes_checked"], 0)

    def test_newest_table_without_columns_fails(self):
        text = ledger(GOOD) + "\n## Later\n\n| PR | What | Result |\n|---|---|---|\n| #14 | z | pass |\n"
        code, out = ledger_check.run_check(text)
        self.assertEqual(code, 1)
        self.assertIn("newest ledger table", out["problems"][0]["problem"])

    def test_legacy_only_ledger_fails_on_newest_table(self):
        code, out = ledger_check.run_check(LEGACY)
        self.assertEqual(code, 1)

    def test_rows_after_blank_lines_are_still_gated(self):
        text = ledger(GOOD) + "\n\n| #15 | 7 Dec | x |  |  | C | pass |\n"
        code, out = ledger_check.run_check(text)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["passes_checked"], 2)

    def test_short_row_is_reported(self):
        code, out = ledger_check.run_check(ledger("| #16 | 7 Dec | squeezed row | pass |"))
        self.assertEqual(code, 1)
        self.assertIn("cells, the header has", out["problems"][0]["problem"])

    def test_design_content_or_order_difference_is_not_a_pass(self):
        for res in ("pass, but the Notes row is missing", "pass; order differs from the design",
                    "pass, extra button at the end"):
            row = f"| #12 | 7 Dec | Sheet | design/sheet-v1.html | a.png vs b.png | Checker A | {res} |"
            code, out = ledger_check.run_check(ledger(row))
            self.assertEqual(code, 1, res)
            self.assertIn("content, order or wording", out["problems"][0]["problem"])

    def test_design_colour_difference_needs_token_or_decision(self):
        bad = "| #13 | 7 Dec | Sheet | design/sheet-v1.html | a.png vs b.png | Checker A | pass, header colour differs |"
        self.assertEqual(ledger_check.run_check(ledger(bad))[0], 1)
        for why in ("pass, header colour differs (token table: brand-500)", "pass, font differs, D-14 allows it",
                    "pass, spacing differs per decision of 3 Dec"):
            row = f"| #13 | 7 Dec | Sheet | design/sheet-v1.html | a.png vs b.png | Checker A | {why} |"
            self.assertEqual(ledger_check.run_check(ledger(row))[0], 0, why)

    def test_no_difference_and_non_design_sources_pass(self):
        for row in ("| #14 | 7 Dec | Sheet | design/sheet-v1.html | a.png vs b.png | Checker A | pass, no colour difference |",
                    "| #14 | 7 Dec | Sheet | design/sheet-v1.html | a.png vs b.png | Checker A | pass, nothing missing |",
                    "| #15 | 7 Dec | Button colour | the person's words, chat 3 Dec | a.png vs b.png | Checker A | pass, colour differs |"):
            self.assertEqual(ledger_check.run_check(ledger(row))[0], 0, row)

    def test_file_names_with_dashes_are_not_decision_ids(self):
        row = ("| #16 | 7 Dec | Deck | design/deck-1512x860.png | deck-1512.png vs live-1512.png | Checker A | "
               "pass, font differs |")
        self.assertEqual(ledger_check.run_check(ledger(row))[0], 1)

    def test_no_result_table_is_exit_2(self):
        code, _ = ledger_check.run_check("# Ledger\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
        self.assertEqual(code, 2)


REH = "| Rehearsal: pilot session 2026-12-07 10:00 | 7 Dec | session guide 1-24 on fixtures | session-guide.md + design | shots/reh/ (24 pairs) | Checker A | pass |"
NOW = ledger_check.parse_now("2026-12-07T18:00Z")


class Rehearsal(unittest.TestCase):
    def test_fresh_rehearsal_ok(self):
        code, out = ledger_check.run_rehearsal(ledger(GOOD, REH), "pilot session", 12, NOW)
        self.assertEqual(code, 0, out)

    def test_stale_rehearsal_refused(self):
        code, out = ledger_check.run_rehearsal(ledger(REH), "pilot session", 6, NOW)
        self.assertEqual(code, 1)
        self.assertIn("older than", " ".join(out["candidates"][0]["reasons"]))

    def test_missing_rehearsal_refused(self):
        code, out = ledger_check.run_rehearsal(ledger(GOOD), "pilot session", 12, NOW)
        self.assertEqual(code, 1)
        self.assertEqual(out["problem"], "no Rehearsal row for this session")

    def test_other_session_does_not_count(self):
        code, _ = ledger_check.run_rehearsal(ledger(REH), "founder demo", 12, NOW)
        self.assertEqual(code, 1)

    def test_failed_rehearsal_refused(self):
        code, out = ledger_check.run_rehearsal(ledger(REH.replace("| pass |", "| fail: step 7 |")),
                                               "pilot session", 12, NOW)
        self.assertEqual(code, 1)
        self.assertIn("result is not a pass", out["candidates"][0]["reasons"])

    def test_newer_fail_cancels_older_pass(self):
        later = REH.replace("10:00", "16:00").replace("| pass |", "| fail: step 7 |")
        code, out = ledger_check.run_rehearsal(ledger(REH, later), "pilot session", 12, NOW)
        self.assertEqual(code, 1)
        self.assertIn("latest rehearsal", " ".join(c for x in out["candidates"] for c in x["reasons"]))

    def test_undatable_or_future_newer_row_blocks(self):
        for later in ("| Rehearsal: pilot session 2026-12-07 | 7 Dec | g | guide.md | shots/ | A | fail: step 7 |",
                      REH.replace("2026-12-07 10:00", "2026-13-40 16:00").replace("| pass |", "| fail: step 7 |"),
                      REH.replace("10:00", "19:00").replace("| pass |", "| fail: step 7 |")):
            code, _ = ledger_check.run_rehearsal(ledger(REH, later), "pilot session", 12, NOW)
            self.assertEqual(code, 1, later)

    def test_session_name_must_match_whole(self):
        for name in ("p", "pilot", "pilot session 2"):
            code, _ = ledger_check.run_rehearsal(ledger(REH), name, 12, NOW)
            self.assertEqual(code, 1, name)
        code, _ = ledger_check.run_rehearsal(ledger(REH), "", 12, NOW)
        self.assertEqual(code, 2)

    def test_bad_date_is_a_reason_not_a_crash(self):
        code, out = ledger_check.run_rehearsal(ledger(REH.replace("2026-12-07", "2026-13-40")), "pilot session", 12, NOW)
        self.assertEqual(code, 1)
        self.assertIn("not a real", out["candidates"][0]["reasons"][0])

    def test_rehearsal_without_compared_refused(self):
        row = REH.replace("shots/reh/ (24 pairs)", "")
        code, _ = ledger_check.run_rehearsal(ledger(row), "pilot session", 12, NOW)
        self.assertEqual(code, 1)


class Cli(unittest.TestCase):
    def test_reads_config_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".claude"))
            os.makedirs(os.path.join(d, "notes"))
            with open(os.path.join(d, ".claude", "orca-strator.json"), "w") as f:
                json.dump({"files": {"ledger": "notes/ledger.md"}}, f)
            with open(os.path.join(d, "notes", "ledger.md"), "w") as f:
                f.write(ledger(GOOD, REH))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(ledger_check.main(["check", "--project", d]), 0)
                self.assertEqual(ledger_check.main(["rehearsal", "--project", d, "--session", "pilot session",
                                                    "--now", "2026-12-07T12:00Z"]), 0)
                self.assertEqual(ledger_check.main(["rehearsal", "--project", d, "--session", "pilot session",
                                                    "--now", "2026-12-09T12:00Z"]), 1)
            self.assertIn("NOT READY", buf.getvalue())

    def test_bad_now_is_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "l.md")
            with open(path, "w") as f:
                f.write(ledger(REH))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ledger_check.main(["rehearsal", "--ledger", path, "--session", "pilot session",
                                                    "--now", "yesterday"]), 2)

    def test_missing_config_is_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ledger_check.main(["check", "--project", d]), 2)


if __name__ == "__main__":
    unittest.main()
