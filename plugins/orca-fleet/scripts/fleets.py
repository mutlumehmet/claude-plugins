#!/usr/bin/env python3
"""Several fleets in one project: who runs each one, a shared merge lock, numbered claims, closing a session.

One project (one repo folder) can run several fleets at once, each with its own orchestrator, lanes
and orders file, and one Admiral above them. This script keeps what they share, per project, under
`~/.config/orca-strator/fleets/<project key>/` (never inside the repo):

  directory.json   each fleet's current orchestrator (name, address, session), the Admiral, and
                   the parked lanes (name, fleet, handoff note, wake trigger, since)
  merge.lock       who is merging into the shared default branch right now
  claims.json      numbered things that must not collide: migration numbers, ports, lane numbers

Usage:
  fleets.py register orchestrator --fleet <id> [--label "<what it works on>"] [--takeover]
  fleets.py register admiral [--takeover]
  fleets.py retire --fleet <id>                      mark a fleet closed (its orchestrator stopped)
  fleets.py sleep --fleet <id>                       mark a fleet asleep: its orchestrator is idle with no crons
  fleets.py wake --fleet <id>                        clear the asleep mark
  fleets.py list [--json]                            fleets, then each fleet's parked lanes
  fleets.py park --lane "<name>" [--fleet <id>] --note <handoff note path> --wake "<what brings it back>"
  fleets.py unpark --lane "<name>" [--fleet <id>]    the lane was restarted from its note (a no-op if not parked)
  fleets.py unpark --lane "<name>" [--fleet <id>] --retire "<item>=<where it went>" [--retire ...] [--note <path>]
                                                     any other session dropping a parked lane: one --retire for
                                                     every item under the note's "Where the work is" headings
                                                     (--no-work-items when the note lists none)
  fleets.py parked [--fleet <id>] [--json]           only the parked lanes
  fleets.py lock take --by "<name>" [--fleet <id>] [--pr <N>] [--ttl <minutes, default 45>] [--repo <o/r>]
  fleets.py lock take --job <name> --by "<name>" [--ttl <minutes>]   a lock owned by a job (no session)
  fleets.py lock release --by "<name>" [--job <name>]
  fleets.py lock show                                line 1 as always; line 2: "Job: x. Repo: o/r." when set
  fleets.py lock break --by "<name>"                 the Admiral only: drop someone else's lock (never a live job lock)
  fleets.py lock pass --pr <N> --words "<the person's exact words>" --by "<name>" [--repo <o/r>]
                                                     one merge of one PR through a held lock, logged in passes.log
  fleets.py lock passes                              open, used and expired passes
  fleets.py claim <resource> <value> --by "<name>" [--fleet <id>]
  fleets.py next <resource> --floor <n> --by "<name>" [--fleet <id>] [--width 4]
  fleets.py claims [<resource>] [--json] [--all]       open claims (--all: released ones too)
  fleets.py unclaim <resource> <value> --by "<name>"  close a claim: on merge, or when the lane drops the item
  fleets.py close "<session title, id or pid>" --by "<name>" [--fleet <id>]

`register` reads this session's own name, address and id (from reporting.py), so nobody types an
address; it refuses to replace a holder that is still running unless `--takeover` (a successor at a
handover). `--project <folder>` on any command picks the project; the default is the main checkout
of the repo the current folder is in (every worktree shares it) when it holds
`.claude/orca-strator.json`, else the folder this session was started in when that one does (a lane
in a worktree of another repo still uses its project's lock), else the current folder's checkout.

Never pipe `lock take` before `&&` (`lock take ... | tail -1 && merge`): the pipe hides the exit
code and the merge runs without the lock. Run it on its own and check its exit code.

The merge_hold.py hook (PreToolUse on Bash) makes the lock binding: it refuses `gh pr merge`, a PUT
to `.../pulls/<N>/merge` and a GraphQL merge while any unexpired lock for that repo (or for no repo,
or for a repo the command does not name) is held by another session or by a job. A job lock (taken
with `--job`) is held by no session, so it lets nobody through; it lifts by its job or its expiry, and
`lock break` refuses it. One PR may pass a held lock once with `lock pass` and the person's own words.

`unclaim` keeps the row and records `releasedAt`, so the history stays. `claims` leaves released
claims out (`--all` shows them); `next` still counts them, so a merged number is never handed out
again, and only an explicit `claim` retakes a released one. Only the claimant session (by name when
the claim recorded no session), the current orchestrator of the claim's fleet, or the Admiral may
unclaim.

`close` checks the caller: in a project with several fleets only the Admiral, or a registered
orchestrator closing a session of its own fleet, may close; never this session, the Admiral, a
registered orchestrator (except by the Admiral), a session of another project, or one that reports
to a parent or works independently.

Exit codes: 0 done, 1 refused (lock held, value taken, not allowed), 2 bad input.
"""

import argparse
import contextlib
import fcntl
import glob
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves it out
import merge_hold  # noqa: E402
import names  # noqa: E402
import reporting  # noqa: E402

ROOT = Path(os.environ.get("ORCA_FLEETS_DIR") or "~/.config/orca-strator/fleets").expanduser()
FLEET_ID = re.compile(r"^[a-z][a-z0-9-]{0,23}$")


# ---------- where things live ----------

