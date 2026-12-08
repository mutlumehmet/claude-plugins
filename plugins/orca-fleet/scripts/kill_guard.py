#!/usr/bin/env python3
"""Kill guard: a PreToolUse hook on Bash that refuses kills that can reach more than the one
process meant. Only an exact PID is a safe target.

Refused (exit 2, the reason and the safe route on stderr):
- every `pkill` and `killall`, in any letter case (the disk ignores case, so PKILL runs pkill), at a
  command position, behind any wrapper or interpreter (sudo, env, nice, timeout, watch, find -exec,
  xargs, eval, bash/sh/zsh -c, python -c, ...), through a variable (`P=pkill; $P ...`) or in a
  heredoc fed to a shell. They never take a PID: they take a pattern. On macOS they also stop
  reading options at the pattern, so `pkill -f "cat" -P $$` reads `-P $$` as patterns.
- `kill` whose target is 0 or negative (a process group, or with -1 every process you own).
- `kill` whose targets come from a name search in the same command (`kill $(pgrep x)`,
  `pids=$(pgrep x); kill $pids`, `for p in $(pgrep x); do kill $p; done`, `pgrep x | xargs kill`).

Allowed: `kill <pid>`, `kill -9 <pid>`, `kill $!`, `kill %1`, `kill $PID` with no name search in the
command, and any mention of the names as data (`grep pkill`, `git commit -m "... pkill ..."`, a
heredoc fed to cat or git). TaskStop is a harness tool, not Bash, so it is never seen here.

Why: one session ran `pkill -f "cat" -P $$` to stop a background job; macOS read `-P $$` as patterns
and `cat` matched every app under /Applications, and every app on the Mac quit (browser, Docker,
file sync, chat). Stop a background job by TaskStop, or list with `pgrep -fl` and
`kill <exact pid>` after `ps -p <pid> -o command` shows it is the one.

Never breaks a Bash call on its own error: an exception lets the command through and goes to
stderr.
"""

import json
import os
import re
import shlex
import sys
import traceback

NAMES = ("pkill", "killall")
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
INTERPRETERS = SHELLS | {"eval", "python", "python3", "node", "perl", "ruby", "osascript", "xargs", "find",
                         "watch", "timeout", "sudo", "env", "nohup", "nice", "exec", "command", "time",
                         "caffeinate", "script", "expect", "parallel"}
# Commands whose words are data: a mention of pkill in their arguments runs nothing.
DATA_FIRST = {"grep", "egrep", "fgrep", "rg", "ag", "echo", "printf", "git", "gh", "sed", "awk", "cat",
              "head", "tail", "less", "more", "wc", "man", "which", "type", "whatis", "apropos", "tee",
              "diff", "sort", "uniq", "cut", "tr", "jq", "ls", "file", "stat", "touch", "mkdir", "cp", "mv"}
TRANSPARENT = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "time"}
SEARCHES = re.compile(r"\b(pgrep|pidof|lsof)\b|\bps\b[^;&\n]*\|")
KILL_WRAPPERS = {"sudo", "env", "nice", "command", "builtin", "exec", "nohup", "timeout", "time", "caffeinate", "doas"}
RUNS = re.compile(r"(?:system|popen|Popen|run|call|spawn\w*|exec\w*|check_output|check_call)\s*\(\s*\[?\s*['\"](?:\S*/)?(pkill|killall)\b")
SHELL_PIPE = re.compile(r"\|\s*(?:\S*/)?(?:sudo\s+)?(?:bash|sh|zsh|dash|ksh|fish)\b(?!\s+-c)")
NAME_RX = re.compile(r"^(?:.*/)?(pkill|killall)(?:$|[^\w.-])", re.I)
CONTROL = set(";&|()")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)


def _first(words):
    """The command word: past assignments and shell keywords."""
    for w in words:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or w in TRANSPARENT:
            continue
        return w
    return ""


def _base(w):
    return os.path.basename(w).lower()


def _commands(cmd):
    """Simple commands as word lists, split on control operators."""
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


def _strip_heredocs(cmd):
    """Heredoc bodies fed to a data command are dropped; a body fed to anything else is checked as
    a script of its own. Returns (command without bodies, bodies to check)."""
    scripts = []

    def sub(m):
        before = cmd[cmd.rfind("\n", 0, m.start()) + 1:m.start()]
        after = m.group(0).split("\n", 1)[0]
        seg = re.split(r"&&|\|\||;|\|", before)[-1]
        words = re.findall(r"[^\s;&|()]+", seg)
        if _base(_first(words) or "") not in DATA_FIRST or SHELL_PIPE.search(after):
            scripts.append(m.group(3))
        return after + "\n"

    return HEREDOC.sub(sub, cmd), scripts


