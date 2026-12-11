#!/usr/bin/env python3
"""PreToolUse hook on AskUserQuestion: the person's question gets a visible answer first.

In focus view Claude Code shows the person only a turn's final text, so an answer written before a
question box in the same turn is never seen: the person sees only the box. This hook refuses such a
box (exit code 2, the reason on stderr, which Claude Code passes back to the session).

It reads `transcript_path` from the hook input on stdin and walks back from the box through the
current turn only. The turn ends (walking back) at a turn_duration or compact_boundary entry, or at
a line someone else started a turn with (a peer, a task notification, a plugin or slash command).
On the way it finds the person's input in this turn: a typed or queued message, or an answer to an
earlier box (only its typed notes can ask anything). Tool results, meta lines (skill text, pasted
images) and compaction summaries are skipped. An "[Request interrupted by user...]" line is
skipped too, but the text before it belongs to the cut off turn and is not counted.

It blocks when that input is a question (a "?" outside links; a sentence that opens with a
question word such as what, why, how, is, can, should, also after "and", "ok", "so" or "but"; or,
in an input under SHORT_INPUT characters, "why", "how" or "what" anywhere) AND the session has
written more than LIMIT characters of visible text since it in this turn (thinking, tool calls and
subagent text left out).

Limits: anything it cannot read or parse lets the box through (exit 0), because a broken guard must
never stop a session. Claude Code may not have written the newest entries to the transcript when
the hook fires, so the text just before the box can be missing and a box that should wait can pass
(it fails open; it never blocks wrongly for that reason). Question detection is a heuristic.

Registered in the plugin's hooks/hooks.json; it needs nothing else.
"""

import json
import os
import re
import sys

sys.dont_write_bytecode = True

LIMIT = 300
SHORT_INPUT = 400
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


def _origin_kind(d, a=None):
    o = (a or {}).get("origin") or d.get("origin")
    return o.get("kind") if isinstance(o, dict) else None


def _clean(text):
    return _REMINDER.sub("", text or "").strip()


def _notes_of(tool_use_result):
    """Typed notes on a question box's answers (annotations.<question>.notes)."""
    notes = tool_use_result.get("annotations")
    out = []
    if isinstance(notes, dict):
        for v in notes.values():
            if isinstance(v, dict) and isinstance(v.get("notes"), str):
                out.append(v["notes"])
    return "\n".join(out)


def classify(d):
    """What one transcript entry means for the walk back from the box:

    ("person", text)  the person's own input: a typed or queued message, or a box answer (its
                      typed notes are its text; the option picked never asks anything)
    ("start", None)   a turn that someone else started (a peer, a task notification, a plugin or
                      slash command), or the end of the turn before (turn_duration, a compaction)
    ("interrupt", None)  "[Request interrupted by user...]": the turn before was cut off here
    ("skip", None)    anything else: tool results, meta lines (skill text, images), compaction
                      summaries, the session's own entries, unreadable entries
    """
    if not isinstance(d, dict) or d.get("isSidechain"):
        return "skip", None
    t = d.get("type")
    if t == "system":
        if d.get("subtype") in ("turn_duration", "compact_boundary"):
            return "start", None
        return "skip", None
    if t == "attachment":
        a = d.get("attachment") or {}
        if a.get("type") == "queued_command" and _origin_kind(d, a) == "human":
            prompt = a.get("prompt")
            text = _clean(prompt if isinstance(prompt, str) else _text_of(prompt))
            if text and not text.startswith(_SKIP_PREFIXES):
                return "person", text
        return "skip", None  # a peer's or a notification's queued message lands inside the turn
    if t != "user":
        return "skip", None
    tur = d.get("toolUseResult")
    if isinstance(tur, dict) and "answers" in tur:
        return "person", _notes_of(tur)
    content = (d.get("message") or {}).get("content")
    if _has_tool_result(content) or d.get("isCompactSummary"):
        return "skip", None
    kind = _origin_kind(d)
    if kind not in (None, "human"):
        return "start", None  # peer, task-notification, plugin: not the person
    text = _clean(_text_of(content))
    if text.startswith("[Request interrupted by user"):
        return "interrupt", None
    if d.get("isMeta"):
        return "skip", None  # skill text, pasted images and the like, inside the person's turn
    if not text:
        return "skip", None
    if text.startswith(_SKIP_PREFIXES):
        return "start", None
    return "person", text


_TYPED_COMMAND = ("<command-", "<bash-", "<local-command-")


_CMD_NAME = re.compile(r"<command-(?:name|message)>\s*/?([^<\s]+)")
_CMD_ARGS = re.compile(r"<command-args>([\s\S]*?)</command-args>")
FIRE_LOOKBACK = 2000


def _command_name(text):
    m = _CMD_NAME.search(text or "")
    return m.group(1).lstrip("/").lower() if m else None


