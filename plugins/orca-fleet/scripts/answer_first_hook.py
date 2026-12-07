#!/usr/bin/env python3
"""PreToolUse hook on AskUserQuestion: the person's question gets a visible answer first.

In focus view Claude Code shows the person only a turn's final text, so an answer written before a
question box in the same turn is never seen: the person sees only the box. This hook refuses such a
box (exit code 2, the reason on stderr, which Claude Code passes back to the session).

It reads `transcript_path` from the hook input on stdin and finds the person's last genuine input:
- a user line that is not a tool result (typed at the prompt, or queued while the session was
  busy), minus slash commands, shell-mode lines, meta lines and lines from another origin
  (a plugin, a task notification);
- an answer to an earlier question box, where only its typed notes can hold a question (the option
  picked never does).

It blocks when that input holds a "?" (links are ignored, so a URL query string does not count)
AND the session has written more than LIMIT characters of visible text since it. Anything it
cannot read or parse lets the box through (exit 0): a broken guard must never stop a session.

Registered in the plugin's hooks/hooks.json; it needs nothing else.
"""

import json
import os
import re
import sys

sys.dont_write_bytecode = True

LIMIT = 300
TAIL_BYTES = 8 * 1024 * 1024
MESSAGE = ("Answer-first: end this turn on your answer (no tool call after it) and open the box next "
           "turn, or move the answer into the recommended option's preview.")

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_URL = re.compile(r"\b(?:https?|file)://\S+")
_SKIP_PREFIXES = ("<command-", "<bash-", "<local-command-", "<task-notification")


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content
                         if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str))
    return ""


def _has_tool_result(content):
    return isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content)


def _from_person(origin):
    """No origin (older transcripts) or a human one. A plugin's command or a notification is not the person."""
    return origin is None or (isinstance(origin, dict) and origin.get("kind") == "human")


def _person_text(text):
    text = _REMINDER.sub("", text or "").strip()
    if not text or text.startswith(_SKIP_PREFIXES):
        return None
    return text


def _notes_of(tool_use_result):
    """Typed notes on a question box's answers (annotations.<question>.notes)."""
    notes = tool_use_result.get("annotations")
    out = []
    if isinstance(notes, dict):
        for v in notes.values():
            if isinstance(v, dict) and isinstance(v.get("notes"), str):
                out.append(v["notes"])
    return "\n".join(out)


def person_input(d):
    """(is_boundary, text) for one transcript entry. A boundary is the person's genuine input."""
    if not isinstance(d, dict) or d.get("isSidechain") or d.get("isMeta"):
        return False, None
    if d.get("type") == "user":
        tur = d.get("toolUseResult")
        if isinstance(tur, dict) and "answers" in tur:
            return True, _notes_of(tur)  # the person's input; only typed notes can ask a question
        content = (d.get("message") or {}).get("content")
        if _has_tool_result(content) or not _from_person(d.get("origin")):
            return False, None
        text = _person_text(_text_of(content))
        return (text is not None), text
    if d.get("type") == "attachment":
        a = d.get("attachment") or {}
        if a.get("type") == "queued_command" and _from_person(a.get("origin") or d.get("origin")):
            prompt = a.get("prompt")
            text = _person_text(prompt if isinstance(prompt, str) else _text_of(prompt))
            return (text is not None), text
    return False, None


def visible_chars(d):
    """Characters of text the session wrote in one assistant entry (thinking and tool calls left out)."""
    if not isinstance(d, dict) or d.get("type") != "assistant" or d.get("isSidechain"):
        return 0
    content = (d.get("message") or {}).get("content")
    if isinstance(content, str):
        return len(content.strip())
    if isinstance(content, list):
        return sum(len(c.get("text", "").strip()) for c in content
                   if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str))
    return 0


def read_entries(path):
    """The transcript's last TAIL_BYTES as parsed entries; unreadable lines are skipped."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > TAIL_BYTES:
            f.seek(size - TAIL_BYTES)
            f.readline()  # drop the partial first line
        raw = f.read()
    out = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def decide(entries):
    """True when the box must wait: the last input asks a question and a long answer follows it."""
    chars = 0
    for d in reversed(entries):
        boundary, text = person_input(d)
        if boundary:
            return "?" in _URL.sub("", text or "") and chars > LIMIT
        chars += visible_chars(d)
    return False


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if not isinstance(data, dict):
            return 0
        tool = data.get("tool_name")
        if tool and tool != "AskUserQuestion":
            return 0
        path = data.get("transcript_path")
        if not path or not os.path.isfile(path):
            return 0
        if decide(read_entries(path)):
            sys.stderr.write(MESSAGE + "\n")
            return 2
    except Exception:  # fail open: a broken guard must never stop a session
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
