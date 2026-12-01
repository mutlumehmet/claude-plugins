#!/usr/bin/env python3
"""Start a fresh Claude Code session that takes over from this one, in a new Terminal.app tab.

A handover starts a NEW session (never a fork): it gets an empty context and reads the handover
note as its first prompt. It runs in the given folder and, unless --account says otherwise, in the
same account as this session (the same CLAUDE_CONFIG_DIR). The same script starts a new lane.

Usage: successor.py --name "<Lane 4 #4 · page access>" --prompt "<first prompt>" [--cwd <folder>] [--dry-run]
                    [--account <id>] [--reports-to orchestrator|parent|independent|admiral] [--fleet <id>]
                    [--no-remote-control] [--any-seat]
       successor.py --seats [--json]

--account takes an id from `accounts_file:` in ~/.config/orca-strator/config.yaml (the same lookup
as orca-peers), or that account's `label` (a display name, matched ignoring case and spaces), so
nobody sets CLAUDE_CONFIG_DIR by hand. --reports-to adds a `reports-to:` line to
the prompt for join-lane; with `parent` it names this session, with its current address. Without
these flags the command is what it always was. --fleet adds `fleet:<id>` to that line, for a project
that runs several fleets (see fleets.py): the lane records it and answers only its own fleet's
orchestrator. An orchestrator or the Admiral uses this same script to start a lane, a checker or a
new fleet's orchestrator.

--name is `<base> #<n> · <label>` (see names.py); the label is optional, so older names still
work, but a label longer than three words or carrying an id is refused before anything opens.

The name always goes in as `-n`, on every path (with or without --account), so the session keeps
its title in the terminal and the resume picker. It also goes in as `--remote-control <name>` by
default: when Remote Control is switched on by the account setting ("Enable Remote Control for all
sessions") rather than by the flag, `-n` alone did not reach the Remote Control list, which showed
an automatic host name (`myhost-graceful-unicorn`) instead. The flag names that same one remote
session (one per process), it does not open a second. --no-remote-control leaves the flag out, for
a seat where Remote Control is not allowed. (--remote-control is still accepted, as the default.)

Seat check: before anything opens, the target account (--account, else this session's own) is
checked with orca-move's `watch.py seats --json`, the same reading the five-hour watcher uses. An
account that is not placeable (its 5-hour use at or over place_stop_percent, its 7-day use at or
over place_weekly_stop_percent (70% by default), or no fresh reading) is refused with exit 3, and the message names the accounts that do
have room; nothing opens. --any-seat starts it anyway (for the person). Every decision, started or
refused, is one JSON line in ~/.config/orca-strator/moves/place.log (not on --dry-run). Without
orca-move installed, or when no account has a quota reading at all (orca-quota not set up), it says
so and starts as before. `successor.py --seats [--json]` prints that seat table by itself.

--state-file <path> gives the new session its state file (see state_hook.py): the command carries
ORCA_STATE_FILE, ORCA_ROLE (from --name), ORCA_FLEET (from --fleet) and, when the new name has the
same base as this session's (a handover), ORCA_PREVIOUS_SESSION with this session's id. Without
--state-file, a fleet name still gets its role's state file path when that file exists.

A project config `compactTrial` ({"window": 550000, "roles": ["admiral"], "fleets": ["<id>"]}) adds
`--autocompact <window>` for the Admiral (`roles` lists `admiral`) and for orchestrators (`roles` lists
`orchestrator`, or `fleets` lists their fleet; lanes and checkers never),
so they compact early instead of handing over (see state_hook.py and the conduct skill).

Newest copy first: a running session keeps the plugin root it loaded at start, so it may call an
older successor.py than the one installed (a pinned path in a handoff note does the same). When a
higher version folder of this plugin sits next to this script's own (the plugin cache keeps one
folder per version), this script runs that newer successor.py instead, with the same arguments,
before anything opens. It does so once (ORCA_SUCCESSOR_REEXEC guards against a loop), says so on
stderr, and writes a `reexec` line to place.log (not on --dry-run, --seats or --help). A folder the
cache marks orphaned, or one missing successor.py or the modules it imports, is skipped. Run from a
source checkout (no version folder), it never re-runs. Because older copies pass their arguments to
the newest one, a flag must never be removed or renamed: an older running session would fail with
"unrecognized arguments".

Every start ends with one line read from the command it built: `compaction trial: IN (--autocompact
<window>)` or `compaction trial: OUT (<reason>)`, so the caller can prove whether the new session is in
the trial.

Outside macOS Terminal.app (or with --dry-run) it does not open anything: it prints the command
and copies it to the clipboard, for the person to paste in a new terminal tab.
"""

