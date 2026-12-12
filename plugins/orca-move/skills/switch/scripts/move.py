#!/usr/bin/env python3
"""Move a live Claude Code session to a twin account (another config dir of the same family).

Twins share their projects/ folder, so `claude --resume <id>` under the twin's config dir picks up
the same conversation. Every move reopens the session in a NEW Terminal.app window: typing into the
old tab failed when tty numbers were reused.

  preflight <account>  checks that the target seat is ready for the sessions coming: logged in, the
                        same user MCP servers, the project folders trusted, Chrome set up like the
                        source, and every MCP server connected (`claude mcp list` as the target).
                        --fix copies the plain settings from the source seat (never login tokens)
                        and runs the config's `after_new_seat` command once per new seat; what is
                        left is a to-do list (sign in to these servers once, in a setup window).
                        An MCP server the target cannot use blocks only when a moving session
                        called it (its transcript, fork parents and subagents) or the config's
                        `mcp_always_needed` lists it; the rest are warn lines, written into the
                        move note for after-move. From inside a session it checks that session;
                        --all (or a run from outside) checks every live session of the seat.
                        `go` and `move-all` refuse while it lists a to-do, unless --skip-preflight.
  plan [account]       says what would happen: this session, its account and family, the target
                        (named, or the twin with most quota left per orca-quota's readings), and
                        the resume script. Changes nothing.
  go <account>         writes the resume script and an exit request, and starts a detached helper.
                        The orca-move mod runs /exit once the session is idle with an empty prompt
                        box (a message from another session starts a new turn first, so with chatty
                        peers type /exit yourself). 45 s after the process ends the helper opens a
                        new window with the resume script, unless the session already runs again.
  move-all <account>   moves every live session of this account (or --account <from>) from outside:
                        ends each idle or waiting session with SIGTERM and opens a new window for
                        it. A session waiting on a question gets a "Re-ask on arrival" section in
                        its move note; one on a permission prompt is skipped unless --force. A busy
                        session gets --wait seconds (default 60) to settle. --assume-limited treats
                        the account as out of quota even when orca-quota has no reading. --dry-run
                        changes nothing. It ends other processes: a Claude session runs it itself
                        once the person has said to move (or a standing rule allows it), and never
                        hands the person the line; a terminal works too.

Usage: move.py preflight <account> [--account <from>] [--all] [--fix]
       move.py plan [account] [--json] | move.py go <account> [--skip-preflight] | move.py cancel | move.py status
       move.py move-all <account> [--account <from>] [--wait N] [--force] [--assume-limited] [--dry-run] [--skip-preflight]
Reads ~/.config/orca-strator/config.yaml (`accounts_file:`, and the optional `resume_env_file:`,
`after_new_seat:` and `mcp_always_needed:`). Never reads or copies login tokens: each account must be logged in on its own.
"""

import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
CONFIG = HOME / ".config/orca-strator/config.yaml"
MOVES = HOME / ".config/orca-strator/moves"
QUOTA = HOME / ".config/orca-strator/quota"
WAIT_EXIT_S = 30 * 60  # the helper gives up if the session is still running after this
WAIT_START_S = 60


def read_config():
    out = {}
    try:
        for line in CONFIG.read_text().splitlines():
            m = re.match(r"\s*([A-Za-z_]+)\s*:\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith("#"):
                out[m.group(1)] = m.group(2).strip("'\"")
    except OSError:
        pass
    return out


def real(p):
    return os.path.realpath(os.path.expanduser(p))


def accounts():
    """{id: {"dir": realpath, "family": id of the base}} from accounts_file, else from the folders."""
    found = {}
    reg = read_config().get("accounts_file")
    if reg:
        try:
            data = json.loads(Path(reg).expanduser().read_text())
            for ident, a in (data.get("accounts") or {}).items():
                if isinstance(a, dict) and a.get("configDir"):
                    found[ident] = {"dir": real(a["configDir"]), "family": a.get("twinOf") or ident,
                                    "label": str(a.get("label") or "").strip() or ident}
        except (OSError, ValueError):
            pass
    if not found:
        if (HOME / ".claude").is_dir():
            found["default"] = {"dir": real("~/.claude"), "family": "default"}
        for d in sorted(glob.glob(str(HOME / ".claude-*"))):
            if os.path.isdir(os.path.join(d, "sessions")):
                found[os.path.basename(d)[len(".claude-"):]] = {"dir": real(d), "family": None}
        # Without an accounts file a twin is a dir whose projects/ is a link into another account's
        by_dir = {v["dir"]: k for k, v in found.items()}
        for k, v in found.items():
            if v["family"] is None:
                target = real(os.path.join(v["dir"], "projects"))
                base = next((i for d, i in by_dir.items() if target == real(os.path.join(d, "projects")) and i != k), None)
                v["family"] = found[base]["family"] if base and found[base]["family"] else k
    for k, v in found.items():
        v.setdefault("label", k)
    return found


def resolve(name, accs=None):
    """The account id for a name the person typed: the id itself, else an account whose label
    matches (case and spaces ignored). Labels are display names only; ids stay the key everywhere
    (config dirs, records, logs), so an old id keeps working. Unknown names come back unchanged."""
    if not name:
        return name
    accs = accounts() if accs is None else accs
    if name in accs:
        return name
    want = "".join(name.split()).lower()
    hits = [k for k, v in accs.items() if "".join(str(v.get("label") or "").split()).lower() == want]
    return hits[0] if len(hits) == 1 else name


def label(ident, accs=None):
    """The display name of an account: its label from the accounts file, else its id."""
    accs = accounts() if accs is None else accs
    return (accs.get(ident) or {}).get("label") or ident


# Claude Code writes procStart as `ps -o lstart=` prints it in the C locale ("Mon Nov 16 ...").
# Under another locale (en_GB prints "Mon 16 Nov ...") the two never match and every session looks
# dead, so every ps call runs in the C locale.
C_ENV = dict(os.environ, LC_ALL="C")


def ps(pid, fields):
    try:
        return subprocess.run(["ps", "-p", str(pid), "-o", fields], capture_output=True, text=True,
                              timeout=5, env=C_ENV).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def resume_running(sid):
    """True when some process runs `claude ... --resume <sid>` (the session already reopened)."""
    try:
        out = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True, timeout=5, env=C_ENV).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any(f"--resume {sid}" in line and "move.py" not in line for line in out.splitlines())


def seat_json(cfg_dir):
    """The account's own settings file: <dir>/.claude.json (or ~/.claude.json for ~/.claude)."""
    inside = Path(cfg_dir, ".claude.json")
    if inside.exists() or real(cfg_dir) != real("~/.claude"):
        return inside
    return HOME / ".claude.json"


def read_seat(cfg_dir):
    try:
        return json.loads(seat_json(cfg_dir).read_text())
    except (OSError, ValueError):
        return {}


def wants_chrome(pid, src_dir):
    """Reopen with --chrome when the old process had it, or the source seat has Chrome on by default."""
    args = ps(pid, "command=")
    if "--no-chrome" in args:
        return False
    return "--chrome" in args or bool(read_seat(src_dir).get("claudeInChromeDefaultEnabled"))


def wants_remote_control(pid):
    """Reopen with --remote-control when the old process was started with it."""
    return any(a == "--remote-control" or a.startswith("--remote-control=") for a in ps(pid, "command=").split())


def clean_name(name):
    """A name that is safe on one shell line: no control characters, no line breaks, at most 200 characters."""
    if not isinstance(name, str):
        return None
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())[:200].strip()
    return name or None


def custom_title(cfg_dir, sid):
    """The last name a person or a flag gave this session (`/rename`, `-n`), from its transcript."""
    title = None
    for path in glob.glob(os.path.join(cfg_dir, "projects", "*", f"{sid}.jsonl")):
        try:
            with open(path, "rb") as f:
                for line in f:
                    if b'"custom-title"' not in line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("type") == "custom-title" and row.get("customTitle"):
                        title = row["customTitle"]
        except OSError:
            continue
    return title


def session_name(rec, cfg_dir):
    """The session's real name, to pass with -n so the reopened session keeps it (Remote Control
    takes its title from -n first). The pid record's name counts only when a person or a flag set it
    (`nameSource` "user"); otherwise the transcript's last custom title. None for a session that only
    ever had an automatic name, so it keeps getting one. A seat-move copy titled "(Branch)" or
    "(Branch N)" whose orca-fleet record carries the name it took over (`copiedFrom`) moves under
    that name."""
    if _BRANCH_TAIL.search(rec.get("name") or ""):
        try:
            with open(os.path.join(os.path.expanduser(RECORDS), os.path.basename(rec.get("sessionId") or "") + ".json")) as f:
                orca = json.load(f)
            if isinstance(orca, dict) and orca.get("copiedFrom") and clean_name(orca.get("name")):
                return clean_name(orca["name"])
        except (OSError, ValueError):
            pass
    if rec.get("nameSource") == "user" and clean_name(rec.get("name")):
        custom = clean_name(custom_title(cfg_dir, rec.get("sessionId") or ""))
        # A sleeping orchestrator's mark lives only in the transcript: keep it across the move
        name = clean_name(rec.get("name"))
        # The sleep mark lives in the transcript title: follow it both ways (asleep, then woken again)
        if custom and custom != name and _SLEEP_TAIL.sub("", custom) == _SLEEP_TAIL.sub("", name):
            return custom
        return name
    return clean_name(custom_title(cfg_dir, rec.get("sessionId") or ""))


