#!/usr/bin/env python3
"""Lane load: is any lane over its queue cap, is any build reported started with no receipt, do
queued orders overlap open branches, and does any `waits:` give a reason that is not allowed?

Why: on 9 Dec 2026 the person asked for "a rule in our skills or project to run things in parallel
if there is no conflict danger or if there are no issues with the sorting and the sequencing."
Work had queued behind busy lanes with no named reason, and builds were reported started that had
no branch. This script makes the rule's checks mechanical, so a status round runs it instead of
judging by eye.

Reads (all paths from `.claude/orca-strator.json`; the project is found as fleets.py finds it):
  - every fleet's orders file (`files.orders`, top level or per fleet). An order is a list line
    (`- `) with `|` fields, the first naming the item id first:
        - IT-14 export button | lane: Lane 38 | files: app/export/, lib/csv.ts | waits: budget
    Optional fields: `lane: <lane name>`, `files: <paths or folders, comma separated>`,
    `waits: <reason>`, `stack on <branch>`. A line whose first field starts with DONE, MERGED,
    DROPPED, CLOSED or MOVED is left out.
  - every lane state file in the state folder (`# State: Lane ...`), its `## Work in flight` rows.
    A row reports a build started when it says started, building, in progress or on it.
  - the claims in fleets.py's claims.json (open `migration` claims).
  - git in `--checkout` (default: the project folder): `git ls-remote --heads origin` and
    `git diff --name-only <base>...<branch head>` for every open remote branch, and
    `git ls-tree -r --name-only <base>` for merged claims. No network writes by default: `--fetch`
    runs one `git fetch --quiet origin` first.

Config keys: `maxQueuedBuildsPerLane` (top level or per fleet, default 0: a busy lane takes no
queued build; queue_gate.py refuses such an order at the send), `singleWriter` (a list of
{name, why}, top level or per fleet).

Output, per fleet:
  OVER CAP <lane>: <n> queued (cap <c>): <items>     move the extra builds to a new or idle lane
  NO RECEIPT <lane> <item>: <row>                     started with no branch, sha or plan path
  OVERLAP <item> <path> with <branch>                 decide: `stack on <branch>` or `waits: overlap with <branch>`
  UNKNOWN WAIT <item>: waits: <value>                 not one of the allowed reasons
  ABANDONED CLAIM <resource> <value> by <who>, <h>h old, no remote branch   (once, for the project)
A claim is abandoned only when no remote branch carries it AND the base branch has no file whose
name starts with its number; a merged claim is reported nowhere and needs no unclaim.
Info lines (no action): `queued <lane>: ...`, `decided <item>: ...`, `no files: line <item>`,
`not fetched <branch>`.

Allowed `waits:` values: `overlap ...`, `single-writer: <name>` (merge-lock, fixture <record>,
production <step>, or a `singleWriter` name), `hold: <rule>`, `budget`, `seat`.

`--checkers` checks the checkers instead (no git): is one checker holding a pile while another is
idle, and are there too few for the queue? Why: one night a single checker held fifteen items while
two others sat idle, because the rule compared the queue with the average per checker, which a
lopsided split passes. It reads:
  - `checkers.queueCommand` (config, optional): a shell command run in the project folder that prints
    the queue, one item per `- ` line, the item id first: `- IT-14 ... | checker: Checker A` (the
    `checker:` field only when a checker has claimed it). Print only items a checker can test now.
    The config file is trusted like any script in the project.
  - `checker: <name>` fields on order lines in every orders file (the Admiral's too).
  - the live checker sessions of this project's shared pool (a checker that reports to one fleet
    only is left out).
Config `checkers.maxQueuedPerChecker` (default 2) is the cap. Output:
  CHECKER UNEVEN <name> holds <n> (cap <c>), idle: <names>: move the tail (<items>)
  CHECKER SHORT queue <n>, live <m>                   more than 3 items per live checker
  CHECKER IDLE <names>: free items <items>            items nobody holds while a checker is idle
  QUEUE UNREADABLE <reason>                           queueCommand failed
  info: `not live <item>: <name>` (its claimant is gone, so the item is free), `free items: ...`
  QA queue <n>, checkers busy <b> / idle <i>          always, for the status line
Idle means the session is idle and holds nothing.

Exit codes: 0 nothing needs action, 1 something does, 2 no config or a bad argument.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves it out
import fleets  # noqa: E402
import names  # noqa: E402
import session_record as sr  # noqa: E402

DONE_WORDS = re.compile(r"^\s*(?:DONE|MERGED|DROPPED|CLOSED|MOVED)\b", re.I)
STARTED = re.compile(r"(?i)(?<!\bnot )(?<!\bnot  )(?<!\bnot-)(?<!\bnot yet )(?<!n't )(?<!\bhas not )(?<!\bnever )"
                     r"\b(?:started|building|in progress|on it)\b")
SHA = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])")
MD_PATH = re.compile(r"(?<![\w/~.])(~?[\w./-]*\.md)\b")
VALIDATOR_RUN = re.compile(r"(?i)\bvalidator\b[^|]*\b(?:SAFE|ENOUGH|verdict|ran|run)\b")
GENERIC_WRITERS = ("merge-lock", "fixture", "production")
ABANDON_HOURS = 24
DEFAULT_CHECKER_CAP = 2
QUEUE_PER_CHECKER = 3
QUEUE_TIMEOUT = 120
CLAIM_RESOURCES = ("migration",)


# ---------- git (tests pass a fake with the same methods) ----------

class Git:
    def __init__(self, checkout, base="origin/main", fetch=False):
        self.checkout, self.base = str(checkout), base
        if fetch:
            self._run("fetch", "--quiet", "origin")

    def _run(self, *args):
        r = subprocess.run(["git", "-C", self.checkout, *args], capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout

    def heads(self):
        """[(sha, branch)] of the remote's branches."""
        code, out = self._run("ls-remote", "--heads", "origin")
        rows = []
        for line in out.splitlines() if code == 0 else []:
            parts = line.split()
            if len(parts) == 2 and parts[1].startswith("refs/heads/"):
                rows.append((parts[0], parts[1][len("refs/heads/"):]))
        return rows

    def changed(self, sha):
        """Files the branch head changes against the base, or None when the commit is not here."""
        code, out = self._run("diff", "--name-only", f"{self.base}...{sha}")
        return [l for l in out.splitlines() if l.strip()] if code == 0 else None

    def base_files(self):
        """Every file name on the base branch (for merged claims)."""
        code, out = self._run("ls-tree", "-r", "--name-only", self.base)
        return [l for l in out.splitlines() if l.strip()] if code == 0 else []

    def has_commit(self, sha):
        return self._run("cat-file", "-e", f"{sha}^{{commit}}")[0] == 0


