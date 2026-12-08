#!/usr/bin/env python3
"""UserPromptSubmit hook, and the state check of the Stop hook (run by stop_checks.py): a state question is answered from the session's own state file.

Why: on 7 Dec 2026 an orchestrator was asked "where are we?" by a status button. It answered from
memory of the conversation, made no tool call, never ran state_answer.py although its skill says
to, and listed other sessions' items under Waiting on you. A rule in a skill is read once; a hook
runs on every prompt. So:

1. UserPromptSubmit: when the session has an orca record with a state file
   (`~/.config/orca-strator/records/<sessionId>.json`, see session_record.py) and the prompt is a
   state question, it runs state_answer.py for that session id and gives the output to the session
   as additional context, with the instruction to open the reply with it unchanged. It also writes
   a marker (`MARKER_DIR/<sessionId>.json`) with the block. Any other prompt clears the marker,
   and a marker older than MARKER_TTL is ignored. Claude Code shows the model only a preview of
   hook context over 10,000 characters, so an answer over CONTEXT_CAP is cut by state_answer.fit:
   the Waiting on you block and Source line only (rows shortened if needed), with a line naming
   the command for the rest.
2. Stop: only when the marker is there, it checks the final reply with state_answer.check (the
   same test as `state_answer.py --check`). The reply passes when it opens with the Waiting on you
   block of the block given at the prompt, of a fresh answer, or of a fresh answer with the
   session's own newest handoff note. A failing reply blocks the stop (exit code 2, the reason on
   stderr) at most MAX_BLOCKS times per prompt, so it can never loop. A pass, or the last allowed
   failure, clears the marker.

A state question: the prompt starts with the answer-buttons Status prompt ("Where are we? Give me
a status in plain English", from its button or its command) or is that command, or the whole prompt, ignoring case and a final
"?", "." or "!", is one of STATUS_PHRASES.

Never breaks a prompt or a stop: anything it cannot read lets the turn through (exit 0), and errors
go to stderr. A reply it cannot read (Claude Code may not have written it to the transcript yet)
passes and clears the marker, so a later turn (a cron, a task notification) is never blocked by it.

Registered in the plugin's hooks/hooks.json (UserPromptSubmit); its on_stop runs first in stop_checks.py.
"""

import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves the folder out

MARKER_DIR = Path("~/.config/orca-strator/state-prompt").expanduser()
MAX_BLOCKS = 2
MARKER_TTL = 30 * 60  # a marker older than this is from a turn that never stopped cleanly
CONTEXT_CAP = 9000  # Claude Code shows the model only a preview of hook context over 10,000 characters
TAIL_BYTES = 4 * 1024 * 1024
BUTTON_PREFIX = "where are we? give me a status in plain english"  # answer-buttons Status prompt and command
COMMANDS = ("/answer-buttons:status",)
STATUS_PHRASES = {"what's the state", "whats the state", "what is the state", "what are we waiting on",
                  "where are we", "status", "what's the status", "whats the status", "what is the status",
                  "where do we stand"}
INSTRUCTION = (
    "orca-fleet state hook: this prompt is a state question. Open your reply with the block below, "
    "verbatim: no heading or text above it, no row reworded, dropped or added (a row ending in ' [...]' "
    "was shortened: copy it as given). Then add In progress "
    "and Next only from your own rows (your state file, your own lanes); never list another "
    "session's or fleet's items as waiting on the person. Any button or format the prompt asks for "
    "applies below the block. A Stop check compares the start of your reply with this block.")


def err(msg):
    try:
        print(f"state_prompt_hook: {msg}", file=sys.stderr)
    except OSError:
        pass


def is_status_prompt(prompt):
    p = (prompt or "").strip()
    low = p.lower().replace("’", "'")
    if low.startswith(BUTTON_PREFIX):
        return True
    if any(low == c or low.startswith(c + " ") for c in COMMANDS):
        return True
    return re.sub(r"[?.!\s]+$", "", low) in STATUS_PHRASES


def marker_path(session_id):
    return MARKER_DIR / f"{os.path.basename(session_id)}.json"


def read_marker(session_id):
    try:
        m = json.loads(marker_path(session_id).read_text())
    except (OSError, ValueError):
        return None
    return m if isinstance(m, dict) else None


def write_marker(session_id, marker):
    MARKER_DIR.mkdir(parents=True, exist_ok=True)
    tmp = marker_path(session_id).with_suffix(".tmp")
    tmp.write_text(json.dumps(marker))
    os.replace(tmp, marker_path(session_id))


