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

Design rows: when a pass's Source is a design (a design file or link: an .html, image, .pdf, .svg or
.fig file, a link, or the words design, prototype, mock-up or artifact), the screen must match it in
content, order and meaning, so a pass whose Result, Compared or Notes cell reports missing or extra
content, a different order or different wording is refused (that is a fail). A colour, font,
spacing or shade difference passes only when the row cites the project's token table ("token") or a
decision id (an id such as D-12 or ADR-7, or the word decision). "No difference" and "matches" are
not differences.

A result cell counts as a pass by its leading word: pass, passed, passing, OK, green, LGTM,
verified, "full pass" or a tick mark (markdown ignored). A cell that opens with fail, partly,
partial, open, blocked, pending, not or no is not a pass; one that opens with anything else is a pass
when it says pass. Later words never hide a pass, so "pass (no fail seen)" is gated.

`check`: every pass in a table that has Source and Compared columns must fill both, and Source must
not mention the pull request or the row's own text at all ("see PR #12", "the PR's description", a
pull request link, "expected result in the row"): the PR has its own column. Compared must point at
evidence: a file or folder, a link, an "A vs B" pair or a measured number. The newest table
(the last one with a Result or Verdict column) must have both columns, because that is where new
rows go; older tables without them are counted as legacy and not gated. Exit 0: clean. Exit 1: at
least one problem, listed. Exit 2: no config or ledger, or no table with a result column.

`rehearsal`: before the orchestrator tells anyone that a session (a demo, a test session, a
hand-over to a stakeholder) is ready, a checker runs the whole session guide in order and records
it as one ledger row whose first non-empty cell reads

    Rehearsal: <session name> <YYYY-MM-DD HH:MM>     (UTC)

with a pass result and Source and Compared filled. Exit 0 when such a row exists for the session
(the session name matched whole, case and spacing ignored), is the latest rehearsal row for it, and
is no older than --max-age-hours (default 12). A newer failed rehearsal cancels an older pass, and a Rehearsal row for the session that
cannot be placed in time (no time, a bad date, a future time) blocks until it is fixed. A rehearsal
that ran only part of the guide is written as a fail by the checker (a rule the script cannot see). Exit 1 otherwise, with the reason. Exit 2 as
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
# The PR or the ledger row itself. A Source that mentions either is refused outright: the PR has
# its own column, and a Source that leans on it is the author's own description.
SELF_REF = re.compile(
    r"(?i)/pull/\d+|\bpull[\s-]+requests?\b|\bPRs?\b|(?<![\w/])(?<!ticket\s)(?<!issue\s)(?<!item\s)(?<!Ticket\s)(?<!Issue\s)(?<!Item\s)#\d+\b"
    r"|\brow(?:'s)?\s+(?:own\s+)?text\b|\bexpected\s+result\b|\bthe\s+row\b"
)
# Compared must point at evidence: a file or folder, a link, an "A vs B" pair, or a measured number.
EVIDENCE = re.compile(r"(?i)\.[a-z0-9]{2,5}\b|https?://|\w/|/\w|\bvs\.?\b|\bversus\b|\d")
# A result counts as a pass by its leading word (after markdown and tick marks), so later words in
# the note never hide a pass from the gate.
PASS_WORDS = {"pass", "passed", "passes", "passing", "ok", "okay", "green", "lgtm", "verified", "full"}
FAIL_WORDS = {"fail", "failed", "fails", "failing", "partly", "partial", "partially", "open", "blocked",
              "pending", "not", "no", "red", "amber", "skipped"}
TICKS = "\u2705\u2714\u2713\u2611"
REHEARSAL = re.compile(r"^\s*\**\s*Rehearsal\s*:\s*(.+?)\s+(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})\b", re.I)


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def is_separator(line):
    if not line.lstrip().startswith("|"):
        return False
    cells = split_row(line)
    return any(cells) and all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c)


