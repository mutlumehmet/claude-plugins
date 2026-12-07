#!/usr/bin/env python3
"""Ledger check: a pass must say what it was compared with, and a session needs a fresh rehearsal.

A checker that compares a change with the text of its own pull request only proves the change does
what its author said. It does not prove the change matches what was asked for: the design, the
person's own words, or the original report with its screenshot. This script makes that comparison
visible in the preview ledger and refuses a pass that does not show it.

The ledger (`files.ledger` in `.claude/orca-strator.json`) is a markdown file with one or more
tables. Columns are found by their header, case ignored:

    Result or Verdict   the checker's result; a cell starting with "pass" is a pass
    Source              what the change was compared with: a design file or link, the person's own
                        words (with where they were said), or a ticket's original report and
                        screenshot. Never the pull request text.
    Compared            the evidence of the comparison: a screenshot pair or a measurement,
                        source against live

Usage:
    ledger_check.py check [--project DIR] [--ledger PATH] [--json]
    ledger_check.py rehearsal --session NAME [--project DIR] [--ledger PATH]
                    [--max-age-hours 12] [--now ISO] [--json]

`check`: every pass in a table that has Source and Compared columns must fill both, and Source must
not be the pull request text ("PR body", "PR description", or only a PR number). The newest table
(the last one with a Result or Verdict column) must have both columns, because that is where new
rows go; older tables without them are counted as legacy and not gated. Exit 0: clean. Exit 1: at
least one problem, listed. Exit 2: no config or ledger, or no table with a result column.

`rehearsal`: before the orchestrator tells anyone that a session (a demo, a test session, a
hand-over to a stakeholder) is ready, a checker runs the whole session guide in order and records
it as one ledger row whose first non-empty cell reads

    Rehearsal: <session name> <YYYY-MM-DD HH:MM>     (UTC)

with a pass result and Source and Compared filled. Exit 0 when such a row exists for the session
and is no older than --max-age-hours (default 12). Exit 1 otherwise, with the reason. Exit 2 as
for check.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.dont_write_bytecode = True

RESULT_HEADERS = ("result", "verdict")
BLANK = re.compile(r"^\s*(?:|-+|\u2014|\u2013|n/?a|none|tbd|todo|\?|<[^>]*>)\s*$", re.I)
PR_TEXT = re.compile(
    r"(?i)\bPR\s+(?:body|text|description|summary)\b|\bpull request\s+(?:body|text|description)\b"
    r"|^\s*(?:the\s+)?(?:PR\s*)?#?\d+\s*$|^\s*(?:the\s+)?PR\s*$"
)
PASS = re.compile(r"^\W*pass(?:ed)?\b", re.I)
REHEARSAL = re.compile(r"^\s*\**\s*Rehearsal\s*:\s*(.+?)\s+(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})\b", re.I)


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def is_separator(line):
    cells = split_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c)


def read_tables(text):
    """Return a list of tables: {"line", "header", "rows": [(lineno, cells)]}."""
    lines = text.splitlines()
    tables = []
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and is_separator(lines[i + 1]):
            header = [h.lower() for h in split_row(lines[i])]
            table = {"line": i + 1, "header": header, "rows": []}
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                table["rows"].append((j + 1, split_row(lines[j])))
                j += 1
            tables.append(table)
            i = j
        else:
            i += 1
    return tables


def col(header, names):
    for n in names:
        for k, h in enumerate(header):
            if re.sub(r"[^a-z]", "", h) == n:
                return k
    return None


def cell(cells, k):
    if k is None or k >= len(cells):
        return ""
    return cells[k]


def load_ledger(args):
    if args.ledger:
        path = args.ledger
    else:
        cfg_path = os.path.join(args.project, ".claude", "orca-strator.json")
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError) as e:
            return None, f"no readable config at {cfg_path}: {e}"
        rel = (cfg.get("files") or {}).get("ledger")
        if not rel:
            return None, "config has no files.ledger"
        path = os.path.join(args.project, rel)
    try:
        with open(path, encoding="utf-8") as f:
            return (path, f.read()), None
    except OSError as e:
        return None, f"cannot read ledger {path}: {e}"


def result_tables(text):
    out = []
    for t in read_tables(text):
        r = col(t["header"], RESULT_HEADERS)
        if r is None:
            continue
        t["result"] = r
        t["source"] = col(t["header"], ("source",))
        t["compared"] = col(t["header"], ("compared",))
        out.append(t)
    return out


def source_problem(value):
    if BLANK.match(value):
        return "Source is blank"
    if PR_TEXT.search(value):
        return "Source is the pull request text, not the design, the person's words or the original report"
    return None


def row_label(cells):
    return next((c for c in cells if c and not BLANK.match(c)), "?")[:60]


def run_check(text):
    tables = result_tables(text)
    if not tables:
        return 2, {"error": "no table with a Result or Verdict column"}
    problems, legacy, passes = [], 0, 0
    newest = tables[-1]
    if newest["source"] is None or newest["compared"] is None:
        problems.append({
            "line": newest["line"],
            "problem": "newest ledger table has no Source and Compared columns; start a new table "
                       "with them (templates/preview-ledger.md) for new rows",
        })
    for t in tables:
        gated = t["source"] is not None and t["compared"] is not None
        for lineno, cells in t["rows"]:
            if not PASS.match(cell(cells, t["result"])):
                continue
            if not gated:
                legacy += 1
                continue
            passes += 1
            sp = source_problem(cell(cells, t["source"]))
            if sp:
                problems.append({"line": lineno, "row": row_label(cells), "problem": sp})
            if BLANK.match(cell(cells, t["compared"])):
                problems.append({"line": lineno, "row": row_label(cells),
                                 "problem": "Compared is blank (no screenshot pair or measurement, source against live)"})
    return (1 if problems else 0), {"passes_checked": passes, "legacy_passes": legacy, "problems": problems}


def parse_now(s):
    if not s:
        return datetime.now(timezone.utc)
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def run_rehearsal(text, session, max_age_hours, now):
    tables = result_tables(text)
    if not tables:
        return 2, {"error": "no table with a Result or Verdict column"}
    want = session.strip().lower()
    seen = []
    for t in tables:
        for lineno, cells in t["rows"]:
            first = next((c for c in cells if c.strip()), "")
            m = REHEARSAL.match(first)
            if not m or want not in m.group(1).strip().lower():
                continue
            when = datetime.strptime(m.group(2).replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            reasons = []
            if not PASS.match(cell(cells, t["result"])):
                reasons.append("result is not a pass")
            if t["source"] is None or t["compared"] is None:
                reasons.append("row is in a table without Source and Compared columns")
            else:
                sp = source_problem(cell(cells, t["source"]))
                if sp:
                    reasons.append(sp)
                if BLANK.match(cell(cells, t["compared"])):
                    reasons.append("Compared is blank")
            age = now - when
            if age > timedelta(hours=max_age_hours):
                reasons.append(f"older than {max_age_hours}h ({age.total_seconds() / 3600:.1f}h)")
            if age < timedelta(minutes=-5):
                reasons.append("time is in the future")
            seen.append({"line": lineno, "when": m.group(2), "ok": not reasons, "reasons": reasons})
    good = [s for s in seen if s["ok"]]
    if good:
        return 0, {"session": session, "rehearsal": good[-1]}
    return 1, {"session": session, "rehearsal": None, "candidates": seen,
               "problem": "no fresh passing Rehearsal row for this session" if seen
               else "no Rehearsal row for this session"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "rehearsal"):
        s = sub.add_parser(name)
        s.add_argument("--project", default=os.getcwd())
        s.add_argument("--ledger")
        s.add_argument("--json", action="store_true")
        if name == "rehearsal":
            s.add_argument("--session", required=True)
            s.add_argument("--max-age-hours", type=float, default=12)
            s.add_argument("--now")
    args = p.parse_args(argv)

    loaded, err = load_ledger(args)
    if err:
        code, out = 2, {"error": err}
    else:
        path, text = loaded
        if args.cmd == "check":
            code, out = run_check(text)
        else:
            code, out = run_rehearsal(text, args.session, args.max_age_hours, parse_now(args.now))
        out["ledger"] = path

    if args.json:
        print(json.dumps(out, indent=1))
        return code
    if "error" in out:
        print(f"ERROR: {out['error']}")
    elif args.cmd == "check":
        print(f"{out['passes_checked']} passes checked, {out['legacy_passes']} legacy passes not gated")
        for pr in out["problems"]:
            where = f"line {pr['line']}" + (f" ({pr['row']})" if pr.get("row") else "")
            print(f"FAIL {where}: {pr['problem']}")
        print("OK" if code == 0 else f"{len(out['problems'])} problem(s): fix the rows before reporting a pass")
    else:
        if code == 0:
            r = out["rehearsal"]
            print(f"OK: rehearsal for '{args.session}' at {r['when']} UTC (line {r['line']})")
        else:
            print(f"NOT READY: {out['problem']} ('{args.session}')")
            for c in out["candidates"]:
                print(f"  line {c['line']} {c['when']}: {'; '.join(c['reasons'])}")
    return code


if __name__ == "__main__":
    sys.exit(main())
