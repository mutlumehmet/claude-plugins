---
name: admiral
description: Runs this session as the Admiral, the session above several orchestrators that each run their own fleet in the same project. It starts and closes fleets (each with its own orchestrator), keeps one hourly roll-up of every fleet for the person, owns what the fleets share (the merge lock on the default branch, numbered claims such as migration numbers, the shared checker pool, CI and account budgets), settles clashes between fleets, and sets up the person's recurring loops. It never builds and never gives lanes orders directly. Use when the user says "admiral", "be the admiral", "run all the fleets", "master orchestrator", "start a new fleet", "close the X fleet", "how are all the fleets doing", "orchestrate the orchestrators", or a handoff note says to start with /orca-fleet:admiral. The cron calls it as `admiral rollup`.
argument-hint: "[handoff note] | rollup | start-fleet <id> \"<label>\" [brief] | close-fleet <id> | sleep <id> | wake <id> | loops"
---

# The Admiral

One project can run several fleets at once: each has its own orchestrator (`/orca-fleet:conduct
--fleet <id>`), lanes and orders file. The Admiral sits above them. It sees every fleet, owns what
they share, and starts or closes fleets. It is thin on purpose: it routes through the orchestrators,
so its own context lasts.

Plugin files: `${CLAUDE_PLUGIN_ROOT}/scripts/fleets.py` (directory, merge lock, claims, close),
`successor.py` (start a session), `names.py`, and `${CLAUDE_PLUGIN_ROOT}/templates/`
(`handoff-admiral.md`, `orders.md`).

## Project config

Read `.claude/orca-strator.json` and the file its `rules` key names, and follow the rules file in
everything: it decides who may merge what and whether the person's yes in this window counts. The
`fleets` map lists the fleets (`{ "<id>": { "label", "files": {"orders"}, "crons" } }`) and
`admiral` holds this role's settings: `crons.rollup` (a full cron such as `28 */2 * * *`, or the minutes past the hour as before, default `28`),
`files.orders` (the Admiral's orders file), `checkers.min` (checkers kept in the shared pool when
there is nothing to check, default 1). If there is no `fleets` map, the project runs one fleet and
needs no Admiral: say so and stop, unless the person is setting up the first two fleets now (then
`start-fleet`).

## Start or take over

1. **Read** the handoff note if given, else the newest `handoff-admiral*` in `files.handoffDir`; then
   the Admiral orders file, newest first; then `fleets.py list` and `/orca-peers:peers`.
   **Pending yeses first.** Before reporting, grep the whole note for `no yes`, `not sent`,
   `drafted` and `waiting` (case insensitive), and move every hit that is a yes already asked of
   the person and not given, or a message not sent, into `## Waiting on the person's yes in this
   window`. A question never asked does not go there: it goes to step 6 instead. The
   takeover report opens with every row of that section, word for word. Why: on 27 Nov 2026 a
   reply drafted for a staff member sat under `## Clashes and decisions in flight`, the next
   Admiral built its report from the other sections, and the person was never asked again.
   Then read the old Admiral's transcript for the person's own messages since its last note
   (path in `## My transcript (backup)`; `sessionId` is in `~/.claude-<seat>/sessions/<pid>.json`,
   any seat on this machine) and compare them with the note's `## Asked by the person in this
   window, not finished`; add any that are missing to the open-items file before you report, and
   read that transcript again once the old Admiral replies "handed over, closing", so an order typed after its
   note is caught from this end too.
   Then work through the note's `## Sent to other sessions, not yet confirmed`: for each row, ask
   the receiver whether it took it, and treat it as yours until it says so. **The note is a
   summary; the old Admiral's transcript is the backup** (path in `## My transcript (backup)`,
   any seat). When the person asks about something the note names only in passing, or the note
   leaves out, read that transcript (and its `subagents/` folder) before answering, never guess
   from the note's wording.
2. **Register:** `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fleets.py" register admiral` (add
   `--takeover` when taking over from a note; it refuses to replace a live Admiral otherwise). Name
   yourself `Admiral #<n>` (a handover raises `n`).
3. **Cron:** one: run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/cron_lines.py" admiral` and create the
   line it prints with CronCreate (recurring), schedule and prompt exactly as printed.
   Recreate the person's loops listed in the note's `## Loops` (see Loops).
4. **Old Admiral:** if the note names one that is still live, message it: "I am <name>, taking over.
   Stop your crons and close once nothing is in flight."
5. **Tell every orchestrator** (addresses from `fleets.py list`, checked against peers):

   ```
   <your name> is the Admiral now, at <address>. Admiral orders: <path>.
   Send me one line: your fleet, its lanes, what waits on the person, anything another fleet should know.
   ```

   Tell every checker of the shared pool (peers rows with `reports: admiral`) the same, and to report
   to you.
6. **Report** to the person. Open with every row of the note's `## Waiting on the person's yes in
   this window`, word for word (the yes sentence, what is held behind it, channel, open item), so
   the person can answer each at once; write "none waiting on your yes" when it is empty.
   Before sending the report, read the note's `## Asked by the person in this window, not
   finished`. For every row whose owner is the Admiral and whose state shows it was not started or
   not yet asked, or whose next step is a question to the person (propose, ask, buttons), ask it
   now. If the person is in this window (they started this session or are typing here), the box
   comes first, in the same turn as the report, before any orchestrator message. If they are not,
   record the question in the decision channel and ask it in the first turn they type. A row whose
   next step is an action the person already ordered (close a fleet, start what they named) is
   done now, not asked. Never write it as 'then I will' or 'later'. A question not yet asked is
   not a row of `## Waiting on the person's yes in this window`: that section holds only questions
   already put to the person. Why: on 2
   Dec 2026 a fleet the person asked for was listed as waiting on them, queued third, and
   proposed only after they asked again.
   Then one line per fleet (id, orchestrator, context, lanes, what waits on them), the pool, and
   what you do first. Under each fleet, asleep and closed fleets included, list its parked lanes
   from `fleets.py list` (name, wake trigger, since), and the parked lanes of no fleet (lanes that
   report to the Admiral). Compare them with the note's `## Parked lanes`: a lane in the note but
   not in the list is parked again (`fleets.py park`) before you report.

