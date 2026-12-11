#!/usr/bin/env python3
"""Freshness hook: a running session is told when its plugins or its rules files changed, and must
say so in its next reply.

Why: a session that runs for days keeps the skill text and hook scripts it loaded at start, and a
compaction re-reads CLAUDE.md but not the plugin's skills, scripts or the fleet's orders files. On
9 Dec 2026, 12 of 13 orchestrators ran orca-fleet 0.5.30 to 0.5.49 while 0.5.73 was installed, and
sessions kept working from orders that had since changed. Fresh sessions picked the changes up by
starting; ongoing ones never did.

Events (registered in hooks/hooks.json):
- SessionStart startup / clear: the session loads every plugin now. Record the installed version of
  each watched plugin as loaded, and the rules files as seen. Silent.
- SessionStart resume: plugins load again (recorded as loaded); rules files are compared with what
  this session id last saw.
- SessionStart compact and UserPromptSubmit: compare both.

Plugins watched: this plugin (orca-fleet) always, plus `freshnessPlugins` in the project's
`.claude/orca-strator.json`. The loaded version of orca-fleet is the version folder this script
runs from (exact). Another plugin's loaded version is the one recorded at the session's last
startup, resume or clear; when none was recorded (the session started before this hook existed), a
plugin whose `lastUpdated` in installed_plugins.json is after the session's start counts as stale.
When orca-fleet's own folder changes between two runs, the plugins were reloaded
(`/reload-plugins`), so the others are recorded again.

Rules files: `rulesFiles` in the project config, a map from role (`*` for every role, `admiral`,
`orchestrator`, `lane`, `checker`, `solo`) to paths relative to the project root. Two tokens:
`@fleetOrders` (the orders file of the session's fleet, `fleets.<id>.files.orders`, else
`files.orders`) and `@admiralOrders` (`admiral.files.orders`). Default when the key is absent:
`{"*": ["CLAUDE.md"], "admiral": ["@admiralOrders"], "orchestrator": ["@fleetOrders",
"@admiralOrders"], "lane": ["@fleetOrders"], "checker": ["@fleetOrders"]}`. The first time a
session id meets a file, the file is recorded silently. A change this session made itself (an
Edit or Write of that path in its transcript since the last check) is recorded silently too; a
write through Bash is not seen and is reported back to the session, and a peer's change to a file
this session also edited in the same interval is not shown (the file is recorded as seen). A
session whose cwd is outside a project with a fleet config (a worktree of another repo) gets the
plugin check only. The decisions inbox is not in the default: every session writes it, so it would
ask for an Ack on most prompts; a project adds it per role (the Admiral, say) in `rulesFiles`.
Not verified: whether a message from another session fires UserPromptSubmit in the receiver.

On a difference it injects, as hook context:
  STALE PLUGIN <name> <loaded> < <installed>: the person types /reload-plugins in the window, or
    the session moves seats (a resume) ...
  RULES CHANGED <file>: then the changed lines (lines added +, removed -), at most DIFF_CAP lines
    in all, with a line saying how many more.
and writes an Ack marker. The Stop check (`check_reply`, run by stop_checks.py) then needs a line
starting "Ack:" in the reply that names at least one changed file or plugin; at most MAX_BLOCKS
blocks per marker, then it lets the reply through (fails open).

Quiet Ack: in a turn the person did not open (another session's message, a task notification, a
cron), the Ack goes to a log instead of the chat, so a reply to a fleet trigger can stay one line:
`freshness.py --ack "<name>: <what I do>"` appends the line to the state folder's acks.log and clears the marker when
the text names a changed file or plugin (exit 1, marker kept, when it names none). The Stop check
then has nothing to ask for. In such a turn an Ack line in the reply still passes, and a block
points to `--ack`. A turn counts as the person's when the walk back through the transcript meets
their typed or queued input, a box answer or a slash command they typed before the start of the
turn; when the transcript cannot be read, it counts as theirs (the Ack stays in the reply, as
before). The session comes from CLAUDE_CODE_SESSION_ID, or `--session <id>`.

Cost: with nothing changed it reads one small JSON per session, stats each rules file and reads
installed_plugins.json: no hashing unless a file's size or mtime moved, no output, no tokens.
Measured under 0.1 s on 27 files, 1.9 MB.

State: `~/.config/orca-strator/freshness/<sessionId>.json`, and the last seen copy of each rules
file in `~/.config/orca-strator/freshness/blobs/<sha1>` (shared, pruned after BLOB_DAYS).

Never breaks a prompt: any error lets it through (exit 0) and goes to stderr.
"""

