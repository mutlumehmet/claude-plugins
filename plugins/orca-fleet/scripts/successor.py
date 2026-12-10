#!/usr/bin/env python3
"""Start a fresh Claude Code session that takes over from this one, in a new Terminal.app tab.

A handover starts a NEW session (never a fork): it gets an empty context and reads the handover
note as its first prompt. It runs in the given folder and, unless --account says otherwise, in the
same account as this session (the same CLAUDE_CONFIG_DIR). The same script starts a new lane.

Usage: successor.py --name "<Lane 4 #4 · page access>" --prompt "<first prompt>" [--cwd <folder>] [--dry-run]
                    [--account <id>] [--reports-to orchestrator|parent|independent|admiral] [--fleet <id>]
                    [--no-remote-control] [--any-seat] [--model <name>]
       successor.py --seats [--json] [--skill-version <x>] [--skill <name>]
       successor.py --seats --rollup [--fleet <id>] [--skill-version <x>]   the fixed roll-up block
       successor.py --seats --rollup --log [--skill-version <x>]   the same, also appended to the
                    Admiral's roll-up log (session_record.rollup_log_dir); last line `LOGGED <time> <path>`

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

--model <name> starts the new session on that model (`claude --model <name>`, an alias such as
`sonnet` or a full model id). The new session gets ORCA_MODEL, and a later start from it whose name
continues its line (a handover) keeps the same model unless --model says otherwise. Without --model
and with no inherited ORCA_MODEL, the account's default model is used, as before.

Lane number: before anything opens, a lane name (`Lane [<fleet>] <N> ...`) claims lane <N> in the
project's fleets claims (the same store as `fleets.py claim lane <N>`). A new lane (no #n, or #1)
is refused with exit 4 when another lane holds that number; a successor (#2 and up) keeps its own
number, and a claim made by a non-lane session (the orchestrator or Admiral that starts the lane)
counts as the lane's. --dry-run checks without writing.

Seat check: before anything opens, the target account (--account, else this session's own) is
checked with orca-move's `watch.py seats --json`, the same reading the five-hour watcher uses. An
account that is not placeable (its 5-hour use at or over place_stop_percent, its 7-day use at or
over place_weekly_stop_percent (70% by default), or no fresh reading) is refused with exit 3, and the message names the accounts that do
have room; nothing opens. --any-seat starts it anyway (for the person). Every decision, started or
refused, is one JSON line in ~/.config/orca-strator/moves/place.log (not on --dry-run). Without
orca-move installed, or when no account has a quota reading at all (orca-quota not set up), it says
so and starts as before. `successor.py --seats [--json]` prints that seat table by itself.

Filling forecast: `--seats` also keeps each account's 5-hour readings for the current window in
~/.config/orca-strator/seats-history.json (a missing or broken file starts over; a new reset time
or a lower reading starts the window's history again). From the reading about an hour back (at
least 10 minutes back) it works out the rate per hour and when 5-hour use reaches 100%. An account
is FILLING when that comes before its reset, or when its 5-hour use is within 15 points of
place_stop_percent (default 75, so from 60%). Under such a row it prints one `FILLING:` line naming
the placeable, not filling accounts of the same family to move its busy sessions to, largest
first, or, when there is none, that the person must be asked. --json adds `rate5h`, `capsAt`,
`filling` and `action` to each row.

Stale skill: a running session keeps the skill text it loaded at start, while this script is
always the newest installed copy. `--skill-version <x>` (the version in the session's own "Base
directory for this skill" path) prints `STALE SKILL: ...` when x is older than this plugin's
installed version, with the SKILL.md to read again (`--skill <name>`, else the one for ORCA_ROLE).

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
import hashlib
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
SEATS_HISTORY = Path("~/.config/orca-strator/seats-history.json").expanduser()
FILLING_MARGIN = 15  # points under place_stop_percent where an account counts as filling
MIN_GAP_S = 600  # a rate needs a reading at least this much older
RATE_SPAN_S = 3600  # and uses the oldest one within this span
ROLE_SKILLS = {"admiral": "admiral", "orchestrator": "conduct", "lane": "join-lane", "checker": "join-checker"}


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


def model_for(name, model):
    """The model for the new session: --model when given, else this session's own ORCA_MODEL when the
    new name continues its line (a handover), so a session started on a lighter model hands over on it."""
    if model:
        return model
    inherited = os.environ.get("ORCA_MODEL")
    if not inherited:
        return None
    me = reporting.this_session()
    if me and me.get("name") and session_record.same_line(me["name"], name):
        return inherited
    return None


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


def command(name, prompt, cwd, account_prefix=None, remote_control=True, extra_env=None, autocompact=None,
            model=None):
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
    if model:
        rc += f"--model {shlex.quote(model)} "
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
    flags = (rf"command claude -n {q} (?:--remote-control {q} )?--autocompact (\d+) "
             rf"(?:--model (?:'[^']*'|[^ ]+) )?{re.escape(shlex.quote(prompt))}$")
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

def place_stop_percent():
    """orca-move's place_stop_percent from the shared config, read the way watch.py reads it."""
    return orca_move_percent("place_stop_percent", 75)


