---
name: join-lane
description: Starts this session as a lane in a fleet of Claude Code sessions: one stream of build work that reports to whoever its reporting line names (the orchestrator, the parent session that started it, or nobody when it is independent), sends "ready to merge #N, head <sha>, SAFE" when a PR is done, pushes once per finished change, and writes a handoff note when its context fills. Use when the user or an orchestrator says "you are Lane N", "join as a lane", "take over Lane N", "read this lane handover", or a handoff note says to start with /orca-fleet:join-lane. Also use to change a running lane's line: "reports-to independent", "release this lane", "report to your parent".
argument-hint: "[handoff note] [lane name] [reports-to: orchestrator <name> | parent <title> <address> | independent] [fleet:<id>]"
---

# Join the fleet as a lane

A lane builds one stream of work, one change at a time, and reports to one place. It does not run
crons of its own, and it never merges unless the project's rules file says lanes merge their own
PRs.

## Your reporting line

Take the first of these that exists. Later ones never override an earlier one, because a brief is
often copied from a fleet template and may name an orchestrator nobody meant.

1. A `reports-to:` line in your launch prompt or arguments.
2. `## Reports to` in the handoff note. A value that starts with `parent` or `independent` means
   that; any other value is the name of an orchestrator, which is how notes have always been written.
3. A plain instruction: an orchestrator's "report to me" message, or the person or the brief saying
   who you report to.
4. Nothing: ask the person with AskUserQuestion, with its five parts (Context and Why asking: a
   lane needs a reporter so its reports and questions reach someone; see Questions for the person). List
   `independent` first (it messages nobody), then
   each live session from `/orca-peers:peers` whose title says orchestrator. Never assume the
   orchestrator: a project with a running fleet can also have sessions outside it.

**Your fleet** (only when the project runs several fleets, that is `.claude/orca-strator.json` has a
`fleets` map): take `fleet:<id>` from the same places in the same order (the launch line, then `##
Fleet` in the handoff note, then your reporter's message, which says "Fleet: <id>"). With none,
ask your reporter, or the person if you have none.

Then record it, so `/orca-peers:peers` can show it and an orchestrator knows to leave you alone:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/reporting.py" <orchestrator|parent|independent> \
  [--name "<their title>"] [--address "<uds address>"] [--session "<their session id>"] [--fleet <id>]
```

If it fails, say so once and carry on: the line still holds without the record.

| Line | "Your reporter" below means | What changes |
|---|---|---|
| `orchestrator` | the orchestrator | Nothing: the contract below as written, and it nudges you |
| `parent` | the parent session | No nudges, so carry on by yourself between reports |
| `independent` | the person, in this window | No nudges, no report messages; blockers and questions go to the person directly |

A `parent` or `independent` lane in a project with several fleets has no fleet unless one was given;
it coordinates through the Admiral (`fleets.py list` shows it).

A `parent` or `independent` lane contacts the orchestrator only to coordinate shared files or
numbered resources (a migration number, for example), when the project has one. The rules file's
merge, migration, email and access rules bind every line: the line says who you talk to, never what
you may do.

## Your name

`Lane <N> #<n> · <label>`, for example `Lane 38 #4 · page access`; in a project with several
fleets `Lane <fleet> <N> #<n> · <label>`, for example `Lane v1 38 #5 · page access`. The label (at most three plain
words, no ids) is chosen by whoever started you: it is in the session title, the launch command or
the handoff note's title. Keep it exactly; a handover keeps it too. If you have no label, ask your
reporter for one in your first report instead of inventing it (an independent lane asks the
person). If the orders give your lane a new job and a new label, use the new label from your next
handover on, and say so in your next report.

## Start

1. Read `.claude/orca-strator.json`, then the file its `rules` key names. Its merge, migration,
   email and access rules bind this lane. If there is no config, ask your reporter for it instead
   of guessing.
2. Read the handoff note if one was given, then the orders file (newest first) and this lane's
   rows in the open-items file. Then open the config's `references` entries for your topic (a map
   from topic to the sources that bind it: specifications, manuals, decision records): they settle
   most questions before you have them.