# ---------- reading ----------

def fields(line):
    return [f.strip() for f in line.lstrip(" -*").split("|")]


def field(parts, key):
    for p in parts[1:]:
        m = re.match(rf"(?i)^{key}\s*:\s*(.*)$", p)
        if m:
            return m.group(1).strip()
    return None


def item_of(first):
    tok = (first.split() or [""])[0]
    return tok.strip(":,.;")


def read_orders(path):
    """Order rows: {item, text, lane, files, waits, stack}."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    out = []
    for line in text.splitlines():
        if not re.match(r"^\s*[-*]\s+\S", line) or "|" not in line:
            continue
        parts = fields(line)
        if DONE_WORDS.match(parts[0]):
            continue
        lane, files, waits = field(parts, "lane"), field(parts, "files"), field(parts, "waits")
        stack = next((re.sub(r"(?i)^stack on\s+", "", p).strip() for p in parts[1:]
                      if re.match(r"(?i)^stack on\s+\S", p)), None)
        if lane is None and files is None and waits is None and stack is None:
            continue
        out.append({"item": item_of(parts[0]), "text": line.strip(), "lane": lane, "waits": waits, "stack": stack,
                    "files": [f.strip() for f in (files or "").split(",") if f.strip()] if files is not None else None})
    return out


def read_lane_states(state_dir):
    """{lane name: [Work in flight rows]} for every lane state file."""
    out = {}
    d = Path(state_dir) if state_dir else None
    if not d or not d.is_dir():
        return out
    for f in sorted(d.glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"(?m)^# State:\s*(.+?)\s*$", text)
        if not m or sr.role_of(m.group(1)) != "lane":
            continue
        rows, inside = [], False
        for line in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
            if line.startswith("## "):
                inside = line.strip().lower() == "## work in flight"
                continue
            if inside and re.match(r"^\s*[-*]\s+\S", line) and not DONE_WORDS.match(fields(line)[0]):
                rows.append(line.strip())
        out[m.group(1)] = rows
    return out


def checker_lines(text):
    """[(item, checker name or None)] of the `- ` lines in a queue print or an orders file."""
    out = []
    for line in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        if re.match(r"^\s*[-*]\s+\S", line):
            parts = fields(line)
            if not DONE_WORDS.match(parts[0]):
                out.append((item_of(parts[0]), field(parts, "checker") or None))
    return out


def read_queue(command, root):
    """([(item, checker)], None) from `checkers.queueCommand`, or ([], why it could not be read)."""
    if not command:
        return [], None
    try:
        r = subprocess.run(command, shell=True, cwd=str(root), capture_output=True, text=True, errors="replace",
                           timeout=QUEUE_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        return [], f"{type(e).__name__}: {command}"
    if r.returncode != 0:
        return [], f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[-200:] or command}"
    return checker_lines(r.stdout), None


def read_handed(cfg, root):
    """[(item, checker)] of every order line with a `checker:` field, in every orders file."""
    paths = [orders for _, orders, _, _ in fleet_list(cfg)]
    paths.append((cfg.get("files") or {}).get("orders"))
    paths.append(((cfg.get("admiral") or {}).get("files") or {}).get("orders"))
    out = []
    for rel in dict.fromkeys(p for p in paths if p):
        try:
            text = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out += [(i, c) for i, c in checker_lines(text) if c]
    return out


def pool_checkers(root):
    """([(name, state)] of the live checkers this project shares, [names of its other live sessions]).
    One fleet's own checker is among the others: it may hold items, but nobody else gives it work."""
    out, others = [], []
    for rec in fleets.live_sessions():
        name = fleets.reporting.identity(rec)["name"]
        if str(sr.project_root(rec.get("cwd"))) != str(Path(root).resolve()):
            continue
        line = fleets.reporting_of(rec["sessionId"])
        if sr.role_of(name) != "checker" or names.asleep(name) or line.get("fleet"):
            others.append(names.awake(name))
            continue
        out.append((names.awake(name), rec.get("status") or ""))
    newest = {}  # during a handover both `Checker A #4` and `#5` are live: the successor counts
    for name, state in out:
        key = sr.base_slug(name)
        if key not in newest or (names.parse(name)[1] or 1) > (names.parse(newest[key][0])[1] or 1):
            newest[key] = (name, state)
    return list(newest.values()), others


