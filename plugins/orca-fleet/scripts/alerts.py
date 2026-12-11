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
status round or a loop (`conduct status`, "status round", a /loop or "loop" prompt). The Stop check
never runs a check itself (a check may take minutes): it reads the rows the turn's own runs printed
and the rows stored by the last `alerts.py run` (STORE_DIR, one file per project; `run` reuses a
check's rows for CACHE_SECONDS unless --force).

Overdue: a row not acked within its check's `overdueHours` (default 4) since it first showed is
OVERDUE. `alerts.py overdue` prints `OVERDUE <id> <owner> <hours>h <text>`; the Admiral's roll-up
names each one (rollup_check.py).

Why: a drift check printed the same stage mismatches every round; an orchestrator logged them twice
as "expected, no corrections", and eight items kept a wrong stage until the person noticed one by
hand. A written rule in a skill was not enough, so the rows are now checked at the reply.

A check that exits non-zero with no ACTION line becomes one row itself (`<check>:check:exit<code>`,
kind `read`), so a refusal with its reasons as prose is never taken as "nothing to do". A turn that
runs an owned check with its output thrown away (`>/dev/null`) is held: that check has not been run.

Fails open: an unreadable config, a check that times out or crashes, or an unreadable transcript
lets the reply through (a crashed check is reported on stderr).
"""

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
ROUND_PROMPT = re.compile(r"\bstatus round\b|\bconduct\s+status\b|<command-args>\s*status\b|(?:^|\s)/loop\b|\bloop\b",
                          re.I)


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


def checks(cfg):
    out = []
    for c in (cfg or {}).get("alertChecks") or []:
        if isinstance(c, dict) and c.get("name") and c.get("command"):
            out.append(c)
    return out


def owns(check, record):
    """The session owns the check when `owner` is its role or a word of its name."""
    owner = str(check.get("owner") or "").strip().lower()
    if not owner:
        return False
    import session_record as sr
    name = str((record or {}).get("name") or "")
    role = (record or {}).get("role") or sr.role_of(name)
    return owner == str(role or "").lower() or owner in name.lower()


def store_path(root):
    return STORE_DIR / (hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12] + ".json")


def load_store(root):
    try:
        data = json.loads(store_path(root).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_store(root, store):
    try:
        STORE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = store_path(root).with_suffix(".tmp")
        tmp.write_text(json.dumps(store, indent=1))
        tmp.replace(store_path(root))
    except OSError as e:
        err(f"cannot save {store_path(root)}: {e}")


def merge_rows(entry, rows, now):
    """New rows for one check: keep firstSeen and ackedAt of ids still printed, drop the rest."""
    old = entry.get("rows") or {}
    new = {}
    for r in rows:
        prev = old.get(r["id"]) or {}
        new[r["id"]] = {"kind": r["kind"], "text": r["text"], "firstSeen": prev.get("firstSeen", now),
                        "lastSeen": now, "ackedAt": prev.get("ackedAt")}
    entry["rows"] = new
    entry["ranAt"] = now
    return entry


def run_check(check, root):
    """The check's ACTION rows, or None when it could not run."""
    try:
        res = subprocess.run(check["command"], shell=True, cwd=str(root), capture_output=True, text=True,
                             timeout=float(check.get("timeoutSec") or DEFAULT_TIMEOUT))
    except (OSError, subprocess.SubprocessError) as e:
        err(f"check {check['name']} did not run: {e}")
        return None
    rows = parse(res.stdout)
    if res.returncode != 0 and not rows:
        # A check that refuses must say why as rows; a bare non-zero exit is itself a row to act on.
        tail = " ".join(((res.stderr or "") + " " + (res.stdout or "")).split())[-200:]
        return [{"id": f"{check['name']}:check:exit{res.returncode}", "kind": "read",
                 "text": f"check {check['name']} exited {res.returncode} with no ACTION line: {tail}"}]
    return rows


def refresh(root, cfg, only=None, now=None, force=False, runner=run_check):
    """The store, with every check (or those in `only`) run unless run in the last CACHE_SECONDS."""
    now = now or time.time()
    store = load_store(root)
    names = {c["name"] for c in only} if only is not None else None
    for c in checks(cfg):
        if names is not None and c["name"] not in names:
            continue
        entry = store.get(c["name"]) or {}
        if not force and entry.get("ranAt") and now - float(entry["ranAt"]) < CACHE_SECONDS:
            continue
        rows = runner(c, root)
        if rows is None:
            continue
        store[c["name"]] = merge_rows(entry, rows, now)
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
    for line in (state_text or "").splitlines():
        if row_id in line and not KEPT.match(line):
            return True
    return False


def unacked(store, owned, state_text, root, state_path, now=None):
    """[(check, row id, row, why)] not acked; marks the acked ones in the store."""
    now = now or time.time()
    out = []
    for c in owned:
        for rid, row in ((store.get(c["name"]) or {}).get("rows") or {}).items():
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
    out = []
    for c in checks(cfg):
        limit = float(c.get("overdueHours") or DEFAULT_OVERDUE_HOURS) * 3600
        for rid, row in ((store.get(c["name"]) or {}).get("rows") or {}).items():
            age = now - float(row.get("firstSeen") or now)
            if not row.get("ackedAt") and age >= limit:
                out.append((rid, c.get("owner"), int(age // 3600), row.get("text") or ""))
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
                    prompt = prompt + "\n" + text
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


DISCARD = re.compile(r"(?:&>|[12]?>)\s*/dev/null")


def discarded(cmds, owned):
    """Names of owned checks a turn ran with their output thrown away (`>/dev/null`): not run."""
    return [c["name"] for c in owned for cmd, _ in cmds
            if _runs_of(c, cmd) and DISCARD.search(cmd.split(str(c["command"]).strip(), 1)[1].split("|")[0].split("&&")[0].split(";")[0])]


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
    owned = [c for c in checks(cfg) if owns(c, rec)]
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
    store, now = load_store(root), time.time()
    for c in owned:  # rows the turn's own runs printed are the newest for that check
        printed = [o for cmd, o in turn[0] if _runs_of(c, cmd)]
        if printed:
            store[c["name"]] = merge_rows(store.get(c["name"]) or {}, parse(printed[-1]), now)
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
        for rid, row in ((store.get(c["name"]) or {}).get("rows") or {}).items():
            n += 1
            print(f"ACTION {rid} {row.get('kind')} {row.get('text')}  [owner {c.get('owner')}"
                  f"{', acked' if row.get('ackedAt') else ''}]")
    print(f"{n} alert row(s)." if n else "No alert rows.")
    return 3 if n else 0


if __name__ == "__main__":
    sys.exit(main())
