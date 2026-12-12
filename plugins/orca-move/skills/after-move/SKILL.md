---
name: after-move
description: Finishes a move to another account after `/orca-move:switch` or `move-all` resumed this session there. It checks the new seat (account, MCP servers, Chrome) and reports gaps first, reads the move note, recreates the session's crons (from the project's orca-strator.json when the note could not list them) and background work, and sends its new message address to every session on the note's list, and asks again any question the move closed. Use right after a session was resumed by orca-move (the resume line runs it), or when the user says "after move", "finish the move", "re-announce my address", "we moved accounts, restore the crons".
---

# After a move

This session was just resumed in another account by `orca-move`. Its old process, crons and
background jobs ended; its message address changed.

1. Read `~/.config/orca-strator/moves/${CLAUDE_SESSION_ID}.md`. If there is no note, this session
   may be a **copy**: when every seat is its own organization, Claude Code asks "This session belongs
   to another account" at the first message after the resume, and "Copy to <account> and continue"
   switches this same process to a NEW session id titled "<first prompt> (Branch)" or "(Branch N)".
   Find the original id in this process's pid record, `$CLAUDE_CONFIG_DIR/sessions/<pid>.json`
   (the one whose `sessionId` is `${CLAUDE_SESSION_ID}`): the last entry of `formerNames` holds the
   old `sessionId` and name. Read `~/.config/orca-strator/moves/<that id>.md` instead, and use that id
   wherever these steps say the note's session. orca-fleet (0.5.76 and later) carries the fleet name,
   role, state file and reporting line over to the copy at this first prompt and says so in its
   context; step 4b restores the name and the Remote Control link by itself; say the old session id is closed. No note under either id: say this session
   has no pending move and stop.
   When the note has `## Saved before the move`, read it now: it names the state file and its last
   commit. If it says UNCOMMITTED CHANGES, or no state file was recorded, read the whole state file
   and then the end of the transcript, and write back into the state file any open ask, waited yes,
   piece of work in flight, unconfirmed send, lock or background wait it is missing, then commit
   it, before acting on anything. Take back or release each lock or claim it lists.
2. **Verify the new seat** before anything else, because a session that arrives without its tools
   fails later in ways that look like other bugs:
   - **Account:** `$CLAUDE_CONFIG_DIR` (unset means `~/.claude`) is the target the note's title
     names. If not, say "arrived on the wrong account" first in the report: a shell function
     named `claude` may have overridden the variable.
   - **MCP servers:** every server under `## MCP servers` should show up as tools
     (`mcp__<server>__...`). Use ToolSearch with each server's name, since servers still
     connecting appear late. List each one missing. A line "not working on <account> at the
     move" names servers preflight let through because this session never called them: report
     each still missing as "not signed in on <account>, sign in with /mcp when it is needed",
     not as a failure of the move.
   - **Chrome:** when the old session had Chrome (the resume line carried `--chrome`, visible with
     `ps -o command= -p $PPID`), the `mcp__claude-in-chrome__*` tools should exist.
   Put any gap at the very top of the report, with the fix: "sign in to <server> on <account>
   with /mcp", or "run `move.py preflight <account> --fix` on the next move". Then carry on.
