#!/usr/bin/env python3
"""Item back-links: every item a merged PR names carries a line about that PR.

Why: a lane built one item's ask under another item's PR. The PR body named both items, but the
lane wrote the merge only onto its own item's row; the other row kept its old stage, and a later
status answer read that row and told the person the fix was not live when it was.

The project config (`.claude/orca-strator.json`) names the item log:
    "itemLog": {"file": "<path from the project root>", "idPattern": "<regex of one item id>"}
optionally with "section": "<heading text>" to read only that section of the log, and `repo`
names the repository.

Which items a PR names (word-bounded matches of idPattern): when its body has an `Items:` line
(also `Delivers:`), only the ids on those lines; else the ids in its title and in its body's first
paragraph (headings skipped), where a PR states what it delivers. Later sections (background,
follow-ups, "not in this PR") name other items in passing and are not read; `--whole-body` reads
them. An item's rows are the lines of the log (or its section) whose first table cell is the id,
else the lines that start with it; ONE row that mentions the PR is enough. A row mentions the PR
when it holds `#<N>` (not followed by a digit) or the first 7 characters of its merge commit.

Usage:
    item_backlinks.py --hook                   PreToolUse hook on SendMessage: refuses a message that
                                               reports `merged #<N>` while an item that PR names has no
                                               line about it (see hook_main)
    item_backlinks.py --pr <N>                 one PR (run before a merge report)
    item_backlinks.py [--since <YYYY-MM-DD|48h>]   PRs merged since then (default 48h; the roll-up)
    --prs-json <file>   PRs as JSON (a list of {number, title, body, mergeCommit:{oid}}) instead of gh
    --log <file>        the item log to read instead of the config's (for a history run)
Receipts: the same hook (and the Stop check `receipts` on replies) also holds a message that says an
item is started or being built ("IT-14 started", "building P142", "on it: IT-7") with no receipt in
it: a 7+ character hex sha, a branch-like `<word>/<word>` token, or a path ending `.md`. Item ids are
the config's `itemLog.idPattern` plus the generic `<letters>-<digits>` form. A started word after
"not", "n't" or "never" does not count. At most RECEIPT_MAX_HOLDS holds per message text (a counter
keyed by a hash of the text), so the check can never loop. Why: a lane reported builds as started
that had no branch, and the orchestrator could not tell a stalled order from a running one
(orca-fleet conduct, "Started means a receipt").

Output: `MISSING <id> #<N> <title>` per item row with no line about the PR, `NO ROW <id> #<N>` per id
with no row in the log (a warning). Exit 1 when anything is MISSING, 0 when nothing is, 2 on a
config or gh error, or when gh returned as many PRs as the limit (the window was cut short).
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def load_config(cwd=None, session_id=None):
    """The project config: at or above cwd, else at or above the folder this session started in (a
    lane often merges from a worktree of another repo, which has no fleet config)."""
    import session_record as sr
    root = sr.project_root(cwd or os.getcwd())
    if not root:
        launch = None
        try:
            if session_id:
                launch = (sr.load(session_id) or {}).get("cwd")
            if not launch:
                import reporting
                launch = (reporting.this_session() or {}).get("cwd")
        except Exception:
            launch = None
        root = sr.project_root(launch) if launch else None
    if not root:
        return None, {}
    cfg = json.loads((Path(root) / ".claude" / "orca-strator.json").read_text())
    return Path(root), cfg


def ids_in(text, pattern):
    rx = re.compile(rf"(?<![A-Za-z0-9_])(?:{pattern})(?![A-Za-z0-9_])")
    seen = []
    for m in rx.finditer(text or ""):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    return seen


def rows_for(lines, item):
    cell = re.compile(rf"^\s*\|\s*{re.escape(item)}\s*\|")
    rows = [l for l in lines if cell.match(l)]
    if rows:
        return rows
    start = re.compile(rf"^\W*{re.escape(item)}(?![A-Za-z0-9_])")
    return [l for l in lines if start.match(l)]


def mentions(row, number, sha):
    if re.search(rf"#{number}(?!\d)", row):
        return True
    return bool(sha and len(sha) >= 7 and sha[:7] in row)


HEADING = re.compile(r"(?m)^#{1,6}\s")


ITEMS_LINE = re.compile(r"(?im)^\W*(?:items|delivers)\s*:\s*(.+)$")
LIMIT = 1000


def named_ids(pr, pattern, whole_body=False):
    body = pr.get("body") or ""
    lines = ITEMS_LINE.findall(body)
    if lines:
        return ids_in("\n".join(lines), pattern)
    scope = body if whole_body else first_section(body)
    return ids_in(f"{pr.get('title') or ''}\n{scope}", pattern)


def section_lines(log_text, section=None):
    lines = log_text.splitlines()
    if not section:
        return lines
    out, inside, level = [], False, 0
    for l in lines:
        m = re.match(r"^(#{1,6})\s+(.*?)\s*$", l)
        if m:
            if inside and len(m.group(1)) <= level:
                break
            if m.group(2).strip().lower() == section.strip().lower():
                inside, level = True, len(m.group(1))
                continue
        if inside:
            out.append(l)
    return out


def first_section(body):
    """The body's first paragraph of prose (headings skipped): the PR's own statement of what it
    delivers, without the lists, background, follow-ups and "not in this PR" sections that name
    other items in passing."""
    for block in re.split(r"\n\s*\n", body or ""):
        text = "\n".join(l for l in block.splitlines() if not HEADING.match(l)).strip()
        if text:
            return text
    return ""


def check(prs, log_text, pattern, whole_body=False, section=None):
    lines = section_lines(log_text, section)
    missing, no_row = [], []
    for pr in prs:
        n = pr.get("number")
        sha = ((pr.get("mergeCommit") or {}).get("oid")) or ""
        for item in named_ids(pr, pattern, whole_body):
            rows = rows_for(lines, item)
            if not rows:
                no_row.append((item, n))
            elif not any(mentions(r, n, sha) for r in rows):
                missing.append((item, n, pr.get("title") or ""))
    return missing, no_row


def _since(value):
    if not value:
        value = "48h"
    m = re.fullmatch(r"(\d+)h", value)
    if m:
        t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=int(m.group(1)))
        return t.strftime("%Y-%m-%dT%H:%M:%SZ")
    return value


def fetch_prs(repo, pr=None, since=None):
    fields = "number,title,body,mergeCommit,mergedAt"
    if pr:
        out = subprocess.run(["gh", "pr", "view", str(pr), "--repo", repo, "--json", fields],
                             capture_output=True, text=True, check=True).stdout
        data = json.loads(out)
        return [data] if data.get("mergedAt") else []
    out = subprocess.run(["gh", "pr", "list", "--repo", repo, "--state", "merged", "--limit", str(LIMIT),
                          "--search", f"merged:>={_since(since)}", "--json", fields],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


MERGED = re.compile(r"(?i)\bmerged\s+(?:PR\s+)?#(\d+)")
WAIVED = re.compile(r"(?im)^\W*back-?links?\s*:\s*(.+)$")
HOOK_REASON = ("Merge report held: {gaps}. The PR names these items but their rows in {log} say nothing "
               "about it. Write a dated line on each row first (what the PR delivered for that item, and its "
               "stage move as the project's rules say), then send again. If an id is only mentioned, not "
               "delivered, add a line to the message 'Back-links: <id> mentioned only, not delivered'.")


def merge_gaps(msg, cwd=None, session_id=None):
    """For a text that reports `merged #N`: the items those PRs name with no line about them, minus
    ids waived by a `Back-links:` line; (gaps, log file). Empty when nothing applies."""
    numbers = sorted({int(n) for n in MERGED.findall(msg or "")})
    if not numbers:
        return [], None
    root, cfg = load_config(cwd, session_id)
    log_cfg = cfg.get("itemLog") or {}
    if not root or not (log_cfg.get("file") and log_cfg.get("idPattern") and cfg.get("repo")):
        return [], None
    log_text = (root / log_cfg["file"]).read_text(encoding="utf-8", errors="replace")
    waived = set(ids_in("\n".join(WAIVED.findall(msg)), log_cfg["idPattern"]))
    gaps = []
    for n in numbers[:5]:
        missing, _ = check(fetch_prs(cfg["repo"], pr=n), log_text, log_cfg["idPattern"],
                           section=log_cfg.get("section"))
        gaps += [f"{item} has no line about #{num}" for item, num, _ in missing if item not in waived]
    return gaps, log_cfg["file"]


# ---------- receipts on "started" reports ----------

STARTED_WORD = re.compile(r"(?i)\b(?:started|starting|building|on it|now on)\b")
NEGATED = re.compile(r"(?i)(?:\bnot|n't|\bnever|\byet to be)\s+(?:\w+\s+)?$")
GENERIC_ID = r"[A-Z][A-Za-z0-9]*-[0-9]+[a-z]?"
RECEIPT = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])|(?<![\w/])[A-Za-z][\w.-]*/[\w.-]*[A-Za-z0-9][\w./-]*"
                     r"|[\w./~-]+\.md\b")
RECEIPT_REASON = ("Start report held: {items} reported started with no receipt. Add the pushed branch and its sha "
                  "(or, for plan-first work, the plan file path or the validator run), then send again; if it is "
                  "not started yet, say so instead. (Receipt hold {n} of {max}.)")
RECEIPT_MAX_HOLDS = 2
RECEIPT_DIR = Path(os.environ.get("ORCA_RECEIPT_HOLDS_DIR") or "~/.config/orca-strator/receipt-holds").expanduser()


def _id_pattern(cwd=None, session_id=None):
    try:
        _, cfg = load_config(cwd, session_id)
    except (OSError, ValueError):
        cfg = {}
    own = ((cfg or {}).get("itemLog") or {}).get("idPattern")
    return f"(?:{own})|(?:{GENERIC_ID})" if own else GENERIC_ID


def _strip_quoted(text):
    """Code blocks, inline code and `>` lines are quotes (a relayed message, a draft), not claims."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))


