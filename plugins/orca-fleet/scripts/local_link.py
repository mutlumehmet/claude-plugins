#!/usr/bin/env python3
"""Local link guard: a local page reaches the person only through the project's preview command.

A reply (Stop check, via stop_checks.py) or a SendMessage (PreToolUse hook) that holds a local
address (`localhost:<port>` or `127.0.0.1:<port>`, with or without http://) is refused unless the
session ran the project's `preview.open` command (in `.claude/orca-strator.json`) within the last
PREVIEW_WINDOW seconds. The command prints a link that lands signed in; a bare local address ends
on the sign-in page and leaves the person to sign in by hand. With no `preview.open` key the
message says so: "no signed-in local tool yet". Runs for every role in a project with a fleet
config (a lane's message is relayed to the person), and never in a project without one.

Not a local address: an SSH port forward (`3100:localhost:3100`, `127.0.0.1:3100:localhost:3100`: the
address follows or is followed by a colon). Counted: localhost, 127.0.0.1, 0.0.0.0 and [::1].

Why: sessions gave the person bare local addresses that ended on the sign-in page, and asked them
to sign in by hand, while the project already had one command that prints a signed-in link.

Never breaks a stop or a send: any error lets it through and goes to stderr. A SendMessage is
refused at most BOX_MAX times in BOX_WINDOW seconds, then let through with a note.
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

LOCAL = re.compile(r"(?<![\w:./-])(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):\d{2,5}\b(?!:)(?:/\S*)?", re.I)
PREVIEW_WINDOW = 3600
BOX_DIR = Path("~/.config/orca-strator/state-prompt").expanduser()
BOX_MAX = 2
BOX_WINDOW = 600


def local_links(text):
    return [m.group(0) for m in LOCAL.finditer(text or "")]


def _config(cwd):
    """(has fleet config, preview.open command or None)."""
    try:
        import session_record as sr
        root = sr.project_root(cwd)
        p = Path(root) / ".claude" / "orca-strator.json" if root else None
        if not p or not p.exists():
            return False, None
        cfg = json.loads(p.read_text())
    except Exception:
        return False, None
    prev = cfg.get("preview") if isinstance(cfg, dict) else None
    cmd = prev.get("open") if isinstance(prev, dict) else None
    return True, (cmd.strip() if isinstance(cmd, str) and cmd.strip() else None)


def command_core(cmd):
    """The part of preview.open that names the tool: its last `&&` or `;` segment, e.g.
    `pnpm local:open` from `cd ~/checkout && pnpm local:open`."""
    parts = [p.strip() for p in re.split(r"&&|;", cmd or "") if p.strip()]
    return parts[-1] if parts else ""


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def ran_preview(commands, cmd):
    """A command ran the preview tool: one of its `&&`, `;` or `|` segments starts with the tool
    (so a grep for its name does not count), and it is not the `--stop` run."""
    core = _norm(command_core(cmd))
    if not core:
        return False
    for c in commands:
        if "--stop" in c:
            continue
        if any(_norm(seg).startswith(core) for seg in re.split(r"&&|\|\||;|\||\n", c)):
            return True
    return False


def recent_commands(transcript_path, now=None, window=PREVIEW_WINDOW, session_id=None):
    """Bash commands this session ran in the last `window` seconds, by the time of the line that
    holds each command (a long turn keeps its new commands), across every transcript file of the
    session (a resumed session writes a new one)."""
    import transcript
    now = now or time.time()
    paths = [transcript_path] if transcript_path else []
    try:
        paths += [p for p in transcript.find_transcripts(session_id or "") if p not in paths] if session_id else []
    except Exception:
        pass
    out = []
    for path in paths:
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for raw in fh:
                if '"tool_use"' not in raw:
                    continue
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if d.get("type") != "assistant" or d.get("isSidechain"):
                    continue
                at = transcript.parse_time(d.get("timestamp"))
                if at is None or now - at.timestamp() > window:
                    continue
                for c in (d.get("message") or {}).get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        cmd = (c.get("input") or {}).get("command")
                        if isinstance(cmd, str):
                            out.append(cmd)
    return out


def reason(links, cmd):
    shown = ", ".join(f"`{l[:80]}`" for l in links[:3])
    if not cmd:
        return (f"Local address {shown}: this project has no signed-in local tool yet (no `preview.open` "
                "in .claude/orca-strator.json). Say \"no signed-in local tool yet\" instead of a bare "
                "local address, and never sign in by hand; point to staging or a preview link.")
    return (f"Local address {shown} without the preview command: run `{cmd} <path>` first and give only "
            "the link it prints (it lands signed in). Never a bare local address, never a sign-in by hand.")


def check_reply(data, ctx):
    """For stop_checks.CHECKS."""
    has, cmd = _config(data.get("cwd") or os.getcwd())
    if not has:
        return None
    links = local_links(ctx["reply"]())
    if not links:
        return None
    if cmd and ran_preview(recent_commands(data.get("transcript_path") or "", session_id=data.get("session_id")), cmd):
        return None
    return reason(links, cmd)


def _count(sid, add=False):
    p = BOX_DIR / f"{os.path.basename(sid)}.local.json"
    now = time.time()
    try:
        d = json.loads(p.read_text())
        n = int(d.get("n") or 0) if now - float(d.get("at") or 0) < BOX_WINDOW else 0
    except (OSError, ValueError, AttributeError):
        n = 0
    if add:
        try:
            BOX_DIR.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"n": n + 1, "at": now}))
        except OSError:
            pass
    return n


def on_send(data):
    """PreToolUse on SendMessage: the reason to refuse it, or None."""
    sid = data.get("session_id")
    if not sid:
        return None
    has, cmd = _config(data.get("cwd") or os.getcwd())
    if not has:
        return None
    msg = (data.get("tool_input") or {}).get("message")
    links = local_links(msg if isinstance(msg, str) else json.dumps(msg or ""))
    if not links:
        return None
    if cmd and ran_preview(recent_commands(data.get("transcript_path") or "", session_id=data.get("session_id")), cmd):
        return None
    if _count(sid) >= BOX_MAX:
        print(f"orca-fleet local link: budget spent, letting the message through: {links[0][:80]}", file=sys.stderr)
        return None
    _count(sid, add=True)
    return reason(links, cmd)


def main(argv=None):
    if argv is None and not sys.stdin.isatty() and len(sys.argv) == 1:
        try:
            data = json.loads(sys.stdin.read() or "{}")
            why = on_send(data) if isinstance(data, dict) else None
            if why:
                print(why, file=sys.stderr)
                return 2
        except Exception:
            print("orca-fleet local link: failed: " + traceback.format_exc().replace("\n", " | "), file=sys.stderr)
        return 0
    p = argparse.ArgumentParser(description="Find local addresses in a text.")
    p.add_argument("--text", required=True)
    a = p.parse_args(argv)
    for link in local_links(a.text):
        print(link)
    return 0


if __name__ == "__main__":
    sys.exit(main())
