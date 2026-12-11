#!/usr/bin/env python3
"""Stop hook entry: the orca-fleet checks on a final reply, in order, under one block budget.

Checks, in order (the first that fails blocks the stop):
1. state: a state question's reply opens with the state block (state_prompt_hook.on_stop).
2. offers: every "Reply yes to X" style offer in the reply has a keyed row under "Waiting on their
   yes" in the session's state file (offers.py). Only for sessions that talk to the person: the
   check is skipped for lanes, checkers and sessions with no orca record or no state file.
3. waiting list: a "waiting on you" / "open for you" / "needs you" list in any reply names only
   rows of the session's own state file keyed resumes: (waiting_list.py); orchestrator and solo only.
4. system first: a reply that hands the person a setup step or names a guard denial carries a
   Tooling, Why not the tooling or Rule-required line (system_first.py); same roles as offers.
5. not live: a reply that says an item is not live, not built or still refused carries a `Checked:`
   line or a line starting "Not checked live" (live_claim.py); same roles as offers.
6. back-links: a reply that reports `merged #N` is held while an item that PR names has no line
   about it in the project's item log (item_backlinks.py); same roles as offers.
7. receipts: a lane's reply that reports its own build started carries a receipt (a sha, a
   branch or a plan path; item_backlinks.py, at most two holds per reply text); lanes only.
8. local link: a reply with a local address (localhost or 127.0.0.1 with a port) needs the project's
   `preview.open` command run in the last hour (local_link.py); every role, only in a project with
   a fleet config.
9. freshness Ack: after the freshness hook told the session that a plugin or a rules file changed,
   the reply carries a line starting "Ack:" naming it (freshness.py); every role.
10. seats: an Admiral roll-up has, in the roll-up log file and not in the chat, the whole block of a
   fresh, unpiped `successor.py --seats --rollup --log` run and an Order or Reason line for each of
   its ACTION lines (rollup_check.py); admiral only.
11. alerts: an owner's status or loop reply is held while an ACTION row of a configured check
   (`alertChecks`) has neither a receipt in its state file nor a `Kept: <id> because <file:line>` line
   citing a real rule line (alerts.py); every role that owns a check.
More checks are added to CHECKS; they share the budget. Order: state, offers, waiting list, system
first, not live, back-links, receipts, local link, freshness Ack, seats, alerts.

Budget: at most MAX_BLOCKS blocks in a row. Claude Code sets `stop_hook_active` on a stop that
follows a block; a stop without it starts the count again. When the budget is spent the stop goes
through and the reason is logged, so a check can never loop.

Never breaks a stop: any error lets the reply through (exit 0) and goes to stderr.
"""

import json
import os
import sys
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BUDGET_DIR = Path("~/.config/orca-strator/state-prompt").expanduser()
MAX_BLOCKS = 2
TALKS_TO_PERSON = ("orchestrator", "admiral", "solo")


def err(msg):
    print(f"orca-fleet stop checks: {msg}", file=sys.stderr)


def _budget_path(sid):
    return BUDGET_DIR / f"{os.path.basename(sid)}.stop.json"


def blocks_used(sid, active):
    if not active:
        return 0
    try:
        return int(json.loads(_budget_path(sid).read_text()).get("blocks") or 0)
    except (OSError, ValueError, AttributeError):
        return 0


def set_blocks(sid, n):
    if n == 0:  # nothing to remember: no file, so a session that never blocks never writes one
        try:
            _budget_path(sid).unlink()
        except OSError:
            pass
        return
    try:
        BUDGET_DIR.mkdir(parents=True, exist_ok=True)
        _budget_path(sid).write_text(json.dumps({"blocks": n}))
    except OSError:
        pass


def _record(sid):
    import session_record as sr
    try:
        return sr.load(sid) or {}
    except Exception:
        return {}


def _reply(data):
    reply = data.get("last_assistant_message")
    if isinstance(reply, str) and reply.strip():
        return reply
    import state_prompt_hook
    return state_prompt_hook.last_reply(data.get("transcript_path") or "")


def check_state(data, ctx):
    import state_prompt_hook
    return state_prompt_hook.on_stop(data)


def check_offers(data, ctx):
    rec = ctx["record"]
    import session_record as sr
    role = rec.get("role") or sr.role_of(rec.get("name") or "")
    path = rec.get("stateFile")
    if role not in TALKS_TO_PERSON or not path:
        return None
    try:
        state = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    reply = ctx["reply"]()
    if not reply.strip():
        return None
    import offers
    missing = offers.unrecorded(reply, state)
    if not missing:
        return None
    listed = "; ".join(f'"{o["text"][:120]}"' for o in missing[:3])
    return (f"Offer not recorded: {listed}. Before the turn ends, act on it now, or write a row under "
            f"'## Waiting on their yes' in {path} with the offer's bold yes phrase, in bold, word for word (its words, if none is bold) and a key (resumes: <your item>, "
            "or to: <session>). Writing the row is the fix; deleting the offer from the reply is not.")


def check_waiting_list(data, ctx):
    import waiting_list
    return waiting_list.check_reply(data, ctx)


def check_system_first(data, ctx):
    import system_first
    return system_first.check_reply(data, ctx)


def check_not_live(data, ctx):
    import live_claim
    return live_claim.check_reply(data, ctx)


def check_backlinks(data, ctx):
    import item_backlinks
    return item_backlinks.check_reply(data, ctx)


def check_receipts(data, ctx):
    import item_backlinks
    return item_backlinks.check_reply_receipt(data, ctx)


def check_local_link(data, ctx):
    import local_link
    return local_link.check_reply(data, ctx)


def check_freshness(data, ctx):
    import freshness
    return freshness.check_reply(data, ctx)


def check_seats(data, ctx):
    import rollup_check
    return rollup_check.check_reply(data, ctx)


def check_alerts(data, ctx):
    import alerts
    return alerts.check_reply(data, ctx)


CHECKS = (("state", check_state), ("offers", check_offers), ("waiting list", check_waiting_list),
          ("system first", check_system_first), ("not live", check_not_live), ("back-links", check_backlinks),
          ("receipts", check_receipts), ("local link", check_local_link), ("freshness Ack", check_freshness), ("seats", check_seats),
          ("alerts", check_alerts))


def run(data):
    sid = data.get("session_id")
    if not sid:
        return None
    used = blocks_used(sid, bool(data.get("stop_hook_active")))
    cache = {}

    def reply():
        if "r" not in cache:
            cache["r"] = _reply(data) or ""
        return cache["r"]

    ctx = {"record": _record(sid), "reply": reply}
    for name, check in CHECKS:
        try:
            reason = check(data, ctx)
        except Exception:
            err(f"{name} failed: " + traceback.format_exc().replace("\n", " | "))
            continue
        if not reason:
            continue
        if used >= MAX_BLOCKS:
            err(f"budget of {MAX_BLOCKS} blocks spent, letting the reply through: {name}: {reason[:200]}")
            set_blocks(sid, 0)
            return None
        set_blocks(sid, used + 1)
        return f"{reason} (Stop check {name}, block {used + 1} of {MAX_BLOCKS}.)"
    set_blocks(sid, 0)
    return None


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if not isinstance(data, dict):
            return 0
        reason = run(data)
        if reason:
            print(reason, file=sys.stderr)
            return 2
    except Exception:
        err("failed: " + traceback.format_exc().replace("\n", " | "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
