#!/usr/bin/env python3
"""The answer to "what's the state?", built only from this session's own state file.

Usage: state_answer.py [--with-handoff] [--cwd <dir>]

It reads the state file named in this session's record (`~/.config/orca-strator/records/<id>.json`,
see session_record.py), and with --with-handoff also this session's own newest handoff note
(`<files.handoffDir>/handoff-<base slug>[-<n>].md`). It never reads another session's files,
orca-peers or any window. Paste its output as the start of the reply and add nothing above it.

It prints, in this order:
  **Waiting on you**          rows with a `resumes: <item>` key: this session's own item stops until
                              the person answers. Nothing else goes here.
  Source: <paths> read <UTC time>
  **In hand**                 open asks, yeses asked, work in flight, drafts not sent.
  Sent to other sessions:     every "Questions to others" row (and every row with `to:`), printed as
                              "Sent to <session>: <question>, our work continues", or
                              "our work stops at <item>" when the row has `resumes:`. Never blocking.
  Handed on, not ours:        rows with `owner: <someone else>` and the "Handed on, not ours" section.

Row keys (any field of a `- a | b | c` row may be one of them; templates/state.md documents them):
  resumes: <item>   this session's own work item that stops until the answer comes
  to: <session>     the question or work went to another session (it answers, not the person)
  owner: <who>      who owns the row; anyone but this session (or its predecessor) is handed on
Rows without keys keep working: they land under In hand, or under Sent to other sessions when they
sit in "Questions to others" (the first field is who it went to). A row whose field starts with
"answered", "done" or "closed" is left out and counted.

Exit code: 0, or 1 when this session has no state file (the first line still says so).
"""

import argparse
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves the folder out
import names  # noqa: E402
import reporting  # noqa: E402
import session_record as sr  # noqa: E402
import state_hook  # noqa: E402

WAITING = "**Waiting on you**"
NOTHING = f"{WAITING}: Nothing is waiting on this session."
KEY = re.compile(r"^\s*(resumes|to|owner)\s*:\s*(.*?)\s*$", re.I)
CLOSED = re.compile(r"^\s*(answered|done|closed)\b", re.I)
OURS = {"me", "us", "ours", "this session", "self"}

# state file section (lowercase prefix) -> where its rows go
IN_HAND = {"open asks": "Asked", "waiting on their yes": "Yes asked, our work continues without it",
           "work in flight": None, "drafts not sent": "Draft not sent"}
SENT = ("questions to others",)
HANDED = ("handed on",)
# handoff note sections (tables) -> where their rows go
NOTE_IN_HAND = {"waiting on the person's yes in this window": "Yes asked, our work continues without it",
                "waiting on the person": "Asked", "asked by the person in this window": "Asked"}
NOTE_SENT = ("sent to other sessions",)


def parse_row(line):
    """(fields without keys, {key: value}) for one `- a | b` list row or `| a | b |` table row."""
    s = line.strip()
    if s.startswith("|"):
        s = s.strip("|")
    elif s.startswith("-"):
        s = s[1:]
    fields, keys = [], {}
    for f in s.split("|"):
        m = KEY.match(f)
        if m and m.group(2):
            keys[m.group(1).lower()] = m.group(2)
        elif f.strip():
            fields.append(f.strip())
    return fields, keys


def is_ours(owner, own_name):
    if not owner:
        return True
    o = owner.strip().lower()
    if o in OURS:
        return True
    if not own_name:
        return False
    return names.parse(owner)[0].lower() == names.parse(own_name)[0].lower() or sr.same_line(own_name, owner)


