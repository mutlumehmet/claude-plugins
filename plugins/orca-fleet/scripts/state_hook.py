#!/usr/bin/env python3
"""SessionStart hook: write the session record and load the session's state file.

Usage (as the hook, JSON on stdin from Claude Code):
    state_hook.py
Usage (by hand or from a skill):
    state_hook.py --set worktree=<path> [--set branch=<name>]   record this session's worktree
    state_hook.py --new "<session name>" [--cwd <dir>]           create the state file from the template
    state_hook.py --show [--source compact]                       print what the hook would load now
    state_hook.py --install-launcher                              write the stable launcher (setup step)

As the hook, on every startup, resume, clear and compact it:
1. writes `~/.config/orca-strator/records/<sessionId>.json` (see session_record.py). role, fleet,
   stateFile and previousSessionId come from the ORCA_ROLE / ORCA_FLEET / ORCA_STATE_FILE /
   ORCA_PREVIOUS_SESSION variables set by successor.py, else the record already on disk (a seat move
   resumes the same session id), else a lookup by the session's name, else none (a solo session).
   The variables are ignored in a non-interactive session (`claude -p`), which inherits them from
   its parent but is not that session.
2. with a state file, prints its path and only its open sections as additional context, capped
   at CAP characters. A standing yes prints as live only on a compact, in the same session id, when
   given after the record's last fresh start; every other one prints as expired.
3. stays silent for a solo session. It never fails a session: errors go to
   `~/.config/orca-strator/logs/state-hook.log` and the exit code is 0.

The settings line points at the launcher (`--install-launcher`), which runs the newest installed
orca-fleet's copy of this script, so a plugin update needs no settings change.
"""

import argparse
import glob
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python3 -I leaves the script's folder out
import names  # noqa: E402
import reporting  # noqa: E402
import session_record as sr  # noqa: E402

CAP = 4000
LOG = Path("~/.config/orca-strator/logs/state-hook.log").expanduser()
LAUNCHER = Path("~/.config/orca-strator/bin/orca-state-hook.py").expanduser()
TEMPLATE = Path(HERE).parent / "templates" / "state.md"
SOURCES = ("startup", "resume", "clear", "compact")
_COMMENT = re.compile(r"<!--.*?-->", re.S)


def log(msg):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass


def interactive():
    """False for `claude -p` and SDK sessions, which inherit a parent's ORCA_* variables."""
    return not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk")


def accounts():
    try:
        import successor
        return successor.known_accounts()
    except Exception:  # an odd accounts file must not stop the record
        return {}


