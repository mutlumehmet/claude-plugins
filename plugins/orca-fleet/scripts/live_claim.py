#!/usr/bin/env python3
"""Not-live claims carry their check: a reply that says an item is not live, not built or still
refused either names what was checked live or says it was not checked.

Why: an orchestrator told the person a fix was "not live" and quoted an old refusal as today's
behaviour. It read the item log's stale stage; the fix had shipped under another item's PR, whose
body named this item, and nobody had written that back to this item's row. The rule (orca-fleet
conduct, Status answers the person may act on): before saying an item is not live, not built or
still refused, list the merged PRs that name the item and compare each with the production ref
(`productionRef` in the project config), and search that ref for the behaviour itself. A log row's
stage word alone is never the check.

What triggers (the method, so a count can be repeated): in the text outside code blocks, `>` lines
and long quotes, a sentence matching NOT_LIVE: "not live", "isn't live", "not yet live", "not
built", "isn't built", "hasn't been built", "not on production", "not released to production",
"still refused". It passes when the visible text has a line starting `Checked:` followed by
something, or a line starting "Not checked live" (the existing opener for state-now answers, so a
state answer can carry it right after its Waiting on you block).

Used by stop_checks.py on final replies of sessions that talk to the person (orchestrator, admiral,
solo) with an orca record and a state file. Usage by hand:
    live_claim.py --text "<reply>"     prints the triggering sentences, exit 1 if any
"""

import argparse
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from system_first import SENTENCE, visible_text  # noqa: E402

NOT_LIVE = re.compile(
    r"(?i)\b(?:is\s+not|isn'?t|are\s+not|aren'?t|was\s+not|wasn'?t|still\s+not|not)\s+(?:yet\s+)?live\b"
    r"(?![-\s]*(?:data|stream|streamed|streaming|feed|chat|session|preview|demo)\b)"
    r"|\b(?:is\s+not|isn'?t|are\s+not|aren'?t|not|hasn'?t\s+been|haven'?t\s+been|not\s+yet)\s+(?:yet\s+)?built\b"
    r"(?!\s+(?:a|an|the|any|this|that|it|them|yet\s+a)\b)"
    r"|\b(?:is\s+not|isn'?t|are\s+not|aren'?t|not)\s+(?:yet\s+)?(?:on|in|released\s+to|shipped\s+to)\s+production\b"
    r"|\bstill\s+(?:refused|refuses|refusing)\b")
CHECKED = re.compile(r"(?im)^\W*checked\s*:\s*\S")
OPENER = re.compile(r"(?im)^\W*not\s+checked\s+live\b")
TALKS_TO_PERSON = ("orchestrator", "admiral", "solo")


def triggers(text):
    """Sentences claiming not live / not built / still refused, unless the text carries a
    `Checked:` line or a line that starts with "Not checked live" (the first line of a reply, or the
    first line after a state answer's Waiting on you block, which must stay first)."""
    seen = visible_text(text)
    if CHECKED.search(seen) or OPENER.search(seen):
        return []
    return [s.strip() for s in SENTENCE.split(seen) if s.strip() and NOT_LIVE.search(s)]


def reason(hits):
    return (f"Not-live claim without a live check: \"{hits[0][:160]}\". Before saying an item is not "
            "live, not built or still refused: list the merged PRs whose body names the item and compare "
            "each with the production ref (productionRef in the project config), and search that ref for "
            "the behaviour itself; then add a line 'Checked: <the PRs compared and the search run>'. If you "
            "cannot check now, start a line before the claim with 'Not checked live, from <file:line>'. A log row's stage "
            "alone is never the check.")


def check_reply(data, ctx):
    """For stop_checks.CHECKS: sessions that talk to the person, with an orca record and a state file."""
    import session_record as sr
    rec = ctx["record"]
    if (rec.get("role") or sr.role_of(rec.get("name") or "")) not in TALKS_TO_PERSON or not rec.get("stateFile"):
        return None
    hits = triggers(ctx["reply"]())
    return reason(hits) if hits else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--text", required=True)
    args = ap.parse_args(argv)
    hits = triggers(args.text)
    for h in hits:
        print(h)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
