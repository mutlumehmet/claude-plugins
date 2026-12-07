#!/usr/bin/env python3
"""The answer to "what's the state?", built only from this session's own state file.

Usage: state_answer.py [--with-handoff] [--cwd <dir>] [--session <id>]
       state_answer.py --check <reply file or ->     exit 1 unless the draft reply starts with this
                                                    answer's Waiting on you block

`--session <id>` reads that session id's record instead of finding this session from its process
ancestors (state_prompt_hook.py passes the id Claude Code gives a hook).

It reads the state file named in this session's record (`~/.config/orca-strator/records/<id>.json`,
see session_record.py), and with --with-handoff also this session's own newest handoff note
(`<files.handoffDir>/handoff-<base slug>[-<n>].md`). It never reads another session's files,
orca-peers or any window. Paste its output as the start of the reply and add nothing above it.

It prints, in this order:
  **Waiting on you**          rows with a `resumes: <item>` key (this session's own item stops until
                              the person answers), and every keyless row the person still owes (in
                              "Waiting on their yes", or starting "Reply yes to"), labelled
                              "(no resumes: key yet)" until it is keyed.
  Source: <paths> read <UTC time>
  **In hand**                 open asks, work in flight, drafts not sent (at most CAP rows).
  Sent to other sessions:     every "Questions to others" row and every row with `to: <session>`,
                              "Sent to <session>: <question>, our work continues", or "our work
                              stops at <item>" with `resumes:`. Never blocking.
  Handed on, not ours:        rows with `owner: <another session or someone else>` in any section
                              (Waiting on their yes too), and the "Handed on, not ours" section.
                              The person is never handed on.

Row keys: a field of a `- a | b | c` row (or of an indented continuation line under it) that is
exactly `resumes: <item>`, `to: <session>` or `owner: <who>`, short and without quotes. `to:` needs
a name (a capital or a digit first); `owner:` takes any value, lowercase too ("owner: a plugin PR
(Admiral)"), because a row that names its owner is never the person's to answer. A row whose
first field starts with a status word (DONE, ANSWERED, CLOSED, RESOLVED, DROPPED, or the same
capitalised, followed by `:`, `~` or a space; never "Done when") and has no `resumes:` is left out
and counted.

The person: `owner:` values "the person", "person", "you", or a name in `stateFile.personNames` of
the project's `.claude/orca-strator.json`, also with a note in brackets after it ("Alex (own test)").

Exit code: 0, or 1 when this session has no state file (the first line still says so) or --check fails.
"""

import argparse
import json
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
NO_KEY = "(no resumes: key yet)"
CAP = 15
KEY = re.compile(r"^\s*(resumes|to|owner):\s+([^\"'“”‘’]{1,60}?)\s*$", re.I)
STATUS_WORDS = ("done", "answered", "closed", "resolved", "dropped")
OURS = {"me", "us", "ours", "this session", "self"}
PERSON = {"the person", "person", "you"}
NOT_RECORDED = "owner not recorded"
TRUNC = " [...]"  # the end of a row shortened by fit()
ROW_MAX = 300  # fit() shortens each Waiting on you row to this many characters
ROW_KEY = 80  # a row matches by its first ROW_KEY characters (a shortened row by what is left)

# section heading (lowercase prefix) -> kind; longer prefixes first
SECTIONS = [
    ("waiting on the person's yes", "owed"), ("waiting on their yes", "owed"),
    ("waiting on the person", "owed"),
    ("open asks", "Asked"), ("asked by the person", "Asked"), ("work in flight", ""),
    ("drafts not sent", "Draft not sent"),
    ("questions to others", "sent"), ("sent to other sessions", "sent"),
    ("handed on", "handed"),
]


def section_kind(head):
    return next((k for p, k in SECTIONS if head.startswith(p)), None)