def started_without_receipt(text, pattern):
    """Item ids the text reports started or being built, when the text carries no receipt."""
    raw = text or ""
    if RECEIPT.search(raw):
        return []
    body = _strip_quoted(raw)
    rx = re.compile(rf"(?<![A-Za-z0-9_])(?:{pattern})(?![A-Za-z0-9_])")
    found = []
    for m in STARTED_WORD.finditer(body):
        if NEGATED.search(body[max(0, m.start() - 30):m.start()]):
            continue
        line_start = body.rfind("\n", 0, m.start()) + 1
        line_end = body.find("\n", m.end())
        window = body[max(line_start, m.start() - 60):(line_end if line_end != -1 else len(body))][:200]
        for item in rx.findall(window):
            if item not in found:
                found.append(item)
    return found


def _hold_count(text, bump=False):
    key = hashlib.sha1((text or "").strip().encode()).hexdigest()[:16]
    path = RECEIPT_DIR / f"{key}.json"
    try:
        n = int(json.loads(path.read_text()).get("holds") or 0)
    except (OSError, ValueError, AttributeError):
        n = 0
    if bump:
        try:
            RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"holds": n + 1, "at": int(time.time())}))
            for old in RECEIPT_DIR.glob("*.json"):  # keep the folder small
                if time.time() - old.stat().st_mtime > 2 * 86400:
                    old.unlink()
        except OSError:
            pass
    return n


