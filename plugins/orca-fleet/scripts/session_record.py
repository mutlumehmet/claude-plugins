#!/usr/bin/env python3
"""The session record: one small JSON file per Claude Code session id, shared by every orca piece.

Path: `~/.config/orca-strator/records/<sessionId>.json` (machine-local, outside any config dir).

Fields (schema 1):
  sessionId, name, role (admiral|orchestrator|lane|checker|solo), fleet,
  seat {account, configDir}, device, cwd, worktree {path, branch},
  stateFile, previousSessionId, startedAt, lastSource (startup|resume|compact|clear),
  lastFreshStartAt, lastAuditAt, updatedAt   (times are epoch seconds)

The SessionStart hook (state_hook.py) writes it on every start. `worktree` is set by the session
itself (`state_hook.py --set worktree=<path>`), never by the hook, because most sessions start in
the main checkout. `lastFreshStartAt` moves on startup, resume and clear, never on compact: a
standing yes given after it, in the same session id, is the only kind that stays live.

The state file is keyed by the name's base (`Lane 38` of `Lane 38 #4 · page access`), so a
handover keeps the same file. It lives in `<stateDir>/<base slug>.md`, where stateDir is
`files.stateDir` in the project's `.claude/orca-strator.json`, else `<files.handoffDir>/state`,
else `state`, relative to the project root.
"""

import json
import os
import re
import socket
import tempfile
import time
from pathlib import Path

import names

RECORDS_DIR = Path("~/.config/orca-strator/records").expanduser()
SCHEMA = 1
ROLES = {"admiral": "admiral", "orchestrator": "orchestrator", "lane": "lane", "checker": "checker"}
CONFIG_NAME = os.path.join(".claude", "orca-strator.json")


def path_for(session_id):
    return RECORDS_DIR / f"{os.path.basename(session_id)}.json"


def load(session_id):
    try:
        rec = json.loads(path_for(session_id).read_text())
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def save(rec):
    """Write atomically, so a reader never sees half a file."""
    RECORDS_DIR.mkdir(parents=True, exist_ok=True)
    rec = dict(rec, schema=SCHEMA, updatedAt=int(time.time()))
    fd, tmp = tempfile.mkstemp(dir=RECORDS_DIR)
    with os.fdopen(fd, "w") as f:
        json.dump(rec, f, indent=1)
    os.replace(tmp, path_for(rec["sessionId"]))
    return rec


BRANCH_TITLE = re.compile(r"\s\(Branch(?: \d+)?\)(?:\s*\U0001F4A4)*\s*$")  # the title Claude Code gives a copied session: "(Branch)", "(Branch 4)"
COPY_VIAS = ("branch", "fork")


def is_branch_title(name):
    """True for an automatic copy title ("<first prompt> (Branch 4)"), never a name a person or a flag set."""
    return bool(name and BRANCH_TITLE.search(name))


def copied_from(transcript_path):
    """The session id this session was copied from, or None.

    A resume under another account (each seat its own organization) offers "Copy to <account> and
    continue", which starts a new session id; Claude Code copies the history, then writes a
    `derived-from` row naming the original with via "branch" (or "fork" for --fork-session), so the
    row sits after the copied history, not at the top. The whole file is searched for the marker
    (a byte search, about 20 ms for 6 MB); the last copy entry of the last such row counts."""
    try:
        with open(transcript_path, "rb") as f:
            data = f.read()
    except (OSError, TypeError):
        return None
    found, at = None, data.find(b'"derived-from"')
    while at != -1:
        start = data.rfind(b"\n", 0, at) + 1
        end = data.find(b"\n", at)
        end = len(data) if end == -1 else end
        try:
            row = json.loads(data[start:end])
        except ValueError:
            row = {}
        if isinstance(row, dict) and row.get("type") == "derived-from":
            for s_ in row.get("sessions") or []:
                if isinstance(s_, dict) and s_.get("via") in COPY_VIAS and s_.get("id") \
                        and s_["id"] != row.get("sessionId"):
                    found = s_["id"]
        at = data.find(b'"derived-from"', end)
    return found


def owner_of(transcript_path, session_id):
    """The account id of the newest `session-owner` row written for that session id, or None."""
    try:
        with open(transcript_path, "rb") as f:
            data = f.read()
    except (OSError, TypeError):
        return None
    found, at = None, data.find(b'"session-owner"')
    while at != -1:
        start = data.rfind(b"\n", 0, at) + 1
        end = data.find(b"\n", at)
        end = len(data) if end == -1 else end
        try:
            row = json.loads(data[start:end])
        except ValueError:
            row = {}
        if isinstance(row, dict) and row.get("type") == "session-owner" and row.get("sessionId") == session_id:
            found = row.get("accountUuid") or found
        at = data.find(b'"session-owner"', end)
    return found


def update(session_id, **fields):
    rec = load(session_id)
    rec.update(fields)
    rec["sessionId"] = session_id
    return save(rec)


def role_of(name):
    """The role a fleet name carries by its first word; anything else (older names too) is solo."""
    base = names.parse(name or "")[0]
    first = base.split()[0].lower() if base.split() else ""
    return ROLES.get(first, "solo")


def base_slug(name):
    """`Lane v1 38 #4 · page access` -> `lane-v1-38`: no handover number, no label."""
    base = names.parse(name or "")[0]
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")


def project_root(cwd):
    """The nearest folder at or above cwd that holds .claude/orca-strator.json, or None."""
    p = Path(cwd or os.getcwd()).resolve()
    for d in [p] + list(p.parents):
        if (d / CONFIG_NAME).is_file():
            return d
    return None


