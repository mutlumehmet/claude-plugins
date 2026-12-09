#!/usr/bin/env python3
"""Runs `claude ...` in a terminal and answers, once, the box Claude Code shows when a session
resumed on another seat belongs to another account:

    This session belongs to another account
    ❯ Exit Claude Code / Change login / Copy to <account> and continue
    then: Copy this session to <account>?  ❯ Continue / Go Back

It picks "Copy to <account> and continue", then "Continue" (Mehmet, 9 Dec 2026, Admiral window,
button "Auto-accept it": every moved window showed this box). Everything else passes straight
through: the person's keys, the screen, window resizes. It acts only in the first ten minutes and
only once; any other screen is left alone.

    autocopy.py claude --resume <id> ...
"""
import errno
import fcntl
import os
import pty
import re
import select
import signal
import struct
import sys
import termios
import time
import tty

ASK = "This session belongs to another account"
CONFIRM = "Copy this session to"
WINDOW_S = 600       # only act in the first ten minutes
CONFIRM_WAIT_S = 30  # the second box must follow the first within this

# The box itself, its three options in order as drawn (a conversation that quotes the box writes
# them differently, with slashes or "<account>"), then the confirm box with a real address.
BOX = re.compile(r"Exit Claude Code\W+Change\W*login\W+Copy\W*to\W+\S+@\S+\W+and\W+continue\W+Enter to confirm")
CONFIRM_BOX = re.compile(r"Copy this session to \S+@[^\s?]+\?")
LOG = os.environ.get("AUTOCOPY_LOG")  # debugging: what the screen said and what was typed
DOWN, UP, ENTER = b"\x1b[B", b"\x1b[A", b"\r"
_ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>]")


def plain(data):
    """Screen bytes to searchable text: escapes out, cursor jumps as spaces, no line breaks."""
    data = re.sub(rb"\x1b\[[0-9]*C", b" ", data)
    text = _ANSI.sub(b" ", data).decode("utf-8", "replace")
    return " ".join(text.split())


class Answerer:
    """Decides what to type. Fed the screen text as it arrives; returns key presses to send (each
    a list of byte strings, sent with a short pause between them)."""

    def __init__(self, now=None):
        self.start = now if now is not None else time.monotonic()
        self.state = "watch"   # watch -> confirm -> done
        self.since = 0.0
        self.seen = ""

    def feed(self, text, now=None):
        now = now if now is not None else time.monotonic()
        if self.state == "done":
            return []
        self.seen = (self.seen + " " + text)[-6000:]
        if self.state == "watch":
            if now - self.start > WINDOW_S:
                self.state = "done"
                return []
            # Claude Code redraws only the cells that change, so letters can be missing from what
            # arrives ("ontinue"): match short phrases that are drawn whole, two of them
            if BOX.search(self.seen):
                self.state, self.since, self.seen = "confirm", now, ""
                # Exit Claude Code / Change login / Copy to ...: the third line
                return [DOWN, DOWN, ENTER]
            return []
        if self.state == "confirm":
            if now - self.since > CONFIRM_WAIT_S:
                self.state = "done"
                return []
            if CONFIRM_BOX.search(self.seen):
                self.state = "done"
                # Continue / Go Back: the first line
                return [UP, ENTER]
        return []


def winsize(fd):
    try:
        return fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8)
    except OSError:
        return None


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    if not (os.isatty(0) and os.isatty(1)):
        os.execvp(argv[0], argv)
    size = winsize(0)
    pid, master = pty.fork()
    if pid == 0:
        if size:
            fcntl.ioctl(0, termios.TIOCSWINSZ, size)
        os.execvp(argv[0], argv)

    def resize(*_):
        s = winsize(0)
        if s:
            try:
                fcntl.ioctl(master, termios.TIOCSWINSZ, s)
            except OSError:
                pass
    signal.signal(signal.SIGWINCH, resize)
    saved = termios.tcgetattr(0)
    tty.setraw(0)
    answer = Answerer()
    pending = []  # (when, bytes)
    try:
        while True:
            timeout = 0.2 if pending else 1.0
            try:
                ready, _, _ = select.select([0, master], [], [], timeout)
            except InterruptedError:
                continue
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except OSError as e:
                    if e.errno == errno.EIO:
                        break
                    raise
                if not data:
                    break
                os.write(1, data)
                keys = answer.feed(plain(data)) if answer.state != "done" else []
                if LOG:
                    with open(LOG, "a") as f:
                        f.write(f"[{answer.state}] {plain(data)}\n" + (f"KEYS {keys}\n" if keys else ""))
                if keys:
                    at = time.monotonic() + 1.0  # let the box finish drawing
                    for k in keys:
                        pending.append((at, k))
                        at += 0.3
            if 0 in ready:
                data = os.read(0, 4096)
                if not data:
                    break
                os.write(master, data)
            now = time.monotonic()
            while pending and pending[0][0] <= now:
                os.write(master, pending.pop(0)[1])
    finally:
        termios.tcsetattr(0, termios.TCSADRAIN, saved)
    try:
        _, status = os.waitpid(pid, 0)
    except ChildProcessError:
        return 0
    return os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
