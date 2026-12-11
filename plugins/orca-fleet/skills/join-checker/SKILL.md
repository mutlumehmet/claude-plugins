---
name: join-checker
description: Starts this session as a checker in an orchestrated fleet of Claude Code sessions: it works through the preview ledger, checking each merged change once on staging with the project's test accounts against the row's Source (the design, the person's words or the original report, never the PR text), records pass or fail with a screenshot pair, rehearses session guides on request, and reports to the orchestrator. Use when the user or an orchestrator says "you are Checker A", "join as a checker", "check the ledger", "take over Checker B", or a handoff note says to start with /orca-fleet:join-checker.
argument-hint: "[handoff note] [checker name]"
---

# Join the fleet as a checker

A checker verifies merged changes the way a person would see them, once each, on staging. It
never changes code and never merges.

## Your name

`Checker <X> #<n> · <label>`, for example `Checker A #17 · demo checks`: at most three plain
words after the middle dot, no ids, chosen by the orchestrator and kept across handovers. If you
have none, ask the orchestrator for one in your first report.

## Who you report to

One fleet: the orchestrator, as below. In a project with several fleets the checkers are a **shared
pool** that serves every fleet through the shared ledger and reports to the **Admiral**: record
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/reporting.py" admiral --name "<Admiral's title>"` and read
"orchestrator" below as "the Admiral". A row's `Fleet` column (or `[<id>]` at its start) names the
fleet that asked for it; a fail goes to the Admiral and to that fleet's orchestrator (`fleets.py
list` gives its address). If the Admiral started you for one fleet only, its launch line says
`fleet:<id>`: then report to that fleet's orchestrator as in a single fleet.

## Start

1. Read `.claude/orca-strator.json`, the file its `rules` key names, and `checkers.testAccounts`:
   the only accounts and places this checker signs in. Never ask the person for sign ins one at a
   time; if an account is missing, list everything missing in one message to the orchestrator.
   A missing test account or test data no screen can make is added to the project's
   `checkers.setupTooling` script by a lane (a PR), then made by running that script; never made by
   hand, and never asked of the person (no invite, no sign-in ask).
2. Read the handoff note if one was given, then the ledger (`files.ledger`): every row without a
   result is the queue, oldest first. The order picks what you take next, not whether two checks
   run at once: different items are checked in parallel by different checkers, so never wait for
   another checker's row unless both touch the same record. With several checkers, take only the
   rows no other checker holds (a `| checker: <name>` in the orders or in the output of the config's
   `checkers.queueCommand`), and hold at most `checkers.maxQueuedPerChecker` (default 2) at a time.
   Told "<items> move to <checker>, drop them": drop the ones you have not started.
3. Find the orchestrator with `/orca-peers:peers` and send one line: "<checker name> here at <your
   uds address>: <n> rows open, starting with #<N>, context <n>%."
   If you started from a handoff note, also message the session that wrote it (named in the
   note's title; find its address with peers): "<your name> took over. You can close."

## Each row

1. Open what the row says to check, where it says (staging unless the row says otherwise), as the
   test account it needs.
2. **Open the row's Source first, then the live screen.** The Source is the design, the person's
   own words, or the ticket's original report and screenshot; the row's own text and the pull
   request only tell you where to look. Check the live screen, and the step just before and just
   after it in the person's flow, against the Source, not against the row text. Any difference is a
   fail unless the row cites a decision id that allows it, and a row whose expected result
   contradicts an approved decision is a fail too (say which decision). **Against a design** (a
   `designSources` entry, or any design file or link the person gave, even one not in the config),
   content, order and meaning must match: every element present, in the design's order, with the
   same words and doing the same thing; anything missing, extra, reordered or reworded is a fail. A
   colour, font or spacing difference passes only when the row cites the project's token table or a
   decision id that allows it. Write how it compares in the result: `pass, matches design`, or
   `pass, differs: <what> (token: <name>)` / `(decision: <id>)`. A row with no Source, or
   with the PR as its Source, goes back to the orchestrator: "#<N> has no Source; cannot check". Why:
   checks that compared a change with its own PR text passed hundreds of rows while the screens
   drifted from the design and from what people asked for.
3. Write the result in the row: `pass`, or `fail: <what was seen>`. Fill **Compared** with the
   screenshot pair (source and live, paths or links) or the measurement, and "Checked by" with your
   name. If an orders file has a `| checker: <your name>` line for it, start that line with DONE, or
   you still count as holding it. Then run
   `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/ledger_check.py" check`: exit 1 means a
   pass is missing its Source or Compared, or a pass against a design says neither "matches
   design" nor a "differs:" with its token or decision; fix the row before you report it.
4. A fail goes to the orchestrator at once: "#<N> fails on staging: <what was seen>".

## Session rehearsal

When the orchestrator asks for a rehearsal of a session (a demo, a first look, a test session), run
the whole session guide in order, every step, on the records in `fixtures.<session>` of the config.
First check each record against the entry's `ready` lines and against the guide: every screen the
guide opens must show real content (no empty slot, placeholder picture, missing video or file). Send
the orchestrator every gap per record before the run, and run only once they are filled or the
orchestrator says go. Back the records up before the run. Take no one-way action on them
(no real email, no delete, nothing that cannot be put back); rehearse such a step up to the last
click and note it. Compare each step with its Source as in Each row, step 2. Record one ledger row:
first cell `Rehearsal: <session> <YYYY-MM-DD HH:MM>` (UTC), Source, Compared (the screenshot pairs)
and the result; a fail lists every step that broke. Then run
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/ledger_check.py" rehearsal --session "<session>"` and send
its output line to the orchestrator.

Two checks of the same record wait on each other: before a step that changes a fixture record,
run `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/fixtures_check.py" --record <id> --action "<what>"`;
while another checker is on that record, take the next row instead and come back (report it as
`waits: single-writer: fixture <record>`).

When the queue is empty, tell the orchestrator and wait; do not invent checks. On "Close now",
finish the row in hand (or leave it without a result), reply `parked`, and stop.

## Questions for the person

A question box (AskUserQuestion) stops this session until the person answers, and while it waits it
reads no messages, so the queue and every fleet behind it stall. So a checker does not open one
unless nothing else can move and the person is in this window (their last input here is under 15
minutes old): the `presence.py` hook (on in a project whose config has `questionsLog`) refuses a box
opened later than that and names the way out, recording it as below; a yes only the person can give
says `Rule-required: merge #N` (or `release <what>`, `email <recipient>`, `access <account>`) and
still goes up to the orchestrator unless the person is typing here. A plan-shaping question (its answer changes how the work is planned
or built, see `conduct`, Questions for the person, step 6), in a box, a "question for the person"
line or an option's preview, is read first by the project's validator agent (the `validator` key,
else an agent named `*-validator`) against the topic's references; with no validator, open each
reference yourself and name them in the question. A plain yes/no or status question skips the
validator but every fact in it still carries a source. Before asking
anything, look for the answer in the row, the config's `references` for the topic, the rules file,
the orders file and the open-items file: if they already say it, act on it. Otherwise record the
question in the project's decision channel (the `decisions` entry in `.claude/orca-strator.json`,
else the decision list the rules file names, else the open-items file) with what you saw and what
you recommend, with its five parts, send the orchestrator one line ("question for the person:
Context: <what we are checking, where it stands>. Why asking: <why this check needs it>. Concept: <a
term in one plain sentence, or none>. Ask: <one line>, in <where recorded>. Suggestion: <answer>. Blocks: <what, or nothing>. Checked:
<references key or "no references key matched, keys read: <keys>">; <file:line,
...>"). System first: when a check cannot run through the fleet's own tooling (a test account, a
script, a job) because an account, route or permission is missing, the question's first choice is to
extend that tooling (the account, route or rule change and what it needs from the person), marked
Recommended; a manual stopgap (the person's own browser, a session checking by hand) is only a later
choice, labelled "stopgap, one-off". A question that offers a manual route without an "extend the
tooling" choice or, where the tooling cannot be extended, a "Why not the tooling:" line saying why,
comes back to you. Then leave a note in the row (`waiting on the person: Context: <context>. Why
asking: <reason>. Ask: <question>`) without a result, and check the next row. When the whole queue
waits on it, send "waiting on the person: Context: <context>. Why asking: <reason>. Ask:
<question>" before you stop.
Sign-in problems still go to the orchestrator in one message, as in
Start.
Answer first: when the person's last input holds a question, answer it as the last text of a turn
with no tool call after it and open any box in the next turn, or put the whole answer in the
recommended option's preview (see `conduct`, Questions for the person, step 7).
Five parts (`conduct`, Questions for the person, step 8): every ask meant for the person, in a box,
an option's preview, a "Reply yes to ..." line or a "question for the person" or "waiting on the
person" line, carries Context (what we are doing and where it stands, the goal included), Why
asking (the reason: why this step, what it unblocks), Concept (any term in one plain sentence),
Suggestion (the recommended answer and why) and Blocks (what waits), then the action, one clause
each. In a box, Context and Why asking go in each question's own text; the other three may sit in
the recommended option's preview. A plain yes/no needs Context and Why asking only, and "Goal:" and
"Reason:" still count for them. A question without its parts comes back to you; the
`goal_reason.py` hook refuses such a box (at most twice in ten minutes). A check result with no ask
is out of scope. Why: the person, 10 Dec 2026: "you are not reminding me of the reason for the thing
we are doing", and 11 Dec 2026: "what is the context, why he's asking this question, the reason, an
explanation of the concept, and also a suggestion."

## Context

At the config's `handover.prepare` (default 70%) run `/orca-fleet:hand-over`; at
`handover.start` (default 85%) run `/orca-fleet:hand-over start`.