def key_of(field):
    """(key, value) when the whole field is a key field, else None. `to:` needs a name (a capital or
    digit first), so prose like "to: do after lunch" stays text. `owner:` takes any value: on 7 Dec
    2026 a row `owner: a plugin PR (Admiral)` in Waiting on their yes was read as text and printed
    under Waiting on you."""
    m = KEY.match(field)
    if not m:
        return None
    k, v = m.group(1).lower(), m.group(2).strip()
    if v.endswith("?"):
        return None
    if k == "to" and not (v[:1].isupper() or v[:1].isdigit() or v.lower() in PERSON):
        return None
    return k, v


def parse_row(line):
    """(fields without keys, {key: value}) for one row: `- a | b` or `| a | b |`."""
    s = line.strip()
    if s.startswith("|"):
        s = s.strip("|")
    elif s.startswith("-"):
        s = s[1:]
    fields, keys = [], {}
    for f in s.split("|"):
        kv = key_of(f)
        if kv:
            keys[kv[0]] = kv[1]
        elif f.strip():
            fields.append(f.strip())
    return fields, keys


def is_closed(fields, keys):
    """The first field opens with a status word: `DONE ...`, `ANSWERED: ...`, `Closed ~...`,
    `Done 14:05`. Never "Done when", a lowercase word, a later field, or a row with resumes:."""
    if keys.get("resumes") or not fields:
        return False
    first = fields[0].lstrip("*_ ")
    if first.lower().startswith("done when"):
        return False
    for w in STATUS_WORDS:
        for form in (w.upper(), w.capitalize()):
            if not first.startswith(form):
                continue
            rest = first[len(form):]
            if rest == "" or rest[0] in ":~":
                return True
            if rest[0] == " " and (form.isupper() or not rest[1:2].isalpha()):
                return True
    return False


