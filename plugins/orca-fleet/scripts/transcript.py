#!/usr/bin/env python3
"""Read the person's own messages out of Claude Code transcripts: one shared reader.

Usage: transcript.py <sessionId> [--since <ISO time or epoch seconds>] [--json]
       transcript.py --file <transcript.jsonl> [--session <sessionId>] [--since ...] [--json]

A transcript is `<config dir>/projects/<project>/<sessionId>.jsonl`. Twin accounts often share the
projects folder through a symlink, so the same file is found under several config dirs; each real
file is read once.

What counts as the person's message (everything else, including other sessions and subagents, is
left out):
- `type: user` lines with `origin.kind == "human"` (typed at the prompt), minus slash commands
  (`<command-...>`), shell-mode lines (`<bash-...>`, `<local-command-...>`) and lines that are empty
  once `<system-reminder>` blocks are stripped. `origin.kind == "plugin"` is a plugin's slash
  command, not the person, and is left out.
- `type: attachment` lines whose attachment is a `queued_command` with `origin.kind == "human"`:
  a message typed while the session was busy. It never appears as a user line of its own (or
  rarely, in which case the copy is dropped).
- Answers to a question box (AskUserQuestion), found by `toolUseResult.answers` (they carry no
  origin).

Only lines of the given session id are kept: a transcript can carry copied history of another
session. Each message gets a citation id: the first 8 characters of its uuid (for a queued command,
of its `source_uuid` when present).
"""

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_SKIP_PREFIXES = ("<command-", "<bash-", "<local-command-")
DEDUPE_SECONDS = 15 * 60


def config_dirs():
    """Every Claude Code config dir on this machine (the env one first), each real folder once."""
    home = str(Path.home())
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    out, seen = [], set()
    for d in ([env] if env else []) + [os.path.join(home, ".claude")] + sorted(glob.glob(os.path.join(home, ".claude-*"))):
        real = os.path.realpath(d)
        if real not in seen and os.path.isdir(real):
            seen.add(real)
            out.append(d)
    return out


def find_transcripts(session_id):
    """Real paths of every transcript file named after this session id, each once."""
    found, seen = [], set()
    sid = os.path.basename(session_id)
    for d in config_dirs():
        for p in glob.glob(os.path.join(d, "projects", "*", f"{sid}.jsonl")):
            real = os.path.realpath(p)
            if real not in seen:
                seen.add(real)
                found.append(real)
    return found


def parse_time(value):
    """ISO string, epoch seconds or epoch milliseconds -> aware datetime, or None."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and re.fullmatch(r"\d+(\.\d+)?", value)):
        v = float(value)
        if v > 1e12:
            v /= 1000.0
        return datetime.fromtimestamp(v, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def clean(text):
    """The person's words: reminder blocks removed, whitespace trimmed."""
    return _REMINDER.sub("", text or "").strip()


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return "\n".join(parts)
    return ""


def _answers_text(answers, annotations=None):
    """Answer and any typed note first, the question after, so a short excerpt shows the person's part."""
    if not isinstance(answers, dict):
        return str(answers)
    notes = annotations if isinstance(annotations, dict) else {}
    parts = []
    for q, a in answers.items():
        note = (notes.get(q) or {}).get("notes") if isinstance(notes.get(q), dict) else None
        parts.append(f"{a}" + (f" (note: {note})" if note else "") + f" <= {q}")
    return "; ".join(parts)


def _human(origin):
    return isinstance(origin, dict) and origin.get("kind") == "human"


def messages_from_lines(lines, session_id=None, since=None):
    """The person's messages, oldest first: dicts with id, uuid, at (ISO), kind, text."""
    since_dt = parse_time(since) if since is not None else None
    out = []
    for raw in lines:
        try:
            d = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(d, dict):
            continue
        if session_id and d.get("sessionId") and d.get("sessionId") != session_id:
            continue
        at = parse_time(d.get("timestamp"))
        if since_dt and (at is None or at <= since_dt):
            continue
        msg = None
        if d.get("type") == "user":
            tur = d.get("toolUseResult")
            if isinstance(tur, dict) and "answers" in tur:
                msg = ("button", d.get("uuid"), _answers_text(tur["answers"], tur.get("annotations")))
            elif _human(d.get("origin")):
                text = clean(_text_of((d.get("message") or {}).get("content")))
                if text and not text.startswith(_SKIP_PREFIXES):
                    msg = ("typed", d.get("uuid"), text)
        elif d.get("type") == "attachment":
            a = d.get("attachment") or {}
            if a.get("type") == "queued_command" and _human(a.get("origin") or d.get("origin")):
                text = clean(a.get("prompt") if isinstance(a.get("prompt"), str) else _text_of(a.get("prompt")))
                if text and not text.startswith(_SKIP_PREFIXES):
                    msg = ("queued", a.get("source_uuid") or d.get("uuid"), text)
        if msg and msg[1]:
            kind, uuid, text = msg
            out.append({"id": uuid[:8], "uuid": uuid, "at": at.isoformat() if at else None,
                        "kind": kind, "text": text})
    return _dedupe(out)


