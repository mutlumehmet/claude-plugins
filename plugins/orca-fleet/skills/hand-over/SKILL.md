---
name: hand-over
description: Hands this session's work to a fresh session before its context fills. It writes a handoff note from its role's template (orchestrator, lane or checker), and with "start" opens the successor in a new terminal tab (a new session, never a fork) that reads the note, reports in, and takes over; this session stops once the successor confirms. Use when context passes about 70 to 85%, when an orchestrator says "write your handoff note" or "hand over now", or the user says "hand over", "handover", "start a fresh session", "write the handoff", "context is full".
argument-hint: "[start] [--account <id>]"
---

# Hand over to a fresh session

A long session gets slower and forgets early details as its context fills. The cure is a fresh
session with an empty context that reads one good note. A fork would carry the full context over,
so a handover always starts a new session.

A session in an early-compaction trial (see `compactTrial`; `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/trial_report.py" --is "<session name>"` exits 0 for it)
does not start this at the context lines; it compacts and reloads its state file instead, and
hands over only when the person asks, a seat move fails or the trial is stopped.

## 1. Write the note (always)

- **Ask gate first:** `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/ask_gate.py" --check`. Exit 1
  lists each row under `## Waiting on their yes` in your state file that lacks `what:`, `step:`,
  `asked:` (the decision channel id or link) or `last told:` (UTC), or was last told more than
  `askGate.maxAgeHours` ago (default 24). Fix each before the note: record the question in the
  decision channel, remind the person (a lane: through its reporter), set `last told:` from the
  clock (`date -u +%FT%TZ`), or move the row to Handed on with `owner:`. A hook refuses the Skill
  call for `hand-over` on the same rows. Why: an ask the person was never re-asked survived only in
  a state file while its session slept, and nothing stopped it.
- Find your role: admiral, orchestrator, lane or checker (from how this session was started, or its name).
- Copy `${CLAUDE_PLUGIN_ROOT}/templates/handoff-<role>.md` and fill every section from the files
  and the conversation. Exact ids, branches, shas, PR numbers, paths and commands; nothing from
  memory that a file can confirm. The next session knows only what the note says.
- **List what the person asked in this window (admiral and orchestrator).** Read your own
  transcript (path below) for every message the person typed since the last note, and write each
  in `## Asked by the person in this window, not finished` with its state and owner, unless it is
  finished. A request is never folded into a fleet table cell or a one-line summary.
- **Copy every Done when list word for word** (from the brief, orders or open item) into the
  note, each line marked holds (with evidence), left, or not checked. A list is never summarised:
  it is what the successor reports against, and nothing is done until every line holds.
- **List every yes you are still waiting for (every role).** Each yes this session asked the
  person for and did not get, and each drafted message not sent (an email, a WhatsApp, a ticket
  reply), goes in `## Waiting on the person's yes in this window` (admiral and orchestrator) or
  under `## Waiting on` (lane): the time asked, the exact yes sentence with its goal and reason
  (`conduct`, Questions for the person, step 8: the successor never heard them, and asks again
  from this row), what is held behind it
  (the draft text or its file path), channel and recipient, and its open-items id. Before saving,
  grep your note for `no yes`, `not sent`, `drafted` and `waiting`; any hit in another section
  that is a pending yes or an unsent draft moves there. Why: the successor never saw the person
  ask, so a held draft that sits in a clash or decision table is never asked again (27 Nov 2026,
  a staff reply waited a full Admiral handover unseen).
- **Every row needs an open-items id.** Any row in that table, in `## Waiting on the person's yes in
  this window`, or in `## Sent to other sessions, not yet confirmed` without one: add it to the open-items file now. Do not start the successor
  while a row has none. When you copy rows forward from your own predecessor's note, check each
  against the fleets' labels as in your role skill's State questions step 4 (only when the project
  runs several fleets), and give each copied row its keys (`resumes:`, `to:`, `owner:`) as that step says. A row stays in the note until it is taken: a row offered to another fleet
  moves to `## Sent to other sessions, not yet confirmed`, with its open-items id, until that fleet
  replies that it took it, and a row in `## Waiting on the person's yes in this window` is carried
  until the person answers or the receiving fleet confirms it holds both the yes and the draft.
- **Sweep for work you passed on (admiral and orchestrator).** Before writing, list every message
  this session and its subagents sent to another session since the last note (your SendMessage
  calls, and those in `<transcript folder>/<sessionId>/subagents/*.jsonl`). Each one that asked
  for new work goes in `## Sent to other sessions, not yet confirmed` with its open item id, unless
  the receiver has already replied that it took it. Also check the person's own requests from this
  session: each one is either done, in the open-items file, or in that table. Why: on 27 Nov 2026
  an Admiral's subagent sent a fix to an orchestrator that sat on a question to the person, the
  message was never read, the note named it in four words, and the next Admiral could not say who
  was working on it (nobody was).
- **Write your transcript path** in `## My transcript (backup)`: read `sessionId` from
  `~/.claude-<seat>/sessions/<your pid>.json` (the file whose `name` is yours). The successor reads
  it when the note is thin. Seats share one machine, so a successor on another seat can read it.
- A lane copies its reporting line into the note's `## Reports to` exactly as it stands now
  (`orchestrator <name>`, `parent "<title>" uds:<address> session:<id>` or `independent`), so the
  successor reports to the same place. A released lane stays released. In a project with several
  fleets, also write `## Fleet` with your fleet id (an orchestrator and every lane of a fleet), so
  the successor joins the same fleet; the Admiral writes `## Fleets` with every fleet's id,
  orchestrator and state.
