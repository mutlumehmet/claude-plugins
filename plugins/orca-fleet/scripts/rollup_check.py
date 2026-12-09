#!/usr/bin/env python3
"""Stop check for the Admiral's roll-up: the seat block must be fresh, whole and acted on.

Run by stop_checks.py (check "seats") for a session whose role is `admiral`, on a reply that is a
roll-up (it carries a `SEATS <n> <hash>` line, or says "roll-up" or "rollup" in its first 300
characters). It blocks unless:

1. Fresh and unfiltered: this session ran `successor.py --seats --rollup` in the last
   FRESH_SECONDS (by the tool call's own timestamp), and that command was not piped (`|`) into
   anything (grep, cut, head, tail, awk, sed ...). The block's output is taken from that call.
2. Whole: the reply holds every line of that block, from `SEATS <n> <hash>` to `END SEATS <hash>`,
   unchanged (leading list marks and spaces ignored).
3. Acted on: every ACTION line other than `ACTION none` has, below the block, a line starting
   "Order" or "Reason" that names its account (the id or the label) or, for a session line, the
   session; for a STALE line, a line that says "stale".

Why: on 8 and 9 Dec 2026 the Admiral's roll-ups narrowed the seat command with grep and cut until
the MOVE suffixes vanished, and four accounts sat past the weekly move line with nobody moved.

Fails open: anything it cannot read lets the reply through. The block budget is stop_checks.py's.
"""

import json
import os
import re
import sys
import time
from datetime import datetime

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FRESH_SECONDS = 15 * 60
TAIL_BYTES = 8 * 1024 * 1024
ROLLUP_WORD = re.compile(r"\broll-?up\b", re.I)
HEAD = re.compile(r"^SEATS (\d+) (\S+)", re.M)
CMD = re.compile(r"successor\.py\S*\s+--seats\b[^|;&]*--rollup|successor\.py\S*\s+--rollup\b")
ORDER_LINE = re.compile(r"^\s*(?:[-*>]\s*)?(?:\*\*)?(order|reason)\b", re.I)


def _epoch(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str))
    return ""


def piped(command):
    """True when the part of the command from successor.py on feeds a pipe."""
    i = command.find("successor.py")
    rest = command[i:] if i >= 0 else command
    return bool(re.search(r"(?<!\|)\|(?!\|)", rest))


def last_run(transcript_path, now=None, fresh=FRESH_SECONDS):
    """(command, output, at) of the newest `--seats --rollup` Bash call in the transcript tail, or None."""
    if not transcript_path:
        return None
    try:
        size = os.path.getsize(transcript_path)
        with open(transcript_path, "rb") as f:
            if size > TAIL_BYTES:
                f.seek(size - TAIL_BYTES)
                f.readline()
            raw = f.read()
    except OSError:
        return None
    calls, results = {}, {}
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if "tool_use" not in line and "tool_result" not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("isSidechain"):
            continue
        for c in (d.get("message") or {}).get("content") or []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use" and c.get("name") == "Bash":
                cmd = (c.get("input") or {}).get("command") or ""
                if CMD.search(cmd):
                    calls[c.get("id")] = (cmd, _epoch(d.get("timestamp")))
            elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
                results[c["tool_use_id"]] = _text(c.get("content"))
    now = now or time.time()
    best = None
    for tid, (cmd, at) in calls.items():
        if at is None or now - at > fresh:
            continue
        if best is None or at > best[2]:
            best = (cmd, results.get(tid, ""), at)
    return best


def block_of(output):
    """The lines from `SEATS <n> <hash>` to `END SEATS <hash>`, or []."""
    lines = output.splitlines()
    for i, l in enumerate(lines):
        m = HEAD.match(l.strip())
        if m:
            end = f"END SEATS {m.group(2)}"
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == end:
                    return [x.strip() for x in lines[i:j + 1]]
            return []
    return []


def _norm(line):
    return re.sub(r"^\s*(?:[-*>]\s+)?", "", line).strip().strip("`").strip()


def keys_of(action):
    """Words an Order or Reason line may name for this ACTION line (any one is enough)."""
    m = re.match(r"ACTION (MOVE|PAST WEEKLY STOP|FILLING|ORCHESTRATORS|STALE PLUGIN|STALE|SEATS UNREAD)\b:?\s*([^:]*)",
                 action)
    if not m:
        return ["action"]
    kind, who = m.group(1), m.group(2).strip()
    if kind == "STALE" or (kind == "STALE PLUGIN" and who.startswith("unknown")):
        return ["stale"]
    if kind == "SEATS UNREAD":
        return ["seat", "quota"]
    if kind == "STALE PLUGIN":
        return [who] if who else ["stale"]
    out = [who] if who else []
    p = re.match(r"(.+?) \((.+)\)$", who)
    if p:
        out = [p.group(1), p.group(2)]
    return out or ["action"]


def check(reply, run, now=None):
    """None, or the reason the roll-up fails."""
    if run is None:
        return ("Roll-up without a fresh seat block: run `successor.py --seats --rollup` (no pipe, nothing "
                "filtered) in this turn and paste its block whole, from SEATS to END SEATS.")
    cmd, output, _ = run
    if piped(cmd):
        return (f"Roll-up from filtered seat output (`{cmd[:120]}` feeds a pipe): run `successor.py --seats "
                "--rollup` with nothing after it and paste the block whole.")
    block = block_of(output)
    if not block:
        return ("The last `--seats --rollup` run printed no complete block (SEATS ... END SEATS): run it again "
                "and paste the block whole.")
    have = {_norm(l) for l in reply.splitlines()}
    missing = [l for l in block if _norm(l) not in have]
    if missing:
        return (f"The seat block is not whole in the reply: {len(missing)} line(s) missing or changed, first: "
                f"'{missing[0][:160]}'. Paste it unchanged, every line from '{block[0]}' to '{block[-1]}'.")
    tail = reply[reply.find(block[-1]) + len(block[-1]):] if block[-1] in reply else reply
    orders = [l.lower() for l in tail.splitlines() if ORDER_LINE.match(l)]
    unanswered = []
    for a in block:
        if not a.startswith("ACTION ") or a == "ACTION none":
            continue
        keys = [k.lower() for k in keys_of(a) if k]
        if not any(any(k in o for k in keys) for o in orders):
            unanswered.append(a)
    if unanswered:
        return (f"{len(unanswered)} ACTION line(s) with no order or reason, first: '{unanswered[0][:160]}'. Below "
                "the block, give each ACTION its own line starting 'Order' (the move you sent, to whom) or "
                "'Reason' (why not now), naming its account or session.")
    return None


def is_rollup(reply):
    """A roll-up: it carries a seat block header, or says roll-up in its opening (first 300 characters).
    A passing mention later in an ordinary reply does not count."""
    return bool(HEAD.search(reply) or ROLLUP_WORD.search(reply[:300]))


def check_reply(data, ctx):
    rec = ctx.get("record") or {}
    import session_record as sr
    role = rec.get("role") or sr.role_of(rec.get("name") or "")
    if role != "admiral":
        return None
    reply = ctx["reply"]()
    if not reply.strip() or not is_rollup(reply):
        return None
    return check(reply, last_run(data.get("transcript_path")))
