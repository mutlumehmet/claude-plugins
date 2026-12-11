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
end of the sentence.

When an offer is recorded: a row under a "Waiting on" heading of the state file (open or DONE)
carries a key and matches the offer. An offer whose yes phrase is bold ("Reply **yes to the tag
panel** and ...") matches a row that holds that whole phrase, word for word, as a bold or quoted
span or at the end of a `|` field (case, markdown and punctuation ignored), plus every #id, PR or
lane number or item id in its sentence (other numbers, like "60 minutes", do not count): so a reworded repeat of a saved offer passes, and a new phrase does not. An offer with no
such phrase (no bold, or under PHRASE_WORDS significant words after the reply word, like "**yes**"
or "**yes to merge**", too general to name one offer) matches a row that holds the first KEY_WORDS
significant words of its action and every number in it.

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
    r"(?i)\b(?:reply|say|answer|type)\s+(?!(?:to|the|on|in|with|here|there|back|all|that|this|them|it|him|her|me|us|"
    r"from|by|for|has|have|had|is|was|should|must|will|would|can|could|needs|goes|go\s+back|whether|figures)\b)"
    r"[`'*\"\u201c]{0,2}(?P<word>[A-Za-z][\w']*(?:\s+[A-Za-z][\w']*)?)[`'*\"\u201d]{0,2}"
    r"\s+(?:to|and(?:\s+I)?|for|if(?:\s+you\s+want(?:\s+me)?\s+to)?)\s+(?P<action>[^.?!\n]{3,200})")
ACTION_END = re.compile(r"(?i),?\s+or\s+(?:say|tell|reply|no\b|let\s+me)|\s+\((?:no\s+resumes)")
FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
# Quoted text is someone else's words (a lane's offer, a draft); a short quote is a reply word ("yes").
QUOTED = re.compile(r"\"[^\"\n]{13,400}\"|\u201c[^\u201d\n]{13,400}\u201d")
STATE_BLOCK_ROW = re.compile(r"\(no resumes: key yet\)")  # a row of the state block, already in the file
KEY = re.compile(r"(?im)(?:^[\s*-]*|[|(]\s*)\**(?:resumes|to|owner)\**\s*:")  # a field: line start, after | or (
ROW_START = re.compile(r"^\s*[-*]\s")
KEY_WORDS = 4
PHRASE_WORDS = 2  # significant words a bold yes phrase needs after its reply word
# An id: #12, pull/12, "PRs 12 and 13", "lane 12", AB-12 or P12 (two digits up, so M4 or UTF-8 is none).
NAMED = re.compile(r"(?i)(?:PR|lane|issue|ticket|item)s?\s")
ID = re.compile(r"#\d+|\bpull/\d+|\b(?i:PR|lane|issue|ticket|item)(?i:s)?\s+#?\d+(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*)#?\d+)*"
                r"|\b[A-Z]+\d*-\d{2,}\b|\b[A-Z]\d{2,}\b")
SPAN = re.compile(r"\*\*(.+?)\*\*|\"([^\"\n]+)\"|\u201c([^\u201d\n]+)\u201d|(?<!\w)'([^'\n]+)'(?!\w)", re.S)
FIELD_END = re.compile(r"(?i)\||\s\((?=\**(?:resumes|to|owner)\**\s*:)|\n(?=\s*\**(?:resumes|to|owner)\**\s*:)")
FILLER = {"the", "a", "an", "to", "and", "i", "me", "my", "your", "you", "it", "this", "that", "these",
          "those", "of", "for", "on", "in", "now", "then", "will", "please", "so", "both", "with", "or", "ll", "d", "ve", "s", "re", "m"}
WORD = re.compile(r"#?[a-z0-9]+")
NUMBER = re.compile(r"\d")


def visible_text(reply):
    """The reply without fenced blocks, quote lines, state block rows and longer double-quoted text."""
    text = FENCE.sub(" ", reply or "")
    text = "\n".join(l for l in text.splitlines()
                     if not l.lstrip().startswith(">") and not STATE_BLOCK_ROW.search(l))
    return QUOTED.sub(" ", text)


def words(text):
    return [w for w in WORD.findall((text or "").lower()) if w not in FILLER]