RECORDS = "~/.config/orca-strator/records"
# Same patterns as orca-fleet's names.py (orca-move cannot import orca-fleet): keep them in step.
_NAME = re.compile(r"^\s*(?P<base>[^#\u00b7]*?)\s*(?:#\s*(?P<n>\d+)\s*)?(?:\u00b7\s*(?P<label>.*?))?\s*$")
_ORCH = re.compile(r"^Orchestrator\s+(?P<fleet>[a-z][a-z0-9-]*)$")
_SLEEP_TAIL = re.compile(r"(\s*\U0001F4A4)+\s*$")  # orca-fleet's sleep mark at the end of a title
_BRANCH_TAIL = re.compile(r"\s\(Branch(?: \d+)?\)(?:\s*\U0001F4A4)*\s*$")  # Claude Code's title for a copied session


def _record(sid):
    try:
        rec = json.loads(Path(RECORDS, f"{os.path.basename(sid)}.json").expanduser().read_text())
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _role_and_fleet(name):
    m = _NAME.match(_SLEEP_TAIL.sub("", name or ""))  # a sleeping session's mark is not part of its name
    base = (m.group("base") if m else (name or "")).strip()
    first = base.split()[0].lower() if base.split() else ""
    om = _ORCH.match(base)
    return first, (om.group("fleet") if om else None)


def _project_config(cwd):
    """(found, compactTrial dict) for the nearest .claude/orca-strator.json at or above cwd."""
    if not cwd:
        return False, {}
    try:
        p = Path(cwd).expanduser().resolve()
    except (OSError, RuntimeError):
        return False, {}
    for d in [p] + list(p.parents):
        f = d / ".claude" / "orca-strator.json"
        if f.is_file():
            try:
                t = json.loads(f.read_text()).get("compactTrial") or {}
            except (OSError, ValueError, AttributeError):
                t = {}
            return True, (t if isinstance(t, dict) else {})
    return False, {}


def config_trial_window(name, cwd, fleet=None):
    """The `compactTrial` window the project config gives this session name, or None: the Admiral
    when `roles` lists `admiral`, an orchestrator when `roles` lists `orchestrator` or `fleets`
    lists its fleet. Lanes and checkers never. A copy of orca-fleet's `trial_window`."""
    return _config_window(name, _project_config(cwd)[1], fleet)


def _config_window(name, t, fleet=None):
    role, name_fleet = _role_and_fleet(name)
    if role not in ("admiral", "orchestrator"):
        return None
    try:
        window = int(t.get("window") or 0)
    except (TypeError, ValueError):
        return None
    if window <= 0:
        return None
    roles = [r.lower() for r in (t.get("roles") or []) if isinstance(r, str)]
    fleets = [x for x in (t.get("fleets") or []) if isinstance(x, str)]
    if role == "admiral" and "admiral" in roles:
        return window
    if role == "orchestrator" and ("orchestrator" in roles or (fleet or name_fleet) in fleets):
        return window
    return None


def record_autocompact(sid):
    """The window orca-fleet's session record keeps for this session (`trialWindow`), or None."""
    try:
        return int(_record(sid).get("trialWindow") or 0) or None
    except (TypeError, ValueError):
        return None


def trial_autocompact(sid, name=None, cwd=None):
    """The window to resume with, or None. The project config decides whenever one is found, so
    removing `compactTrial` stops the trial on the next move; the record counts only where no
    project config is found. Only the Admiral and orchestrators, never lanes or checkers."""
    rec = _record(sid)
    name = name or rec.get("name")
    cwd = cwd or rec.get("cwd")
    if _role_and_fleet(name)[0] not in ("admiral", "orchestrator"):
        return None
    found, t = _project_config(cwd)
    if found:
        return _config_window(name, t, rec.get("fleet"))
    return record_autocompact(sid)


def resume_body(cwd, tdir, sid, chrome=False, name=None, remote_control=False):
    """The resume script's one line. An optional env file (config `resume_env_file`) is sourced first:
    a shell opened before that file existed lacks its variables, and MCP servers need them.
    `name` goes in as `-n <name>` and as `--remote-control <name>`, so the reopened session keeps its
    title in the terminal, the resume picker and the Remote Control list: with Remote Control on by
    the account setting, `-n` alone left the list showing an automatic host name. Config
    `remote_control_name: false` leaves the name out of the flag (a bare `--remote-control` stays);
    config `remote_control: false` leaves the flag out unless the old process had it."""
    env = "unset CLAUDE_CONFIG_DIR" if tdir == real("~/.claude") else f"export CLAUDE_CONFIG_DIR={shlex.quote(tdir)}"
    pre = ""
    ef = read_config().get("resume_env_file")
    if ef:
        q = shlex.quote(os.path.expanduser(ef))
        pre = f"[ -f {q} ] && {{ set -a; . {q}; set +a; }}; "
    flag = "--chrome " if chrome else ""
    name = clean_name(name)
    if name:
        flag += f"-n {shlex.quote(name)} "
    off = ("false", "no", "off", "0")
    name_rc = str(read_config().get("remote_control_name", "true")).lower() not in off
    # Every resume carries Remote Control unless config `remote_control: false`: a session resumed
    # without the flag (an unnamed one, or one whose old process lacked it) dropped out of the
    # Remote Control list even with the account setting on (9 Dec 2026, two sessions).
    rc_on = remote_control or str(read_config().get("remote_control", "true")).lower() not in off
    if name and rc_on and (remote_control or name_rc):
        flag += f"--remote-control {shlex.quote(name)} "
    elif rc_on:
        flag += "--remote-control "
    ac = trial_autocompact(sid, name, cwd)
    if ac:
        flag += f"--autocompact {ac} "
    # The resume opens on another seat, so Claude Code 2.1.339+ asks "This session belongs to another
    # account". CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG turns the box off and the session keeps its id, name
    # and Remote Control (measured 9 Dec 2026, workf to workg; Mehmet's yes in the Admiral window). Set
    # here so every move gets it even on a seat whose settings lack it; config `account_dialog: true`
    # leaves the box to the person. The autocopy.py wrapper that answered the box (0.4.10 to 0.4.12)
    # is retired in 0.4.13.
    if str(read_config().get("account_dialog", "false")).lower() in off:
        env += " && export CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG=1"
    run = "claude"
    return f"{pre}cd {shlex.quote(cwd)} && {env} && exec {run} {flag}--resume {sid} '/orca-move:after-move'\n"


def alive(pid, proc_start=None):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    if proc_start:
        return " ".join(ps(pid, "lstart=").split()) == " ".join(proc_start.split())
    return True


def this_session(cfg_dir):
    """Walk up from this process to the Claude process that has a pid record in cfg_dir."""
    pid = os.getppid()
    for _ in range(15):
        if pid <= 1:
            break
        rec = Path(cfg_dir, "sessions", f"{pid}.json")
        if rec.exists():
            try:
                return json.loads(rec.read_text())
            except ValueError:
                return None
        try:
            pid = int(ps(pid, "ppid=") or 0)
        except ValueError:
            break
    return None


def first_cwd(cfg_dir, sid, fallback):
    hits = glob.glob(os.path.join(cfg_dir, "projects", "*", f"{sid}.jsonl"))
    if hits:
        try:
            with open(hits[0], encoding="utf-8", errors="replace") as f:
                for _, line in zip(range(200), f):
                    m = re.search(r'"cwd":"((?:[^"\\]|\\.)*)"', line)
                    if m:
                        return json.loads('"' + m.group(1) + '"')
        except OSError:
            pass
    return fallback


def _transcript(cfg_dir, sid):
    hits = glob.glob(os.path.join(cfg_dir, "projects", "*", f"{os.path.basename(sid)}.jsonl"))
    return hits[0] if hits else None


_TOOL_USE = re.compile(r'"type":"tool_use","id":"[^"]*","name":"(mcp__[^"]+)"')
_FORKED = re.compile(r'"forkedFrom":\{"sessionId":"([^"]+)"')