def read_tables(text):
    """Return a list of tables: {"line", "header", "rows": [(lineno, cells)]}.

    A table starts at a header row followed by a separator row. Every later row starting with `|`
    belongs to the latest table, even after blank lines or text: ledgers are appended to by many
    sessions, and a row written after a blank line must still be gated, not silently skipped.
    """
    lines = text.splitlines()
    tables = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("|") and i + 1 < len(lines) and is_separator(lines[i + 1]):
            tables.append({"line": i + 1, "header": [h.lower() for h in split_row(line)], "rows": []})
            i += 2
            continue
        if line.lstrip().startswith("|") and tables:
            tables[-1]["rows"].append((i + 1, split_row(line)))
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
        t["notes"] = col(t["header"], ("notes", "note"))
        out.append(t)
    return out


def is_pass(value):
    v = value.replace("*", "").replace("`", "").replace("_", " ").strip()
    if v and v[0] in TICKS:
        return True
    words = re.findall(r"[a-z]+", v.lower())
    if not words:
        return False
    if words[0] in FAIL_WORDS:
        return False
    if words[0] in PASS_WORDS:
        return words[0] != "full" or (len(words) > 1 and words[1].startswith("pass"))
    # A cell that opens with something else ("CHECKED by A: pass") is a pass when it says pass.
    return "pass" in words or "passed" in words


def source_problem(value):
    if BLANK.match(value):
        return "Source is blank"
    if SELF_REF.search(value):
        return ("Source mentions the pull request or the row's own text; name only the design, the "
                "person's words (with where) or the original report")
    return None


def compared_problem(value):
    if BLANK.match(value):
        return "Compared is blank (no screenshot pair or measurement, source against live)"
    if not EVIDENCE.search(value):
        return "Compared names no evidence (give the screenshot pair or the measurement, source against live)"
    return None


DESIGN = re.compile(r"(?i)\bdesign|\bprototype|\bmock-?ups?\b|\bartifact|https?://|"
                    r"\.(?:html?|png|jpe?g|webp|gif|pdf|svg|fig)\b")
LOOK_DIFF = re.compile(r"(?i)\b(?:colou?rs?|fonts?|typefaces?|font[\s-]+(?:size|weight)s?|spacing|padding|"
                       r"shades?|differs?|differen(?:t|ces?)|deviat\w*)\b")
CONTENT_DIFF = re.compile(r"(?i)\b(?:missing|extra|reordered|out\s+of\s+order|"
                          r"(?:order|label|wording|words?|text|copy)\s+(?:differs?|is\s+different|changed)|"
                          r"different\s+(?:order|label|wording|words?|text|copy|meaning))\b")
NOT_DIFF = re.compile(r"(?i)\b(?:no|none|without|zero|0|nothing)\s+(?:\w+\s+){0,2}$")
JUSTIFIED = re.compile(r"(?i:\btokens?\b|\bdecision)|\b[A-Z]{1,5}\d*-\d+\b")  # ids: capitals, a dash, digits


def _found(pattern, text):
    """A match of pattern in text that no "no", "none", "without" or "nothing" just before it negates."""
    return any(not NOT_DIFF.search(text[:m.start()]) for m in pattern.finditer(text or ""))


def design_problem(cells, t):
    """For a pass whose Source is a design: content, order and meaning must match; a colour or font
    difference needs the token table or a decision id."""
    if not DESIGN.search(cell(cells, t["source"]) or ""):
        return None
    said = " ".join(cell(cells, k) or "" for k in (t["result"], t["compared"], t.get("notes")) if k is not None)
    if _found(CONTENT_DIFF, said):
        return ("pass against a design reports a content, order or wording difference: content, order "
                "and meaning must match the design, so this is a fail (or cite the decision that changed it)")
    cited = " ".join(c for k, c in enumerate(cells) if k not in (t["source"], t["compared"]))
    if _found(LOOK_DIFF, said) and not JUSTIFIED.search(cited):
        return ("pass against a design reports a colour, font or spacing difference without the token "
                "table or a decision id that allows it: cite one, or record a fail")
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
            if gated and len(cells) < len(t["header"]) and any(c.strip() for c in cells):
                problems.append({"line": lineno, "row": row_label(cells),
                                 "problem": f"row has {len(cells)} cells, the header has {len(t['header'])}: "
                                            "rewrite it in this table's shape so it can be read"})
                continue
            if len(cells) > len(t["header"]) and gated and any(is_pass(c) for c in cells):
                problems.append({"line": lineno, "row": row_label(cells),
                                 "problem": "row has more cells than the header (an unescaped | in a cell?); "
                                            "escape it as \\| so the row can be read"})
                continue
            if not is_pass(cell(cells, t["result"])):
                continue
            if not gated:
                legacy += 1
                continue
            passes += 1
            sp = source_problem(cell(cells, t["source"]))
            if sp:
                problems.append({"line": lineno, "row": row_label(cells), "problem": sp})
            cp = compared_problem(cell(cells, t["compared"]))
            if cp:
                problems.append({"line": lineno, "row": row_label(cells), "problem": cp})
            dp = design_problem(cells, t)
            if dp:
                problems.append({"line": lineno, "row": row_label(cells), "problem": dp})
    return (1 if problems else 0), {"passes_checked": passes, "legacy_passes": legacy, "problems": problems}


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


