#!/usr/bin/env python3
"""Ask gate: no session sleeps, hands over, parks or releases while an ask to the person is held
badly.

A row under `## Waiting on their yes` (or `## Waiting on the person...`) in a state file is a
question the person still owes. It is COMPLETE only when it carries all four keys, each a whole
`|` field written `key: value`:
  what:       one plain sentence: what the person is asked
  step:       the next action once they answer
  asked:      where the question is recorded for the person (the project's decision channel: an
              id, a page link or an inbox block), so it survives this session
  last told:  the UTC time the person was last reminded (`2026-12-10T12:45Z`, or `2026-12-10 12:45`)
A complete row is STALE when `last told:` is older than the project's `askGate.maxAgeHours`
(default 24). Rows that are closed (a status word first, see state_answer.is_closed), handed on
(`owner:` another session or fleet) or sent to a session (`to:`) are not the person's to answer
here and are skipped.

Usage:
  ask_gate.py --check [--state-file <path>] [--session <id>]   exit 1 and list each held row
  ask_gate.py --hook                                          PreToolUse hook (Skill and Bash)
  ask_gate.py --rollup [--cwd <dir>] [--hours 24] [--all]     every state file's stale or
                                                              incomplete rows, oldest first, then
                                                              the oldest rows from before the gate
  ask_gate.py --told <state file> <text in the row>           set that row's `last told:` to now

The hook refuses, with the row and what it lacks:
  - the Skill tool for `hand-over` and for `conduct sleep`;
  - a Bash command that parks a lane (`fleets.py park`) or runs a release: a regex in the
    project's `askGate.releaseCommands` (default: `gh workflow run` of a workflow whose name holds
    "release").
The first time the gate runs in a project it takes ONE snapshot of every state file in the state
folder (`~/.config/orca-strator/ask-gate-baseline/<project>.json`): the unkeyed waiting rows already
there (a project's history) are not gated. A row written or edited later is judged, and a state
file created after the snapshot has no exemptions at all. `--rollup` lists the exempted rows that
are still unkeyed, oldest first, ten per round (`--all` for every one), for the Admiral to re-ask. It reads the state file of the session that calls it (from the hook's session id). It fails open:
no record, no state file, a parse error or any exception lets the call through, with a line on
stderr. The role skills (conduct sleep, hand-over) also run `--check` as their first step, so a
command the person types is checked the same way.

Fix a held row: add the missing keys, record the question in the decision channel if it has no
`asked:`, remind the person (in this window, or through your reporter or the Admiral) and set
`last told:` from the clock (`date -u +%FT%TZ`), or move the row to Handed on with `owner:` when
another session now holds it.

Why: an orchestrator deferred an ask "to a later release" with no date and went to sleep holding
it only in its own state file, with no decision page. The release went out without it, nobody
asked the person again, and the delay lasted three days.
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import session_record as sr  # noqa: E402
import state_answer as sa  # noqa: E402

REQUIRED = ("what", "step", "asked", "last told")
FIELD = re.compile(r"^\s*(what|step|asked|last told):\s+(\S.*?)\s*$", re.I)
DEFAULT_HOURS = 24
OLDER_CAP = 10
BASELINE_DIR = Path("~/.config/orca-strator/ask-gate-baseline").expanduser()
DEFAULT_RELEASE = [r"\bgh\s+workflow\s+run\s+(?:\S*/)?\S*release\S*"]
PARK = re.compile(r"\bfleets\.py[\"']?\s+park\b")
TIME_IN = re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d)?Z?")
TIME_FORMATS = ("%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S")


def err(msg):
    print(f"orca-fleet ask gate: {msg}", file=sys.stderr)


def parse_time(text):
    """Epoch seconds of a UTC time, or None. Accepts ISO with Z or +00:00, and `YYYY-MM-DD HH:MM`
    with an optional trailing UTC."""
    s = re.sub(r"\s*(?:UTC|GMT)$", "", (text or "").strip(), flags=re.I)
    s = re.sub(r"\+00:?00$", "Z", s)
    for f in TIME_FORMATS:
        try:
            return datetime.strptime(s, f).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            pass
    return None


def ask_fields(line):
    """{key: value} of the four ask keys found as whole `|` fields of one row."""
    s = line.strip().lstrip("-").strip()
    out = {}
    for f in s.split("|"):
        m = FIELD.match(f)
        if m:
            out[m.group(1).lower()] = m.group(2)
    return out


def _line_key(line):
    import hashlib
    return hashlib.sha1(line.strip().encode()).hexdigest()[:16]


def held_rows(state_text, own_name=None, people=(), now=None, hours=DEFAULT_HOURS, baseline=None):
    """[{row, missing: [...], stale: bool, told: epoch or None}] for every waiting row that is
    incomplete or stale. Rows that are closed, handed on or sent to a session are left out, and so
    are rows whose exact text is in `baseline` (a set of line keys: rows there before the gate)."""
    now = time.time() if now is None else now
    out = []
    for head, line, _table in sa.rows_of(state_text, False):
        if sa.section_kind(head) != "owed":
            continue
        fields, keys = sa.parse_row(line)
        if not fields and not keys:
            continue
        if fields and fields[0].startswith("<") and fields[0].endswith(">"):
            continue  # an unfilled template example
        if sa.is_closed(fields, keys) or "to" in keys:
            continue
        if sa.owner_kind(keys.get("owner"), own_name, set(people)) == "other":
            continue
        if baseline and _line_key(line) in baseline:
            continue
        got = ask_fields(line)
        missing = [k for k in REQUIRED if k not in got]
        told = parse_time(got["last told"]) if "last told" in got else None
        if "last told" in got and told is None:
            missing.append("last told (not a UTC time such as 2026-12-10T12:45Z)")
        stale = told is not None and now - told > hours * 3600
        if missing or stale:
            out.append({"row": line.strip(), "missing": missing, "stale": stale, "told": told})
    return out


def _snapshot_path(root, base_dir=None):
    d = Path(base_dir) if base_dir else BASELINE_DIR
    return d / (re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.realpath(str(root))) + ".json")


def snapshot(cwd, base_dir=None):
    """{"installedAt": epoch, "files": {realpath: [line keys]}} for the project: taken ONCE, the first
    time the gate runs in the project, over every state file in its state folder. Each file's open
    waiting rows that lack a key are recorded. A file created after the snapshot has no entry, so
    every row in it is judged. Like the hand-typed time baseline in state_audit.py, but project-wide,
    so a new session's file can never be first met with its own unkeyed rows exempted."""
    root = sr.project_root(cwd)
    if not root:
        return {"installedAt": None, "files": {}}
    f = _snapshot_path(root, base_dir)
    try:
        got = json.loads(f.read_text())
        if isinstance(got, dict) and isinstance(got.get("files"), dict):
            return got
    except (OSError, ValueError, TypeError):
        pass
    files = {}
    d = sr.state_dir(cwd)
    people = sa.person_names(cwd)
    for p in sorted(d.glob("*.md")) if d and d.is_dir() else []:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"^# State:\s*(.+)$", text, re.M)
        keys = sorted({_line_key(h["row"]) for h in held_rows(text, m.group(1).strip() if m else None, people,
                                                              now=0, hours=float("inf")) if h["missing"]})
        if keys:
            files[os.path.realpath(p)] = keys
    snap = {"installedAt": int(time.time()), "files": files}
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(snap))
    except OSError:
        pass
    return snap


