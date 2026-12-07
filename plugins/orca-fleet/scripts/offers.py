#!/usr/bin/env python3
"""Offers: a reply that ends "Reply yes to X" must leave a keyed Waiting row behind it.

Why: an orchestrator ended replies with offers ("Reply yes to send this", "Reply go and I start the
build"). The person answered some of them a turn or a compaction later, and by then nothing in the
session's state file said what the yes was for, so the yes was lost or acted on as something else.
The rule (orca-fleet conduct, State file): every offer in a reply is acted on in the same turn, or
written as a row under "Waiting on their yes" with a key (`resumes:`, `to:` or `owner:`) before the
reply ends. Writing the row is the fix; deleting the offer from the reply is not.

What counts as an offer (the method, so a count can be repeated): in the reply's own text, outside
fenced code blocks, outside lines starting with `>`, and outside text in double quotes (a quoted
lane's offer, a draft, a skill's wording), a sentence matching OFFER: "Reply <word or two> to /
and / if <action>", or "Say <word> to / and <action>". The action is the words after it up to the
end of the sentence. An offer is recorded when a row under a "Waiting on" heading of the state file
carries a key and contains the action's first KEY_WORDS significant words (case, punctuation and
filler words ignored), or contains the offer's own reply word and at least half of those words.

Usage (by hand, for a count over a transcript):
    offers.py --text "<reply>" [--state-file <path>]
    offers.py --transcript <path.jsonl> [--state-file <path>] [--json]
Used by stop_checks.py (the Stop hook) and state_audit.py --offers.
"""

import argparse
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves the folder out

OFFER = re.compile(
    r"(?i)\b(?:reply|say|answer|type)\s+(?!(?:to|the|on|in|with|here|there|back|all|that|this|them|it|him|her|me|us|from|by|for|has|have|had|is|was|should|must|will|would|can|could|needs|goes|go\s+back)\b)[`'*]{0,2}(?P<word>[A-Za-z][\w']*(?:\s+[A-Za-z][\w']*)?)[`'*]{0,2}"
    r"\s+(?:to|and(?:\s+I)?|if\s+you\s+want(?:\s+me)?\s+to)\s+(?P<action>[^.?!\n]{3,200})")
FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
QUOTED = re.compile(r"\"[^\"\n]{0,400}\"|“[^”\n]{0,400}”")
KEY = re.compile(r"(?i)(?:^|\|)\s*(?:resumes|to|owner)\s*:")
KEY_WORDS = 4
FILLER = {"the", "a", "an", "to", "and", "i", "me", "my", "your", "you", "it", "this", "that", "these",
          "those", "of", "for", "on", "in", "now", "then", "will", "please", "so", "both", "all", "with"}
WORD = re.compile(r"[a-z0-9#]+")


def visible_text(reply):
    """The reply without fenced blocks, quote lines and double-quoted text."""
    text = FENCE.sub(" ", reply or "")
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    return QUOTED.sub(" ", text)


def words(text):
    return [w for w in WORD.findall((text or "").lower()) if w not in FILLER]


def find_offers(reply):
    """[{word, action, key}] for every offer in the reply's own text."""
    out = []
    for m in OFFER.finditer(visible_text(reply)):
        action = m.group("action").strip()
        key = words(action)[:KEY_WORDS]
        if key:
            out.append({"word": m.group("word").lower(), "action": action, "key": key,
                        "text": m.group(0).strip()})
    return out


def waiting_rows(state_text):
    """Rows (with their continuation lines) under every heading that starts "Waiting on"."""
    rows, inside = [], False
    for line in (state_text or "").splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower().startswith("waiting on")
            continue
        if not inside:
            continue
        if line.lstrip().startswith("- "):
            rows.append(line)
        elif rows and line[:1] in (" ", "\t"):
            rows[-1] += "\n" + line
    return rows