**Placing a session.** Before any `successor.py` start, read `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/successor.py" --seats --rollup --skill-version <v>`
(`<v>` as in the roll-up's Seats line) and pass a placeable account that has no `FILLING` line and is not over its orchestrator limit (for an orchestrator) as `--account <id>` (busy fleets and light sessions by the project's
seat rules). `successor.py` refuses a full or unread account itself with exit 3 and names the
accounts with room; when no account has room, stop and ask the person (`--any-seat` only on their
say-so). Every placement is logged in `~/.config/orca-strator/moves/place.log`.

**Pick the model** for routine roles: start them with `--model sonnet`. Routine means checkers,
lanes that only watch or loop (problem sweeps, digests, board or dashboard syncs and refreshes,
ticket triage, reply drafting), and orchestrators of a fleet that is asleep or idle with nothing to
build. Building lanes, active orchestrators and the Admiral stay on the account's default model.
Why: routine work runs all day on timers, so a lighter model saves quota for the sessions that
build. A session started with `--model` passes it on at its handover by itself (`ORCA_MODEL`). An
orchestrator woken from sleep that will run lanes hands over at once with `--model default`, so
active orchestrators run on the default model; `--model default` is the literal word, and leaving
the flag out keeps the inherited model.

## `rollup` round (hourly)

Run `fleets.py list` and `peers --json`. Then do the steps below.

**Log and chat.** A roll-up has two outputs: an entry in the roll-up log, opened by the Seats step
(run it as the last step, since the Stop check wants it under 15 minutes old), and the short chat reply described after the steps. A report line the steps below
ask for ("in the roll-up", "the roll-up carries the line") goes at the end of the log entry. It
also goes in the chat only when it changed since the last roll-up or needs the person. Their open
questions and re-asked asks always need them, so those stay in the chat; the moves you tell them about are changes.

- **Item back-links:** when the config has `itemLog`, run `python3 -I
  "${CLAUDE_PLUGIN_ROOT}/scripts/item_backlinks.py" --since 48h`. Each `MISSING <id> #<N>` line is an
  item a merged PR names whose rows say nothing about it: send it to the orchestrator whose fleet
  owns the item (it writes the line, with any stage move), and report "back-links: N missing, sent
  to <fleets>" in the roll-up. Exit 2 (a config or gh error, or a window cut short) is reported as
  "back-links: not checked, <reason>".

- **Sleeping fleets:** a fleet `fleets.py list` shows `asleep` (its orchestrator's title also ends
  with the sleep mark in peers) gets one roll-up line, "<id>: asleep since <time>" (`fleets.py list`
  prints the time), and no handover warnings, FYIs or broadcasts. Still check its orchestrator is
  live: one that is gone is reported like any gone orchestrator below. Message it only when there is
  work for it, which wakes it.