def receipt_reason(text, cwd=None, session_id=None):
    """The hold reason for a start report with no receipt, or None (also once the holds are spent)."""
    if not STARTED_WORD.search(text or ""):
        return None
    items = started_without_receipt(text, _id_pattern(cwd, session_id))
    if not items:
        return None
    n = _hold_count(text)
    if n >= RECEIPT_MAX_HOLDS:
        return None
    _hold_count(text, bump=True)
    return RECEIPT_REASON.format(items=", ".join(items[:5]), n=n + 1, max=RECEIPT_MAX_HOLDS)


def check_reply_receipt(data, ctx):
    """For stop_checks.CHECKS: a fleet session's own reply that reports an item started with no
    receipt is held like the SendMessage report."""
    import session_record as sr
    rec = ctx["record"]
    if (rec.get("role") or sr.role_of(rec.get("name") or "")) == "solo":
        return None
    return receipt_reason(ctx["reply"](), data.get("cwd"), data.get("session_id"))


def check_reply(data, ctx):
    """For stop_checks.CHECKS: a final reply of a session that talks to the person and reports
    `merged #N` is held like a SendMessage merge report."""
    import session_record as sr
    rec = ctx["record"]
    if (rec.get("role") or sr.role_of(rec.get("name") or "")) not in ("orchestrator", "admiral", "solo") \
            or not rec.get("stateFile"):
        return None
    reply = ctx["reply"]()
    if not MERGED.search(reply or ""):
        return None
    gaps, log = merge_gaps(reply, data.get("cwd"), data.get("session_id"))
    return HOOK_REASON.format(gaps="; ".join(gaps[:6]), log=log) if gaps else None