def used_tools(cfg_dir, rec):
    """The MCP tools (`mcp__<server>__<tool>`) a session called, read from its own transcript, every
    parent in its forkedFrom chain (a copied session starts a new file that names its parent), every
    id in its record's formerNames (an account-box copy made before 0.4.13 keeps the original id only
    there), and each of those files' subagent transcripts. None when any of those transcripts cannot
    be found or read: the caller then treats every server as used (fail closed)."""
    sid = (rec or {}).get("sessionId")
    if not sid or not _transcript(cfg_dir, sid):
        return None
    queue = [sid] + [f.get("sessionId") for f in (rec.get("formerNames") or [])
                     if isinstance(f, dict) and f.get("sessionId")]
    seen, names = set(), set()
    while queue:
        s = queue.pop()
        if s in seen:
            continue
        seen.add(s)
        path = _transcript(cfg_dir, s)
        if not path:
            return None
        for f in [path] + sorted(glob.glob(os.path.join(path[:-len(".jsonl")], "subagents", "*.jsonl"))):
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if '"tool_use"' in line:
                            names.update(_TOOL_USE.findall(line))
                        if f == path and '"forkedFrom"' in line:
                            queue += _FORKED.findall(line)
            except OSError:
                return None
    return names


def tool_prefix(server):
    """The prefix Claude Code gives a server's tools: every character outside [A-Za-z0-9_-] becomes _
    ("claude.ai Notion" -> mcp__claude_ai_Notion__)."""
    return "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", server) + "__"


def used(ident):
    """Highest live percent of an account's saved readings, or None when orca-quota has none."""
    try:
        r = json.loads((QUOTA / f"{ident}.json").read_text())
    except (OSError, ValueError):
        return None
    now = time.time() * 1000
    vals = []
    for w in (r.get("windows") or {}).values():
        reset = w.get("resetsAt")
        if reset:
            try:
                from datetime import datetime
                if datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp() * 1000 <= now:
                    vals.append(0)
                    continue
            except ValueError:
                pass
        vals.append(w.get("percent") or 0)
    return max(vals) if vals else None


def mod_loaded(pid, proc_start, cfg_dir):
    """Whether this session's process has the orca-move mod: True, False, or None when unknown.

    Plugins load when a session starts, so a session started before orca-move was installed has
    no mod to run /exit for it. A session started with the plugin from a folder has it too.
    """
    try:
        args = subprocess.run(["ps", "-E", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        args = ""
    if "orca-move" in args:
        return True
    try:
        from datetime import datetime, timezone
        data = json.loads(Path(cfg_dir, "plugins", "installed_plugins.json").read_text())
        stamps = [e.get("installedAt") for k, v in (data.get("plugins") or {}).items() if k.startswith("orca-move@")
                  for e in (v if isinstance(v, list) else [v]) if isinstance(e, dict) and e.get("installedAt")]
        if not stamps or not proc_start:
            return None
        installed = min(datetime.fromisoformat(t.replace("Z", "+00:00")) for t in stamps)
        started = datetime.strptime(" ".join(proc_start.split()), "%a %b %d %H:%M:%S %Y").astimezone(timezone.utc)
        return started > installed
    except (OSError, ValueError):
        return None


def plan(target=None):
    accs = accounts()
    cur_dir = real(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    me = next((k for k, v in accs.items() if v["dir"] == cur_dir), None)
    if not me:
        return {"ok": False, "why": f"This session's config dir {cur_dir} is not a known account."}
    rec = this_session(cur_dir)
    if not rec or not rec.get("sessionId"):
        return {"ok": False, "why": "Could not find this session's pid record (run this from inside a Claude Code session)."}
    fam = accs[me]["family"]
    twins = [k for k, v in accs.items() if v["family"] == fam and k != me]
    if target:
        if target not in accs:
            return {"ok": False, "why": f"Unknown account {target}. Known: {', '.join(accs)}."}
        if target == me:
            return {"ok": False, "why": f"This session already runs as {me}."}
        if target not in twins:
            return {"ok": False, "why": f"{target} is not in {me}'s family ({', '.join([me] + twins)}). A session only moves between twins, which share their transcripts."}
    elif not twins:
        return {"ok": False, "why": f"{me} has no twin account to move to."}
    else:
        target = sorted(twins, key=lambda t: (used(t) is None, used(t) or 0))[0]
    sid = rec["sessionId"]
    tty = session_tty(rec["pid"])
    cwd = first_cwd(cur_dir, sid, rec.get("cwd") or os.getcwd())
    tdir = accs[target]["dir"]
    script = MOVES / f"{sid[:8]}.sh"
    return {
        "ok": True,
        "session": sid,
        "pid": rec["pid"],
        "procStart": rec.get("procStart"),
        "title": rec.get("name"),
        "from": me,
        "to": target,
        "family": [me] + twins,
        "quota": {a: used(a) for a in [me] + twins},
        "tty": tty if tty and tty != "??" else None,
        "terminal": os.environ.get("TERM_PROGRAM") or "",
        "cwd": cwd,
        "script": str(script),
        "line": f"sh ~/{script.relative_to(HOME)}",
        "body": resume_body(cwd, tdir, sid, wants_chrome(rec["pid"], cur_dir), session_name(rec, cur_dir),
                            wants_remote_control(rec["pid"])),
        "note": str(MOVES / f"{sid}.md"),
        "autoExit": mod_loaded(rec["pid"], rec.get("procStart"), cur_dir),
        "fromDir": cur_dir,
        "toDir": tdir,
        "formerNames": rec.get("formerNames") or [],
    }


def osa(script):
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20)


def open_window(script):
    """Opens a NEW Terminal.app window that runs `sh <script>`. True when Terminal took it.

    Typing into the session's old tab failed in practice: tty numbers are reused, so the tab was
    often not found, or a different tab got the line. A new window never hits the wrong session.
    """
    cmd = "sh " + shlex.quote(str(script))
    cmd = cmd.replace("\\", "\\\\").replace('"', '\\"')
    try:
        r = osa(f'tell application "Terminal" to do script "{cmd}"')
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def log(sid, msg):
    MOVES.mkdir(parents=True, exist_ok=True)
    with open(MOVES / f"{sid[:8]}.log", "a") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def fallback(p, why):
    log(p["session"], "paste: " + why)
    subprocess.run(["pbcopy"], input=p["line"], text=True)
    osa(f'display notification "{why} Paste the line on your clipboard in a terminal." with title "orca-move"')


def resumed_pid(sid, tdir):
    """The pid of the live process running this session under tdir, from its pid record, or None."""
    for f in glob.glob(str(Path(tdir, "sessions", "*.json"))):
        try:
            r = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        former = [f.get("sessionId") for f in (r.get("formerNames") or []) if isinstance(f, dict)]
        # A copy made by the account box (answered by hand, or by autocopy.py before 0.4.13) carries the
        # original id only in formerNames
        if (r.get("sessionId") == sid or (former and former[-1] == sid)) and r.get("pid") and alive(r["pid"]):
            return r["pid"]
    return None


def session_tty(pid):
    """The terminal a session's window owns: claude's own tty, or for a session started through
    autocopy.py, before 0.4.13 (whose claude runs on the wrapper's inner pty), the wrapper's. Kept while
    such sessions still run; they move to a plain resume at their next move."""
    parent = ps(pid, "ppid=")
    if parent.isdigit() and "autocopy.py" in ps(int(parent), "command="):
        pid = int(parent)
    return ps(pid, "tty=")


def wait_resumed(sid, tdir, secs):
    end = time.time() + secs
    while True:
        pid = resumed_pid(sid, tdir)
        if pid or time.time() >= end:
            return pid
        time.sleep(1)


SELF_GRACE_S = 45  # after this session's own exit, how long a hand-pasted resume line gets first


def helper(sid):
    p = json.loads((MOVES / f"{sid[:8]}.json").read_text())
    log(sid, f"waiting for pid {p['pid']} to exit")
    end = time.time() + WAIT_EXIT_S
    while alive(p["pid"], p.get("procStart")) and time.time() < end:
        time.sleep(1)
    if alive(p["pid"], p.get("procStart")):
        log(sid, "still running after 30 min, gave up; the exit request is withdrawn")
        (MOVES / f"{sid[:8]}.exit").unlink(missing_ok=True)
        clear_stop_state(sid[:8])
        return
    clear_stop_state(sid[:8])
    log(sid, f"exited; giving a hand-typed resume {SELF_GRACE_S}s first")
    end = time.time() + SELF_GRACE_S
    while time.time() < end:
        if resume_running(sid) or resumed_pid(sid, p["toDir"]):
            log(sid, "already reopened by hand; nothing to open")
            return
        time.sleep(1)
    if not open_window(p["script"]):
        return fallback(p, "Moved out of the old account, but Terminal could not open a window.")
    log(sid, "opened a new window: " + p["line"])
    pid = wait_resumed(sid, p["toDir"], WAIT_START_S)
    if pid:
        log(sid, f"resumed as {p['to']}, pid {pid}")
    else:
        log(sid, f"no pid record for the session in {p['to']} after {WAIT_START_S}s; check the new window")


def go(target, skip_preflight=False):
    p = plan(target)
    if not p["ok"]:
        print(p["why"])
        return 1
    if not skip_preflight:
        me = {"sessionId": p["session"], "formerNames": p.get("formerNames") or []}
        todo, fixed = preflight_checks(p["from"], p["to"], [p["cwd"]], fix=False, health=True, sessions=[me])
        if todo:
            print_preflight(p["from"], p["to"], todo, fixed)
            print("Refused: fix the list above first (`move.py preflight " + p["to"] + " --fix`), "
                  "or move anyway with --skip-preflight.")
            return 1
        for line in fixed:
            if isinstance(line, Warn):
                print(line)
        note_unsigned(Path(p["note"]), p["to"], warned(fixed))
    MOVES.mkdir(parents=True, exist_ok=True)
    Path(p["script"]).write_text("#!/bin/sh\n# orca-move: resume this session in " + p["to"] + "\n" + p["body"], encoding="utf-8")
    (MOVES / f"{p['session'][:8]}.json").write_text(json.dumps(p, indent=2))
    clear_stop_state(p["session"][:8])
    (MOVES / f"{p['session'][:8]}.exit").write_text(p["session"] + "\n")
    subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "_helper", p["session"]],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
    log(p["session"], f"move {p['from']} -> {p['to']} requested")
    if p["autoExit"] is False:
        print(f"Ready: {p['from']} -> {p['to']}. This session started before orca-move was installed, so it cannot")
        print("exit by itself: type /exit when this turn ends.")
    else:
        print(f"Ready: {p['from']} -> {p['to']}. The session exits when this turn ends, if the prompt box is empty")
        print("and no message starts a new turn first. If other sessions keep messaging it, type /exit when they pause.")
    print(f"{SELF_GRACE_S}s after the exit a new Terminal window reopens it as {p['to']}, unless you already ran: {p['line']}")
    return 0


# ---------------------------------------------------------------- preflight
# A seat that never ran these sessions lacks what they had on the old seat: user-scope MCP servers,
# trust for the project folder, Chrome turned on, and logins to online MCP servers. Sessions moved
# there arrive without those tools. preflight lists every gap, copies the plain settings with --fix
# (never login tokens: online MCP logins live in the Keychain per seat, and copying rotating refresh
# tokens would log the seats out of each other), and names each server that needs a sign-in.

CHROME_KEYS = ("claudeInChromeDefaultEnabled", "hasCompletedClaudeInChromeOnboarding",
               "chromeExtension", "cachedChromeExtensionInstalled")
PROJECT_KEYS = ("hasTrustDialogAccepted", "enabledMcpjsonServers", "disabledMcpjsonServers")
SEATS_SEEN = HOME / ".config/orca-strator/seats-seen"


def write_seat(cfg_dir, change):
    """Re-reads the seat file, applies change(data) and writes it back atomically. Claude Code
    rewrites this file itself, so the read is kept as close to the write as possible."""
    path = seat_json(cfg_dir)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    change(data)
    # The file can hold MCP server keys: the copy is created owner-only and keeps the original's mode.
    tmp = path.with_name(path.name + ".orca-move.tmp")
    mode = path.stat().st_mode & 0o777
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(data, indent=2))
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    return True


