#!/usr/bin/env python3
"""Merge hold: a PreToolUse hook on Bash that refuses a merge while someone else holds the merge lock.

The fleets' merge lock (`fleets.py lock take`) used to be advisory: nothing stopped a session that
skipped it, or one started in another project folder that never saw it. This hook makes it binding.

Refused (exit 2, the holder, the PR, the minutes left and the way out on stderr):
- `gh pr merge ...` (also `--auto`, which would merge later; `--disable-auto` is let through),
- `gh api` with method PUT on `.../repos/<owner>/<repo>/pulls/<N>/merge`,
- `gh api graphql` whose query (inline, or a `query=@file` or `--input` file) holds
  `mergePullRequest`, `enablePullRequestAutoMerge` or `enqueuePullRequest`,
while ANY unexpired `merge.lock` under the fleets folder (every project, since a session started in
another checkout reads another project folder) blocks it:
- a job lock (taken with `--job`, no session) blocks every session;
- a session lock blocks every session but its holder (or the holder's seat-moved copy);
- an old lock with neither blocks every session whose name is not its `by`;
- a lock that records a repo blocks only merges into that repo. The target repo is read only from the
  command text (`--repo`, `-R`, a PR URL, the api path); with none, or when the command also changes
  folder or sets GH_REPO, GH_HOST or `git -C`, the target is unknown and every lock blocks.
Commands are found past the wrappers the kill guard knows (env, sudo, timeout, nice, xargs, find
-exec, watch, ...), by basename (`/opt/homebrew/bin/gh`), inside `bash -c`, `eval` and a heredoc fed
to a shell; `python -c` and similar strings, and text piped into a shell, are scanned by pattern.

A pass: `fleets.py lock pass --pr <N> --words "<the person's exact words>"` lets exactly that repo and
PR through once (repo and PR must be known from the command); the hook spends it and logs it in the
lock's project folder (passes.log).

Known gaps (README): the GitHub web button and apps; curl or another HTTP client; a command word built
at run time (`G=gh; $G ...`, `$(echo gh) ...`) or a whole command in a variable (`bash -c "$CMD"`); a
script language calling gh in list form; a shell reading a file (`sh script.sh`, `bash < file`); gh
aliases and extensions; ssh to another machine; any seat that does not load orca-fleet.

Never breaks a Bash call on its own error: an exception lets the command through and goes to stderr.
"""

import contextlib
import fcntl
import json
import os
import re
import shlex
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(os.environ.get("ORCA_FLEETS_DIR") or "~/.config/orca-strator/fleets").expanduser()
PASS_TTL_MIN = 120
MUTATIONS = ("mergePullRequest", "enablePullRequestAutoMerge", "enqueuePullRequest")
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
SCRIPTERS = {"python", "python3", "node", "perl", "ruby", "osascript"}
SIMPLE_WRAPPERS = {"sudo", "doas", "env", "command", "builtin", "exec", "nohup", "nice", "caffeinate", "time",
                   "xargs", "watch", "stdbuf", "chronic", "unbuffer", "arch", "parallel", "ionice", "chrt"}
FILE_WRAPPERS = {"flock", "script"}  # options, then one file argument, then the command
TRANSPARENT = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "time"}
CONTROL = set(";&|()")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
UNKNOWN_CTX = re.compile(r"(?:^|[\s;&|(`])(?:cd|pushd)(?:\s|$)|\bGH_REPO=|\bGH_HOST=|\bgit\s+-C\b")
SHELL_PIPE = re.compile(r"\|\s*(?:\S*/)?(?:sudo\s+)?(?:bash|sh|zsh|dash|ksh|fish)\b(?!\s+-c)")
PR_URL = re.compile(r"^(?:https?://)?(?:[\w.-]+/)?([\w.-]+)/([\w.-]+)/pull/(\d+)(?:[/?#].*)?$")
API_MERGE = re.compile(r"pulls/([^/]+)/merge/?(?:\?.*)?$")
API_PATH = re.compile(r"^(?:https?://[^/]+)?/?(?:api/v3/)?repos/([\w.-]+)/([\w.-]+)/pulls/(\d+)/merge/?(?:\?.*)?$")
# Value-taking options of `gh pr merge` and `gh api`, so their values are not read as the positional.
PR_MERGE_VALUED = {"--repo", "-R", "--body", "-b", "--body-file", "-F", "--subject", "-t",
                   "--match-head-commit", "--author-email", "-A"}
API_VALUED = {"-X", "--method", "-H", "--header", "-f", "--raw-field", "-F", "--field", "--input", "-q", "--jq",
              "-t", "--template", "--hostname", "--cache", "-p", "--preview"}


