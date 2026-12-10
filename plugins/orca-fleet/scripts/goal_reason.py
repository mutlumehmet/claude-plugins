#!/usr/bin/env python3
"""Goal and reason first: a question box to the person opens each question with its goal and reason.

Why: the person, 10 Dec 2026: "you are not reminding me of the reason for the thing we are doing.
You are just saying, 'I'm going to do this, this, this. Do you approve?' but you are not saying,
'I'm going to do this, this, this because this. The reason is this, and the goal is this.'" The rule
(orca-fleet conduct, Questions for the person, step 8, and the admiral, join-lane and join-checker
skills): every ask to the person says the goal (what we are trying to achieve) and the reason (why
this step, what it unblocks) before the action.

What this checks, and only this: a PreToolUse hook on AskUserQuestion, for the sessions that talk to
the person (orchestrator, admiral, solo) with a state file. Each question's own text (not only its
options or previews, which the person reads after the question) must name a goal (the word "goal")
and a reason (the word "reason", "because" or "why", as in a "Why:" line). A box that misses either on any question is refused
with the example to copy, at most BOX_MAX times in BOX_WINDOW per session, then let through, so a
wrong refusal can never stall a session. Asks in plain text replies ("Reply yes to ...") and in
relayed lines are not checked: words like "goal" in a long reply say nothing reliable about where
the ask is, so those stay a written rule.

Usage by hand:
    goal_reason.py --text "<question text>"   exit 1 when the goal or the reason is missing
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TALKS_TO_PERSON = ("orchestrator", "admiral", "solo")
BOX_DIR = Path("~/.config/orca-strator/state-prompt").expanduser()
BOX_MAX = 2
BOX_WINDOW = 10 * 60

GOAL = re.compile(r"(?i)\bgoals?\b")
REASON = re.compile(r"(?i)\b(?:reasons?|because|why)\b")
EXAMPLE = ('"Goal: the sales team uses the new screen on Monday. Reason: staff cannot see it today, so this step '
           'opens it to them. Action: merge #123, approve?"')


def missing(text):
    """What the question text lacks: a list of 'goal' and/or 'reason'."""
    text = text or ""
    out = []
    if not GOAL.search(text):
        out.append("goal")
    if not REASON.search(text):
        out.append("reason")
    return out


def box_misses(tool_input):
    """[(question text, [missing parts])] for each question in the box that lacks a goal or reason."""
    out = []
    for q in (tool_input or {}).get("questions") or []:
        if not isinstance(q, dict):
            continue
        text = str(q.get("question") or "")
        m = missing(text)
        if m:
            out.append((text, m))
    return out


def _box_count(sid, add=False):
    p = BOX_DIR / f"{os.path.basename(sid)}.goal.json"
    now = time.time()
    try:
        d = json.loads(p.read_text())
        n = int(d.get("n") or 0) if now - float(d.get("at") or 0) < BOX_WINDOW else 0
    except (OSError, ValueError, AttributeError):
        n = 0
    if add:
        try:
            BOX_DIR.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"n": n + 1, "at": now}))
        except OSError:
            pass
    return n


def on_box(data):
    """PreToolUse on AskUserQuestion: the reason to refuse the box, or None."""
    sid = data.get("session_id")
    if not sid:
        return None
    import session_record as sr
    rec = sr.load(sid) or {}
    if (rec.get("role") or sr.role_of(rec.get("name") or "")) not in TALKS_TO_PERSON or not rec.get("stateFile"):
        return None
    misses = box_misses(data.get("tool_input"))
    if not misses:
        return None
    if _box_count(sid) >= BOX_MAX:
        print(f"orca-fleet goal and reason: box budget spent, letting it through: {misses[0][0][:120]}", file=sys.stderr)
        return None
    _box_count(sid, add=True)
    text, parts = misses[0]
    return (f"orca-fleet goal and reason first: the question \"{text[:120]}\" has no {' and no '.join(parts)}. "
            "Open each question with the goal (what we are trying to achieve) and the reason (why this step, "
            f"what it unblocks), then the action, one clause each is enough. Example: {EXAMPLE} "
            "(conduct, Questions for the person, step 8).")


def main(argv=None):
    if argv is None and not sys.stdin.isatty() and len(sys.argv) == 1:
        try:
            data = json.loads(sys.stdin.read() or "{}")
            why = on_box(data) if isinstance(data, dict) else None
            if why:
                print(why, file=sys.stderr)
                return 2
        except Exception:
            print("orca-fleet goal and reason: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
        return 0
    p = argparse.ArgumentParser(description="Check that a question names its goal and reason.")
    p.add_argument("--text", required=True)
    a = p.parse_args(argv)
    m = missing(a.text)
    if m:
        print("missing: " + ", ".join(m))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