import difflib
import hashlib
import json
import os
import random
import re
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves the folder out

STATE_DIR = Path("~/.config/orca-strator/freshness").expanduser()
BLOB_DIR = STATE_DIR / "blobs"
BLOB_DAYS = 7
DIFF_CAP = 20
LINE_CAP = 240
MAX_BLOCKS = 2
ACK_TTL = 6 * 3600
TAIL_BYTES = 4 * 1024 * 1024
CONFIG_NAME = os.path.join(".claude", "orca-strator.json")
SELF = "orca-fleet"
DEFAULT_RULES = {"*": ["CLAUDE.md"], "admiral": ["@admiralOrders"],
                 "orchestrator": ["@fleetOrders", "@admiralOrders"], "lane": ["@fleetOrders"],
                 "checker": ["@fleetOrders"]}
ACK_LOG_NAME = "acks.log"
ACK_LINE = re.compile(r"^\s*(?:[-*>]\s*)?(?:\*\*|__)?ack(?:\*\*|__)?\s*:", re.I | re.M)
VERSION_RE = re.compile(r"^\d+(\.\d+)*$")


def err(msg):
    try:
        print(f"freshness: {msg}", file=sys.stderr)
    except OSError:
        pass


# ---------- small helpers ----------

def _read_json(path, default):
    try:
        v = json.loads(Path(path).read_text())
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=1))
    os.replace(tmp, path)


def state_path(sid):
    return STATE_DIR / f"{os.path.basename(sid)}.json"


def ack_path(sid):
    return STATE_DIR / f"{os.path.basename(sid)}.ack.json"


def _vkey(v):
    v = str(v or "").strip().lstrip("v")
    return tuple(int(x) for x in v.split(".")) if VERSION_RE.match(v) else None


def older(loaded, installed):
    """True when `loaded` is older than `installed`. Versions that are not numbers (a commit sha)
    are older when they differ."""
    if not loaded or not installed or str(loaded) == str(installed):
        return False
    a, b = _vkey(loaded), _vkey(installed)
    if a is not None and b is not None:
        return a < b
    return True


# ---------- project config ----------

def project_root(cwd):
    p = Path(cwd or os.getcwd()).resolve()
    for d in [p] + list(p.parents):
        if (d / CONFIG_NAME).is_file():
            return d
    return None


def load_config(root):
    return _read_json(Path(root) / CONFIG_NAME, {}) if root else {}


def rules_files(cfg, role, fleet):
    """Relative paths of the rules files this role watches, tokens resolved, each once."""
    spec = cfg.get("rulesFiles")
    if not isinstance(spec, dict):
        spec = DEFAULT_RULES
    wanted = list(spec.get("*") or []) + list(spec.get(role or "solo") or [])
    fleets = cfg.get("fleets") or {}
    fleet_orders = (((fleets.get(fleet) or {}).get("files") or {}).get("orders") if fleet else None) \
        or (cfg.get("files") or {}).get("orders")
    admiral_orders = ((cfg.get("admiral") or {}).get("files") or {}).get("orders")
    out = []
    for w in wanted:
        if not isinstance(w, str):
            continue
        if w == "@fleetOrders":
            w = fleet_orders
        elif w == "@admiralOrders":
            w = admiral_orders
        if w and w not in out:
            out.append(w)
    return out


