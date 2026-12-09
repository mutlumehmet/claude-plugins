import os
import pty
import select
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import autocopy  # noqa: E402

# The two boxes as Claude Code 2.1.340 drew them (measured on a throwaway session, 9 Dec 2026)
ASK = ("\x1b[1mThis session belongs to another account\x1b[0m\r\n Started as another account\r\n"
       " Logged in as tech@example.com\r\n\x1b[36m❯\x1b[0m Exit Claude Code\r\n   Change login\r\n"
       "   Copy to tech@example.com and continue\r\n Enter to confirm · Esc to exit\r\n")
CONFIRM = ("Copy this session to tech@example.com?\r\n Continuing this conversation in a new account shares"
           " its history\r\n❯ Continue\r\n  Go Back\r\n")


class Answer(unittest.TestCase):
    def test_copy_then_continue_once(self):
        a = autocopy.Answerer(now=0)
        self.assertEqual(a.feed(autocopy.plain(ASK.encode()), now=5), [autocopy.DOWN, autocopy.DOWN, autocopy.ENTER])
        self.assertEqual(a.feed(autocopy.plain(CONFIRM.encode()), now=6), [autocopy.UP, autocopy.ENTER])
        self.assertEqual(a.feed(autocopy.plain(ASK.encode()), now=7), [])  # once only

    def test_box_split_across_reads(self):
        a = autocopy.Answerer(now=0)
        half = len(ASK) // 2
        self.assertEqual(a.feed(autocopy.plain(ASK[:half].encode()), now=1), [])
        self.assertTrue(a.feed(autocopy.plain(ASK[half:].encode()), now=1))

    def test_letters_dropped_by_partial_redraws(self):
        a = autocopy.Answerer(now=0)
        a.feed("This session belongs to another account Started as", now=1)
        self.assertTrue(a.feed("ged in as x@y.com ❯ Exit Claude Code Change login Copy to x@y.com and continue Enter to confirm · Esc to exit", now=1))
        self.assertEqual(a.feed("Copy this session to x@y.com? Continuing this onv rsatio ontinue G Back", now=2),
                         [autocopy.UP, autocopy.ENTER])

    def test_a_conversation_quoting_the_box_does_not_trigger(self):
        a = autocopy.Answerer(now=0)
        quotes = ['Claude Code asks "This session belongs to another account: Exit / Change login / Copy to <account>'
                  ' and continue" at the first message', "options are Exit Claude Code, Change login, Copy to <account>"
                  " and continue", 'then "Copy this session to <account>?" Continue / Go Back']
        for q in quotes:
            self.assertEqual(a.feed(q, now=1), [])
        self.assertEqual(a.state, "watch")
        self.assertTrue(a.feed(autocopy.plain(ASK.encode()), now=2))  # the real box still gets its answer

    def test_nothing_after_ten_minutes(self):
        a = autocopy.Answerer(now=0)
        self.assertEqual(a.feed(autocopy.plain(ASK.encode()), now=autocopy.WINDOW_S + 1), [])

    def test_no_confirm_in_time_gives_up(self):
        a = autocopy.Answerer(now=0)
        a.feed(autocopy.plain(ASK.encode()), now=1)
        self.assertEqual(a.feed(autocopy.plain(CONFIRM.encode()), now=1 + autocopy.CONFIRM_WAIT_S + 1), [])

    def test_ordinary_screens_are_left_alone(self):
        a = autocopy.Answerer(now=0)
        for text in ["Copy to clipboard and continue", "❯ Continue", "Go Back", "another account mentioned in chat",
                     "Change login"]:
            self.assertEqual(a.feed(autocopy.plain(text.encode()), now=1), [])


FAKE = r'''
import os, sys, tty, termios
tty.setraw(0)
def draw(s): os.write(1, s.encode())
def key(n):
    got = b""
    while len(got) < n: got += os.read(0, 64)
    return got
draw(%r)
k = key(7)                          # down, down, enter
draw("ASKKEYS=" + k.hex() + "\r\n")
draw(%r)
k2 = key(4)                         # up, enter
draw("CONFIRMKEYS=" + k2.hex() + "\r\n")
draw("typed: ")
k3 = key(3)
draw("ECHO=" + k3.decode() + "\r\n")
'''


class EndToEnd(unittest.TestCase):
    def test_answers_the_boxes_and_passes_keys_through(self):
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "fake_claude.py")
            with open(fake, "w") as f:
                f.write(FAKE % (ASK, CONFIRM))
            pid, fd = pty.fork()
            if pid == 0:
                os.execvp(sys.executable, [sys.executable, "-I", os.path.join(HERE, "autocopy.py"), sys.executable, "-I", fake])
            out, end, typed = b"", time.time() + 20, False
            while time.time() < end:
                r, _, _ = select.select([fd], [], [], 0.2)
                if r:
                    try:
                        chunk = os.read(fd, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk
                if b"typed: " in out and not typed:
                    os.write(fd, b"abc")
                    typed = True
                if b"ECHO=" in out and out.rstrip().endswith(b"abc"):
                    break
            os.waitpid(pid, 0)
            text = out.decode("utf-8", "replace")
            self.assertIn("ASKKEYS=" + (autocopy.DOWN + autocopy.DOWN + autocopy.ENTER).hex(), text)
            self.assertIn("CONFIRMKEYS=" + (autocopy.UP + autocopy.ENTER).hex(), text)
            self.assertIn("ECHO=abc", text)


if __name__ == "__main__":
    unittest.main()
