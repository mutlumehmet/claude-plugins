#!/usr/bin/env python3
"""Queue gate: an order to a busy lane is refused unless it says why it must wait there.

Why: an orchestrator handed new work to a lane that was busy with another item instead of starting
a parallel lane, and the person found out only when nothing moved ("why you did not spawn a lane on
parallel and waiting"). Nine times between 3 Nov and 11 Dec 2026, across fleets and the Admiral.
The rule was rewritten three times in the conduct skill (parallel by default, never queue behind a
question box, lane_load.py), and it kept failing, because it was prose, or a script run by hand in a
status round, never at the moment the order is sent. lane_load.py reads only orders-file lines,
never an order sent by message, and the default `maxQueuedBuildsPerLane` of 1 allowed exactly the
queued build that went wrong. This hook runs on the send itself.

PreToolUse hook on SendMessage. A message is an ORDER when all hold:
  - the sender is an orchestrator or the Admiral (its session record role, else its name);
  - the target (`to`: a `uds:` address, a session id or a session name) is a live lane;
  - the message names at least one item id (the config's `itemLog.idPattern`, plus the generic
    `<letters>-<digits>` form) that is not the lane's current work.
The lane's current work is every open row of `## Work in flight` in its state file (DONE, MERGED,
DROPPED, CLOSED and MOVED rows left out); a named id that appears in one of those rows is current
work, so a correction or a follow-up to the lane's own item always goes through.

The lane is BUSY when peers shows it busy (the session's live `status`), or when its Work in flight
has a started row (started, building, in progress, on it) for an item the message does not name.

A busy lane's order is REFUSED (exit 2) unless the message has a line `waits: <reason>` with one of
the reasons lane_load.py allows: `overlap <branch>`, `single-writer: <name>` (merge-lock, fixture,
production, or a `singleWriter` name from the config), `hold: <rule>`, `budget`, `seat`. A free text
reason ("lane is busy", "kept serial") is not one: it is the excuse the miss was made of. The way out
is to start a new lane, or to send to an idle one.

Not an order, never read: a message with no item id ("Close now", "orders updated", "reports-to"),
a message to a checker, another orchestrator or a subagent, and a message whose first line starts
with `FYI:` (news about an item, with no work in it; an FYI that carries work is the very miss this
gate exists for).

Config (`.claude/orca-strator.json`): `queueGate: false` switches the gate off for the project. When
the lane's fleet sets `maxQueuedBuildsPerLane` above 0 (the default is 0), the project has chosen to
queue and the gate lets the order through. Anything unexpected (no config, no record, a read error)
lets the send through: the gate never breaks a message on an error of its own.

Usage:
    queue_gate.py            PreToolUse hook (reads the hook JSON on stdin)
    queue_gate.py --check --to <address or name> --message-file <file> [--session <sender id>]
                             the same decision for a draft, printed; exit 2 when it would be refused
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves it out

SENDER_ROLES = ("orchestrator", "admiral")
WAITS_LINE = re.compile(r"(?im)^\W*waits\s*:\s*(.+?)\s*$")
FYI_FIRST = re.compile(r"(?i)^\W*fyi\s*:")
ALLOWED_WAITS = "overlap <branch>, single-writer: <name>, hold: <rule>, budget, seat"

REASON = ("Queue gate: {lane} is busy ({why}). This order names {items}, which {verb} not its current "
          "work. Start a new lane for {them} (or send to an idle one) and tell the person which lane "
          "took it. If it truly must wait for this lane, add a line `waits: <reason>` with one of: "
          + ALLOWED_WAITS + ". Free text such as 'lane is busy' is not a reason. "
          "(orca-fleet conduct, Parallel by default; maxQueuedBuildsPerLane is {cap}.)")


# ---------- reading (tests replace these) ----------

def load_config(cwd, session_id):
    import item_backlinks
    try:
        return item_backlinks.load_config(cwd, session_id)
    except (OSError, ValueError):
        return None, {}


def id_pattern(cfg):
    import item_backlinks
    own = ((cfg or {}).get("itemLog") or {}).get("idPattern")
    return f"(?:{own})|(?:{item_backlinks.GENERIC_ID})" if own else item_backlinks.GENERIC_ID


def sender_role(session_id):
    import session_record as sr
    rec = (sr.load(session_id) or {}) if session_id else {}
    if not rec:
        try:
            import reporting
            rec = reporting.this_session() or {}
        except Exception:
            rec = {}
    return rec.get("role") or sr.role_of(rec.get("name") or "")


def find_target(to):
    """(name, live status, orca record) of the live session `to` names, or None."""
    import fleets
    import reporting
    import session_record as sr
    to = (to or "").strip()
    if not to:
        return None
    live = fleets.live_sessions()
    hits = []
    if to.startswith("uds:"):
        sock = to[len("uds:"):]
        hits = [r for r in live if r.get("messagingSocketPath") == sock]
    if not hits:
        hits = fleets.find_session(re.sub(r"\s*\[[0-9a-f]{4,}\]$", "", to), live)
    if len({r.get("sessionId") for r in hits}) != 1:
        return None
    rec = hits[0]
    name = reporting.identity(rec)["name"]
    return name, rec.get("status") or "", sr.load(rec["sessionId"]) or {}


def state_text(name, record, cwd):
    import session_record as sr
    path = record.get("stateFile")
    if not path:
        try:
            path = sr.state_file_for(name, record.get("cwd") or cwd)
        except Exception:
            path = None
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace") if path else ""
    except OSError:
        return ""


def fleet_cap(cfg, fleet):
    """(cap, single-writer names) for the lane's fleet."""
    import lane_load
    rows = lane_load.fleet_list(cfg or {}, fleet if fleet and (cfg or {}).get("fleets", {}).get(fleet) else None)
    if not rows:
        rows = lane_load.fleet_list(cfg or {})
    _, _, cap, writers = rows[0] if rows else (None, None, 0, set())
    return cap, writers