def state_dir(cwd):
    root = project_root(cwd)
    if not root:
        return None
    try:
        files = (json.loads((root / CONFIG_NAME).read_text()).get("files") or {})
    except (OSError, ValueError):
        files = {}
    rel = files.get("stateDir") or (os.path.join(files["handoffDir"], "state") if files.get("handoffDir") else "state")
    return root / rel


def rollup_log_dir(cwd):
    """Where the Admiral's roll-up log lives: `admiral.files.rollupLog` (a folder), else
    `<stateDir>/rollup-log`. None outside a fleet project."""
    root = project_root(cwd)
    if not root:
        return None
    try:
        rel = json.loads((root / CONFIG_NAME).read_text())["admiral"]["files"]["rollupLog"]
    except (OSError, ValueError, KeyError, TypeError):
        rel = None
    return root / os.path.expanduser(rel) if isinstance(rel, str) and rel else state_dir(cwd) / "rollup-log"


def standing_yes_kinds(cwd):
    """The narrow kinds a project allows as standing yeses (`stateFile.standingYesKinds`), or []."""
    root = project_root(cwd)
    if not root:
        return []
    try:
        cfg = json.loads((root / CONFIG_NAME).read_text())
    except (OSError, ValueError):
        return []
    kinds = (cfg.get("stateFile") or {}).get("standingYesKinds") or []
    return [k for k in kinds if isinstance(k, str)]


def state_file_for(name, cwd):
    """Where this name's state file lives (it may not exist yet), or None outside a fleet project."""
    d = state_dir(cwd)
    slug = base_slug(name)
    if not d or not slug or role_of(name) == "solo":
        return None
    return d / f"{slug}.md"


def same_line(old_name, new_name):
    """True when new_name continues old_name's role (a handover), also across the rename a fleet
    brings (`Lane 38 #4` -> `Lane v1 38 #5`, `sprint 26 orchestrator` -> `Orchestrator v1 #27`)."""
    a, b = names.parse(old_name or "")[0].lower(), names.parse(new_name or "")[0].lower()
    if not a or not b:
        return False
    if a == b:
        return True
    la, lb = names.lane_number(old_name or ""), names.lane_number(new_name or "")
    if la or lb:
        return bool(la and la == lb)
    if "orchestrator" in a and "orchestrator" in b:
        fa, fb = names.fleet_of(old_name or ""), names.fleet_of(new_name or "")
        if fa is not None:
            return fa == fb
        n = names.parse(new_name or "")[1]
        return bool(n and n > 1)  # an old-style name hands over to #n+1, never to a new fleet's #1
    return False


def compact_trial(cwd):
    """`compactTrial` from the project config: {window, roles, fleets}, or {}."""
    root = project_root(cwd)
    if not root:
        return {}
    try:
        t = json.loads((root / CONFIG_NAME).read_text()).get("compactTrial") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return t if isinstance(t, dict) else {}


def trial_limits(cwd):
    """(maxCompactions, days) that end the trial, from `compactTrial`: whichever comes first.
    maxCompactions counts every trial session's compactions together. Defaults 8 and 7; a missing,
    non-numeric or non-positive value takes its default."""
    t = compact_trial(cwd)
    out = []
    for key, default in (("maxCompactions", 8), ("days", 7)):
        raw = t.get(key)
        try:
            v = 0 if isinstance(raw, bool) else int(raw or 0)
        except (TypeError, ValueError, OverflowError):
            v = 0
        out.append(v if v > 0 else default)
    return tuple(out)


def trial_window(name, cwd, fleet=None):
    """The auto-compact window for this session name, or None. Only the Admiral (when `roles` lists
    `admiral`) and orchestrators (when `roles` lists `orchestrator`, or `fleets` lists their fleet)
    take part; lanes and checkers never do."""
    t = compact_trial(cwd)
    try:
        window = int(t.get("window") or 0)
    except (TypeError, ValueError, OverflowError):
        return None  # a typo in the config never stops a handover: no trial
    if window <= 0:
        return None
    role = role_of(name)
    roles = [r.lower() for r in (t.get("roles") or []) if isinstance(r, str)]
    fleets = [f for f in (t.get("fleets") or []) if isinstance(f, str)]
    if role == "admiral" and "admiral" in roles:
        return window
    if role == "orchestrator" and ("orchestrator" in roles or (fleet or names.fleet_of(name or "")) in fleets):
        return window
    return None


def trial_session_window(name, cwd, rec=None):
    """The window a session runs the trial with. The project config decides whenever one is found
    (removing `compactTrial` stops the trial for everyone); a session record is used only where no
    project config can be found, and only for the Admiral or an orchestrator. Lanes and checkers: None."""
    if role_of(name) not in ("admiral", "orchestrator"):
        return None
    if project_root(cwd):
        return trial_window(name, cwd, (rec or {}).get("fleet"))
    try:
        return int((rec or {}).get("trialWindow") or 0) or None
    except (TypeError, ValueError):
        return None


def device():
    return socket.gethostname().split(".")[0]


def seat(accounts=None):
    """{account, configDir} of this process: the account id is looked up in the accounts map."""
    cfg = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    real = os.path.realpath(os.path.expanduser(cfg))
    acct = None
    for ident, d in (accounts or {}).items():
        if os.path.realpath(d) == real:
            acct = ident
            break
    return {"account": acct, "configDir": real}