def watched_plugins(cfg):
    names = [SELF]
    for n in cfg.get("freshnessPlugins") or []:
        if isinstance(n, str) and n and n not in names:
            names.append(n)
    return names


# ---------- plugins ----------

def own_root(here=None):
    return Path(here or os.path.abspath(__file__)).parent.parent


def own_loaded(here=None):
    """The version folder this script runs from, or None for a source checkout."""
    name = own_root(here).name
    return name if _vkey(name) is not None or re.fullmatch(r"[0-9a-f]{7,40}", name) else None


def installed_file(env=None):
    env = os.environ if env is None else env
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(str(Path.home()), ".claude")
    return Path(base) / "plugins" / "installed_plugins.json"


def installed(names, cwd=None, env=None, root=None):
    """{name: {version, lastUpdated}} for each watched plugin found installed: the user scope, or a
    project scope whose path is exactly this project's root (or cwd). A project entry for a parent
    folder (a stray install for the home folder, say) is not the one the session loads, so it is
    ignored: on 9 Dec 2026 every seat carried a home-folder project entry at an old version, and
    preferring it hid every newer release."""
    data = _read_json(installed_file(env), {})
    plugins = data.get("plugins") or {}
    out = {}
    exact = {os.path.realpath(p) for p in (cwd, root) if p}
    for key, entries in plugins.items():
        name = key.split("@", 1)[0]
        if name not in names or not isinstance(entries, list):
            continue
        best = None
        for e in entries:
            if not isinstance(e, dict) or not e.get("version"):
                continue
            scope = e.get("scope")
            if scope == "project":
                pp = e.get("projectPath")
                if not (pp and os.path.realpath(pp) in exact):
                    continue
            elif scope not in (None, "user"):
                continue
            if best is None or scope == "project":
                best = e
        if best:
            out[name] = {"version": str(best["version"]), "lastUpdated": best.get("lastUpdated")}
    return out


def _epoch(iso):
    if not iso:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def plugin_lines(st, inst, here=None, started_at=None):
    """STALE PLUGIN lines, and updates st['plugins'] / st['root'] for a reload."""
    lines = []
    loaded_self = own_loaded(here)
    root = str(own_root(here))
    loaded = st.setdefault("plugins", {})
    if st.get("root") and st["root"] != root:  # orca-fleet came from another folder: plugins were reloaded
        loaded.clear()
        loaded.update({n: i["version"] for n, i in inst.items()})
        st["told"] = {}
    st["root"] = root
    if loaded_self:
        loaded[SELF] = loaded_self
    told = st.setdefault("told", {})
    for name, info in sorted(inst.items()):
        have = loaded.get(name)
        if have:
            stale = older(have, info["version"])
            line = f"STALE PLUGIN {name} {have} < {info['version']}"
        else:
            stale = bool(started_at) and (_epoch(info.get("lastUpdated")) or 0) > float(started_at)
            line = (f"STALE PLUGIN {name} (updated {info.get('lastUpdated')}, after this session started) "
                    f"< {info['version']}")
        if not stale:
            told.pop(name, None)
        elif told.get(name) != info["version"]:  # once per installed version, not on every prompt
            told[name] = info["version"]
            lines.append(line)
    return lines


# ---------- rules files ----------

def sha1(data):
    return hashlib.sha1(data).hexdigest()


def store_blob(digest, data):
    p = BLOB_DIR / digest
    try:
        if p.exists():
            os.utime(p)
        else:
            BLOB_DIR.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, p)
    except OSError:
        pass


def read_blob(digest):
    try:
        return (BLOB_DIR / digest).read_bytes()
    except OSError:
        return None


def prune_blobs(now=None):
    cut = (now or time.time()) - BLOB_DAYS * 86400
    try:
        for p in BLOB_DIR.iterdir():
            try:
                if p.stat().st_mtime < cut:
                    p.unlink()
            except OSError:
                pass
    except OSError:
        pass