def hook_main(stdin_text):
    """PreToolUse on SendMessage: exit 2 with a reason when the message reports `merged #N` and an
    item #N names has no line about it, or reports an item started with no receipt. Anything
    unexpected (no config, gh down) lets it through."""
    data = json.loads(stdin_text or "{}")
    if not isinstance(data, dict) or data.get("tool_name") not in (None, "SendMessage"):
        return 0, None
    msg = (data.get("tool_input") or {}).get("message")
    if not isinstance(msg, str):
        return 0, None
    gaps, log = merge_gaps(msg, data.get("cwd"), data.get("session_id"))
    if gaps:
        return 2, HOOK_REASON.format(gaps="; ".join(gaps[:6]), log=log)
    why = receipt_reason(msg, data.get("cwd"), data.get("session_id"))
    return (2, why) if why else (0, None)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--since")
    ap.add_argument("--prs-json")
    ap.add_argument("--log")
    ap.add_argument("--repo")
    ap.add_argument("--whole-body", action="store_true",
                    help="read ids from the whole body, not only the title and its first section")
    args = ap.parse_args(argv)
    if args.hook:
        try:
            code, why = hook_main(sys.stdin.read())
            if why:
                print(why, file=sys.stderr)
            return code
        except BaseException:  # never break a send on an error of this check
            import traceback
            print("orca-fleet item back-links: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
            return 0
    try:
        root, cfg = load_config()
        if not root:
            print("item_backlinks: no .claude/orca-strator.json at or above this folder", file=sys.stderr)
            return 2
        log_cfg = cfg.get("itemLog") or {}
        pattern = log_cfg.get("idPattern")
        log_path = Path(args.log) if args.log else (root / log_cfg["file"] if log_cfg.get("file") else None)
        if not pattern or not log_path:
            print("item_backlinks: the config has no itemLog {file, idPattern}", file=sys.stderr)
            return 2
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        if args.prs_json:
            prs = json.loads(Path(args.prs_json).read_text())
        else:
            repo = args.repo or cfg.get("repo")
            if not repo:
                print("item_backlinks: no repo (config `repo` or --repo)", file=sys.stderr)
                return 2
            prs = fetch_prs(repo, args.pr, args.since)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(f"item_backlinks: {e}", file=sys.stderr)
        return 2
    if len(prs) >= LIMIT:
        print(f"item_backlinks: gh returned {len(prs)} PRs, the limit: the window was cut short; use a later --since",
              file=sys.stderr)
        return 2
    missing, no_row = check(prs, log_text, pattern, args.whole_body, log_cfg.get("section"))
    for item, n, title in missing:
        print(f"MISSING {item} #{n} {title[:100]}")
    for item, n in no_row:
        print(f"NO ROW {item} #{n}")
    print(f"{len(prs)} merged PR(s) read, {len(missing)} missing back-link(s), {len(no_row)} id(s) with no row")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