def baseline_for(path, cwd, base_dir=None):
    """The line keys exempted for one state file: its rows in the project's install snapshot, or an
    empty set for a file the snapshot does not hold (created later, or outside the state folder)."""
    return set(snapshot(cwd, base_dir)["files"].get(os.path.realpath(str(path)), []))


def describe(h, now=None, hours=DEFAULT_HOURS):
    now = time.time() if now is None else now
    why = []
    if h["missing"]:
        why.append("missing " + ", ".join(h["missing"]))
    if h["stale"]:
        why.append(f"last told {int((now - h['told']) // 3600)} h ago (over {hours:g} h)")
    label = ask_fields(h["row"]).get("what") or h["row"].lstrip("- ")
    return f"{label[:160]!r}: {'; '.join(why)}"


def config(cwd):
    root = sr.project_root(cwd)
    if not root:
        return {}
    try:
        return json.loads((root / sr.CONFIG_NAME).read_text()).get("askGate") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def hours_of(cfg):
    try:
        return float(cfg.get("maxAgeHours") or DEFAULT_HOURS)
    except (TypeError, ValueError):
        return DEFAULT_HOURS


def gated_action(data, cfg):
    """A short name of the gated action this tool call is, or None."""
    tool = data.get("tool_name")
    ti = data.get("tool_input") or {}
    if tool == "Skill":
        skill = str(ti.get("skill") or "").strip().lstrip("/")
        bare = skill.split(":")[-1]
        args = str(ti.get("args") or "").split()
        if bare == "hand-over":
            return "hand-over"
        if bare == "conduct" and args[:1] == ["sleep"]:
            return "conduct sleep"
        return None
    if tool == "Bash":
        cmd = ti.get("command")
        if not isinstance(cmd, str):
            return None
        if PARK.search(cmd):
            return "parking (fleets.py park)"
        pats = cfg.get("releaseCommands")
        if not isinstance(pats, list):
            pats = DEFAULT_RELEASE
        for p in pats:
            try:
                if isinstance(p, str) and re.search(p, cmd):
                    return "a release"
            except re.error:
                err(f"askGate.releaseCommands has a bad regex: {p!r}")
    return None