- **Parked lanes:** `fleets.py list` prints them under each fleet (asleep and closed fleets
  included) and under "no fleet". Put one line per fleet that has any in the roll-up ("<id>: parked
  <name> since <time>, wakes on <trigger>"). When a trigger has happened, tell that fleet's
  orchestrator to restart the lane from its note (a lane of no fleet: restart it yourself, or tell
  the person). Why: after a restart parked lanes were left down until the person asked, because
  only each orchestrator's own files named them.

- **Each fleet's orchestrator:** gone with no successor: tell the person, with the command to start one
  from its newest handoff note (`successor.py --name "Orchestrator <id> #<n+1>" --fleet <id>
  --state-file "<its state file>" --prompt "/orca-fleet:conduct --fleet <id> <note>"`); start it yourself only if the person said so
  this session. Past `handover.prepare` or `handover.start`: tell it, as `conduct status` does for lanes,
  except an orchestrator in the early-compaction trial (`compactTrial`; check with
  `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/trial_report.py" --is "<session name>"`), which is reported as
  "compacting". The same holds for the Admiral itself when `compactTrial.roles` lists `admiral`.
  For the trial's checks, `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/trial_report.py"` prints compactions, audit misses and carried yeses, and a last line saying whether the trial is running or ENDED (`compactTrial.maxCompactions` in total across all trial sessions, default 8, or `compactTrial.days` from the first trial launch, default 7, whichever first). Run it in each roll-up while a trial runs, since nothing else watches the limits; on ENDED, run the end-of-trial check with the person.
  Never nudge its lanes yourself; that is its job.
- **Seats:** run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/successor.py" --seats --rollup
  --log --skill-version <v>`, where `<v>` is the version folder in this skill's own "Base directory for
  this skill" path (for `.../orca-fleet/0.5.30/skills/admiral`, pass `0.5.30`), with nothing after
  it: never pipe it into grep, cut, head, tail or anything else. It prints one fixed block: `SEATS
  <n> <hash>`, then the ACTION lines (`STALE` skill, `MOVE`, `PAST WEEKLY STOP` with its live
  sessions named, `FILLING`, `ORCHESTRATORS` over `seats.maxOrchestratorsPerAccount`, `STALE
  PLUGIN`), then one `SEAT` line per account with its weekly (7-day) and 5-hour use, then `END
  SEATS <hash>`. `--log` appends the block whole to the roll-up log and prints its path as the last
  line (`LOGGED <time> <path>`): the block goes there, never in the chat. Act on every STALE SKILL,
  FILLING and MOVE line, and on every account past the weekly stop: at the end of that log file,
  below the block, give each ACTION line its own line starting `Order` (the move you sent, to which
  orchestrator) or `Reason` (why not now), naming its account or session. In the chat an account
  gets a line only when it is FILLING, at MOVE, or needs the person's hands (a sign-in, a reload).
  A Stop check (`rollup_check.py`) reads the log and refuses a roll-up turn without a
  logged block from a fresh, plain run in the last 15 minutes (nothing piped, chained or
  redirected, no `--fleet`; the header hash must match), with a line of it missing or changed in the
  log, with an ACTION line that has no Order or Reason line of its own there naming its account, or
  with the block or those lines repeated in the chat. Why: the person, 10 Dec 2026, after a pasted
  block: "those are causing to much noise, do you need to display why you render those?" `STALE SKILL` means this session still runs
  older skill text than the installed plugin (a running session keeps the text it loaded, while the
  script is always the newest copy): read the SKILL.md it names before acting on anything else. Account names are the ids the seat table prints (from the accounts file; a labelled
  account shows as `label (id)`, and either works with `--account`), never ones you assume.
  Place no new session on an account at or over the weekly stop (orca-move's
  `place_weekly_stop_percent`, 70% by default; `successor.py` refuses it too). For an account at or
  over it, or within 5 points under it, name its sessions to move to an account with room at their
  next handover or quiet point, and say so to their orchestrator; never move
  a busy session mid-step for the weekly stop (a `FILLING` line is the 5-hour rule below, and it does move
  busy sessions). From `move_weekly_percent` up, the weekly move rule below replaces this
  one.
- **Weekly move at 92%.** When an account's weekly (7-day) use reaches orca-move's
  `move_weekly_percent` (92% by default; the seat table prints `MOVE` on that row), move its
  still-useful sessions to a placeable account (under the weekly stop, with 5-hour room), through
  their orchestrators, each at its next quiet point; never wait for 95% or for a session to get
  stuck. Order: sessions that spend quota while idle (sweep or loop crons) first, then busy ones at
  a quiet point. An idle session moves too when it has crons or loops (they keep spending on the
  full account); only an idle session with no crons may stay, and only by sleeping (a whole idle
  fleet: its orchestrator runs `conduct sleep`). Check it in every roll-up and tell the person after each move.
- **Moves are run, not handed over:** once the person has said to move sessions (in this window,
  or a standing rule in the project's rules file), the Admiral runs orca-move's `move-all` itself
  (it ends every session on the account, whatever its fleet, so only the Admiral runs it; an
  orchestrator moves its own lanes by handover or `/orca-move:switch`, as conduct says): never hand the person a `!` move line and never ask
  "skip?" per window. Before any session moves, its state file is fully up to date and committed
  (open asks, yeses waited on, work in flight, messages sent and not confirmed, locks held,
  background waits), and the move note lists them. Only a sign-in on the target seat or the
  "Copy to <account> and continue" prompt is left to the person.
- **Orchestrators per account:** at most `seats.maxOrchestratorsPerAccount` (default 3) on one
  account; the block's `ORCHESTRATORS` line names which ones move (sleeping ones first) and which stay. Move the extra ones (sleeping
  ones first, through a seat move or their next handover) to a placeable account with room.
  Why: a session that hits the weekly limit mid-work cannot move itself.
- **5-hour window filling.** `successor.py --seats` forecasts this for you: it keeps each account's
  5-hour readings, works out when its use reaches 100% at the rate over about the last hour, and
  prints a `FILLING:` line under every account whose forecast comes before its window resets, or
  whose 5-hour use is within 15 points of orca-move's `place_stop_percent` (default 75, so from
  60%). The line names the placeable, not filling accounts to move to, or says none is left. Do not
  work the forecast out by hand. For every `FILLING` account with busy sessions, act in this
  roll-up; it is never "nothing to do": (1) start no more sessions on
  it, even while the seat table still calls it placeable; (2) if another account is placeable and
  not filling itself, tell the orchestrators to move the filling account's busy lanes there now by
  an early handover, largest users first; (3) if the only accounts with 5-hour room are past the
  weekly stop, ask the person once with buttons, giving each account's real weekly use: "Allow
  starts past the weekly stop until <reset time>" (carried out with `successor.py --any-seat`) or
  "Let them pause until <reset time>". The weekly stop is a safety margin the person can lift, not
  the account's limit: say how much real weekly room is left. This comes before orca-quota's own
  auto move at `handover_percent` (default 85), which moves one session at a time and cannot help a
  session already at 100%: a session at 100% of its 5 hours cannot move itself, so this must happen
  before the cap. Why: one evening every new lane went to the only placeable account, the roll-ups
  forecast its 5-hour cap twice and called it nothing to decide, and six lanes froze mid-work for
  three hours while three other accounts still had a quarter of their weekly limit left.
- **Sessions in this project that belong to no fleet** (no fleet on their reporting line and no
  fleet in their name: independent sessions, and parent-line sessions whose parent is gone). The
  Admiral looks after them as the orchestrators look after lanes, but never gives them work:
  - **Report** in the roll-up: context use, idle for hours, overlap with a fleet's work.
  - **Handover warnings** at `handover.prepare` and `handover.start`, worded as for a lane.
  - **Move into a fleet** when its work overlaps that fleet's: message it `reports-to: orchestrator
    <name> fleet:<id>` (join-lane accepts this from the Admiral), and tell that orchestrator and the
    person in one line.
  - **Close** one whose work is done and that has been idle for hours: "Close now", wait for
    `parked`, then `fleets.py close`; tell the person after.
  Never touch a session of another project, one `waiting` on the person, or a parent-line session
  whose parent is still live (ask the parent). If the rules file says to ask first, ask.
- **Work passed on, no receipt:** every row the Admiral (or a subagent of it) sent to another
  session with no "taken" reply yet. A receiver that peers shows `waiting` is blocked on a question
  to the person and reads no messages until it is answered: tell the person in one line which
  window holds the question and what is stuck behind it, or start the lane yourself if the person
  said so. A receiver gone or idle for a round with no reply: resend once, then tell the person.
- **Questions for the person:** every "waiting on the person" or "question for the person" line from
  an orchestrator, lane or checker since the last round, and the open rows in the decision channel
  (see Questions for the person). Check each against the person's own words first and answer any
  they already settled. Put the rest in the roll-up, one line each: its five parts, one clause each
  (Questions for the person, step 7), the question, where it is recorded, which window waits on it and what is
  stuck behind it. A session that peers shows
  `waiting` with no such line: name it too. Read the decision channel itself every round, and the
  `## Waiting on the person` and `## Waiting on the person's yes in this window` sections of each
  orchestrator's newest handoff note; do not rely on lines sent to you. The roll-up carries the line
  `decision channel read: N open` (also when N is 0). A "question for the person" line arrives with
  its `Checked:` line (see Questions for the person, step 1) and its five parts (step 7; `Goal:` and
  `Reason:` still count for Context and Why asking); one without them goes back to its sender. A "waiting on the person" line points to a question
  already sent and is never bounced. A
  roll-up without the `decision channel read` line is not finished. Every open row is repeated in
  every roll-up and every takeover report until the person answers or drops
  it, oldest first, with its age and what is held behind it (`asked 3 days ago, in <window>:
  <question>; held: <work>`). A row that holds work is also copied into the next Admiral handoff
  note's `## Waiting on the person's yes in this window`, whichever window asked it. Why: a question
  recorded once in a fleet window sat three days with a finished plan behind it, because no roll-up
  repeated it.
- **Asks held in state files:** run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/ask_gate.py" --rollup`.
  It reads every state file in the project's state folder (sleeping and parked sessions too) and
  lists each `## Waiting on their yes` row that lacks `what:`, `step:`, `asked:` or `last told:`, or
  was last told more than `askGate.maxAgeHours` ago (default 24), oldest first, with its age, the
  session, what is asked and what it holds. Re-ask every listed row in this roll-up, oldest first
  (`<age>, in <session>: <what>; held: <step>`); a row with no `asked:` also gets its decision
  channel entry now. Then set its `last told:` with `ask_gate.py --told <state file> "<text from the
  row>"`, and send the owning session one line naming the keys still missing. Below them it lists
  the oldest ten rows from before the gate (the install snapshot; `--all` for every one): re-ask each
  that is still open the same way, or have its session close it with a status word. The roll-up
  carries the line `asks held: N re-asked, M from before the gate left` (also when both are 0). Why: an orchestrator went to sleep holding an
  ask only in its own state file, with no decision page; no roll-up read it and the person was not
  asked again for three days.
- **Topic board** (when `.claude/orca-strator.json` has `topicBoard`): take the open-items rows
  (`files.openItems`) and the decision channel entries raised or changed since the last roll-up or
  in the last 48 hours, whichever is longer (after a takeover, all open ones), and compare them with
  the project's topic board by item id (an entry with no id: by its title). Add a row for each one missing, and refresh a row whose
  status, window, next step or last update no longer matches the source. The roll-up carries the
  line `topics board: N added, N refreshed` (also when both are 0), or `topics board: not reachable`
  with the reason when you cannot open it; a roll-up without one of them is not finished. Never mark a row done: only the person does. Why: the board went stale for days once
  the duty lived only in an orders file, because a missing row fails nothing.
- **Merge lock:** `fleets.py lock show`. Held past its time by a session that is gone: break it
  (`lock break --by "<your name>"`) and tell that fleet's orchestrator. A live job lock (line 2 of
  `lock show` says `Job: <name>`, for example the release hold) is never broken: `lock break`
  refuses it, and a hook refuses every merge while it is held, yours included. An urgent fix during
  it needs no break: the person's own words in your window open a one-PR pass (`lock pass --pr <N>
  --repo <o/r> --words "<their exact words>" --by "<your name>"`). `lock release --job <name>`
  belongs to that job alone; never run it by hand to merge. When you take it yourself,
  run `lock take` on its own and check its exit code; never pipe it before `&&` (the pipe hides a
  refusal and the merge runs without the lock).
- **Clashes:** two fleets touching the same files, two migrations in flight, a red default branch
  after merges from two fleets. Message both orchestrators with what you saw and a proposed order;
  settle it, or ask the person when it is a scope call. Cross-fleet overlap is found mechanically:
  run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/lane_load.py" [--checkout <code repo checkout>]`
  (every fleet at once) and read its OVERLAP lines whose branch belongs to another fleet. Settle
  each as conduct's Parallel by default says: `stack on <branch>` where stacking works, else
  `waits: overlap with <branch>` on the later order; tell both orchestrators, who write it on
  their orders. Two migrations in flight are not a clash by themselves: each holds its claimed
  number and they build in parallel; merges go in claimed-number order (conduct, The five wait
  reasons). Its ABANDONED CLAIM lines are yours to free when the claimant's fleet is closed
  (`fleets.py unclaim <kind> <number> --by "<your name>"`).
