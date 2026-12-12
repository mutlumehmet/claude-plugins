#!/usr/bin/env python3
"""The alert gate: a check script's ACTION rows are orders, acked by a receipt or a cited Kept line.

A project lists its checks in `.claude/orca-strator.json`:

    "alertChecks": [{"name": "drift", "command": "node tools/drift.mjs --alerts", "owner": "orchestrator",
                     "kind": "stage", "keptWords": ["merged, not released"], "overdueHours": 4,
                     "timeoutSec": 60}]

Each check prints one line per row that needs action, and nothing else counts:

    ACTION <id> <kind> <text>

`id` is `<check>:<subject>:<state>` (lower-case check name first, then at least one more part), built
from the record and its wrong value, never from a time or a count, so it is stable across runs and
changes when the state changes. Other lines (including successor.py's upper-case `ACTION MOVE ...`
seat lines) are ignored. Exit 0 with no rows, 3 with any (the gate reads the lines, not the code).

A row is acked for its owner session (the role or a word of the session name in `owner`) when the
owner's state file has either
- a receipt: any line naming the id (a Work in flight, sent or decision row; not a Kept line), or
- `Kept: <id> because <path>:<line>`, where the path is relative to the project root (or absolute),
  is not the state file itself, exists, has that line, and the line or the 3 lines on either side
  name the row's kind or one of the check's `keptWords`. "Expected" with no rule is not a reason.

Stop check (stop_checks.py, "alerts"): an owner's round reply is blocked while a row is not acked.
A round reply is a turn that ran one of the configured commands or alerts.py, or whose prompt is a
status round or a loop (`conduct status`, "status round", a /loop command or an "<name> loop:"
prompt; skill text loaded in the turn does not count). The Stop check never runs a check itself (a
check may take minutes): it adds the rows the turn's own runs printed to the rows stored by the last
`alerts.py run` (STORE_DIR, one file per project, behind a file lock; `run` reuses a check's rows for
CACHE_SECONDS unless --force). Only `alerts.py run` drops a row the check no longer prints, because
only it sees the exit code: a filtered or failed run in the turn never clears a row.

A receipt is a state line that names the id, is not a Kept line, records an action (a `#<n>`, a
`to:` or a word such as sent, merged, recorded, corrected, fixed, moved, done) and gives no excuse
("expected", "known", "as before", "no corrections").

Overdue: a row not acked within its check's `overdueHours` (default 4) since it first showed is
OVERDUE. `alerts.py overdue` prints `OVERDUE <id> <owner> <hours>h <text>`; the Admiral's roll-up
names each one (rollup_check.py).

Why: a drift check printed the same stage mismatches every round; an orchestrator logged them twice
as "expected, no corrections", and eight items kept a wrong stage until the person noticed one by
hand. A written rule in a skill was not enough, so the rows are now checked at the reply.

A check that exits non-zero with no ACTION line, times out or does not start becomes one row itself
(`<check>:check:<exitN|timeout|error>`, kind `read`), added to the stored rows, so a refusal with its
reasons as prose is never taken as "nothing to do" and the stored rows keep their clocks. A turn
whose last run of an owned check threw its standard output away (`>/dev/null`, `&>/dev/null`, or an
`exec >/dev/null` before it; `2>/dev/null` alone keeps the rows) is held: that check has not been run.

Fails open: an unreadable config or transcript lets the reply through.
"""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STORE_DIR = Path("~/.config/orca-strator/alerts").expanduser()
CACHE_SECONDS = 10 * 60
DEFAULT_OVERDUE_HOURS = 4
DEFAULT_TIMEOUT = 60
WINDOW = 3
ROW = re.compile(r"^ACTION ([a-z0-9][\w.-]*:[^\s]+) (\S+) (.+?)\s*$", re.M)
KEPT = re.compile(r"^\s*(?:[-*>]\s*)?(?:\*\*)?Kept:(?:\*\*)?\s*(\S+)\s+because\s+(\S+?):(\d+)\b", re.I | re.M)
ROUND_PROMPT = re.compile(r"\bstatus round\b|\bconduct\s+status\b|<command-args>\s*status\b|<command-name>/loop\b"
                          r"|^\s*/loop\b|<<autonomous-loop|\bloop:", re.I | re.M)
