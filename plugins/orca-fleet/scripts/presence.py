#!/usr/bin/env python3
"""Presence: a question box opens only while the person is in this window, or for a yes only they can give.

Why: the person, 11 Dec 2026: "my concern is if a session ask a question it will end up in notion but
it may show a prompt and and the session might be blocked". A question box (AskUserQuestion) stops
the session until it is answered, and while it waits it reads no messages, so a box opened while the
person is in another window stalls the session and everyone queued behind it. Measured 8 to 11 Dec
2026: 127 boxes in 18 sessions, 31 opened more than 15 minutes after the person's last input in that
window.

What this checks: a PreToolUse hook on AskUserQuestion, for every fleet role (admiral, orchestrator,
lane, checker, by the session's orca record) in a project whose `.claude/orca-strator.json` has a
`questionsLog` key (a project without it, and a session outside the fleet, are not touched). It reads
the session's transcript for the person's last input in this window: a typed or queued message, a
box answer, a slash or ! command they typed (not one a scheduled task fired), or a button a plugin
pressed for them (`answer_first_hook.is_person_input`). When that is more than PRESENCE_MINUTES old, the box
is refused, and the refusal names the way out: record the question in the project's decision channel
with its five parts, say one line, and carry on with the recommended answer (or other work, when the
work cannot go on without the answer).

Exceptions, stated in the question text so they can be checked:
- `Rule-required: merge #N`, `Rule-required: release <what>`, `Rule-required: email <recipient>` or
  `Rule-required: access <account>`: a yes the project's rules say only the person can give in a
  box. It opens at any time. The thing it is for must follow the label (`#1234` for a merge), because
  the same label also switches off system_first.py. Whether this window may ask it at all (an
  orchestrator at once; a lane or checker only while the person is typing there) stays a written
  rule.
- `No default: <why>` (money, real email, access, red-class, data deleted, renamed, rewritten or
  moved): no recommended answer may be built on, but it still needs the person present; otherwise
  it is recorded with Blocks work and the session goes on with anything else. The refusal says so.

No attempt limit: there is always a legal next step. Never breaks a box: any error, a missing or
unreadable transcript, or no config lets it through (exit 0) and goes to stderr.

Usage by hand:
    presence.py --transcript <path> [--minutes N]   prints the minutes since the person's last input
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

PRESENCE_MINUTES = 15
FLEET_ROLES = ("admiral", "orchestrator", "lane", "checker")
CONFIG_NAME = os.path.join(".claude", "orca-strator.json")
RULE_REQUIRED = re.compile(
    r"(?i)\brule-required:\s*(?:merge\s+#\d+|release\s+\S+|e-?mail\s+\S+|access\s+\S+)")
NO_DEFAULT = re.compile(r"(?i)\bno default:\s*\S")


def err(msg):
    try:
        print(f"orca-fleet presence: {msg}", file=sys.stderr)
    except OSError:
        pass


def project_config(cwd):
    p = Path(cwd or os.getcwd()).resolve()
    for d in [p] + list(p.parents):
        f = d / CONFIG_NAME
        if f.is_file():
            try:
                cfg = json.loads(f.read_text())
                return cfg if isinstance(cfg, dict) else {}
            except (OSError, ValueError):
                return {}
    return {}


def last_input_at(transcript_path):
    """Epoch seconds of the person's last input in the transcript; 0.0 when the transcript has
    entries but none of theirs; None when it cannot be read."""
    if not transcript_path:
        return None
    try:
        import answer_first_hook as af
        import transcript as tr
        entries = af.read_entries(transcript_path)
    except Exception:
        return None
    if not entries:
        return None
    for i in range(len(entries) - 1, -1, -1):
        if af.is_person_input(entries, i):
            dt = tr.parse_time(entries[i].get("timestamp"))
            return dt.timestamp() if dt else None
    return 0.0


def _role(sid):
    if not sid:
        return None
    try:
        import session_record as sr
        rec = sr.load(sid) or {}
        return rec.get("role") or sr.role_of(rec.get("name") or "")
    except Exception:
        return None


def exempt(tool_input):
    """A box with a Rule-required label for the thing it is for, in any question's text."""
    for q in (tool_input or {}).get("questions") or []:
        if isinstance(q, dict) and RULE_REQUIRED.search(str(q.get("question") or "")):
            return True
    return False


def _no_default(tool_input):
    return any(isinstance(q, dict) and NO_DEFAULT.search(str(q.get("question") or ""))
               for q in (tool_input or {}).get("questions") or [])


def _channel(cfg):
    d = cfg.get("decisions")
    if isinstance(d, str) and d.strip():
        return d.strip()
    if isinstance(d, dict):
        for k in ("description", "where", "path", "name"):
            if isinstance(d.get(k), str) and d[k].strip():
                return d[k].strip()
    return "the project's decision channel (the decision list the rules file names, else the open-items file)"


def on_box(data, now=None):
    """PreToolUse on AskUserQuestion: the reason to refuse the box, or None."""
    cfg = project_config(data.get("cwd"))
    if "questionsLog" not in cfg:
        return None
    if _role(data.get("session_id")) not in FLEET_ROLES:
        return None
    tool_input = data.get("tool_input") or {}
    if exempt(tool_input):
        return None
    at = last_input_at(data.get("transcript_path"))
    if at is None:
        return None
    now = now or time.time()
    minutes = (now - at) / 60.0
    if minutes <= PRESENCE_MINUTES:
        return None
    since = "no input from them in this transcript" if at == 0.0 else f"their last input was {int(minutes)} minutes ago"
    way = (f"Record it in {_channel(cfg)} with its five parts (Context, Why asking, Concept, Suggestion, "
           "Blocks), say it in one line (to your reporter, or to the person in your next status), and carry on")
    if _no_default(tool_input):
        way += (" with anything that does not depend on the answer: a No default question is never built on, "
                "so mark it as blocking work")
    else:
        way += " with the recommended answer where it can be undone, or with other work if it blocks"
    return (f"orca-fleet presence: the person is not in this window ({since}; a box opens only within "
            f"{PRESENCE_MINUTES} minutes of it). A box here would stop this session until they come back. "
            f"{way}. A yes only the person can give still opens at any time: put `Rule-required: merge #N` "
            "(or release <what>, email <recipient>, access <account>) in the question.")


def main(argv=None):
    if argv is None and not sys.stdin.isatty() and len(sys.argv) == 1:
        try:
            data = json.loads(sys.stdin.read() or "{}")
            why = on_box(data) if isinstance(data, dict) else None
            if why:
                print(why, file=sys.stderr)
                return 2
        except Exception:
            err("failed: " + traceback.format_exc().replace("\n", " | "))
        return 0
    p = argparse.ArgumentParser(description="Minutes since the person's last input in a transcript.")
    p.add_argument("--transcript", required=True)
    a = p.parse_args(argv)
    at = last_input_at(a.transcript)
    if at is None:
        print("unreadable")
        return 2
    if at == 0.0:
        print("no input from the person")
        return 1
    m = (time.time() - at) / 60.0
    print(f"{m:.1f} minutes since the person's last input ({'box allowed' if m <= PRESENCE_MINUTES else 'box refused'})")
    return 0 if m <= PRESENCE_MINUTES else 1


if __name__ == "__main__":
    sys.exit(main())
