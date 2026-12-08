#!/usr/bin/env python3
"""Kill guard: a PreToolUse hook on Bash that refuses process kills by name pattern that can hit
far more than the one process meant.

Refused (exit 2, the reason on stderr):
- `pkill` or `killall` with an option after the pattern. BSD pkill and killall (macOS) stop reading
  options at the first pattern, so `pkill -f "cat" -P $$` reads `-P` and the PID as more patterns.
- `pkill` or `killall` with a pattern under 4 characters, or no pattern.
- `pkill` or `killall` whose pattern matches a desktop app, a system process or a Claude session
  (SAMPLE_PROCESSES: paths under /Applications and /System, the window server, the shell, node,
  claude). `cat` matches every path under /Applications.
- `kill` whose targets come from a name search in the same command (`kill $(pgrep -f x)`,
  `pgrep x | xargs kill`): the same blast radius as pkill.

Allowed: `kill <pid>` (digits, `$!`, `%1`, a variable), `pkill -f "<long specific pattern>"` that
matches none of the samples, and anything without a kill command. TaskStop is a harness tool, not
Bash, so it is never seen here.

Why: one session ran `pkill -f "cat" -P $$` to stop a background job; macOS read `-P $$` as
patterns and `cat` matched every app under /Applications, and every app on the Mac quit (browser,
Docker, file sync, chat). Stop a background job by TaskStop, or `kill <its exact pid>` after
`ps -p <pid> -o command` shows it is the one.

Never breaks a Bash call on its own error: an exception lets the command through and goes to
stderr.
"""

import json
import os
import re
import shlex
import sys
import traceback

SAMPLE_PROCESSES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/Helpers/Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper",
    "/Applications/Docker.app/Contents/MacOS/com.docker.backend",
    "/Applications/Slack.app/Contents/MacOS/Slack",
    "/Applications/OneDrive.app/Contents/MacOS/OneDrive",
    "/Applications/Microsoft Excel.app/Contents/MacOS/Microsoft Excel",
    "/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal",
    "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal",
    "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder",
    "/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock",
    "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer -daemon",
    "/sbin/launchd",
    "/usr/libexec/sshd-session",
    "-zsh",
    "/bin/zsh -l",
    "/opt/homebrew/bin/node",
    "/Users/user/.local/bin/claude --resume",
    "claude",
)
SHELLS = {"bash", "sh", "zsh"}
WRAPPERS = {"sudo", "env", "command", "exec", "nohup", "time", "nice", "caffeinate"}
PKILL_ARG_OPTS = set("FGgPUuts")      # pkill/pgrep options that take a value
KILLALL_ARG_OPTS = set("uct")         # killall options that take a value
SEARCHES = ("pgrep", "pidof", "pkill", "lsof", "ps ")
MIN_PATTERN = 4
CONTROL = {";", "&&", "||", "|", "&", "\n", "(", ")", "|&", ";;"}


def _commands(cmd):
    """Simple commands as word lists, split on control operators. Command substitutions are
    checked as their own text too."""
    lex = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    lex.commenters = ""
    out, cur, ops = [], [], []
    for tok in lex:
        if tok in CONTROL or set(tok) <= set(";&|()"):
            if cur:
                out.append(cur)
            cur = []
            ops.append(tok)
            continue
        cur.append(tok)
    if cur:
        out.append(cur)
    return out


def _strip_wrappers(words):
    i = 0
    while i < len(words):
        w = words[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            i += 1
            continue
        if os.path.basename(w) in WRAPPERS:
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            continue
        break
    return words[i:]


def _parse(words, arg_opts):
    """(patterns, options after a pattern)."""
    pats, late, i, ended = [], [], 0, False
    while i < len(words):
        w = words[i]
        if not ended and w == "--":
            ended = True
        elif w.startswith("-") and len(w) > 1 and not ended:
            if pats:
                late.append(w)
            elif not re.fullmatch(r"-(\d+|[A-Z]{2,}\d*)", w) and re.fullmatch(r"-[A-Za-z]+", w) and w[-1] in arg_opts:
                i += 1  # its value is the next word
        else:
            pats.append(w)
        i += 1
    return pats, late


def _hits(pattern, regex=True):
    try:
        rx = re.compile(pattern if regex else re.escape(pattern), re.I)
    except re.error:
        rx = re.compile(re.escape(pattern), re.I)
    return [p for p in SAMPLE_PROCESSES if rx.search(p) or rx.search(os.path.basename(p.split(" -")[0]))]


def check_words(words):
    words = _strip_wrappers(words)
    if not words:
        return None
    name = os.path.basename(words[0])
    if name in SHELLS and "-c" in words[1:]:
        k = words.index("-c")
        return check(words[k + 1]) if k + 1 < len(words) else None
    if name == "xargs":
        rest = _strip_wrappers([w for w in words[1:] if not w.startswith("-")])
        return check_words(rest) if rest and os.path.basename(rest[0]) in ("pkill", "killall") else None
    if name not in ("pkill", "killall"):
        return None
    pats, late = _parse(words[1:], PKILL_ARG_OPTS if name == "pkill" else KILLALL_ARG_OPTS)
    shown = " ".join(words)[:120]
    if late:
        return (f"`{shown}`: option {late[0]} comes after the pattern; {name} on macOS reads it as one more "
                "pattern, not an option")
    if not pats:
        return f"`{shown}`: {name} with no pattern"
    short = [p for p in pats if len(p) < MIN_PATTERN]
    if short:
        return f"`{shown}`: pattern \"{short[0]}\" is under {MIN_PATTERN} characters"
    regex = name == "pkill" or "-m" in words[1:]
    for p in pats:
        hit = _hits(p, regex)
        if hit:
            return f"`{shown}`: pattern \"{p}\" also matches {hit[0][:70]}"
    return None


def check(cmd):
    """The reason to refuse `cmd`, or None."""
    if not cmd or "kill" not in cmd:
        return None
    for sub in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", cmd):
        inner = sub[0] or sub[1]
        why = check(inner)
        if why:
            return why
    for words in _commands(cmd):
        why = check_words(words)
        if why:
            return why
    # kill fed by a name search in the same command
    for words in _commands(cmd):
        w = _strip_wrappers(words)
        if w and os.path.basename(w[0]) == "xargs" and any(os.path.basename(x) == "kill" for x in w[1:]):
            if any(s in cmd for s in SEARCHES):
                return f"`{cmd[:120]}`: kill fed by a name search through xargs"
    if re.search(r"\bkill\b[^;&|]*(\$\(|`)\s*(pgrep|pidof|lsof|ps\b)", cmd):
        return f"`{cmd[:120]}`: kill of every process a name search finds"
    return None


REASON = ("Refused by the orca-fleet kill guard: {why}. Stop a background task with TaskStop, or "
          "`kill <exact pid>` after `ps -p <pid> -o command` shows it is the one. A name pattern "
          "can stop every app on the machine (it did once: `pkill -f \"cat\" -P $$`).")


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
        except ValueError:  # unbalanced quotes: the shell would refuse it too; look at the words
            why = "could not read the command" if re.search(r"\b(pkill|killall)\b", cmd) else None
        if why:
            print(REASON.format(why=why), file=sys.stderr)
            return 2
    except Exception:
        print("orca-fleet kill guard: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