def changed_lines(old, new, cap=DIFF_CAP):
    """(lines, more): the lines added (+) and removed (-) from old to new, at most cap of them."""
    a = old.decode("utf-8", errors="replace").splitlines()
    b = new.decode("utf-8", errors="replace").splitlines()
    i = 0
    while i < len(a) and i < len(b) and a[i] == b[i]:
        i += 1
    j = 0
    while j < len(a) - i and j < len(b) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    ma, mb = a[i:len(a) - j], b[i:len(b) - j]
    out = []
    if len(ma) + len(mb) <= 4000:
        for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, ma, mb, autojunk=False).get_opcodes():
            if tag == "equal":
                continue
            out.extend("- " + l for l in ma[a1:a2] if l.strip())
            out.extend("+ " + l for l in mb[b1:b2] if l.strip())
    else:
        out = ["- " + l for l in ma if l.strip()] + ["+ " + l for l in mb if l.strip()]
    out = [l if len(l) <= LINE_CAP else l[:LINE_CAP - 4] + " ..." for l in out]
    return out[:cap], max(0, len(out) - cap)


def own_edits(transcript_path, since):
    """Paths this session wrote with Edit, Write, MultiEdit or NotebookEdit since `since` (epoch)."""
    paths = set()
    if not transcript_path:
        return paths
    try:
        size = os.path.getsize(transcript_path)
        with open(transcript_path, "rb") as f:
            if size > TAIL_BYTES:
                f.seek(size - TAIL_BYTES)
                f.readline()
            raw = f.read()
    except OSError:
        return paths
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if '"tool_use"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        at = _epoch(d.get("timestamp")) if isinstance(d, dict) else None
        if since and at and at < since:
            continue
        for c in ((d.get("message") or {}).get("content") or []) if isinstance(d, dict) else []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and \
                    c.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                fp = (c.get("input") or {}).get("file_path") or (c.get("input") or {}).get("notebook_path")
                if fp:
                    paths.add(os.path.realpath(fp))
    return paths


def rules_lines(st, root, rels, compare=True, transcript_path=None):
    """RULES CHANGED blocks (a list of lines) and the names that changed; updates st['files']."""
    seen = st.setdefault("files", {})
    out, changed, budget = [], [], DIFF_CAP
    mine = None
    for rel in rels:
        path = Path(root) / rel
        try:
            s = path.stat()
        except OSError:
            continue
        key = str(path)
        prev = seen.get(key)
        sig = [s.st_size, s.st_mtime_ns]
        if prev and prev.get("sig") == sig:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        digest = sha1(data)
        store_blob(digest, data)
        seen[key] = {"sig": sig, "sha": digest}
        if not prev or prev.get("sha") == digest or not compare:
            continue
        if mine is None:
            mine = own_edits(transcript_path, st.get("checkedAt"))
        if os.path.realpath(path) in mine:
            continue
        old = read_blob(prev["sha"])
        changed.append(rel)
        if old is None:
            out.append(f"RULES CHANGED {rel}: (the copy this session last saw is gone: read the file again)")
            continue
        lines, more = changed_lines(old, data, cap=max(budget, 3))
        budget = max(0, budget - len(lines))
        out.append(f"RULES CHANGED {rel}:")
        out.extend("  " + l for l in lines)
        if more:
            out.append(f"  ... {more} more changed line(s): read {rel}")
    return out, changed


# ---------- the hook ----------

def session_info(sid, env=None):
    env = os.environ if env is None else env
    rec = {}
    try:
        import session_record as sr
        rec = sr.load(sid) or {}
        role = rec.get("role") or sr.role_of(rec.get("name") or "")
    except Exception:
        role = None
    role = rec.get("role") or env.get("ORCA_ROLE") or role or "solo"
    fleet = rec.get("fleet") or env.get("ORCA_FLEET")
    started = rec.get("lastFreshStartAt") or rec.get("startedAt")
    return role, fleet, started


