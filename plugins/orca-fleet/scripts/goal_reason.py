#!/usr/bin/env python3
"""Five parts: a question box to the person carries Context, Why asking, Concept, Suggestion and Blocks.

Why: the person, 10 Dec 2026: "you are not reminding me of the reason for the thing we are doing.
You are just saying, 'I'm going to do this, this, this. Do you approve?' but you are not saying,
'I'm going to do this, this, this because this. The reason is this, and the goal is this.'" The rule
(orca-fleet conduct, Questions for the person, step 8, and the admiral, join-lane and join-checker
skills): every ask to the person says the goal (what we are trying to achieve) and the reason (why
this step, what it unblocks) before the action.

Then, 11 Dec 2026, asking for every question to say "what is the context, why he's asking this
question, the reason, an explanation of the concept, and also a suggestion". So a question now has
five parts: Context (what we are doing and where it stands, the goal included), Why asking (the
reason), Concept (any technical or business term in one plain sentence), Suggestion (the recommended
answer and why) and Blocks (what waits on the answer, or "nothing, building on the suggestion").

What this checks, and only this: a PreToolUse hook on AskUserQuestion, for every fleet role
(orchestrator, admiral, lane, solo with a state file; a checker, which keeps none, by its role). Context and Why asking must be in each
question's own text, since the person reads it before any option: Context by the word "context" or
"goal", Why asking by "why asking", "reason", "because" or "why" (so "Goal:" and "Reason:" still
count). Concept, Suggestion and Blocks may be in the question text or in the recommended option's
preview or description (the option labelled "(Recommended)", else the first): Concept by "concept",
Suggestion by "suggest..." or "recommend...", Blocks by "blocks", "blocking" or "waits". A plain
yes/no (the question says "Reply yes", carries a `Rule-required:` label, or has two options that
are one yes (Yes, Approve, Merge, OK) and one no (No, Wait, Hold, Not, Cancel, Skip, Stop, Later)) needs
Context and Why asking only. A box that misses a part on any question is refused with the example to copy, at most
BOX_MAX times in BOX_WINDOW per session, then let through, so a wrong refusal can never stall a
session. Asks in plain text replies ("Reply yes to ...") and in
relayed lines are not checked: words like "goal" in a long reply say nothing reliable about where
the ask is, so those stay a written rule.

Usage by hand:
    goal_reason.py --text "<question text>" [--preview "<recommended option's preview>"] [--yes-no]
        exit 1 when a part is missing
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TALKS_TO_PERSON = ("orchestrator", "admiral", "solo", "lane", "checker")
BOX_DIR = Path("~/.config/orca-strator/state-prompt").expanduser()
BOX_MAX = 2
BOX_WINDOW = 10 * 60

CONTEXT = re.compile(r"(?i)\b(?:context|goals?)\b")
WHY = re.compile(r"(?i)\b(?:reasons?|because|why)\b")
CONCEPT = re.compile(r"(?i)\bconcepts?\b")
SUGGESTION = re.compile(r"(?i)\b(?:suggest\w*|recommend\w*)")
BLOCKS = re.compile(r"(?i)\b(?:blocks?|blocking|waits?)\b")
IN_QUESTION = (("context", CONTEXT), ("why asking", WHY))
IN_QUESTION_OR_PREVIEW = (("concept", CONCEPT), ("suggestion", SUGGESTION), ("blocks", BLOCKS))
YES_NO_TEXT = re.compile(r"(?i)\breply yes\b|\brule-required:")
YES_WORDS = ("yes", "approve", "merge", "ok", "okay")
NO_WORDS = ("no", "wait", "hold", "not", "don't", "cancel", "skip", "stop", "later")
EXAMPLE = ('"Context: the sales team needs the new screen by Monday; it is built and checked. Why asking: '
           'only you can approve the merge. Action: merge #123?" with, in the recommended option\'s preview, '
           '"Concept: a merge puts the change on the test site. Suggestion: merge, the checks are green. '
           'Blocks: the Monday demo waits on it."')


def missing(text, preview="", yes_no=False):
    """The parts a question lacks, from 'context', 'why asking', 'concept', 'suggestion', 'blocks'.
    Context and Why asking count only in the question text; the other three in either."""
    text = text or ""
    both = text + "\n" + (preview or "")
    out = [name for name, rx in IN_QUESTION if not rx.search(text)]
    if not yes_no:
        out += [name for name, rx in IN_QUESTION_OR_PREVIEW if not rx.search(both)]
    return out


def recommended_text(q):
    """Preview and description of the recommended option: the one labelled Recommended, else the first."""
    opts = [o for o in (q.get("options") or []) if isinstance(o, dict)]
    if not opts:
        return ""
    rec = next((o for o in opts if "recommend" in str(o.get("label") or "").lower()), opts[0])
    return "\n".join(str(rec.get(k) or "") for k in ("preview", "description"))


def is_yes_no(q):
    """A plain yes/no: 'Reply yes', a Rule-required label, or two options that start with yes/no words."""
    if YES_NO_TEXT.search(str(q.get("question") or "")):
        return True
    opts = [o for o in (q.get("options") or []) if isinstance(o, dict)]
    if len(opts) != 2:
        return False
    first = [re.split(r"[\s,.:(]+", str(o.get("label") or "").strip().strip("\"'\u201c\u2018").lower(),
                      maxsplit=1)[0] for o in opts]
    return (first[0] in YES_WORDS and first[1] in NO_WORDS) or (first[0] in NO_WORDS and first[1] in YES_WORDS)


def box_misses(tool_input):
    """[(question text, [missing parts])] for each question in the box that lacks a goal or reason."""
    out = []
    for q in (tool_input or {}).get("questions") or []:
        if not isinstance(q, dict):
            continue
        text = str(q.get("question") or "")
        m = missing(text, recommended_text(q), is_yes_no(q))
        if m:
            out.append((text, m))
    return out


def _box_count(sid, add=False):
    p = BOX_DIR / f"{os.path.basename(sid)}.goal.json"
    now = time.time()
    try:
        d = json.loads(p.read_text())
        n = int(d.get("n") or 0) if now - float(d.get("at") or 0) < BOX_WINDOW else 0
    except (OSError, ValueError, AttributeError):
        n = 0
    if add:
        try:
            BOX_DIR.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"n": n + 1, "at": now}))
        except OSError:
            pass
    return n


def on_box(data):
    """PreToolUse on AskUserQuestion: the reason to refuse the box, or None."""
    sid = data.get("session_id")
    if not sid:
        return None
    import session_record as sr
    rec = sr.load(sid) or {}
    role = rec.get("role") or sr.role_of(rec.get("name") or "")
    # Checkers keep no state file, so for them the role alone decides.
    if role not in TALKS_TO_PERSON or (role != "checker" and not rec.get("stateFile")):
        return None
    misses = box_misses(data.get("tool_input"))
    if not misses:
        return None
    if _box_count(sid) >= BOX_MAX:
        print(f"orca-fleet five parts: box budget spent, letting it through: {misses[0][0][:120]}", file=sys.stderr)
        return None
    _box_count(sid, add=True)
    text, parts = misses[0]
    return (f"orca-fleet five parts: the question \"{text[:120]}\" has no {', no '.join(parts)}. "
            "Every question carries Context (what we are doing and where it stands, the goal included) and "
            "Why asking (the reason) in its own text, and Concept (a term in one plain sentence), Suggestion "
            "(the recommended answer and why) and Blocks (what waits, or 'nothing, building on the suggestion') "
            "in the question or the recommended option's preview; a plain yes/no needs only the first two. "
            f"One clause each is enough. Example: {EXAMPLE} (conduct, Questions for the person, step 8).")


def main(argv=None):
    if argv is None and not sys.stdin.isatty() and len(sys.argv) == 1:
        try:
            data = json.loads(sys.stdin.read() or "{}")
            why = on_box(data) if isinstance(data, dict) else None
            if why:
                print(why, file=sys.stderr)
                return 2
        except Exception:
            print("orca-fleet five parts: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
        return 0
    p = argparse.ArgumentParser(description="Check that a question carries its five parts.")
    p.add_argument("--text", required=True)
    p.add_argument("--preview", default="")
    p.add_argument("--yes-no", action="store_true")
    a = p.parse_args(argv)
    m = missing(a.text, a.preview, a.yes_no)
    if m:
        print("missing: " + ", ".join(m))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