def reason(action, path, held, hours):
    rows = "\n".join(f"  - {describe(h, hours=hours)}" for h in held[:5])
    more = f"\n  (and {len(held) - 5} more)" if len(held) > 5 else ""
    return (f"Ask gate: {action} is refused while {path} holds an ask to the person that is "
            f"incomplete or not told in the last {hours:g} h:\n{rows}{more}\n"
            "Each row under Waiting on their yes needs what:, step:, asked: (the decision channel id "
            "or link) and last told: (UTC from the clock, date -u +%FT%TZ). Record the question in "
            "the decision channel, remind the person (here, or through your reporter or the Admiral), "
            "set last told:, or move the row to Handed on with owner: when another session holds it. "
            "Then try again.")


def run_hook(stdin_text):
    try:
        data = json.loads(stdin_text or "{}")
        if not isinstance(data, dict):
            return 0
        cwd = data.get("cwd") or os.getcwd()
        cfg = config(cwd)
        action = gated_action(data, cfg)
        if not action:
            return 0
        sid = data.get("session_id")
        rec = sr.load(sid) if sid else {}
        path = rec.get("stateFile")
        if not path:
            return 0
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 0
        hours = hours_of(cfg)
        people = sa.person_names(cwd)
        base = baseline_for(path, cwd)
        held = held_rows(text, rec.get("name"), people, hours=hours, baseline=base)
        if held:
            print(reason(action, path, held, hours), file=sys.stderr)
            return 2
    except Exception:
        err("failed open: " + traceback.format_exc().replace("\n", " | "))
    return 0


def cmd_check(a):
    try:
        path, name, cwd = sa.own_state(a.cwd or os.getcwd(), a.session)
        path = a.state_file or path
        if not path:
            print("Ask gate: no state file for this session; nothing to check.")
            return 0
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        hours = hours_of(config(cwd))
        people = sa.person_names(cwd)
        held = held_rows(text, name, people, hours=hours, baseline=baseline_for(path, cwd))
    except Exception:
        err("failed open: " + traceback.format_exc().replace("\n", " | "))
        return 0
    if not held:
        print(f"Ask gate: clear ({path}).")
        return 0
    print(reason("this step", path, held, hours))
    return 1


def asked_epoch(row):
    """The row's oldest time: a time inside an `asked <time>` field, else its last told:, else None."""
    times = []
    for f in row.strip().lstrip("-").split("|"):
        if re.match(r"^\s*asked\s", f, re.I) and not FIELD.match(f):
            m = TIME_IN.search(f)
            if m and parse_time(m.group(0)):
                times.append(parse_time(m.group(0)))
    got = ask_fields(row)
    if "last told" in got and parse_time(got["last told"]):
        times.append(parse_time(got["last told"]))
    return min(times) if times else None