def orca_move_percent(key, default):
    """A percent setting of orca-move's from the shared config (1 to 100), else the default."""
    n = default
    try:
        for line in CONFIG.read_text().splitlines():
            if line.lstrip().startswith("#") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            if k.strip() == key:
                v = re.split(r"\s+#", v, maxsplit=1)[0].strip().strip("'\"")
                try:
                    got = int(float(v))
                except (TypeError, ValueError, OverflowError):
                    continue
                if 0 < got <= 100:
                    n = got
    except OSError:
        pass
    return n


def load_history(path=None):
    try:
        data = json.loads(Path(path or SEATS_HISTORY).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_history(hist, path=None):
    path = Path(path or SEATS_HISTORY)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # sessions may run --seats at once
        tmp.write_text(json.dumps(hist))
        os.replace(tmp, path)
    except OSError:
        pass


def record_reading(entry, five, at, reset):
    """One account's history after this reading: {"reset": ts|None, "samples": [[at, five], ...]}.
    A changed (or absent) reset time, or a reading lower than the last, starts the window again."""
    entry = entry if isinstance(entry, dict) else {}
    samples = [s for s in entry.get("samples") or []
               if isinstance(s, list) and len(s) == 2 and all(isinstance(x, (int, float)) for x in s)]
    old = entry.get("reset")
    same = reset is not None and isinstance(old, (int, float)) and abs(reset - old) < 120
    if not same or (samples and five < samples[-1][1]):
        samples = []
    if not samples or at >= samples[-1][0] + 60:  # the same reading read again only jitters by a second
        samples.append([at, five])
    samples = [s for s in samples if s[0] >= at - 5 * 3600][-48:]
    return {"reset": reset, "samples": samples}


def rate_per_hour(samples, at, five):
    """Points per hour from the oldest reading within the last hour that is at least 10 minutes
    old (else the newest older one); None without such a reading."""
    older = [s for s in samples if s[0] <= at - MIN_GAP_S]
    if not older:
        return None
    recent = [s for s in older if s[0] >= at - RATE_SPAN_S]
    ref = recent[0] if recent else older[-1]
    return (five - ref[1]) * 3600 / (at - ref[0])


def forecast(five, rate, at, reset, stop):
    """(filling, caps_at): when 5-hour use reaches 100% at this rate (None if it is not rising),
    and whether the account is filling: capped before its reset, or within FILLING_MARGIN of stop."""
    caps = None
    if five >= 100:
        caps = at
    elif rate is not None and rate > 0:
        caps = at + (100 - five) / rate * 3600
    filling = five >= stop - FILLING_MARGIN or (caps is not None and reset is not None and caps < reset)
    return filling, caps


def shown_name(row):
    label = row.get("label")
    return row["account"] if not label or label == row["account"] else f"{label} ({row['account']})"


def seat_forecasts(rows, now, hist_path=None, stop=None):
    """Adds rate5h, capsAt, filling and action to each row, saves the readings, returns
    {account: FILLING line}."""
    stop = place_stop_percent() if stop is None else stop
    hist = load_history(hist_path)
    hm = lambda t: time.strftime("%H:%M", time.localtime(t))  # noqa: E731
    for r in rows:
        r.update(rate5h=None, capsAt=None, filling=False, action=None)
        five, age = r.get("five"), r.get("age")
        if not isinstance(five, (int, float)) or not isinstance(age, (int, float)) or not r.get("account"):
            continue
        at, reset = now - age, r.get("fiveReset")
        entry = record_reading(hist.get(r["account"]), five, at, reset)
        hist[r["account"]] = entry
        rate = rate_per_hour(entry["samples"], at, five)
        filling, caps = forecast(five, rate, at, reset, stop)
        r.update(rate5h=None if rate is None else round(rate, 1), capsAt=caps, filling=filling)
    save_history(hist, hist_path)
    lines = {}
    for r in rows:
        if not r["filling"]:
            continue
        five, rate, caps, reset = r["five"], r["rate5h"], r["capsAt"], r.get("fiveReset")
        bits = [f"5h {int(five)}%"]
        if rate is not None:
            bits.append(f"{rate:+.0f}/h")
        if five >= 100:
            bits.append("capped now")
        elif caps is not None and reset:
            bits.append(f"caps about {hm(caps)}, {'before' if caps < reset else 'after'} the {hm(reset)} reset")
        elif caps is not None:
            bits.append(f"caps about {hm(caps)}")
        else:
            where = "at or over" if five >= stop else f"within {FILLING_MARGIN} points of"
            bits.append(f"{where} the {stop}% place stop")
        targets = sorted((t for t in rows if t is not r and t.get("placeable") and not t["filling"]
                          and (not r.get("family") or not t.get("family") or t["family"] == r["family"])),
                         key=lambda t: (t.get("five") or 0, t.get("seven") or 0))
        if targets:
            act = (f"Move its busy sessions now to {', '.join(shown_name(t) for t in targets)}, largest first;"
                   " start nothing here.")
        else:
            until = f" until {hm(reset)}" if reset else ""
            act = ("No other account is placeable and not filling: start nothing here and ask the person"
                   f" (allow starts past the weekly stop{until}, or let its sessions pause{until}).")
        r["action"] = act
        lines[r["account"]] = f"FILLING: {', '.join(bits)}. {act}"
    return lines


def plugin_version(here=None):
    root = Path(here or os.path.abspath(__file__)).parent.parent
    try:
        v = json.loads((root / ".claude-plugin" / "plugin.json").read_text()).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return str(v) if v else None


def stale_skill_line(loaded, skill=None, here=None, env=None):
    """The STALE SKILL warning when the session's skill text is older than this installed plugin."""
    if not loaded:
        return None
    env = os.environ if env is None else env
    installed = plugin_version(here)
    mine, new = _version(str(loaded).strip().lstrip("v")), _version(installed or "")
    if mine is None:
        return f"--skill-version {loaded} is not a version (expected something like 0.5.30): stale check skipped."
    if new is None or mine >= new:
        return None
    root = Path(here or os.path.abspath(__file__)).parent.parent
    skill = skill or ROLE_SKILLS.get(env.get("ORCA_ROLE", ""))
    path = root / "skills" / skill / "SKILL.md" if skill else root / "skills" / "<your role>" / "SKILL.md"
    return f"STALE SKILL: this session loaded orca-fleet {loaded}, installed is {installed}. Read {path} before acting."


def seats_main(argv):
    """--seats: the seat table from watch.py, a FILLING line under each filling account, and the
    STALE SKILL check."""
    args, opts = [], {}
    i = 0
    while i < len(argv):
        if argv[i] in ("--skill-version", "--skill", "--fleet"):
            opts[argv[i]] = argv[i + 1] if i + 1 < len(argv) else None
            i += 2
            continue
        args.append(argv[i])
        i += 1
    as_json = "--json" in args
    rollup = "--rollup" in args
    log = "--log" in args
    args = [a for a in args if a not in ("--rollup", "--log")]
    stale = None if rollup else stale_skill_line(opts.get("--skill-version"), opts.get("--skill"))
    if stale:
        print(stale, file=sys.stderr if as_json else sys.stdout)
    script = watch_script()
    if not script:
        print("orca-move is not installed: no seat readings.", file=sys.stderr)
        return 1
    try:
        ran = subprocess.run([sys.executable, "-I", script, "seats", "--json"], capture_output=True,
                             text=True, timeout=60)
        rows = json.loads(ran.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        rows = None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        if rollup:
            body = ["ACTION SEATS UNREAD: watch.py seats gave no readings: fix orca-quota before any placement",
                    "SEAT none: no readings"]
            digest = hashlib.sha1("\n".join(body).encode()).hexdigest()[:8]
            lines = [f"{ROLLUP_HEAD} 0 {digest}"] + body + [f"{ROLLUP_END} {digest}"]
            print("\n".join(lines))
            if log:
                print(log_rollup(lines))
            return 1
        return subprocess.run([sys.executable, "-I", script, "seats", *args]).returncode  # the table as before
    notes = seat_forecasts(rows, time.time())
    if rollup:
        return rollup_main(rows, notes, opts, log)
    if as_json:
        print(json.dumps(rows, indent=2))
        return 0
    try:
        text = subprocess.run([sys.executable, "-I", script, "seats"], capture_output=True, text=True, timeout=60)
        out, code = text.stdout, text.returncode
    except (OSError, subprocess.SubprocessError):
        out, code = "", 1
    lines = out.splitlines()
    if len(lines) == len(rows):
        for r, line in zip(rows, lines):
            print(line)
            if r.get("account") in notes:
                print(f"  {notes[r['account']]}")
    else:
        print(out, end="")
        for r in rows:
            if r.get("account") in notes:
                print(f"  {r['account']}: {notes[r['account']]}")
    return code


# ---------- the roll-up block (--seats --rollup) ----------

ROLLUP_HEAD = "SEATS"
ROLLUP_END = "END SEATS"
LOG_HEAD = "## Roll-up"
DEFAULT_MAX_ORCH = 3


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def live_by_account(accounts=None, records_dir=None, freshness_dir=None):
    """{account: [{name, role, fleet, sessionId, version}]} of live sessions, from each config
    dir's sessions/*.json (the pid record Claude Code keeps), one entry per process. `version` is
    the orca-fleet version the session loaded, from the freshness hook's state (None before 0.5.74)."""
    accounts = known_accounts() if accounts is None else accounts
    records_dir = Path(records_dir) if records_dir else session_record.RECORDS_DIR
    freshness_dir = Path(freshness_dir or Path("~/.config/orca-strator/freshness").expanduser())
    out, seen = {}, set()
    for acct, cfg in sorted(accounts.items()):
        for f in sorted(glob.glob(os.path.join(cfg, "sessions", "*.json"))):
            try:
                rec = json.loads(Path(f).read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(rec, dict) or not rec.get("sessionId") or not _pid_alive(rec.get("pid")):
                continue
            key = (rec["sessionId"], rec.get("pid"))
            if key in seen:
                continue
            seen.add(key)
            try:
                orca = json.loads((records_dir / f"{os.path.basename(rec['sessionId'])}.json").read_text())
            except (OSError, ValueError):
                orca = {}
            name = rec.get("name") or orca.get("name") or rec["sessionId"][:8]
            if orca.get("copiedFrom") and orca.get("name") and session_record.is_branch_title(name):
                name = orca["name"]  # a seat-move copy: the fleet name it took over, not "(Branch)"
            try:
                fr = json.loads((freshness_dir / f"{os.path.basename(rec['sessionId'])}.json").read_text())
                version = Path(fr.get("root") or "").name or None
            except (OSError, ValueError, AttributeError):
                version = None
            out.setdefault(acct, []).append({
                "name": name, "sessionId": rec["sessionId"], "fleet": orca.get("fleet") or names.fleet_of(name),
                "role": orca.get("role") or session_record.role_of(name), "version": version})
    return out


def max_orchestrators(cwd=None):
    root = session_record.project_root(cwd or os.getcwd())
    try:
        cfg = json.loads((root / session_record.CONFIG_NAME).read_text()) if root else {}
        n = int(((cfg.get("seats") or {}).get("maxOrchestratorsPerAccount")) or DEFAULT_MAX_ORCH)
    except (OSError, ValueError, TypeError, AttributeError):
        n = DEFAULT_MAX_ORCH
    return n if n > 0 else DEFAULT_MAX_ORCH


def _pct(v):
    return f"{int(v)}%" if isinstance(v, (int, float)) else "unread"


def _names(sessions, fleet=None):
    pick = [s for s in sessions if not fleet or s.get("fleet") == fleet]
    return ", ".join(s["name"] for s in pick) or "none"


def rollup_block(rows, notes, live, weekly_stop, move_at, max_orch, stale=None, installed=None, fleet=None):
    """The fixed roll-up block: header, ACTION lines first, one SEAT line per account, end line.
    The header carries the account count and a hash of the lines under it, so a pasted block can be
    checked whole."""
    actions = []
    if stale:
        actions.append(f"ACTION STALE: {stale}")
    for r in rows:
        acct, shown = r.get("account"), shown_name(r)
        sessions = live.get(acct, [])
        seven = r.get("seven")
        past = isinstance(seven, (int, float)) and seven >= weekly_stop
        if r.get("move") and sessions:
            actions.append(f"ACTION MOVE {shown}: 7d {_pct(seven)} at or over {move_at}%: move every live session "
                           f"off it, sessions with crons first: {_names(sessions, fleet)}")
        elif past and sessions:
            actions.append(f"ACTION PAST WEEKLY STOP {shown}: 7d {_pct(seven)} at or over {weekly_stop}%: start "
                           f"nothing here; move these at their next quiet point or say why not: {_names(sessions, fleet)}")
        if acct in notes:
            actions.append(f"ACTION FILLING {shown}: {notes[acct].split(': ', 1)[-1]}")
        orch = [s for s in sessions if s.get("role") == "orchestrator"]
        if len(orch) > max_orch and not past and not r.get("move"):  # past the stop, every session moves anyway
            # Which ones move is decided here, so each orchestrator can tell whether it is named:
            # sleeping ones move first (marked with the sleep sign); the first awake ones by name stay.
            asleep = [s for s in orch if names.SLEEP in s["name"]]
            awake = [s for s in orch if s not in asleep]
            stay = sorted(awake, key=lambda s: s["name"])[:max_orch] if len(awake) >= max_orch else \
                awake + sorted(asleep, key=lambda s: s["name"])[:max_orch - len(awake)]
            go = [s for s in orch if s not in stay]
            actions.append(f"ACTION ORCHESTRATORS {shown}: {len(orch)} live, limit {max_orch}: move these "
                           f"{len(go)}: {_names(go)}; stay: {_names(stay)}")
    if installed:
        behind = [s for ss in live.values() for s in ss
                  if s.get("version") and s["version"] != installed and (not fleet or s.get("fleet") == fleet)
                  and (_version(s["version"]) or ()) < (_version(installed) or ())]
        unknown = [s for ss in live.values() for s in ss if not s.get("version") and s.get("role") != "solo"
                   and (not fleet or s.get("fleet") == fleet)]
        for s in behind:
            actions.append(f"ACTION STALE PLUGIN {s['name']}: orca-fleet {s['version']} < {installed}: "
                           "/reload-plugins or a seat move")
        if unknown:
            actions.append(f"ACTION STALE PLUGIN unknown for {len(unknown)} fleet session(s) without the freshness "
                           f"hook (before 0.5.74): reload each once: {_names(unknown)}")
    seats = []
    for r in rows:
        sessions = live.get(r.get("account"), [])
        orch = sum(1 for s in sessions if s.get("role") == "orchestrator")
        state = "placeable" if r.get("placeable") else f"NOT placeable ({r.get('note') or 'full'})"
        age = r.get("age")
        old = (f", reading {int(age // 60)} min old" if isinstance(age, (int, float)) and r.get("fresh") is False
               else "")
        seats.append(f"SEAT {shown_name(r)}: 7d {_pct(r.get('seven'))}, 5h {_pct(r.get('five'))}, {state}, "
                     f"{len(sessions)} live ({orch} orchestrator{'s' if orch != 1 else ''}){old}")
    body = (actions or ["ACTION none"]) + seats
    digest = hashlib.sha1("\n".join(body).encode()).hexdigest()[:8]
    return [f"{ROLLUP_HEAD} {len(rows)} {digest}" + (f" fleet {fleet}" if fleet else "")] + body + [f"{ROLLUP_END} {digest}"]


def log_rollup(lines, cwd=None, now=None):
    """Append the block to today's roll-up log (UTC) under its own `## Roll-up <time>` heading.
    Returns the line to print: `LOGGED <time> <path>`, which rollup_check.py reads, or why not."""
    folder = session_record.rollup_log_dir(cwd or os.getcwd())
    if folder is None:
        return "LOG FAILED: no .claude/orca-strator.json at or above this folder: run it from the project"
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    path = folder / f"{at[:10]}.md"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n{LOG_HEAD} {at}\n\n" + "\n".join(lines) + "\n\n")
    except OSError as e:
        return f"LOG FAILED: {e}"
    return f"LOGGED {at} {path}"


def rollup_main(rows, notes, opts, log=False):
    stale = stale_skill_line(opts.get("--skill-version"), opts.get("--skill"))
    lines = rollup_block(rows, notes, live_by_account(), orca_move_percent("place_weekly_stop_percent", 70),
                         orca_move_percent("move_weekly_percent", 92), max_orchestrators(), stale,
                         plugin_version(), opts.get("--fleet"))
    print("\n".join(lines))
    if log:
        print(log_rollup(lines))
    return 0


def lane_claim(name, cwd, fleet=None, dry=False, fleets_mod=None):
    """Claim the lane number of `name` before its session opens. None when it is ours, or the name
    is not a lane; else the reason it is refused. Ours: the number is free; or held by this same
    lane (same number and label, in the same fleet or one of the two without a fleet, so a re-run or
    a move to the fleet pattern passes); or held by a successor chain (#2 and up keeps its own
    number, any label, any fleet: a lane can move fleets at a handover); or claimed in advance by a non-lane session (the orchestrator or Admiral
    starting it) for the same fleet (or with no fleet named). A claim that passes is rewritten to
    this lane's name, so the next lane with the number is refused. `dry` reads only. Why: lane
    numbers are unique across a project's fleets, and the claim step lived only in skill text."""
    num = names.lane_number(name)
    if num is None:
        return None
    fl = fleets_mod
    if fl is None:
        import fleets as fl
    try:
        root = fl.project_root(cwd)
        if not isinstance(root, str) or not root:
            return None
        d = fl.ROOT / f"{re.sub(r'[^a-z0-9]+', '-', os.path.basename(root).lower()).strip('-') or 'project'}-" \
            f"{hashlib.sha1(root.encode()).hexdigest()[:8]}"
    except Exception as e:  # no project: nothing to claim against
        print(f"Note: lane number not claimed ({e}).", file=sys.stderr)
        return None
    base, n, label = names.parse(name)
    mine = fleet or names.fleet_of(name)

    def ours(entry):
        by = entry.get("by") or ""
        theirs = entry.get("fleet") or names.fleet_of(by)
        same_fleet = not theirs or not mine or theirs == mine
        if by == name:
            return same_fleet
        if names.lane_number(by) is None:  # claimed in advance by an orchestrator or the Admiral
            return same_fleet
        if (n or 1) >= 2:  # a successor keeps its own number, also when it moves to another fleet
            return True
        return same_fleet and names.parse(by)[2] == label and (names.parse(by)[1] or 1) == 1

    def decide(data, write):
        bucket = data.setdefault("lane", {})
        held = [v for v in bucket if v.isdigit() and int(v) == int(num)]
        for v in held:
            if not ours(bucket[v] or {}):
                return f"lane {num} is taken by {bucket[v].get('by')} (fleets.py claims lane); pick the next free number"
        if write:
            for v in held:
                del bucket[v]
            bucket[str(int(num))] = {"by": name, "fleet": mine, "at": fl.now()}
            fl.write(d / "claims.json", data)
        return None

    if dry:
        return decide(fl.read(d / "claims.json", {}), False) if d.exists() else None
    d = fl.project_dir(root)
    with fl.locked(d):
        return decide(fl.read(d / "claims.json", {}), True)


def main():
    reexec_newest()
    if sys.argv[1:2] == ["--seats"]:
        return seats_main(sys.argv[2:])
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
    ap.add_argument("--model", help="model for the new session (passed as claude --model), e.g. sonnet")
    a = ap.parse_args()
    if a.model and not re.match(r"^[A-Za-z0-9][A-Za-z0-9._\[\]-]{0,63}$", a.model):
        print(f"Not started: model '{a.model}' is not a model name or alias.", file=sys.stderr)
        return 2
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
    taken = lane_claim(a.name, os.path.abspath(os.path.expanduser(a.cwd)), a.fleet, a.dry_run)
    if taken:
        print(f"Not started: {taken}.", file=sys.stderr)
        return 4
    cwd = os.path.abspath(os.path.expanduser(a.cwd))
    model = model_for(a.name, a.model)
    env = state_env(a.name, a.state_file, a.fleet, cwd)
    if model:
        env["ORCA_MODEL"] = model  # a handover from the new session keeps the same model
    line = command(a.name, prompt, cwd, prefix, a.remote_control, env,
                   session_record.trial_window(a.name, cwd, a.fleet), model)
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
