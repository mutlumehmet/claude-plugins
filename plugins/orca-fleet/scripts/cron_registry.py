#!/usr/bin/env python3
"""The cron registry: one JSON file per session listing the crons it scheduled.

Session crons (CronCreate) live only in the memory of the session that made them, so nothing
outside that session can list them. This keeps a copy on disk:

    ~/.config/orca-strator/crons/<sessionId>.json
    {"sessionId", "name", "configDir", "updatedAt",
     "crons": [{"id", "cron", "recurring", "durable", "prompt" (first 120 chars), "createdAt",
                "maxAgeMs"}]}

As a PostToolUse hook (registered in the plugin's hooks/hooks.json for CronCreate and CronDelete)
it reads the hook input on stdin: CronCreate adds the new cron (its id comes from the tool's
result, "Scheduled recurring job <id>" or "Scheduled one-shot task <id>", or an `id` field),
CronDelete removes the entry with that id. A file whose crons list becomes empty is deleted.
Each update holds an exclusive lock (fcntl.flock on `<sessionId>.lock`) around read and write, so
crons made in parallel tool calls are all kept. `maxAgeMs` is the expiry the tool reported (an
`maxAgeMs` field, or "auto-expires after N days" in its text), else 30 days. `durable` is taken
from the tool input or, as Claude Code reports it, the tool result.

As a reader, `cron_registry.py --list [--json]` prints the crons of live sessions only. A file
whose session is no longer live (no session record with that id and a running pid in any
`~/.claude*/sessions/`, whose start time matches the record's `procStart`, so a reused pid does
not count) counts as gone. Within a live session, a cron made before the current process started
counts as gone too, unless it is durable: crons live in process memory, and a resume or a seat move
keeps the session id but starts a new process. So does a one-shot whose pinned time has passed (it
fired and deleted itself without a CronDelete), and a recurring cron older than its `maxAgeMs`
(Claude Code expires those by itself, with no CronDelete). `--prune` also deletes the files of dead sessions.

Limits: a session that ends never runs CronDelete, which is why the reader checks liveness.
Crons made before this hook was installed are not in the registry; a reader that needs them can
fall back to the session's transcript. Anything the hook cannot read lets the tool call through
silently (it prints nothing, exit 0); errors go to ~/.config/orca-strator/logs/cron-registry.log.
"""

import fcntl
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True

BASE = Path(os.environ.get("ORCA_STRATOR_HOME") or "~/.config/orca-strator").expanduser()
CRONS_DIR = BASE / "crons"
LOG = BASE / "logs" / "cron-registry.log"
PROMPT_CHARS = 120
EXPIRY_DAYS = 30
_EXPIRES = re.compile(r"expires? after (\d+) days?", re.I)
_ID = re.compile(r"(?:job|task)\W+([0-9a-f]{6,})", re.I)


def _log(msg):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}\n")
    except OSError:
        pass


def config_dirs():
    """Every Claude Code config dir on this machine (twins included)."""
    dirs = set(glob.glob(os.path.expanduser("~/.claude*")))
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.add(os.path.expanduser(os.environ["CLAUDE_CONFIG_DIR"]))
    return sorted(d for d in dirs if os.path.isdir(os.path.join(d, "sessions")))


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def _proc_start(pid):
    """The process start time as `ps` prints it in the C locale (the format session records use)."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True,
                             timeout=5, env=dict(os.environ, LC_ALL="C")).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return " ".join(out.split()) or None


def _same_process(rec):
    """A record's pid still belongs to its session: alive, and (when the record has procStart and ps
    answers) started at the recorded time. A reused pid starts later and fails."""
    if not _pid_alive(rec.get("pid")):
        return False
    want = " ".join(str(rec.get("procStart") or "").split())
    if not want:
        return True
    got = _proc_start(rec.get("pid"))
    return got is None or got == want


def live_sessions():
    """{sessionId: session record} for every session with a running process."""
    out = {}
    for cfg in config_dirs():
        for f in glob.glob(os.path.join(cfg, "sessions", "*.json")):
            try:
                rec = json.loads(Path(f).read_text())
            except (OSError, ValueError):
                continue
            sid = rec.get("sessionId") if isinstance(rec, dict) else None
            if sid and _same_process(rec):
                out[sid] = dict(rec, configDir=cfg)
    return out


def session_name(session_id):
    rec = live_sessions().get(session_id) or {}
    if rec.get("name"):
        return rec["name"], rec.get("configDir")
    try:
        r = json.loads((BASE / "records" / f"{os.path.basename(session_id)}.json").read_text())
        return r.get("name") or "", (r.get("seat") or {}).get("configDir")
    except (OSError, ValueError, AttributeError):
        return "", None


def path_for(session_id):
    return CRONS_DIR / f"{os.path.basename(session_id)}.json"


def load(session_id):
    try:
        d = json.loads(path_for(session_id).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(session_id, data):
    CRONS_DIR.mkdir(parents=True, exist_ok=True)
    if not data.get("crons"):
        try:
            path_for(session_id).unlink()
        except OSError:
            pass
        return
    data["updatedAt"] = int(time.time())
    fd, tmp = tempfile.mkstemp(dir=CRONS_DIR)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path_for(session_id))


def cron_id(response):
    """The new cron's id from the tool result, whatever shape it comes in."""
    if isinstance(response, dict):
        for k in ("id", "jobId", "job_id", "taskId"):
            if isinstance(response.get(k), str) and response[k]:
                return response[k]
    m = _ID.search(response if isinstance(response, str) else json.dumps(response))
    return m.group(1) if m else None


