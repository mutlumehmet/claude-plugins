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

    def design_row(self, result, source="design: design/sheet-v1.html"):
        return f"| #12 | 7 Dec | Sheet | {source} | a.png vs b.png | Checker A | {result} |"

    def test_design_pass_must_declare_how_it_compares(self):
        code, out = ledger_check.run_check(ledger(self.design_row("pass")))
        self.assertEqual(code, 1)
        self.assertIn("matches design", out["problems"][0]["problem"])
        for res in ("pass, matches design", "pass: matches the design on all steps"):
            self.assertEqual(ledger_check.run_check(ledger(self.design_row(res)))[0], 0, res)

    def test_design_difference_needs_token_or_decision(self):
        for res in ("pass, differs: header colour", "pass, differs: font (see T-12)",
                    "pass, differs: colour, no decision recorded"):
            self.assertEqual(ledger_check.run_check(ledger(self.design_row(res)))[0], 1, res)
        for res in ("pass, differs: header colour (token: brand-500)", "pass, differs: spacing (decision: D-14)"):
            self.assertEqual(ledger_check.run_check(ledger(self.design_row(res)))[0], 0, res)

    def test_negated_match_and_empty_citation_are_refused(self):
        for res in ("pass, does not match design", "pass, doesn't match the design",
                    "pass, differs: header colour (decision: none)", "pass, differs: font (token: n/a)"):
            self.assertEqual(ledger_check.run_check(ledger(self.design_row(res)))[0], 1, res)

    def test_design_prefix_anywhere_and_ref_forms(self):
        self.assertEqual(ledger_check.run_check(ledger(self.design_row("pass", "ticket T-12; design: x.html")))[0], 1)
        refs = ("work/ux/sheet-prototype-v1.html", "artifact 8kqGUYBCXaEf1aMczVv23W (cost table v2)")
        for src in ("sheet-prototype-v1.html usePanel()", "artifact 8kqGUYBCXaEf1aMczVv23W"):
            self.assertEqual(ledger_check.run_check(ledger(self.design_row("pass", src)), refs)[0], 1, src)

    def test_only_declared_designs_are_gated(self):
        for src in ("ticket T-12 screenshot bug.png", "https://example.test/ticket/12", "the person's words, chat 3 Dec"):
            self.assertEqual(ledger_check.run_check(ledger(self.design_row("pass", src)))[0], 0, src)

    def test_design_sources_from_config_are_designs(self):
        row = self.design_row("pass", "design/checkout-v2.html")
        self.assertEqual(ledger_check.run_check(ledger(row))[0], 0)
        self.assertEqual(ledger_check.run_check(ledger(row), ("design/checkout-v2.html",))[0], 1)
        self.assertEqual(ledger_check.run_check(ledger(self.design_row("pass, matches design", "design/checkout-v2.html")),
                                                ("design/checkout-v2.html",))[0], 0)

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