import argparse
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the plugin's folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves it out
import names  # noqa: E402
import reporting  # noqa: E402
import session_record  # noqa: E402

CONFIG = Path("~/.config/orca-strator/config.yaml").expanduser()
PLACE_LOG = Path("~/.config/orca-strator/moves/place.log").expanduser()


def known_accounts():
    """{id: real config dir}, the same lookup as orca-peers: accounts_file, else the folders."""
    found = {}
    reg = None
    try:
        for line in CONFIG.read_text().splitlines():
            m = re.match(r"\s*accounts_file\s*:\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith("#"):
                reg = m.group(1).strip("'\"")
    except OSError:
        pass
    if reg:
        try:
            data = json.loads(Path(reg).expanduser().read_text())
            for ident, a in (data.get("accounts") or {}).items():
                if isinstance(a, dict) and a.get("configDir"):
                    found[ident] = os.path.realpath(os.path.expanduser(a["configDir"]))
        except (OSError, ValueError) as e:
            print(f"Could not read accounts_file {reg} ({e}); looking for config dirs instead.", file=sys.stderr)
    if not found:
        home = Path.home()
        found["default"] = os.path.realpath(home / ".claude")
        for d in sorted(glob.glob(str(home / ".claude-*"))):
            if os.path.isdir(os.path.join(d, "sessions")):
                found[os.path.basename(d)[len(".claude-"):]] = os.path.realpath(d)
    return {k: v for k, v in found.items() if os.path.isdir(v)}


def account_labels():
    """{id: label} from accounts_file (labels are display names; the id stays the key)."""
    reg = None
    try:
        for line in CONFIG.read_text().splitlines():
            m = re.match(r"\s*accounts_file\s*:\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith("#"):
                reg = m.group(1).strip("'\"")
        data = json.loads(Path(reg).expanduser().read_text()) if reg else {}
    except (OSError, ValueError):
        return {}
    return {k: str(a.get("label") or "").strip() for k, a in (data.get("accounts") or {}).items()
            if isinstance(a, dict) and str(a.get("label") or "").strip()}


def resolve_account(name):
    """The account id for an id or a label (case and spaces ignored), so `--account alex` and the
    old `--account workb` reach the same seat. An id always wins over a label, so a label that
    equals another account's id never takes that name. Unknown names come back unchanged."""
    if not name or name in known_accounts():
        return name
    want = "".join(name.split()).lower()
    hits = [k for k, v in account_labels().items() if "".join(v.split()).lower() == want]
    return hits[0] if len(hits) == 1 else name


def account_env(account):
    """The shell prefix that puts the new session on this account. ~/.claude is the default account
    only with the variable unset (Claude Code keeps a different login for it when it is set)."""
    known = known_accounts()
    if account not in known:
        print(f"Unknown account: {account}. Known: {', '.join(sorted(known)) or 'none'}.", file=sys.stderr)
        return None
    if known[account] == os.path.realpath(Path.home() / ".claude"):
        return "unset CLAUDE_CONFIG_DIR && "
    return f"export CLAUDE_CONFIG_DIR={shlex.quote(known[account])} && "


def watch_script(here=None):
    """orca-move's watch.py: ORCA_WATCH_PY, else the sibling plugin. Installed, plugins sit in
    <cache>/<marketplace>/<plugin>/<version>/, so orca-move is two levels above this plugin's
    root and the newest version wins; in the source tree it is <plugins>/orca-move/. None when
    orca-move is not installed."""
    if os.environ.get("ORCA_WATCH_PY") and here is None:
        return os.environ["ORCA_WATCH_PY"] if os.path.exists(os.environ["ORCA_WATCH_PY"]) else None
    root = Path(here or os.path.dirname(os.path.abspath(__file__))).parent  # this plugin's root
    tail = Path("skills/switch/scripts/watch.py")

    def version(path):
        return tuple(int(x) if x.isdigit() else 0 for x in Path(path).parents[3].name.split("."))
    cached = sorted(glob.glob(str(root.parent.parent / "orca-move" / "*" / tail)), key=version)
    if cached:
        return cached[-1]
    source = root.parent / "orca-move" / tail
    return str(source) if source.exists() else None


def current_account_id():
    cur = os.path.realpath(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"))
    return next((k for k, v in known_accounts().items() if v == cur), None)


def seat_check(account):
    """(ok, reason, row, room): whether a new session may start on the account, from watch.py seats.
    ok is None when there is nothing to check against (no orca-move, no quota readings)."""
    script = watch_script()
    if not script:
        return None, "orca-move is not installed, seat not checked", None, []
    try:
        ran = subprocess.run([sys.executable, "-I", script, "seats", "--json"], capture_output=True,
                             text=True, timeout=60)
        rows = json.loads(ran.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return False, f"watch.py seats could not be read ({e})", None, []
    room = [r["account"] for r in rows if r.get("placeable")]
    if account is None:
        return None, "this session's account is not in the accounts list, seat not checked", None, room
    if not any(r.get("age") is not None for r in rows):
        return None, "no account has a quota reading (orca-quota not set up), seat not checked", None, room
    row = next((r for r in rows if r.get("account") == account), None)
    if row is None:
        return False, f"no quota reading for account {account}", None, room
    if not row.get("placeable"):
        return False, f"account {account} is full: {row.get('note') or 'not placeable'}", row, room
    return True, "room", row, room


def log_place(entry):
    try:
        PLACE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(PLACE_LOG, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError as e:
        print(f"Could not write {PLACE_LOG} ({e}).", file=sys.stderr)


def reports_to_line(kind, fleet=None):
    """The line join-lane reads at the end of the prompt, or None when it cannot be made."""
    tail = f" fleet:{fleet}" if fleet else ""
    if kind != "parent":
        return f"reports-to: {kind}{tail}"
    rec = reporting.this_session()
    me = reporting.identity(rec) if rec else None
    if not me or not me["address"]:
        print("Cannot use --reports-to parent: this session's own address was not found. "
              "Run it from inside the parent session.", file=sys.stderr)
        return None
    name = me["name"].replace('"', "'")
    return f'reports-to: parent "{name}" {me["address"]} session:{me["sessionId"]}{tail}'


def state_env(name, state_file, fleet, cwd):
    """{ORCA_*: value} for the new session, or {} when it has no state file."""
    path = state_file
    if not path:
        guess = session_record.state_file_for(name, cwd)
        path = str(guess) if guess and guess.is_file() else None
    if not path:
        return {}
    out = {"ORCA_STATE_FILE": os.path.abspath(os.path.expanduser(path)), "ORCA_ROLE": session_record.role_of(name)}
    if fleet:
        out["ORCA_FLEET"] = fleet
    me = reporting.this_session()
    if me and me.get("name") and session_record.same_line(me["name"], name):
        out["ORCA_PREVIOUS_SESSION"] = me["sessionId"]
    return out


def command(name, prompt, cwd, account_prefix=None, remote_control=True, extra_env=None, autocompact=None):
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    env = f"CLAUDE_CONFIG_DIR={shlex.quote(cfg)} " if cfg and account_prefix is None else ""
    for k, v in sorted((extra_env or {}).items()):
        env += f"{k}={shlex.quote(v)} "
    dev = os.environ.get("CLAUDE_CODE_PLUGIN_DIRS")  # plugins loaded from folders while developing
    if dev:
        env += f"CLAUDE_CODE_PLUGIN_DIRS={shlex.quote(dev)} "
    # `command claude` skips any shell function or alias named claude, so the account stays this one
    # -n always: the name is the session's title in the terminal and the resume picker. The Remote
    # Control name goes in by the flag too (on by default): with Remote Control on by the account
    # setting, -n alone left the phone's list showing an automatic host name.
    rc = f"--remote-control {shlex.quote(name)} " if remote_control else ""
    if autocompact:
        rc += f"--autocompact {int(autocompact)} "
    return (f"cd {shlex.quote(cwd)} && {account_prefix or ''}{env}command claude -n {shlex.quote(name)} "
            f"{rc}{shlex.quote(prompt)}")


def open_tab(line):
    esc = line.replace("\\", "\\\\").replace('"', '\\"')
    r = subprocess.run(["osascript", "-e", f'tell application "Terminal" to do script "{esc}"'],
                       capture_output=True, text=True, timeout=20)
    return r.returncode == 0


VERSION_RE = re.compile(r"^\d+(\.\d+)*$")
REEXEC_ENV = "ORCA_SUCCESSOR_REEXEC"


def _version(name):
    return tuple(int(x) for x in name.split(".")) if VERSION_RE.match(name) else None


def newest_successor(here=None):
    """The successor.py of the highest installed version, when it is newer than this one, else None.
    `here` is this script's path; its grandparent is the version folder, whose parent holds one
    folder per version."""
    here = Path(here or os.path.abspath(__file__))
    vdir = here.parent.parent
    mine = _version(vdir.name)
    if mine is None:
        return None  # a source checkout, not a versioned cache folder
    best, best_v = None, mine
    try:
        siblings = list(vdir.parent.iterdir())
    except OSError:
        return None
    for d in siblings:
        v = _version(d.name)
        if not v or v <= best_v or not complete(d):
            continue
        best, best_v = d / "scripts" / "successor.py", v
    return best


def complete(vdir):
    """A version folder worth switching to: not marked orphaned by the plugin cache, and holding a
    non-empty successor.py with the modules it imports. A half-written or removed copy is skipped,
    so the current script runs instead of failing every handover."""
    if (vdir / ".orphaned_at").exists():
        return False
    scripts = vdir / "scripts"
    try:
        return all((scripts / f).is_file() and (scripts / f).stat().st_size > 0
                   for f in ("successor.py", "names.py", "reporting.py", "session_record.py"))
    except OSError:
        return False


def reexec_newest(argv=None, env=None, execv=os.execv, here=None):
    """Run the newest installed successor.py in place of this one, once. Returns only when it does not."""
    env = os.environ if env is None else env
    argv = sys.argv if argv is None else argv
    if env.get(REEXEC_ENV):
        return None
    me = os.path.abspath(here or __file__)
    newer = newest_successor(me)
    if not newer:
        return None
    print(f"successor.py: running the newer installed copy {newer} (this one is {me}).", file=sys.stderr)
    if not any(a in argv for a in ("--dry-run", "--seats", "--help", "-h")):
        log_place({"event": "reexec", "from": me, "to": str(newer), "at": int(time.time())})
    env[REEXEC_ENV] = me
    execv(sys.executable, [sys.executable, "-I", str(newer), *argv[1:]])
    return newer  # only reached when execv is replaced in a test


def trial_line(line, name, cwd, prompt, fleet=None):
    """The last line of every start: whether the command it actually built carries --autocompact.
    Only the flags count: the match is anchored right after `-n <name>` and `--remote-control <name>`,
    so a name or prompt that mentions the flag never reads as IN."""
    q = re.escape(shlex.quote(name))
    flags = rf"command claude -n {q} (?:--remote-control {q} )?--autocompact (\d+) {re.escape(shlex.quote(prompt))}$"
    m = re.search(flags, line)
    if m:
        return f"compaction trial: IN (--autocompact {m.group(1)})"
    t = session_record.compact_trial(cwd)
    role = session_record.role_of(name)
    if not t:
        why = "no compactTrial in the project config"
    elif role in ("lane", "checker"):
        why = f"a {role} never takes part"
    elif role not in ("admiral", "orchestrator"):
        why = "the name is not an Admiral or orchestrator name (`Admiral #<n>`, `Orchestrator <fleet> #<n>`): rename it"
    else:
        try:
            ok = int(t.get("window") or 0) > 0
        except (TypeError, ValueError, OverflowError):
            ok = False
        if not ok:
            why = "compactTrial window is not a positive number: fix the project config"
        elif role == "orchestrator" and not (fleet or names.fleet_of(name)) and "orchestrator" not in [
                r.lower() for r in (t.get("roles") or []) if isinstance(r, str)]:
            why = "the orchestrator has no fleet: pass --fleet <id> (or use `Orchestrator <fleet> #<n>`)"
        else:
            why = "its role or fleet is not listed in compactTrial"
    return f"compaction trial: OUT ({why})"


def main():
    reexec_newest()
    if sys.argv[1:2] == ["--seats"]:
        script = watch_script()
        if not script:
            print("orca-move is not installed: no seat readings.", file=sys.stderr)
            return 1
        return subprocess.run([sys.executable, "-I", script, "seats", *sys.argv[2:]]).returncode
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--account")
    ap.add_argument("--reports-to", choices=reporting.KINDS)
    ap.add_argument("--fleet")
    ap.add_argument("--state-file")
    ap.add_argument("--remote-control", dest="remote_control", action="store_true", default=True)
    ap.add_argument("--no-remote-control", dest="remote_control", action="store_false")
    ap.add_argument("--any-seat", action="store_true", help="start even on an account the seat check refuses")
    a = ap.parse_args()
    problem = names.label_problem(names.parse(a.name)[2])
    if problem:
        print(f"Not started: {problem}. Name it like `Lane 38 #4 {names.DOT} page access`.", file=sys.stderr)
        return 2
    prefix = None
    if a.account:
        a.account = resolve_account(a.account)
        prefix = account_env(a.account)
        if prefix is None:
            return 2
    prompt = a.prompt
    if a.fleet and not re.match(r"^[a-z][a-z0-9-]{0,23}$", a.fleet):
        print(f"Not started: fleet id '{a.fleet}' must be lowercase letters, digits and dashes.", file=sys.stderr)
        return 2
    if a.reports_to:
        extra = reports_to_line(a.reports_to, a.fleet)
        if extra is None:
            return 2
        prompt = f"{prompt} {extra}"
    elif a.fleet:
        prompt = f"{prompt} fleet:{a.fleet}"
    account = a.account or current_account_id()
    ok, reason, row, room = seat_check(account)
    entry = {"at": int(time.time()), "name": a.name, "account": account, "reason": reason,
             "five": (row or {}).get("five"), "seven": (row or {}).get("seven")}
    if ok is False and not a.any_seat:
        others = [r for r in room if r != account]
        print(f"Not started: {reason}. "
              + (f"Accounts with room: {', '.join(others)} (pass --account <id or label>)." if others
                 else "No account has room: ask the person (--any-seat starts it anyway)."),
              file=sys.stderr)
        if not a.dry_run:
            log_place(dict(entry, decision="refused"))
        return 3
    if ok is None:
        print(f"Note: {reason}.", file=sys.stderr)
    cwd = os.path.abspath(os.path.expanduser(a.cwd))
    line = command(a.name, prompt, cwd, prefix, a.remote_control, state_env(a.name, a.state_file, a.fleet, cwd),
                   session_record.trial_window(a.name, cwd, a.fleet))
    decision = "override" if ok is False else "started"
    trial = trial_line(line, a.name, cwd, prompt, a.fleet)
    if not a.dry_run and os.environ.get("TERM_PROGRAM") == "Apple_Terminal" and open_tab(line):
        log_place(dict(entry, decision=decision))
        print(f"Opened a new Terminal window for {a.name}.")
        print(trial)
        return 0
    if not a.dry_run:  # placed, but only as a command for the person to paste
        log_place(dict(entry, decision=decision, opened=False))
    subprocess.run(["pbcopy"], input=line, text=True)
    print("Could not open a tab here. Paste this in a new terminal tab (it is on the clipboard):")
    print(line)
    print(trial)
    return 0


if __name__ == "__main__":
    sys.exit(main())
