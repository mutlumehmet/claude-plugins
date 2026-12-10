#!/usr/bin/env python3
"""Audit: is every message the person typed cited in the session's state file?

Usage: state_audit.py [--session <id>] [--state-file <path>] [--since <time>] [--mark] [--json]
       state_audit.py --week [--days 7] [--out <file>]      scorecard for every session with a state file

A status round runs it for its own session (no --session: this session) and fixes the state file
the same turn. "Missing" means: a message of the person's (see transcript.py: typed, typed while
the session was busy, and question-box answers; slash commands left out) whose 8-character id
appears nowhere in the state file. Every message ends up cited somewhere: as an ask, a yes, a
decision, a rule, or under "Reviewed, no ask". That keeps the check mechanical, so a
question-shaped ask cannot pass as "not an ask" without being listed.

--since defaults to the record's lastAuditAt. A session that has none yet and took over from
another (previousSessionId) also audits its predecessor from that one's lastAuditAt (or start) to
this session's start, so messages typed between the last round and the handover are not skipped.
--mark stores now as lastAuditAt, only when nothing is missing, so a miss is listed again next round. Hook errors logged since then are reported too.

--week writes a scorecard: per session, messages, cited, missing, and the "Reviewed, no ask" ids
with their text. A DIFFERENT session (not the one graded) reads the no-ask list and counts any that
were really asks as missing.

Hand-typed times: a row of the state file (outside `<!-- -->` comments) with an approximate clock
time such as `~10:25` or `~ 18:35` is listed as HAND-TYPED TIME and counts like a missing message
(exit 1, no --mark). Only rows written after the check first met the file count: its first run
records the rows already there, by their exact text (`~/.config/orca-strator/hand-typed-baseline/`),
so history as it stands never fails a handover; an old row edited later counts as new, and a new
state file's rows are judged from its second audit on. A decimal or a duration (`~0.07 s`, `~4h45`, `~1:30 h`) is not a clock time. Times come from the clock: `date -u +%FT%TZ`, or a timestamp a tool printed.
Why: on 9 Dec 2026 an orchestrator wrote "~10:25" for an event at 09:26:25Z and the Admiral wrote
"~18:35" for a commit made at 17:35; both were typed from memory. A row that cannot get its real
time says "time not recorded" instead.

Incomplete asks: a row under "Waiting on their yes" without all four ask keys (what:, step:,
asked:, last told:; see ask_gate.py) is listed as MISSING ASK KEYS and counts like a missing message
(exit 1, no --mark). Rows in the gate's one install snapshot of the project's state files
(`~/.config/orca-strator/ask-gate-baseline/`) are listed as OLD ASK and not counted; a row written
or edited later, or in a file created after the snapshot, is judged. A complete row whose last told: is older than the project's askGate.maxAgeHours
(default 24) is listed as STALE ASK, not counted: the gate in ask_gate.py stops sleep, hand-over,
park and release on it. Why: an ask held only in a state file, with no decision page and no
reminder, went unasked for three days while its session slept.

Exit code: 0 when nothing is missing, 1 when something is, 2 on a usage problem.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reporting  # noqa: E402
import session_record as sr  # noqa: E402
import state_hook  # noqa: E402
import offers  # noqa: E402
import ask_gate  # noqa: E402
import transcript  # noqa: E402


def iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat(timespec="seconds") if epoch else None


def windows(rec, since):
    """[(sessionId, since, until)] to audit: this session, plus the predecessor gap after a handover."""
    sid = rec["sessionId"]
    start = since if since is not None else rec.get("lastAuditAt")
    out = [(sid, start, None)]
    prev = rec.get("previousSessionId")
    if since is None and not rec.get("lastAuditAt") and prev:
        p = sr.load(prev)
        out.insert(0, (prev, p.get("lastAuditAt") or p.get("startedAt"), None))
    return out


APPROX_TIME = re.compile(r"(?<![\w~])~\s?(?:[01]?\d|2[0-3]):[0-5]\d(?![\d:])(?!\s?(?:h|hr|hrs|hours?|min|mins|minutes?)\b)")
COMMENT = re.compile(r"<!--.*?-->", re.S)


BASELINE_DIR = Path("~/.config/orca-strator/hand-typed-baseline").expanduser()


def _line_key(line):
    import hashlib
    return hashlib.sha1(line.strip().encode()).hexdigest()[:16]


def hand_typed_times(state_text, baseline=None):
    """[(line number, line)] of rows outside comments that carry an approximate clock time like
    ~10:25 (a ':' between an hour 0 to 23 and minutes; '~0.07 s' or '~4h45' are not times). Rows
    whose text is in `baseline` (a set of line keys) are left out: they were there before the check."""
    out = []
    blanked = COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), state_text)
    raw = state_text.splitlines()
    for n, line in enumerate(blanked.splitlines(), 1):
        if APPROX_TIME.search(line) and not (baseline and _line_key(raw[n - 1]) in baseline):
            out.append((n, raw[n - 1].strip()))
    return out


def time_baseline(path, state_text, base_dir=None):
    """The line keys of rows with an approximate time that the file held when this check first met
    it. The first call records every such row (old history is never failed); later rows are judged."""
    d = Path(base_dir) if base_dir else BASELINE_DIR
    f = d / (re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.realpath(path)) + ".json")
    try:
        return set(json.loads(f.read_text()))
    except (OSError, ValueError, TypeError):
        pass
    keys = sorted({_line_key(l) for _, l in hand_typed_times(state_text)})
    try:
        d.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(keys))
    except OSError:
        pass
    return set(keys)


def audit(rec, state_text, since=None, reader=transcript.his_messages, turn_reader=transcript.turns, baseline=None,
          ask_baseline=None):
    """{messages, cited, missing: [...], no_ask: [...]} for one session record."""
    msgs = []
    for sid, frm, until in windows(rec, since):
        for m in reader(sid, frm):
            at = transcript.parse_time(m["at"])
            if until and at and at.timestamp() > float(until):
                continue
            msgs.append(m)
    missing = [m for m in msgs if m["id"] not in state_text]
    role = rec.get("role") or sr.role_of(rec.get("name") or "")
    offer_miss, why_built = [], []
    if role in ("orchestrator", "admiral", "solo") and turn_reader:
        tns = []
        for sid, frm, until in windows(rec, since):
            tns.extend(t for t in turn_reader(sid, frm)
                       if not (until and transcript.parse_time(t["at"]) and transcript.parse_time(t["at"]).timestamp() > float(until)))
        offer_miss, why_built = offers.audit_turns(tns, state_text)
    no_ask_body = next((b for h, b in state_hook.sections(state_text) if h.lower().startswith("reviewed")), "")
    no_ask = [m for m in msgs if m["id"] in no_ask_body]
    people = ask_gate.sa.person_names(rec.get("cwd"))
    held = ask_gate.held_rows(state_text, rec.get("name"), people, baseline=ask_baseline)
    return {"messages": len(msgs), "cited": len(msgs) - len(missing), "missing": missing, "no_ask": no_ask,
            "offers_unrecorded": offer_miss, "built_after_why": why_built,
            "hand_typed_times": hand_typed_times(state_text, baseline),
            "incomplete_waiting": [h for h in held if h["missing"]],
            "old_unkeyed_waiting": [h for h in ask_gate.held_rows(state_text, rec.get("name"), people)
                                    if h["missing"] and ask_baseline and ask_gate._line_key(h["row"]) in ask_baseline],
            "stale_waiting": [h for h in held if h["stale"] and not h["missing"]]}


def hook_errors(since_epoch):
    try:
        lines = state_hook.LOG.read_text().splitlines()
    except OSError:
        return []
    cut = iso(since_epoch) or ""
    return [l for l in lines if l[:25] >= cut]


def one(a):
    if a.session:
        sid = a.session
    else:
        me = reporting.this_session()
        if not me:
            print("Give --session, or run inside a Claude Code session.", file=sys.stderr)
            return 2
        sid = me["sessionId"]
    rec = sr.load(sid) or {"sessionId": sid}
    rec["sessionId"] = sid
    path = a.state_file or rec.get("stateFile")
    if not path:
        print(f"Session {sid[:8]} has no state file in its record; pass --state-file.", file=sys.stderr)
        return 2
    try:
        text = Path(path).read_text()
    except OSError as e:
        print(f"Cannot read {path}: {e.strerror}", file=sys.stderr)
        return 2
    since = transcript.parse_time(a.since).timestamp() if a.since else None
    res = audit(rec, text, since, baseline=time_baseline(path, text),
                ask_baseline=ask_gate.baseline_for(path, rec.get("cwd") or os.getcwd()))
    errs = hook_errors(since or rec.get("lastAuditAt"))
    bad = bool(res["missing"] or res["hand_typed_times"] or res["incomplete_waiting"])  # offers and why-builds are listed for fixing, not counted as missing
    if a.mark and not bad:  # a miss stays listed until the file cites it
        sr.update(sid, lastAuditAt=int(time.time()))
    if a.json:
        print(json.dumps(dict(res, state_file=path, hook_errors=errs), indent=1))
    else:
        print(f"State audit {sid[:8]} ({path}): {res['messages']} message(s), {res['cited']} cited, "
              f"{len(res['missing'])} missing" + (f", {len(res['hand_typed_times'])} hand-typed time(s)"
                                                    if res["hand_typed_times"] else "")
              + (f", {len(res['incomplete_waiting'])} incomplete waiting row(s)." if res["incomplete_waiting"] else "."))
        for m in res["missing"]:
            print(f"  MISSING {m['id']} {m['at']} [{m['kind']}] {m['text'][:200]!r}")
        for n, line in res["hand_typed_times"]:
            print(f"  HAND-TYPED TIME line {n}: {line[:200]!r}: replace the ~time with one from the clock "
                  "(date -u +%FT%TZ, or a tool's timestamp), or write 'time not recorded'")
        for h in res["incomplete_waiting"]:
            print(f"  MISSING ASK KEYS {ask_gate.describe(h)}: a Waiting on their yes row needs what:, step:, "
                  "asked: (decision channel id or link) and last told: (UTC)")
        for h in res["old_unkeyed_waiting"]:
            print(f"  OLD ASK {ask_gate.describe(h)}: from before the gate, not counted; close it with a status "
                  "word or add the four keys")
        for h in res["stale_waiting"]:
            print(f"  STALE ASK {ask_gate.describe(h)}: remind the person and set last told:")
        for o in res["offers_unrecorded"]:
            print(f"  OFFER NOT RECORDED {o['at']} {o['text'][:200]!r}: no row of the file mentions it: record it (Waiting if still open, Decisions if answered)")
        for w in res["built_after_why"]:
            print(f"  BUILT AFTER WHY {w['at']} {w['text'][:160]!r}: check the why was answered and the build asked for")
        if errs:
            print(f"  Hook errors since last audit: {len(errs)} (see {state_hook.LOG})")
    return 1 if bad else 0


def week(a):
    cut = time.time() - a.days * 86400
    rows, lines = [], [f"# State audit scorecard, last {a.days} days ({iso(time.time())})", "",
                       "Grade the no-ask list in a DIFFERENT session than the one listed: a real ask there counts as missing.", ""]
    for p in sorted(sr.RECORDS_DIR.glob("*.json")):
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if not rec.get("stateFile") or (rec.get("updatedAt") or 0) < cut:
            continue
        try:
            text = Path(rec["stateFile"]).read_text()
        except OSError:
            text = ""
        res = audit(rec, text, since=cut)
        if not res["messages"]:
            continue
        rows.append(res)
        lines.append(f"## {rec.get('name') or rec['sessionId'][:8]} ({rec.get('role')}, {rec['sessionId'][:8]})")
        lines.append(f"- messages {res['messages']}, cited {res['cited']}, missing {len(res['missing'])}")
        if res["offers_unrecorded"] or res["built_after_why"]:
            lines.append(f"- offers not recorded {len(res['offers_unrecorded'])}, built after a why question "
                         f"{len(res['built_after_why'])}")
        for m in res["missing"]:
            lines.append(f"- MISSING {m['id']} {m['at']}: {m['text'][:400]!r}")
        for m in res["no_ask"]:
            lines.append(f"- no-ask {m['id']} {m['at']}: {m['text'][:400]!r}  -> grader: ask? (y/n)")
        lines.append("")
    total = sum(len(r["missing"]) for r in rows)
    lines.insert(2, f"Sessions: {len(rows)}. Missing before grading: {total}.")
    out = "\n".join(lines) + "\n"
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(out)
        print(f"Wrote {a.out}: {len(rows)} session(s), {total} missing before grading.")
    else:
        print(out)
    return 1 if total else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session")
    ap.add_argument("--state-file")
    ap.add_argument("--since")
    ap.add_argument("--mark", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--week", action="store_true")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out")
    a = ap.parse_args()
    return week(a) if a.week else one(a)


if __name__ == "__main__":
    sys.exit(main())
