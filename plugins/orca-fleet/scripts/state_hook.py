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
2. with a state file, prints its path and its open rows as additional context, in priority order
   (Sources, Waiting on their yes, Work in flight, Drafts not sent, Questions to others, Standing
   yeses, Decisions, Rules learned, then Open asks newest first, then the rest), capped at CAP
   characters except Waiting rows, which are never cut; what is cut is named per section. After a
   compaction or resume it tells the session to read the whole file before acting. A standing yes prints as live only on a compact, in the same session id, when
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

CAP = 9000  # Claude Code caps hook additionalContext at 10,000 characters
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


ADOPT = ("stateFile", "role", "fleet", "name", "worktree", "branch")


def build_record(sid, source, cwd, pid_rec, env, now=None):
    """The record after this start. Pure apart from reading the existing record."""
    now = int(now or time.time())
    old = sr.load(sid)
    own = bool(pid_rec) and pid_rec.get("sessionId") == sid
    pid = (pid_rec or {}).get("pid") if (own or source == "clear") else None  # never a parent's pid
    if pid_rec and pid_rec.get("sessionId") != sid and source != "clear":
        pid_rec = None  # an ancestor's record (a headless child of a session): not this session's name
    if pid_rec and old.get("name") and is_auto_title(pid_rec.get("name"), old):
        pid_rec = dict(pid_rec, name=old["name"])  # the copy title never replaces the fleet name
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


