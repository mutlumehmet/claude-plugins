#!/usr/bin/env python3
"""The five-hour watcher: what each session of an account should do as the account nears its
5-hour limit. It decides; it never ends a process. The session's own orca-quota mod acts on its
own line only: a "move" runs `/orca-move:switch <target>` (the normal `go` path, one session), an
"ask" runs `/orca-fleet:hand-over start --account <target>` once. Nothing moves a whole account.

  seats [--json]                       every account: its 5h and 7d use, how old the reading is,
                                       and whether a new session may start there (placeable)
  watch [--account <id>] [--session <id>] [--json] [--dry-run]
                                       one decision per live session of the account; with
                                       --session, the exit code and last line are for that one

Rules (config.yaml keys, defaults in brackets):
  place_stop_percent [75]   at or over it, no new session is placed on the account
  place_weekly_stop_percent [70]   the same for the 7-day window
  move_weekly_percent [92]   at or over it (7-day window), the seat table says MOVE: the account's
                             still-useful sessions should move to an account with room (the Admiral
                             does it through their orchestrators; this script only flags it)
  handover_percent   [85]   at or over it, the watcher acts:
    - an IDLE session with no background command, no local server and under
      max_context_tokens [300000] is moved to the target;
    - a BUSY session (working, or running a background command) is asked to hand over to a fresh
      session on the target, once per session per 5-hour window of the account (an "episode");
    - every other session (idle but heavy, waiting on the person) waits for the reset.
  Guards: a missing or stale reading (over 15 minutes old) refuses, never reads as 0%; nothing is
  moved or asked when the reset is under 45 minutes away; a session moved in the last 2 hours
  stays; the target must be a twin with a reading under 75 minutes old (orca-quota refreshes an
  idle account hourly), under place_stop_percent of its 5-hour
  window (or none on its plan) and under place_weekly_stop_percent of its 7-day window, or nothing moves and the person
  is told. Sessions are listed with orca-peers in the C locale; an empty list is a failure.
  Every decision that acts is logged to ~/.config/orca-strator/moves/watch.log (one JSON a line).

Exit codes: 0 decided (for --session: that session moves or is asked), 3 that session stays or
waits, 4 nothing can move because no twin has room (tell the person), 1 refused (stale reading,
no sessions listed), 2 bad input. Only a --session run logs, and only that session's action: a
plain watch run is a look and writes nothing, so it cannot mark other sessions asked or moved.
"""

import glob
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
HOME = Path.home()
ORCA = Path(os.environ.get("ORCA_STRATOR_DIR") or HOME / ".config/orca-strator")
QUOTA = ORCA / "quota"
MOVES = ORCA / "moves"
CONFIG = ORCA / "config.yaml"

STALE_S = 15 * 60
TARGET_STALE_S = 75 * 60  # a twin nobody uses is refreshed hourly by orca-quota, so allow that
RESET_SOON_S = 45 * 60
STAY_S = 2 * 3600
DEFAULTS = {"place_stop_percent": 75, "place_weekly_stop_percent": 70, "handover_percent": 85,
            "max_context_tokens": 300000, "move_weekly_percent": 92}
BUSY = ("busy", "shell")


def read_config():
    out = dict(DEFAULTS)
    try:
        for line in CONFIG.read_text().splitlines():
            if line.lstrip().startswith("#") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            v = re.split(r"\s+#", v, maxsplit=1)[0]  # an inline comment is not part of the value
            out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    for k, d in DEFAULTS.items():
        try:
            n = int(float(out[k]))
        except (TypeError, ValueError, OverflowError):
            n = d
        if k.endswith("_percent") and not 0 < n <= 100 or n <= 0:
            n = d  # a percent outside 1 to 100, or a non-positive count, takes the default
        out[k] = n
    return out


def parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def reading(ident, now):
    """{"fresh": bool, "age": s, "five": pct|None, "fiveReset": ts|None, "seven": pct|None,
    "why": text}. A window whose reset has passed reads 0. A five_hour window may be absent."""
    try:
        r = json.loads((QUOTA / f"{ident}.json").read_text())
    except (OSError, ValueError):
        return {"fresh": False, "why": f"no reading for {ident}", "five": None, "seven": None,
                "fiveReset": None, "age": None, "family": None}
    age = now - (r.get("readAt") or 0) / 1000
    out = {"fresh": age <= STALE_S, "age": int(age), "family": r.get("family"), "five": None,
           "seven": None, "fiveReset": None, "why": ""}
    for kind, key in (("five_hour", "five"), ("seven_day", "seven")):
        w = (r.get("windows") or {}).get(kind)
        if not w:
            continue
        reset = parse_ts(w.get("resetsAt")) if w.get("resetsAt") else None
        out[key] = 0 if reset and reset <= now else (w.get("percent") or 0)
        if key == "five":
            out["fiveReset"] = reset if reset and reset > now else None
    if not out["fresh"]:
        out["why"] = f"reading for {ident} is {age // 60:.0f} min old"
    return out


def accounts():
    """{id: family} from orca-move's own lookup (accounts_file, else the folders)."""
    if os.environ.get("ORCA_WATCH_ACCOUNTS"):  # tests only
        return json.loads(os.environ["ORCA_WATCH_ACCOUNTS"])
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import move  # noqa: E402
    return {k: v["family"] for k, v in move.accounts().items()}


def labels():
    """{id: display label}: the accounts file's label, else the id. Ids stay the key everywhere."""
    if os.environ.get("ORCA_WATCH_ACCOUNTS"):  # tests only
        return json.loads(os.environ.get("ORCA_WATCH_LABELS") or "{}")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import move  # noqa: E402
    return {k: v.get("label") or k for k, v in move.accounts().items()}


def resolve(name, names):
    """An account id for an id or a label (case and spaces ignored); unknown names unchanged."""
    if not name or name in names:
        return name
    want = "".join(name.split()).lower()
    hits = [k for k, v in names.items() if "".join(str(v).split()).lower() == want]
    return hits[0] if len(hits) == 1 else name


def placeable(rd, cfg):
    if rd["age"] is None or rd["age"] > TARGET_STALE_S:
        return False, rd["why"] or "no fresh reading"
    if rd["five"] is not None and rd["five"] >= cfg["place_stop_percent"]:
        return False, f"5h at {int(rd['five'])}%"
    if rd["seven"] is not None and rd["seven"] >= cfg["place_weekly_stop_percent"]:
        return False, f"7d at {int(rd['seven'])}%"
    return True, "room"


def must_move(rd, cfg):
    """True when the account's 7-day use is at or over move_weekly_percent: its sessions should move."""
    return rd.get("seven") is not None and rd["seven"] >= cfg["move_weekly_percent"]


def best_target(src, fams, readings, cfg):
    fam = fams.get(src)
    ok = [(t, readings[t]) for t in fams if t != src and fams[t] == fam and placeable(readings[t], cfg)[0]]
    ok.sort(key=lambda x: (x[1]["five"] or 0, x[1]["seven"] or 0))
    return ok[0][0] if ok else None


def peers_sessions(account):
    """Live sessions of the account from orca-peers, run in the C locale (its procStart check
    reads every session as dead under another locale). None when peers could not be run."""
    def version(path):
        v = Path(path).parents[3].name  # .../orca-peers/<version>/skills/peers/scripts/peers.py
        return tuple(int(x) if x.isdigit() else 0 for x in v.split("."))
    found = glob.glob(str(HOME / ".claude*/plugins/cache/*/orca-peers/*/skills/peers/scripts/peers.py"))
    script = os.environ.get("ORCA_PEERS_SCRIPT") or (max(found, key=version) if found else None)
    if not script:
        return None
    try:
        r = subprocess.run([sys.executable, "-I", script, "--json", "--flat"], capture_output=True, text=True,
                           timeout=60, env=dict(os.environ, LC_ALL="C"))
        rows = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return [x for x in rows if x.get("account") == account]


