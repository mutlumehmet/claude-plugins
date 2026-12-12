# orca-move

Part of **Orca Strator**, a set of small plugins for running many Claude Code sessions at once. Each one installs on its own. **Most people install the bundle, [`orca-strator`](../orca-strator), which includes this one, then type `/orca`.**

When one Claude account nears its usage limit, this moves a live session (or all of them) to a **twin account**: a second login whose config directory shares the same `projects/` folder, so `claude --resume` there opens the very same conversation. Before the move the session tells the sessions it works with and saves its scheduled jobs; after it, it brings them back and sends its new message address.

![orca-move: tells the others and saves its crons, exits only with an empty prompt box, resumes in the twin account, and announces its new address](../../docs/images/orca-move-flow.png)

| Skill | What it does |
|---|---|
| [`switch`](skills/switch) | Checks the target seat, then moves this session to a twin account |
| [`switch-all`](skills/switch-all) | Preflight, dry run, then moves every session of this account at once with `move-all` (run by the session once you have said to move), this one last |
| [`after-move`](skills/after-move) | Runs in the resumed session: checks its tools arrived, restores crons and background work, announces the new address, asks again a question the move closed |

It also holds one small mod: the part of a move that has to happen inside Claude Code. When `switch` asks for it, the mod runs `/exit` through Claude Code itself once the session is idle, and only while the prompt box is empty. Nothing is ever typed into a Claude prompt.

## How a move works