def mcp_health(tdir, cwd):
    """{server: state} from `claude mcp list` run as the target seat in cwd; None when it cannot run
    or exits non-zero (a config error exits 1 with nothing on stdout, which must not read as "no
    servers"). The state is "ok", "auth" (needs a sign-in) or "failed"."""
    env = dict(C_ENV)
    if tdir == real("~/.claude"):
        env.pop("CLAUDE_CONFIG_DIR", None)
    else:
        env["CLAUDE_CONFIG_DIR"] = tdir
    try:
        r = subprocess.run(["claude", "mcp", "list"], capture_output=True, text=True, timeout=120,
                           env=env, cwd=cwd if os.path.isdir(cwd) else None)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    out = r.stdout
    states = {}
    for line in out.splitlines():
        m = re.match(r"^([^\s:][^:]*?):\s.*\s-\s(.*)$", line.strip())
        if not m:
            continue
        name, tail = m.group(1).strip(), m.group(2).lower()
        states[name] = "auth" if "auth" in tail else "ok" if ("connected" in tail or "✓" in tail) else "failed"
    return states


def trusted_at(projects, cwd):
    """The folder whose trust covers cwd on a seat: cwd itself or its nearest trusted ancestor. That is
    what Claude Code does (measured on 2.1.346 in a seeded temp config dir: a subfolder of a trusted
    folder opens without the trust dialog, inside a git repository or not; with nothing trusted the
    dialog shows). Ancestors are whole path parts (/a/b never covers /a/b-x). For a folder inside home
    the walk stops below home: home and the folders above it never count (not measured, so the
    stricter rule). None when nothing covers it."""
    home = os.path.normpath(str(HOME))
    p = os.path.normpath(cwd)
    inside_home = p.startswith(home + os.sep)
    while True:
        if p == home and inside_home:
            return None
        if p != home and (projects.get(p) or {}).get("hasTrustDialogAccepted"):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent


class Warn(str):
    """A preflight line that does not block the move: servers the target cannot use yet that the moving
    sessions never called. `names` lists them for the move note."""
    def __new__(cls, text, names):
        o = super().__new__(cls, text)
        o.names = sorted(names)
        return o


def warned(lines):
    return sorted({n for line in lines if isinstance(line, Warn) for n in line.names})


def note_unsigned(note, target, names):
    """Writes the servers preflight let through into the move note's `## MCP servers` section, so
    after-move checks them on arrival and tells the person."""
    if not names:
        return
    line = (f"not working on {target} at the move (this session never called them; sign in with /mcp "
            f"there when one is needed): {', '.join(names)}\n")
    text = note.read_text() if note.exists() else ""
    if line in text:
        return
    if "## MCP servers\n" in text:
        text = text.replace("## MCP servers\n", "## MCP servers\n" + line, 1)
    else:
        text = text.rstrip("\n") + ("\n\n" if text else "") + "## MCP servers\n" + line
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(text)


def setup_line(tdir):
    if tdir == real("~/.claude"):
        return "env -u CLAUDE_CONFIG_DIR command claude"
    return f"CLAUDE_CONFIG_DIR={shlex.quote(tdir)} command claude"