def build_record(sid, source, cwd, pid_rec, env, now=None):
    """The record after this start. Pure apart from reading the existing record."""
    now = int(now or time.time())
    old = sr.load(sid)
    own = bool(pid_rec) and pid_rec.get("sessionId") == sid
    pid = (pid_rec or {}).get("pid") if (own or source == "clear") else None  # never a parent's pid
    if pid_rec and pid_rec.get("sessionId") != sid and source != "clear":
        pid_rec = None  # an ancestor's record (a headless child of a session): not this session's name
    rec = dict(old)
    name = (pid_rec or {}).get("name") or old.get("name")
    rec.update(sessionId=sid, lastSource=source, cwd=cwd or old.get("cwd"),
               device=sr.device(), seat=sr.seat(accounts()))
    if name:
        rec["name"] = name
    rec.setdefault("startedAt", now)
    if source != "compact" or not old.get("lastFreshStartAt"):
        rec["lastFreshStartAt"] = now
    if pid and source != "compact":
        rec["pid"] = pid
        rec["autocompact"] = autocompact_of(pid)  # this launch's flag, None when started without it
        if rec["autocompact"] and sr.role_of(name) in ("admiral", "orchestrator"):
            rec["trialWindow"] = rec["autocompact"]  # kept: a later launch without the flag never clears it
            if old.get("trialWindow") and "trialCompactions" not in old and not old.get("trialSince"):
                rec["trialCompactions"] = int(old.get("compactions") or 0)  # a trial record from before this count
            rec.setdefault("trialSince", now)  # day 1 of the trial for this session
    if source == "compact":
        rec["compactions"] = int(old.get("compactions") or 0) + 1
        if rec.get("trialWindow"):
            if "trialCompactions" in old or old.get("trialSince"):
                base = int(old.get("trialCompactions") or 0)  # only compactions inside the trial
            else:
                base = int(old.get("compactions") or 0)  # a trial record from before this count: all of them were in it
            rec["trialCompactions"] = base + 1
            rec.setdefault("trialSince", old.get("startedAt") or now)  # an older record starts the day clock too
    if source == "clear" and not old:
        before = cleared_from(pid, sid)  # /clear starts a new session id in the same process
        if before:
            for k in ("stateFile", "role", "fleet", "name", "worktree"):
                if before.get(k) and not rec.get(k):
                    rec[k] = before[k]
            rec["previousSessionId"] = before["sessionId"]
    use_env = interactive() and not old.get("stateFile") and source == "startup"
    if use_env and env.get("ORCA_STATE_FILE"):
        rec["stateFile"] = os.path.abspath(os.path.expanduser(env["ORCA_STATE_FILE"]))
    if use_env and env.get("ORCA_PREVIOUS_SESSION"):
        rec["previousSessionId"] = env["ORCA_PREVIOUS_SESSION"]
    if interactive() and env.get("ORCA_ROLE") and not old.get("role"):
        rec["role"] = env["ORCA_ROLE"]
    if interactive() and env.get("ORCA_FLEET") and not old.get("fleet"):
        rec["fleet"] = env["ORCA_FLEET"]
    if not rec.get("role") or rec.get("role") == "solo":
        rec["role"] = sr.role_of(name)
    if not rec.get("fleet"):
        rec["fleet"] = reporting_fleet(sid) or names.fleet_of(name or "")
    if not rec.get("stateFile") and name:
        guess = sr.state_file_for(name, cwd)
        if guess and guess.is_file():
            rec["stateFile"] = str(guess)
    return rec