1. `/orca-move:switch [account]` picks the target: the account you name, or the twin with the most quota left (from [`orca-quota`](../orca-quota) readings, when installed).
2. `move.py preflight <account> --fix` checks the target seat (see [Preflight](#preflight)) and lists, numbered, anything only you can do. The move waits until it is clean. Servers the moving session never called only get a `warn:` line, written into the move note.
3. It messages the sessions it works with (the orchestrator, lanes, checkers) that it is moving.
4. It writes a move note, `~/.config/orca-strator/moves/<session id>.md`: its crons, background work worth restarting, who to tell afterwards and what it is waiting on. Then it deletes its crons.
5. It writes a resume script, `~/.config/orca-strator/moves/<first 8 of the id>.sh`, and starts a detached helper.
6. Before the exit, the session stops its background work (shells, watches) and lists it in the note; orca-move's Stop hook blocks the turn's end until it has (twice at most) and writes the tasks in the note; the queued `/exit` runs only after that turn. (Should an exit request ever meet an idle session that still has tasks, the mod first asks it in one prompt to stop them, then exits once they are gone or after 90 seconds.) So Claude Code's "Background work is running" box does not stop the move.
7. When the turn ends, the mod runs `/exit` (or tells you to clear a draft first; your own `/exit` works too). A message from another session starts a new turn first, so with chatty peers type `/exit` yourself when they pause.
8. 45 seconds after the old process has ended, unless the session already runs again (you pasted the line yourself), the helper opens a new Terminal window running `sh ~/.config/orca-strator/moves/<id8>.sh`. That runs `claude [--chrome] [-n <name>] [--remote-control <name>] --resume <id> '/orca-move:after-move'` under the twin's config dir, with `--chrome` when the old session had Chrome, `-n` with the session's name when it had one (set by `-n` or `/rename`, read from its pid record or its transcript; an automatic name stays automatic), and `--remote-control <name>` whenever it has that name (or a bare `--remote-control` when an unnamed old session was started with it). Without the named flag the Remote Control list in the Claude app shows the reopened session under an automatic host name, even with Remote Control on for all sessions by the account setting. Config `remote_control_name: false` leaves the named flag out. A new window, not the old tab: tty numbers get reused, and typing into the old tab missed or hit the wrong one.
9. `after-move` checks that the account, MCP servers and Chrome tools arrived (gaps first in its report), reads the note, recreates the crons and background work, messages everyone on the list its new `uds:` address, and asks again any question the move closed.

A session never runs in two places: the window opens only after the old process is gone.

Claude Code 2.1.339+ asks "This session belongs to another account" at the first message after a resume on another seat (every seat is its own organization). The resume line sets `CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG=1`, so that box never shows and the session keeps its own id, name and Remote Control (measured 9 Dec 2026); config `account_dialog: true` leaves it on. The phone's Remote Control view then starts without the earlier messages (Claude Code says so: they may be from another account); the conversation itself is intact on the Mac. `relink` does nothing for such a same-id move. The `autocopy.py` wrapper that answered the box (0.4.10 to 0.4.12) is retired in 0.4.13; config `auto_copy` is ignored. A session resumed through Claude Code's "Copy to <account> and continue" box comes back with no Remote Control link and a "(Branch N)" name. `after-move` runs `move.py relink`, which asks the mod (file `moves/<id8>.rc`) to run `/rename <name>` and `/remote-control <name>` in that session once the turn ends; both run from a mod with no prompt (measured on 2.1.340: the pid record gets `bridgeSessionId` and the name). The mod reads the session id on every check, since a copy changes it without a new start.

## Moving a whole account: `move-all`

Once you have said to move (or a standing rule allows it), `switch-all` runs it itself:

```
python3 -I <orca-move>/skills/switch/scripts/move.py move-all <twin> [--account <from>] [--wait 60] [--force] [--assume-limited] [--dry-run] [--skip-preflight]
```

It refuses while preflight lists a to-do for any session it moves (`--skip-preflight` overrides). Then it moves every live session of the account from outside, in seconds, without asking each one to take a turn. That is why it also works for sessions already out of quota. For each session:

- **idle**, or **waiting at the usage limit**: it writes the resume script and a short move note (title, reporting line, fleet, the MCP servers it had, and `## Saved before the move`: the session's state file, its last commit and whether it had uncommitted changes), ends the process with SIGTERM, waits up to 30 seconds for it to exit, then opens a new Terminal window with the resume script. When Terminal cannot, it prints the line to paste.
- **waiting on a question**: moved the same way, and its note gets a `## Re-ask on arrival` section: `after-move` asks the same question again (same options and previews), so it comes back waiting.
- **busy**: it waits up to `--wait` seconds for the session to settle, then skips it.
- **running a background command** (a CI watch, for example): moved only when the account is at its limit, since moving ends that command.
- **waiting on a permission prompt**: never ended without `--force`; the prompt waits for you. Forced, its note says to redo that step.

"At its limit" means an orca-quota reading of 100% whose reset is still ahead, or `--assume-limited`. It prints one line per session, moved or skipped and why, then checks that each window it opened shows the session running on the target ("running on <twin>" or "NOT SEEN"), and moves the session it runs in last (through `switch`'s own exit). `--dry-run` prints the same lines and changes nothing.

It ends other sessions' processes, so a Claude session runs it only once you have said to move (in that session, or as a standing rule in the project's rules file), and then runs it itself rather than handing you a line to paste or asking about each window. Its move notes list each session's crons, read from the transcript (every CronCreate since the process started, minus CronDelete), and every session it sent a message to, so `after-move` recreates the crons whatever the role and tells all of them the new address. Only when a transcript cannot be read does the note say the crons are unknown, and `after-move` rebuilds them from the project's `.claude/orca-strator.json` by role. `preflight` compares MCP servers both ways: a server working on the source that the target does not list at all (an account connector such as one added in claude.ai) is a to-do when a moving session called it, and servers only the target has are noted.

`move-all` runs only on your say-so (or a standing rule). [`orca-quota`](../orca-quota)'s `/quota auto on` never runs it: it uses the five-hour watcher below.

## The five-hour watcher: `watch.py`

```
python3 -I <orca-move>/skills/switch/scripts/watch.py seats [--json]
python3 -I <orca-move>/skills/switch/scripts/watch.py watch [--account <id>] [--session <id>] [--json] [--dry-run]
```

`seats` lists every account with its 5-hour and 7-day use, the age of its reading, and whether a new session may start there (fresh reading, 5-hour under `place_stop_percent`, 75% by default, 7-day under `place_weekly_stop_percent`, 70% by default), and flags `MOVE` on an account at or over `move_weekly_percent` (92% by default) of its 7-day window, whose sessions should move to an account with room (the orca-fleet Admiral does it through their orchestrators; `seats --json` rows carry `move`). `watch` decides, for every live session of the account (listed with orca-peers in the C locale), what it should do once the account passes `handover_percent` (85%) of its 5-hour window, busiest first:

- **move**: idle, no background command, nothing under it listening on a TCP port, under `max_context_tokens` (300000).
- **ask**: busy (working, or running a background command): hand over to a fresh session on the twin, once per session per 5-hour window. A session in an orca-fleet early-compaction trial (`compactTrial` in the project config) is never asked; it waits, and a move resumes it with the same `--autocompact` window.
- **wait**: everything else (idle but heavy, serving, waiting on the person) waits for the reset.
- **stay**: moved in the last 2 hours.

It refuses (exit 1) on a missing or stale reading (over 15 minutes), or when orca-peers lists no session; it acts on nobody when the reset is under 45 minutes away or no twin has room. It never ends a process: each session's orca-quota mod acts on its own line. Every move and ask is logged to `~/.config/orca-strator/moves/watch.log`. The thresholds are keys in `~/.config/orca-strator/config.yaml`.

Changed your mind after `switch` ran? `/orca-move:switch cancel` stops the helper and withdraws the exit request; the session stays where it is.

## Preflight

A seat the sessions never ran on lacks what they had: user-scope MCP servers, trust for the project folder, Chrome, and the logins of online MCP servers. Sessions moved there arrive without those tools. `move.py preflight <twin> [--account <from>] [--all] [--fix]` checks the sessions moving: run from inside a session, that session only (what `go` checks); with `--all`, or from outside, every live session of the seat (what `move-all` checks). For their project folders:

- the twin is logged in;
- it has the user MCP servers the source has (`--fix` copies their settings);
- each project folder is trusted, with the same `.mcp.json` servers approved (`--fix` copies). A folder inside a trusted folder counts as trusted, as Claude Code does (a subfolder of a trusted folder opens without the trust dialog); for a folder inside home, home and the folders above it never count;
- Chrome is set up like the source when the source has it on (`--fix` copies the four Chrome keys);
- every MCP server that works on the source also connects on the twin (`claude mcp list` run as the twin). Online servers need one sign-in per seat; preflight names them and the line that opens a setup window there (`CLAUDE_CONFIG_DIR=<dir> command claude`, where `command` skips a shell function named `claude` that might pick another seat). It never copies those logins: refresh tokens rotate, and two seats sharing one would log each other out.
- a twin moved to for the first time runs your `after_new_seat` command once with `--fix`, if you set one.

An MCP server the twin cannot use is a to-do only when a moving session called it: its transcript, the sessions it was copied from (`forkedFrom`, `formerNames`) and its subagents' transcripts are read for `mcp__<server>__` tool calls. Servers nobody called get a `warn:` line instead, and the move note lists them under `## MCP servers` so `after-move` reports them on arrival. When any of those transcripts cannot be found or read, every gap stays a to-do; when `claude mcp list` fails on either seat (no run, timeout or non-zero exit), preflight refuses. A server that must always block can be listed in the config key `mcp_always_needed`.

It prints "clean" or a numbered to-do list and exits 1 until clean. `go` and `move-all` run the same checks (without fixing) and refuse while a to-do is listed.

## Setup

Twins must already exist and be logged in on their own; this never reads or copies login tokens. Optional: the same `~/.config/orca-strator/config.yaml` that [`orca-peers`](../orca-peers) and [`orca-quota`](../orca-quota) read, pointing at an accounts file that names your accounts and marks twins with `twinOf` (see the orca-quota README). Without it, an account whose `projects/` is a link into another account's counts as that account's twin. An account may carry a `label` (a display name): every command that takes an account accepts its id or its label (case and spaces ignored), and `watch.py seats` shows `label (id)`.

Three optional keys in that config file, all off by default:

| Key | What it is for | Example |
|---|---|---|
| `resume_env_file` | A shell file of `KEY=value` lines sourced by every resume script before `claude` starts. A terminal opened before you added a key to your shell profile does not have it, and an MCP server needing it would fail. | `resume_env_file: ~/.config/mcp/secrets.env` |
| `after_new_seat` | A command preflight `--fix` runs once the first time a twin is moved to, for example to restart an app that reads the accounts file only at start. | `after_new_seat: launchctl kickstart -k gui/501/com.example.sessions` |
| `mcp_always_needed` | MCP servers that block a move even when the moving session never called them (comma list, names as `claude mcp list` shows them). Empty by default. | `mcp_always_needed: claude.ai Notion, sentry` |

Install it in every account of the family (twins that share `plugins/` share it automatically), and install [`orca-peers`](../orca-peers) too, so a moving session can find the addresses of the sessions it tells.

## What it reads and does

- **Reads**: its own pid record and transcript start (for the session id and folder), the Orca Strator config and accounts file, orca-quota's readings, and for preflight each seat's `.claude.json` (only the MCP server, project and Chrome settings it compares) and `claude mcp list`.
- **Writes**: move notes, resume scripts, a small plan file and a log per move in `~/.config/orca-strator/moves/`. `after-move` keeps the note as `<id>.done.md` and removes the rest. Preflight `--fix` writes the copied settings into the twin's `.claude.json`, and the twins it has seen to `~/.config/orca-strator/seats-seen`.
- **Opens**: one new Terminal window per moved session, running `sh ~/.config/orca-strator/moves/<id8>.sh`, only after that session's process has ended. Never types into a Claude prompt or an existing tab.
- **Ends processes**: only `move-all`, run after your say-so (or a standing rule): SIGTERM to the Claude processes of the account it moves, by the rules above.
- **Mod hooks**: `session.start` (writes where its `move.py` lives to `moves/move-py` for orca-quota, and starts a two second check for a move request addressed to this session); it reads the prompt box only when such a request exists, and runs `/exit` only then.
- **Never**: reads or copies login tokens (including MCP logins), moves a session between unrelated accounts, or sends anything off the machine.
- **Privacy**: see [PRIVACY.md](../../PRIVACY.md).

## Install

Needs Claude Code 2.1.310 or later, macOS, and Terminal.app for the automatic resume (other terminals get the line on the clipboard and a notification, to paste yourself).

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install orca-move@mehmetmutlu
```

A mod runs inside Claude Code with your permissions. Read the code before you install any mod.

## Known gaps

- Terminal.app only for the automatic resume; iTerm, Ghostty and others paste the line.
- Each moved session opens its own window; the old tabs stay open at their shell prompt, to close when you like.
- A shell function or alias named `claude` is bypassed on purpose: the resume script runs the `claude` on `PATH` with the twin's config dir.
- A session manager app that offers to reopen sessions which closed together may offer the sessions a `switch-all` just moved; dismiss that offer, or two copies could open.

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev). If it saves you time, you can [sponsor me on GitHub](https://github.com/sponsors/mutlumehmet) or [buy me a coffee](https://buymeacoffee.com/mutlumehmet).
