#!/usr/bin/env python3
"""System first: a reply or question box that hands the person a setup step names the tooling.

Why: sessions hit a missing account, role or sign-in, or a permission guard that refused a step,
and handed the step to the person ("you'll need to create the test account", "the classifier
denied it, can you run it?"). The person's words: it is a blocker, delegate it, and avoid this
happening again. The rule (orca-fleet conduct and admiral, Questions for the person, System first):
tooling is a committed, re-runnable script or config merged by a PR; a setup step done by hand is a
stopgap; a guard denial is never retried or handed to another session. So a text that hands the
person a setup step, or names a guard denial, must carry one of these lines:
    Tooling: <the lane or PR building the re-runnable route>
    Why not the tooling: <the real reason it cannot be built>
    Rule-required: <the rule that makes it the person's own step>

What triggers (the method, so a count can be repeated): in the text outside code blocks, `>` lines
and quoted text, a sentence that both hands a step to the person (HANDOFF, e.g. "you need to",
"can you", "please", "I need you to") and names a setup noun (SETUP: account, role, sign-in, env
var, mailbox, profile, column, permission, invite, test user); or any sentence naming a guard
denial (DENIAL, e.g. "the classifier denied", "blocked by the permission check"). A sentence is
exempt when it is one of the person's own steps by rule (EXEMPT: a merge, release, email or send
yes; pasting a secret; the final Save, Submit or Approve click; a two-factor, OAuth or passkey
sign-in; a `!` command).

Used by stop_checks.py (final replies) and by this script as a PreToolUse hook on AskUserQuestion
(the question and its options). Usage by hand:
    system_first.py --text "<reply>"         prints the triggering sentences, exit 1 if any
    system_first.py --transcript <file>      counts finals and boxes that would be blocked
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

# A step aimed at the person: a hand-off cue anywhere in the sentence, or the sentence opening on the
# step itself (an imperative). Either way it also needs a setup action and a setup noun.
CUE = re.compile(
    r"(?i)\b(?:you(?:'ll|'d|\s+will|\s+would)?\s+(?:need(?:\s+to)?|have\s+to|must|should)\s"
    r"|(?:can|could|would)\s+you\b|please\b|i\s+need\s+you\s+to|needs\s+you\s+to|over\s+to\s+you"
    r"|on\s+your\s+side|your\s+(?:own\s+)?hands|only\s+you\s+can|yourself\b"
    r"|(?:type|say)\s+[^.\n]{0,40}\bin\s+(?:the\s+)?[\w*#. ]{1,30}\s+window\b"
    r"|say\s+[\"'*]?allow)")
ACTION = r"(?:create|add|set\s+up|invite|grant|give|enable|switch\s+on|turn\s+on|sign\s+in|log\s+in|configure|connect|reset|change|type|run|allow)"
ACTION_ANY = re.compile(rf"(?i)\b{ACTION}\b")
IMPERATIVE = re.compile(rf"(?i)^\W*(?:then\s+|and\s+|or\s+|first\s+)?(?:go\s+to\s+[^,.]{{1,60}}?\s+and\s+)?{ACTION}\b")
SETUP = re.compile(
    r"(?i)\b(?:accounts?|roles?|sign[\s-]?ins?|log[\s-]?ins?|logins?|env(?:ironment)?\s+var(?:iable)?s?"
    r"|mailbox(?:es)?|(?:browser\s+)?profiles?|columns?|permissions?|invites?|test\s+users?|seats?|settings?"
    r"|users?|person\s+to|(?<=add\s)(?:the\s+)?(?:person|people|member)s?)\b")
DENIAL = re.compile(
    r"(?i)\b(?:classifier|permission\s+(?:check|rule|prompt)|auto\s+mode|guard|sandbox|safety\s+check"
    r"|automatic\s+check)\b[^.\n]{0,40}\b(?:refused|denied|blocked|rejected|said\s+no|stopped)\b"
    r"|\b(?:refused|denied|blocked|rejected|stopped)\s+by\s+(?:the\s+|its\s+own\s+|its\s+)?"
    r"(?:classifier|permission|guard|auto\s+mode|sandbox|safety\s+check|automatic\s+check)")
EXEMPT = re.compile(
    r"(?i)\b(?:merge|release|send|sends|email|e-mail|post)\b[^.\n]{0,60}\byes\b|\byes\b[^.\n]{0,60}"
    r"\b(?:merge|release|send|email|post)\b|\bpaste\b[^.\n]{0,40}\b(?:secret|key|token|password)"
    r"|\btype\b[^.\n]{0,20}\bpassword|\b(?:click|press)\s+(?:the\s+)?(?:final\s+)?[\"'`*]{0,2}(?:save|submit|approve)"
    r"|\b(?:two[\s-]factor|2fa|mfa|oauth|passkey|consent|reconnect)\b|/mcp\b|/login\b|\blive\s+release\b|(?:^|\s|`)!\s?[a-z]")
LABEL = re.compile(r"(?im)^\W*(?:tooling|why\s+not\s+the\s+tooling|rule-required)\s*:\s*\S")
FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
QUOTED = re.compile(r"\"[^\"\n]{13,400}\"|“[^”\n]{13,400}”")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
TALKS_TO_PERSON = ("orchestrator", "admiral", "solo")
BOX_DIR = Path("~/.config/orca-strator/state-prompt").expanduser()
BOX_MAX = 2
BOX_WINDOW = 10 * 60


def visible_text(text):
    text = FENCE.sub(" ", text or "")
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    return QUOTED.sub(" ", text)


def triggers(text, box=False):
    """Sentences that hand the person a setup step or name a guard denial, unless the text (outside
    code blocks and quotes) carries a Tooling / Why not the tooling / Rule-required line."""
    seen = visible_text(text)
    if LABEL.search(seen):
        return []
    hits = []
    for s in SENTENCE.split(seen):
        s = s.strip()
        if not s or EXEMPT.search(s):
            continue
        # In a box an option is usually what this session will do ("Invite both"), so only a cue counts.
        handoff = (CUE.search(s) and ACTION_ANY.search(s)) or (not box and IMPERATIVE.search(s))
        if DENIAL.search(s) or (handoff and SETUP.search(s)):
            hits.append(s)
    return hits


def reason(hits, tooling=None):
    where = (f" The project's setup tooling is {tooling}: extend it." if tooling else
             " No setup tooling is recorded for this project (config key checkers.setupTooling): name the lane that builds it.")
    return (f"System first: this hands the person a setup step or names a guard denial: \"{hits[0][:160]}\". "
            "Add a line 'Tooling: <the lane or PR building a re-runnable route>', or 'Why not the tooling: "
            "<the real reason>', or 'Rule-required: <rule>' when it is the person's own step by rule. Never "
            "retry a denied step or hand it to another session." + where)


def _built(root, path):
    """A path that exists: relative to the project root, or absolute or under ~ (tooling that lives
    in another checkout)."""
    p = Path(os.path.expanduser(path))
    return (p if p.is_absolute() else Path(root) / p).exists()


def _tooling(cwd):
    """The project's setup tooling as text for the message, or None when none is built yet.
    `checkers.setupTooling` (or a top-level `setupTooling`) is a path, or a map from a name to a
    path (for example {"demoCheckerAccounts": "~/checkout/scripts/seed-accounts.mts"}); entries
    whose file does not exist are left out."""
    try:
        import session_record as sr
        root = sr.project_root(cwd)
        cfg = json.loads((Path(root) / ".claude" / "orca-strator.json").read_text()) if root else {}
    except Exception:
        return None
    val = cfg.get("setupTooling") or (cfg.get("checkers") or {}).get("setupTooling")
    items = val.items() if isinstance(val, dict) else ([(None, val)] if isinstance(val, str) else [])
    built = [f"{k} ({v})" if k else v for k, v in items
             if isinstance(v, str) and v and root and _built(root, v)]
    return ", ".join(built) or None  # nothing built yet: the message asks for the lane building it


def check_reply(data, ctx):
    """For stop_checks.CHECKS."""
    import session_record as sr
    rec = ctx["record"]
    if (rec.get("role") or sr.role_of(rec.get("name") or "")) not in TALKS_TO_PERSON or not rec.get("stateFile"):
        return None
    hits = triggers(ctx["reply"]())
    return reason(hits, _tooling(data.get("cwd") or os.getcwd())) if hits else None


def box_text(tool_input):
    parts = []
    for q in (tool_input or {}).get("questions") or []:
        if not isinstance(q, dict):
            continue
        parts.append(str(q.get("question") or ""))
        for o in q.get("options") or []:
            if isinstance(o, dict):
                parts += [str(o.get("label") or ""), str(o.get("description") or ""), str(o.get("preview") or "")]
    return "\n".join(p for p in parts if p)


def _box_count(sid, add=False):
    p = BOX_DIR / f"{os.path.basename(sid)}.box.json"
    now = time.time()
    try:
        d = json.loads(p.read_text())
        n = int(d.get("n") or 0) if now - float(d.get("at") or 0) < BOX_WINDOW else 0
        if not n and not add:
            p.unlink()  # an old window: nothing to keep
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
    if (rec.get("role") or sr.role_of(rec.get("name") or "")) not in TALKS_TO_PERSON or not rec.get("stateFile"):
        return None
    hits = triggers(box_text(data.get("tool_input")), box=True)
    if not hits:
        return None
    if _box_count(sid) >= BOX_MAX:
        print(f"orca-fleet system first: box budget spent, letting it through: {hits[0][:120]}", file=sys.stderr)
        return None
    _box_count(sid, add=True)
    return reason(hits, _tooling(data.get("cwd") or os.getcwd())) + " Put the line in the question or the recommended option's preview."


def _corpus(path):
    import transcript
    finals = [t["final"] for t in transcript.turns(path=path) if t["final"]]
    boxes = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"AskUserQuestion"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                for c in (d.get("message") or {}).get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "AskUserQuestion":
                        boxes.append(box_text(c.get("input")))
    except OSError:
        pass
    return finals, boxes


def main(argv=None):
    if argv is None and not sys.stdin.isatty() and len(sys.argv) == 1:
        try:
            data = json.loads(sys.stdin.read() or "{}")
            why = on_box(data) if isinstance(data, dict) else None
            if why:
                print(why, file=sys.stderr)
                return 2
        except Exception:
            print("orca-fleet system first: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
        return 0
    p = argparse.ArgumentParser(description="Find setup hand-offs and guard denials without a tooling line.")
    p.add_argument("--text")
    p.add_argument("--transcript", nargs="*")
    p.add_argument("--show", action="store_true")
    a = p.parse_args(argv)
    if a.text is not None:
        hits = triggers(a.text)
        for h in hits:
            print(h)
        return 1 if hits else 0
    nf = nb = bf = bb = 0
    for t in a.transcript or []:
        finals, boxes = _corpus(t)
        for txt, kind in [(x, "final") for x in finals] + [(x, "box") for x in boxes]:
            hits = triggers(txt, box=(kind == "box"))
            if kind == "final":
                nf += 1
                bf += bool(hits)
            else:
                nb += 1
                bb += bool(hits)
            if hits and a.show:
                print(f"[{kind}] {hits[0][:150]}")
    print(f"{bf} of {nf} final replies and {bb} of {nb} boxes would be blocked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