def _dedupe(msgs):
    """Drop a message whose id was seen, or a typed line that repeats a QUEUED message's text within
    15 minutes (the same prompt landing twice). Two typed messages with the same text ("yes",
    "yes") are separate answers and both stay."""
    kept, seen_ids = [], set()
    for m in msgs:
        if m["id"] in seen_ids:
            continue
        at = parse_time(m["at"])
        dup = False
        for k in reversed(kept[-20:]):
            kat = parse_time(k["at"])
            if ({k["kind"], m["kind"]} == {"queued", "typed"} and k["text"] == m["text"]
                    and at and kat and abs((at - kat).total_seconds()) <= DEDUPE_SECONDS):
                dup = True
                break
        if not dup:
            kept.append(m)
            seen_ids.add(m["id"])
    return kept


def his_messages(session_id=None, since=None, path=None):
    """The person's messages in one session (all its transcript files), oldest first."""
    paths = [path] if path else find_transcripts(session_id or "")
    msgs = []
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                msgs.extend(messages_from_lines(f, session_id, since))
        except OSError:
            continue
    msgs.sort(key=lambda m: m["at"] or "")
    return _dedupe(msgs)


def turns_from_lines(lines, session_id=None, since=None):
    """The assistant side of each turn, oldest first: dicts with at (ISO, the turn's first line),
    prompt (the person's typed text that opened it, or "" for a turn opened by a notification or
    a tool), final (the text after the turn's last tool call), final_at, tools (tool names used) and
    commands (Bash commands). Sidechain and meta lines are left out."""
    since_dt = parse_time(since) if since is not None else None
    out, cur = [], None

    def close():
        if cur and (cur["final"] or cur["tools"]):
            cur["final"] = "\n".join(cur["final"])
            out.append(cur)

    for raw in lines:
        try:
            d = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(d, dict) or d.get("isSidechain") or d.get("isMeta"):
            continue
        if session_id and d.get("sessionId") and d.get("sessionId") != session_id:
            continue
        at = parse_time(d.get("timestamp"))
        if since_dt and (at is None or at <= since_dt):
            continue
        content = (d.get("message") or {}).get("content")
        if d.get("type") == "user":
            if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
                continue
            close()
            text = clean(_text_of(content)) if _human(d.get("origin")) else ""
            cur = {"at": at.isoformat() if at else None, "prompt": text, "final": [], "final_at": None,
                   "tools": [], "commands": []}
            continue
        if d.get("type") != "assistant" or cur is None:
            continue
        uses = [c for c in content if isinstance(c, dict) and c.get("type") == "tool_use"] if isinstance(content, list) else []
        if uses:
            cur["final"] = []
            for u in uses:
                cur["tools"].append(u.get("name") or "")
                cmd = (u.get("input") or {}).get("command")
                if isinstance(cmd, str):
                    cur["commands"].append(cmd)
            continue
        t = _text_of(content)
        if t.strip():
            cur["final"].append(t)
            cur["final_at"] = at.isoformat() if at else None
    close()
    return out


def turns(session_id=None, since=None, path=None):
    """turns_from_lines over every transcript file of one session."""
    paths = [path] if path else find_transcripts(session_id or "")
    res = []
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                res.extend(turns_from_lines(f, session_id, since))
        except OSError:
            continue
    seen, uniq = set(), []
    for t in sorted(res, key=lambda t: t["at"] or ""):
        key = (t["at"], t["final"][:80])
        if key not in seen:
            seen.add(key)
            uniq.append(t)
    return uniq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session", nargs="?")
    ap.add_argument("--file")
    ap.add_argument("--session", dest="session_opt")
    ap.add_argument("--since")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    sid = a.session or a.session_opt
    if not sid and not a.file:
        ap.error("give a session id or --file")
    msgs = his_messages(sid, a.since, a.file)
    if a.json:
        print(json.dumps(msgs, indent=1))
    else:
        for m in msgs:
            print(f"{m['at']} {m['id']} [{m['kind']}] {m['text'][:200]!r}")
        print(f"{len(msgs)} message(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
