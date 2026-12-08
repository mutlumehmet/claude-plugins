#!/usr/bin/env python3
"""Stop check: a waiting list in a reply names only this session's own waits.

A waiting list is a line of the reply's own text that says "waiting on you", "open for you" or
"needs you" / "need you" (optionally "still" or "also" first), followed by bullets. Each bullet must match a row
that `state_answer.py` would print under **Waiting on you** for this session's state file (a row
keyed `resumes: <item>`, or a keyless row the person still owes, marked "(no resumes: key yet)").
A bullet that matches no such row, or matches only a row keyed `to: <session>` or `owner: <who>`
(work sent to or owned by another session or fleet), blocks the reply. A bullet matches a row when
every number or #id in it, and at least half of its first six significant words, appear as whole
words in the row (offers' word reader; a bullet rewords its row, so the bar is lower than offers').
The header is a line where the phrase is followed by ":", "(", ",", "." or the line end, or by at
most three words before ":" or the line end, with no negation earlier in its sentence, so the
phrase in prose ("needs you to read the brief") never starts a list. A bullet with no number or id
is matched on words alone, which a long state file can satisfy by chance: the check is strong for
items with ids (PR numbers, ticket ids) and weak for bare wording. A bullet "Nothing is waiting on this session" and a list with no
bullets pass. Fenced blocks, quote lines and long quoted text are not read.

Runs on every reply of an orchestrator or solo session (not only after a state question); the
Admiral, lanes and checkers are skipped: the Admiral is the one session that lists other fleets'
waits, each with its owning fleet named. Why: on 8 Dec 2026 an orchestrator ended ordinary replies
with "still open for you" lists that held other fleets' items, and the state-question check never
ran because no state question had been asked.
"""

import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import offers  # noqa: E402

MARKUP = re.compile(r"[*`]+")  # not _: ids like SUPPORT_TRIGGERS keep it

ROLES = ("orchestrator", "solo")
# A list header: the phrase is followed by ":", "(", ",", "." or the line end, or by at most three
# words before ":" or the line end ("Waiting on you:", "**Waiting on you:** two decisions", "What's
# still waiting on you (one line each):", "Still waiting on you here:", "Waiting on you to do:"),
# and nothing earlier in its sentence negates it ("Nothing needs you", "none needs you now").
PHRASE = r"(?:still\s+|also\s+)?(?:waiting\s+on\s+you|open\s+for\s+you|needs?\s+you)\b"
HEADER = re.compile(r"(?i)\b" + PHRASE)
NEGATED = re.compile(r"(?i)\b(?:nothing|none|neither|no|not|nobody)\b")


def is_header(line):
    text = MARKUP.sub("", line).strip()
    m = HEADER.search(text)
    if not m:
        return False
    sentence = re.split(r"[.!?]\s", text[:m.start()])[-1]
    if NEGATED.search(sentence):
        return False
    rest = text[m.end():].lstrip()
    if rest[:1] in ("", ":", "(", ",", "."):
        return True
    # a short tail before ":" or the line end ("here:", "to do:", "as well:", "today", "is unchanged:");
    # "needs you to read the brief. Done today:" is prose
    return len(rest.split(":")[0].split()) <= 3


MATCH_WORDS = 6
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
NOTHING = re.compile(r"(?i)nothing\s+is\s+waiting")


def waiting_bullets(reply):
    """Bullet texts of every waiting list in the reply's own text."""
    lines = offers.visible_text(reply).splitlines()
    out, i = [], 0
    while i < len(lines):
        if BULLET.match(lines[i]) or not is_header(lines[i]):
            i += 1
            continue
        j = i + 1
        if j < len(lines) and not lines[j].strip():
            j += 1  # one blank line between the header and its bullets
        while j < len(lines):
            m = BULLET.match(lines[j])
            if m:
                out.append(m.group(1))
            elif lines[j][:1] in (" ", "\t") and lines[j].strip() and out:
                out[-1] += " " + lines[j].strip()
            else:
                break
            j += 1
        i = j
    return [MARKUP.sub("", b).strip() for b in out if b.strip()]


def _probe(bullet):
    ws = offers.words(bullet)
    return {"key": ws[:MATCH_WORDS], "numbers": {w for w in ws if offers.NUMBER.search(w)}}


def _matches(p, row):
    """Every number or #id of the bullet is in the row, and at least half of its first six
    significant words are (a hand-written bullet rewords its row; a label like "P122:" counts)."""
    have = set(offers.words(row))
    if not p["numbers"] <= have:
        return False
    need = max(1, -(-len(p["key"]) // 2))
    return sum(w in have for w in p["key"]) >= need


def problems(reply, state_text, own_name=None, people=()):
    """[(bullet, why)] for every bullet that is not this session's own wait. `people` are the
    project's person names (state_answer.person_names), so a row owned by the person stays theirs."""
    import state_answer as sa
    res = sa.classify(state_text, own_name, people=people)
    own, other = res["waiting"], res["sent"] + res["handed"]
    out = []
    for b in waiting_bullets(reply):
        if NOTHING.search(b):
            continue
        p = _probe(b)
        if not p["key"]:
            continue
        if any(_matches(p, r) for r in own):
            continue
        hit = next((r for r in other if _matches(p, r)), None)
        out.append((b, f"it is {hit[2:80]}, not a wait of this session" if hit
                    else "no resumes: row in the state file matches it"))
    return out


def check_reply(data, ctx):
    """For stop_checks.CHECKS: None, or the reason to block."""
    rec = ctx["record"]
    import session_record as sr
    role = rec.get("role") or sr.role_of(rec.get("name") or "")
    path = rec.get("stateFile")
    if role not in ROLES or not path:
        return None
    reply = ctx["reply"]()
    if not reply.strip() or not HEADER.search(reply):
        return None
    try:
        state = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    import state_answer as sa
    bad = problems(reply, state, rec.get("name"), sa.person_names(data.get("cwd") or os.getcwd()))
    if not bad:
        return None
    listed = "; ".join(f'"{b[:100]}" ({why})' for b, why in bad[:3])
    return (f"Waiting list holds items that are not this session's own waits: {listed}. A waiting list "
            f"names only rows of {path} keyed resumes: (run state_answer.py and copy its Waiting on you "
            "lines). Move other sessions' or fleets' items under 'Sent to other sessions' or "
            "'Handed on, not ours' with their owner, or say 'Nothing is waiting on this session'. "
            "Only the Admiral lists other fleets' waits.")