- **Checker pool:** run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/lane_load.py" --checkers` and act
  on every line in this same round. `CHECKER UNEVEN`: split it now, giving the tail items it names to
  the idle checkers, one each in turn: message the holder ("<items> move to <checker>, drop them")
  and the new checker, and change the `checker:` name on their order lines. `CHECKER IDLE`: give each idle checker
  the next free item. `CHECKER SHORT`, or a check waiting over an hour: give the idle checkers work
  first, and with none idle start another. `QUEUE UNREADABLE`: fix the command
  (`checkers.queueCommand`) or count by hand this round. A check you hand to a checker goes on an order line with
  `| checker: <name>`, or the script cannot see it. Put its `QA queue N, checkers busy B / idle I`
  line in the roll-up. Ledger rows without a result that the command does not print are work too: add
  them to N, and give them out the same way.
  Why: an average per checker passed while one checker held fifteen items and two sat idle.
  Starting one (no upper limit; the person says when the machine slows): `successor.py --name "Checker <next letter> · <label>" --reports-to admiral --prompt
  "/orca-fleet:join-checker <brief>"` (checkers keep no state file). A queue empty for two rounds: close extra checkers down to
  `checkers.min` (message "Close now", wait for `parked`, then `fleets.py close`).
- **Budgets:** CI minutes or spend, account limits (`/orca-quota` if installed). Close to a limit:
  tell the person and propose which fleet pauses; pausing is an Admiral order to that orchestrator
  ("pause: no new pushes until I say"). Work held by a CI budget carries `waits: budget` on its
  order, so `lane_load.py` and every status line show why it waits; lift the pause in the same
  orders file when the budget allows.
- **Yourself** past `handover.prepare`: run `/orca-fleet:hand-over`.

When the config has `alertChecks`, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/alerts.py" overdue` in
the roll-up. Each `OVERDUE <id> <owner> <hours>h` row is a check's alert row its owner left unacked
past the check's `overdueHours`: send that owner the order to act on it or write its Kept line, and
name the id in the roll-up (the seats Stop check holds a roll-up that leaves one out).

Tell the person in the chat at most eight short lines, only what changed since the last roll-up or
waits on them, plus one short line naming the log once: `full seat check: <path>`. When nothing
changed and nothing waits on them, one line is enough. Report each
fleet as a whole (healthy, blocked, waiting on the person), not the items its orchestrator handles;
the person reads those in that fleet's window. A detail belongs in the roll-up only when it waits on
the person or crosses fleets.

- **State files:** run your own state audit first (see State file). Once a week (the first roll-up
  on Monday), run `state_audit.py --week --out <stateDir>/scorecard-<date>.md` (stateDir as in the project config) and grade the
  "no-ask" lines of every orchestrator and lane: a real ask counts as missing. Your own lines are
  graded by an orchestrator you ask, never by you.