def live_pid(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def still_running(session_id, me=None):
    """True when another live claude process (not `me`) still holds that session id."""
    for d in reporting.config_dirs():
        for p in glob.glob(os.path.join(d, "sessions", "*.json")):
            try:
                r = json.loads(Path(p).read_text())
            except (OSError, ValueError):
                continue
            if isinstance(r, dict) and r.get("sessionId") == session_id and r.get("pid") != me and live_pid(r.get("pid")):
                return True
    return False


def other_copy_running(origin, me=None):
    """True when another live process was copied from the same original (its pid record's last
    `formerNames` entry names it): a retried move or the original opened again on another seat."""
    for d in reporting.config_dirs():
        for p in glob.glob(os.path.join(d, "sessions", "*.json")):
            try:
                r = json.loads(Path(p).read_text())
            except (OSError, ValueError):
                continue
            former = [f for f in (r.get("formerNames") or []) if isinstance(f, dict) and f.get("sessionId")] \
                if isinstance(r, dict) else []
            if former and former[-1]["sessionId"] == origin and r.get("pid") != me and live_pid(r.get("pid")):
                return True
    return False


def newer_live(name, me=None):
    """True when a live session other than `me` carries the same name base with the same or a
    later #n (its successor, or the same role already running)."""
    base, n, _ = names.parse(names.awake(name or ""))
    if not base:
        return False
    for d in reporting.config_dirs():
        for p in glob.glob(os.path.join(d, "sessions", "*.json")):
            try:
                r = json.loads(Path(p).read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(r, dict) or r.get("pid") == me or not r.get("sessionId") or not live_pid(r.get("pid")):
                continue
            b2, n2, _ = names.parse(names.awake(reporting.identity(r)["name"] or ""))
            if b2 == base and (n2 or 0) >= (n or 0):
                return True
    return False


def newer_recorded(name, origin):
    """True when any session record, live or closed, carries the same name base with a later #n:
    the original was handed over, so opening it again on another seat must not bring it back."""
    base, n, _ = names.parse(names.awake(name or ""))
    if not base:
        return False
    for p in sr.RECORDS_DIR.glob("*.json"):
        if p.stem == origin:
            continue
        try:
            r = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        b2, n2, _ = names.parse(names.awake((r.get("name") if isinstance(r, dict) else "") or ""))
        if b2 == base and (n2 or 0) > (n or 0):
            return True
    return False


def registry_holder(orig, cwd):
    """The session the fleet directory names for the original's role (the Admiral, or its fleet's
    orchestrator), or None (not such a role, no directory, or nothing registered). Read only."""
    role = orig.get("role")
    if role not in ("admiral", "orchestrator") or not cwd:
        return None
    try:
        import fleets
        root = fleets.project_root(cwd)
        if not fleets.has_config(root):
            return None
        key = re.sub(r"[^a-z0-9]+", "-", os.path.basename(root).lower()).strip("-") or "project"
        import hashlib
        path = fleets.ROOT / f"{key}-{hashlib.sha1(root.encode()).hexdigest()[:8]}" / "directory.json"
        data = json.loads(path.read_text())
    except Exception:
        return None
    entry = data.get("admiral") if role == "admiral" else ((data.get("fleets") or {}).get(orig.get("fleet") or "") or {}).get("orchestrator")
    return (entry or {}).get("sessionId")


def copy_origin(sid, pid_rec, transcript):
    """The session id this interactive session was copied from by a seat move, or None.

    A seat move resumes the session under another seat; every seat being its own organization,
    Claude Code asks "This session belongs to another account" at the first message, and "Copy to
    <account> and continue" switches the SAME process to a new session id with an automatic
    "(Branch)" or "(Branch N)" title (no SessionStart fires). The pid record keeps the old id under
    `formerNames`; the transcript has a `derived-from` row with via "branch". It counts as a seat-move
    copy only when all hold: an interactive session; a "(Branch ...)" title; the original's record
    has a fleet name; the original transcript's owner account differs from the copy's (a /branch the
    person makes stays on one account); no other live process holds the original id; no other live
    copy already took it; and no handover successor names the original as its previous session."""
    if not pid_rec or pid_rec.get("sessionId") != sid or pid_rec.get("kind", "interactive") != "interactive":
        return None
    if not sr.is_branch_title(pid_rec.get("name")):
        return None
    former = [f for f in pid_rec.get("formerNames") or [] if isinstance(f, dict) and f.get("sessionId")]
    origin = former[-1]["sessionId"] if former else sr.copied_from(transcript)
    if not origin or origin == sid:
        return None
    orig = sr.load(origin)
    if not orig.get("name") or sr.role_of(orig["name"]) == "solo" or orig.get("copiedFrom") == sid:
        return None
    if transcript:
        mine = sr.owner_of(transcript, sid)
        theirs = sr.owner_of(os.path.join(os.path.dirname(transcript), f"{os.path.basename(origin)}.jsonl"), origin)
        if not mine or not theirs or mine == theirs:
            return None
    if still_running(origin, me=pid_rec.get("pid")) or other_copy_running(origin, me=pid_rec.get("pid")):
        return None
    if newer_live(orig["name"], me=pid_rec.get("pid")) or newer_recorded(orig["name"], origin):
        return None  # an old session opened again: a later #n of the same name runs or ran
    holder = registry_holder(orig, pid_rec.get("cwd")) or registry_holder(orig, orig.get("cwd"))
    if holder and holder not in (origin, sid):
        return None  # the fleet (or the Admiral seat) is registered to another session now
    for p in sr.RECORDS_DIR.glob("*.json"):
        try:
            r = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if r.get("sessionId") in (sid, origin):
            continue
        if r.get("copiedFrom") == origin and r.get("pid") != pid_rec.get("pid") and live_pid(r.get("pid")):
            return None  # another live copy already carries it
        if r.get("previousSessionId") == origin and not r.get("copiedFrom"):
            return None  # a handover successor took over; this is an old session opened again
    return origin


def adopt(sid, origin, pid_rec=None, cwd=None, transcript_path=None):
    """Carry the original's fleet identity to this copy; returns the note for the session. The copy
    takes the process's pid; the original's record drops it (the process is the copy's now), so a
    /clear inside the copy finds the copy's record, not the original's."""
    orig = sr.load(origin)
    rec = sr.load(sid)
    now = int(time.time())
    rec.update({k: orig[k] for k in ADOPT if orig.get(k)})
    rec.update(sessionId=sid, copiedFrom=origin, previousSessionId=origin,
               cwd=rec.get("cwd") or cwd or orig.get("cwd"), device=sr.device(), seat=sr.seat(accounts()))
    rec.setdefault("startedAt", now)
    rec.setdefault("lastFreshStartAt", now)
    if (pid_rec or {}).get("pid"):
        rec["pid"] = pid_rec["pid"]
        if orig.get("pid") == pid_rec["pid"]:
            orig.pop("pid", None)
            sr.save(orig)
    rec = sr.save(rec)
    copy_reporting(origin, sid)
    address = address_of(pid_rec)
    done = [restore_title(sid, rec["name"], transcript_path)]
    if rec.get("role") in ("orchestrator", "admiral"):
        done.append(reregister(rec, cwd))
    told = repoint_lanes(origin, sid, address, rec["name"])
    if rec.get("role") in ("lane", "checker"):
        done.append(repoint_reporter(sid))
    done = [d for d in done if d]
    lanes = (" Your lanes' reporting records now point at your new session and address; message each "
             "of them your new address so they stop writing to the old one: " + ", ".join(told) + ".") if told else ""
    return (f"This session is a copy of {rec['name']} (session {origin[:8]}), made when it moved seats "
            f"through \"Copy to <account> and continue\". It keeps that name, role, fleet, state file and "
            f"reporting line. " + " ".join(done) + lanes + " Tell the sessions you work with your new "
            f"address{(' ' + address) if address else ''} (the old session id is closed). The prompt bar "
            f"and the window title still show \"(Branch)\" until the next resume, or until the person "
            f"types /rename {rec['name']}; the fleet tools already show the real name.")


def address_of(pid_rec):
    sock = (pid_rec or {}).get("messagingSocketPath")
    return f"uds:{sock}" if sock else None


def restore_title(sid, name, transcript_path):
    """Append the custom-title rows `/rename` writes (rename_self.py), so peers, Flamerock and the
    resume picker show the real name. Claude Code's pid-record name cannot be set from inside."""
    if not transcript_path:
        return ""
    try:
        import rename_self
        rename_self.append_title(transcript_path, sid, name)
        return f"Title restored to \"{name}\" in the transcript."
    except Exception as e:  # never fail the session over a title
        log(f"restore_title {sid}: {e}")
        return ""


def reregister(rec, cwd):
    """An orchestrator or Admiral copy takes over its own registry entry (fleets.py register
    --takeover); the fleet keeps its asleep state, since the same session only moved seats."""
    import subprocess
    args = [sys.executable, "-I", os.path.join(HERE, "fleets.py")]
    if rec.get("role") == "admiral":
        args += ["register", "admiral", "--takeover"]
    elif rec.get("fleet"):
        args += ["register", "orchestrator", "--fleet", rec["fleet"], "--takeover"]
    else:
        return ""
    try:
        r = subprocess.run(args, cwd=cwd or rec.get("cwd") or None, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"reregister {rec.get('sessionId')}: {e}")
        return "Re-register by hand: " + " ".join(args[2:]) + "."
    if r.returncode == 0:
        return (r.stdout.strip() or "Re-registered in the fleet directory.")
    log(f"reregister {rec.get('sessionId')}: {r.stderr.strip()}")
    return "Re-register by hand (it failed: " + (r.stderr.strip()[:200] or "no message") + "): " + " ".join(args[2:]) + "."


def repoint_lanes(origin, sid, address, name):
    """Every reporting record that names the original as its reporter now names the copy."""
    told = []
    try:
        files = list(reporting.REPORTING_DIR.glob("*.json"))
    except OSError:
        return told
    for p in files:
        try:
            line = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(line, dict) or p.stem in (sid, origin) or line.get("session") != origin:
            continue
        line["session"] = sid
        if address:
            line["address"] = address
        line["updatedAt"] = int(time.time())
        try:
            reporting.record({"sessionId": p.stem}, line)
        except OSError:
            continue
        lane = sr.load(p.stem).get("name") or p.stem[:8]
        told.append(lane)
    return told


def repoint_reporter(sid):
    """A lane or checker copy: point its reporting line at the reporter's CURRENT session and
    address (the reporter may have moved too: a live copy of it, or the live session with its name)."""
    path = reporting.REPORTING_DIR / f"{os.path.basename(sid)}.json"
    try:
        line = json.loads(path.read_text())
    except (OSError, ValueError):
        return ""
    want_sid, want_name = line.get("session"), names.awake(line.get("name") or "")
    best = None
    for d in reporting.config_dirs():
        for p in glob.glob(os.path.join(d, "sessions", "*.json")):
            try:
                r = json.loads(Path(p).read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(r, dict) or not r.get("sessionId") or not live_pid(r.get("pid")):
                continue
            kept = sr.load(r["sessionId"])
            if r["sessionId"] == want_sid or (want_sid and kept.get("copiedFrom") == want_sid) \
                    or (want_name and names.awake(reporting.identity(r)["name"]) == want_name):
                best = r
                break
        if best:
            break
    if not best:
        return f"Your reporter {line.get('name')} is not live now: find its address with peers before reporting."
    new_addr = address_of(best)
    if best["sessionId"] == want_sid and new_addr == line.get("address"):
        return ""
    line.update(session=best["sessionId"], updatedAt=int(time.time()))
    if new_addr:
        line["address"] = new_addr
    reporting.record({"sessionId": sid}, line)
    return f"Your reporting line now points at {line.get('name')} at {line.get('address')}."


def maybe_adopt(sid, pid_rec, transcript, cwd=None):
    rec = sr.load(sid)
    if rec.get("copiedFrom") or rec.get("role") not in (None, "", "solo"):
        return None
    origin = copy_origin(sid, pid_rec, transcript)
    return adopt(sid, origin, pid_rec, cwd, transcript) if origin else None


def run_prompt_hook(stdin_text):
    """UserPromptSubmit: the copy is made in a running process, so it is caught at the next prompt."""
    data = json.loads(stdin_text or "{}")
    sid = data.get("session_id")
    if not sid:
        return None
    me = reporting.this_session()
    if not me or not sr.is_branch_title(me.get("name")):
        return None  # the common case: one pid record read, no transcript read
    note = maybe_adopt(sid, me, data.get("transcript_path"), data.get("cwd"))
    if not note:
        return None
    rec = sr.load(sid)
    if rec.get("stateFile"):
        note += f" State file: {rec['stateFile']} (read the whole file before acting)."
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}


def is_auto_title(name, old):
    """True when the pid record's name is Claude Code's automatic copy title for this session."""
    return bool(old.get("copiedFrom")) and sr.is_branch_title(name)


def copy_reporting(origin, sid):
    """A copied session keeps the original's reporting line (who it reports to)."""
    src = reporting.REPORTING_DIR / f"{os.path.basename(origin)}.json"
    dst = reporting.REPORTING_DIR / f"{os.path.basename(sid)}.json"
    try:
        if src.is_file() and not dst.exists():
            line = json.loads(src.read_text())
            reporting.record({"sessionId": sid}, line)
    except (OSError, ValueError):
        pass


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


# Sections in the order the hook prints them: what the session must act on first. A long state file
# used to print its oldest Open asks rows and cut everything after them, hiding the Waiting and
# Work in flight rows a session needs most right after a compaction.
PRIORITY = ("sources", "waiting on", "work in flight", "drafts not sent", "questions to others",
            "standing yes", "decisions", "rules learned", "open asks", "handed on")
OLDEST_FIRST = ("waiting on", "sources")  # printed in file order; every other section newest first
MIN_ROWS = 3  # every section shows its newest rows before any section gets more
ROW_MAX = 600  # a row longer than this is shortened in the first pass
NEVER_CUT = ("waiting on",)
CUT_LINE_RESERVE = 600  # room kept for the closing "cut for space" line
CLOSED_WORDS = r"(?:DONE|ANSWERED|CLOSED|RESOLVED|DROPPED)"
# Closed: the status word leads the row, or a bracketed one follows an optional "(...)" note at the
# start, e.g. "- (moved from Waiting 7 Dec) [ANSWERED 7 Dec] ...". A bracket later in the row is text.
CLOSED = re.compile(rf"^-\s*(?:\([^)]*\)\s*)?(?:\**{CLOSED_WORDS}\b|\[{CLOSED_WORDS}\b)", re.I)
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"), 1)}
_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_DAY_MON = re.compile(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)


def _rank(head):
    h = head.lower()
    return next((i for i, p in enumerate(PRIORITY) if h.startswith(p)), len(PRIORITY))


def _entries(body):
    """Rows of a section: a `- ` line plus its indented continuation lines; other text kept as is."""
    rows = []
    for line in body.splitlines():
        if rows and line[:1] in (" ", "\t") and not line.lstrip().startswith("- "):
            rows[-1] += "\n" + line
        elif line.strip():
            rows.append(line)
    return rows


def _row_date(row):
    """(year or None, month, day) from the first date in a row, or None."""
    m = _ISO.search(row)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _DAY_MON.search(row)
    if m:
        return (None, _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
    return None


def _is_newer(a, b):
    """True when date a is later than date b. Without both years, a gap of more than six months is
    read as a year turn (2 Jan after 28 Dec)."""
    if a[0] and b[0]:
        return a > b
    ma, mb = a[1] * 31 + a[2], b[1] * 31 + b[2]
    if abs(ma - mb) > 6 * 31:
        return ma < mb
    return ma > mb


def _newest_first(rows):
    """Rows newest first. Files differ (some sessions append, some prepend), so the order is read
    from the dates in the rows: newest on top already when the first dated row is the newer one."""
    dated = [d for d in (_row_date(r) for r in rows) if d]
    if len(dated) >= 2 and dated[0][1:] != dated[-1][1:] and _is_newer(dated[0], dated[-1]):
        return rows
    return rows[::-1]  # older on top, or no dates to go by: rows are usually appended


def _shorten(row, limit):
    return row if len(row) <= limit else row[:limit].rsplit(" ", 1)[0] + " ... (row shortened)"


def render(state_path, sid, source, fresh_start, cap=CAP, kinds=()):
    """The text the hook prints: path, then each open section in priority order, standing yeses
    split live/expired. The whole text stays within cap (under Claude Code's 10,000-character limit
    for hook context). Waiting rows are never dropped, only shortened when they alone would not fit;
    whatever is cut is named per section."""
    try:
        text = Path(state_path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"State file: {state_path} (could not read: {e.strerror}). Create it or fix the path."
    intro = (f"State file: {state_path} (session {sid[:8]}, {source}). Open rows in priority order; "
             f"closed rows are left out. Keep it current in the same turn.")
    if source in ("compact", "resume"):
        intro += (f" After a {'compaction' if source == 'compact' else 'resume'} this is a summary: read the "
                  f"whole file ({state_path}) before you act on anything, then carry on.")
    blocks, closed = [], 0  # blocks: (rank, heading, rows)
    for head, body in sections(text):
        if not body:
            continue
        all_rows = _entries(body)
        never_cut = head.lower().startswith(NEVER_CUT)
        rows = all_rows if never_cut else [r for r in all_rows if not CLOSED.match(r.lstrip())]
        closed += len(all_rows) - len(rows)
        if not rows:
            continue
        if head.lower().startswith("standing yes"):
            live = [r for r in rows if r.lstrip().startswith("-") and yes_is_live(r, sid, source, fresh_start, kinds)]
            expired = [r for r in rows if r.lstrip().startswith("-") and r not in live]
            if live:
                blocks.append((_rank(head), "Standing yeses (LIVE, carried through this compaction)", live))
            if expired:
                blocks.append((_rank(head), "Expired standing yeses (ask again before acting)", expired))
            continue
        if not head.lower().startswith(OLDEST_FIRST) and len(rows) > 1:
            rows = _newest_first(rows)
            head = f"{head} (newest first)"
        blocks.append((_rank(head), head, rows))
    blocks.sort(key=lambda b: b[0])

    budget = cap - CUT_LINE_RESERVE
    used = len(intro) + 2
    shown = [[] for _ in blocks]
    # Pass 0: Waiting rows, all of them. When they alone do not fit, every one is shortened evenly.
    for i, (_, head, rows) in enumerate(blocks):
        if not head.lower().startswith(NEVER_CUT):
            continue
        room = budget - used - len(head) - 5
        full = sum(len(r) + 1 for r in rows)
        if full > room:
            per = max(80, room // max(1, len(rows)) - 1)
            rows = [_shorten(r, per) for r in rows]
        shown[i] = list(rows)
        used += len(head) + 5 + sum(len(r) + 1 for r in rows)
    # Pass 1: the newest MIN_ROWS rows of every other section (long rows shortened); pass 2: the rest.
    for pass_rows in ("first", "rest"):
        for i, (_, head, rows) in enumerate(blocks):
            if head.lower().startswith(NEVER_CUT):
                continue
            pool = rows[:MIN_ROWS] if pass_rows == "first" else rows[len(shown[i]):]
            for r in pool:
                r = _shorten(r, ROW_MAX) if pass_rows == "first" else r
                add = len(r) + 1 + (len(head) + 5 if not shown[i] else 0)
                if used + add > budget:
                    break
                shown[i].append(r)
                used += add
    out, cut = [intro], []
    for (_, head, rows), kept in zip(blocks, shown):
        if kept:
            out.append(f"## {head}\n" + "\n".join(kept))
        if len(kept) < len(rows):
            cut.append((head, len(rows) - len(kept)))
    tail = []
    if cut:
        tail.append("Cut for space: " + "; ".join(f"{h}: {n} row(s)" for h, n in cut))
    if closed:
        tail.append(f"{closed} closed row(s) left out")
    if tail:
        line = f"... {'. '.join(tail)}. Read {state_path} for the rest."
        out.append(_shorten(line, CUT_LINE_RESERVE - 10))
    return "\n\n".join(out)


def run_hook(stdin_text, env=None):
    env = os.environ if env is None else env
    data = json.loads(stdin_text or "{}")
    sid = data.get("session_id")
    if not sid:
        return None
    source = data.get("source") if data.get("source") in SOURCES else "startup"
    old = sr.load(sid)
    fresh_before = old.get("lastFreshStartAt")
    me = reporting.this_session()
    note = maybe_adopt(sid, me, data.get("transcript_path"), data.get("cwd"))
    note = note + "\n\n" if note else ""
    rec = sr.save(build_record(sid, source, data.get("cwd") or os.getcwd(), me, env))
    if not rec.get("stateFile"):
        if note:
            return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": note.strip()}}
        return None
    fresh = fresh_before if source == "compact" and fresh_before else rec["lastFreshStartAt"]
    body = note + render(rec["stateFile"], sid, source, fresh, kinds=sr.standing_yes_kinds(data.get("cwd") or os.getcwd()))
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
        elif key == "stateFile" and val and not Path(os.path.expanduser(val)).is_file():
            print(f"No file at {val}: pass the state file's path (create it first with --new).", file=sys.stderr)
            return 2
        elif key == "stateFile":
            rec[key] = os.path.abspath(os.path.expanduser(val)) if val else None
        elif key in ("role", "fleet", "previousSessionId"):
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
    ap.add_argument("--prompt", action="store_true", help="UserPromptSubmit hook: adopt a seat-move copy")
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
        out = run_prompt_hook(sys.stdin.read()) if a.prompt else run_hook(sys.stdin.read())
        if out:
            print(json.dumps(out))
    except Exception:
        log("hook failed: " + traceback.format_exc().replace("\n", " | "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