def preflight_checks(src, target, cwds, fix=False, health=True, sessions=None):
    """Returns (todo, fixed): lines the person still has to act on, and lines --fix took care of
    (plus "note: " and "warn: " lines; a warn line is a Warn, carrying the server names). sessions:
    the pid records of the sessions moving. An MCP server the target cannot use blocks only when one
    of them called it (or config `mcp_always_needed` lists it); else it is a warn line. Without
    sessions, or when a transcript cannot be found, every such server blocks."""
    accs = accounts()
    sdir, tdir = accs[src]["dir"], accs[target]["dir"]
    s, t = read_seat(sdir), read_seat(tdir)
    todo, fixed = [], []
    if not t.get("oauthAccount"):
        todo.append(f"{target} is not logged in: open a terminal window, run `{setup_line(tdir)}` and /login.")
    # user-scope MCP servers: copy missing entries (their settings, never a login)
    missing = {k: v for k, v in (s.get("mcpServers") or {}).items() if k not in (t.get("mcpServers") or {})}
    if missing:
        if fix and write_seat(tdir, lambda d: d.setdefault("mcpServers", {}).update(missing)):
            fixed.append(f"copied user MCP server settings from {src}: {', '.join(sorted(missing))}")
        else:
            todo.append(f"{target} lacks user MCP servers {src} has: {', '.join(sorted(missing))} (--fix copies them)")
    # project trust and .mcp.json approvals, per project folder of the sessions moving
    sp, tp = s.get("projects") or {}, t.get("projects") or {}
    for cwd in sorted(set(cwds)):
        want = {k: sp.get(cwd, {}).get(k) for k in PROJECT_KEYS if sp.get(cwd, {}).get(k) not in (None, [], False)}
        have = tp.get(cwd, {})
        gap = {k: v for k, v in want.items() if have.get(k) in (None, [], False)}
        covered = trusted_at(tp, cwd)
        if covered:  # a trusted parent folder on the target covers it, as Claude Code does
            gap.pop("hasTrustDialogAccepted", None)
        if gap:
            if fix and write_seat(tdir, lambda d, c=cwd, g=gap: d.setdefault("projects", {}).setdefault(c, {}).update(g)):
                fixed.append(f"copied project settings for {cwd}: {', '.join(sorted(gap))}")
            else:
                todo.append(f"{cwd} on {target} lacks {', '.join(sorted(gap))} (--fix copies them from {src})")
        if covered or "hasTrustDialogAccepted" in gap:
            continue
        via = trusted_at(sp, cwd)  # trusted on the source only through a parent folder: copy that one
        if not via:
            todo.append(f"{cwd} is not trusted on {target} (nor on {src}): open `{setup_line(tdir)}` there once and accept.")
        elif fix and write_seat(tdir, lambda d, c=via: d.setdefault("projects", {}).setdefault(c, {}).update(
                {"hasTrustDialogAccepted": True})):
            fixed.append(f"copied project settings for {via}: hasTrustDialogAccepted (covers {cwd})")
        else:
            todo.append(f"{via} (which covers {cwd}) is not trusted on {target} (--fix copies it from {src})")
    # Chrome: copy the source's keys when Chrome is on there
    if s.get("claudeInChromeDefaultEnabled"):
        gap = {k: s[k] for k in CHROME_KEYS if k in s and t.get(k) != s[k]}
        if gap:
            if fix and write_seat(tdir, lambda d: d.update(gap)):
                fixed.append(f"copied Chrome settings from {src}: {', '.join(sorted(gap))}")
            else:
                todo.append(f"Chrome is on in {src} but not set up in {target} (--fix copies {', '.join(sorted(gap))})")
    # online MCP logins: one sign-in per seat, by the person. Only servers that work on the source
    # count: a connector nobody signed in to anywhere is not a gap the move makes.
    if health and t.get("oauthAccount"):
        auth, bad, where, absent, extra = set(), set(), {}, set(), set()
        for cwd in sorted(set(cwds)) or [str(HOME)]:
            states = mcp_health(tdir, cwd)
            if states is None:
                todo.append(f"could not run `claude mcp list` as {target}; check its MCP servers by hand.")
                break
            before = mcp_health(sdir, cwd)
            if before is None:  # without the source's list nothing can be ruled out: refuse
                todo.append(f"could not run `claude mcp list` as {src}, so which servers work there is "
                            "unknown; run preflight again, or check the MCP servers by hand.")
                break
            # Only a server that works on the source is a gap the move makes. One the source does
            # not list at all (an account connector nobody signed in to there) goes on the note line.
            for name, state in states.items():
                if state == "ok" or before.get(name) != "ok":
                    continue
                (auth if state == "auth" else bad).add(name)
                where.setdefault(name, cwd)
            # Both ways: a server working on the source that the target does not list at all (an
            # account connector such as "claude.ai Gmail" is added per account, not per folder)
            for name, state in before.items():
                if state == "ok" and name not in states:
                    absent.add(name)
            extra.update(n for n in states if n not in before)
        # Block only on what the moving sessions called; the rest is a warn line and goes in the note
        used_set = None
        if sessions:
            used_set = set()
            for r in sessions:
                got = used_tools(sdir, r)
                if got is None:
                    used_set = None
                    break
                used_set |= got
        always = {n.strip() for n in (read_config().get("mcp_always_needed") or "").split(",") if n.strip()}

        def needed(name):
            return used_set is None or name in always or any(u.startswith(tool_prefix(name)) for u in used_set)
        unused = sorted(n for n in auth | bad | absent if not needed(n))
        auth, bad, absent = ({n for n in g if needed(n)} for g in (auth, bad, absent))
        if auth:
            cwd = where[sorted(auth)[0]]
            todo.append(f"sign in once on {target}: {', '.join(sorted(auth))}. Open a window, "
                        f"`cd {shlex.quote(cwd)} && {setup_line(tdir)}`, then /mcp and authenticate each.")
        if bad:
            todo.append(f"failing on {target} but working on {src}: {', '.join(sorted(bad))} "
                        "(a key missing from the environment?)")
        if absent:
            todo.append(f"missing on {target}, working on {src}: {', '.join(sorted(absent))} (an account "
                        f"connector is added in that account's own settings; a local server is copied by --fix "
                        f"or added with `claude mcp add` as {target})")
        if extra:
            fixed.append(f"note: {target} has servers {src} does not: {', '.join(sorted(extra))}")
        if unused:
            fixed.append(Warn(f"warn: {target} cannot use {', '.join(unused)} yet (sign-in needed, failing or "
                              f"missing there), but the moving session never called {'it' if len(unused) == 1 else 'them'}: "
                              "not a blocker. The move note lists them and after-move reports them on arrival; "
                              f"sign in with /mcp on {target} when one is needed.", unused))
    # a seat moved to for the first time: run the person's own hook (config `after_new_seat`)
    seen = SEATS_SEEN.read_text().split() if SEATS_SEEN.exists() else []
    hook = read_config().get("after_new_seat")
    if target not in seen:
        ok = True
        if hook and not fix:
            ok = False
            todo.append(f"{target} is a new seat: --fix runs after_new_seat (`{hook}`)")
        elif hook:
            r = subprocess.run(["sh", "-c", hook], capture_output=True, text=True, timeout=60)
            ok = r.returncode == 0
            (fixed if ok else todo).append(
                f"after_new_seat for {target}: " + ("ran" if ok else f"failed ({r.stderr.strip()[:120]})"))
        if fix and ok:
            SEATS_SEEN.parent.mkdir(parents=True, exist_ok=True)
            SEATS_SEEN.write_text("\n".join(seen + [target]) + "\n")
    return todo, fixed


def print_preflight(src, target, todo, fixed):
    print(f"preflight {src} -> {target}: " + ("clean" if not todo else f"{len(todo)} to do"))
    for line in fixed:
        print(line if line.startswith(("note: ", "warn: ")) else "fixed: " + line)
    for i, line in enumerate(todo, 1):
        print(f"{i}. {line}")