def tokens(text):
    """Every word, filler included, lower case, no markdown or punctuation ("#12" reads as "12")."""
    return re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]", "", (text or "").lower()))


def yes_phrase(text, start):
    """The tokens of the bold text that opens with the reply word at `start`, or None when that word
    does not open a bold span or the span is too general to name one offer."""
    if text[start - 2:start] != "**" or text[start - 3:start - 2] == "*":
        return None
    end = text.find("**", start)
    if end < 0 or "\n\n" in text[start:end]:
        return None
    phrase = text[start:end]
    return tokens(phrase) if len(words(phrase)) > PHRASE_WORDS else None  # the reply word is one


def find_offers(reply):
    """[{word, action, key, numbers, phrase, ids}] for every offer in the reply's own text."""
    out = []
    text = visible_text(reply)
    for m in OFFER.finditer(text):
        action = ACTION_END.split(m.group("action"))[0].strip()
        ws = words(action)
        key = ws[:KEY_WORDS]
        if key:
            out.append({"word": m.group("word").lower(), "action": action, "key": key,
                        "numbers": {w for w in ws if NUMBER.search(w)}, "text": m.group(0).strip(),
                        "phrase": yes_phrase(text, m.start("word")),
                        "ids": ids_in(action)})
    return out


def _rows(state_text, only_waiting):
    rows, inside = [], not only_waiting
    for line in (state_text or "").splitlines():
        if line.startswith("## "):
            inside = (not only_waiting) or line[3:].strip().lower().startswith("waiting on")
            continue
        if not inside:
            continue
        if ROW_START.match(line):
            rows.append(line)
        elif rows and line[:1] in (" ", "\t") and line.strip():
            rows[-1] += "\n" + line
    return rows


def waiting_rows(state_text):
    """Rows (with their continuation lines) under every heading that starts "Waiting on"."""
    return _rows(state_text, True)


def ids_in(text):
    """The ids a text names: "#12", "PR 12" and "lane 12" read as "#12", "pull/12" too; "AB-12" as itself."""
    out = set()
    for m in ID.finditer(text or ""):
        run = m.group(0)
        out |= {run.lower()} if run[0].isupper() and not NAMED.match(run) else {"#" + n for n in re.findall(r"\d+", run)}
    return out


def holds_phrase(offer, row):
    """The row holds the offer's bold yes phrase whole, and every id in the offer's sentence. Whole: a
    bold span, a quoted span or the end of a field, so a longer phrase in the row ("yes to run the
    release dry run") never records a shorter new one ("yes to run the release")."""
    want = offer["phrase"]
    whole = any(tokens(next(g for g in m.groups() if g)) == want for m in SPAN.finditer(row))
    at_end = any((" " + " ".join(tokens(f))).endswith(" " + " ".join(want)) for f in FIELD_END.split(row))
    return (whole or at_end) and offer["ids"] <= ids_in(row)


def holds_words(offer, row):
    """The row holds every key word of the offer as a whole word, and every number or #id in the
    offer's action (so #12 never matches a row about #13)."""
    have = set(words(row))
    return all(w in have for w in offer["key"]) and offer["numbers"] <= have


def matches(offer, row):
    """By the bold yes phrase when the offer has one, else by the words of its sentence."""
    return holds_phrase(offer, row) if offer["phrase"] else holds_words(offer, row)


def recorded(offer, rows):
    """Recorded for the Stop check: a keyed row, open or DONE, that matches."""
    return any(KEY.search(row) and matches(offer, row) for row in rows)


def all_rows(state_text):
    """Every row of the state file, any section (an answered offer may have moved on)."""
    return _rows(state_text, False)


def audit_turns(turns, state_text):
    """For state_audit: offers in the turns' final replies that no row of the file mentions (any
    section, keyed or not: an answered offer may have moved to Decisions), and turns that built
    after a "why" question. Both are listed for the session to fix; neither blocks --mark."""
    rows = all_rows(state_text)
    offers_missing, why_built = [], []
    for t in turns:
        for o in find_offers(t.get("final") or ""):
            # Past replies: a row saved under the older, whole-sentence match still counts.
            if not any(matches(o, r) or holds_words(o, r) for r in rows):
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
