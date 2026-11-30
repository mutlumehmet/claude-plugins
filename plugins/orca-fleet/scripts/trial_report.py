#!/usr/bin/env python3
"""Early-compaction trial report: one line per trial session, for the day-14 check.

Usage: trial_report.py [--since <ISO date>] [--json]
       trial_report.py --is "<session name>"   (prints the window and exits 0 when that session is
                                                in the trial, by the project config or its record; else exits 1)

A trial session is one whose session record has `trialWindow` set (the hook records it the first
time successor.py or orca-move starts the session with `--autocompact`, see `compactTrial` in the
project config, and never clears it). Each session is one line, so a role's predecessors appear as
their own lines. For each it prints: whether the current launch still has the flag, compactions (counted by the hook, and the transcript's
compact boundaries as a cross-check), the state audit's MISSING count since --since, and the
standing yeses that would print LIVE after its last compaction (carried yeses).
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import session_record as sr  # noqa: E402
import state_audit  # noqa: E402
import state_hook  # noqa: E402
import transcript  # noqa: E402


def boundaries(sid):
    """Compact boundaries this session's transcript holds, counted by the line's own sessionId."""
    n = 0
    for p in transcript.find_transcripts(sid):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"compact_boundary"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("subtype") == "compact_boundary" and e.get("sessionId") == sid:
                        n += 1
        except OSError:
            pass
    return n


def carried(rec):
    path = rec.get("stateFile")
    if not path:
        return 0
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    kinds = sr.standing_yes_kinds(rec.get("cwd") or os.getcwd())
    body = next((b for h, b in state_hook.sections(text) if h.lower().startswith("standing yes")), "")
    return sum(1 for l in body.splitlines() if l.lstrip().startswith("-")
               and state_hook.yes_is_live(l, rec["sessionId"], "compact", rec.get("lastFreshStartAt"), kinds))


def rows(since):
    out = []
    for p in sorted(sr.RECORDS_DIR.glob("*.json")):
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        window = rec.get("trialWindow") or rec.get("autocompact")
        if not window or not rec.get("sessionId"):
            continue
        try:
            text = Path(rec["stateFile"]).read_text(encoding="utf-8", errors="replace") if rec.get("stateFile") else ""
        except OSError:
            text = ""
        res = state_audit.audit(rec, text, since) if text else {"messages": 0, "missing": []}
        out.append({"name": rec.get("name"), "sessionId": rec["sessionId"], "window": window, "flag_now": bool(rec.get("autocompact")),
                    "compactions": int(rec.get("compactions") or 0), "boundaries": boundaries(rec["sessionId"]),
                    "messages": res["messages"], "missing": len(res["missing"]), "carried_yeses": carried(rec)})
    return out


def in_trial(name, cwd):
    """The trial window for this session name, or None. The project config decides when one is
    found; a record counts only where none is (see session_record.trial_session_window)."""
    if sr.project_root(cwd):
        return sr.trial_session_window(name, cwd)
    for p in sr.RECORDS_DIR.glob("*.json"):
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("name") == name:
            w = sr.trial_session_window(name, cwd, rec)
            if w:
                return w
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--is", dest="is_name")
    a = ap.parse_args()
    if a.is_name:
        w = in_trial(a.is_name, os.getcwd())
        if w:
            print(w)
        return 0 if w else 1
    if a.since:
        t = transcript.parse_time(a.since)
        if t is None:
            print(f"trial_report: --since {a.since!r} is not a date (use YYYY-MM-DD)", file=sys.stderr)
            return 2
        since = t.timestamp()
    else:
        since = time.time() - 14 * 86400
    r = rows(since)
    if a.json:
        print(json.dumps(r, indent=1))
        return 0
    print(f"Compaction trial, since {transcript.parse_time(since).date()}: {len(r)} trial session(s)")
    for x in r:
        print(f"- {x['name'] or x['sessionId'][:8]} ({x['sessionId'][:8]}, window {x['window']}{'' if x['flag_now'] else ', NOT on this launch'}): "
              f"compactions {x['compactions']} (transcript {x['boundaries']}), messages {x['messages']}, "
              f"missing {x['missing']}, carried yeses {x['carried_yeses']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