def autocompact_of(pid):
    """The `--autocompact` value the claude process was started with, or None."""
    if not pid:
        return None
    try:
        import subprocess
        args = subprocess.run(["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None
    m = re.search(r"--autocompact[ =](\d+)", args)
    return int(m.group(1)) if m else None


def cleared_from(pid, sid):
    """The newest other record of the same claude process: the session a /clear left."""
    if not pid:
        return None
    best = None
    for p in sr.RECORDS_DIR.glob("*.json"):
        try:
            r = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if r.get("pid") == pid and r.get("sessionId") not in (None, sid):
            if not best or (r.get("updatedAt") or 0) > (best.get("updatedAt") or 0):
                best = r
    return best


def reporting_fleet(sid):
    try:
        return json.loads((reporting.REPORTING_DIR / f"{os.path.basename(sid)}.json").read_text()).get("fleet")
    except (OSError, ValueError, AttributeError):
        return None


def sections(text):
    """[(heading, body)] for every `## ` section; body without HTML comments."""
    out, head, body = [], None, []
    for line in text.splitlines():
        if line.startswith("## "):
            if head is not None:
                out.append((head, "\n".join(body)))
            head, body = line[3:].strip(), []
        elif head is not None:
            body.append(line)
    if head is not None:
        out.append((head, "\n".join(body)))
    return [(h, _COMMENT.sub("", b).strip()) for h, b in out]


def kind_allowed(line, kinds):
    """The line's first field is one of the project's allowed kinds (case-insensitive)."""
    first = line.lstrip().lstrip("-").strip().split("|")[0].strip().lower()
    return bool(first) and first in {k.strip().lower() for k in kinds}


def yes_is_live(line, sid, source, fresh_start, kinds=()):
    """A standing yes line is live only when its kind is allowed by the project, on a compact, in the
    same session id, given after the last fresh start. No allowed kinds configured: never live."""
    if source != "compact" or not kind_allowed(line, kinds):
        return False
    m_sid = re.search(r"session\s+([0-9a-f][0-9a-f-]{7,})", line)
    m_at = re.search(r"given\s+(\S+)", line)
    if not m_sid or not m_at:
        return False
    if not (sid.startswith(m_sid.group(1)) or m_sid.group(1).startswith(sid)):
        return False
    try:
        given = datetime.fromisoformat(m_at.group(1).rstrip(".,;)").replace("Z", "+00:00"))
    except ValueError:
        return False
    if not given.tzinfo:
        given = given.replace(tzinfo=timezone.utc)
    return given.timestamp() > float(fresh_start or 0)


def render(state_path, sid, source, fresh_start, cap=CAP, kinds=()):
    """The text the hook prints: path, then each open section; standing yeses split live/expired."""
    try:
        text = Path(state_path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"State file: {state_path} (could not read: {e.strerror}). Create it or fix the path."
    parts = [f"State file: {state_path} (session {sid[:8]}, {source}). Only open sections are shown; "
             f"read the file for the rest. Keep it current in the same turn."]
    for head, body in sections(text):
        if not body:
            continue
        if head.lower().startswith("standing yes"):
            live, expired = [], []
            for line in body.splitlines():
                if line.lstrip().startswith("-"):
                    (live if yes_is_live(line, sid, source, fresh_start, kinds) else expired).append(line)
            if live:
                parts.append("## Standing yeses (LIVE, carried through this compaction)\n" + "\n".join(live))
            if expired:
                parts.append("## Expired standing yeses (ask again before acting)\n" + "\n".join(expired))
            continue
        parts.append(f"## {head}\n{body}")
    out = "\n\n".join(parts)
    if len(out) > cap:
        cut = out[:cap].rsplit("\n", 1)[0]
        more = out[len(cut):].count("\n")
        out = f"{cut}\n... {more} more line(s): read {state_path}"
    return out


def run_hook(stdin_text, env=None):
    env = os.environ if env is None else env
    data = json.loads(stdin_text or "{}")
    sid = data.get("session_id")
    if not sid:
        return None
    source = data.get("source") if data.get("source") in SOURCES else "startup"
    old = sr.load(sid)
    fresh_before = old.get("lastFreshStartAt")
    rec = sr.save(build_record(sid, source, data.get("cwd") or os.getcwd(), reporting.this_session(), env))
    if not rec.get("stateFile"):
        return None
    fresh = fresh_before if source == "compact" and fresh_before else rec["lastFreshStartAt"]
    body = render(rec["stateFile"], sid, source, fresh, kinds=sr.standing_yes_kinds(data.get("cwd") or os.getcwd()))
    return {
        "systemMessage": f"State file loaded: {rec['stateFile']}",
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": body},
    }


def cmd_set(pairs):
    me = reporting.this_session()
    if not me:
        print("Could not find this session's pid record (run it inside a Claude Code session).", file=sys.stderr)
        return 1
    rec = sr.load(me["sessionId"])
    wt = dict(rec.get("worktree") or {})
    for pair in pairs:
        key, _, val = pair.partition("=")
        if key == "worktree":
            wt["path"] = os.path.abspath(os.path.expanduser(val)) if val else None
        elif key == "branch":
            wt["branch"] = val or None
        elif key in ("stateFile", "role", "fleet", "previousSessionId"):
            rec[key] = val or None
        else:
            print(f"Unknown key {key}: use worktree, branch, stateFile, role, fleet or previousSessionId.", file=sys.stderr)
            return 2
    rec["worktree"] = wt
    rec["sessionId"] = me["sessionId"]
    sr.save(rec)
    print(f"Recorded for {me['sessionId'][:8]}: {', '.join(pairs)}")
    return 0


def cmd_new(name, cwd):
    path = sr.state_file_for(name, cwd)
    if not path:
        print(f"No state file for '{name}': not a fleet name, or no .claude/orca-strator.json above {cwd}.",
              file=sys.stderr)
        return 1
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE.read_text().replace("<name base>", names.parse(name)[0], 1))
        print(f"Created {path}")
    else:
        print(f"Exists {path}")
    me = reporting.this_session()  # your own file: record it now, not at the next start
    if me and me.get("name") and sr.same_line(me["name"], name) and not sr.load(me["sessionId"]).get("stateFile"):
        sr.update(me["sessionId"], stateFile=str(path))
        print(f"Recorded as this session's state file ({me['sessionId'][:8]})")
    return 0


def cmd_show(source):
    me = reporting.this_session()
    if not me:
        print("Not inside a Claude Code session.", file=sys.stderr)
        return 1
    rec = sr.load(me["sessionId"])
    if not rec.get("stateFile"):
        print("This session has no state file in its record.")
        return 0
    print(render(rec["stateFile"], me["sessionId"], source, rec.get("lastFreshStartAt"),
                 kinds=sr.standing_yes_kinds(rec.get("cwd") or os.getcwd())))
    return 0


LAUNCHER_BODY = '''#!/usr/bin/env python3
"""Stable entry for the orca-fleet SessionStart hook: runs the newest installed state_hook.py.
Written by `state_hook.py --install-launcher`; safe to rewrite. Never fails the session."""
import glob, os, re, sys
home = os.path.expanduser("~")
cands = []
for d in [os.environ.get("CLAUDE_CONFIG_DIR") or ""] + [os.path.join(home, ".claude")] + glob.glob(os.path.join(home, ".claude-*")):
    cands += glob.glob(os.path.join(d, "plugins", "cache", "*", "orca-fleet", "*", "scripts", "state_hook.py"))
for dev in (os.environ.get("CLAUDE_CODE_PLUGIN_DIRS") or "").split(os.pathsep):
    p = os.path.join(dev, "scripts", "state_hook.py")
    if dev and os.path.basename(os.path.normpath(dev)) == "orca-fleet" and os.path.isfile(p):
        cands.append(p)
def ver(p):
    v = os.path.basename(os.path.dirname(os.path.dirname(p)))
    return tuple(int(x) for x in re.findall(r"\\d+", v)) or (0,)
cands = sorted(set(os.path.realpath(c) for c in cands if os.path.isfile(c)), key=ver)
if not cands:
    try:
        log = os.path.join(home, ".config", "orca-strator", "logs", "state-hook.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a") as f:
            f.write("launcher: no installed orca-fleet has scripts/state_hook.py; update the plugin\\n")
    except OSError:
        pass
    sys.exit(0)
os.execv(sys.executable, [sys.executable, cands[-1]] + sys.argv[1:])
'''


def cmd_install_launcher():
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    old = LAUNCHER.read_text() if LAUNCHER.exists() else None
    if old != LAUNCHER_BODY:
        LAUNCHER.write_text(LAUNCHER_BODY)
        LAUNCHER.chmod(0o755)
        print(f"{'Updated' if old else 'Installed'} {LAUNCHER}")
    else:
        print(f"Current {LAUNCHER}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", action="append", dest="pairs")
    ap.add_argument("--new")
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--source", default="startup", choices=SOURCES)
    ap.add_argument("--install-launcher", action="store_true")
    a = ap.parse_args()
    if a.pairs:
        return cmd_set(a.pairs)
    if a.new:
        return cmd_new(a.new, a.cwd)
    if a.show:
        return cmd_show(a.source)
    if a.install_launcher:
        return cmd_install_launcher()
    try:
        out = run_hook(sys.stdin.read())
        if out:
            print(json.dumps(out))
    except Exception:
        log("hook failed: " + traceback.format_exc().replace("\n", " | "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