def rows_of(text, table):
    """[(section heading lowercase, line, is a table row)] for every `- ` row, and with table also
    every table row (separator rows left out) and numbered `1. ` row."""
    out = []
    for head, body in state_hook.sections(text):
        for line in body.splitlines():
            s = line.strip()
            if table and s.startswith("|"):
                cells = [c.strip() for c in s.strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    continue  # the separator row
                out.append((head.lower(), s, True))
            elif s.startswith("- "):
                out.append((head.lower(), s, False))
            elif table and re.match(r"^\d+\.\s", s):
                out.append((head.lower(), "- " + s.split(".", 1)[1], False))
    return out


def classify(text, own_name, table=False, origin=""):
    """{waiting, in_hand, sent, handed, closed} lists of printable lines from one file."""
    res = {"waiting": [], "in_hand": [], "sent": [], "handed": [], "closed": 0}
    in_hand = NOTE_IN_HAND if table else IN_HAND
    sent = NOTE_SENT if table else SENT
    tag = f" ({origin})" if origin else ""
    headers = set()
    for head, line, table_row in rows_of(text, table):
        fields, keys = parse_row(line)
        if table_row:
            if head not in headers:  # the first table row of a section is its header
                headers.add(head)
                continue
        if not fields and not keys:
            continue
        if any(CLOSED.match(f) for f in fields):
            res["closed"] += 1
            continue
        if any(f.startswith("<") and f.endswith(">") for f in fields[:1]):
            continue  # an unfilled template example
        is_sent = head.startswith(sent) or "to" in keys
        is_handed = head.startswith(HANDED) or not is_ours(keys.get("owner"), own_name)
        if not is_sent and not is_handed and not any(head.startswith(k) for k in in_hand):
            continue  # decisions, rules, standing yeses, reviewed: not part of the state answer
        if is_handed:
            who = keys.get("owner") or "owner not recorded"
            res["handed"].append(f"- {who}: {' | '.join(fields)}{tag}")
        elif is_sent:
            if "to" in keys:
                who = keys["to"]
                rest = fields[1:] if fields and fields[0].lower() == who.lower() else fields
            elif table_row:  # handoff table: What | Sent to | Sent at | ...
                who, rest = (fields[1] if len(fields) > 1 else "another session"), fields[:1] + fields[2:]
            else:  # old state row: <who> | asked <time> | <question> | ...
                who, rest = (fields[0] if fields else "another session"), fields[1:]
            tail = f"our work stops at {keys['resumes']}" if keys.get("resumes") else "our work continues"
            res["sent"].append(f"- Sent to {who}: {' | '.join(rest)}, {tail}{tag}")
        elif keys.get("resumes"):
            res["waiting"].append(f"- {' | '.join(fields)} (our {keys['resumes']} stops until you answer){tag}")
        else:
            label = next((v for k, v in in_hand.items() if head.startswith(k)), None)
            res["in_hand"].append(f"- {label + ': ' if label else ''}{' | '.join(fields)}{tag}")
    return res


def newest_handoff(state_path, own_name, cwd):
    """This session's own newest handoff note, or None. Matches only its own base slug."""
    root = sr.project_root(cwd)
    slug = sr.base_slug(own_name or "")
    if not root or not slug:
        return None
    try:
        import json
        files = json.loads((root / sr.CONFIG_NAME).read_text()).get("files") or {}
    except (OSError, ValueError):
        files = {}
    d = root / (files.get("handoffDir") or ".")
    pat = re.compile(rf"^handoff-{re.escape(slug)}(-\d+)?\.md$")
    try:
        notes = [p for p in d.iterdir() if pat.match(p.name)]
    except OSError:
        return None
    return max(notes, key=lambda p: p.stat().st_mtime) if notes else None


def answer(state_path, own_name=None, handoff=None, now=None):
    """The full answer text. own_name defaults to the state file's `# State: <name base>` line."""
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%d %H:%M UTC")
    try:
        text = Path(state_path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return (f"{WAITING}: not known, the state file could not be read ({e.strerror}).\n"
                f"Source: {state_path} (unreadable) read {stamp}"), 1
    if not own_name:
        m = re.search(r"^# State:\s*(.+)$", text, re.M)
        own_name = m.group(1).strip() if m else None
    res = classify(text, own_name)
    sources = [str(state_path)]
    if handoff:
        try:
            note = classify(Path(handoff).read_text(encoding="utf-8", errors="replace"), own_name,
                            table=True, origin=f"handoff note {Path(handoff).name}")
            for k in ("waiting", "in_hand", "sent", "handed"):
                res[k] += note[k]
            res["closed"] += note["closed"]
            sources.append(str(handoff))
        except OSError as e:
            sources.append(f"{handoff} (unreadable: {e.strerror})")
    out = [WAITING] + res["waiting"] if res["waiting"] else [NOTHING]
    out.append(f"Source: {', '.join(sources)} read {stamp}")
    out += ["**In hand**"] + (res["in_hand"] or ["- nothing recorded"])
    out += ["Sent to other sessions:"] + (res["sent"] or ["- none"])
    out += ["Handed on, not ours:"] + (res["handed"] or ["- none"])
    if res["closed"]:
        out.append(f"({res['closed']} answered, done or closed row(s) left out)")
    return "\n".join(out), 0


def main():
    ap = argparse.ArgumentParser(description="Answer a state question from this session's own state file.")
    ap.add_argument("--with-handoff", action="store_true", help="also read this session's own newest handoff note")
    ap.add_argument("--cwd", default=os.getcwd())
    a = ap.parse_args()
    me = reporting.this_session()
    rec = sr.load(me["sessionId"]) if me else {}
    name = (me or {}).get("name") or rec.get("name")
    path = rec.get("stateFile")
    if not path and name:
        guess = sr.state_file_for(name, a.cwd)
        path = str(guess) if guess and guess.is_file() else None
    if not path:
        print(f"{WAITING}: not known, this session has no state file. Create it with "
              f"state_hook.py --new \"<your session name>\", then run this again.")
        return 1
    note = newest_handoff(path, name, rec.get("cwd") or a.cwd) if a.with_handoff else None
    text, code = answer(path, name, note)
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