# ---------- small helpers ----------

def now():
    return int(time.time())


def norm_repo(r):
    """owner/repo, lower case, from `o/r`, `HOST/o/r`, a URL or with `.git`; None when it is not one."""
    if not r or re.search(r"[$`{}*~:\\]", str(r)):  # a variable, glob or placeholder: not a literal repo
        return None
    s = re.sub(r"^[a-z]+://", "", str(r).strip().lower()).rstrip("/")
    s = re.sub(r"\.git$", "", s)
    parts = [p for p in s.split("/") if p]
    if len(parts) >= 3 and "." in parts[0]:
        parts = parts[1:]
    return f"{parts[0]}/{parts[1]}" if len(parts) == 2 else None


def read(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write(path, data):
    fd, tmp = tempfile.mkstemp(dir=Path(path).parent)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


@contextlib.contextmanager
def locked(d):
    """The same writer lock fleets.py takes for every file in a project's directory."""
    with open(Path(d) / ".write.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def log_pass(d, event, rec, **more):
    line = dict(rec, event=event, at=now(), **more)
    with open(Path(d) / "passes.log", "a") as f:
        f.write(json.dumps(line) + "\n")


def copied_from(sid):
    try:
        base = Path(os.environ.get("ORCA_RECORDS_DIR") or "~/.config/orca-strator/records").expanduser()
        return json.loads((base / f"{os.path.basename(sid)}.json").read_text()).get("copiedFrom")
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def my_name():
    fake = os.environ.get("ORCA_FLEETS_TEST_NAME")  # tests only
    if fake:
        return fake
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import reporting
        rec = reporting.this_session()
        return reporting.identity(rec).get("name") if rec else None
    except Exception:
        return None


# ---------- finding merges in a command ----------

class Merge:
    def __init__(self, form, repo=None, pr=None):
        self.form, self.repo, self.pr = form, norm_repo(repo) if repo else None, pr

    def __repr__(self):
        return f"Merge({self.form}, {self.repo}, {self.pr})"


def _commands(cmd):
    lex = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    lex.commenters = ""
    out, cur = [], []
    for tok in lex:
        if set(tok) <= CONTROL:
            if cur:
                out.append(cur)
            cur = []
            continue
        cur.append(tok)
    if cur:
        out.append(cur)
    return out


def _base(w):
    return os.path.basename(w).lower()


def _unwrap(words):
    """Past assignments, keywords and wrappers to the real command. Returns (words, nested) where nested
    is a list of ("shell", text) or ("scan", text) to look inside."""
    nested = []
    i = 0
    while i < len(words):
        w = words[i]
        b = _base(w)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or w in TRANSPARENT:
            i += 1
            continue
        if b in SIMPLE_WRAPPERS:
            i += 1
            while i < len(words) and (words[i].startswith("-") or words[i].isdigit()
                                      or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[i])):
                i += 2 if words[i] in ("-n", "-I", "-u", "-C") else 1
            continue
        if b in FILE_WRAPPERS:
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1  # the lock file or typescript file
            continue
        if b in ("timeout", "gtimeout"):
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-s", "-k", "--signal", "--kill-after") else 1
            i += 1  # the duration
            continue
        if b == "find":
            for j, x in enumerate(words):
                if x in ("-exec", "-execdir", "-ok"):
                    rest = words[j + 1:]
                    end = next((k for k, y in enumerate(rest) if y in (";", "+", "\\;")), len(rest))
                    return _unwrap(rest[:end])
            return [], nested
        if b in SHELLS:
            for j in range(i + 1, len(words)):
                x = words[j]
                if x.startswith("<<<"):  # here-string fed to the shell
                    nested.append(("shell", x[3:] or (words[j + 1] if j + 1 < len(words) else "")))
                    return [], nested
                if re.match(r"^-[a-z]*c[a-z]*$", x) and j + 1 < len(words):
                    nested.append(("shell", words[j + 1]))
                    return [], nested
            return [], nested
        if b == "eval":
            nested.append(("shell", " ".join(words[i + 1:])))
            return [], nested
        if b in SCRIPTERS:
            nested.append(("scan", " ".join(words[i + 1:])))
            return [], nested
        return words[i:], nested
    return [], nested


def _opt_value(args, names):
    """Value of the first option in names, in `--x v`, `--x=v` or `-Xv` form; None when absent."""
    for j, x in enumerate(args):
        for n in names:
            if x == n and j + 1 < len(args):
                return args[j + 1]
            if n.startswith("--") and x.startswith(n + "="):
                return x[len(n) + 1:]
            if len(n) == 2 and not n.startswith("--") and x.startswith(n) and len(x) > 2 and not x.startswith("--"):
                return x[2:]
    return None


def _positionals(args, valued):
    out, skip = [], False
    for x in args:
        if skip:
            skip = False
            continue
        if x.startswith("-"):
            if x in valued:
                skip = True
            continue
        out.append(x)
    return out


def _graphql_text(args, cwd):
    """The text of a graphql call's fields and files. A file that cannot be read gives None (unknown)."""
    texts = []
    for j, x in enumerate(args):
        val = None
        if x in ("-f", "-F", "--field", "--raw-field", "--input") and j + 1 < len(args):
            val = args[j + 1]
        elif x.startswith(("--field=", "--raw-field=", "--input=")):
            val = x.split("=", 1)[1]
        elif re.match(r"^-[fF].+", x):
            val = x[2:]
        if val is None:
            continue
        name = x.lstrip("-").split("=")[0]
        path = val if name in ("input",) else (val.split("=", 1)[1] if "=" in val else "")
        if path.startswith("@") or name == "input":
            p = path[1:] if path.startswith("@") else path
            if p == "-":
                return None
            try:
                full = p if os.path.isabs(p) else os.path.join(cwd or os.getcwd(), p)
                with open(full, errors="replace") as f:
                    texts.append(f.read(65536))
            except OSError:
                return None
        else:
            texts.append(val)
    return " ".join(texts)


def _opaque(args):
    """True when a graphql field value is not a readable document: a bare $VAR, $(...) or backticks. A real
    document has braces, and its own GraphQL variables ($n) are part of it."""
    for j, x in enumerate(args):
        val = args[j + 1] if x in ("-f", "-F", "--field", "--raw-field") and j + 1 < len(args) else (
            x.split("=", 1)[1] if x.startswith(("--field=", "--raw-field=")) else (
                x[2:] if re.match(r"^-[fF].+", x) else None))
        if val is None:
            continue
        if not val.startswith("query="):  # other fields carry shell variables in ordinary reads
            continue
        v = val.split("=", 1)[1]
        # GraphQL's own variables are $name, never ${...}: a ${VAR} is the shell's, so unreadable
        if "$(" in v or "${" in v or "`" in v or (re.search(r"\$", v) and "{" not in v):
            return True
    return False


def _backticks(text):
    """Bodies of backtick substitutions outside single quotes (inside them a backtick runs nothing)."""
    out, quote, start = [], None, None
    for i, ch in enumerate(text):
        if start is None and ch in "'\"" and quote in (None, ch):
            quote = None if quote == ch else ch  # a ' inside "..." is an ordinary character, and the reverse
        elif ch == "`" and quote != "'":
            if start is None:
                start = i + 1
            else:
                out.append(text[start:i])
                start = None
    return out


PROC_SUB = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?(?:bash|sh|zsh|dash|ksh|fish|source|\.)\s+<\(")
EVAL = re.compile(r"(?:^|[\s;&|(])eval\b")
GRAPHQL_CALL = re.compile(r"\bgh\b[^;&|\n]*\bapi\b[^;&|\n]*graphql\b")


def _gh(args, cwd):
    """Merges in one gh call's arguments (after `gh`)."""
    while args and args[0].startswith("-"):  # global flags, rare
        args = args[1:]
    # A subcommand built from a variable, array or "$@" cannot be read: count it as a merge, target unknown.
    if args and ("$" in args[0] or (args[0] == "pr" and len(args) > 1 and "$" in args[1])):
        return [Merge("gh <subcommand from a variable>")]
    if len(args) >= 2 and args[0] == "pr" and args[1] == "merge":
        rest = args[2:]
        if "--disable-auto" in rest:
            return []
        repo = _opt_value(rest, ["--repo", "-R"])
        pos = _positionals(rest, PR_MERGE_VALUED)
        pr = None
        if pos:
            m = PR_URL.match(pos[0])
            if m:
                url_repo = f"{m.group(1)}/{m.group(2)}"
                # gh takes the repo from the URL; a --repo that disagrees makes the target unknown
                repo = url_repo if not repo or norm_repo(repo) == norm_repo(url_repo) else "$unknown"
                pr = int(m.group(3))
            elif pos[0].lstrip("#").isdigit():
                pr = int(pos[0].lstrip("#"))
        return [Merge("gh pr merge", repo, pr)]
    if args and args[0] == "api":
        rest = args[1:]
        pos = _positionals(rest, API_VALUED)
        if not pos:
            return []
        if re.sub(r"^(?:https?://[^/]+)?/*(?:api/)?", "", pos[0]).rstrip("/") == "graphql":
            text = _graphql_text(rest, cwd)
            # A query that is a variable or a command substitution cannot be read: treat it as a merge.
            if text is None or any(m in text for m in MUTATIONS) or _opaque(rest):
                return [Merge("gh api graphql")]
            return []
        method = (_opt_value(rest, ["--method", "-X"]) or "").upper()
        put = method == "PUT" or "$" in method or "`" in method  # a method from a variable may be PUT
        tail = API_MERGE.search(pos[0])
        if put and tail:
            # gh fills {owner}/{repo} and :owner/:repo from the folder's remote: only a literal path names the repo
            m = API_PATH.match(pos[0])
            n = tail.group(1)
            return [Merge("gh api PUT pulls/N/merge", f"{m.group(1)}/{m.group(2)}" if m else None,
                          int(n) if n.isdigit() else None)]
        if put and re.search(r"[$`]", pos[0]):  # the whole path from a variable
            return [Merge("gh api PUT <path from a variable>")]
    return []


SCAN = [
    (re.compile(r"(?:^|[\s;&|(`'\"])(?:\S*/)?gh\s+pr\s+merge\b([^\n;&|'\"]*)"), "gh pr merge"),
    (re.compile(r"(?:^|[\s;&|(`'\"])(?:\S*/)?gh\s+api\b[^\n;&|]*?pulls/(\d+)/merge"), "gh api PUT pulls/N/merge"),
    (re.compile("|".join(MUTATIONS)), "gh api graphql"),
]


def scan_text(text):
    """Pattern scan for code that is not a shell command (python -c, a pipe into sh, an unreadable command)."""
    out = []
    for rx, form in SCAN:
        for m in rx.finditer(text):
            if form == "gh pr merge":
                tail = m.group(1)
                if "--disable-auto" in tail:
                    continue
                n = re.search(r"(?:^|\s)#?(\d+)\b", tail)
                out.append(Merge(form, None, int(n.group(1)) if n else None))
            elif form == "gh api PUT pulls/N/merge":
                out.append(Merge(form, None, int(m.group(1))))
            else:
                out.append(Merge(form))
    return out


def find_merges(cmd, cwd=None, depth=0):
    """Every merge the command would run. The target repo is None unless the command text names it."""
    if depth > 4:
        return scan_text(cmd)
    merges = []
    body_less = cmd
    for m in HEREDOC.finditer(cmd):
        opener = cmd[:m.start()].rsplit("\n", 1)[-1]
        if re.search(r"(?:^|[\s;&|(])(?:\S*/)?(?:sudo\s+)?(?:bash|sh|zsh|dash|ksh|fish)\b", opener) or \
                re.search(r"\b(?:python3?|node|perl|ruby)\b", opener):
            merges += find_merges(m.group(3), cwd, depth + 1) if re.search(r"\b(?:bash|sh|zsh|dash|ksh|fish)\b", opener) \
                else scan_text(m.group(3))
        body_less = body_less.replace(m.group(3), "")
    if SHELL_PIPE.search(body_less) or PROC_SUB.search(body_less) or EVAL.search(body_less):
        merges += scan_text(body_less)  # text fed to a shell, a process substitution or eval: scan it
    try:
        cmds = _commands(body_less)
    except ValueError:
        return merges + scan_text(body_less)
    for words in cmds:
        real, nested = _unwrap(words)
        for kind, text in nested:
            merges += find_merges(text, cwd, depth + 1) if kind == "shell" else scan_text(text)
        if real and _base(real[0]) == "gh":
            merges += _gh(real[1:], cwd)
    for inner in _backticks(body_less):  # backtick command substitution
        merges += find_merges(inner, cwd, depth + 1)
    if not any(m.form == "gh api graphql" for m in merges) and GRAPHQL_CALL.search(cmd) \
            and any(x in cmd for x in MUTATIONS):
        merges.append(Merge("gh api graphql"))  # a merge mutation named anywhere next to gh (a variable, say)
    if UNKNOWN_CTX.search(cmd):
        for m in merges:
            m.repo = None
    return merges


# ---------- deciding ----------

def live_locks():
    out = []
    for p in sorted(ROOT.glob("*/merge.lock")):
        h = read(p, None)
        if isinstance(h, dict) and isinstance(h.get("expiresAt"), (int, float)) and h["expiresAt"] > now() \
                and h.get("by"):
            out.append((p.parent, h))
    return out


def holder(h, sid, name_fn):
    if h.get("job"):
        return False
    if h.get("session"):
        return bool(sid) and (h["session"] == sid or h["session"] == copied_from(sid))
    return h.get("by") == name_fn()


def blocks(h, merge):
    lrepo = norm_repo(h.get("repo"))
    return not (lrepo and merge.repo and lrepo != merge.repo)


def find_pass(dirs, merge):
    """(dir, index) of an open pass for this repo and PR in the given project dirs, or None."""
    if not merge.pr or not merge.repo:
        return None
    for d in dirs:
        passes = read(d / "passes.json", [])
        if not isinstance(passes, list):
            continue
        for i, p in enumerate(passes):
            if not isinstance(p, dict) or p.get("usedAt") or p.get("expiresAt", 0) <= now():
                continue
            prepo = norm_repo(p.get("repo"))
            if p.get("pr") == merge.pr and (prepo is None or prepo == merge.repo):
                return d, i
    return None


def spend(d, i, merge, sid):
    with locked(d):
        passes = read(d / "passes.json", [])
        if not isinstance(passes, list) or i >= len(passes) or passes[i].get("usedAt"):
            return False
        passes[i]["usedAt"] = now()
        passes[i]["usedBySession"] = sid
        write(d / "passes.json", passes)
        log_pass(d, "used", passes[i], form=merge.form)
    return True


def refusal(d, h, merge, others):
    left = max(0, (h["expiresAt"] - now()) // 60)
    kind = f"job {h['job']}" if h.get("job") else ("session" if h.get("session") else "no session recorded")
    target = f"{merge.repo or 'a repo the command does not name'} #{merge.pr or '?'}"
    root = h.get("root")
    proj = f'--project "{root}"' if root else f"--project <the project folder of {d.name}>"
    pr = merge.pr or "<N>"
    lines = [
        f"orca-fleet merge hold: refused ({merge.form}, {target}).",
        f"The merge lock is held by {h['by']} ({kind}, project {d.name})"
        f"{' for #' + str(h['pr']) if h.get('pr') else ''}{' on ' + h['repo'] if h.get('repo') else ''}, {left} min left.",
    ]
    if others:
        lines.append("Also held: " + "; ".join(f"{o['by']} ({od.name})" for od, o in others) + ".")
    lines.append("Wait until it lifts (fleets.py lock show), or ask the person. An urgent fix gets a one-PR pass "
                 "with their exact words, never a relayed yes:")
    lines.append(f'  fleets.py {proj} lock pass --pr {pr} --words "<their exact words>" --by "<your name>"')
    if not merge.repo or not merge.pr:
        lines.append("A pass matches only a known repo and PR: add --repo <owner/repo> and the PR number to the "
                     "merge command, and do not change folder in the same command.")
    if h.get("job"):
        lines.append("A job lock lets no session through and is never broken; it lifts by its job or its expiry.")
    return "\n".join(lines)


def check(cmd, sid, cwd=None, name_fn=my_name):
    """None to let the command run, or the refusal text. Spends a pass when one opens a merge."""
    if not re.search(r"\bgh\b|" + "|".join(MUTATIONS), cmd):
        return None
    merges = find_merges(cmd, cwd)
    if not merges:
        return None
    locks = live_locks()
    if not locks:
        return None
    name_cache = []

    def name():
        if not name_cache:
            name_cache.append(name_fn())
        return name_cache[0]

    to_spend = []
    for merge in merges:
        blocking = [(d, h) for d, h in locks if blocks(h, merge) and not holder(h, sid, name)]
        if not blocking:
            continue
        # Every blocking lock needs a pass written in its own project: one project's pass never opens another's lock.
        found = [find_pass([d], merge) for d, _ in blocking]
        if all(found) and not any(f in [(d, i) for d, i, _ in to_spend] for f in found):
            to_spend += [(f[0], f[1], merge) for f in found]
            continue
        missing = [(d, h) for (d, h), f in zip(blocking, found) if not f]
        if not missing:  # every lock has a pass, but an earlier merge in this command already claims it
            return "orca-fleet merge hold: refused. This command merges the same PR twice; a pass opens one merge."
        d, h = missing[0]
        return refusal(d, h, merge, [x for x in blocking if x[0] != d])
    for d, i, merge in to_spend:
        if not spend(d, i, merge, sid):
            return "orca-fleet merge hold: refused. The pass for this PR was spent by another merge a moment ago."
    return None


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if not isinstance(data, dict) or data.get("tool_name") not in (None, "Bash"):
            return 0
        cmd = (data.get("tool_input") or {}).get("command")
        if not isinstance(cmd, str):
            return 0
        why = check(cmd, data.get("session_id"), data.get("cwd"))
        if why:
            print(why, file=sys.stderr)
            return 2
    except Exception:
        print("orca-fleet merge hold: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