EXCUSE = re.compile(r"\bexpected\b|\bknown\b|\bas before\b|\bno (?:stage )?corrections?\b|\bnothing to do\b", re.I)
ACTED = re.compile(r"#\d+|\bto:|\b(?:sent|merged|recorded|corrected|fixed|moved|opened|replied|reverted|done|acked)\b",
                   re.I)
ANY_KEPT = re.compile(r"^\s*(?:[-*>]\s*)?(?:\*\*)?Kept:", re.I)
DISCARD = re.compile(r"(?:&>|(?<![\d&])1?>)\s*/dev/null")
EXEC_DISCARD = re.compile(r"\bexec\s+(?:&>|1?>)\s*/dev/null")
SEGMENT_END = re.compile(r"\n|\|\||&&|\||;|(?<![>&])&(?![>&])")


def err(msg):
    print(f"orca-fleet alerts: {msg}", file=sys.stderr)


def parse(text):
    """[{id, kind, text}] for every ACTION row in text, first occurrence of each id."""
    rows, seen = [], set()
    for m in ROW.finditer(text or ""):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            rows.append({"id": m.group(1), "kind": m.group(2), "text": m.group(3)})
    return rows


ALL = object()


def _valid(lst):
    return [c for c in lst or [] if isinstance(c, dict) and c.get("name") and c.get("command")]


def checks(cfg, fleet=ALL):
    """The configured checks: top-level `alertChecks`, plus `fleets.<id>.alertChecks` tagged with
    their fleet. With `fleet` given (a session's fleet, or None for none), only the top-level checks
    and that fleet's, where a fleet entry replaces a top-level one of the same name, as other fleet
    keys lay over the top level. With ALL (the default), every top-level check and every check of
    every fleet, so `run` and `overdue` see every copy any session can own. Acks are never shared
    between copies: each copy is acked by its own owners."""
    cfg = cfg or {}
    top = _valid(cfg.get("alertChecks"))
    fleets = cfg.get("fleets") if isinstance(cfg.get("fleets"), dict) else {}
    ids = list(fleets) if fleet is ALL else ([fleet] if fleet in fleets else [])
    out = list(top)
    for fid in ids:
        own = [dict(c, fleet=fid) for c in _valid((fleets.get(fid) or {}).get("alertChecks"))]
        if fleet is not ALL:
            out = [c for c in out if c["name"] not in {o["name"] for o in own}]
        out += own
    return out


def key(check):
    """The store key of a check: its name, prefixed by its fleet for a fleet's own check."""
    return f"{check['fleet']}/{check['name']}" if check.get("fleet") else check["name"]


def owns(check, record):
    """The session owns the check when `owner` is its role or a word of its name."""
    owner = str(check.get("owner") or "").strip().lower()
    if not owner:
        return False
    import session_record as sr
    name = str((record or {}).get("name") or "")
    if check.get("fleet") and check["fleet"] != session_fleet(record):
        return False
    role = (record or {}).get("role") or sr.role_of(name)
    return owner == str(role or "").lower() or bool(re.search(r"\b" + re.escape(owner) + r"\b", name.lower()))


def session_fleet(record):
    """The fleet a session recorded, else the one its name carries, else None."""
    if (record or {}).get("fleet"):
        return record["fleet"]
    import names
    return names.fleet_of(str((record or {}).get("name") or ""))


def owner_label(check):
    """`owner`, or `owner@fleet` for a fleet's own check (so the roll-up names which fleet)."""
    return f"{check.get('owner')}@{check['fleet']}" if check.get("fleet") else str(check.get("owner"))


def store_path(root):
    return STORE_DIR / (hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12] + ".json")


