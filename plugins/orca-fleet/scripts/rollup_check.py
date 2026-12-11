#!/usr/bin/env python3
"""Stop check for the Admiral's roll-up: the seat block is fresh, whole and acted on, in the log.

Run by stop_checks.py (check "seats") for a session whose role is `admiral`. A reply is a roll-up
when the turn was started by the roll-up prompt (the cron's `/orca-fleet:admiral rollup`, stored
as a command message followed by the skill body ending `ARGUMENTS: rollup`, or the words "admiral
rollup") or the reply carries a `SEATS <n> <hash>` line. A typed prompt that starts as a roll-up request
("rollup", "admiral rollup", "full roll-up ...") counts too, and so does a reply with a hand-written
seat line (a line starting "Seats:" that names two or more accounts with a number, the shape of the
Admiral's old ROLLUP state rows). The state file itself is not read.
A turn ends at a Stop that went through (a `stop_hook_summary` with no Stop check error); a peer
message, task notification or compaction summary never starts a roll-up by its words. It blocks unless:

1. Fresh and unfiltered: this session ran `successor.py --seats --rollup --log` in the last
   FRESH_SECONDS (by the tool call's own timestamp) as a plain command: an optional `cd <dir> &&`
   in front, nothing after it but its own flags (no `|`, `;`, `&&`, `>` or `<(`, and no `--fleet`). The block is taken
   from that call's output, and its header hash must match the sha1 of the lines under it, so a
   block cut down by any route fails.
2. Whole, in the log: the output's last line, `LOGGED <time> <path>`, names the log file, and the
   entry under that file's heading `## Roll-up <time>` holds every line of that block, from
   `SEATS <n> <hash>` to `END SEATS <hash>`, unchanged.
3. Acted on: every ACTION line other than `ACTION none` has, below the block in that entry, its own
   line starting "Order" or "Reason" that names its account (the id or the label, as a whole word)
   or, for a session line, the session; for a STALE line, a line that says "stale". One line answers
   one ACTION line.
4. Not in the chat: the reply repeats no line of the block and none of those Order or Reason lines
   (an ask's own "Reason:" line may stand in both).
5. Overdue alerts named: every row `alerts.py overdue` lists (a check's ACTION row its owner has not
   acked within the check's overdueHours) has its id in the reply.

Why: on 8 and 9 Dec 2026 the Admiral's roll-ups narrowed the seat command with grep and cut until
the MOVE suffixes vanished, and four accounts sat past the weekly move line with nobody moved. So
the block was pasted whole into the chat until 10 Dec 2026, when the person said: "those are causing
to much noise, do you need to display why you render those?" The proof now lives in the log.

Fails open: a transcript it cannot read lets the reply through. The block budget is stop_checks.py's.
"""

import hashlib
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
HEAD = re.compile(r"^SEATS (\d+) ([0-9a-f]{8})\b", re.M)  # an unread block hashes its lines too
INVOKE = re.compile(r"^\s*(?:cd\s+\S+\s*&&\s*)?(?:\S*python3?\S*\s+(?:-I\s+)?)?\S*successor\.py[\"']?\s+--seats\b(?P<rest>.*)$",
                    re.S)
LOG_HEAD = "## Roll-up"  # successor.py's LOG_HEAD
LOGGED = re.compile(r"^LOGGED (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) (\S.*?)\s*$", re.M)
ORDER_LINE = re.compile(r"^\s*(?:[-*>]\s*)?(?:\*\*)?(order|reason)\b", re.I)
ROLLUP_PROMPT = re.compile(
    r"\A\s*(?:/?\S*admiral\s+|full\s+)?roll-?up\b"  # a typed prompt that IS a roll-up request: its first words
    r"|<command-name>/?(?:[\w-]+:)?admiral</command-name>\s*<command-args>\s*rollup\b",  # the cron's command
    re.I)
META_ROLLUP = re.compile(r"^ARGUMENTS:\s*rollup\b", re.I | re.M)  # the skill body after the cron's command
# A hand-written seat line, the shape of the Admiral's old ROLLUP state rows: a line that starts with
# "Seats:" and names two or more accounts with a number, e.g. "Seats: worke 17% 7d, work 91, workb 81".
SEAT_SUMMARY = re.compile(r"^\s*(?:[-*>]\s*)?(?:\*\*)?seats(?:\*\*)?\s*:(?:\*\*)?(?:[^\n]*?\b[a-z][\w()-]*\s+\d{1,3}\b%?){2}",
                          re.I | re.M)
