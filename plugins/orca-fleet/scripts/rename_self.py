#!/usr/bin/env python3
"""Add or remove the sleep mark on this session's own title, from inside the session.

Usage: rename_self.py --sleep       title ends with the sleep mark (the emoji in names.SLEEP)
       rename_self.py --wake        title without it
       rename_self.py --show        print the current title

It appends the two lines `/rename` writes to this session's transcript, in one append:
{"type":"custom-title","customTitle":<title>} and {"type":"agent-name","agentName":<title>}. Measured
1 Dec 2026, for about a minute on one live session: orca-peers and fleet tools showed the new title
at once, and Claude Code's own next custom-title line carried it on. Its next agent-name line went back
to the old name, so only the custom title holds. Longer survival, a compaction and the resume picker
were not tested.
What it does NOT change until the session is resumed or `/rename` is typed into it: the prompt bar,
the pid record's `name` (`<config dir>/sessions/<pid>.json`) and the Remote Control name, which were
fixed by the `-n` and `--remote-control` flags at launch. A typed `/rename` is left to a tool that
watches the window (for example a session dashboard), never done here.
"""

import argparse
import glob
import json
import mmap
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import names  # noqa: E402
import reporting  # noqa: E402

KEYS = (b'"customTitle":"', b'"customTitle": "')  # Claude Code writes the first; a spaced writer the second


def transcript(sid):
    for d in reporting.config_dirs():
        hits = glob.glob(os.path.join(d, "projects", "*", f"{sid}.jsonl"))
        if hits:
            return hits[0]
    return None


def current_title(path, rec):
    """The last custom title in the transcript, else the pid record's name."""
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            i, key = max((m.rfind(k), k) for k in KEYS)
            if i >= 0:
                start = i + len(key)
                end = m.find(b'"', start)
                while end > 0 and m[end - 1:end] == b"\\":
                    end = m.find(b'"', end + 1)
                if end > 0:
                    title = json.loads(b'"' + m[start:end] + b'"')
                    if title:
                        return title
    except (OSError, ValueError):
        pass
    return rec.get("name") or ""


def append_title(path, sid, title):
    lines = [{"type": "custom-title", "customTitle": title, "sessionId": sid},
             {"type": "agent-name", "agentName": title, "sessionId": sid}]
    data = "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in lines).encode("utf-8")
    try:
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                data = b"\n" + data  # never glue onto a line that was cut short
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_APPEND)
    try:
        os.write(fd, data)  # one write: never interleaves with Claude Code's own appends
    finally:
        os.close(fd)


def main(argv=None, rec=None):
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sleep", action="store_true")
    g.add_argument("--wake", action="store_true")
    g.add_argument("--show", action="store_true")
    a = ap.parse_args(argv)
    rec = rec or reporting.this_session()
    if not rec:
        print("Could not find this session (run it from inside a Claude Code session).", file=sys.stderr)
        return 2
    path = transcript(rec["sessionId"])
    if not path:
        print(f"No transcript found for session {rec['sessionId']}.", file=sys.stderr)
        return 2
    cur = current_title(path, rec)
    if a.show:
        print(cur)
        return 0
    new = names.sleeping(cur) if a.sleep else names.awake(cur)
    if not names.awake(new):
        print("This session has no title to mark.", file=sys.stderr)
        return 2
    if new == cur:
        print(f"Already: {cur}")
        return 0
    append_title(path, rec["sessionId"], new)
    print(f"Title now: {new} (was: {cur}). The prompt bar and Remote Control name keep the old one until a resume.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