def _run_key(text):
    """What a scheduled task's prompt and the command it typed share: the command name and its
    arguments, whitespace folded (two crons on one command differ by their arguments)."""
    text = (text or "").strip()
    name = _command_name(text)
    if name:
        m = _CMD_ARGS.search(text)
        args = " ".join(m.group(1).split()).lower() if m else ""
    elif text.startswith("/"):
        name, _, args = text.partition(" ")
        name, args = name.lstrip("/").lower(), " ".join(args.split()).lower()
    else:
        return None
    return name + " " + args if args else name


def _fired_by_schedule(entries, i, key):
    """True when a scheduled_task_fire whose prompt is this run comes before entries[i] with no other
    entry of the same run in between. The fire and the entry it types are often apart: bookkeeping
    lines sit between them, and a fire that lands while the session is busy waits for the turn (or
    a peer's turn) to end first."""
    for j in range(i - 1, max(-1, i - 1 - FIRE_LOOKBACK), -1):
        prev = entries[j]
        if not isinstance(prev, dict):
            continue
        if prev.get("type") == "system" and prev.get("subtype") == "scheduled_task_fire":
            if _run_key(str(prev.get("prompt") or "")) == key:
                return True
        elif prev.get("type") == "user" and not prev.get("isMeta"):
            if _run_key(_clean(_text_of((prev.get("message") or {}).get("content")))) == key:
                return False  # that earlier run already used any fire before it
    return False


def _has_image(content):
    return isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "image" for c in content)


def _image_only_by_person(d):
    """A message of the person's that holds an image and no text (typed or queued)."""
    if not isinstance(d, dict) or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary"):
        return False
    if d.get("type") == "attachment":
        a = d.get("attachment") or {}
        return (a.get("type") == "queued_command" and _origin_kind(d, a) == "human"
                and _has_image(a.get("prompt")))
    if d.get("type") != "user" or d.get("toolUseResult"):
        return False
    content = (d.get("message") or {}).get("content")
    if not _has_image(content) or _has_tool_result(content):
        return False
    return d.get("turnOrigin") == "human" or ("turnOrigin" not in d and _origin_kind(d) in (None, "human"))


def is_person_input(entries, i):
    """True when entries[i] is the person's own input in this window: what classify() calls
    "person" (typed, queued, a box answer), a slash or ! command they typed, or a button press a
    plugin submits on their behalf (origin kind plugin with asUser). A slash command that a
    scheduled task fired is not theirs: the entry says so (turnOrigin "scheduled" or a
    scheduledFireId); in older transcripts without turnOrigin, a scheduled_task_fire whose prompt
    is the same command and arguments, not yet used by an earlier run of it, stands in for that."""
    d = entries[i]
    if isinstance(d, dict) and (d.get("turnOrigin") == "scheduled" or d.get("scheduledFireId")):
        return False  # the transcript itself marks a scheduled task's run
    if _image_only_by_person(d):
        return True  # a pasted screenshot with no words: classify() skips it, but it is theirs
    kind, _ = classify(d)
    if kind == "person":
        return True
    if kind != "start" or not isinstance(d, dict) or d.get("type") != "user" or d.get("isMeta"):
        return False
    o = d.get("origin")
    if isinstance(o, dict) and o.get("kind") == "plugin" and o.get("asUser"):
        return True
    if _origin_kind(d) not in (None, "human"):
        return False
    if not _clean(_text_of((d.get("message") or {}).get("content"))).startswith(_TYPED_COMMAND):
        return False
    if "turnOrigin" in d:
        return True  # the transcript records who opened the turn, and it was not a schedule
    # Older transcripts carry no turnOrigin: match the command to a scheduled fire's prompt.
    key = _run_key(_clean(_text_of((d.get("message") or {}).get("content"))))
    return not (key and _fired_by_schedule(entries, i, key))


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


_QWORDS = ("what", "why", "how", "when", "where", "which", "who", "is", "are", "do", "does", "did",
           "can", "could", "should", "will", "would", "have", "has")
_LEAD = ("and", "ok", "okay", "so", "but")
_SENTENCE = re.compile(r"[.!?;\n]+")
_WORD = re.compile(r"[a-z']+")
_ANYWHERE = re.compile(r"\b(why|how|what)\b")


def is_question(text):
    """A "?" outside links, a sentence that opens with a question word (after "and", "ok", "so" or
    "but"), or, in a short input, "why", "how" or "what" anywhere."""
    text = _URL.sub("", text or "").lower()
    if "?" in text:
        return True
    for sentence in _SENTENCE.split(text):
        words = _WORD.findall(sentence)
        while words and words[0] in _LEAD:
            words = words[1:]
        if words and words[0] in _QWORDS:
            return True
    return len(text) < SHORT_INPUT and bool(_ANYWHERE.search(text))


def decide(entries):
    """True when the box must wait: in this turn the person asked a question and a long answer
    follows it. Text is counted only since the start of the current turn (or the person's input,
    when that comes later), never across an earlier turn."""
    chars = 0
    counting = True
    for d in reversed(entries):
        kind, text = classify(d)
        if kind == "person":
            return is_question(text) and chars > LIMIT
        if kind == "start":
            return False
        if kind == "interrupt":
            counting = False  # the text before it belongs to the cut off turn
            continue
        if counting:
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
