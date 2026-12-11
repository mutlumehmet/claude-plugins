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
  - the message names item ids (the project's own: `queueGate.idPattern`, else `itemLog.idPattern`,
    else the generic `<letters>-<digits>` form) and NONE of them is the lane's current work.
The lane's current work is, among the open rows of `## Work in flight` in its state file (DONE,
MERGED, DROPPED, CLOSED and MOVED rows left out): every id in a started row (started, building, in
progress, on it; "not started" is not), and the first id of every row. A mention further along a log
row is history. A message whose ids are all current work goes through (a correction, an answer, a
follow-up), and so does one led by a current id that names at most one other item in passing
("IT-9: rebase, IT-8 merged first"). One led by a current id that adds two or more new items is an
order of new work (the 11 Dec case named one item the lane held and nine it did not).

The lane is BUSY when its Work in flight has a started row, or when peers shows it busy (the
session's live `status`) and it has any open row. A lane busy with no rows at all is a new lane on
its brief, and a lane whose state file cannot be read is unknown: both let the send through.

A busy lane's order is REFUSED (exit 2) unless the message has a line `waits: <reason>` with one of
the reasons lane_load.py allows, in their exact form: `overlap <branch>` (naming a branch),
`single-writer: <name>` (merge-lock, fixture, production, or a `singleWriter` name from the config),
`hold: <rule>` citing the rule (a file:line, a link or a date), `budget`, `seat`. A free text reason
("lane is busy", "hold: lane is busy", "kept serial") is not one: it is the excuse the miss was made of. The way out
is to start a new lane, or to send to an idle one.

Not an order, never read: a message with no item id ("Close now", "orders updated", "reports-to"),
a message to a checker, another orchestrator or a subagent, and a message whose first line starts
with `FYI:` (news about an item, with no work in it; an FYI that carries work is the very miss this
gate exists for).

Config (`.claude/orca-strator.json`): `queueGate: false` switches the gate off for the project;
`queueGate: {"idPattern": "<regex>"}` names the ids orders carry when they are not (only) the item
log's. When the lane's fleet (or, for a lane with no fleet, the top level) sets
`maxQueuedBuildsPerLane` above 0 (the default is 0), the project has chosen to queue and the gate
lets the order through. Anything unexpected (no config, no record, a read error)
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
MAX_MENTIONS = 1  # other items a message led by the lane's own item may name in passing
WAITS_LINE = re.compile(r"(?im)^\W*waits\s*:\s*(.+?)\s*$")
FYI_FIRST = re.compile(r"(?i)^\W*fyi\s*:")
ALLOWED_WAITS = "overlap <branch>, single-writer: <name>, hold: <rule>, budget, seat"

REASON = ("Queue gate: {lane} is busy ({why}). This order names {items}, which {verb} not the lane's "
          "current work. Start a new lane for {them} (or send to an idle one) and tell the person which lane "
          "took it. If it truly must wait for this lane, add a line `waits: <reason>` with one of: "
          + ALLOWED_WAITS + " (overlap names the branch, hold: cites its rule as file:line, a link or a "
          "date). 'lane is busy' is not a reason. News with no work in it starts with `FYI:`. "
          "(orca-fleet conduct, Parallel by default; maxQueuedBuildsPerLane is {cap}.)")


# ---------- reading (tests replace these) ----------

def load_config(cwd, session_id):
    import item_backlinks
    try:
        return item_backlinks.load_config(cwd, session_id)
    except (OSError, ValueError):
        return None, {}


def id_pattern(cfg):
    """The ids an order names: `queueGate.idPattern`, else `itemLog.idPattern`, else the generic form.
    Only the project's own ids: the generic `<letters>-<digits>` form also matches ADR-0342, UTF-8 and
    SHA-256, and would make every answer to a busy lane look like an order."""
    import item_backlinks
    gate = (cfg or {}).get("queueGate")
    own = (gate.get("idPattern") if isinstance(gate, dict) else None) or ((cfg or {}).get("itemLog") or {}).get("idPattern")
    return own or item_backlinks.GENERIC_ID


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
    """The lane's state file, or None when it cannot be read (the gate then lets the send through)."""
    import session_record as sr
    path = record.get("stateFile")
    if not path:
        try:
            path = sr.state_file_for(name, record.get("cwd") or cwd)
        except Exception:
            path = None
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace") if path else None
    except OSError:
        return None


def fleet_cap(cfg, fleet):
    """(cap, single-writer names) for the lane's fleet."""
    import lane_load
    cfg = cfg or {}
    if fleet and (cfg.get("fleets") or {}).get(fleet) is not None:
        rows = lane_load.fleet_list(cfg, fleet)
        if rows:
            return rows[0][2], rows[0][3]
    cap = cfg.get("maxQueuedBuildsPerLane", 0)  # a lane with no fleet: the top-level cap, never a fleet's
    return (cap if isinstance(cap, int) and cap >= 0 else 0), lane_load.writer_names(cfg.get("singleWriter"))


CITED = re.compile(r"\S+\.\w+:\d+|\S+#\S+|\b\d{1,2}\s+[A-Z][a-z]{2}\b|\b\d{4}-\d{2}-\d{2}\b")
BRANCHLIKE = re.compile(r"\S+/\S+")


def wait_ok(value, writers):
    """lane_load's reasons, held to their exact form here: `overlap` names the branch it overlaps,
    `hold:` cites its rule (a file:line, a link, or a date). Otherwise `hold: lane is busy` would carry
    the very excuse the gate refuses."""
    import lane_load
    v = (value or "").strip()
    if not lane_load.wait_allowed(v, writers):
        return False
    low = v.lower()
    if low.startswith("overlap"):
        return bool(BRANCHLIKE.search(v))
    if low.startswith("hold"):
        return bool(CITED.search(v.split(":", 1)[1]))
    return True


# ---------- deciding ----------

def current_ids(rows, named, pattern):
    """The named ids that are the lane's current work: in a started row, or the first id of an open
    row. A mention further along a log row (a TOLD line, a dated note) is history, not current work."""
    import item_backlinks
    import lane_load
    out = []
    for i in named:
        for r in rows:
            if lane_load.STARTED.search(r) and lane_load.id_in(i, r):
                out.append(i)
                break
            first = item_backlinks.ids_in(r, pattern)[:1]
            if first and first[0] == i:
                out.append(i)
                break
    return out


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
    pattern = id_pattern(cfg)
    named = item_backlinks.ids_in(message, pattern)
    if not named:
        return None
    text = state_text(name, record, cwd)
    if text is None:
        return None  # no readable state: the gate cannot tell current work from new, so it lets it through
    rows = work_rows(text)
    current = current_ids(rows, named, pattern)
    new = [i for i in named if i not in current]
    if not new:
        return None  # the lane's own work: a correction, an answer, a follow-up
    if named[0] in current and len(new) <= MAX_MENTIONS:
        return None  # led by the lane's own item, with another item named in passing ("IT-9: rebase, IT-8 merged")
    started_other = [r for r in rows if lane_load.STARTED.search(r)]
    busy = []
    if status == "busy" and rows:  # busy with no recorded work at all: a new lane on its brief
        busy.append("peers shows it busy")
    if started_other:
        heads = [(item_backlinks.ids_in(r, pattern)[:1] or [lane_load.item_of(lane_load.fields(r)[0])])[0]
                 for r in started_other]
        busy.append("started: " + ", ".join(heads[:4]))
    if not busy:
        return None
    cap, writers = fleet_cap(cfg, record.get("fleet"))
    if cap and cap > 0:
        return None
    m = WAITS_LINE.search(message)
    if m and wait_ok(m.group(1), writers):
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