- Name the successor: the same name with the number after `#` raised by one and the label after
  the middle dot kept as it is (`Lane 38 #4 · page access` becomes `Lane 38 #5 · page access`;
  `Lane 4 #3` becomes `Lane 4 #4`; a name without `#` gets ` #2`). Let the script do it, so the
  label survives (and a sleep mark on your title is dropped): `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/names.py" next "<your name>"`, adding
  `--fleet <id>` in a project with several fleets (an orchestrator or a lane), so the successor carries
  the fleet: `Lane 38 #4` becomes `Lane v1 38 #5`, `sprint 26 orchestrator` becomes
  `Orchestrator v1 #27`. The
  label changes only when the orchestrator gave this lane a different job and wrote the new label
  in the orders file; then add `--label "<new label>"`.
- Save it as `<files.handoffDir>/handoff-<slug>.md`, where the slug is
  `names.py slug "<successor name>"`: the name without its label, lowercase, spaces and `#` as
  dashes (`Lane 38 #5 · page access` becomes `handoff-lane-38-5.md`). The config is
  `.claude/orca-strator.json`; without one, use the project's notes folder.
- If the project is a git repo and the notes folder is tracked, commit the note on its own.

Without `start`: tell whoever you report to (the orchestrator, your parent, or the person) "handoff note ready: <path>" and keep
working; update the note again just before starting the successor.

**Parking instead of a successor** (a lane closed with work left, or told to wait): no successor
starts now, so the note is all that brings the lane back. After writing it, record the lane on the
shared parked list, with what should wake it:
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fleets.py" park --lane "<your name>" [--fleet <id>] --note "<note path>" --wake "<trigger>"`.
The session that later starts a successor from that note (`successor.py --prompt "/orca-fleet:join-lane <note>"`)
leaves the row alone: the new lane runs `fleets.py unpark` when it joins.

## 2. Start the successor (`start`)

1. Finish or park the step in hand: nothing half pushed, no merge mid way.
2. Update the note's state sections and the state file one last time (run `state_audit.py`; nothing
   MISSING).
3. Run:

   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/successor.py" --name "<successor name>" \
     --cwd "<project folder>" [--fleet <id>] [--state-file "<your state file>"] \
     --prompt "/orca-fleet:<conduct|join-lane|join-checker|admiral> <note path>"
   ```

   Start the successor from the newest cache folder, not the load-time plugin root: a session that
   has run for a while may hold an older `${CLAUDE_PLUGIN_ROOT}` (from 0.5.22 the script switches to
   the newest copy by itself; an older copy does not). Find it with
   `ls -d ~/.claude*/plugins/cache/*/orca-fleet/*/scripts/successor.py | sort -V | tail -1`, and never
   write a versioned cache path into the handoff note: the next session would copy it forward.

   Do not cut the script's output. It ends with one line,
   `compaction trial: IN (--autocompact <window>)` or `compaction trial: OUT (<reason>)`. When
   `compactTrial` in `.claude/orca-strator.json` lists the successor's role or fleet, that line
   must say IN before you report the handover: if it says OUT, close the new session and start it
   again from the newest copy. If the reason names another fix (pass --fleet, rename, fix the
   config), do that instead of restarting from the same command. Quote the line in your handover
   report, and never say a successor is in the trial without it.

   `--state-file` takes the path from your session record (`state_hook.py --show` prints it); the
   successor's record links back to you, so its first audit also covers what was typed to you after
   your last round. Without it, a fleet name still finds its role's file.

   An orchestrator of one of several fleets passes `--fleet <id>` and its prompt starts
   `/orca-fleet:conduct --fleet <id>`.

   It opens a new Terminal window in the same account. With `--account <id>` in this skill's
   arguments (orca-quota's seat watcher passes it when this account nears its 5-hour limit), add
   `--account <id>` to the command, so the successor starts on that account. Elsewhere it prints
   the command and copies it, for the person to paste.

   **Exit 3 means the seat check refused** (the target account is full or has no fresh quota
   reading; the message names accounts with room). Nothing opened, so you stay running and lose
   nothing: rerun with `--account <one it named>`. If it names none, tell your reporter (or the
   person) "no account has room for my successor" and keep working until told; never close
   without a successor that reported in.
4. Tell whoever you report to (a lane or checker; an independent lane tells the person) or the
   fleet (the orchestrator does this through the successor's `conduct`): "<you> hands over to
   <successor>, note <path>."
5. Wait for the successor's message "<successor> took over" (it sends it to you and to
   whoever it reports to by itself). Then delete your crons with
   CronDelete, reply "handed over, closing", and tell the person this window can be closed.
   Do not close it yourself.
6. From the moment you start the successor, anything the person types in this window (a forked
   subtask counts) is the successor's work. In the same turn: write it as an open-items row with
   their words and the time, send the successor "new from the person in my window after handover:
   <their words>, open item <id>, state <built / not built / waiting>; reply 'taken'", and open
   your reply to the person with "Not built yet: <what>. <successor name> has it as <id>." (for a
   built or waiting item, say that state instead of "Not built yet"). Never answer it only inside
   another reply. Then wait for "taken"; with none after a few minutes, resend once, then tell the
   person which window holds it. Why: an order typed 49 seconds after a takeover reached no file
   and no successor.

If no "took over" report (step 5) arrives within a few minutes, say so to the person with the
command to start the successor by hand, and keep the crons running.