def preflight(target, account=None, fix=False, all_sessions=False):
    """Run from inside a session on the source seat, it checks that session only (what `go` checks).
    With all_sessions, or from outside (a terminal, or --account naming a seat this caller does not
    run on), it checks every live session of the source seat (what `move-all` checks)."""
    accs = accounts()
    cur_dir = real(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    src = account or next((k for k, v in accs.items() if v["dir"] == cur_dir), None)
    if not src or src not in accs or target not in accs:
        print(f"Unknown account {target if src in accs else src or cur_dir}. Known: {', '.join(accs)}.")
        return 2
    src_dir = accs[src]["dir"]
    me = this_session(src_dir) if src_dir == cur_dir and not all_sessions else None
    recs = [me] if me and me.get("sessionId") else live_records(src_dir)
    cwds = [first_cwd(src_dir, r["sessionId"], r.get("cwd") or str(HOME)) for r in recs]
    todo, fixed = preflight_checks(src, target, cwds, fix=fix, sessions=recs)
    print("checking " + ("this session only (--all checks every live session of " + src + ")" if me
                         else f"every live session of {src} ({len(recs)})"))
    print_preflight(src, target, todo, fixed)
    return 0 if not todo else 1


# ---------------------------------------------------------------- move-all
# Moves every live session of an account from outside, without asking each one to run `go`.
# It ends each Claude process itself (SIGTERM) and types the resume line into the session's own
# Terminal tab, so it also works for sessions that are out of quota and can no longer take a turn.
# It ends other sessions' processes: run only after the person said to move (or a standing rule allows it).

REPORTING = HOME / ".config/orca-strator/reporting"
TERM_WAIT_S = 30  # how long a session gets to exit after SIGTERM


def limited(ident):
    """True when orca-quota's reading says the account is out: a window at 100% or more whose reset
    is still ahead (or has no reset time)."""
    try:
        r = json.loads((QUOTA / f"{ident}.json").read_text())
    except (OSError, ValueError):
        return False
    from datetime import datetime
    for w in (r.get("windows") or {}).values():
        if (w.get("percent") or 0) < 100:
            continue
        reset = w.get("resetsAt")
        if not reset:
            return True
        try:
            if datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp() > time.time():
                return True
        except ValueError:
            return True
    return False


def decide(rec, at_limit, force=False):
    """What move-all does with one session record: ("move", why) now, ("wait", why) for a busy one,
    or ("skip", why). A session waiting on a question moves: its move note tells it to ask the same
    question again on arrival, so it shows as waiting again. One waiting on a permission prompt is
    not ended unless forced, because the tool call it guards would have to be redone."""
    st = rec.get("status") or "unknown"
    wf = (rec.get("waitingFor") or "").strip()
    if st == "idle":
        return "move", "idle"
    if st == "waiting":
        if "limit" in wf.lower():
            return "move", "waiting at the usage limit"
        if "dialog" not in wf.lower():
            return "move", f"waiting ({wf or 'a question'}), asks again on arrival"
        if force:
            return "move", f"waiting ({wf}), forced"
        return "skip", f"waiting ({wf}), not ended without --force"
    if st == "shell":
        # Idle at the prompt but with a background command still running (a CI watch, say).
        # Moving ends that command; the move note tells the session to start it again.
        if at_limit:
            return "move", "background command running, account at its limit"
        return "wait", "running a background command (moving ends it)"
    return "wait", st


def live_records(cfg_dir):
    out = []
    for f in sorted(glob.glob(os.path.join(cfg_dir, "sessions", "*.json"))):
        try:
            r = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(r, dict) or not r.get("sessionId") or not r.get("pid"):
            continue
        if r.get("kind") not in (None, "interactive"):
            continue
        if alive(r["pid"], r.get("procStart")):
            out.append(r)
    return out


def reread(cfg_dir, rec):
    try:
        r = json.loads(Path(cfg_dir, "sessions", f"{rec['pid']}.json").read_text())
        return r if r.get("sessionId") == rec["sessionId"] else rec
    except (OSError, ValueError):
        return rec


def transcript_events(cfg_dir, sid, since_ms, now=None):
    """Tool calls this process made, read from its transcript (entries at or after since_ms, the
    process start): ([crons still scheduled], [addresses it sent messages to]). A cron is
    {"id", "cron", "prompt", "recurring"}. Session crons live only in memory, but every CronCreate
    and CronDelete is in the transcript, so a move from outside can list them."""
    hits = glob.glob(os.path.join(cfg_dir, "projects", "*", f"{sid}.jsonl"))
    if not hits:
        return None, []
    from datetime import datetime
    calls, crons, gone, sent = {}, {}, set(), []
    try:
        with open(hits[0], encoding="utf-8", errors="replace") as f:
            for line in f:
                if "Cron" not in line and "SendMessage" not in line and "job " not in line and "task " not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                try:
                    at = datetime.fromisoformat(str(d.get("timestamp")).replace("Z", "+00:00")).timestamp() * 1000
                except ValueError:
                    at = 0
                if since_ms and at < since_ms:
                    continue
                content = (d.get("message") or {}).get("content")
                for c in content if isinstance(content, list) else []:
                    if c.get("type") == "tool_use" and c.get("name") in ("CronCreate", "CronDelete", "SendMessage"):
                        calls[c.get("id")] = (c["name"], c.get("input") or {})
                        if c["name"] == "CronDelete":
                            gone.add(str((c.get("input") or {}).get("id")))
                        if c["name"] == "SendMessage":
                            to = str((c.get("input") or {}).get("to") or "")
                            if to.startswith("uds:") and to not in sent:
                                sent.append(to)
                    elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
                        name, inp = calls[c["tool_use_id"]]
                        if name != "CronCreate":
                            continue
                        text = json.dumps(c.get("content"))
                        # recurring: "Scheduled recurring job <id>"; one-shot: "Scheduled one-shot task <id>"
                        m = re.search(r"(?:job|task) ([0-9a-f]{6,})", text)
                        if m:
                            crons[m.group(1)] = {"id": m.group(1), "cron": inp.get("cron"), "prompt": inp.get("prompt"),
                                                 "recurring": inp.get("recurring", True), "at": at}
    except OSError:
        return None, []
    return [c for k, c in crons.items() if k not in gone and not fired(c, now)], sent


def fired(c, now=None):
    """A one-shot whose time has passed fired and deleted itself (no CronDelete is written). Its
    run is the first time the pinned minute, hour, day and month come round after it was created
    (so a January date set in December is next year), judged in local time like the cron itself."""
    if c.get("recurring", True):
        return False
    parts = str(c.get("cron") or "").split()
    if len(parts) != 5 or not all(p.isdigit() for p in parts[:4]):
        return False
    from datetime import datetime
    now = now or datetime.now()
    made = datetime.fromtimestamp(c["at"] / 1000) if c.get("at") else now
    try:
        run = datetime(made.year, int(parts[3]), int(parts[2]), int(parts[1]), int(parts[0]))
        if run < made.replace(second=0, microsecond=0):
            run = run.replace(year=made.year + 1)
    except ValueError:
        return False
    return run <= now


def cron_lines(crons):
    return "".join(f"- `{c['cron']}`, {'recurring' if c['recurring'] else 'once'}, prompt: {c['prompt']}\n"
                   for c in crons)


def reporting_of(sid):
    try:
        return json.loads((REPORTING / f"{sid}.json").read_text())
    except (OSError, ValueError):
        return {}


def note_text(rec, src, target, src_dir=None):
    sid = rec["sessionId"]
    title = rec.get("name") or sid
    rep = reporting_of(sid)
    crons, sent = transcript_events(src_dir, sid, rec.get("startedAt")) if src_dir else (None, [])
    line = rep.get("kind") or "unknown"
    if rep.get("name"):
        line += f": {rep['name']}"
    if rep.get("address"):
        line += f" ({rep['address']}, check with peers, it may have moved too)"
    msg = f"\"{title} moved to {target}. New address: <this session's uds address>\""
    tell = [f"- {rep['name']} ({rep.get('address') or 'address from peers'}): {msg}"] if rep.get("name") else []
    # Everyone this process sent a message to: they would keep writing to the dead address
    tell += [f"- {a} (check with peers, it may have moved too): {msg}" for a in sent if a != rep.get("address")]
    if crons is None:
        cron_text = ("unknown: move-all could not read this session's transcript. "
                     "Rebuild them from the project's .claude/orca-strator.json by role (see after-move).\n")
    else:
        cron_text = (cron_lines(crons) or "none\n") + \
            "(read from the transcript by move-all: every CronCreate since this process started, minus CronDelete)\n"
    return (f"# Move note: {title}, {src} -> {target}, {time.strftime('%d %b %Y %H:%M')} (move-all)\n\n"
            "## Crons\n" + cron_text + "\n"
            "## Background work\n"
            "unknown: anything that ran in the background ended with the old process. "
            "Look at the end of the transcript and start again what is still needed.\n\n"
            f"## Reports to\n{line}\n\n"
            f"## Fleet\n{rep.get('fleet') or 'none recorded'}\n\n"
            f"## Tell after the move\n{chr(10).join(tell) or 'none known'}\n\n"
            "## Waiting on\nwhatever the transcript says this session was doing.\n\n"
            "## Saved before the move\n" + saved_text(sid))


def saved_text(sid):
    """What the session's own notes hold at the move: its state file (from its orca-fleet record),
    the file's last commit and whether it has changes that were never committed. move-all cannot ask
    the session to save, so after-move reads this to know what to rebuild from the transcript."""
    try:
        with open(os.path.join(os.path.expanduser(RECORDS), os.path.basename(sid) + ".json")) as f:
            path = (json.load(f) or {}).get("stateFile")
    except (OSError, ValueError, AttributeError):
        path = None
    if not path or not os.path.isfile(path):
        return "no state file recorded: rebuild open asks, waited yeses, work in flight, unconfirmed sends, locks and background waits from the transcript.\n"
    folder = os.path.dirname(path)
    def git(*a):
        """(return code, stdout); (None, "") when git could not run. No optional locks: many
        sessions commit to the same checkout, and a status must not hold their index lock."""
        try:
            r = subprocess.run(["git", "--no-optional-locks", "-C", folder, *a], capture_output=True, text=True, timeout=5)
            return r.returncode, r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None, ""
    inside = git("rev-parse", "--is-inside-work-tree")
    tracked = git("ls-files", "--error-unmatch", "--", path)
    status = git("status", "--porcelain", "--", path)
    log = git("log", "-1", "--format=%h %cI", "--", path)
    last = log[1] if log[0] == 0 and log[1] else "never committed"
    if inside != (0, "true") or tracked[0] != 0 or status[0] != 0:
        state = "UNKNOWN, treat as UNCOMMITTED CHANGES (not in a git repository, untracked, ignored, or git did not answer): read the whole file, then the end of the transcript, before acting.\n"
    elif status[1]:
        state = "UNCOMMITTED CHANGES at the move: read the whole file, then the end of the transcript, before acting; commit it.\n"
    else:
        state = "no uncommitted changes at the move.\n"
    return (f"state file: {path}\nlast commit: {last}\n" + state
            + "locks and claims: check the fleet's lock list for any this session held.\n")


def expected_servers(src_dir, cwd):
    """The MCP servers a session in cwd had on the source seat: user scope, local scope, and the
    project's .mcp.json servers that were approved. Plugin servers are not listed (they come with
    the plugin on every seat)."""
    s = read_seat(src_dir)
    names = set((s.get("mcpServers") or {}).keys())
    proj = (s.get("projects") or {}).get(cwd, {})
    names |= set((proj.get("mcpServers") or {}).keys())
    try:
        shared = set((json.loads(Path(cwd, ".mcp.json").read_text()).get("mcpServers") or {}).keys())
    except (OSError, ValueError):
        shared = set()
    enabled = set(proj.get("enabledMcpjsonServers") or [])
    names |= {n for n in shared if n in enabled and n not in set(proj.get("disabledMcpjsonServers") or [])}
    return sorted(names)


REASK = ("\n## Re-ask on arrival\nThis session was WAITING on the person when it was moved ({why}). The move "
         "closed its question box. As soon as after-move is done, ask the same open question again with "
         "AskUserQuestion: the same question, options and previews (they are at the end of the transcript), "
         "so it shows as waiting again.\n")
REDO = ("\n## Re-ask on arrival\nThis session was waiting on a permission prompt when it was moved ({why}). "
        "The move closed it. As soon as after-move is done, run the same step again so the prompt shows again.\n")


def add_sections(note, rec, src_dir, cwd):
    """Appends what a move from outside knows and the session cannot rebuild alone: the MCP servers
    it had, and, for a waiting session, the question to ask again."""
    text = note.read_text()
    extra = ""
    if "## MCP servers" not in text:
        names = expected_servers(src_dir, cwd)
        extra += "\n## MCP servers\n" + (", ".join(names) if names else "none known") + "\n"
    if rec.get("status") == "waiting" and "## Re-ask on arrival" not in text:
        wf = (rec.get("waitingFor") or "").strip()
        if "limit" not in wf.lower():
            extra += (REDO if "dialog" in wf.lower() else REASK).format(why=wf or "a question")
    if extra:
        note.write_text(text.rstrip("\n") + "\n" + extra)


def send_term(pid):
    try:
        os.kill(pid, 15)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def prepare(rec, src, target, accs, unsigned=()):
    """Writes the resume script, the move record and the move note for one session. Returns the record."""
    sid = rec["sessionId"]
    src_dir, tdir = accs[src]["dir"], accs[target]["dir"]
    cwd = first_cwd(src_dir, sid, rec.get("cwd") or str(HOME))
    script = MOVES / f"{sid[:8]}.sh"
    tty = session_tty(rec["pid"])
    p = {"ok": True, "session": sid, "pid": rec["pid"], "procStart": rec.get("procStart"), "title": rec.get("name"),
         "from": src, "to": target, "toDir": tdir, "tty": tty if tty and tty != "??" else None,
         "terminal": "", "cwd": cwd, "script": str(script), "via": "move-all",
         "line": f"sh ~/{script.relative_to(HOME)}" if str(script).startswith(str(HOME)) else f"sh {script}",
         "body": resume_body(cwd, tdir, sid, wants_chrome(rec["pid"], src_dir), session_name(rec, src_dir),
                          wants_remote_control(rec["pid"])),
         "note": str(MOVES / f"{sid}.md")}
    MOVES.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/sh\n# orca-move: resume this session in " + target + "\n" + p["body"], encoding="utf-8")
    (MOVES / f"{sid[:8]}.json").write_text(json.dumps(p, indent=2))
    note = Path(p["note"])
    if not note.exists():  # a note the session wrote itself (switch) is better than ours
        note.write_text(note_text(rec, src, target, src_dir))
    add_sections(note, rec, src_dir, cwd)
    note_unsigned(note, target, list(unsigned))
    return p


def end_and_resume(p):
    """SIGTERM, wait for the exit, then open a new Terminal window that runs the resume script.
    Returns (moved, message)."""
    pid = p["pid"]
    send_term(pid)
    end = time.time() + TERM_WAIT_S
    while alive(pid, p.get("procStart")) and time.time() < end:
        time.sleep(1)
    if alive(pid, p.get("procStart")):
        return False, f"still running {TERM_WAIT_S}s after SIGTERM; paste later: {p['line']}"
    log(p["session"], f"ended by move-all ({p['from']} -> {p['to']})")
    if open_window(p["script"]):
        log(p["session"], "opened a new window: " + p["line"])
        return True, "ended, reopening in a new window"
    return True, f"ended, but Terminal could not open a window; paste in any terminal: {p['line']}"


def move_all(target, account=None, wait=60, force=False, dry=False, assume_limited=False, skip_preflight=False):
    accs = accounts()
    cur_dir = real(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    src = account or next((k for k, v in accs.items() if v["dir"] == cur_dir), None)
    if not src or src not in accs:
        print(f"Unknown source account {src or cur_dir}. Known: {', '.join(accs)}. Name it with --account.")
        return 1
    if target not in accs:
        print(f"Unknown account {target}. Known: {', '.join(accs)}.")
        return 1
    if target == src:
        print(f"Sessions of {src} already run as {src}.")
        return 1
    if accs[target]["family"] != accs[src]["family"]:
        print(f"{target} is not a twin of {src}: sessions only move between twins, which share their transcripts.")
        return 1
    src_dir = accs[src]["dir"]
    me = this_session(src_dir) if cur_dir == src_dir else None
    me_sid = me.get("sessionId") if me else None
    at_limit = assume_limited or limited(src)
    recs = [r for r in live_records(src_dir) if r["sessionId"] != me_sid]
    unsigned = []
    if not skip_preflight:
        moving = recs + ([me] if me_sid else [])
        cwds = [first_cwd(src_dir, r["sessionId"], r.get("cwd") or str(HOME)) for r in moving]
        todo, fixed = preflight_checks(src, target, cwds, fix=False, health=True, sessions=moving)
        print_preflight(src, target, todo, [line for line in fixed if isinstance(line, Warn)])
        unsigned = warned(fixed)
        if todo and not dry:
            print(f"Refused: fix the list above first (`move.py preflight {target} --account {src} --all --fix`), "
                  "or move anyway with --skip-preflight.")
            return 1
    verb = "would move" if dry else "moved"
    print(f"move-all {src} -> {target}: {len(recs) + (1 if me_sid else 0)} live session(s)"
          + (", account at its limit" if at_limit else "") + (" (dry run, nothing changes)" if dry else ""))
    counts = {"moved": 0, "skipped": 0}
    opened = []

    def act(rec, why):
        title = rec.get("name") or rec["sessionId"][:8]
        if dry:
            print(f"{verb} {title}: {why}")
            counts["moved"] += 1
            return
        ok, msg = end_and_resume(prepare(rec, src, target, accs, unsigned))
        print(f"{'moved' if ok else 'skipped'} {title}: {msg}")
        if ok and "new window" in msg:
            opened.append(rec)
        counts["moved" if ok else "skipped"] += 1

    waiting = []
    for r in recs:
        what, why = decide(r, at_limit, force)
        if what == "move":
            act(r, why)
        elif what == "skip":
            print(f"skipped {r.get('name') or r['sessionId'][:8]}: {why}")
            counts["skipped"] += 1
        else:
            waiting.append(r)
    end = time.time() + (0 if dry else wait)
    while waiting:
        still = []
        for r in waiting:
            r2 = reread(src_dir, r)
            if not alive(r2["pid"], r2.get("procStart")):
                print(f"skipped {r2.get('name') or r2['sessionId'][:8]}: it ended by itself")
                counts["skipped"] += 1
                continue
            what, why = decide(r2, at_limit, force)
            if what == "move":
                act(r2, why)
            elif what == "skip":
                print(f"skipped {r2.get('name') or r2['sessionId'][:8]}: {why}")
                counts["skipped"] += 1
            else:
                still.append(r2)
        waiting = still
        if not waiting:
            break
        if time.time() >= end:
            for r in waiting:
                title = r.get("name") or r["sessionId"][:8]
                if force:
                    act(r, f"still {decide(r, at_limit)[1]} after {wait}s, forced")
                else:
                    print(f"skipped {title}: still {decide(r, at_limit)[1]} after {wait}s (rerun later, or --force)")
                    counts["skipped"] += 1
            break
        time.sleep(1)
    if opened:
        # Each new window needs a few seconds to start Claude; check them together, not one by one.
        end = time.time() + 60
        left = list(opened)
        while left and time.time() < end:
            left = [r for r in left if not resumed_pid(r["sessionId"], accs[target]["dir"])]
            if left:
                time.sleep(2)
        for r in opened:
            title = r.get("name") or r["sessionId"][:8]
            print(f"{'NOT SEEN on ' + target + ' after 60s, check its window' if r in left else 'running on ' + target}: {title}")
    if me_sid:
        if dry:
            print(f"{verb} this session last: it exits after this turn and reopens in a new window")
            counts["moved"] += 1
        else:
            print("this session moves last, through `go`:")
            note = MOVES / f"{me_sid}.md"
            if not note.exists():
                MOVES.mkdir(parents=True, exist_ok=True)
                note.write_text(note_text(me, src, target, src_dir))
            add_sections(note, me, src_dir, first_cwd(src_dir, me_sid, me.get("cwd") or str(HOME)))
            note_unsigned(note, target, unsigned)
            go(target, skip_preflight=True)
            counts["moved"] += 1
    print(f"done: {counts['moved']} {verb}, {counts['skipped']} skipped.")
    return 0


def cancel():
    """Withdraws this session's pending move: stops its helper and removes the exit request."""
    cur_dir = real(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    rec = this_session(cur_dir)
    if not rec or not rec.get("sessionId"):
        print("Could not find this session's pid record.")
        return 1
    sid = rec["sessionId"]
    short = sid[:8]
    if not (MOVES / f"{short}.exit").exists() and not (MOVES / f"{short}.json").exists():
        print("No move is pending for this session.")
        return 0
    subprocess.run(["pkill", "-f", f"move.py _helper {sid}"], capture_output=True)
    for ext in (".exit", ".sh", ".json", ".stopblocks", ".bg", ".rc"):
        (MOVES / f"{short}{ext}").unlink(missing_ok=True)
    note = MOVES / f"{sid}.md"
    if note.exists():
        note.rename(MOVES / f"{sid}.cancelled.md")
    log(sid, "cancelled")
    print("Move cancelled: the helper is stopped and the exit request withdrawn. This session stays where it is.")
    return 0


def status():
    for f in sorted(MOVES.glob("*.log")):
        lines = f.read_text().splitlines()
        print(f"{f.stem}: {lines[-1] if lines else ''}")
    return 0


_BRANCH = re.compile(r"\s\(Branch(?: \d+)?\)(?:\s*\U0001F4A4)*\s*$")  # a "Copy to <account>" title


def kept_name(rec, cfg_dir):
    """The name a resumed session should carry. A copy made by "Copy to <account> and continue"
    gets a "(Branch N)" title: its real name is the orca-fleet record's (the copy's own, adopted,
    or the one it was copied from), else the original's last custom title."""
    name = clean_name(rec.get("name"))
    if name and not _BRANCH.search(name) and rec.get("nameSource") == "user":
        return session_name(rec, cfg_dir)
    sid = rec.get("sessionId") or ""
    former = [f.get("sessionId") for f in (rec.get("formerNames") or []) if isinstance(f, dict) and f.get("sessionId")]
    for cand in [sid] + former[::-1]:
        n = clean_name(_record(cand).get("name"))
        if n and not _BRANCH.search(n):  # an older orca-fleet recorded the copy under its Branch title
            return n
    for cand in former[::-1]:
        n = clean_name(custom_title(cfg_dir, cand))
        if n and not _BRANCH.search(n):
            return n
    return None if (name and _BRANCH.search(name)) else session_name(rec, cfg_dir)


def relink(cfg_dir=None):
    """G8 (9 Dec 2026): a session resumed through the account-copy box comes back with no Remote
    Control link (no bridgeSessionId) and a "(Branch N)" name. Ask the orca-move mod to run
    `/rename <name>` and `/remote-control <name>` in this session (no prompt either way): it reads
    moves/<id8>.rc after this turn. Prints what it asked, or that nothing is needed."""
    cfg_dir = real(cfg_dir or os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
    rec = this_session(cfg_dir)
    if not rec or not rec.get("sessionId"):
        print("Could not find this session's pid record: run this from inside a Claude Code session.")
        return 1
    name = kept_name(rec, cfg_dir)
    cur = clean_name(rec.get("name"))
    rename = bool(name) and (cur != name or rec.get("nameSource") != "user")
    rc = not rec.get("bridgeSessionId") and str(read_config().get("remote_control", "true")).lower() not in ("false", "no", "off", "0")
    if not rename and not rc:
        print(f"Linked and named: Remote Control on, name {cur!r}. Nothing to do.")
        return 0
    sid = rec["sessionId"]
    if (MOVES / f"{sid}.md").exists() or (MOVES / f"{sid}.done.md").exists():
        # The move kept this session's id (no copy: CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG): the resume
        # line's -n named it, so no rename; Remote Control is still asked for if it is not linked.
        rename = False
        if not rc:
            print(f"Same session id as the move note (not a copy), linked, name {cur!r}. Nothing to do.")
            return 0
    MOVES.mkdir(parents=True, exist_ok=True)
    (MOVES / f"{sid[:8]}.rc").write_text(json.dumps({"sessionId": sid, "name": name, "rename": rename,
                                                     "remoteControl": rc}) + "\n")
    did = ([f"/rename {name}"] if rename else []) + ([f"/remote-control {name or ''}".strip()] if rc else [])
    print("Asked the orca-move mod to run, once this turn ends: " + "; ".join(did) + ". "
          "If the mod is not loaded (no change within a minute), the person types exactly: " + " then ".join(did))
    return 0


def clear_stop_state(short):
    """A move's Stop-hook state ends with the move: a retry starts with a fresh block counter."""
    for ext in (".stopblocks", ".bg"):
        (MOVES / f"{short}{ext}").unlink(missing_ok=True)


def stop_hook(stdin_text):
    """Stop hook (G7, 9 Dec 2026): a session asked to exit for a move must not leave background
    work running, or Claude Code's exit shows "Background work is running: Exit and stop tasks /
    Move to background / Stay" and waits for a click. While an exit request for this session is
    pending, list its background tasks in the move note (after-move starts the ones still needed)
    and block the stop once or twice so the session stops them with TaskStop first."""
    try:
        e = json.loads(stdin_text or "{}")
    except ValueError:
        return 0
    sid = str(e.get("session_id") or "")
    if not re.fullmatch(r"[0-9a-f-]{36}", sid):
        return 0
    tasks = [t for t in (e.get("background_tasks") or []) if isinstance(t, dict) and t.get("id")]
    # The orca-move mod reads this before it runs /exit for a move-all: an idle session with
    # background work is first asked (one prompt) to stop it, so the exit box never shows.
    bg = MOVES / f"{sid[:8]}.bg"
    try:
        if tasks:
            MOVES.mkdir(parents=True, exist_ok=True)
            bg.write_text(json.dumps([t["id"] for t in tasks]) + "\n")
        else:
            bg.unlink(missing_ok=True)
    except OSError:
        pass
    req = MOVES / f"{sid[:8]}.exit"
    try:
        if req.read_text().strip() != sid:
            return 0
    except OSError:
        return 0
    if not tasks:
        return 0
    count = MOVES / f"{sid[:8]}.stopblocks"
    try:
        n = int(count.read_text().strip() or 0)
    except (OSError, ValueError):
        n = 0
    if n >= 2:
        return 0  # never trap the session: after two tries the box is the person's
    count.write_text(f"{n + 1}\n")
    def line(t):
        what = t.get("command") or t.get("description") or ""
        return f"- {t['id']} ({t.get('type') or 'task'}): {' '.join(str(what).split())[:400]}"
    lines = [line(t) for t in tasks]
    note = MOVES / f"{sid}.md"
    try:
        text = note.read_text() if note.exists() else f"# Move note: {sid}\n"
        if "## Background work stopped for the move" not in text:
            text = text.rstrip("\n") + "\n\n## Background work stopped for the move\n" + \
                "(start again after the move only what is still needed: a dev server, a CI wait, a watch)\n"
        known = set(text.splitlines())
        text = text.rstrip("\n") + "\n" + "".join(l + "\n" for l in lines if l not in known)
        note.write_text(text)
    except OSError:
        pass
    print(json.dumps({"decision": "block", "reason": (
        "orca-move is about to exit this session for a seat move, and running background work would stop "
        "the exit with a question box. Stop each of these with TaskStop now; they are written in the move "
        "note under \"Background work stopped for the move\", and after-move starts again the ones still "
        "needed:\n" + "\n".join(lines) + "\nThen end your turn with no other work.")}))
    return 0


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 0
    cmd, rest = args[0], args[1:]
    # A label works wherever an account id does: map it to the id before anything reads it
    # (only for the commands that take one, so status, cancel and _helper never read the file)
    if cmd in ("plan", "go", "preflight", "move-all"):
        accs = accounts()
        rest = [resolve(a, accs) if i == 0 or (i > 0 and rest[i - 1] == "--account") else a
                for i, a in enumerate(rest)]
    if cmd == "plan":
        as_json = "--json" in rest
        rest = [a for a in rest if a != "--json"]
        p = plan(rest[0] if rest else None)
        if as_json:
            print(json.dumps(p, indent=2))
        elif not p["ok"]:
            print(p["why"])
        else:
            q = ", ".join(f"{a} {'?' if v is None else str(round(v)) + '%'}" for a, v in p["quota"].items())
            print(f"Session  {p['title'] or p['session']} ({p['session']}), pid {p['pid']}")
            def both(i):  # the id is what preflight and go take; the label is only shown beside it
                return i if label(i, accs) == i else f"{label(i, accs)} ({i})"
            print(f"Move     {both(p['from'])} -> {both(p['to'])}   (family: {q})")
            print("Reopen   a new Terminal window" + ("" if sys.platform == "darwin" else ": not macOS, you will paste the line"))
            print(f"Resume   {p['line']}  ({p['body'].strip()})")
            print("Exit     " + {True: "automatic (the orca-move mod is loaded)", False: "by hand: this session started before orca-move was installed, so type /exit", None: "automatic if the orca-move mod is loaded; otherwise type /exit"}[p["autoExit"]])
        return 0 if p["ok"] else 1
    if cmd == "go" and rest:
        return go(rest[0], skip_preflight="--skip-preflight" in rest)
    if cmd == "preflight" and rest and not rest[0].startswith("-"):
        acct = rest[rest.index("--account") + 1] if "--account" in rest[:-1] else None
        return preflight(rest[0], account=acct, fix="--fix" in rest, all_sessions="--all" in rest)
    if cmd == "move-all" and rest and not rest[0].startswith("-"):
        target, opts = rest[0], rest[1:]
        def opt(name, default=None):
            return opts[opts.index(name) + 1] if name in opts and opts.index(name) + 1 < len(opts) else default
        try:
            wait = int(opt("--wait", 60))
        except ValueError:
            print("--wait takes whole seconds, e.g. --wait 90")
            return 2
        return move_all(target, account=opt("--account"), wait=wait, force="--force" in opts,
                        dry="--dry-run" in opts, assume_limited="--assume-limited" in opts,
                        skip_preflight="--skip-preflight" in opts)
    if cmd == "relink":
        return relink()
    if cmd == "stop-hook":
        return stop_hook(sys.stdin.read())
    if cmd == "cancel":
        return cancel()
    if cmd == "status":
        return status()
    if cmd == "_helper" and rest:
        helper(rest[0])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