def same_lane(a, b):
    la, lb = names.lane_number(a or ""), names.lane_number(b or "")
    if la and lb:
        return la == lb
    return sr.base_slug(a or "") == sr.base_slug(b or "")


def fleet_list(cfg, only=None):
    """[(fleet id, orders path, cap, single-writer names)]."""
    top_cap = cfg.get("maxQueuedBuildsPerLane", 0)
    top_writers = writer_names(cfg.get("singleWriter"))
    top_orders = (cfg.get("files") or {}).get("orders")
    out = []
    fl = cfg.get("fleets") or {}
    for fid, f in (fl.items() if fl else [("default", {})]):
        if only and fid != only:
            continue
        f = f or {}
        orders = (f.get("files") or {}).get("orders") or top_orders
        cap = f.get("maxQueuedBuildsPerLane", top_cap)
        out.append((fid, orders, int(cap if isinstance(cap, int) and cap >= 0 else 0),
                    top_writers | writer_names(f.get("singleWriter"))))
    return out


def writer_names(value):
    out = set()
    for w in value or []:
        name = w.get("name") if isinstance(w, dict) else w
        if isinstance(name, str) and name.strip():
            out.add(name.strip().lower())
    return out


# ---------- checks ----------

def wait_allowed(value, writers):
    v = (value or "").strip().lower()
    if v in ("budget", "seat") or v.startswith("overlap"):
        return True
    if re.match(r"^hold\s*:\s*\S", v):
        return True
    m = re.match(r"^single-writer\s*:\s*(.+)$", v)
    if m:
        name = m.group(1).strip()
        return name.split()[0] in GENERIC_WRITERS or name in writers or name.split()[0] in writers
    return False


def id_in(item, text):
    return bool(item) and re.search(rf"(?i)(?<![A-Za-z0-9]){re.escape(item)}(?![0-9])", text or "") is not None


def has_receipt(item, row, heads, git, root):
    """A remote branch with the item id in its name, or a branch, sha or plan path the row quotes."""
    if any(id_in(item, b) for _, b in heads):
        return True
    names_ = {b for _, b in heads}
    if any(tok.strip("`'\",.;()") in names_ for tok in row.split()):
        return True
    for sha in SHA.findall(row):
        if not re.search(r"\d", sha):
            continue
        if any(h.startswith(sha) for h, _ in heads) or git.has_commit(sha):
            return True
    for p in MD_PATH.findall(row):
        path = Path(os.path.expanduser(p))
        if (path if path.is_absolute() else Path(root) / path).is_file():
            return True
    return bool(VALIDATOR_RUN.search(row))