def rollup(cwd, hours=None, now=None, base_dir=None):
    """(held, older): held = [(age epoch or None, state file, session name, row dict)] for rows the
    gate judges; older = the same for rows exempted by the install snapshot that still lack a key.
    Both oldest first, rows with no time last, across every state file in the state folder."""
    now = time.time() if now is None else now
    hours = hours_of(config(cwd)) if hours is None else hours
    d = sr.state_dir(cwd)
    out, older = [], []
    if not d or not d.is_dir():
        return out, older
    people = sa.person_names(cwd)
    snap = snapshot(cwd, base_dir)
    for p in sorted(d.glob("*.md")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"^# State:\s*(.+)$", text, re.M)
        name = m.group(1).strip() if m else p.stem
        base = set(snap["files"].get(os.path.realpath(p), []))
        for h in held_rows(text, name, people, now=now, hours=hours):
            row = (asked_epoch(h["row"]), str(p), name, h)
            (older if _line_key(h["row"]) in base else out).append(row)
    key = lambda r: (r[0] is None, r[0] or 0)  # noqa: E731
    return sorted(out, key=key), sorted(older, key=key)


def _line(r, now, hours):
    t, path, name, h = r
    age = f"{int((now - t) // 3600)} h old" if t else "age not recorded"
    what = ask_fields(h["row"]).get("what") or h["row"].lstrip("- ")[:120]
    step = ask_fields(h["row"]).get("step") or "step not recorded"
    return f"- {age} | {name} | {what} | holds: {step} | {describe(h, now, hours)} | {path}"


def cmd_rollup(a):
    cwd = a.cwd or os.getcwd()
    hours = a.hours if a.hours is not None else hours_of(config(cwd))
    now = time.time()
    rows, older = rollup(cwd, hours, now)
    if not rows:
        print(f"Asks held: none incomplete or untold for {hours:g} h.")
    else:
        print(f"Asks held: {len(rows)} incomplete or untold for {hours:g} h, oldest first. Re-ask each, "
              "then key it and run ask_gate.py --told <file> <text> on it:")
    for r in rows:
        print(_line(r, now, hours))
    if older:
        cap = OLDER_CAP if not a.all else len(older)
        print(f"Asks from before the gate, still unkeyed: {len(older)} (not gated). Oldest {min(cap, len(older))} "
              "this round: re-ask each that is still open (or have its session close it with a status word), "
              "then key it; a keyed row leaves this list. --all lists every one.")
        for r in older[:cap]:
            print(_line(r, now, hours))
    return 1 if rows or older else 0


def cmd_told(a):
    return main_told(a.told[0], a.told[1])


def main_told(path, needle):
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    hits = [i for i, l in enumerate(lines) if needle in l and l.lstrip().startswith("- ")]
    if len(hits) != 1:
        print(f"Ask gate: {len(hits)} rows match {needle!r}; give text that matches exactly one.")
        return 2
    i = hits[0]
    body = lines[i].rstrip("\n")
    parts = body.split("|")
    for n, f in enumerate(parts):
        m = FIELD.match(f)
        if m and m.group(1).lower() == "last told":
            parts[n] = f" last told: {stamp} "
            new = "|".join(parts).rstrip()
            break
    else:
        new = body.rstrip() + f" | last told: {stamp}"
    lines[i] = new + "\n"
    p.write_text("".join(lines), encoding="utf-8")
    print(f"Set last told: {stamp} on {new.strip()[:160]!r}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--hook", action="store_true")
    g.add_argument("--rollup", action="store_true")
    g.add_argument("--told", nargs=2, metavar=("STATE_FILE", "TEXT"))
    ap.add_argument("--state-file")
    ap.add_argument("--session")
    ap.add_argument("--cwd")
    ap.add_argument("--hours", type=float)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    if a.hook:
        return run_hook(sys.stdin.read())
    if a.rollup:
        return cmd_rollup(a)
    if a.told:
        return cmd_told(a)
    return cmd_check(a)


if __name__ == "__main__":
    sys.exit(main())
