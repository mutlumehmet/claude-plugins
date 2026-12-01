#!/usr/bin/env python3
"""Early-compaction trial report: one line per trial session, for the end-of-trial check.

Usage: trial_report.py [--since <ISO date>] [--json]
       trial_report.py --is "<session name>"   (prints the window and exits 0 when that session is
                                                in the trial, by the project config or its record; else exits 1)

A trial session is one whose session record has `trialWindow` set (the hook records it the first
time successor.py or orca-move starts the session with `--autocompact`, see `compactTrial` in the
project config, and never clears it). Each session is one line, so a role's predecessors appear as
their own lines. For each it prints: whether the current launch still has the flag, compactions (counted by the hook, and the transcript's
compact boundaries as a cross-check), the state audit's MISSING count since --since, and the
standing yeses that would print LIVE after its last compaction (carried yeses).

The trial ends at `compactTrial.maxCompactions` compactions in total across all trial sessions
(default 8) or `compactTrial.days` days after the first trial launch (default 7), whichever comes
first. The last line says which: "running" or "ENDED". Without --since the report covers the trial
from its first launch (or the last `days` days when no session has started it yet). Only records of
this project count (their cwd is under the same project root), and only sessions with `trialWindow`
add to the total. One trial per project: the counts and the start are kept in the session records and
never reset, so a second trial in the same project needs its old records' `trialSince` and
`trialCompactions` cleared first.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import names  # noqa: E402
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


def same_project(rec, root):
    """True when the record belongs to this project (its cwd is under the same project root). With no
    project root, every record counts."""
    if root is None:
        return True
    try:
        return sr.project_root(rec.get("cwd")) == root if rec.get("cwd") else False
    except OSError:
        return False


def rows(since, cwd=None):
    out = []
    root = sr.project_root(cwd or os.getcwd())
    for p in sorted(sr.RECORDS_DIR.glob("*.json")):
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        window = rec.get("trialWindow") or rec.get("autocompact")
        if not window or not rec.get("sessionId") or not same_project(rec, root):
            continue
        try:
            text = Path(rec["stateFile"]).read_text(encoding="utf-8", errors="replace") if rec.get("stateFile") else ""
        except OSError:
            text = ""
        res = state_audit.audit(rec, text, since) if text else {"messages": 0, "missing": []}
        out.append({"name": rec.get("name"), "sessionId": rec["sessionId"], "window": window, "flag_now": bool(rec.get("autocompact")),
                    "compactions": int(rec.get("compactions") or 0), "trialSince": rec.get("trialSince"),
                    "trial_compactions": trial_compactions(rec), "in_trial": bool(rec.get("trialWindow")), "boundaries": boundaries(rec["sessionId"]),
                    "messages": res["messages"], "missing": len(res["missing"]), "carried_yeses": carried(rec)})
    return out


def trial_compactions(rec):
    """Compactions inside the trial: the hook's trial count, or all compactions for a record written
    before that count existed."""
    if not rec.get("trialWindow"):
        return 0  # a launch with the flag outside the trial (a lane, say) never counts
    if "trialCompactions" in rec or rec.get("trialSince"):
        return int(rec.get("trialCompactions") or 0)
    return int(rec.get("compactions") or 0)


def trial_start(r):
    """Epoch seconds of the first trial launch among these rows, or None."""
    ts = [t.timestamp() for t in (transcript.parse_time(x.get("trialSince")) for x in r if x.get("trialSince")) if t]
    return min(ts) if ts else None


def end_state(r, cwd, now=None):
    """{total, max, day, days, ended, reason} for the trial's end rule: whichever comes first."""
    max_c, days = sr.trial_limits(cwd)
    total = sum(x["trial_compactions"] for x in r)
    start = trial_start(r)
    now = time.time() if now is None else now
    day = int((now - start) // 86400) + 1 if start else 0
    reasons = []
    if total >= max_c:
        reasons.append(f"{total} compactions reached the limit of {max_c}")
    if start and now - start >= days * 86400:
        reasons.append(f"{days} days have passed")
    return {"total": total, "max": max_c, "day": day, "days": days, "started": start is not None,
            "ended": bool(reasons), "reason": "; ".join(reasons)}


def end_line(e):
    if e["ended"] and not e["started"]:
        return f"Trial ENDED, compactions {e['total']} of {e['max']} in total: {e['reason']}. Run the end-of-trial check."
    if not e["started"]:
        return f"Trial end rule: {e['max']} compactions in total or {e['days']} days, whichever first. Not started: no trial launch recorded."
    head = "ENDED" if e["ended"] else "running"
    tail = f": {e['reason']}. Run the end-of-trial check." if e["ended"] else "."
    return f"Trial {head}, compactions {e['total']} of {e['max']} in total, day {min(e['day'], e['days'])} of {e['days']}{tail}"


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
        if isinstance(rec, dict) and names.awake(rec.get("name")) == names.awake(name):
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
        since = trial_start(rows(time.time(), os.getcwd())) or time.time() - sr.trial_limits(os.getcwd())[1] * 86400
    r = rows(since, os.getcwd())
    e = end_state(r, os.getcwd())
    if a.json:
        print(json.dumps({"sessions": r, "end": e}, indent=1))
        return 0
    print(f"Compaction trial, since {transcript.parse_time(since).date()}: {len(r)} trial session(s)")
    for x in r:
        print(f"- {x['name'] or x['sessionId'][:8]} ({x['sessionId'][:8]}, window {x['window']}{'' if x['flag_now'] else ', NOT on this launch'}): "
              f"compactions {x['compactions']} (in the trial {x['trial_compactions']}, transcript {x['boundaries']}), messages {x['messages']}, "
              f"missing {x['missing']}, carried yeses {x['carried_yeses']}")
    print(end_line(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