def _kill_targets(words):
    """The targets of a `kill` command (signals and options left out)."""
    args, i, out = words[1:], 0, []
    while i < len(args):
        w = args[i]
        if w == "--":
            out += args[i + 1:]
            break
        if w in ("-s", "-n"):
            i += 2
            continue
        if w == "-l" or w == "-L":
            return []
        if w.startswith("-") and i + 1 < len(args) and re.fullmatch(r"-(\d+|[A-Za-z]+\d*)", w) and not out:
            i += 1  # a signal, with targets after it
            continue
        out.append(w)
        i += 1
    return out


def check_words(words, whole):
    words = [x for w in words for x in re.split(r"\$\{?IFS\}?", w) if x]
    for w in words:
        if re.match(r"(?i)^[A-Za-z_]\w*=(?:.*/)?(pkill|killall)(?:$|\s)", w):
            return f"`{' '.join(words)[:120]}`: puts pkill or killall in a variable"
    first = _first(words)
    name = _base(first)
    if not name:
        return None
    if NAME_RX.match(first):
        return f"`{' '.join(words)[:120]}`: {name} stops every process its pattern matches"
    if name in DATA_FIRST:
        return None
    if name in SHELLS or name == "eval":
        for w in words[1:]:  # a script string: check it as a command of its own
            why = check(w) if " " in w or ";" in w else None
            if why:
                return why
    elif name in INTERPRETERS:
        for w in words[1:]:
            if RUNS.search(w):
                return f"`{' '.join(words)[:120]}`: runs pkill or killall"
    if name in KILL_WRAPPERS:
        rest = [w for w in words[1:]]
        k = next((i for i, w in enumerate(rest) if _base(w) == "kill"), None)
        if k is not None and all(_base(w) in KILL_WRAPPERS or w.startswith("-") or re.fullmatch(r"[\w.=]+", w) for w in rest[:k]):
            why = check_words(rest[k:], whole)
            if why:
                return why
    for w in words[1:]:
        if NAME_RX.match(w) or re.match(r"(?i)^[A-Za-z_]\w*=(?:.*/)?(pkill|killall)$", w):
            return f"`{' '.join(words)[:120]}`: runs pkill or killall"
    if name == "kill":
        for t in _kill_targets(words):
            if t == "0" or t.startswith("-") or re.fullmatch(r"-?\$\$", t):
                return f"`{' '.join(words)[:120]}`: target {t} is a whole process group or every process you own"
            if ("$" in t or "`" in t) and SEARCHES.search(whole):
                return f"`{' '.join(words)[:120]}`: kills what a name search found"
    if name in ("xargs",) and any(_base(w) == "kill" for w in words[1:]) and SEARCHES.search(whole):
        return f"`{' '.join(words)[:120]}`: kill fed by a name search through xargs"
    return None


def check(cmd):
    """The reason to refuse `cmd`, or None."""
    if not cmd or "kill" not in re.sub(r"[\"'\\]", "", cmd).lower():
        return None
    if SHELL_PIPE.search(cmd):  # text piped into a shell runs as commands
        for part in re.split(r"\|", cmd)[:-1]:
            if re.search(r"(?i)\b(pkill|killall)\b", re.sub(r"[\"'\\]", "", part)):
                return f"`{cmd[:120]}`: pipes pkill or killall into a shell"
    cmd, scripts = _strip_heredocs(cmd)
    for body in scripts:
        why = check(body)
        if why:
            return why
    for inner in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", cmd):
        why = check(inner[0] or inner[1])
        if why:
            return why
    for words in _commands(cmd):
        why = check_words(words, cmd)
        if why:
            return why
    return None


REASON = ("Refused by the orca-fleet kill guard: {why}. Stop a background task with TaskStop, or list "
          "candidates with `pgrep -fl <pattern>` and `kill <exact pid>` after `ps -p <pid> -o command` "
          "shows it is the one. A name pattern can stop every app on the machine (it did once: "
          "`pkill -f \"cat\" -P $$`).")


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if not isinstance(data, dict) or data.get("tool_name") not in (None, "Bash"):
            return 0
        cmd = (data.get("tool_input") or {}).get("command")
        if not isinstance(cmd, str):
            return 0
        try:
            why = check(cmd)
        except ValueError:  # unbalanced quotes: look for the names at a command position
            hit = re.search(r"(?im)(?:^|[;&|(`]|\$\()\s*(?:sudo\s+)?(?:\S*/)?(pkill|killall)\b", cmd)
            why = f"could not read the command, and it starts {hit.group(1)}" if hit else None
        if why:
            print(REASON.format(why=why), file=sys.stderr)
            return 2
    except Exception:
        print("orca-fleet kill guard: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