3. Find your reporter's current address with `/orca-peers:peers` (it may have moved accounts; for
   a parent, match the session id, then the title or its successor's `#n+1`), and send it one
   line: "<lane name> here at <your uds address>: on <item>, context <n>%, waiting on <x or
   nothing>." An independent lane says this to the person instead. A parent that is no longer live:
   ask the person who you report to now.
   If you started from a handoff note, also message the session that wrote it (named in the
   note's title; find its address with peers): "<your name> took over. You can close."
4. Read your state file (see State file) and carry on with the note's exact next step.
5. **Started from a handoff note?** Always run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fleets.py" unpark --lane "<your name>" [--fleet <id>]`,
   whether or not you think the lane was parked: it matches the lane by fleet and by name without
   `#<n>` or label, and does nothing when the lane was not parked. Why: a lane restarted after a
   crash or a restart often does not know it was parked, and a stale row would show it as still down.
   If it refuses with "not your lane", your session title is not your lane name: ask the person
   to type `/rename <your name>` in your window, carry on meanwhile, and run it again after (the
   row stays parked until then). Never pass `--retire` for your own work.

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
- **Audit** each report or status round: `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/state_audit.py" --mark`.
  Every MISSING line is fixed in the file the same turn (it stays listed until it is).
- Working in a worktree: record it once, `state_hook.py --set worktree=<path> --set branch=<name>`.
- A standing yes printed as expired is asked again before acting on it. Only a compaction carries
  one; a new, resumed or moved session asks again.

## State questions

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

The script decides by the keys on each row (syntax in `templates/state.md`), so the rules below
are how a row gets its keys, written the same turn the row is:

1. `resumes: <item>` when this lane's own work item stops until the person answers. A keyless row
   the person still owes (in Waiting on their yes, or starting "Reply yes to") also prints under
   **Waiting on you**, marked "(no resumes: key yet)"; any other keyless row never does. On loading
   this version, key your existing Waiting rows at your next state answer: `resumes:` when your work
   stops on the answer, `to: <session>` when another session answers it.
2. `to: <session>` on every question or piece of work sent to another session (another fleet's
   orchestrator, a lane, a checker). It prints as sent, never as waiting on you; add `resumes:` only
   when your own item stops until that session answers.
3. `owner: <who>` before copying an open-items row into your state file: read its Owner cell. A row
   owned by anyone else (another session or fleet, another person, a release, a reviewer) is not
   yours even when it names your fleet; it gets `owner: <that owner>` and prints under "Handed on,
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
   on it, so it prints under **Waiting on you** either way. Any other carried row whose topic is
   outside your fleet's label, or that another fleet built or will act on, is not yours even when
   its Owner cell names your fleet: it gets `owner: <the fleet whose label covers it>`, and you
   offer once to move it there ("Reply yes to move these N rows to <fleet>, so each fleet's state
   answer lists its own rows"); move it only on the
   person's yes. A row with no open-items id gets `owner: owner not recorded`.
   Why: on 6 Dec 2026 a sync orchestrator answered "what is the state?" with "11 older questions
   carried over from the last handover", 9 of them other fleets' topics, and three times
   orchestrators put other fleets' items first as "blocking", read live from peers or from memory;
   the prose steps did not stop it, so the answer is now printed by a script from keyed rows.

A state answer whose first line is not the script's `**Waiting on you**` line is rejected: run the
script and send again.

## Lanes in other fleets

With several fleets you may message a lane or orchestrator of another fleet to **coordinate**: who
merges first, a shared file you both touch, a number you both need. Find them with
`/orca-peers:peers` (the row shows `fleet: <id>`) or `fleets.py list`. Copy your own reporter in one
line ("told Lane 41 (agentic) I change `lib/auth.ts` in #1190"). Never take work or orders from
another fleet; if they ask you to do something, say "ask my orchestrator, <name>". Numbers that
must not collide are claimed first: `fleets.py next migration --floor <highest in the repo>
--width 4 --by "<lane name>" --fleet <id>`.

## The contract with your reporter

- **Branch names carry the item id:** `<prefix>/<item id>-<slug>` (for example
  `lane/IT-14-export-button`), so `lane_load.py` can find your work on the remote by its id.
- **Started means a receipt.** Report a build as started only with a receipt: the pushed branch
  and its sha, or for plan-first work the plan file path or the validator run. Write the same in
  your state file's Work in flight row (`<item id> ... | started <UTC time> | <branch> <sha>`). A
  hook holds your message or reply that reports your build started ("I'm building IT-14",
  "Started IT-14", "IT-14: building", "building now") with none of these (at most twice per text). Why: builds reported started with no branch looked the same as stalled
  ones, and the orchestrator could not tell which to move. If you find your order moved to another
  lane, stop that item and report what you had (branch, sha, what is done).
- **Every order carries a `files:` line** (the paths or folders it expects to change). An order
  without one: ask your reporter for it, or write your best list on the order and say so in your
  next report. When the work turns out to touch more, add the paths and tell your reporter.
- **Over cap:** you hold your current build and at most the project's `maxQueuedBuildsPerLane`
  (default 0) queued behind it, besides orders that carry an allowed `waits:` reason. An order that would take you past it gets one answer: "over cap,
  ask my orchestrator". Never queue it quietly.
- **Close your claims:** when a PR that carries a claimed number (a migration) merges, or you drop
  the item, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fleets.py" unclaim <kind> <number> --by
  "<your name>"` in the same turn. An open claim blocks later merges in number order.
- **Push once per finished change**, not per edit: CI runs per push and costs the whole fleet.
- **When a PR is ready**, send exactly: `ready to merge #<N>, head <sha>, SAFE` (SAFE meaning the
  project's validation passed on that head), then on the next line the Done when lines this PR
  makes hold and any still left (see Done when). If the rules let lanes merge their own, merge, then
  send `merged #<N> as <sha>`. Put an `Items: <ids>` line in the PR body listing every item the PR
  delivers for, not only your own: other items it builds for are easy to miss later.
- **Merged? Write a line on every item the PR names.** When `.claude/orca-strator.json` has
  `itemLog`, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/item_backlinks.py" --pr <N>` right
  after the merge and before `merged #<N> as <sha>`. Exit 1 lists the items the PR names (its
  `Items:` line, else its title and first paragraph) whose rows say nothing about it: write a dated
  line on each, in the item log and then its mirror, saying what the PR delivered for that item and
  any stage move the project's rules give. Not only your own item. A PreToolUse hook holds a
  `merged #N` message until it passes; for an id that is only mentioned, add `Back-links: <id>
  mentioned only, not delivered` to the message instead. Why: a lane built one item's ask under
  another item's PR and updated only its own row; the other row kept its old stage, and a status
  answer later told the person the fix was not live when it was.
- **Merging yourself** (only with a grant the rules file allows): take the merge lock first with
  `fleets.py lock take` on its own line and check its exit code; never pipe it before `&&`
  (`lock take ... | tail -1 && gh pr merge` merges even when the take was refused). A hook now
  refuses a merge while someone else (another session or a job) holds the lock, so wait for it to
  lift rather than retrying around it. Release it
  after the merge.
- **A head that moved:** a grant from your reporter follows the rules file. When you merge on the
  person's own yes (given in your window, where the rules file lets lanes ask): unless the rules
  file says otherwise, the person's yes to "merge when every check passes" still covers a PR whose
  head changed after the validator ran only when every commit after the yes only adds or fixes tests
  or resolves a merge conflict, a fresh validator run on the new head says SAFE, and the new commits
  add none of the kinds the rules file says to ask about first. Anything else stops and asks the
  person again, and red CI always stops. This is about when a yes already given still holds; the
  rules file still decides who may merge what.
- **Merged and visible to people?** Add a ledger row (`files.ledger`) for the checkers. Fill its
  Source from where the work came from: the design (`designSources` in the config, the file or
  link in your brief, or any design file or link the person gave, written `design: <file or
  link>`), the person's own words with where they said them, or the ticket's original
  report and screenshot. Never the PR text: the checker compares the live screen with the Source,
  and a PR only describes what you built. Leave Compared for the checker.
- **Told means every channel.** When `.claude/orca-strator.json` has `deliveries`, run
  `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/deliveries.py" check --item <id>` before you move an
  item to the told stage or past it, or write "told", "replied", "sent" or "closed" about it. Exit 1
  blocks all of these: record each channel as `<channel>: Sent <time> <proof>`, `Not needed: <the
  person's words>` or `Held <time> <the person's words>`, and report it per channel ("chat sent,
  ticket thread HELD"). A hold covers only what the person pressed it on; widening it is a question
  for the person (see Questions for the person). Why: items were called told after one channel went
  while another never did.
- **Job registry:** when `.claude/orca-strator.json` has `jobRegistry` (a description of where the
  project lists everything that runs on its own, for example a Notion data source), every cron,
  loop, timer, watcher or scheduled job you create, change, pause or stop gets its row added or
  updated there in the same turn: what it does, schedule, where it runs, owner, how to stop it,
  status. A stopped job keeps its row, marked stopped with the date. Why: session crons die with
  their session, and nobody can find or stop a job that is written down nowhere.
- **Topic board:** when `.claude/orca-strator.json` has `topicBoard` (a description of where the
  project lists every topic the person is dealing with, for example a Notion data source), every
  topic you own gets its row added or updated there in the same turn it comes up, moves, changes
  window, or starts or stops waiting on the person: status, Window (the session to talk to about it), next
  step, item id (open-items or decision channel), last update. Lanes and orchestrators keep their
  own rows; the session where the person decides or redesigns a topic updates its row before
  relaying the decision. Only the person marks a row done. A session without access to the board
  writes the change into the decision channel, and the Admiral syncs it. Why: a duty kept only in
  an orders file was lost on handover, and the board went stale with nothing to say so.
- **Merged? Remove your worktree** before you take the next change or park: from the main checkout,
  `git worktree remove <your worktree path>` (never `--force`). Skip it, and say so to your reporter,
  if it still holds uncommitted work or commits that are not in the merged PR. Why: every lane makes
  a worktree per change and nobody else removes them; one project reached 290 folders, 252 of them
  for branches already merged and deleted.
- **One-way actions on fixtures:** before a one-way action on a record (real email, delete, or one
  listed in a session's `fixtures.<session>.oneWay`, for example freeze or publish; sending and
  deleting always count), run
  `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fixtures_check.py" --record <id> --action "<what>"`.
  Exit 1 names a planned session that uses the record: do not act; use another record, copy it
  first, or ask your reporter. Why: a test record a planned session needed was frozen on an earlier
  order.
- **Anything new** (a decision, a question, a deferral): a row in the open-items file, same turn.
  A deferral carries a date or a trigger; one that puts off an ask to the person also gets its
  decision channel entry and a complete Waiting row (`what:`, `step:`, `asked:`, `last told:`),
  never "later" alone.
- **Read the orders** whenever the orchestrator says "orders updated".
- **Blocked:** tell your reporter what blocks you and what would unblock it, then carry on with
  anything that does not depend on it; stop only when nothing does. On the `orchestrator` or
  `parent` line, do not ask the person directly unless the rules file says lanes may. A question
  for the person follows Questions for the person below.

## Done when

Every piece of work this lane takes on has a **Done when** list (3 to 8 checkable lines) in its
brief, its orders entry or its open item. Why: a status built from memory or a nearby summary
misses things, and the person finds out only when they check.

- **No list?** Before building, write one from the primary source the rules file names for the
  topic (the specification, the export of the system being replaced, the person's words, the live
  system), citing each line's source, and send it to your reporter to agree with the person. Build
  what is not in doubt meanwhile.
- **Report against it.** Every progress report and every `ready to merge` names the lines that
  hold, with evidence (a PR, a link, a query result), and the lines left.
- **Never say done** (or "probably done") until every line holds, measured now. A line you cannot
  check yourself is reported as "not checked", with who can check it.
- **A handover copies the list word for word** into the note, with each line's state.
- **Corrected by the person** ("you forgot", "that is wrong"): fix the status, then tell your
  reporter, who runs the project's investigator agent if one exists. An independent lane runs it
  itself (the `investigator` key in `.claude/orca-strator.json`, else an agent named
  `*-investigator` in the project or user agents folder).

## Questions for the person

A question box (AskUserQuestion) stops this session until the person answers, and while it waits
it reads no messages, so your reporter and other fleets queue behind it. Why this matters: on one
day six to eight sessions sat waiting at once, work across fleets stalled for hours, and one box
only asked the person to confirm what they had already said. So a question is non blocking by
default:

1. **Is it a question at all?** Before asking, open the config's `references` for the topic and
   look for the person's own words on it: this session's conversation, your brief or handoff note,
   the orders file, the open-items file and the decision channel below. Where they already speak,
   act on it and tell your reporter in one line ("doing X, as <file:line> says"). Never ask the
   person to confirm what they already decided or what a binding reference already settles. A
   sentence of your own that the question rests on ("we cannot do X without asking") is a claim:
   give its source or write "not checked" next to it.
2. **Write it down, then keep working.** A plan-shaping question passes step 3's validator gate
   before it is written or sent anywhere. Record it in the project's decision channel: the
   `decisions` entry in `.claude/orca-strator.json` when set (a description of where the project
   keeps questions for the person, for example a database or an inbox file), else the decision list
   the rules file names, else a row in the open-items file. Write it so the person can answer
   without opening this window: the question, the choices, its five parts (step 5: Context, Why
   asking, Concept, Suggestion with your recommendation and why, Blocks with what waits on it), and
   a `Checked:` line: the `references` key you used
   (or "no references key matched, keys
   read: <keys>"), then every place you searched as `file:line` (or query, or URL). Send your
   reporter: "question for the person: Context: <what we are doing, where it stands>. Why asking:
   <why this step, what it unblocks>. Concept: <a term in one plain sentence, or none>. Ask: <one
   line>, in <where recorded>. Suggestion: <answer>. Checked: <references key or
   "no references key matched, keys read: <keys>">; <file:line, ...>. Blocks: <what, or nothing
   else>." System first: when the work cannot run through the fleet's own tooling (a checker, a
   script, a test account, a job) because an account, route or permission is missing, your first
   choice is to extend that tooling (the account, route or rule change and what it needs from the
   person), marked Recommended; a manual stopgap (the person's own browser, a session doing it by
   hand) is only a later choice, labelled "stopgap, one-off". A question that offers a manual route
   without an "extend the tooling" choice or, where the tooling cannot be extended, a "Why not the
   tooling:" line saying why, comes back to you. One topic per question. A question without the
   `Checked:` line, or without its five parts (`Goal:` and `Reason:` still count for Context and
   Why asking), comes back to you. Then carry on with
   everything that does not depend on the
   answer.
3. **Open a box only** while the person is in this window (their last input here is under 15
   minutes old, checked by a hook), and then only when nothing else can move until the answer or
   they are talking with you here (on the `orchestrator` or `parent` line, only where the rules
   file lets lanes ask the person). The `presence.py` hook
   (on in a project whose config has `questionsLog`) refuses a box opened later than that and names
   the way out: record it as in step 2 and carry on. A yes only the person can give says
   `Rule-required: merge #N` (or `release <what>`, `email <recipient>`, `access <account>`) and
   still goes up to your reporter unless the person is typing here. If you must wait, first send
   your reporter one line: "waiting on the person: Context: <context>. Why asking: <reason>. Ask:
   <question>", so the orchestrator or Admiral can tell them which window holds it.
   **Validator gate for plan-shaping questions** (`conduct`, Questions for the person, step 6):
   a question whose answer changes how your work is planned or built (which option gets built,
   data that moves, changes or goes, a production step, an email, a merge with side effects) is
   read by the project's validator agent (the `validator` key, else an agent named `*-validator`)
   against the topic's references and the person's own words before it reaches the person or your
   reporter, in whatever form: a box, a "question for the person" line, an option's preview (a
   recommendation there is a claim). Fix or drop what it finds. With no validator, open each
   reference yourself and name them in the question. A plain yes/no or status question skips the
   validator but still carries a source for every fact; when unsure, treat it as plan-shaping.
   Merge, release, email and access yeses the rules file asks for skip the gate for the yes itself,
   but the facts their recommendation states about what the change does are validated first.
4. **Answer first.** When the person's last input holds a question, answer it as the last text of
   a turn with no tool call after it and open any box in the next turn, or put the whole answer in
   the recommended option's preview (see `conduct`, Questions for the person, step 7).
5. **Five parts, then the action** (`conduct`, Questions for the person, step 8). Every ask that
   is meant for the person, in whatever form (a box, an option's preview, a "Reply yes to ..."
   line, a "question for the person" or "waiting on the person" line, a decision channel entry, a
   merge, release, email or access yes), carries five parts: Context (what we are doing and where
   it stands, the goal included), Why asking (the reason: why this step, what it unblocks), Concept
   (any technical or business term in one plain sentence), Suggestion (the recommended answer and
   why) and Blocks (what waits, or "nothing, building on the suggestion"). In a box, Context and Why
   asking go in each question's own text; the other three may sit in the recommended option's
   preview. A plain yes/no needs Context and Why asking only. Take them from your brief's Promise
   block or the person's own words. One clause each is enough; "one line" limits shorten them,
   never drop them. "Goal:" and "Reason:" still count as labels for Context and Why asking.
   Example: "Context: the sales team needs the new screen by Monday; it is built and checked. Why
   asking: only the person can approve the merge. Merge #123?", with the preview "Concept: a merge
   puts the change on the test site. Suggestion: merge, the checks are green. Blocks: the Monday
   demo." A report or status with no ask is out of scope. The `goal_reason.py` hook refuses a box
   that misses a part (at most twice in ten minutes). Why: the person, 10 Dec 2026: "you are not
   reminding me of the reason for the thing we are doing", and 11 Dec 2026: "what is the context,
   why he's asking this question, the reason, an explanation of the concept, and also a
   suggestion."

This changes how a question is asked, never what needs the person's yes. When the rules file says
to ask something with a question box (a merge yes, for example), do as it says. Merge, release,
email and access yeses still follow the rules file, and a yes relayed by another session still
never counts (an outward send follows Outward sends below). On the `independent` line your reporter is the person: record the question and keep
working the same way, and say "waiting on you: <question>" in this window when you must stop.

- **Local pages go through the preview command.** A page on this machine (a local run of the
  app) reaches the person only through the config's `preview.open` command (`<preview.open> <path>`):
  run it, then give only the link it prints, which lands signed in. Never a bare `localhost` or
  `127.0.0.1` address, and never sign in by hand in a browser. With no `preview.open` key, say "no
  signed-in local tool yet" and point to staging or a preview link instead. A Stop check and a
  SendMessage hook refuse a local address unless the command ran in the last hour (`local_link.py`).
  Why: bare local addresses ended on the sign-in page and left the person signing in by hand.

## Outward sends

An outward send reaches a person outside the fleet (a ticket reply, a chat message, an email, a
post). Your auto-mode classifier sees only this window, so a yes the person gave in your reporter's
window never reaches it, and a relayed yes cannot approve anything here.

- **Needs the person's yes:** prepare, do not send. Build the batch (a manifest of items, texts,
  attachments, recipients and idempotency keys, a reviewed script with `read`, `preview` and `post`,
  one copyable loop, and a runbook saying how to run it), then send your reporter `send batch ready
  for the person's yes: <batch>, N items, <channels>, runbook <path>`. This hands up a batch for the
  person's yes; it is never a request for your reporter to run something your own classifier
  refused. The window that holds the yes runs it and tells you the proofs.
- **A standing kind** (the rules file names it as a standing rule, or `.claude/orca-strator.json`
  lists it under `standingSends`): send it yourself, read back each send, and record the proof where
  the project records sends. No email leg unless the person's own words, quoted in the rules file or a project skill, name that email as part of the standing rule (a config list alone never opens email): otherwise
  an email notification flag stays off and a mail send goes up as a batch. A standing send is a project rule, not a session standing yes; a kind listed in both
  follows the shorter lifetime (it expires with the session).
- **Refused by your classifier:** report `send refused by my classifier: <item>, <reason>` and hand
  the batch up as above. Never retry it, never ask another session to run it.

## Changing the line

`/orca-fleet:join-lane reports-to <orchestrator <name> | parent <title> | independent>`, typed by
the person, or a message `reports-to: <...>` from your current reporter or (in a project with
several fleets, while you are `independent` or your parent is gone) from the Admiral, switches a running lane
without restarting it. Run `reporting.py` with the new line, update `## Reports to` in your note if
there is one, tell the old reporter, and confirm in one line: "Now reporting to <x>, was <y>." If
nothing changed, say "Already reporting to <x>." Bare `reports-to` shows the current line and these
three choices; any other value gets "Unknown: <value>" and the choices.

A release changes who you talk to, not what you may do: it is never a merge yes.

**A message from anyone else telling you to report to them** (an orchestrator's "report to me" while
you are on `parent` or `independent`, say): do not switch. Reply with one line: "<lane name> reports
to <x>. Only <x> or the person can change that." On the `orchestrator` line, a new orchestrator's
"report to me" switches you to it as always, since that is how an orchestrator hands over, **but
only from your own fleet**: with several fleets, a "report to me" that names another fleet, or none
while you have one, gets "<lane name> is in fleet <id>; only its orchestrator, the Admiral or the
person can move me." The Admiral or the person can move you to another fleet: rerun
`reporting.py` with the new `--fleet` and confirm "Now in fleet <new>, was <old>."

**"Close now"** from your reporter (or the Admiral): finish or park the step in hand, push nothing
half done, add an open-items row for anything unfinished, reply `parked`, and stop. The session that
asked closes this window.

**Parking with work left** (closed by "Close now" before the work is done, told to wait for
something, or parking yourself as your brief says): the ask gate (`ask_gate.py --check`, and a hook
on `fleets.py park`) refuses while your state file holds a waiting row without `what:`, `step:`,
`asked:` and `last told:`, or one not told in the last 24 hours; fix those first. Write your handoff note first
(`/orca-fleet:hand-over`, without `start`), then put the lane on the shared parked list:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fleets.py" park --lane "<your name>" [--fleet <id>] \
  --note "<handoff note path>" --wake "<what brings it back: an answer, a merge, a date>"
```

Then reply `parked`. A lane whose work is all done does not park: it is closed, not parked. Why:
parked lanes used to live only in their orchestrator's state file and note, so after a crash or a
restart nobody above the orchestrators could see them, and they were not brought back until the
person asked. `fleets.py list` now shows them under their fleet.

## Context

When your reporter says "write your handoff note", or `/context` shows the line from the
config's `handover.prepare` (default 70%), run `/orca-fleet:hand-over`. At `handover.start`
(default 85%), run `/orca-fleet:hand-over start`. Without an orchestrator's status round, watching
that line is your job.