def load_store(root):
    try:
        data = json.loads(store_path(root).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@contextlib.contextmanager
def locked(root):
    """Hold the project's store lock across a read, change and write (another session may run too)."""
    fh = None
    try:
        STORE_DIR.mkdir(parents=True, exist_ok=True)
        fh = open(store_path(root).with_suffix(".lock"), "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
    except OSError as e:
        err(f"no store lock: {e}")
    try:
        yield
    finally:
        if fh:
            fh.close()


def save_store(root, store):
    try:
        STORE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = store_path(root).with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(store, indent=1))
        tmp.replace(store_path(root))
    except OSError as e:
        err(f"cannot save {store_path(root)}: {e}")


def merge_rows(entry, rows, now, keep=False):
    """New rows for one check: keep firstSeen and ackedAt of ids still printed; drop the rest unless keep."""
    old = entry.get("rows") or {}
    new = dict(old) if keep else {}
    for r in rows:
        prev = old.get(r["id"]) or {}
        new[r["id"]] = {"kind": r["kind"], "text": r["text"], "firstSeen": prev.get("firstSeen", now),
                        "lastSeen": now, "ackedAt": prev.get("ackedAt")}
    entry["rows"] = new
    if not keep:
        entry["ranAt"] = now
    return entry


def _failed(check, state, text):
    return [{"id": f"{check['name']}:check:{state}", "kind": "read", "text": f"check {check['name']} {text}"}]


def run_check(check, root):
    """(rows, keep): the check's ACTION rows, and whether the stored rows stay (it could not check).

    A check that refuses says why as rows. A non-zero exit with no ACTION line, a timeout or a
    failure to start is one `<check>:check:<state>` row of kind `read`, added to the rows already
    stored (their clocks keep running), never a clean result.
    """
    try:
        res = subprocess.run(check["command"], shell=True, cwd=str(root), capture_output=True, text=True,
                             timeout=float(check.get("timeoutSec") or DEFAULT_TIMEOUT))
    except subprocess.TimeoutExpired:
        return _failed(check, "timeout", f"timed out after {check.get('timeoutSec') or DEFAULT_TIMEOUT}s"), True
    except (OSError, subprocess.SubprocessError) as e:
        return _failed(check, "error", f"did not start: {e}"), True
    rows = parse(res.stdout)
    if res.returncode != 0 and not rows:
        tail = " ".join(((res.stderr or "") + " " + (res.stdout or "")).split())[-200:]
        return _failed(check, f"exit{res.returncode}", f"exited {res.returncode} with no ACTION line: {tail}"), True
    return rows, False


def refresh(root, cfg, only=None, now=None, force=False, runner=run_check):
    """The store, with every check (or those in `only`) run unless run in the last CACHE_SECONDS."""
    now = now or time.time()
    wanted = {key(c) for c in only} if only is not None else None
    with locked(root):
        store = load_store(root)
        due = [c for c in checks(cfg) if (wanted is None or key(c) in wanted) and (
            force or not (store.get(key(c)) or {}).get("ranAt")
            or now - float(store[key(c)]["ranAt"]) >= CACHE_SECONDS)]
    results = {key(c): runner(c, root) for c in due}  # outside the lock: a check may take minutes
    with locked(root):
        store = load_store(root)
        for name, (rows, keep) in results.items():
            store[name] = merge_rows(store.get(name) or {}, rows, now, keep=keep)
        save_store(root, store)
    return store


def _resolve(root, path):
    p = Path(path).expanduser()
    return p if p.is_absolute() else Path(root) / p


def kept_ok(row_id, kind, kept_words, state_text, root, state_path):
    """(True, None) when a Kept line for row_id cites a real rule line, else (False, why)."""
    why = "no Kept line"
    for m in KEPT.finditer(state_text or ""):
        if m.group(1) != row_id:
            continue
        path, line = _resolve(root, m.group(2)), int(m.group(3))
        try:
            if state_path and path.resolve() == Path(state_path).resolve():
                why = f"Kept cites the state file itself ({m.group(2)})"
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            why = f"Kept cites {m.group(2)}:{line}, which does not exist"
            continue
        if not 1 <= line <= len(lines):
            why = f"Kept cites {m.group(2)}:{line}, past the end of the file ({len(lines)} lines)"
            continue
        window = " ".join(lines[max(0, line - 1 - WINDOW):line + WINDOW]).lower()
        words = [w for w in [kind] + list(kept_words or []) if w]
        if any(str(w).lower() in window for w in words):
            return True, None
        why = f"Kept cites {m.group(2)}:{line}, which does not name {' or '.join(repr(w) for w in words)}"
    return False, why


def has_receipt(row_id, state_text):
    """A state line naming the id that records an action: not a Kept line, no excuse, an action word."""
    for line in (state_text or "").splitlines():
        if row_id in line and not ANY_KEPT.match(line) and not EXCUSE.search(line) and ACTED.search(line):
            return True
    return False


def unacked(store, owned, state_text, root, state_path, now=None):
    """[(check, row id, row, why)] not acked; marks the acked ones in the store."""
    now = now or time.time()
    out = []
    for c in owned:
        for rid, row in ((store.get(key(c)) or {}).get("rows") or {}).items():
            if has_receipt(rid, state_text):
                row["ackedAt"] = row.get("ackedAt") or now
                continue
            ok, why = kept_ok(rid, row.get("kind"), c.get("keptWords"), state_text, root, state_path)
            if ok:
                row["ackedAt"] = row.get("ackedAt") or now
                continue
            row["ackedAt"] = None
            out.append((c["name"], rid, row, why))
    return out


def overdue(root, cfg, now=None):
    """[(id, owner, hours, text)] for rows not acked within their check's overdueHours."""
    now = now or time.time()
    store = load_store(root)
    every = checks(cfg)
    out = []
    for c in every:
        limit = float(c.get("overdueHours") or DEFAULT_OVERDUE_HOURS) * 3600
        for rid, row in ((store.get(key(c)) or {}).get("rows") or {}).items():
            age = now - float(row.get("firstSeen") or now)
            if not row.get("ackedAt") and age >= limit:
                out.append((rid, owner_label(c), int(age // 3600), row.get("text") or ""))
    return out


def read_turn(transcript_path):
    """(bash commands, prompt) of the current turn, or None when unreadable."""
    import rollup_check as rc
    if not transcript_path:
        return None
    try:
        raw = rc._tail(transcript_path)
    except OSError:
        return None
    calls, outputs, prompt = {}, {}, ""
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("isSidechain"):
            continue
        if d.get("type") == "system" and d.get("subtype") == "stop_hook_summary":
            if not any("Stop check" in str(e) for e in d.get("hookErrors") or []):
                calls, outputs, prompt = {}, {}, ""
            continue
        content = (d.get("message") or {}).get("content")
        if d.get("type") == "user" and not d.get("isCompactSummary"):
            is_result = isinstance(content, list) and any(
                isinstance(c, dict) and c.get("type") == "tool_result" for c in content)
            if not is_result:
                text = rc._text(content)
                if d.get("isMeta"):
                    pass  # a skill body is not the prompt; its words would make every turn a round
                elif not text.lstrip().startswith(rc.NOT_A_PROMPT):
                    prompt = text
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use" and c.get("name") == "Bash":
                calls[c.get("id")] = (c.get("input") or {}).get("command") or ""
            elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
                outputs[c["tool_use_id"]] = rc._text(c.get("content"))
    return [(cmd, outputs.get(tid, "")) for tid, cmd in calls.items()], prompt


def _runs_of(check, cmd):
    want = str(check["command"]).strip()
    return bool(want) and want in cmd


def _thrown_away(check, cmd):
    """True when this call ran the check with its standard output sent to /dev/null."""
    want = str(check["command"]).strip()
    before, after = cmd.split(want, 1)
    if EXEC_DISCARD.search(before):
        return True
    return bool(DISCARD.search(SEGMENT_END.split(after, 1)[0]))


def discarded(cmds, owned):
    """Names of owned checks whose LAST run in the turn threw its output away: not run."""
    out = []
    for c in owned:
        runs = [cmd for cmd, _ in cmds if _runs_of(c, cmd)]
        if runs and _thrown_away(c, runs[-1]):
            out.append(c["name"])
    return out


def is_round(cmds, prompt, owned):
    for cmd, _ in cmds:
        if "alerts.py" in cmd or any(_runs_of(c, cmd) for c in owned):
            return True
    return bool(ROUND_PROMPT.search(prompt or ""))


def message(bad, state_path):
    listed = "; ".join(f"{rid} ({why})" for _, rid, _, why in bad[:5])
    more = f" and {len(bad) - 5} more" if len(bad) > 5 else ""
    return (f"Alert rows not acted on: {listed}{more}. A check's ACTION row is an order: act on it this round "
            f"and name its id in a row of {state_path} (the send, PR or correction), or write "
            "`Kept: <id> because <rule file>:<line>` there, citing a line that names the row's kind. "
            "'Expected' is not a reason.")


def check_reply(data, ctx):
    rec = ctx.get("record") or {}
    import session_record as sr
    root = sr.project_root(data.get("cwd") or rec.get("cwd") or os.getcwd())
    if not root:
        return None
    try:
        cfg = json.loads((Path(root) / sr.CONFIG_NAME).read_text())
    except (OSError, ValueError):
        return None
    owned = [c for c in checks(cfg, fleet=session_fleet(rec)) if owns(c, rec)]
    if not owned:
        return None
    turn = read_turn(data.get("transcript_path"))
    if turn is None or not is_round(turn[0], turn[1], owned):
        return None
    state_path = rec.get("stateFile")
    try:
        state_text = Path(state_path).read_text(encoding="utf-8", errors="replace") if state_path else ""
    except OSError:
        state_text = ""
    thrown = discarded(turn[0], owned)
    if thrown:
        return (f"Check {', '.join(sorted(set(thrown)))} ran with its output thrown away (>/dev/null), so it has not "
                "been run: run it again with its output read, and act on or keep each ACTION row it prints.")
    now = time.time()
    with locked(root):
        store = load_store(root)
        for c in owned:  # rows the turn's own runs printed are added; only `alerts.py run` drops rows
            printed = [o for cmd, o in turn[0] if _runs_of(c, cmd)]
            if printed:
                store[key(c)] = merge_rows(store.get(key(c)) or {}, parse(printed[-1]), now, keep=True)
        bad = unacked(store, owned, state_text, root, state_path)
        save_store(root, store)
    return message(bad, state_path or "your state file") if bad else None


def main(argv=None):
    import argparse
    import session_record as sr
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["run", "overdue"])
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--force", action="store_true", help="run every check now, ignoring the cache")
    a = ap.parse_args(argv)
    root = sr.project_root(a.cwd)
    if not root:
        print("No fleet config at or above this folder.")
        return 2
    cfg = json.loads((Path(root) / sr.CONFIG_NAME).read_text())
    if not checks(cfg):
        print("No alertChecks in the config.")
        return 0
    if a.cmd == "overdue":
        rows = overdue(root, cfg)
        for rid, owner, hours, text in rows:
            print(f"OVERDUE {rid} {owner} {hours}h {text}")
        print(f"{len(rows)} overdue alert row(s).")
        return 3 if rows else 0
    store = refresh(root, cfg, force=a.force)
    n = 0
    for c in checks(cfg):
        for rid, row in ((store.get(key(c)) or {}).get("rows") or {}).items():
            n += 1
            print(f"ACTION {rid} {row.get('kind')} {row.get('text')}  [owner {owner_label(c)}"
                  f"{', acked' if row.get('ackedAt') else ''}]")
    print(f"{n} alert row(s)." if n else "No alert rows.")
    return 3 if n else 0


if __name__ == "__main__":
    sys.exit(main())