def project_root(given=None):
    """The main checkout of the repo the folder is in, so every worktree of one repo shares one
    directory (lanes work in worktrees). Outside git, the folder itself."""
    folder = os.path.abspath(os.path.expanduser(given or os.getcwd()))
    try:
        common = subprocess.run(["git", "-C", folder, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
        if common:
            folder = os.path.dirname(common.rstrip("/")) if os.path.basename(common.rstrip("/")) == ".git" else common
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.realpath(folder)


def has_config(root):
    return (Path(root) / ".claude" / "orca-strator.json").is_file()


def command_project(given=None):
    """The project this command acts on. `--project` wins. Otherwise the current folder's main
    checkout when it holds the fleet config; else the folder this session was started in (a lane
    started in the project often runs commands from a worktree of another repo, and the merge lock
    must not follow it there); else the current folder's main checkout, as before."""
    if given:
        return project_root(given)
    here = project_root()
    if has_config(here):
        return here
    launch = (me() or {}).get("cwd")
    if launch and has_config(project_root(launch)):
        return project_root(launch)
    return here


def project_dir(root):
    """`<basename>-<8 hex>`: readable, and two folders with the same name never share a directory."""
    key = re.sub(r"[^a-z0-9]+", "-", os.path.basename(root).lower()).strip("-") or "project"
    d = ROOT / f"{key}-{hashlib.sha1(root.encode()).hexdigest()[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    return d


@contextlib.contextmanager
def locked(d):
    """One writer at a time for every file in the project's directory."""
    with open(d / ".write.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def read(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write(path, data):
    fd, tmp = tempfile.mkstemp(dir=Path(path).parent)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def now():
    return int(time.time())


def me():
    fake = os.environ.get("ORCA_FLEETS_TEST_SESSION")  # tests only: act as this session id
    if fake:
        return {"name": os.environ.get("ORCA_FLEETS_TEST_NAME") or f"test {fake}", "address": None, "sessionId": fake,
                "cwd": os.environ.get("ORCA_FLEETS_TEST_CWD")}
    rec = reporting.this_session()
    return dict(reporting.identity(rec), cwd=rec.get("cwd")) if rec else None


def live_ids():
    return {r["sessionId"] for r in live_sessions()}


def role_of(directory, sid):
    """("admiral", None), ("orchestrator", <fleet id>) or (None, None) for a session id."""
    if not sid:
        return None, None
    if (directory.get("admiral") or {}).get("sessionId") == sid:
        return "admiral", None
    for fid, f in directory.get("fleets", {}).items():
        if (f.get("orchestrator") or {}).get("sessionId") == sid and f.get("status") != "closed":
            return "orchestrator", fid
    return None, None


def project_config(root):
    return read(Path(root) / ".claude" / "orca-strator.json", {}) or {}


# ---------- directory ----------

def copied_from(sid):
    try:
        base = Path(os.environ.get("ORCA_RECORDS_DIR") or "~/.config/orca-strator/records").expanduser()
        return json.loads((base / f"{os.path.basename(sid)}.json").read_text()).get("copiedFrom")
    except (OSError, ValueError, AttributeError):
        return None


def cmd_register(d, a):
    ident = me()
    if not ident:
        print("Could not find this session (run it from inside a Claude Code session).", file=sys.stderr)
        return 2
    entry = dict(ident, name=names.awake(ident.get("name")), updatedAt=now())  # never register the sleep mark
    with locked(d):
        data = read(d / "directory.json", {"fleets": {}, "admiral": None})
        current = data.get("admiral") if a.role == "admiral" else \
            (data["fleets"].get(a.fleet or "", {}) or {}).get("orchestrator")
        if current and current.get("sessionId") != ident["sessionId"] and not a.takeover \
                and current.get("sessionId") in live_ids():
            what = "the Admiral" if a.role == "admiral" else f"fleet {a.fleet}'s orchestrator"
            print(f"{current['name']} is {what} and still running. Pass --takeover only when you are its "
                  f"successor (a handover) or the person said so.", file=sys.stderr)
            return 1
        if a.role == "admiral":
            data["admiral"] = entry
            print(f"Registered {ident['name']} as the Admiral.")
        else:
            if not a.fleet or not FLEET_ID.match(a.fleet):
                print("--fleet needs an id: lowercase letters, digits and dashes, starting with a letter "
                      "(e.g. v1, agentic, lettings-ai).", file=sys.stderr)
                return 2
            fleet = data["fleets"].setdefault(a.fleet, {})
            old = fleet.get("orchestrator")
            fleet["orchestrator"] = entry
            fleet["status"] = "running"
            # A successor runs the fleet awake; the same session re-registering after a seat move stays as it was
            # A seat-move copy (a new id recorded as copiedFrom the registered one) is the same session too
            same = (old or {}).get("sessionId") in (ident["sessionId"], copied_from(ident["sessionId"]))
            woke = fleet.pop("asleep", None) if not same else None
            if a.label:
                fleet["label"] = a.label
            fleet.setdefault("startedAt", now())
            was = f" (was {old['name']})" if old and old.get("session") != ident["sessionId"] else ""
            print(f"Registered {ident['name']} as the orchestrator of fleet {a.fleet}{was}."
                  + (" It was marked asleep; it is awake now." if woke else ""))
        write(d / "directory.json", data)
    return 0


def cmd_retire(d, a):
    with locked(d):
        data = read(d / "directory.json", {"fleets": {}, "admiral": None})
        role, fleet = role_of(data, (me() or {}).get("sessionId"))
        if not (role == "admiral" or (role == "orchestrator" and fleet == a.fleet)):
            print("Only the Admiral or the fleet's own orchestrator retires a fleet.", file=sys.stderr)
            return 1
        if a.fleet not in data["fleets"]:
            print(f"No fleet {a.fleet}.", file=sys.stderr)
            return 1
        data["fleets"][a.fleet]["status"] = "closed"
        data["fleets"][a.fleet]["closedAt"] = now()
        write(d / "directory.json", data)
    print(f"Fleet {a.fleet} marked closed.")
    return 0


def cmd_sleep(d, a, waking=False):
    """Mark a fleet asleep, or awake again. Only the Admiral or the fleet's own orchestrator."""
    with locked(d):
        data = read(d / "directory.json", {"fleets": {}, "admiral": None})
        role, fleet = role_of(data, (me() or {}).get("sessionId"))
        if not (role == "admiral" or (role == "orchestrator" and fleet == a.fleet)):
            print("Only the Admiral or the fleet's own orchestrator puts a fleet to sleep or wakes it.", file=sys.stderr)
            return 1
        f = data["fleets"].get(a.fleet)
        if f is None:
            print(f"No fleet {a.fleet}.", file=sys.stderr)
            return 1
        if waking:
            was = f.pop("asleep", None)
            write(d / "directory.json", data)
            print(f"Fleet {a.fleet} is awake." + ("" if was else " (It was not marked asleep.)"))
            return 0
        if f.get("status") == "closed":
            print(f"Fleet {a.fleet} is closed; there is nothing to put to sleep.", file=sys.stderr)
            return 1
        if f.get("asleep"):
            print(f"Fleet {a.fleet} is already asleep.")
            return 0
        f["asleep"] = {"since": now(), "by": names.awake((me() or {}).get("name") or "")}
        write(d / "directory.json", data)
    print(f"Fleet {a.fleet} marked asleep.")
    return 0


def status_of(f):
    """What `list` shows for a fleet: asleep wins over running."""
    return "asleep" if f.get("asleep") and f.get("status", "running") == "running" else f.get("status", "?")


def cmd_list(d, a):
    data = read(d / "directory.json", {"fleets": {}, "admiral": None})
    if a.json:
        print(json.dumps(data, indent=2))
        return 0
    parked = parked_by_fleet(data)
    adm = data.get("admiral")
    print(f"Admiral: {adm['name']}  {adm.get('address') or ''}" if adm else "Admiral: none")
    if not data["fleets"]:
        print("No fleets registered.")
    for fid, f in sorted(data["fleets"].items()):
        o = f.get("orchestrator") or {}
        since = ""
        if status_of(f) == "asleep" and isinstance((f.get("asleep") or {}).get("since"), (int, float)):
            since = time.strftime("  since %d %b %H:%M UTC", time.gmtime(f["asleep"]["since"]))
        print(f"  {fid:<14} {status_of(f):<8} {o.get('name', '-'):<28} {o.get('address') or ''}{since}"
              f"{'  · ' + f['label'] if f.get('label') else ''}")
        print_parked(parked.pop(fid, []), "      ")
    # Parked lanes of a fleet that was never registered here, or of no fleet (a lane under the Admiral)
    for fid in sorted(parked, key=lambda f: (f is None, f or "")):
        print(f"  {fid or 'no fleet':<14} {'(not registered)' if fid else '(Admiral or independent)'}")
        print_parked(parked[fid], "      ")
    return 0


# ---------- parked lanes ----------

# Names whose middle word is a reporting line, not a fleet: `Lane admiral 7` reports to the Admiral
NOT_FLEETS = {"admiral"}


def lane_base(name):
    """A lane is the same lane across handovers and label changes: `Lane v1 38 #4 · x` and
    `Lane v1 38 #5 · y` share the base `Lane v1 38`."""
    return names.parse(name)[0]


def lane_key(fleet, name):
    """Fleet and base together, so lanes of the same name in two fleets never share a row."""
    return f"{fleet or '-'}|{lane_base(name)}"


def one_line(text):
    """Stored and printed on one line: a newline in a wake trigger must never start a line that a
    caller reading `fleets.py list` takes for a fleet."""
    return " ".join((text or "").split())


def parked_rows(data):
    """The parked rows, keyed by fleet and lane. Rows written by 0.5.33 (keyed by lane only) are
    re-keyed on the way in."""
    rows = data.setdefault("parked", {})
    for k in [k for k in rows if "|" not in k]:
        row = rows.pop(k)
        rows.setdefault(lane_key(row.get("fleet"), row.get("name") or k), row)
    return rows


def lane_fleet(lane, given):
    """(fleet or None, error or None). The fleet a lane's name carries wins only when --fleet is
    left out; a --fleet that names a different fleet is refused, never silently used."""
    named = names.fleet_of(lane)
    named = None if named in NOT_FLEETS else named
    given = None if given in NOT_FLEETS else given
    if given and not FLEET_ID.match(given):
        return None, "--fleet needs an id: lowercase letters, digits and dashes, starting with a letter."
    if given and named and given != named:
        return None, f"{lane} carries fleet {named} in its name, but --fleet says {given}. Fix one of them."
    return given or named, None


def cmd_park(d, a):
    """Record a parked lane where every orchestrator and the Admiral can see it. Anyone may park:
    a lane parks itself, an orchestrator parks a lane it closed. Closing or retiring a fleet keeps
    these rows; only `unpark` removes one."""
    lane = one_line(a.lane)
    if not lane:
        print("--lane needs the lane's name.", file=sys.stderr)
        return 2
    fleet, err = lane_fleet(lane, a.fleet)
    if err:
        print(err, file=sys.stderr)
        return 2
    note, wake = one_line(a.note), one_line(a.wake)
    if not note or not wake:
        print("--note (the handoff note path) and --wake (what brings it back) are both required.", file=sys.stderr)
        return 2
    with locked(d):
        data = read(d / "directory.json", {"fleets": {}, "admiral": None})
        rows = parked_rows(data)
        key = lane_key(fleet, lane)
        old = rows.get(key)
        rows[key] = {"name": names.awake(lane), "fleet": fleet, "note": note, "wake": wake,
                     "since": now(), "by": names.awake((me() or {}).get("name") or "")}
        write(d / "directory.json", data)
    print(f"Parked {lane}{' (fleet ' + fleet + ')' if fleet else ''}: note {note}, wakes on: \"{wake}\"."
          + (f" (Replaced the earlier row for {old['name']}.)" if old else ""))
    return 0


WORK_HEADING = re.compile(r"^(?:#+\s*|\*\*\s*)(?:\d+[.)]\s*)?where the work is\b", re.I)
LIST_MARK = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
TABLE_RULE = re.compile(r"^\|?[\s:|-]+\|?$")


def note_work_items(text):
    """Every line under a "Where the work is" heading (`#` of any level, numbered or bold, any
    number of them), up to the next heading outside a code fence: list items, table rows and prose
    alike, so a note written in another shape is never read as empty. These are what a lane leaves
    behind: a worktree, an open PR, a branch."""
    items, inside, fenced = [], False, False
    for line in text.splitlines():
        bare = line.strip()
        if bare.startswith("```") or bare.startswith("~~~"):
            fenced = not fenced
            continue
        if not fenced and (bare.startswith("#") or WORK_HEADING.match(bare)):
            inside = bool(WORK_HEADING.match(bare))
            continue
        if not inside or not bare or TABLE_RULE.match(bare):
            continue
        item = " ".join(LIST_MARK.sub("", bare).split())
        if item.lower() not in (i.lower() for i in items):  # the same line twice is one item
            items.append(item)
    return items


def retire_hits(key, items):
    """The items a --retire key names: an item whose whole text is the key (case ignored) is
    named alone, so `PR #4` can be retired next to `PR #41`; else every item containing it."""
    k = key.lower()
    exact = [t for t in items if t.lower() == k]
    return exact or [t for t in items if k in t.lower()]


NOT_YOURS = ("{name} is not your lane (if it is, your session title is not your lane name: ask the person "
             "to type `/rename <lane name>` in your window, carry on meanwhile, and run unpark again "
             "after; never --retire your own work).")


def retire_check(row, a):
    """None when another session may drop this lane, else (exit code, refusal). Each --retire is
    `<item>=<where it went>`: the item is any part of exactly one work item's text (case ignored),
    and where it went is a merged PR, the lane now holding it, or the person dropping it. Every
    item needs one, every --retire must name exactly one item, and a note with no items needs
    --no-work-items said out loud, so neither a typo nor a short key nor an odd note passes as an
    account."""
    path = Path(os.path.expanduser(row.get("note") or ""))
    if not path.is_absolute():
        path = Path(a.root) / path
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        alt = Path(os.path.expanduser(one_line(a.note))) if a.note else None
        if alt and not alt.is_absolute():
            alt = Path(a.root) / alt
        try:
            text = alt.read_text(encoding="utf-8") if alt else None
        except (OSError, UnicodeDecodeError):
            text = None
        if text is None:
            return 1, (f"Cannot read the handoff note {path}. Only the lane itself unparks without it; "
                       "pass --note <path> to where the note is now.")
    pairs, bad = [], []
    for r in a.retire or []:
        item, sep, where = r.partition("=")
        item, where = one_line(item), one_line(where)
        (pairs.append((item, where)) if sep and item and where else bad.append(r))
    if bad:
        return 2, "Each --retire is \"<item>=<merged PR#, lane now holding it, or dropped by the person>\"; not: " + "; ".join(bad)
    items = note_work_items(text)
    if not items:
        if a.no_work_items and not pairs:
            return None
        return 1, (NOT_YOURS.format(name=row["name"]) + " Its note has nothing under a \"Where the work is\" "
                   "heading. Open the note; if it truly leaves no work, run unpark again with --no-work-items.")
    if a.no_work_items:
        return 2, "--no-work-items, but the note lists work under \"Where the work is\"; use --retire for each item."
    for i, _ in pairs:
        hits = retire_hits(i, items)
        if not hits:
            return 1, "No item under \"Where the work is\" in the note matches: " + i
        if len(hits) > 1:
            return 1, (f"--retire \"{i}\" matches {len(hits)} items; give a longer part of one of them:\n"
                       + "\n".join("  - " + t for t in hits))
    named = {t for i, _ in pairs for t in retire_hits(i, items)}
    left = [t for t in items if t not in named]
    if left:
        return 1, (NOT_YOURS.format(name=row["name"]) + " Its note still lists work nobody has accounted for. "
                   "Pass one --retire \"<item>=<merged PR#|lane now holding it|dropped by the person>\" for each:\n"
                   + "\n".join("  - " + t for t in left))
    return None


def cmd_unpark(d, a):
    """Safe to run on every start from a handoff note: a lane that was not parked is a no-op. Only
    the lane itself (the same lane under any `#<n>` or label) unparks with no more said. Any other
    session dropping a parked lane must account, with --retire, for every item its note lists under
    "Where the work is", because a dropped row is how half-finished work goes missing."""
    lane = one_line(a.lane)
    fleet, err = lane_fleet(lane, a.fleet)
    if err:
        print(err, file=sys.stderr)
        return 2
    with locked(d):
        data = read(d / "directory.json", {"fleets": {}, "admiral": None})
        rows = parked_rows(data)
        if fleet:
            keys = [lane_key(fleet, lane)] if lane_key(fleet, lane) in rows else []
        else:  # no fleet in the name or the flag: the base alone, if it names one row
            keys = [k for k, r in rows.items() if lane_base(r.get("name") or "") == lane_base(lane)]
        if len(keys) > 1:
            print(f"{lane} is parked in several fleets ("
                  + ", ".join(rows[k].get("fleet") or "no fleet" for k in keys) + "); pass --fleet.", file=sys.stderr)
            return 1
        if not keys:
            print(f"{lane} is not on the parked list (nothing to do).")
            return 0
        row = rows[keys[0]]
        caller = (me() or {}).get("name") or ""
        itself = bool(caller) and lane_base(caller) == lane_base(row.get("name") or "")
        if not itself:
            refusal = retire_check(row, a)
            if refusal:
                print(refusal[1], file=sys.stderr)
                return refusal[0]
        rows.pop(keys[0])
        write(d / "directory.json", data)
    tail = ""
    if not itself:
        tail = (" Retired: " + "; ".join(one_line(r) for r in a.retire)) if a.retire else " Its note lists no work items (--no-work-items)."
    print(f"Unparked {row['name']} (was parked since {when(row.get('since'))}).{tail}")
    return 0


def when(ts):
    return time.strftime("%d %b %H:%M UTC", time.gmtime(ts)) if isinstance(ts, (int, float)) else "?"


def parked_by_fleet(data, only=None):
    """{fleet id or None: [rows, oldest first]}, every fleet included whatever its status."""
    out = {}
    for row in parked_rows(data).values():
        if only and row.get("fleet") != only:
            continue
        out.setdefault(row.get("fleet"), []).append(row)
    for rows in out.values():
        rows.sort(key=lambda r: r.get("since") or 0)
    return out


def print_parked(rows, indent):
    for r in rows:
        print(f"{indent}parked: {r['name']}  since {when(r.get('since'))}  note {one_line(r.get('note'))}"
              f"  wakes on: \"{one_line(r.get('wake'))}\"")


def cmd_parked(d, a):
    data = read(d / "directory.json", {"fleets": {}, "admiral": None})
    groups = parked_by_fleet(data, a.fleet)
    if a.json:
        print(json.dumps({fid or "": rows for fid, rows in groups.items()}, indent=2))
        return 0
    if not groups:
        print("No parked lanes." if not a.fleet else f"No parked lanes in fleet {a.fleet}.")
        return 0
    for fid in sorted(groups, key=lambda f: (f is None, f or "")):
        print(f"{fid or 'no fleet'}:")
        print_parked(groups[fid], "  ")
    return 0


# ---------- merge lock ----------

def same_session(held_sid, sid):
    """The lock's session is this one, or the one this session was copied from by a seat move."""
    return bool(held_sid) and bool(sid) and (held_sid == sid or held_sid == copied_from(sid))


def lock_repo(a):
    """The GitHub repo a lock or pass is for: --repo, else the project config's `repo`, else None."""
    r = getattr(a, "repo", None) or project_config(a.root).get("repo")
    return merge_hold.norm_repo(r) if r else None


def lock_lines(held, expired):
    """`lock show`: the first line keeps its old format (readers parse it); facts added later go on line 2."""
    left = held["expiresAt"] - now()
    first = (f"Held by {held['by']}{' (fleet ' + held['fleet'] + ')' if held.get('fleet') else ''}"
             f"{' for #' + str(held['pr']) if held.get('pr') else ''}, "
             f"{'EXPIRED ' + str(-left // 60) + ' min ago' if expired else str(left // 60) + ' min left'}.")
    extra = " ".join(x for x in (f"Job: {held['job']}." if held.get("job") else "",
                                 f"Repo: {held['repo']}." if held.get("repo") else "") if x)
    return first + ("\n" + extra if extra else "")


def may_take(held, sid, a):
    """Taking over a live lock: a job lock only by the same job; a session lock only by its session (or
    its seat-moved copy); an old lock with neither only by the same name. A job never takes another's lock."""
    if held.get("job"):
        return a.job == held["job"]
    if a.job:
        return False
    if held.get("session"):
        return same_session(held["session"], sid)
    return held.get("by") == a.by


def cmd_lock(d, a):
    path = d / "merge.lock"
    if a.action == "passes":
        return cmd_passes(d, a)
    if a.action == "pass":
        return cmd_pass(d, a)
    with locked(d):
        held = read(path, None)
        expired = bool(held) and held.get("expiresAt", 0) <= now()
        if a.action == "show":
            print(lock_lines(held, expired) if held else "Free.")
            return 0
        if not a.by:
            print("--by is required.", file=sys.stderr)
            return 2
        sid = None if a.job else (me() or {}).get("sessionId")
        if a.action == "take":
            if held and not expired and not may_take(held, sid, a):
                print(f"Held by {held['by']}{' (job ' + held['job'] + ')' if held.get('job') else ''}"
                      f"{' for #' + str(held['pr']) if held.get('pr') else ''}; wait and try again, or ask them.",
                      file=sys.stderr)
                # Last line on stdout too, so a reader of `| tail -1` sees it. Never pipe `lock take`
                # before `&&`: the pipe hides this exit code and the merge runs without the lock.
                print(f"REFUSED: lock NOT taken (held by {held['by']}). Do not merge.")
                return 1
            write(path, {"by": a.by, "session": sid, "job": a.job, "fleet": a.fleet, "pr": a.pr,
                         "repo": lock_repo(a), "root": a.root, "takenAt": now(), "expiresAt": now() + 60 * a.ttl})
            note = f" (took over an expired lock from {held['by']})" if held and expired and held["by"] != a.by else ""
            print(f"Lock taken by {a.by}{' as job ' + a.job if a.job else ''} for {a.ttl} min{note}.")
            if not has_config(a.root):
                print(f"Note: {a.root} has no .claude/orca-strator.json, so this lock is only seen by commands run "
                      f"for this folder. Pass --project <the fleet's project> if the fleets share another one.",
                      file=sys.stderr)
            return 0
        if a.action == "release":
            if not held:
                elsewhere = other_locks(d, sid, a.by)
                if elsewhere:
                    for o, h in elsewhere:
                        print(f"No lock in this project ({d.name}), but {o.name} holds one by {h['by']}"
                              f"{' for #' + str(h['pr']) if h.get('pr') else ''}. Run the release from "
                              f"that project's folder, or pass --project.", file=sys.stderr)
                    return 1
                if not me():
                    print("Already free here. (This session's record was not found, so locks elsewhere were "
                          "matched by --by only.)")
                    return 0
                print("Already free.")
                return 0
            if held.get("job"):
                if a.job != held["job"]:
                    print(f"Held by {held['by']} as job {held['job']}; only that job frees it (or its expiry). "
                          f"For one urgent PR the person's own words open a pass: lock pass --pr <N> --words "
                          f"\"<their words>\".", file=sys.stderr)
                    return 1
                path.unlink()
                print("Lock released.")
                return 0
            role, fleet = role_of(read(d / "directory.json", {}), sid)
            mine_lock = same_session(held.get("session"), sid) if held.get("session") else held["by"] == a.by
            successor = role == "orchestrator" and held.get("fleet") and fleet == held["fleet"]
            if not (mine_lock or successor):
                print(f"Held by {held['by']}; only the holder, its fleet's current orchestrator "
                      f"(after a handover) or the Admiral (`lock break`) frees it.", file=sys.stderr)
                return 1
            path.unlink()
            print("Lock released.")
            return 0
        if a.action == "break":
            adm = read(d / "directory.json", {}).get("admiral") or {}
            mine = me() or {}
            if not adm or adm.get("sessionId") != mine.get("sessionId"):
                print("Only the registered Admiral may break a lock.", file=sys.stderr)
                return 1
            if held and held.get("job") and not expired:
                print(f"A job lock ({held['job']}) is never broken: it lifts by its job or its expiry. For one "
                      f"urgent PR, the person's own words open a pass: lock pass --pr <N> --words \"<their words>\".",
                      file=sys.stderr)
                return 1
            if held:
                path.unlink()
                print(f"Broke the lock held by {held['by']}.")
            else:
                print("Already free.")
            return 0
    return 2


def cmd_pass(d, a):
    """One merge of one PR through a held lock, on the person's own words. Logged in passes.log."""
    words = (a.words or "").strip()
    if not a.pr or not words or not a.by:
        print("lock pass needs --pr <N>, --words \"<the person's exact words>\" and --by \"<your name>\".",
              file=sys.stderr)
        return 2
    repo = lock_repo(a)
    with locked(d):
        rec = {"pr": a.pr, "repo": repo, "words": words, "by": a.by, "session": (me() or {}).get("sessionId"),
               "root": a.root, "createdAt": now(), "expiresAt": now() + 60 * merge_hold.PASS_TTL_MIN, "usedAt": None}
        passes = read(d / "passes.json", [])
        passes = passes if isinstance(passes, list) else []
        passes.append(rec)
        write(d / "passes.json", passes)
        merge_hold.log_pass(d, "created", rec)
    print(f"Pass written: {repo or 'any repo'} #{a.pr}, one merge, for {merge_hold.PASS_TTL_MIN} min. "
          f"Words: \"{words}\". Logged in {d / 'passes.log'}.")
    if not repo:
        print("Note: no repo known for this project (no --repo, no `repo` in its config): the pass matches the PR "
              "number in a merge whose repo is written in the command, or none.", file=sys.stderr)
    return 0


def cmd_passes(d, a):
    passes = read(d / "passes.json", [])
    if not isinstance(passes, list) or not passes:
        print("No passes.")
        return 0
    for p in passes:
        state = f"used {when(p['usedAt'])}" if p.get("usedAt") else (
            "expired" if p.get("expiresAt", 0) <= now() else "open")
        print(f"{p.get('repo') or 'any repo'} #{p.get('pr')}: {state}; by {p.get('by')} at {when(p.get('createdAt'))}; "
              f"words \"{p.get('words')}\"")
    return 0


def other_locks(d, sid, by):
    """Locks held in other project dirs by this session or this name: a release run from the wrong
    folder must say so, not print "Already free" while the real lock stays."""
    out = []
    for o in sorted(ROOT.glob("*/merge.lock")):
        if o.parent == d:
            continue
        h = read(o, None)
        if not isinstance(h, dict):
            continue
        # By session when the lock records one: the same name can be used in an unrelated project
        # without this session's record (sid None) a session-keyed lock is matched by name, so the
        # release still points at it instead of saying "Already free"
        mine = (h.get("session") == sid) if h.get("session") and sid else h.get("by") == by
        if h.get("expiresAt", 0) > now() and mine:
            out.append((o.parent, h))
    return out


# ---------- numbered claims ----------

def is_open(c):
    return isinstance(c, dict) and not c.get("releasedAt")


def same_values(bucket, value):
    return [v for v in bucket if v == value or (v.isdigit() and value.isdigit() and int(v) == int(value))]


def cmd_claim(d, a):
    with locked(d):
        data = read(d / "claims.json", {})
        bucket = data.setdefault(a.resource, {})
        value = str(a.value)
        same = same_values(bucket, value)
        taken = [v for v in same if is_open(bucket[v]) and bucket[v]["by"] != a.by]
        if taken:
            print(f"{a.resource} {taken[0]} is taken by {bucket[taken[0]]['by']}.", file=sys.stderr)
            return 1
        retaken = [v for v in same if not is_open(bucket[v])]
        if retaken:
            # Kept visible: `claims --all` would otherwise lose that this number was released before
            print(f"note: {a.resource} {value} was released by {bucket[retaken[0]].get('by')}; retaking it. If that "
                  "number already merged, use `next` instead.", file=sys.stderr)
        history = [dict(bucket[v], value=v) for v in retaken]
        for v in same:
            del bucket[v]
        bucket[value] = {"by": a.by, "fleet": a.fleet, "at": now(), "session": (me() or {}).get("sessionId")}
        if history:
            bucket[value]["previous"] = history
        write(d / "claims.json", data)
    print(f"{a.resource} {value} is yours, {a.by}.")
    return 0


def cmd_next(d, a):
    with locked(d):
        data = read(d / "claims.json", {})
        bucket = data.setdefault(a.resource, {})
        # Released claims count too: a merged migration's number must never be handed out again.
        # Only an explicit `claim` may retake a released number.
        used = [int(v) for v in bucket if v.isdigit()]
        n = max([a.floor] + used) + 1
        value = str(n).zfill(a.width) if a.width else str(n)
        bucket[value] = {"by": a.by, "fleet": a.fleet, "at": now(), "session": (me() or {}).get("sessionId")}
        write(d / "claims.json", data)
    print(value)
    return 0


def cmd_claims(d, a):
    data = read(d / "claims.json", {})
    if a.resource:
        data = {a.resource: data.get(a.resource, {})}
    if not a.all:
        data = {res: {v: c for v, c in bucket.items() if is_open(c)} for res, bucket in data.items()}
    if a.json:
        print(json.dumps(data, indent=2))
        return 0
    if not any(data.values()):
        print("No claims.")
    for res, bucket in sorted(data.items()):
        for value, c in sorted(bucket.items()):
            print(f"  {res:<12} {value:<8} {c['by']}{'  (fleet ' + c['fleet'] + ')' if c.get('fleet') else ''}"
                  f"{'  released ' + when(c['releasedAt']) if c.get('releasedAt') else ''}")
    return 0


def cmd_unclaim(d, a):
    """Close a claim (merged, or the lane dropped the item). Only the claimant session, the current
    orchestrator of the claim's fleet, or the Admiral. Why: an abandoned claim held later merges in
    number order back, and nothing could free it."""
    with locked(d):
        data = read(d / "claims.json", {})
        bucket = data.get(a.resource, {})
        hits = [v for v in same_values(bucket, str(a.value)) if is_open(bucket[v])]
        if not hits:
            print(f"No open claim on {a.resource} {a.value}.")
            return 0
        c = bucket[hits[0]]
        sid = (me() or {}).get("sessionId")
        role, fleet = role_of(read(d / "directory.json", {}), sid)
        claimant = (c.get("session") == sid) if c.get("session") else c.get("by") == a.by
        if not (claimant or role == "admiral" or (role == "orchestrator" and c.get("fleet") and fleet == c["fleet"])):
            print(f"{a.resource} {hits[0]} is claimed by {c['by']}; only that session, the orchestrator of its "
                  f"fleet or the Admiral may unclaim it.", file=sys.stderr)
            return 1
        c["releasedAt"] = now()
        c["releasedBy"] = a.by
        write(d / "claims.json", data)
    print(f"{a.resource} {hits[0]} unclaimed by {a.by}.")
    return 0


# ---------- closing a session ----------

def live_sessions():
    """Every live session's pid record, across every account's config dir."""
    out, seen = [], set()
    for cfg in reporting.config_dirs():
        for f in glob.glob(os.path.join(cfg, "sessions", "*.json")):
            rec = read(f, None)
            if not isinstance(rec, dict) or not rec.get("pid") or not rec.get("sessionId"):
                continue
            try:
                os.kill(rec["pid"], 0)
            except OSError:
                continue
            key = (rec["sessionId"], rec["pid"])
            if key in seen:  # one process, seen through two account dirs
                continue
            seen.add(key)
            out.append(rec)
    return out


def find_session(target, sessions):
    """By session id, pid, exact title, then by base and #n (so a label change still matches)."""
    exact = [r for r in sessions if target in (r.get("sessionId"), r.get("name"), str(r.get("pid")),
                                                 reporting.identity(r)["name"])]  # a seat-move copy's kept name
    if exact:
        return exact
    base, n, _ = names.parse(target)
    return [r for r in sessions if r.get("name") and names.parse(reporting.identity(r)["name"])[:2] == (base, n)]


def reporting_of(sid):
    return read(reporting.REPORTING_DIR / f"{os.path.basename(sid)}.json", {}) or {}


def cmd_close(d, a):
    sessions = live_sessions()
    hits = find_session(a.target, sessions)
    if not hits:
        print(f"No live session called {a.target}.", file=sys.stderr)
        return 1
    if len(hits) > 1 and len({r["sessionId"] for r in hits}) == 1:
        print(f"{len(hits)} processes run one session ({hits[0]['sessionId']}), for example the same "
              f"conversation resumed in two windows; close one by pid: "
              + ", ".join(f"{r.get('name')} (pid {r['pid']})" for r in hits), file=sys.stderr)
        return 2
    if len(hits) > 1:
        print(f"{len(hits)} live sessions match {a.target}; give the session id: "
              + ", ".join(f"{r.get('name')} ({r['sessionId']})" for r in hits), file=sys.stderr)
        return 2
    rec = hits[0]
    mine = me() or {}
    if rec["sessionId"] == mine.get("sessionId"):
        print("That is this session. Close your own window instead.", file=sys.stderr)
        return 1
    directory = read(d / "directory.json", {"fleets": {}, "admiral": None})
    adm = directory.get("admiral") or {}
    i_am_admiral = bool(adm) and adm.get("sessionId") == mine.get("sessionId")
    if adm and adm.get("sessionId") == rec["sessionId"]:
        print("That is the Admiral; only the person closes it.", file=sys.stderr)
        return 1
    their = reporting_of(rec["sessionId"])
    root = command_project(a.project)
    target_root = project_root(rec.get("cwd")) if rec.get("cwd") else None
    if target_root != root:
        print(f"{rec.get('name')} works in another project ({rec.get('cwd') or 'unknown folder'}); not closing.",
              file=sys.stderr)
        return 1
    cfg = project_config(root)
    several = bool(cfg.get("fleets"))
    role, my_fleet = role_of(directory, mine.get("sessionId"))
    if several and not i_am_admiral:
        if role != "orchestrator":
            print("Only a registered orchestrator or the Admiral closes sessions in a project with several "
                  "fleets (`fleets.py register orchestrator --fleet <id>`).", file=sys.stderr)
            return 1
        target_fleet = their.get("fleet") or (cfg.get("defaultFleet") if their else None)
        if target_fleet != my_fleet:
            print(f"{rec.get('name')} is in fleet {target_fleet or 'none'}, you run fleet {my_fleet}; ask its "
                  f"orchestrator or the Admiral.", file=sys.stderr)
            return 1
    if not i_am_admiral:
        runs = [fid for fid, f in directory.get("fleets", {}).items()
                if (f.get("orchestrator") or {}).get("sessionId") == rec["sessionId"]]
        if runs:
            print(f"{rec.get('name')} is the registered orchestrator of fleet {runs[0]}; only the Admiral or "
                  f"the person closes it (a successor registers first, then closes its predecessor).",
                  file=sys.stderr)
            return 1
        if their.get("kind") in ("parent", "independent") and their.get("session") != mine.get("sessionId"):
            print(f"{rec.get('name')} reports to {their.get('kind')} {their.get('name') or ''}, not to you.",
                  file=sys.stderr)
            return 1
        if their.get("kind") == "admiral":
            print(f"{rec.get('name')} reports to the Admiral (shared checker pool); ask the Admiral.",
                  file=sys.stderr)
            return 1
    pid = rec["pid"]
    try:
        cmdline = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        cmdline = ""
    if "claude" not in cmdline.lower():
        print(f"pid {pid} does not look like Claude Code ({cmdline or 'gone'}); not closing.", file=sys.stderr)
        return 1
    os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        time.sleep(0.5)
        try:
            os.kill(pid, 0)
        except OSError:
            print(f"Closed {rec.get('name')} (pid {pid}), by {a.by}.")
            return 0
    print(f"Sent TERM to {rec.get('name')} (pid {pid}); it is still running after 10 s.", file=sys.stderr)
    return 1


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("register")
    p.add_argument("role", choices=["orchestrator", "admiral"])
    p.add_argument("--fleet")
    p.add_argument("--label")
    p.add_argument("--takeover", action="store_true")

    p = sub.add_parser("retire")
    p.add_argument("--fleet", required=True)

    p = sub.add_parser("sleep")
    p.add_argument("--fleet", required=True)

    p = sub.add_parser("wake")
    p.add_argument("--fleet", required=True)

    p = sub.add_parser("list")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("park")
    p.add_argument("--lane", required=True)
    p.add_argument("--fleet")
    p.add_argument("--note", required=True)
    p.add_argument("--wake", required=True)

    p = sub.add_parser("unpark")
    p.add_argument("--lane", required=True)
    p.add_argument("--fleet")
    p.add_argument("--retire", action="append", help='"<item>=<merged PR#|lane now holding it|dropped by the person>"')
    p.add_argument("--note", help="where the lane's handoff note is now, used only when the parked row's path cannot be read")
    p.add_argument("--no-work-items", action="store_true", help="the note truly lists nothing under \"Where the work is\"")

    p = sub.add_parser("parked")
    p.add_argument("--fleet")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("lock")
    p.add_argument("action", choices=["take", "release", "show", "break", "pass", "passes"])
    p.add_argument("--by")
    p.add_argument("--fleet")
    p.add_argument("--pr", type=int)
    p.add_argument("--ttl", type=int, default=45)
    p.add_argument("--job", help="a lock owned by a job, not a session: only the same --job takes or frees it")
    p.add_argument("--repo", help="owner/repo the lock or pass is for (default: the project config's repo)")
    p.add_argument("--words", help="lock pass: the person's exact words allowing this one merge")

    p = sub.add_parser("claim")
    p.add_argument("resource")
    p.add_argument("value")
    p.add_argument("--by", required=True)
    p.add_argument("--fleet")

    p = sub.add_parser("next")
    p.add_argument("resource")
    p.add_argument("--floor", type=int, required=True)
    p.add_argument("--by", required=True)
    p.add_argument("--fleet")
    p.add_argument("--width", type=int, default=0)

    p = sub.add_parser("claims")
    p.add_argument("resource", nargs="?")
    p.add_argument("--json", action="store_true")
    p.add_argument("--all", action="store_true")

    p = sub.add_parser("unclaim")
    p.add_argument("resource")
    p.add_argument("value")
    p.add_argument("--by", required=True)

    p = sub.add_parser("close")
    p.add_argument("target")
    p.add_argument("--by", required=True)
    p.add_argument("--fleet")

    a = ap.parse_args()
    a.root = command_project(a.project)
    d = project_dir(a.root)
    return {"register": cmd_register, "retire": cmd_retire, "list": cmd_list,
            "sleep": cmd_sleep, "wake": lambda d, a: cmd_sleep(d, a, waking=True), "lock": cmd_lock,
            "park": cmd_park, "unpark": cmd_unpark, "parked": cmd_parked, "claim": cmd_claim, "next": cmd_next, "claims": cmd_claims, "unclaim": cmd_unclaim,
            "close": cmd_close}[a.cmd](d, a)


if __name__ == "__main__":
    sys.exit(main())
