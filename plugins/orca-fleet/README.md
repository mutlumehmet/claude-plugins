# orca-fleet

Part of **Orca Strator**, a set of small plugins for running many Claude Code sessions at once. Each one installs on its own. **Most people install the bundle, [`orca-strator`](../orca-strator), which includes this one, then type `/orca`.**

**A compact orchestrator for Claude Code sessions.** One session plans and routes the work, lanes build, checkers verify each merged change, and two crons watch every session's context and hand work to a fresh session before it fills up. Full write-up with the teaser and slides: [mehmetmutlu.dev/projects/orca-fleet](https://www.mehmetmutlu.dev/projects/orca-fleet).

![Orca Fleet teaser: one orchestrator routes the work, lanes build, checkers verify, a status cron reads every session's context, a nudge cron wakes an idle lane, and a lane hands over to a fresh session](../../docs/images/orca-fleet-teaser.gif)

`orca-fleet` was called `orca-strator` until 0.1.x (renamed 27 October 2026, so the name says what it does). The name `orca-strator` now belongs to the Orca Strator bundle, which includes this plugin.

Runs a **fleet** of Claude Code sessions on one project: an orchestrator that keeps the plan, the crons and the merge queue; lanes that each build one stream of work; checkers that verify each merged change once on staging. When a session's context fills, it hands over to a fresh session that reads one note and carries on. The plugin holds the roles and templates only; your project keeps its own facts and rules in one config file.

![orca-fleet: conduct runs the fleet and its crons, lanes and checkers report to it, and a session near full context hands over to a fresh one](../../docs/images/orca-fleet-flow.png)

| Skill | What it does |
|---|---|
| [`conduct`](skills/conduct) | Makes this session the orchestrator: takes over from a handoff note, keeps a status cron and a nudge cron, tells the fleet to report to it |
| [`join-lane`](skills/join-lane) | Makes this session a lane: one stream of work, `ready to merge #N, head <sha>, SAFE` when a PR is done |
| [`join-checker`](skills/join-checker) | Makes this session a checker: works through the preview ledger, one staging check per merged change |
| [`hand-over`](skills/hand-over) | Writes the handoff note at about 70% context and, with `start`, opens a fresh successor at about 85% |
| [`admiral`](skills/admiral) | Runs several fleets in one project from above: starts and closes fleets, an hourly roll-up, the shared merge lock, numbered claims and the shared checker pool |

## How a fleet runs

1. Open one session for the orchestrator and run `/orca-fleet:conduct` (or `/orca-fleet:conduct <handoff note>` to take over).
2. Open a session per lane, named `Lane 1 · page access`, `Lane 2 · email sync` and so on (a label of at most three plain words after the middle dot, no ids; the orchestrator picks it and handovers keep it), and run `/orca-fleet:join-lane`. Checkers run `/orca-fleet:join-checker`. Each reports to the orchestrator by itself. A lane can instead report to the session that started it, or work on its own with you: see [who a lane reports to](skills/join-lane/README.md#who-a-lane-reports-to).
3. The orchestrator's status cron reads every session's context use and nudges the ones that should write a handoff note or hand over; its nudge cron wakes lanes that went idle with work left.
4. A session that hands over writes its note, opens `<name> #2` in a new Terminal tab (same label: `Lane 38 #4 · page access` opens `Lane 38 #5 · page access`) with the note as its first prompt, and closes once the successor says "took over". `successor.py` always starts the new session with `-n <name>` and, by default, `--remote-control <name>` (with or without `--account`), so it shows under its own name in the terminal, the resume picker and the Remote Control list in the Claude app. The flag is needed even when Remote Control is on for all sessions by the account setting: `-n` alone left the list showing an automatic host name. It names the same one remote session, it does not open a second. `--no-remote-control` leaves it out, for a seat where Remote Control is not allowed. `--state-file <path>` hands the new session its state file (see State file and session record) through `ORCA_STATE_FILE`, `ORCA_ROLE` and `ORCA_FLEET`, plus `ORCA_PREVIOUS_SESSION` when the new name continues this session's role (a handover, also across a fleet rename); without the flag a fleet name still gets its role's file when it exists. `--model <name>` starts the session on that model (`claude --model`); the skills start routine roles (checkers, watch or loop lanes, idle orchestrators) with `--model sonnet`, and a handover keeps the model through `ORCA_MODEL`.
5. With several accounts and orca-move installed, `successor.py` first checks the target account with orca-move's `watch.py seats` (the reading orca-quota keeps): an account at or over `place_stop_percent` of its 5-hour window, at or over orca-move's `place_weekly_stop_percent` (70% by default) of its 7-day window, or with no fresh reading is refused with exit 3, nothing opens, and the message names the accounts with room (pass `--account <id>`; an account's `label` from the accounts file works too). A refused hand-over leaves the old session running. `--any-seat` overrides; `successor.py --seats` prints the table, with a `FILLING:` line under any account whose 5-hour use is forecast to reach 100% before its reset, or is within 15 points of `place_stop_percent` (it keeps each account's readings in `~/.config/orca-strator/seats-history.json` and names the accounts to move busy sessions to), and, given `--skill-version <v>`, a `STALE SKILL:` line when the calling session loaded older skill text than the installed plugin; every decision is a line in `~/.config/orca-strator/moves/place.log`. Without orca-move, or with no quota readings at all, it starts as before with a note.
6. A session that has run for a while may call an older `successor.py` than the one installed (its plugin root is the version it loaded at start). From 0.5.22 the script checks the plugin cache: when a newer, complete version folder sits next to its own (not marked orphaned, with `successor.py` and the modules it imports), it runs that newer `successor.py` with the same arguments, once, says so, and logs a `reexec` line in `place.log` (not for `--dry-run`, `--seats` or `--help`). It picks the highest such folder, so a rollback only takes effect once the higher folder is gone. A flag must never be removed or renamed, since older sessions pass theirs on. An older copy does not switch, so start successors from the newest cache folder and never write a versioned cache path into a handoff note.
7. Every start ends with one line read from the command it built: `compaction trial: IN (--autocompact <window>)` or `compaction trial: OUT (<reason>)`. IN is read only from the flags after the name, never from the prompt. The OUT reason says what to fix: no `compactTrial` in the config, a lane or checker, a name that is not an Admiral or orchestrator name (rename it), an orchestrator with no fleet (pass `--fleet`), a role or fleet not listed, or a bad window (fix the config). A copy older than 0.5.23 prints no line. The hand-over skill makes the session that hands over quote it, and restart the successor from the newest copy when `compactTrial` lists its role or fleet but the line says OUT, or, when the reason names another fix (pass `--fleet`, rename, fix the config), do that instead.

## Several fleets in one project

One repo often holds several streams of work at once (a main build, an agent layer, a data
migration). Give each its own fleet: add a `fleets` map to the config, start each orchestrator with
`/orca-fleet:conduct --fleet <id>`, and run `/orca-fleet:admiral` in one more session above them.

- **Names say the fleet.** `Orchestrator <id> #n`, `Lane <id> <N> #n · <label>` (lane numbers
  stay unique project wide), `Admiral #n`; checkers keep `Checker A #n`. `/peers` groups the list by
  fleet: the Admiral and shared checkers, then each fleet's orchestrator and lanes.
- **Each fleet keeps to itself.** A lane records its fleet (`reporting.py --fleet <id>`, shown by
  `/peers` as `fleet: <id>`), its orchestrator counts and nudges only its own fleet, and a lane
  follows a "report to me" only from its own fleet's orchestrator.
- **Fleets can talk.** `fleets.py list` gives every fleet's orchestrator and the Admiral.
  Orchestrators agree merge order and shared files with each other; a lane may message another
  fleet's lane to coordinate, copying its own orchestrator, but takes orders only from its own.
- **What they share is guarded.** Every merge into the shared branch takes the merge lock
  (`fleets.py lock take`), so two fleets never merge at once. Numbers that must not collide
  (migration numbers, lane numbers) are claimed with `fleets.py claim` or `fleets.py next`.
- **The Admiral** starts and closes fleets, gives the person one hourly roll-up, runs the shared
  checker pool (it adds checkers when the ledger backs up, with no upper limit), breaks a stale lock,
  settles clashes and keeps the person's loops. It never builds and routes through the orchestrators.
- **Starting and closing sessions.** An orchestrator or the Admiral starts any lane with
  `successor.py` and closes one with `fleets.py close` after asking it to park its work. `close`
  refuses this session, the Admiral, and anything outside the caller's fleet (the Admiral may close
  any session but itself).

**Parked lanes.** A lane closed with work left is parked: after its handoff note, `fleets.py park --lane "<name>" [--fleet <id>] --note <note> --wake "<trigger>"` records it in the project's shared directory, keyed by fleet and lane name (without `#<n>` or label, so a handover keeps the same row). The fleet comes from the name when `--fleet` is left out; a `--fleet` that contradicts the name is refused, and `Lane admiral <N>` lanes have no fleet. `fleets.py unpark --lane "<name>" [--fleet <id>]` removes the row and is a no-op when the lane was not parked, so join-lane runs it on every start from a handoff note. Only the lane itself (the same lane under any `#<n>` or label) unparks with no more said: any other session must pass one `--retire "<item>=<merged PR#|lane now holding it|dropped by the person>"` for each item under the note's "Where the work is" headings, and the script refuses while any item is unaccounted for, a `--retire` names no item or several, the note lists nothing there without `--no-work-items`, or the note cannot be read (`--note <path>` points at where it is now; it never replaces a readable note). Every line under the heading counts (list items, table rows, prose); `#` lines inside code fences do not end it. `fleets.py parked [--fleet <id>] [--json]` prints only the parked lanes; `fleets.py list` prints them under each fleet (asleep and closed fleets included), then unregistered fleets and lanes of no fleet, each on one line that starts with `parked:` and quotes its wake trigger. Retiring or sleeping a fleet keeps its rows. The Admiral's roll-up, its takeover report and its handoff note list them, so a parked lane is found again after a crash or a restart.

**Sleep and wake.** A fleet with nothing to build can sleep instead of closing: `conduct sleep` deletes the orchestrator's status and nudge crons, marks the fleet `asleep` (`fleets.py sleep --fleet <id>`, shown by `fleets.py list`), writes `asleep since <time>` in its state file, pauses its job registry rows, and adds the sleep mark (the 💤 emoji) to the end of its title with `scripts/rename_self.py --sleep`. `conduct wake` reverses each step and recreates the crons from the config. The Admiral's roll-up gives a sleeping fleet one line and sends it no FYIs; `admiral sleep <id>` / `wake <id>` route the person's ask to the orchestrator. A sleeping orchestrator still answers messages, and work for it wakes it. Every name match ignores the mark and a successor never carries it. The title changes in the transcript only (the custom-title line `/rename` writes): peers and fleet tools show it at once, but the prompt bar, the pid record name and the Remote Control name keep the old name until the session is renamed by hand (a session dashboard may type `/rename` for it). A successor that takes over a sleeping fleet runs it awake.

A config without `fleets` is one fleet, exactly as before.

Sessions talk with SendMessage. [`orca-peers`](../orca-peers) finds their addresses in every account and reads their context use, so install it too. [`orca-move`](../orca-move) moves sessions to a twin account when one nears its limit, and [`watch-ci`](../dev-workflow/skills/watch-ci) watches merges, when installed.

## Project config

`.claude/orca-strator.json` in the project. `conduct` asks for it once if it is missing. An example is in [`templates/orca-strator.example.json`](templates/orca-strator.example.json).

| Key | What it is for | Required | Default |
|---|---|---|---|
| `fleet` | Title prefixes of this fleet's sessions, e.g. `["Lane", "Checker"]` | No, but without it and without a handoff note `conduct` asks before messaging anyone | none |
| `rules` | The file that says who may merge what and what always needs a person; every role follows it | Yes | |
| `decisions` | Where questions for the person are recorded (a database, an inbox file), so sessions keep working instead of waiting on a question box | No | the decision list the rules file names, else the open-items file |
| `investigator` | The project's investigator agent, run when the person corrects a status, to find why it was wrong and propose one fix to the skill or rule that owns it | No | an agent named `*-investigator` in the project or user agents folder, else none (the session says what was missed and which source would have caught it) |
| `validator` | The project's validator agent, run on a status answer that crosses fleets or that the person may act on, against its Done when list and the live source, and on every draft question before a question box reaches the person, against the topic's `references` | No | an agent named `*-validator` in the project or user agents folder, else the session checks each line itself |
| `references` | A map from topic to the sources that bind it (specifications, manuals, decision records), each a list of paths or short descriptions, e.g. `{"invoices and billing": ["docs/billing-spec.md"]}`. Opened before any question to the person, before one is recorded and before a Done when list is written; where they speak, the session acts and says so in one line instead of asking. Lanes read their topic's entries at start, and a lane's question carries a `Checked:` line naming each place searched | No | none: the rules file and the person's own words only |
| `repo`, `ci.gateJob`, `ci.gatedStatus` | The repository and CI names, for watching merges | No | |
| `files.orders`, `files.ledger`, `files.openItems` | The orders file, the preview ledger and the open-items list; created from the templates when missing | Yes | |
| `files.handoffDir` | Where handoff notes go | Yes | |
| `crons.status`, `crons.nudge` | The minutes past the hour for the two crons | No | `13,43` and `4,19,34,49` |
| `handover.prepare`, `handover.start` | Context percent for writing the note and for starting the successor | No | `70` and `85` |
| `checkers.testAccounts` | Where checkers sign in, and with what | No | |
| `fleets` | Several fleets: `{ "<id>": { "label", "files": {"orders"}, "crons" } }`; each entry lays its values over the top-level ones | No | one fleet |
| `defaultFleet` | The fleet of sessions that recorded none (lanes started before the project had fleets) | No | none: such sessions are asked |
| `files.stateDir` | Where each role's state file lives (see State file below) | No | `<handoffDir>/state` |
| `stateFile.standingYesKinds` | The narrow kinds of standing yes the project allows (e.g. `named PR merge`). A standing yes line whose first field is not one of them always prints as expired; with none set, every standing yes prints as expired | No | none |
| `stateFile.personNames` | Names `state_answer.py` reads as the person in an `owner:` key (besides "the person" and "you"), so a row they own with `resumes:` prints under Waiting on you, never as handed on | No | none |
| `compactTrial.window`, `compactTrial.roles`, `compactTrial.fleets`, `compactTrial.maxCompactions`, `compactTrial.days` | Early-compaction trial: the Admiral (`roles` lists `admiral`) and orchestrators (`roles` lists `orchestrator`, or `fleets` lists their fleet) start with `--autocompact <window>` and compact instead of handing over; lanes and checkers never take part. `scripts/trial_report.py` prints compactions, audit misses and carried yeses per trial session, and whether the trial has ended: `maxCompactions` compactions in total across all trial sessions (default 8) or `days` days from the first trial launch (default 7), whichever comes first. Only this project's sessions count (cwd under the same project root, so start trial sessions in the main checkout), one trial per project (counts are never reset) | No | no trial |
| `jobRegistry` | Where the project lists everything that runs on its own (crons, loops, watchers, scheduled jobs), for example a Notion data source. Every role adds or updates a job's row in the same turn it creates, changes, pauses or stops it | No | none: no registry is kept |
| `topicBoard` | Where the project lists every topic the person is dealing with, for example a Notion data source. Every role adds or updates its topic rows (status, Window, next step, item id, last update) in the same turn a topic comes up, moves, changes window, or starts or stops waiting on the person; only the person marks a row done. Each Admiral roll-up compares the board with open-items rows and decision channel entries raised or changed since the last roll-up or in the last 48 hours (whichever is longer) and prints `topics board: N added, N refreshed`, or `topics board: not reachable` | No | none: no board is kept |
| `admiral.crons.rollup`, `admiral.files.orders`, `admiral.checkers.min` | The Admiral's roll-up minute, its orders file, and checkers kept when the ledger is empty | No | `28`, `<handoffDir>/admiral-orders.md`, `1` |

## State file and session record

The person's asks live in chat, and chat is what a compaction or a handover loses. So each fleet role keeps one **state file** (`<stateDir>/<name base slug>.md`, e.g. `notes/state/lane-38.md`; a handover keeps the same file), from [`templates/state.md`](templates/state.md): open asks in their words, waiting on their yes, work in flight, drafts not sent, questions to others, standing yeses, decisions, rules learned, and "Reviewed, no ask". The session writes it in the same turn something appears; the open-items list stays the master and is linked by id.

- **Session record**: `~/.config/orca-strator/records/<sessionId>.json` (seat, device, cwd, worktree, role, fleet, state file, previous session, start and audit times), one per session id, written by the hook below and read by other orca pieces. `scripts/session_record.py` documents the fields.
- **Hook**: `scripts/state_hook.py` as a SessionStart hook (startup, resume, clear, compact) writes the record and prints the state file's path and its open sections (capped). A standing yes shows as live only after a compaction of the same session that recorded it, given after its last fresh start; on startup, resume, clear or a seat move it shows as expired. Solo sessions get a record and no output. Errors go to `~/.config/orca-strator/logs/state-hook.log`, never to the session.
- **Audit**: `scripts/state_audit.py` lists every message the person typed (including messages typed while the session was busy, and question-box answers; slash commands left out) whose 8-character id the state file does not cite. Status rounds run it for their own session; `--week` writes a scorecard for another session to grade.
- **State questions**: asked "what's the state?", the Admiral, orchestrators and lanes run `scripts/state_answer.py` and paste its output first, adding nothing above it, and run `state_answer.py --check <draft>` before sending (exit 1 unless the draft opens with the script's Waiting on you block). The script reads only the session's own state file (and, with `--with-handoff`, its own newest handoff note), never orca-peers or another fleet's files, and prints: **Waiting on you** (rows with a `resumes: <item>` key, and keyless rows the person still owes marked "(no resumes: key yet)", else "Nothing is waiting on this session"), the source files and read time, **In hand** (at most 15 rows), "Sent to other sessions" (rows with `to: <session>` or in Questions to others, each "our work continues" or "our work stops at <item>", never blocking) and "Handed on, not ours:" (rows with `owner: <someone else>`; the person is never handed on). The role skills' owner and fleet-label rules decide which key a row gets (syntax in `templates/state.md`). The Admiral adds its per-fleet roll-up lines below the script output.
- **Transcript reader**: `scripts/transcript.py`, shared by anything that reads the person's messages.
- **Answer-first hook**: `scripts/answer_first_hook.py`, registered by the plugin itself (`hooks/hooks.json`, no settings step) as a PreToolUse hook on AskUserQuestion. In focus view only a turn's final text is shown, so an answer written before a question box in the same turn is never seen. It looks only at the current turn: when the person's input in this turn (a message, or a box answer's typed notes) is a question (a `?` outside links, a sentence opening with a question word such as what, why, how, is or can, or "why", "how" or "what" anywhere in an input under 400 characters) and the session has written more than 300 characters since it in this turn, the hook refuses the box (exit 2) and tells the session to end the turn on its answer and open the box next turn, or to move the answer into the recommended option's preview. A turn started by someone else (a peer, a task notification, a plugin) never blocks. Limits: any read or parse error lets the box through, and Claude Code may not have written the newest transcript entries when the hook fires, so the hook can miss a box that should wait (it fails open); the question test is a heuristic.
- **Cron registry**: `scripts/cron_registry.py`, a PostToolUse hook on CronCreate and CronDelete registered in the plugin's `hooks/hooks.json` (nothing to set up), keeps each session's crons in `~/.config/orca-strator/crons/<sessionId>.json` (session name, cron id, schedule, recurring, durable, first 120 characters of the prompt, created time, and the expiry the tool reported; a delete removes the entry). Each update holds a per-session file lock, so crons made in parallel tool calls are all kept. Session crons otherwise live only in the session's memory. `cron_registry.py --list [--json]` prints the crons of live sessions only: a file whose session has no running process counts as gone (a reused pid is caught by comparing the process start time with the session record's), and `--prune` deletes it (and any lock file left with no registry file); so do a cron made before the session's current process started unless it is durable (a resume or seat move keeps the id, not the crons), a one-shot whose time has passed and a recurring cron past the expiry the tool reported, else 30 days (Claude Code expires those itself). Crons made before the hook was installed are not listed. It prints nothing as a hook; errors go to `~/.config/orca-strator/logs/cron-registry.log`.

Setup, once per machine, then register the launcher in the project's `.claude/settings.json` (it runs the newest installed orca-fleet, so updates need no settings change):

```
python3 "$(ls -d ~/.claude*/plugins/cache/*/orca-fleet/*/scripts/state_hook.py | sort -V | tail -1)" --install-launcher
```

```json
{ "hooks": { "SessionStart": [ { "matcher": "startup|resume|compact|clear",
  "hooks": [ { "type": "command", "command": "python3 \"$HOME/.config/orca-strator/bin/orca-state-hook.py\"" } ] } ] } }
```

## Templates

The [brief](templates/brief.md) for a new lane or fleet (with its Done when list), handoff notes for each role ([admiral](templates/handoff-admiral.md), [orchestrator](templates/handoff-orchestrator.md), [lane](templates/handoff-lane.md), [checker](templates/handoff-checker.md)), the [orders file](templates/orders.md), the [preview ledger](templates/preview-ledger.md), the [open-items list](templates/open-items.md) and the [state file](templates/state.md).

A brief for a skill or plugin edit starts with a **Promise:** block (the person's words and the reply they were given) and lists every existing line in the plugin (every skill, template and README it ships) that limits or contradicts that promise, each marked keep, change or drop (the brief template has a `## Promise` slot for it, and orchestrators use it too when a lane's job is a skill or plugin edit); the validator gets the same block and says NOT SAFE when the diff keeps a limit the promise drops.

## What it reads and does

- **Reads**: the project config and the files it names, the handoff notes, and live sessions through orca-peers, and, in the answer-first hook, the current session's own transcript before a question box.
- **Writes**: the orders file, ledger, open-items list and handoff notes in your project; a lane's reporting line in `~/.config/orca-strator/reporting/`; every session's crons in `~/.config/orca-strator/crons/` (the cron registry hook); with the state hook registered, a session record per session in `~/.config/orca-strator/records/`, the launcher in `~/.config/orca-strator/bin/` and its error log in `~/.config/orca-strator/logs/`; with several fleets, the fleet directory, merge lock and claims in `~/.config/orca-strator/fleets/<project>/`; scheduled crons in the orchestrator's session (session only).
- **Opens**: a new Terminal window for a successor, only during `hand-over start`, or for a new lane when you ask a session to start one. Elsewhere it copies the command for you to paste.
- **Closes**: a session only through `fleets.py close`, run by an orchestrator or the Admiral after the session parked its work, within the limits above.
- **Asks**: questions for you go to the project's decision channel (the `decisions` key, else your rules file's decision list, else the open-items list) and up the reporting line, and the session keeps working. A question box, which stops a session until you answer, is kept for when nothing else can move or you are talking in that window; a session that must wait says "waiting on the person" so the Admiral can point you to it. Before asking, a session checks your own words in the session, orders and open items, and does not ask you to confirm what you already decided. It also opens the topic's `references`; every fact sent to you carries a source the sender opened itself in that turn (`file:line`, query, URL) or the words "not checked", since another session's sentence is never a source. A lane's question carries a `Checked:` line, is one topic, and passes the validator before any question box reaches you. When a request cannot run through the fleet's own tooling (a checker, a script, a test account, a job) because an account, route or permission is missing, the first option offered is to extend that tooling, marked Recommended; a manual stopgap comes later, labelled "stopgap, one-off". A question that offers a manual route is not sent unless it carries an "extend the tooling" option or, where the tooling cannot be extended, a "Why not the tooling:" line saying why. When your last message asks a question, the session answers it as the last text of a turn and opens any question box only in the next turn (or puts the whole answer in the recommended option's preview), because focus view shows only a turn's final text; the answer-first hook enforces it. Lanes, checkers, orchestrators and the Admiral follow it alike.
- **Saved means a pointer**: a reply from the Admiral or an orchestrator that says saved, recorded, updated or remembered names what was written in that turn: a `file:line`, a commit sha, or the record's link or id (a database row, an issue, a page); with none of these, it says "not saved yet".
- **Done when**: every lane brief, orchestrator brief and open item carries 3 to 8 checkable lines, written from the primary source (not memory), agreed with you. Sessions report against them, and nothing is reported done or closed until every line holds, measured now. A status answer you may act on, or one that crosses fleets, goes through the project's validator agent first; when you correct a status, the project's investigator agent (if any) finds the cause and proposes one fix for your yes.
- **Never**: decides merge rights by itself (they come from your rules file), forks a session, or closes this session or the Admiral.
- **Privacy**: see [PRIVACY.md](../../PRIVACY.md).

## Install

Needs Claude Code 2.1.310 or later. The successor window needs macOS Terminal.app.

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install orca-fleet@mehmetmutlu
/plugin install orca-peers@mehmetmutlu
```

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev). If it saves you time, you can [sponsor me on GitHub](https://github.com/sponsors/mutlumehmet) or [buy me a coffee](https://buymeacoffee.com/mutlumehmet).