def clear_marker(session_id):
    try:
        marker_path(session_id).unlink()
    except OSError:
        pass


def state_of(session_id, cwd):
    """(state file path, session name, cwd) from the session's record, or None without a state file."""
    import state_answer as sa
    path, name, rcwd = sa.own_state(cwd, session_id)
    if not path or not os.path.isfile(path):
        return None
    return path, name, rcwd


def build(session_id, cwd, with_handoff=False):
    """The state answer for this session, cut to fit the hook context cap, or None without a state file."""
    import state_answer as sa
    found = state_of(session_id, cwd)
    if not found:
        return None
    path, name, rcwd = found
    note = sa.newest_handoff(path, name, rcwd) if with_handoff else None
    if with_handoff and not note:
        return None
    text, _ = sa.answer(path, name, note, people=sa.person_names(rcwd))
    return sa.fit(text, CONTEXT_CAP - len(INSTRUCTION) - 2, session_id)


def on_prompt(data):
    """The hook output dict for a state question, else None. Clears an old marker otherwise."""
    sid = data.get("session_id")
    if not sid:
        return None
    if not is_status_prompt(data.get("prompt")):
        clear_marker(sid)
        return None
    text = build(sid, data.get("cwd") or os.getcwd())
    if text is None:
        clear_marker(sid)
        return None
    write_marker(sid, {"expected": text, "cwd": data.get("cwd") or os.getcwd(), "blocks": 0,
                       "at": int(time.time())})
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                   "additionalContext": f"{INSTRUCTION}\n\n{text}"}}


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content
                         if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str))
    return ""


def last_reply(path):
    """The final assistant text of the turn: the text entries after the last tool call or user line."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > TAIL_BYTES:
                f.seek(size - TAIL_BYTES)
                f.readline()
            raw = f.read()
    except OSError:
        return ""
    parts = []
    for line in reversed(raw.decode("utf-8", errors="replace").splitlines()):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("type") not in ("user", "assistant"):
            continue
        if d.get("isSidechain") or d.get("isMeta"):
            continue
        content = (d.get("message") or {}).get("content")
        if d["type"] == "user":
            break
        if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_use" for c in content):
            break
        t = _text_of(content)
        if t.strip():
            parts.append(t)
    return "\n".join(reversed(parts))


def on_stop(data):
    """None to let the stop through, or the reason to block it. Most stops have no marker: they
    read one missing file and return, before anything else is imported."""
    sid = data.get("session_id")
    if not sid:
        return None
    marker = read_marker(sid)
    if not marker:
        return None
    import state_answer as sa
    if int(time.time()) - int(marker.get("at") or 0) > MARKER_TTL:
        clear_marker(sid)
        return None
    reply = data.get("last_assistant_message")
    if not isinstance(reply, str) or not reply.strip():
        reply = last_reply(data.get("transcript_path") or "")
    if not reply.strip():
        clear_marker(sid)  # nothing readable: fail open, and never block a later turn on this marker
        return None
    cwd = marker.get("cwd") or data.get("cwd") or os.getcwd()
    expected = [marker.get("expected")]
    for handoff in (False, True):
        try:
            expected.append(build(sid, cwd, with_handoff=handoff))
        except Exception:
            err("fresh answer failed: " + traceback.format_exc().replace("\n", " | "))
    reasons = [sa.check(reply, e) for e in expected if e]
    if not reasons or any(r is None for r in reasons):
        clear_marker(sid)
        return None
    blocks = int(marker.get("blocks") or 0) + 1
    if blocks > MAX_BLOCKS:
        clear_marker(sid)
        err(f"reply still fails after {MAX_BLOCKS} blocks, letting it through: {reasons[0]}")
        return None
    marker["blocks"] = blocks
    write_marker(sid, marker)
    return (f"State answer check failed: {reasons[0]}. Restart the reply with the state block the "
            "hook gave you for this prompt, verbatim, as its first lines (no heading above it), then "
            f"add your own In progress and Next below it. (Block {blocks} of {MAX_BLOCKS}.)")


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if not isinstance(data, dict):
            return 0
        event = data.get("hook_event_name")
        if event == "Stop":
            reason = on_stop(data)
            if reason:
                print(reason, file=sys.stderr)
                return 2
            return 0
        if event in (None, "UserPromptSubmit"):
            out = on_prompt(data)
            if out:
                print(json.dumps(out))
    except Exception:
        err("failed: " + traceback.format_exc().replace("\n", " | "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
