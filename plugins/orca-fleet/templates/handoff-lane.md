# Handover: <Lane n #k · label> to <Lane n #k+1 · label> (<date>)

Written at <percent>% context. Start with `/orca-fleet:join-lane <this file>`.

## Read first
1. When `topicBoard` is set in the project config: open the topic board and set Window to your name on your rows now.

## Reports to
<one line, copied from the line this lane runs on: `orchestrator <name>`, `parent "<title>" uds:<address> session:<id>`, or `independent`. Find a current address with peers; it may have moved>

## Where the work is
- Worktree: <path>, branch <prefix>/<item id>-<slug>, head <sha>, pushed: <yes/no> (the receipt)
- Open PR: #<n>, CI <green/red/running>, validator <SAFE/not run>

## Done when
<the list from the brief, word for word, each line marked holds (with evidence) / left / not checked>

## In flight
<the change being made: what is done, what is left, the exact next step>

## Queue after this
At most the project's `maxQueuedBuildsPerLane` (default 0) without an allowed `waits:` reason; more goes back to the orchestrator.
Each item keeps its `files:` line and any `waits:` reason, copied as written on the order.
1. <next item, with its open-items id> | files: <paths or folders> | waits: <reason, only if it waits>

## Rules that bind this lane
<anything beyond the rules file: a migration number taken, a file owned by another lane>

## Waiting on
<whoever this lane reports to, the person, CI>

A yes this lane asked the person for and did not get, or a drafted message not sent: one line each,
with the exact yes sentence (with its five parts, so the successor can ask again
with them), what is held behind it (draft text or file path), channel and recipient,
and its open-items id.