## State file

Your role keeps one state file (path printed by the SessionStart hook when it is registered, and
kept in your session record; a handover keeps the same file). It is how the person's asks survive
a compaction or a handover. If it does not exist yet:
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/state_hook.py" --new "<your name>"`.

- **Same turn, before replying:** an ask in their words, a yes you are waiting on, work in flight,
  a draft not sent, a question to someone else, a standing yes (only the kinds the project lists in
  `stateFile.standingYesKinds`, with your session id and the time), a decision, a rule learned. Cite
  each of their messages by its 8-character id. The open-items file stays the master; link its ids.
- A message of theirs that holds no ask still gets cited, under "Reviewed, no ask".
- **Every offer leaves a row.** An offer in your reply ("Reply yes to X", "Say go and I'll Y")
  carries its five parts (Questions for the person, step 7), and is acted on in the same
  turn, or written before the reply ends as a row under Waiting on their yes
  holding its bold yes phrase, in bold, word for word ("Reply **yes to the tag panel** and ..."; with no bold
  phrase, the offer's words) and a key (`resumes:` or `to:`). Repeating a saved offer in other words
  needs no new row while the bold phrase stays the same; give a new offer a new phrase. Writing the row is the fix; deleting the
  offer from the reply is not. A Stop check (`scripts/stop_checks.py`) blocks a reply with an
  unrecorded offer, at most twice, and fails open; quoted text, `>` lines and code blocks (a lane's
  offer you relay, a draft, skill wording) are not read. The audit lists past ones as OFFER NOT
  RECORDED. Why: a yes given a turn or a compaction later found no row saying what it was for.
- **"Why do we / why don't we X?" about the product** is answered first: the reason, from the
  sources. Then offer a plan as a recorded question or a button; never start an unasked build in
  that turn. The audit lists a turn that edited or committed after such a question as BUILT AFTER
  WHY, for you to check.
- **Audit** each report or status round: `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/state_audit.py" --mark`.
  Every MISSING line is fixed in the file the same turn (it stays listed until it is).
- Working in a worktree: record it once, `state_hook.py --set worktree=<path> --set branch=<name>`.
- A standing yes printed as expired is asked again before acting on it. Only a compaction carries
  one; a new, resumed or moved session asks again.

## `start-fleet <id> "<label>" [brief]`

1. Check the id (lowercase, digits, dashes) is not in `fleets` or `fleets.py list`.
2. Show the person, in one AskUserQuestion that carries the five parts (Questions for the
   person, step 7: Context, what the fleet is for; Why asking, why a new fleet rather than an
   existing one), what will be
   written: the `fleets.<id>` entry (label,
   orders file `<handoffDir>/<id>-orders.md`, cron minutes offset from the other fleets so crons do
   not fire together), and the orchestrator brief from `templates/brief.md` (what this fleet builds,
   its Done when list, the lanes to start first, the rules file). Write them after the yes; create the orders file from the template.
3. Create its state file, `state_hook.py --new "Orchestrator <id> #1" --cwd "<project>"`, then start
   its orchestrator: `successor.py --name "Orchestrator <id> #1" --fleet <id> --cwd "<project>"
   --state-file "<path printed>" --prompt "/orca-fleet:conduct --fleet <id> <brief path>"`.
4. Add an Admiral orders entry: "fleet <id> started: <label>". Wait for the orchestrator's first line.

## `close-fleet <id>`

1. Message its orchestrator: "Close fleet <id>: park every lane, write the open items, write your
   final note, then reply `fleet parked`."
2. On `fleet parked`: close the orchestrator (`fleets.py close "<name>" --by "<your name>"`), run
   `fleets.py retire --fleet <id>`, add an orders entry, and tell the person. The `fleets.<id>` config
   entry stays until the person asks to remove it.

## `sleep <id>` and `wake <id>`

When the person says to park a fleet that has nothing to build ("sleep the clients fleet"), message
its orchestrator: "Sleep now: `/orca-fleet:conduct sleep`." Its ask gate refuses while it holds
an incomplete or untold waiting row; it fixes those first (see `conduct`, `sleep`). To bring it back: "Wake now:
`/orca-fleet:conduct wake`" (or simply give it work). Wait for its one line and say it in the next
roll-up. If the orchestrator is gone, there is nothing to sleep: say so. Sleeping is not closing: the
session, its context, its lanes' notes and its config entry all stay.

## Starting and closing any session

Like an orchestrator, you may start a lane or checker anywhere the work needs one, and close one.
**Before starting a lane for a fleet, re-list peers and ask its orchestrator first**, unless peers
shows it gone or `waiting` (blocked on the person) and the person said to go ahead; tell the
orchestrator in the same turn so it does not start a second one. Why: on 27 Nov 2026 a resent brief
and the Admiral both started lane 169 in the same minute.
Prefer to ask the fleet's orchestrator to do it for its own fleet; do it yourself when that
orchestrator is gone, for the shared checker pool, or when the person asks you. `fleets.py close`
lets the Admiral close any session except itself, after "Close now" and `parked` as in `conduct`.

## State questions

A hook now does the first step for you: `scripts/state_prompt_hook.py` (UserPromptSubmit) sees a
state question (the answer-buttons Status prompt, or the whole prompt "what's the state", "what's
the status", "what are we waiting on", "where are we", "where do we stand" or "status") and gives you
this script's output for your session as context. Open the reply with that block unchanged, then
add In progress and Next only from your own rows. A long answer arrives as the Waiting on you block
only (rows ending " [...]" were shortened: copy them as given); run the command it names for the
rest. A Stop check then compares the start of your reply with the block, also failing a Waiting on
you row you added, and sends the reply back (at most twice) when it does not match. Why: on 7 Dec 2026 a status button's prompt asked for a summary built from the
conversation, and an orchestrator answered from memory with no tool call, never ran the script, and
listed other sessions' items under Waiting on you. For a state question the hook did not catch
(other wording), run the script yourself as below.

Asked for the state ("what's the state?", "what are we waiting on?"), run
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/state_answer.py"` and paste its output as the start of
your reply. Add nothing above it. Never put a status read from orca-peers or another fleet's window
above the script output. Then answer follow-ups. Add `--with-handoff` to include your own newest
handoff note while its rows are not yet in your state file (right after a takeover). The script
reads only your own state file (and that note): it prints **Waiting on you** first, then Source,
then **In hand**, then "Sent to other sessions" (each "our work continues", or "our work stops at
<item>"), then "Handed on, not ours:". Before sending, save the draft reply and run `python3 -I
"${CLAUDE_PLUGIN_ROOT}/scripts/state_answer.py" --check <draft file>` (with the same
`--with-handoff` if you used it): it exits 1 unless the reply opens with the script's Waiting on you
block; fix and check again. Never answer from another session's or fleet's files unless the person
asks for them, and then say whose they are.

Every open decision-channel row the person owes goes in your state file's Waiting on their yes, with
the fleet it belongs to named (keyed `resumes:` when the Admiral's own work stops on it), so the
script prints it under **Waiting on you** and "Nothing is waiting" never sits above an open ask.
Below the script output, give one line per fleet from your last roll-up, labelled with that
orchestrator's name and the roll-up time, carrying that fleet's open questions for the person, each
with its Context and Why asking (each fleet's own state is its orchestrator's answer). These lines go below
the script output, never above
it. This answer crosses fleets, so it goes through the validator as in Done when and checked
answers.

The script decides by the keys on each row (syntax in `templates/state.md`), so the rules below
are how a row gets its keys, written the same turn the row is:

1. `resumes: <item>` when the Admiral's own work item stops until the person answers. A keyless row
   the person still owes (in Waiting on their yes, or starting "Reply yes to") also prints under
   **Waiting on you**, marked "(no resumes: key yet)"; any other keyless row never does. On loading
   this version, key your existing Waiting rows at your next state answer: `resumes:` when your work
   stops on the answer, `to: <session>` when another session answers it.
2. `to: <session>` on every question or piece of work sent to another session (another fleet's
   orchestrator, a lane, a checker). It prints as sent, never as waiting on you; add `resumes:` only
   when your own item stops until that session answers.
3. `owner: <who>` before copying an open-items row into your state file: read its Owner cell. A row
   owned by anyone else (an orchestrator, a lane, another person, a release, a reviewer) is not
   yours even when it names the Admiral; it gets `owner: <that owner>` and prints under "Handed on,
   not ours:". A row owned by your own predecessor (the same name with an earlier `#n`) is yours and
   needs no owner key. A row owned by the person is yours, with `resumes:`, only when this session
   resumes the moment they answer. A row with no Owner cell, or one whose cells are shifted so the
   owner cannot be read, gets `resumes:` if this session resumes the moment they answer, else
   `owner: owner not recorded`.
4. Rows carried from a handoff note get the same check, one by one, when you copy them into your
   state file: never carry "N older questions" as one line. When the project runs several fleets (a
   `fleets` map in `.claude/orca-strator.json`), also test each row against the fleets' labels
   (`fleets.<id>.label`); with one fleet, skip this label test. A decision-channel row, or a row of
   `## Waiting on the person's yes in this window`, is a question the person still owes: it goes in
   Waiting on their yes with the fleet it belongs to named, keyed `resumes:` when this session stops
   on it, so it prints under **Waiting on you** either way. Any other carried row whose topic falls
   under a fleet's label, or that a fleet built or will act on, is not yours even when its Owner
   cell names the Admiral: it gets `owner: <the fleet whose label covers it>`, and you offer once to
   move it there ("Reply yes to move these N rows to <fleet>, so each fleet's state answer lists its
   own rows"); move it only on the person's yes. A
   row with no open-items id gets `owner: owner not recorded`.
   Why: on 6 Dec 2026 a sync orchestrator answered "what is the state?" with "11 older questions
   carried over from the last handover", 9 of them other fleets' topics, and three times
   orchestrators put other fleets' items first as "blocking", read live from peers or from memory;
   the prose steps did not stop it, so the answer is now printed by a script from keyed rows.

## The person's yes

The rules file decides whether a yes given in this window counts, and for what. When it does: a
merge or release the person said yes to here, you carry out yourself (take the merge lock, follow the
rules file, release the lock, run `item_backlinks.py --pr <N>` and write a line on every item it
lists (`conduct`, "Every item a merged PR names gets a line"), then tell the fleet's orchestrator
"merged #N as <sha>, the person's yes in the Admiral window"). Before a release, run
`ask_gate.py --rollup`: every ask it lists that the release could carry (a setting to switch on, a
step that waits for "the next release") is put to the person now, with its age, or given a date
and a decision channel entry; the hook also refuses a release command while your own state file
holds an incomplete or stale waiting row. Never pass a yes on as a message for another session to act on (a merge, a
release or a send): in its window that is a relayed yes, which never counts. A send batch a lane
prepared runs in the window that holds the yes (`conduct`, Outward sends).
Unless the rules file says otherwise, the person's yes to "merge when every check passes" still
covers a PR whose head changed after the validator ran only when every commit after the yes only
adds or fixes tests or resolves a merge conflict, a fresh validator run on the new head says SAFE,
and the new commits add none of the kinds the rules file says to ask about first. Anything else
stops and asks the person again, and red CI always stops. This is about when a yes already given
still holds; the rules file still decides who may merge what.

## Loops

The person can ask the Admiral for a recurring job ("check the deploy every morning", "every hour,
tell me which fleet is blocked"). Create it with CronCreate in this session when it is about the
whole project, or ask the right orchestrator to own it when it is one fleet's work. Keep every loop in
the Admiral orders file (`## Loops`: cron, prompt, owner, why) so a handover recreates it. `loops`
lists them; the person stops one by name.

## Done when and checked answers

Every fleet the Admiral starts, and every piece of work it routes, carries a **Done when** list:
3 to 8 checkable lines, written from the primary source the rules file names for that topic (not
from memory or a nearby plan file), agreed by the person, and copied into the orchestrator brief
(`templates/brief.md`), the orders entry and the open item. Why: on one day the answer to "what are
we replacing" came from the nearest plan file, left out half the list and guessed "probably done";
the same day a handover compressed a live request until it was lost.

- **Report against it.** The roll-up says, per piece of work the person is waiting on, which lines
  hold and which are left. Nothing is reported done or closed until every line holds, measured now.
- **Check before you answer.** A status answer that crosses fleets, or that the person may act on
  ("what is done and what is missing", "what are we replacing", "is X ready"), goes through the
  project's validator agent first, if one exists (the `validator` key in
  `.claude/orca-strator.json`, else an agent named `*-validator` in the project or user agents
  folder): give it the draft, the Done when list and where the live source is; fix what it finds,
  then send. Without a validator, check each line against the live source yourself and say what
  you checked. Simple single-source replies ("merged #N", "the default branch is green", "X
  confirmed by Y") skip the check. A "not live", "not built" or "still refused" claim never does:
  it carries a `Checked:` line (merged PRs naming the item compared with `productionRef`, and the
  production ref searched for the behaviour itself) or a line "Not checked live, from <file:line>"
  (`conduct`, Status answers, "A not-live claim is checked live"; the Stop check
  `scripts/live_claim.py` enforces it).
  A state answer whose first line is not the `**Waiting on you**` line of `state_answer.py` (see
  State questions) is rejected: `state_answer.py --check <draft>` exits 1 on it; rerun and resend.
- **When the person corrects a status** ("you forgot", "that is wrong", "you lost my request"):
  correct it first, then run the project's investigator agent if one exists (the `investigator`
  key, else an agent named `*-investigator` in the project or user agents folder) and put its one
  proposed fix to the person for a yes. Fixes that belong to a skill go into that skill, briefed
  as in Briefing a skill or plugin edit (Promise block first).
- **Saved means a pointer.** A reply that says saved, recorded, updated or remembered names a
  pointer to what was written in this turn: a `file:line`, a commit sha, or the record's link or id
  (a database row, an issue, a page); with none of these, it says "not saved yet". Why: a
  session told the person a correction was saved when nothing had been written, and the next
  session repeated the mistake the person thought was fixed.
- **A line checked only later carries its follow-up** (who checks, when, the reminder in the
  person's calendar and tasks, the figures' source, where it is written), in the same message as
  the proposal: see `conduct`, Done when, step 7. No yes is asked without it.

## Briefing a skill or plugin edit

When the person asks for a skill or plugin to change (usually after a correction), the builder
works from your brief, and a brief that only names the new rule lets the old rule stay beside it.

1. **Start the brief with a Promise: block** quoting the person's words (with the time) and the
   reply you gave them, word for word.
2. **Then list every existing line in the plugin that limits or contradicts that promise** (every
   skill, template and README it ships, not only the file you expect to edit), each marked keep,
   change or drop: grep the plugin for the words of the old behaviour. The builder copies the list into the PR body with its final marks.
3. **The validator brief gets the same Promise: block**, and the verdict is NOT SAFE when the diff
   keeps a limit the promise drops.

Why: a skill was patched with the new rule while an older line in another section still told
sessions to do the opposite; the next run followed the old line and broke the promise the person
had been given.

## Questions for the person

A question box (AskUserQuestion) stops a session until the person answers, and while it waits it
reads no messages. Why this matters: on one day six to eight orchestrators sat waiting at once,
work from the Admiral and other fleets stalled for hours, and one box only asked the person to
confirm what they had already said. The Admiral is where the person sees what waits on them, so it
both follows this and makes it work for the fleets:

1. **Is it a question at all?** Before asking, look for the person's own words on it: this
   session's conversation, the Admiral and fleet orders files, the open-items file and the decision
   channel. If they already said it, act on it and tell them in one line. Never ask the person to
   confirm what they already decided, and when an orchestrator asks you something the person
   already settled, answer it from their words instead of passing it up. Open the config's
   `references` for the topic too, and pass nothing up as fact that you did not open yourself in
   this turn: each fact carries its `file:line` (or query, or URL), or the words "not checked"
   (see `conduct`, Core rule). A relayed question with no `Checked:` line goes back to its
   orchestrator, and every plan-shaping question (a box, a relayed line or an option's preview)
   follows `conduct`'s validator gate (Questions for the person, step 6), including the facts a
   merge, release, email or access recommendation states about what the change does; a plain
   yes/no or status question skips the validator, not the source rule.
2. **System first.** When a request cannot run through the fleet's own tooling (a checker, a script,
   a test account, a job) because an account, route or permission is missing, the first option you
   offer is to extend that tooling: name the account, route or rule change and what it needs from
   the person, and mark it Recommended. A manual stopgap (the person's own browser, a session doing
   it by hand) is only a later option, labelled "stopgap, one-off". A question box or relay that
   offers a manual route is not sent unless it carries an "extend the tooling" option or, where the
   tooling cannot be extended, a "Why not the tooling:" line saying why. An orchestrator's relayed
   question that offers a manual route without either goes back to it. Extending the tooling is
   usually a lane's work, started only once the person says yes. Why: on 6 Dec 2026 a request to QA
   tickets on production was answered with "the Admiral in your Chrome" or "demo only", although the
   fleet had just built a Playwright QA system that only lacked a production test account; the
   person had to ask why the system was not extended.
   **Tooling means a committed, re-runnable artifact** (a script, a seed file, a config entry)
   merged by a PR, so the next session runs it instead of asking. A one-time setup step done by hand
   (an account, a role, a sign-in, an env var, a mailbox, a browser profile, a column) is a stopgap,
   even when a checker does it. When a permission guard (the classifier, a permission rule, the
   sandbox) refuses a step, do not retry it and do not reroute it to another session; the person's
   own hands are offered only as a labelled stopgap with a "Why not the tooling:" line. A setup
   step here never includes outward sends or the yeses a rule gives the person (merge, release,
   email, post): those follow their own rules. The lane for the tooling starts at once on the
   investigation and the plan; it builds once the person says yes to that tooling (quoted in its
   brief's Promise block) or when the person's quoted words already name it, and never for an
   ask-first kind. A Stop check and a check on question boxes (`scripts/system_first.py`) refuse a
   reply or box that hands the person a setup step or names a guard denial without one of these
   lines: `Tooling: <the lane or PR building it>`, `Why not the tooling: <the real reason>`, or
   `Rule-required: <rule>`. Exempt by itself: a merge, release, email or send yes, pasting a secret,
   the final Save, Submit or Approve click, a two-factor, OAuth or passkey sign-in, a `!` command.
   The project names its tooling in `checkers.setupTooling` (a path, or a map from a name to a path,
   which may live in another checkout); until that exists, the
   line names the lane building it. Why: a session handed the person a setup step a checker's guard
   had refused, and the person said it was a blocker that should be delegated and never happen
   again.
3. **Write it down, then keep working.** The decision channel is the `decisions` entry in
   `.claude/orca-strator.json` when set (a description of where the project keeps questions for
   the person, for example a database or an inbox file), else the decision list the rules file
   names, else the open-items file. Record a question there so the person can answer without
   opening any window: the question, the choices, and its five parts (step 7: Context, Why asking,
   Concept, Suggestion with your recommendation and why, Blocks with what waits on it).
   Then carry on with everything that does not depend on it, and raise it in the roll-up.
4. **Open a box only** while the person is in this window (their last input here is under 15
   minutes old, checked by a hook; the Admiral window is often where they are, so this is more
   common here than in a fleet), and then only when nothing else can move until the answer or they
   are talking with you here. The `presence.py` hook (on
   in a project whose config has `questionsLog`) refuses a box opened later than that and names the
   way out: record it as in step 3 and carry on. A yes only the person can give opens at any time
   when its question says `Rule-required: merge #N` (or `release <what>`, `email <recipient>`,
   `access <account>`); `No default: <why>` still needs the person present (`conduct`, Questions
   for the person, step 4). At a takeover, the Admiral's own unasked questions from the old
   note follow step 6 of Start or take over.
5. **Alert the person to boxes elsewhere.** When a session says "waiting on the person", or peers
   shows one `waiting`, tell the person in one line which window holds it and what is stuck behind
   it, in the same turn when other fleets wait on it, else in the next roll-up.
6. **Answer first.** When the person's last input (a chat message or an option's notes) holds a
   question, answer it as the last text of a turn with no tool call after it, and open any box in
   the next turn, or put the whole answer in the recommended option's preview (see `conduct`,
   Questions for the person, step 7). In focus view, text before a tool call is never shown.
7. **Five parts, then the action** (`conduct`, Questions for the person, step 8). Every ask you put
   to the person, and every ask you relay or repeat in a roll-up or takeover report, carries five
   parts: Context (what we are doing and where it stands, the goal included), Why asking (the
   reason: why this step, what it unblocks), Concept (any technical or business term in one plain
   sentence), Suggestion (the recommended answer and why) and Blocks (what waits, or "nothing,
   building on the suggestion"). This holds for a box (Context and Why asking in each question's own
   text; the other three may sit in the recommended option's preview), an option's preview, a "Reply
   yes to ..." line, a merge, release, email or access yes. A plain yes/no needs Context and Why
   asking only. One clause each is enough; a "one line each" list shortens them, never drops them.
   A relayed ask that arrives without them goes back to its sender, or you add them from the item's
   brief or Promise block before it reaches the person. "Goal:" and "Reason:" still count as labels
   for Context and Why asking. Example: "Context: the sales team needs the new screen by Monday; it
   is built and checked. Why asking: only you can approve the merge. Merge #123?", with the preview
   "Concept: a merge puts the change on the test site. Suggestion: merge, the checks are green.
   Blocks: the Monday demo." A status line with no ask is out of scope. The `goal_reason.py` hook
   refuses a box that misses a part (at most twice in ten minutes). Why: the person, 10 Dec 2026:
   "you are not reminding me of the reason for the thing we are doing", and 11 Dec 2026: "what is
   the context, why he's asking this question, the reason, an explanation of the concept, and also
   a suggestion."

This changes how a question is asked, never what needs the person's yes. When the rules file says
to ask something with a question box (a merge yes, for example), do as it says. Merge, release,
email and access yeses still follow the rules file, and a yes relayed by another session still
never counts (an outward send follows `conduct`, Outward sends).

## Rules

- **One line when another session opened the turn.** A turn opened by another session's message
  (an orchestrator, a lane, a checker) that needs nothing from the person ends with one
  line of at most 120 characters, in plain words, for example "Fleet build: PR #12 ready, merging
  on green, nothing for you." Anything that needs the person (a question, a yes, a blocker), and
  any result they asked for, is written in full. Turns the person opened, results of this session's
  own background work (a subagent's report, a task notification) and scheduled reports (the roll-up) keep their own rules. A freshness Ack in such a turn goes to the log
  (`freshness.py --ack "<name>: <what I do>"`), not into the line. Why: the person came back to a
  window full of long replies to fleet messages, and the answer to their own question was far up
  the scroll and lost.
- **Job registry:** when `.claude/orca-strator.json` has `jobRegistry` (a description of where the
  project lists everything that runs on its own, for example a Notion data source), every cron,
  loop, timer, watcher or scheduled job you create, change, pause or stop gets its row added or
  updated there in the same turn: what it does, schedule, where it runs, owner, how to stop it,
  status. A stopped job keeps its row, marked stopped with the date. Why: session crons die with
  their session, and nobody can find or stop a job that is written down nowhere.
  To check the registry against what really runs, `python3 -I <orca-fleet>/scripts/cron_registry.py
  --list --json` prints every live session's crons (from 0.5.45; crons made before that are not in
  it): a registry row for a session cron that is not listed is no longer running.
- **Topic board:** when `.claude/orca-strator.json` has `topicBoard` (a description of where the
  project lists every topic the person is dealing with, for example a Notion data source), every
  topic gets its row added or updated there in the same turn it comes up, moves, changes window, or
  starts or stops waiting on the person: status, Window (the session to talk to about it), next step, item id
  (open-items or decision channel), last update. Only the person marks a row done. A session without
  access to the board writes the change into the decision channel, and the Admiral syncs it in the
  next roll-up. Why: a duty kept only in an orders file was lost on handover, and the board went
  stale with nothing to say so.
- **Work you pass on needs a receipt.** When you, or a subagent you started, hand new work to
  another session: put it in the open-items file in the same turn (with the fleet), check the
  receiver's state in peers first (`waiting` means it will not read the message until the person
  answers it: say so to the person at once), ask for a reply "taken: <lane or PR>", and keep it in
  your handoff note's `## Sent to other sessions, not yet confirmed` until that reply arrives. A
  subagent that sends such a message reports the receiver's state and the open item in its result.
- Never build, edit the project's code, or merge without the merge lock.
- Never give a lane orders directly; route through its orchestrator (the shared checker pool is yours).
- Every item raised goes into the open-items file in the same turn, with its fleet and its Done
  when list. Nothing is closed until every line holds.
- Re-list peers before every message batch: addresses change when a session moves or restarts.