def overlaps(files, changed):
    hits = []
    for f in files:
        f0 = f.rstrip("/")
        for c in changed:
            if c == f0 or c.startswith(f0 + "/"):
                hits.append(c)
    return hits


def is_migration_path(path):
    """A file inside a migrations folder (docs/adr/0593-...-in-migrations.md is not one)."""
    return "migrations" in [p.lower() for p in path.split("/")[:-1]]


def same_number(file_name, value):
    """`0200_cols.sql` carries claim `200` and `0200`: compare the leading number by value."""
    m = re.match(r"(\d+)", file_name)
    if m and value.isdigit():
        return int(m.group(1)) == int(value)
    return file_name.startswith(value)


def analyse(cfg, root, git, claims=None, now=None, only=None, base_branch="main"):
    """(lines, needs_action)."""
    now = now or time.time()
    heads = [(s, b) for s, b in git.heads() if b != base_branch]
    changed = {}
    info_unfetched = []
    for sha, b in heads:
        c = git.changed(sha)
        if c is None:
            info_unfetched.append(b)
        changed[b] = c or []
    states = read_lane_states(sr.state_dir(str(root)))
    lines, action = [], False
    for fid, orders_rel, cap, writers in fleet_list(cfg, only):
        orders = read_orders(Path(root) / orders_rel) if orders_rel else []
        lines.append(f"Fleet {fid} ({orders_rel or 'no orders file'}), cap {cap} queued build(s) per lane")
        lanes = []
        for o in orders:
            if o["lane"] and not any(same_lane(o["lane"], l) for l in lanes):
                lanes.append(o["lane"])
        for lane in lanes:
            rows = next((r for n, r in states.items() if same_lane(n, lane)), [])
            started = [r for r in rows if STARTED.search(r)]
            in_flight = {item_of(fields(r)[0]) for r in started}
            mine = [o for o in orders if o["lane"] and same_lane(o["lane"], lane) and o["item"] not in in_flight]
            # An order that names why it waits (an allowed `waits:` or `stack on`) is decided, not queued;
            # on a lane with nothing started, the first order is its next build, not a queued one.
            undecided = [o for o in mine if not o["stack"] and not (o["waits"] and wait_allowed(o["waits"], writers))]
            counted = undecided if started else undecided[1:]
            queued = [o["item"] for o in mine]
            if len(counted) > cap:
                lines.append(f"  OVER CAP {lane}: {len(counted)} queued (cap {cap}): {', '.join(o['item'] for o in counted)}")
                action = True
            elif queued:
                lines.append(f"  queued {lane}: {', '.join(queued)}")
            for r in started:
                item = item_of(fields(r)[0])
                if not has_receipt(item, r, heads, git, root):
                    lines.append(f"  NO RECEIPT {lane} {item}: {r[:140]}")
                    action = True
        for o in orders:
            if o["files"] is None:
                if o["lane"]:
                    lines.append(f"  no files: line {o['item']}")
            else:
                for b, c in changed.items():
                    if id_in(o["item"], b):
                        continue  # the order's own branch
                    hits = overlaps(o["files"], c)
                    if not hits:
                        continue
                    decided = (o["stack"] and o["stack"] == b) or (o["waits"] and b in o["waits"])
                    if decided:
                        lines.append(f"  decided {o['item']}: {'stack on ' + b if o['stack'] == b else 'waits: ' + o['waits']}")
                    else:
                        lines.append(f"  OVERLAP {o['item']} {', '.join(sorted(set(hits))[:5])} with {b}")
                        action = True
            if o["waits"] is not None and not wait_allowed(o["waits"], writers):
                lines.append(f"  UNKNOWN WAIT {o['item']}: waits: {o['waits']}")
                action = True
    for b in info_unfetched:
        lines.append(f"not fetched {b}")
    merged_names = None
    for res, bucket in sorted((claims or {}).items()):
        if res not in CLAIM_RESOURCES:
            continue
        for value, c in sorted(bucket.items()):
            if not isinstance(c, dict) or c.get("releasedAt"):
                continue
            age = (now - (c.get("at") or now)) / 3600
            if age < ABANDON_HOURS:
                continue
            backed = any(value in b for _, b in heads) or any(
                same_number(os.path.basename(f), value) for c_ in changed.values() for f in c_
                if is_migration_path(f))
            if not backed:
                if merged_names is None:
                    # Only files in a migrations folder count (docs/adr/0259-x.md is not migration 0259)
                    merged_names = [os.path.basename(f) for f in git.base_files() if is_migration_path(f)]
                backed = any(same_number(n, value) for n in merged_names)
            if not backed:
                lines.append(f"ABANDONED CLAIM {res} {value} by {c.get('by')}, {int(age)}h old, no remote branch "
                             f"(fleets.py unclaim {res} {value})")
                action = True
    return lines, action