def recorded(offer, rows):
    for row in rows:
        if not KEY.search(row):
            continue
        have = set(words(row))
        if all(w in have for w in offer["key"]):
            return True
        if offer["word"] in row.lower() and sum(w in have for w in offer["key"]) * 2 >= len(offer["key"]):
            return True
    return False


def all_rows(state_text):
    """Every `- ` row of the state file, any section (an answered offer may have moved on)."""
    rows = []
    for line in (state_text or "").splitlines():
        if line.lstrip().startswith("- "):
            rows.append(line)
        elif rows and line[:1] in (" ", "\t") and line.strip():
            rows[-1] += "\n" + line
    return rows


def audit_turns(turns, state_text):
    """For state_audit: offers in the turns' final replies that no keyed row of the file records,
    and turns that built after a "why" question."""
    rows = all_rows(state_text)
    offers_missing, why_built = [], []
    for t in turns:
        for o in find_offers(t.get("final") or ""):
            if not recorded(o, rows):
                offers_missing.append({"at": t.get("final_at") or t.get("at"), "text": o["text"]})
        if built_after_why(t):
            why_built.append({"at": t.get("at"), "text": (t.get("prompt") or "")[:200]})
    return offers_missing, why_built


def unrecorded(reply, state_text):
    rows = waiting_rows(state_text)
    return [o for o in find_offers(reply) if not recorded(o, rows)]


WHY = re.compile(r"(?i)\bwhy\s+(?:(?:do|does|don'?t|doesn'?t|is|isn'?t|are|aren'?t|can|can'?t|cant|not)\s+)?"
                 r"(?:we|it|they|the|this|there|our)\b")  # about the product; "why did you" is about the session
BUILD_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
BUILD_COMMAND = re.compile(r"\bgit\s+(?:commit|push)\b|\bgh\s+pr\s+(?:create|merge)\b")


def built_after_why(turn):
    """True when a turn opened by a "why do we / why don't we" question edited files or committed:
    the why is answered first and a build is offered, never started unasked."""
    if not WHY.search(turn.get("prompt") or ""):
        return False
    return any(t in BUILD_TOOLS for t in turn.get("tools") or ()) or any(
        BUILD_COMMAND.search(c) for c in turn.get("commands") or ())


def main(argv=None):
    p = argparse.ArgumentParser(description="Find offers in replies and check they are recorded.")
    p.add_argument("--text")
    p.add_argument("--transcript")
    p.add_argument("--state-file")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    state = ""
    if a.state_file:
        try:
            with open(a.state_file, encoding="utf-8", errors="replace") as f:
                state = f.read()
        except OSError as e:
            print(f"cannot read {a.state_file}: {e}", file=sys.stderr)
            return 2
    if a.text is not None:
        replies = [{"at": None, "text": a.text}]
    elif a.transcript:
        import transcript
        replies = [{"at": t["final_at"] or t["at"], "text": t["final"]} for t in transcript.turns(path=a.transcript) if t["final"]]
    else:
        replies = []
    if not replies:
        print("give --text or --transcript", file=sys.stderr)
        return 2
    report = []
    for r in replies:
        offs = find_offers(r["text"])
        if offs:
            miss = unrecorded(r["text"], state) if a.state_file else offs
            report.append({"at": r["at"], "offers": [o["text"] for o in offs], "unrecorded": [o["text"] for o in miss]})
    total = sum(len(r["offers"]) for r in report)
    if a.json:
        print(json.dumps({"replies": len(replies), "with_offers": len(report), "offers": total, "items": report}, indent=1))
    else:
        print(f"{len(replies)} final replies, {len(report)} with offers, {total} offers")
        for r in report:
            for o in (r["unrecorded"] if a.state_file else r["offers"]):
                print(f"  {r['at'] or '?'}: {o}")
    return 1 if a.state_file and any(r["unrecorded"] for r in report) else 0


if __name__ == "__main__":
    sys.exit(main())