def run(data, here=None, env=None, now=None):
    """(context text or None, names changed). Writes the state and the Ack marker."""
    sid = data.get("session_id")
    if not sid:
        return None, []
    event = data.get("hook_event_name") or "UserPromptSubmit"
    source = data.get("source") or ""
    cwd = data.get("cwd") or os.getcwd()
    now = now or time.time()
    root = project_root(cwd)
    cfg = load_config(root)
    role, fleet, started = session_info(sid, env)
    st = _read_json(state_path(sid), {})
    inst = installed(watched_plugins(cfg), cwd, env, root)
    fresh_load = event == "SessionStart" and source in ("startup", "clear", "resume")
    if fresh_load:
        st["plugins"] = {n: i["version"] for n, i in inst.items()}
        st["root"] = str(own_root(here))
        st["told"] = {}
    if not fresh_load and "root" not in st and own_loaded(here) and SELF in inst \
            and not older(own_loaded(here), inst[SELF]["version"]):
        # First run ever for this session id, and it runs the installed orca-fleet: it loaded its
        # plugins after the last update (a fresh start or a /reload-plugins before this hook
        # existed), so record every watched plugin as loaded instead of guessing from start times.
        st["plugins"] = {n: i["version"] for n, i in inst.items()}
    plines = [] if fresh_load else plugin_lines(st, inst, here, started)
    rlines, rchanged = [], []
    if root:
        compare = not (event == "SessionStart" and source in ("startup", "clear"))
        rlines, rchanged = rules_lines(st, root, rules_files(cfg, role, fleet), compare,
                                       data.get("transcript_path"))
    st["checkedAt"] = now
    try:
        _write_json(state_path(sid), st)
    except OSError as e:
        err(f"cannot save state: {e}")
    if random.random() < 0.02:
        prune_blobs(now)
    if not plines and not rlines:
        return None, []
    names = [l.split()[2] for l in plines] + rchanged
    parts = ["orca-fleet freshness: something this session runs on changed since it last looked."]
    if plines:
        parts.extend(plines)
        parts.append("For each STALE PLUGIN: a session cannot type a slash command, so ask the person to type "
                     "/reload-plugins in this window (or `/reload-plugins --force` if it says the load waits), or move "
                     "this session to another seat (/orca-move:switch, a resume loads the newest plugins) at your next "
                     "quiet point; tell your reporter which. Then re-read your role skill. Until then your skill text "
                     "and hooks are the old version.")
    if rlines:
        parts.extend(rlines)
        parts.append("Act on the changed lines above from now on (read the whole file when it says so).")
    parts.append("Your next reply must carry one line starting 'Ack:' that names each changed file or plugin "
                 "and what you do about it (a Stop check looks for it). In a turn the person did not open (another "
                 "session's message, a task notification, a cron), log it instead and keep the reply short: "
                 f"python3 -I \"{os.path.abspath(__file__)}\" --ack \"<name>: <what you do>\".")
    try:
        old = _read_json(ack_path(sid), {})
        merged = list(dict.fromkeys((old.get("names") or []) + names))
        _write_json(ack_path(sid), {"names": merged, "at": int(now), "blocks": 0})
    except OSError as e:
        err(f"cannot save the Ack marker: {e}")
    return "\n".join(parts), names


def opened_by_person(transcript_path):
    """True when the current turn holds the person's own input (typed, queued, a box answer or a
    slash command they typed), False when another session, a task notification or a cron opened it
    and they wrote nothing since, None when the transcript cannot be read."""
    if not transcript_path:
        return None
    try:
        import answer_first_hook as af
        entries = af.read_entries(transcript_path)
    except Exception:
        return None
    for d in reversed(entries):
        kind, _ = af.classify(d)
        if kind == "person":
            return True
        if kind == "start":
            if d.get("type") == "user" and af._origin_kind(d) in (None, "human") and not d.get("isMeta"):
                text = af._clean(af._text_of((d.get("message") or {}).get("content")))
                if text.startswith(("<command-", "<bash-", "<local-command-")):
                    return True  # a slash command or ! command the person typed
            return False
    return None