def analyse_checkers(cfg, queue, handed, pool, error=None, others=()):
    """(lines, needs_action). queue and handed: [(item, checker or None)]; pool: [(name, state)];
    others: names of live sessions outside the pool, whose claims count as taken."""
    conf = cfg.get("checkers") or {}
    cap = conf.get("maxQueuedPerChecker", DEFAULT_CHECKER_CAP)
    cap = cap if isinstance(cap, int) and not isinstance(cap, bool) and cap >= 0 else DEFAULT_CHECKER_CAP
    lines, action = [], False
    if error:
        lines.append(f"QUEUE UNREADABLE {error}")
        action = True
    by_slug = {sr.base_slug(n): n for n, _ in pool}
    holds = {n: [] for n, _ in pool}
    order = list(dict.fromkeys(i for i, _ in list(queue) + list(handed)))
    taken = set()
    for source in (queue, handed):  # a claim (the check in hand) before a handed item, so the tail never holds it
        for item, checker in source:
            name = checker and by_slug.get(sr.base_slug(checker))
            if name and item not in taken:
                holds[name].append(item)
                taken.add(item)
    elsewhere = {sr.base_slug(n) for n in others}
    for item, who in list(queue) + list(handed):
        if who and sr.base_slug(who) in elsewhere:
            taken.add(item)
    free = [i for i in order if i not in taken]
    for item in free:
        gone = next((c for i, c in list(queue) + list(handed) if i == item and c), None)
        if gone:
            lines.append(f"not live {item}: {gone}")
    idle = [n for n, state in pool if state == "idle" and not holds[n]]
    for n, items in holds.items():
        if len(items) > cap and idle:
            lines.append(f"CHECKER UNEVEN {n} holds {len(items)} (cap {cap}), idle: {', '.join(idle)}: "
                         f"move the tail ({', '.join(items[cap:])})")
            action = True
    if len(order) > QUEUE_PER_CHECKER * len(pool):
        lines.append(f"CHECKER SHORT queue {len(order)}, live {len(pool)}")
        action = True
    if free and idle:
        lines.append(f"CHECKER IDLE {', '.join(idle)}: free items {', '.join(free)}")
        action = True
    elif free:
        lines.append(f"free items: {', '.join(free)}")
    count = "?" if error else len(order)
    lines.append(f"QA queue {count}, checkers busy {len(pool) - len(idle)} / idle {len(idle)}")
    return lines, action


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lane load: queue caps, start receipts, files: overlaps with open "
                                             "branches, wait reasons and abandoned claims, per fleet. Exit 1 when "
                                             "anything needs action.")
    ap.add_argument("--project", help="the project folder (default: as fleets.py finds it)")
    ap.add_argument("--fleet", help="only this fleet")
    ap.add_argument("--checkout", help="the git checkout of the code repo (default: the project folder)")
    ap.add_argument("--base", default="origin/main", help="the default branch ref to diff against")
    ap.add_argument("--fetch", action="store_true", help="run `git fetch --quiet origin` first (off by default)")
    ap.add_argument("--no-fetch", action="store_true", help=argparse.SUPPRESS)  # the default since 0.5.78
    ap.add_argument("--checkers", action="store_true", help="check the checkers instead: an uneven split, too few")
    a = ap.parse_args(argv)
    root = fleets.command_project(a.project)
    if not fleets.has_config(root):
        print(f"lane_load: no .claude/orca-strator.json in {root}", file=sys.stderr)
        return 2
    cfg = fleets.project_config(root)
    if a.checkers:
        queue, error = read_queue((cfg.get("checkers") or {}).get("queueCommand"), root)
        pool, others = pool_checkers(root)
        lines, action = analyse_checkers(cfg, queue, read_handed(cfg, root), pool, error, others)
        print("\n".join(lines))
        print("ACTION NEEDED" if action else "Nothing needs action.")
        return 1 if action else 0
    claims = fleets.read(fleets.project_dir(root) / "claims.json", {})
    git = Git(os.path.expanduser(a.checkout or root), a.base, fetch=a.fetch)
    lines, action = analyse(cfg, root, git, claims, only=a.fleet, base_branch=a.base.split("/", 1)[-1])
    print("\n".join(lines))
    print("ACTION NEEDED" if action else "Nothing needs action.")
    return 1 if action else 0


if __name__ == "__main__":
    sys.exit(main())