def parse_now(s):
    if not s:
        return datetime.now(timezone.utc)
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def run_rehearsal(text, session, max_age_hours, now):
    tables = result_tables(text)
    if not tables:
        return 2, {"error": "no table with a Result or Verdict column"}
    want = norm(session)
    if not want:
        return 2, {"error": "--session is empty"}
    seen = []
    for t in tables:
        for lineno, cells in t["rows"]:
            first = next((c for c in cells if c.strip()), "")
            loose = re.match(r"^\s*\**\s*Rehearsal\s*:\s*(.*)$", first, re.I)
            if not loose:
                continue
            m = REHEARSAL.match(first)
            if not m:
                if norm(loose.group(1)).startswith(want):
                    seen.append({"line": lineno, "when": "?", "ok": False, "at": None, "blocks": True,
                                 "reasons": ["Rehearsal row for this session has no YYYY-MM-DD HH:MM time"]})
                continue
            if norm(m.group(1)) != want:
                continue
            try:
                when = datetime.strptime(m.group(2).replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            except ValueError:
                seen.append({"line": lineno, "when": m.group(2), "ok": False, "at": None, "blocks": True,
                             "reasons": ["date is not a real YYYY-MM-DD HH:MM"]})
                continue
            reasons = []
            if not is_pass(cell(cells, t["result"])):
                reasons.append("result is not a pass")
            if t["source"] is None or t["compared"] is None:
                reasons.append("row is in a table without Source and Compared columns")
            else:
                sp = source_problem(cell(cells, t["source"]))
                if sp:
                    reasons.append(sp)
                cp = compared_problem(cell(cells, t["compared"]))
                if cp:
                    reasons.append(cp)
            age = now - when
            if age > timedelta(hours=max_age_hours):
                reasons.append(f"older than {max_age_hours}h ({age.total_seconds() / 3600:.1f}h)")
            future = age < timedelta(minutes=-5)
            if future:
                reasons.append("time is in the future")
            seen.append({"line": lineno, "when": m.group(2), "ok": not reasons, "at": when,
                         "blocks": future, "reasons": reasons})
    # A row that cannot be placed in time (no time, a bad date, a future time) may be the newest
    # result, so it blocks: fix its time rather than let an older pass stand.
    blockers = [x for x in seen if x.get("blocks")]
    dated = [x for x in seen if x["at"] is not None and not x.get("blocks")]
    latest = max(dated, key=lambda x: (x["at"], x["line"])) if dated else None
    for x in seen:
        x.pop("at", None)
        x.pop("blocks", None)
    if latest and latest["ok"] and not blockers:
        return 0, {"session": session, "rehearsal": latest}
    if latest:
        latest["reasons"].insert(0, "this is the latest rehearsal and it does not pass")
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
    if not err and args.cmd == "rehearsal":
        try:
            now = parse_now(args.now)
        except ValueError:
            err = f"--now is not an ISO time: {args.now}"
    if err:
        code, out = 2, {"error": err}
    else:
        path, text = loaded
        if args.cmd == "check":
            code, out = run_check(text)
        else:
            code, out = run_rehearsal(text, args.session, args.max_age_hours, now)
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