NOT_A_PROMPT = ("<cross-session-message", "<task-notification", "<system-reminder", "[SYSTEM NOTIFICATION")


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


def plain_run(command):
    """True for a plain `successor.py --seats ... --rollup` call: nothing chained, piped or redirected,
    and no `--fleet` (it narrows the sessions named, which is for an orchestrator's own round)."""
    m = INVOKE.match(command or "")
    if not m:
        return False
    rest = m.group("rest")
    if "--rollup" not in rest.split() or "--fleet" in rest:
        return False
    return not re.search(r"[|;&<>`$]|\n", rest)


def _tail(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > TAIL_BYTES:
            f.seek(size - TAIL_BYTES)
            f.readline()
        return f.read().decode("utf-8", errors="replace")


def read_turn(transcript_path, now=None, fresh=FRESH_SECONDS):
    """(runs, prompt) or None when the transcript cannot be read. runs: [(command, output, at)] of
    every Bash call naming successor.py with --seats in the last `fresh` seconds, newest last;
    prompt: the text of the last user prompt (not a tool result)."""
    if not transcript_path:
        return None
    try:
        raw = _tail(transcript_path)
    except OSError:
        return None
    calls, results, prompt, rollup = {}, {}, "", False
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("isSidechain"):
            continue
        if d.get("type") == "system" and d.get("subtype") == "stop_hook_summary":
            # A stop that went through ends the turn; a blocked one does not (its retry is the same turn).
            if not any("Stop check" in str(e) for e in d.get("hookErrors") or []):
                prompt, rollup = "", False
            continue
        content = (d.get("message") or {}).get("content")
        if d.get("type") == "user" and not d.get("isCompactSummary"):
            text = content if isinstance(content, str) else (
                _text(content) if isinstance(content, list) and not any(
                    isinstance(c, dict) and c.get("type") == "tool_result" for c in content) else None)
            if text is not None:
                if d.get("isMeta"):  # a skill body (or a peer message) never starts a roll-up by its words
                    rollup = rollup or bool(META_ROLLUP.search(text))
                elif not text.lstrip().startswith(NOT_A_PROMPT):  # a peer message mid-turn starts no turn
                    prompt, rollup = text, bool(ROLLUP_PROMPT.search(text))
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use" and c.get("name") == "Bash":
                cmd = (c.get("input") or {}).get("command") or ""
                if "successor.py" in cmd and "--seats" in cmd:
                    calls[c.get("id")] = (cmd, _epoch(d.get("timestamp")))
            elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
                results[c["tool_use_id"]] = _text(c.get("content"))
    now = now or time.time()
    runs = sorted(((cmd, results.get(tid, ""), at) for tid, (cmd, at) in calls.items()
                   if at is not None and now - at <= fresh), key=lambda r: r[2])
    return runs, ("admiral rollup" if rollup else prompt)


def block_of(output):
    """The lines from `SEATS <n> <hash>` to `END SEATS <hash>` when the hash matches the lines under
    the header, else []."""
    lines = [l.strip() for l in output.splitlines()]
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if not m:
            continue
        end = f"END SEATS {m.group(2)}"
        if end not in lines[i + 1:]:
            return []
        j = lines.index(end, i + 1)
        body = lines[i + 1:j]
        if hashlib.sha1("\n".join(body).encode()).hexdigest()[:8] != m.group(2):
            return []
        return lines[i:j + 1]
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
    p = re.match(r"(.+?) \((.+)\)$", who)
    if p:
        return [p.group(1), p.group(2)]
    return [who] if who else ["action"]


def _names(line, key):
    return re.search(r"(?<![\w-])" + re.escape(key.lower()) + r"(?![\w-])", line) is not None


def log_entry(output):
    """(path, lines): the log file the run's `LOGGED <time> <path>` line names, and the lines of its
    `## Roll-up <time>` entry (None when the entry cannot be read). (None, None) with no such line."""
    logged = LOGGED.findall(output)
    if not logged:
        return None, None
    at, path = logged[-1]
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return path, None
    heads = [i for i, l in enumerate(lines) if l.strip() == f"{LOG_HEAD} {at}"]
    if not heads:
        return path, None
    start = heads[-1] + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith(LOG_HEAD + " ")), len(lines))
    return path, lines[start:end]