def ack_cli(text, sid, now=None):
    """`--ack`: log the Ack and clear the marker when it names a change. (exit code, message)."""
    now = now or time.time()
    if not sid:
        return 2, "no session id: set CLAUDE_CODE_SESSION_ID or pass --session <id>"
    text = " ".join((text or "").split())
    if not text:
        return 2, 'nothing to log: --ack "<name>: <what I do>"'
    p = ack_path(sid)
    marker = _read_json(p, {}) if p.exists() else {}
    names = marker.get("names") or []
    log = STATE_DIR / ACK_LOG_NAME
    low = text.lower()
    named = not names or any(n.lower() in low or os.path.basename(n).lower() in low for n in names)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"{stamp} {sid} Ack: {text}\n")
    except OSError as e:
        return 2, f"cannot write {log}: {e}"
    if not names and not marker:
        return 0, f"logged to {log} (no Ack was pending)"
    if not named:
        listed = ", ".join(os.path.basename(n) for n in names)
        return 1, f"logged, but it names none of {listed}: run --ack again naming them"
    try:
        p.unlink()
    except OSError:
        pass
    return 0, f"logged to {log}; the Ack is done, no Ack line needed in the reply"


def check_reply(data, ctx=None, now=None):
    """Stop check: None, or the reason to block. Clears the marker on a pass or the last block."""
    sid = data.get("session_id")
    if not sid:
        return None
    p = ack_path(sid)
    if not p.exists():
        return None
    marker = _read_json(p, {})
    now = now or time.time()

    def clear():
        try:
            p.unlink()
        except OSError:
            pass

    if not marker or now - float(marker.get("at") or 0) > ACK_TTL:
        clear()
        return None
    reply = ctx["reply"]() if ctx and ctx.get("reply") else (data.get("last_assistant_message") or "")
    if not isinstance(reply, str) or not reply.strip():
        return None  # nothing readable yet: keep the marker for the next reply
    names = marker.get("names") or []
    acks = [l for l in reply.splitlines() if ACK_LINE.match(l)]
    if acks:
        text = " ".join(acks).lower()
        if not names or any(n.lower() in text or os.path.basename(n).lower() in text for n in names):
            clear()
            return None
    blocks = int(marker.get("blocks") or 0) + 1
    if blocks > MAX_BLOCKS:
        clear()
        err(f"no Ack after {MAX_BLOCKS} blocks, letting the reply through: {names}")
        return None
    marker["blocks"] = blocks
    try:
        _write_json(p, marker)
    except OSError:
        pass
    listed = ", ".join(os.path.basename(n) for n in names) or "the change"
    if opened_by_person(data.get("transcript_path")) is False:
        return (f"Freshness Ack missing: the hook told this session that {listed} changed. This turn was not "
                f"opened by the person, so log it instead of writing it in the reply: python3 -I "
                f"\"{os.path.abspath(__file__)}\" --ack \"{listed}: <what you do>\" (block {blocks} of {MAX_BLOCKS}).")
    return (f"Freshness Ack missing: the hook told this session that {listed} changed. Add one line starting "
            f"'Ack:' naming {listed} and what you do about it (block {blocks} of {MAX_BLOCKS}).")


def main():
    args = sys.argv[1:]
    if args and args[0] == "--ack":
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
        rest = args[1:]
        if "--session" in rest:
            i = rest.index("--session")
            sid = rest[i + 1] if i + 1 < len(rest) else None
            rest = rest[:i] + rest[i + 2:]
        code, msg = ack_cli(" ".join(rest), sid)
        print(msg, file=sys.stderr if code else sys.stdout)
        return code
    t0 = time.time()
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if not isinstance(data, dict):
            return 0
        text, _ = run(data)
        if text:
            event = data.get("hook_event_name") or "UserPromptSubmit"
            print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))
        if os.environ.get("ORCA_FRESHNESS_TIMING"):
            err(f"took {time.time() - t0:.3f} s")
    except Exception:
        err("failed: " + traceback.format_exc().replace("\n", " | "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