def rows_of(text, table):
    """[(section heading lowercase, row text, is a table row)]. A `- ` row takes its indented
    continuation lines; with table, also table rows (separators left out) and `1. ` rows."""
    out, last = [], None
    for head, body in state_hook.sections(text):
        last = None
        for line in body.splitlines():
            s = line.strip()
            if not s:
                last = None
            elif table and s.startswith("|"):
                cells = [c.strip() for c in s.strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    out.append([head.lower(), s, True])
                last = None
            elif s.startswith("- "):
                out.append([head.lower(), s, False])
                last = out[-1]
            elif table and re.match(r"^\d+\.\s", s):
                out.append([head.lower(), "- " + s.split(".", 1)[1], False])
                last = out[-1]
            elif last is not None and line[:1] in (" ", "\t"):
                last[1] += " | " + s  # a continuation line of the same row
            else:
                last = None
    return [tuple(r) for r in out]


def person_names(cwd):
    root = sr.project_root(cwd) if cwd else None
    if not root:
        return set()
    try:
        cfg = json.loads((root / sr.CONFIG_NAME).read_text())
    except (OSError, ValueError):
        return set()
    got = (cfg.get("stateFile") or {}).get("personNames") or []
    return {n.strip().lower() for n in got if isinstance(n, str)}


def owner_kind(owner, own_name, people):
    """'ours', 'person' or 'other'."""
    if not owner:
        return "ours"
    o = owner.strip().lower()
    bare = re.sub(r"\s*\([^()]*\)$", "", o)  # "alex (own test)" -> "alex"
    if o in OURS or bare in OURS:
        return "ours"
    if o in PERSON or o in people or bare in PERSON or bare in people:
        return "person"
    if own_name and (names.parse(owner)[0].lower() == names.parse(own_name)[0].lower()
                     or sr.same_line(own_name, owner)):
        return "ours"
    return "other"


def owes_yes(fields):
    first = (fields[0] if fields else "").lstrip("\"'“*_ ")
    return first.lower().startswith("reply yes to")


def classify(text, own_name, table=False, origin="", people=()):
    """{waiting, in_hand, sent, handed, closed} lists of printable lines from one file."""
    res = {"waiting": [], "in_hand": [], "sent": [], "handed": [], "closed": 0}
    tag = f" ({origin})" if origin else ""
    people = set(people)
    headers = set()
    for head, line, table_row in rows_of(text, table):
        fields, keys = parse_row(line)
        if table_row and head not in headers:  # the first table row of a section is its header
            headers.add(head)
            continue
        if not fields and not keys:
            continue
        if fields and fields[0].startswith("<") and fields[0].endswith(">"):
            continue  # an unfilled template example
        kind = section_kind(head)
        if kind is None:
            continue  # decisions, rules, standing yeses, reviewed: not part of the state answer
        if is_closed(fields, keys):
            res["closed"] += 1
            continue
        owner = owner_kind(keys.get("owner"), own_name, people)
        body = " | ".join(fields)
        if kind == "handed" or owner == "other":
            res["handed"].append(f"- {keys.get('owner') or NOT_RECORDED}: {body}{tag}")
        elif "to" in keys or kind == "sent":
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
            res["waiting"].append(f"- {body} (our {keys['resumes']} stops until you answer){tag}")
        elif kind == "owed" or owes_yes(fields):
            res["waiting"].append(f"- {body} {NO_KEY}{tag}")
        else:
            res["in_hand"].append(f"- {kind + ': ' if kind else ''}{body}{tag}")
    return res


def newest_handoff(state_path, own_name, cwd):
    """This session's own newest handoff note, or None. Matches only its own base slug."""
    root = sr.project_root(cwd)
    slug = sr.base_slug(own_name or "")
    if not root or not slug:
        return None
    try:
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


def answer(state_path, own_name=None, handoff=None, now=None, people=(), cap=CAP):
    """(text, exit code). own_name defaults to the state file's `# State: <name base>` line."""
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
    res = classify(text, own_name, people=people)
    sources = [str(state_path)]
    if handoff:
        try:
            note = classify(Path(handoff).read_text(encoding="utf-8", errors="replace"), own_name,
                            table=True, origin=f"handoff note {Path(handoff).name}", people=people)
            for k in ("waiting", "in_hand", "sent", "handed"):
                res[k] += note[k]
            res["closed"] += note["closed"]
            sources.append(str(handoff))
        except OSError as e:
            sources.append(f"{handoff} (unreadable: {e.strerror})")
    out = [WAITING] + res["waiting"] if res["waiting"] else [NOTHING]
    out.append(f"Source: {', '.join(sources)} read {stamp}")
    in_hand = res["in_hand"]
    out += ["**In hand**"] + (in_hand[:cap] or ["- nothing recorded"])
    if len(in_hand) > cap:
        out.append(f"- ({len(in_hand) - cap} more in {', '.join(sources)})")
    out += ["Sent to other sessions:"] + (res["sent"] or ["- none"])
    out += ["Handed on, not ours:"] + (res["handed"] or ["- none"])
    if res["closed"]:
        out.append(f"({res['closed']} done, answered or closed row(s) left out)")
    return "\n".join(out), 0


def _row_key(row):
    return (row[:-len(TRUNC)] if row.endswith(TRUNC) else row)[:ROW_KEY]


def same_row(got, want):
    """A reply line matches an answer row: the same text, or, for a row of 40 characters or more,
    the same first ROW_KEY characters (a row shortened by fit() matches by what is left of it)."""
    key = _row_key(want)
    return got == want or (len(key) >= 40 and got.startswith(key))


def check(reply, expected):
    """None when the reply starts with the expected Waiting on you block, else the reason.
    The block is its first line and every row before the Source line. The reply's Waiting on you
    rows are the `- ` lines right after its first line: each expected row must be among them, and
    none may be added (another session's item listed as waiting on the person is the failure this
    catches)."""
    got = [l.strip() for l in reply.splitlines() if l.strip()]
    lines = [l for l in expected.splitlines() if l.strip()]
    want = lines[:next((i for i, l in enumerate(lines) if l.startswith("Source: ")), len(lines))]
    if not got:
        return f"the reply is empty, expected {want[0]!r} first"
    if got[0] != want[0]:
        return f"first line is {got[0][:80]!r}, expected {want[0]!r}"
    rows = []
    for l in got[1:]:
        if not l.startswith("- "):
            break
        rows.append(l)
    missing = [w for w in want[1:] if not any(same_row(g, w) for g in rows)]
    if missing:
        return f"{len(missing)} Waiting on you row(s) left out, first {missing[0][:80]!r}"
    extra = [g for g in rows if not any(same_row(g, w) for w in want[1:])]
    if extra:
        return (f"{len(extra)} Waiting on you row(s) added that are not in this session's state answer, "
                f"first {extra[0][:80]!r}")
    return None


def fit(text, limit, session_id=None):
    """The answer cut to at most `limit` characters for a hook's context: unchanged when it fits;
    else the Waiting on you block and the Source line, then a line saying how to get the rest; when
    that is still too long, each row shortened to ROW_MAX characters ending in TRUNC, and then only
    as many rows as fit, with a last row counting the ones left out. check() accepts the result."""
    if len(text) <= limit:
        return text
    lines = text.splitlines()
    i = next((k for k, l in enumerate(lines) if l.startswith("Source: ")), len(lines))
    head, rows = lines[0], lines[1:i]
    source = lines[i] if i < len(lines) else ""
    cmd = "state_answer.py" + (f" --session {session_id}" if session_id else "")
    tail = [source, f"(In hand, Sent to other sessions and Handed on are left out here: run {cmd} for them.)"]

    def joined(rs):
        return "\n".join([head] + rs + tail)
    if len(joined(rows)) <= limit:
        return joined(rows)
    rows = [r if len(r) <= ROW_MAX else r[:ROW_MAX - len(TRUNC)] + TRUNC for r in rows]
    if len(joined(rows)) <= limit:
        return joined(rows)
    kept = []
    for n, r in enumerate(rows):
        more = f"- ({len(rows) - n} more Waiting on you row(s) not shown: run {cmd})"
        if len(joined(kept + [r, more])) > limit:
            return joined(kept + [more])
        kept.append(r)
    return joined(kept)


def own_state(cwd, session_id=None):
    """(state file path, session name, cwd) of the session this script runs under, or of
    session_id when given (a hook knows its session id; its process ancestors are not needed)."""
    me = None if session_id else reporting.this_session()
    sid = session_id or (me or {}).get("sessionId")
    rec = sr.load(sid) if sid else {}
    name = (me or {}).get("name") or rec.get("name")
    path = rec.get("stateFile")
    if not path and name:
        guess = sr.state_file_for(name, cwd)
        path = str(guess) if guess and guess.is_file() else None
    return path, name, rec.get("cwd") or cwd


def main():
    ap = argparse.ArgumentParser(description="Answer a state question from this session's own state file.")
    ap.add_argument("--with-handoff", action="store_true", help="also read this session's own newest handoff note")
    ap.add_argument("--check", metavar="FILE", help="a draft reply (or - for stdin) to test before sending")
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--session", help="read this session id's record (default: this session)")
    a = ap.parse_args()
    path, name, cwd = own_state(a.cwd, a.session)
    if not path:
        print(f"{WAITING}: not known, this session has no state file. Create it with "
              f"state_hook.py --new \"<your session name>\", then run this again.")
        return 1
    note = newest_handoff(path, name, cwd) if a.with_handoff else None
    text, code = answer(path, name, note, people=person_names(cwd))
    if a.check:
        reply = sys.stdin.read() if a.check == "-" else Path(a.check).read_text(encoding="utf-8", errors="replace")
        why = check(reply, text)
        print(f"REJECTED: {why}. Run state_answer.py and paste its output first." if why else "OK")
        return 1 if why else 0
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