def check(reply, run):
    """None, or the reason the roll-up fails. `run` is (command, output, at) or None."""
    if run is None:
        return ("Roll-up without a fresh seat block: run `successor.py --seats --rollup --log` as a plain command "
                "(nothing piped, chained or redirected) in this turn. It writes the block to the roll-up log; "
                "keep it out of the chat.")
    cmd, output, _ = run
    if not plain_run(cmd):
        return (f"Roll-up from filtered seat output (`{cmd[:120]}` is not a plain `successor.py --seats --rollup "
                "--log` call): run it with nothing piped, chained or redirected.")
    block = block_of(output)
    if not block:
        return ("The last `--seats --rollup` run printed no complete block (SEATS ... END SEATS, hash matching): "
                "run it again with --log.")
    path, entry = log_entry(output)
    if path is None:
        failed = re.search(r"^LOG FAILED.*$", output, re.M)
        return (f"The seat block is not in the roll-up log ({failed.group(0) if failed else 'the run had no --log'}): "
                "run `successor.py --seats --rollup --log` from the project folder.")
    if entry is None:
        return f"The roll-up log {path} has no entry for this run: run `successor.py --seats --rollup --log` again."
    have = {_norm(l) for l in entry}
    missing = [l for l in block if _norm(l) not in have]
    if missing:
        return (f"The seat block is not whole in the roll-up log {path}: {len(missing)} line(s) missing or changed, "
                f"first: '{missing[0][:160]}'. Run `successor.py --seats --rollup --log` again.")
    last = max(i for i, l in enumerate(entry) if _norm(l) == block[-1])
    orders = [l for l in entry[last + 1:] if ORDER_LINE.match(l)]
    used, unanswered = set(), []
    for a in block:
        if not a.startswith("ACTION ") or a == "ACTION none":
            continue
        keys = [k.lower() for k in keys_of(a) if k]
        hit = next((i for i, o in enumerate(orders)
                    if i not in used and any(_names(o.lower(), k) for k in keys)), None)
        if hit is None:
            unanswered.append(a)
        else:
            used.add(hit)
    if unanswered:
        return (f"{len(unanswered)} ACTION line(s) with no order or reason in the roll-up log, first: "
                f"'{unanswered[0][:160]}'. At the end of {path}, below the block, give each ACTION its own line "
                "starting 'Order' (the move you sent, to whom) or 'Reason' (why not now), naming its account or "
                "session as a whole word. Not in the chat.")
    private = {_norm(l) for l in block + [orders[i] for i in used]} - {""}
    if any(_norm(l) in private for l in reply.splitlines()):
        return (f"The seat block or its Order and Reason lines are in the chat. They are in the log already: send the "
                f"roll-up again without them, with one short line 'full seat check: {path}'.")
    return None


def is_rollup(reply, prompt):
    """A roll-up turn: started by the roll-up prompt, or a reply that carries a seat block header or
    a hand-written seat line ("Seats: worke 17% 7d, work 91, workb 81", the shape the Admiral's
    ROLLUP state rows used)."""
    reply = reply or ""
    return bool(ROLLUP_PROMPT.search(prompt or "") or HEAD.search(reply) or SEAT_SUMMARY.search(reply))


def check_reply(data, ctx):
    rec = ctx.get("record") or {}
    import session_record as sr
    role = rec.get("role") or sr.role_of(rec.get("name") or "")
    if role != "admiral":
        return None
    reply = ctx["reply"]()
    turn = read_turn(data.get("transcript_path"))
    if turn is None:
        return None  # fail open: nothing to measure against
    runs, prompt = turn
    if not reply.strip() or not is_rollup(reply, prompt):
        return None
    logged = [r for r in runs if "--log" in r[0].split()]  # a later placement read is not the roll-up's run
    return check(reply, (logged or runs)[-1] if runs else None) or overdue_reason(reply, data)


def overdue_reason(reply, data):
    """An alert row left unacked past its check's overdueHours (alerts.py) is named in the roll-up."""
    import alerts
    import session_record as sr
    root = sr.project_root(data.get("cwd") or os.getcwd())
    if not root:
        return None
    try:
        cfg = json.loads((root / sr.CONFIG_NAME).read_text())
    except (OSError, ValueError):
        return None
    missing = [r for r in alerts.overdue(root, cfg) if r[0] not in reply]
    if not missing:
        return None
    listed = "; ".join(f"{rid} (owner {owner}, {hours}h)" for rid, owner, hours, _ in missing[:5])
    return (f"OVERDUE alert rows missing from the roll-up: {listed}. Run `alerts.py overdue`, name each id with "
            "its owner in the roll-up, and send the owner the order to act on it or write its Kept line.")