def max_age_ms(response):
    """The cron's expiry from the tool result: a maxAgeMs field, or "expires after N days" in the text."""
    if isinstance(response, dict):
        for k in ("maxAgeMs", "max_age_ms"):
            if isinstance(response.get(k), (int, float)) and response[k] > 0:
                return int(response[k])
    m = _EXPIRES.search(response if isinstance(response, str) else json.dumps(response))
    return int(m.group(1)) * 86400 * 1000 if m else None


class _Lock:
    """Exclusive per-session lock around a read and write of its registry file."""

    def __init__(self, session_id):
        CRONS_DIR.mkdir(parents=True, exist_ok=True)
        self.path = CRONS_DIR / f"{os.path.basename(session_id)}.lock"

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


def handle(event, now=None):
    with _Lock(event.get("session_id") or "none"):
        return _handle(event, now)


def _handle(event, now=None):
    """Apply one PostToolUse event. Returns what it did, for tests and the log."""
    sid = event.get("session_id")
    tool = event.get("tool_name")
    inp = event.get("tool_input") or {}
    if not sid or tool not in ("CronCreate", "CronDelete"):
        return "ignored"
    data = load(sid)
    crons = [c for c in data.get("crons", []) if isinstance(c, dict)]
    if tool == "CronDelete":
        gone = str(inp.get("id") or "")
        data["crons"] = [c for c in crons if c.get("id") != gone]
        data.setdefault("sessionId", sid)
        save(sid, data)
        return "deleted" if len(data["crons"]) < len(crons) else "not found"
    resp = event.get("tool_response")
    cid = cron_id(resp)
    if not cid:
        _log(f"CronCreate in {sid}: no id in tool response")
        return "no id"
    name, cfg = session_name(sid)
    crons = [c for c in crons if c.get("id") != cid]
    entry = {"id": cid, "cron": inp.get("cron"), "recurring": inp.get("recurring", True) is not False,
             "durable": bool(inp.get("durable") or (resp.get("durable") if isinstance(resp, dict) else False)), "prompt": str(inp.get("prompt") or "")[:PROMPT_CHARS],
             "createdAt": int(now or time.time())}
    age = max_age_ms(event.get("tool_response"))
    if age:
        entry["maxAgeMs"] = age
    crons.append(entry)
    data.update(sessionId=sid, name=name or data.get("name") or "", configDir=cfg or data.get("configDir"),
                crons=crons)
    save(sid, data)
    return "added"


def fired(c, now=None):
    """A one-shot whose pinned minute, hour, day and month came round after it was made has fired;
    a recurring cron older than its maxAgeMs (else EXPIRY_DAYS) has expired."""
    if c.get("recurring", True):
        made = c.get("createdAt")
        limit = (c.get("maxAgeMs") or EXPIRY_DAYS * 86400 * 1000) / 1000
        return bool(made) and (now or datetime.now()).timestamp() - made > limit
    parts = str(c.get("cron") or "").split()
    if len(parts) != 5 or not all(p.isdigit() for p in parts[:4]):
        return False
    now = now or datetime.now()
    made = datetime.fromtimestamp(c["createdAt"]) if c.get("createdAt") else now
    try:
        run = datetime(made.year, int(parts[3]), int(parts[2]), int(parts[1]), int(parts[0]))
        if run < made.replace(second=0, microsecond=0):
            run = run.replace(year=made.year + 1)
    except ValueError:
        return False
    return run <= now


def _prune_orphan_locks():
    """Delete lock files with no registry file beside them that no hook run is holding."""
    for lock in glob.glob(str(CRONS_DIR / "*.lock")):
        if os.path.exists(lock[:-len(".lock")] + ".json"):
            continue
        try:
            fd = os.open(lock, os.O_RDWR)
        except OSError:
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            continue  # held by a running hook
        try:
            os.unlink(lock)
        except OSError:
            pass
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def read_all(live=None, now=None, prune=False):
    """Crons of live sessions: [{"sessionId", "name", "id", "cron", "recurring", "prompt", "createdAt"}]."""
    live = live_sessions() if live is None else live
    out = []
    if prune:
        _prune_orphan_locks()
    for f in sorted(glob.glob(str(CRONS_DIR / "*.json"))):
        try:
            d = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        sid = d.get("sessionId") or Path(f).stem
        if sid not in live:
            if prune:
                for gone in (f, str(CRONS_DIR / f"{os.path.basename(sid)}.lock")):
                    try:
                        os.unlink(gone)
                    except OSError:
                        pass
            continue
        rec = live.get(sid) or {}
        name = rec.get("name") or d.get("name") or ""
        started = (rec.get("startedAt") or 0) / 1000  # ms in the session record
        for c in d.get("crons", []):
            if not isinstance(c, dict):
                continue
            if started and not c.get("durable") and (c.get("createdAt") or 0) < started - 5:
                continue  # made by an earlier process of this session id (resume, seat move)
            if not fired(c, now):
                out.append(dict(c, sessionId=sid, name=name))
    return out


def main(argv):
    if "--list" in argv or "--prune" in argv:
        rows = read_all(prune="--prune" in argv)
        if "--json" in argv:
            print(json.dumps(rows, indent=1))
        else:
            for r in rows:
                kind = "every" if r.get("recurring", True) else "once"
                print(f"{r['name'] or r['sessionId']}: {r['id']} {kind} {r.get('cron')} {r.get('prompt')!r}")
            if not rows:
                print("No crons registered by live sessions.")
        return 0
    try:
        event = json.loads(sys.stdin.read() or "{}")
        handle(event)
    except Exception as e:  # a broken registry must never stop a session
        _log(f"hook error: {e!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