def serves(pid):
    """True when the session or anything under it listens on a TCP port (a local dev server)."""
    try:
        kids = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=5).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return True  # unknown: treat as serving, so it is never moved
    todo, seen = list(kids), set()
    while todo:
        k = todo.pop()
        if k in seen:
            continue
        seen.add(k)
        try:
            todo += subprocess.run(["pgrep", "-P", k], capture_output=True, text=True, timeout=5).stdout.split()
        except (OSError, subprocess.SubprocessError):
            return True
    if not seen:
        return False
    try:
        out = subprocess.run(["lsof", "-nP", "-a", "-iTCP", "-sTCP:LISTEN", "-p", ",".join(sorted(seen))],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    return "LISTEN" in out


def read_log():
    out = []
    try:
        for line in (MOVES / "watch.log").read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def last_moved(sid, log):
    """When the session was last moved: by the watcher log, or by orca-move's own record."""
    ts = [e["at"] for e in log if e.get("session") == sid and e.get("action") == "move"]
    rec = MOVES / f"{sid[:8]}.json"
    if rec.exists():
        ts.append(rec.stat().st_mtime)
    return max(ts) if ts else None


def in_trial(s):
    """True for a session in the early-compaction trial (its record or the project config gives it
    an auto-compact window): it compacts instead of handing over, so it is never asked to."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import move  # noqa: E402
    return bool(move.trial_autocompact(s.get("sessionId") or "", s.get("title"), s.get("cwd")))


def decide(src, sessions, readings, fams, log, now, cfg, serving, trial=in_trial):
    """Pure apart from `trial`: the account-level verdict and one (session, action, why) per session.
    action is move | ask | asked | stay | wait | none."""
    rd = readings[src]
    head = {"account": src, "five": rd["five"], "seven": rd["seven"], "target": None, "verdict": "", "rows": []}
    if not rd["fresh"]:
        head["verdict"] = "refused: " + (rd["why"] or "no fresh reading")
        return head
    if rd["five"] is None:
        head["verdict"] = "no 5-hour window on this plan: nothing to watch"
        return head
    if rd["five"] < cfg["handover_percent"]:
        head["verdict"] = f"5h at {int(rd['five'])}%, under {cfg['handover_percent']}%: nothing to do"
        return head
    if not rd["fiveReset"]:
        head["verdict"] = "refused: the 5-hour reading has no reset time"
        return head
    if rd["fiveReset"] - now < RESET_SOON_S:
        head["verdict"] = f"5h resets in {(rd['fiveReset'] - now) // 60:.0f} min: everyone waits for it"
        return head
    if not sessions:
        head["verdict"] = "refused: orca-peers listed no session on this account"
        return head
    target = best_target(src, fams, readings, cfg)
    head["target"] = target
    if not target:
        head["verdict"] = "no twin with room (fresh, 5h and 7d under their limits): everyone waits, tell the person"
        return head
    episode = f"{src}|{int(rd['fiveReset'] or 0)}"
    asked = {e["session"] for e in log if e.get("action") == "ask" and e.get("episode") == episode}
    head["episode"] = episode
    head["verdict"] = f"5h at {rd['five']:.0f}%: acting, target {target}"
    for s in sorted(sessions, key=lambda x: -((x.get("context") or {}).get("used") or 0)):
        sid, state = s["sessionId"], s.get("state") or ""
        used = (s.get("context") or {}).get("used")
        moved = last_moved(sid, log)
        if moved and now - moved < STAY_S:
            row = ("stay", f"moved {(now - moved) // 60:.0f} min ago")
        elif state == "idle" and used is not None and used < cfg["max_context_tokens"] and not serving(s["pid"]):
            row = ("move", f"idle, {used // 1000}K tokens, nothing running")
        elif state in BUSY and trial(s):
            row = ("wait", "compaction trial: compacts instead of handing over")
        elif state in BUSY:
            row = ("asked", "asked already this window") if sid in asked else \
                ("ask", f"{state}, {used // 1000 if used else '?'}K tokens: hand over to a fresh session")
        elif state == "idle":
            row = ("wait", "idle but heavy or serving: waits for the reset")
        else:
            row = ("wait", f"{state or 'unknown state'}: waits for the reset")
        head["rows"].append({"session": sid, "title": s.get("title"), "action": row[0], "why": row[1]})
    return head


def log_actions(head, now, only):
    """Logs that session's move or ask row alone: every other session runs the watcher for
    itself, and a row logged here for it would mark it asked or moved already."""
    MOVES.mkdir(parents=True, exist_ok=True)
    with open(MOVES / "watch.log", "a") as f:
        for r in head["rows"]:
            if r["action"] in ("move", "ask") and r["session"] == only:
                f.write(json.dumps({"at": now, "account": head["account"], "to": head["target"],
                                    "episode": head.get("episode"), **r}) + "\n")


def current_account():
    cur = os.path.realpath(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import move  # noqa: E402
    return next((k for k, v in move.accounts().items() if v["dir"] == cur), None)


def main(argv):
    def opt(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    cfg, now = read_config(), time.time()
    if not argv or argv[0] not in ("seats", "watch"):
        print(__doc__)
        return 2
    fams = accounts()
    names = labels()
    readings = {a: reading(a, now) for a in fams}
    if argv[0] == "seats":
        rows = [dict(account=a, label=names.get(a) or a, **readings[a], placeable=placeable(readings[a], cfg)[0],
                     note=placeable(readings[a], cfg)[1], move=must_move(readings[a], cfg)) for a in sorted(fams)]
        if "--json" in argv:
            print(json.dumps(rows, indent=2))
        else:
            for r in rows:
                five = "·" if r["five"] is None else f"{int(r['five'])}%"  # rounded down, so 69.6 never shows as 70
                seven = "·" if r["seven"] is None else f"{int(r['seven'])}%"
                reset = time.strftime("%H:%M", time.localtime(r["fiveReset"])) if r.get("fiveReset") else "·"
                move = f"  MOVE: 7d at or over {cfg['move_weekly_percent']}%, move its sessions off" if r["move"] else ""
                shown = r["account"] if r["label"] == r["account"] else f"{r['label']} ({r['account']})"
                print(f"{shown:<18} 5h {five:<5} (resets {reset}) 7d {seven:<5} {'placeable' if r['placeable'] else 'NOT placeable'}: {r['note']}{move}")
        return 0
    src = resolve(opt("--account"), {a: names.get(a) or a for a in fams}) or current_account()
    if src not in fams:
        print(f"Unknown account {src}. Known: {', '.join(sorted(fams))}.")
        return 2
    rd = readings[src]
    acting = rd["fresh"] and rd["five"] is not None and rd["five"] >= cfg["handover_percent"]
    sessions = peers_sessions(src) if acting else []
    if acting and sessions is None:
        print("refused: orca-peers could not be run")
        return 1
    head = decide(src, sessions, readings, fams, read_log(), now, cfg, serves)
    if opt("--session") and "--dry-run" not in argv:
        log_actions(head, now, opt("--session"))
    if "--json" in argv:
        print(json.dumps(head, indent=2))
    else:
        print(f"{src}: {head['verdict']}")
        for r in head["rows"]:
            print(f"  {r['action']:<6} {r['title'] or r['session'][:8]}: {r['why']}")
    if head["verdict"].startswith("refused"):
        return 1
    mine = opt("--session")
    if mine:
        row = next((r for r in head["rows"] if r["session"] == mine), None)
        line = f"{row['action']} {head['target']}" if row and row["action"] in ("move", "ask") else \
            f"stay: {row['why'] if row else head['verdict']}"
        print(line)
        if row and row["action"] in ("move", "ask"):
            return 0
        return 4 if head["verdict"].startswith("no twin") else 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