3. **Crons:** recreate each one under `## Crons` with CronCreate, same schedule, same
   recurring flag, same prompt, whatever this session's role (a lane's crons come back too).
   `move-all` reads them from the transcript (every CronCreate since the process started, minus
   CronDelete); "none" means there were none. Only when the section says the crons are unknown
   (the transcript could not be read), rebuild them by
   role from the project's `.claude/orca-strator.json`, because that file is where every fleet's
   schedule is set:
   - an orchestrator (title `Orchestrator <fleet> #n`, or `Orchestrator #n` in a one-fleet project):
     the crons of its fleet. With orca-fleet 0.5.68 or later (`claude plugin list` shows the
     version; the script is in that version's folder under the plugins cache,
     `<config dir>/plugins/cache/<marketplace>/orca-fleet/<version>/scripts/`), run `cron_lines.py
     orchestrator [--fleet <id>]` and create exactly the lines it prints (status always; nudge only
     when the config sets `crons.nudge`). Older orca-fleet: the status and nudge crons from
     `fleets.<id>.crons`, else the top-level `crons`, each value as a minute field (`<value> * * * *`)
     or as written when it is a full five-field cron, with the prompts `/orca-fleet:conduct status`
     and `/orca-fleet:conduct nudge` (add `--fleet <id>` when the project has a `fleets` map; no
     nudge cron when `crons.nudge` is absent);
   - the Admiral (title `Admiral #n`): `cron_lines.py admiral` (older orca-fleet:
     `admiral.crons.rollup`, a minute field or a full cron, with `/orca-fleet:admiral rollup`);
   - anyone else (lanes, checkers, sessions outside a fleet): no crons.
   - a session whose title ends with the sleep mark (an orca-fleet orchestrator put to sleep with
     `conduct sleep`): no crons, whatever its role; it gets them back when it wakes.
   Without that file, or with a role it does not cover, recreate nothing and say so in the report.
   When the project config has `jobRegistry`, update the registry row of each cron you recreated
   (new cron id, this session's name and seat, last checked), because the old ids died with the
   old process.
4. **Background work:** start again each command under `## Background work` and under
   `## Background work stopped for the move` (written by the Stop hook as the session stopped its
   tasks before exiting), in the background, the same way it ran before. Skip anything the note
   marks as finished and anything no longer needed (a CI wait for a run that has ended).
4b. **Remote Control and name:** run `python3 -I <this plugin>/skills/switch/scripts/move.py relink`.
   A session resumed through the "Copy to <account> and continue" box comes back with no Remote
   Control link and a "(Branch N)" name; relink asks the orca-move mod to run `/rename <name>` and
   `/remote-control <name>` in this session once the turn ends (no prompt). It checks the live link (the pid record's `bridgeSessionId`), not the start flag, so a session started without `--remote-control` is relinked the same way. Put its line in the
   report only when it asked for something; if the mod is not loaded it prints the one exact
   command for the person to type.
5. **New address:** find this session's own address: the `messagingSocketPath` in
   `$CLAUDE_CONFIG_DIR/sessions/<pid>.json` (or `~/.claude/sessions/` when the variable is
   unset) whose `sessionId` is `${CLAUDE_SESSION_ID}`, written as `uds:<path>`. `/orca-peers:peers`
   shows it too, marked "(this session)".
6. **Tell:** send each session under `## Tell after the move`, and the session under
   `## Reports to` when the note has one (it has to know where its report line now lands), after
   checking its current address with peers (it may have moved too). If this session keeps a
   reporting record (orca-fleet's `reporting.py`), it does not need rewriting: it names the
   reporter, not this session's own address.

   ```
   <this session's title> moved to <account>. New address: uds:/tmp/cc-socks/<pid>.sock
   ```
7. Rename the note to `<session id>.done.md` (keep it as the record), delete
   `~/.config/orca-strator/moves/<first 8 of the id>.sh`, `.json`, `.exit`, `.stopblocks`, `.bg` and `.rc` if present (an empty `.rc` means the mod already ran it).
8. Report in two or three lines: any gap from step 2 first, then the account it now runs in, what
   was restored, who was told, and what it is still waiting on (from `## Waiting on`). For each
   piece of work in `## Waiting on` that was sent to another session with no "taken" reply, ask
   that receiver again (new address from peers) whether it took it.
9. **Re-ask on arrival:** when the note has that section, this session was waiting on the person
   and the move closed its question box. Write the report of step 8 first, as text: the question
   box covers the screen, and a report after it would wait for the answer. Then find the last open question at the end of the transcript
   (the AskUserQuestion that never got an answer) and ask it again with AskUserQuestion: the same
   question, header, options and previews, word for word, so the person can answer as if nothing
   happened and the session shows as waiting again. For a permission prompt, run the step that
   asked again. Otherwise carry on with the work.