# ---------- deciding ----------

def work_rows(text):
    """Open rows of `## Work in flight`."""
    import lane_load
    rows, inside = [], False
    for line in re.sub(r"<!--.*?-->", "", text or "", flags=re.S).splitlines():
        if line.startswith("## "):
            inside = line.strip().lower() == "## work in flight"
            continue
        if inside and re.match(r"^\s*[-*]\s+\S", line) and not lane_load.DONE_WORDS.match(lane_load.fields(line)[0]):
            rows.append(line.strip())
    return rows


def decide(message, sender, target, cfg, cwd=None):
    """None to let it through, else the refusal text. `target` is (name, status, record) or None."""
    import item_backlinks
    import lane_load
    import session_record as sr
    if (cfg or {}).get("queueGate") is False:
        return None
    if sender not in SENDER_ROLES or not target or not isinstance(message, str):
        return None
    name, status, record = target
    if (record.get("role") or sr.role_of(name or "")) != "lane":
        return None
    if FYI_FIRST.match(message.lstrip().split("\n", 1)[0]):
        return None
    named = item_backlinks.ids_in(message, id_pattern(cfg))
    if not named:
        return None
    rows = work_rows(state_text(name, record, cwd))
    new = [i for i in named if not any(lane_load.id_in(i, r) for r in rows)]
    if not new:
        return None
    started_other = [lane_load.item_of(lane_load.fields(r)[0]) for r in rows
                     if lane_load.STARTED.search(r) and not any(lane_load.id_in(i, r) for i in named)]
    busy = []
    if status == "busy":
        busy.append("peers shows it busy")
    if started_other:
        busy.append("started: " + ", ".join(started_other[:4]))
    if not busy:
        return None
    cap, writers = fleet_cap(cfg, record.get("fleet"))
    if cap and cap > 0:
        return None
    m = WAITS_LINE.search(message)
    if m and lane_load.wait_allowed(m.group(1), writers):
        return None
    items = ", ".join(new[:6]) + (f" and {len(new) - 6} more" if len(new) > 6 else "")
    return REASON.format(lane=name, why="; ".join(busy), items=items, verb="is" if len(new) == 1 else "are",
                         them="it" if len(new) == 1 else "them", cap=cap)


def hook_main(stdin_text):
    data = json.loads(stdin_text or "{}")
    if not isinstance(data, dict) or data.get("tool_name") not in (None, "SendMessage"):
        return 0, None
    ti = data.get("tool_input") or {}
    msg, to = ti.get("message"), ti.get("to")
    if not isinstance(msg, str) or not isinstance(to, str):
        return 0, None
    sid, cwd = data.get("session_id"), data.get("cwd")
    if sender_role(sid) not in SENDER_ROLES:
        return 0, None
    _, cfg = load_config(cwd, sid)
    if not cfg:
        return 0, None
    why = decide(msg, sender_role(sid), find_target(to), cfg, cwd)
    return (2, why) if why else (0, None)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--to")
    ap.add_argument("--message-file")
    ap.add_argument("--session")
    args = ap.parse_args(argv)
    if args.check:
        msg = Path(args.message_file).read_text() if args.message_file else sys.stdin.read()
        data = {"tool_name": "SendMessage", "session_id": args.session, "cwd": os.getcwd(),
                "tool_input": {"to": args.to, "message": msg}}
        code, why = hook_main(json.dumps(data))
        print(why or "queue gate: lets it through")
        return code
    try:
        code, why = hook_main(sys.stdin.read())
        if why:
            print(why, file=sys.stderr)
        return code
    except BaseException:  # never break a send on an error of this check
        import traceback
        print("orca-fleet queue gate: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
