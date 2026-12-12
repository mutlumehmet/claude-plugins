---
name: switch
description: Moves this live Claude Code session to a twin account (another login of the same person whose config dir shares the same projects), for example when this account nears its usage limit. It tells the sessions this one works with, saves its scheduled jobs in a move note, exits, and resumes the same conversation in the twin account in a new terminal window. Use whenever the user says "switch", "switch to <account>", "move this session to <account>", "we are near the limit, move", "continue in workb", or a session it works with asks it to move.
argument-hint: "[account] | cancel"
---

# Switch this session to a twin account

The conversation continues in the twin account: twins share their `projects/` folder, so
`claude --resume <id>` there opens this same transcript. What does not survive an exit is
everything in the process: scheduled crons, background jobs and watches, and this session's
message address (`uds:/tmp/cc-socks/<pid>.sock`, it changes with the new process). This skill
saves the first, tells people about the last, and `/orca-move:after-move` restores them.

Script: `python3 -I "${CLAUDE_PLUGIN_ROOT}/skills/switch/scripts/move.py"`

## 1. Plan

If the argument is `cancel`, skip to **Cancel** below. Otherwise run `move.py plan $ARGUMENTS`. It names the target (the account named, or the twin with most
quota left by orca-quota' readings), the terminal tab, and the resume line. If it refuses
(no twin, another family, not in a known account), say why in one line and stop.

Moving between twins is the only kind of move: another family has its own transcripts, and a
session never runs in two places at once.

## 1b. Preflight

Run `move.py preflight <target> --fix`. It checks this session only (other sessions on the seat
do not hold this move up), copies the plain settings the target seat lacks (user MCP servers,
trust for this folder, Chrome) and lists, numbered, what only the person can do, such as
signing in once on that seat to an MCP server this session has called. Show the numbered list
and wait until it says clean; `go` refuses otherwise (`go <target> --skip-preflight` only when
the person asks).

A `warn:` line is not a to-do: it names servers the target cannot use yet that this session
never called (its transcript, the sessions it was copied from and its subagents show no call).
They do not block, because a server nobody used should not stop a move. `go` writes them into
the move note under `## MCP servers`, and after-move reports them on arrival. Mention them to
the person in one line. A folder counts as trusted when it or a parent folder is trusted on the
target, as Claude Code itself does.

## 2. Tell the sessions this one works with

From this conversation, list the sessions this one coordinates with: the orchestrator it reports
to, the lanes or checkers that report to it, anyone it promised an answer. Get their current
addresses from `/orca-peers:peers` (or the `peers` skill) if it is installed; otherwise use the
addresses already in this conversation. Send each one, with SendMessage:

```
<this session's title> is moving to <target> now (account limit). Hold messages for about a
minute; my new address follows from the new session.
```

If background subagents of this session are still running, tell them to finish the current
step and report; do not wait longer than they need for that.

## 3. Write the move note

Write `~/.config/orca-strator/moves/${CLAUDE_SESSION_ID}.md` with exactly these sections, so
`after-move` can rebuild the session:

```markdown
# Move note: <title>, <from> -> <target>, <date and time>

## Crons
<one line per cron from CronList: the schedule, recurring or once, and the full prompt>

## Background work
<each background command or watch still useful after the move: what it was and the exact command
to start it again; finished or obsolete ones are left out>

## Tell after the move
<each session from step 2: its title and the address used>

## Waiting on
<what this session was waiting for (a CI run, a reply, a merge, a person's answer) and what to do
when it comes. Include every piece of work this session or its subagents sent to another session
with no "taken" reply yet: what, to whom, and its open item id; after-move asks each receiver
again>

## Saved before the move
<the state file (or handoff file) this session keeps, and the commit that saved it; then, one line
each: open asks from the person, yeses it waits on, work in flight, messages sent and not yet
confirmed, locks it holds (a merge lock, a claim), background waits. "none" for an empty kind>
```

**Save everything first.** Before step 4, a session that keeps a state file (orca-fleet) brings it
fully up to date and commits it: open asks from the person, yeses it waits on, work in flight,
messages sent and not yet confirmed, locks it holds and background waits. The note's
`## Saved before the move` section lists them, so nothing lives only in the chat that the move
closes. A session with nothing to save writes "none" under each kind.

Then delete every cron with CronDelete. They would fire into a session that is about to exit.

**Stop your background work** (shells, watches, monitors) with TaskStop, after writing each one that
is still needed under `## Background work`. Running background work makes Claude Code's exit ask
"Exit and stop tasks / Move to background / Stay", and the move waits for a click. If any is left,
orca-move's Stop hook blocks the end of the turn once or twice, lists the tasks in the note under
`## Background work stopped for the move`, and asks you to stop them.

## 4. Go

Run `move.py go <target>` (the target from step 1). It writes the resume script, asks the
orca-move mod to run `/exit` once this turn ends, and starts a helper. 45 seconds after the old
process has ended, the helper opens a new Terminal window that resumes the session, unless it is
already running again (someone pasted the line).

End the turn with one short message: the move, and the fallback line it printed, for example:

```
Moving to workb. A new window reopens this session about 45 s after it exits. If none does,
paste in any terminal: sh ~/.config/orca-strator/moves/1a2b3c4d.sh
```

If other sessions keep messaging this one, each message starts a new turn and the exit never
comes: put "type /exit when messages pause" first in the message.

If `go` says this session started before orca-move was installed, there is no mod to exit it:
put "type /exit now" first in your last message. The helper still reopens it in a new window.

Do not run anything after `go`: the exit waits for this turn to end, and only happens while the
prompt box is empty. If the person typed a draft, the mod says so and the move waits; their own
`/exit` also completes it.

## Cancel

`/orca-move:switch cancel` withdraws a pending move (for example when the orchestrator says hold
after `go` ran): run `move.py cancel`. It stops the helper, removes the exit request and the
resume script, and keeps the move note as `<id>.cancelled.md`. Then recreate any crons the note
lists (step 3 deleted them) and tell everyone you told in step 2: "<title> is not moving; my
address is unchanged."

## Rules

- Never read, copy or move login tokens. Each account must already be logged in.
- Never type into another session's prompt. Other sessions move by running this skill themselves
  (that is what `switch-all` asks them to do).
- Outside macOS Terminal.app the helper cannot open a window; it copies the line to the clipboard
  and shows a notification instead. Say so in the last message when `plan` reported it.
