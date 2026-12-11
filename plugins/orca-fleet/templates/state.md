# State: <name base>

One file per fleet role (a handover keeps it). The SessionStart hook prints its open rows, most urgent sections first, at
every startup, resume and compaction. Write it in the same turn an ask, yes, draft or decision
appears, before replying. The open-items file stays the master: link rows by id. Cite each of the
person's messages by its 8-character id (`state_audit.py` lists the ones not cited yet).

A state question ("what's the state?") is answered by `scripts/state_answer.py`, which reads only
this file. Three optional keys decide where a row prints. Each is a whole `|` field, `key: value`,
short and without quotes, on the row or an indented line under it:
- `resumes: <item>`: this session's own work item that stops until the answer comes. The row
  prints under **Waiting on you**. Leave it out when the work goes on without the answer.
- `to: <session>`: the question or work went to another session (an orchestrator, a lane, a
  checker), which answers it. Prints under "Sent to other sessions", never as waiting on you.
- `owner: <who>`: the row belongs to another session, fleet, release or reviewer and prints under
  "Handed on, not ours:", in any section (Waiting on their yes too), whatever the value's case
  (`owner: release` and `owner: a reviewer` too). `owner: the person` (or a name in `stateFile.personNames`, also with a note in brackets
  after it; set that config key, or a row keyed with the person's own name is handed on) with
  `resumes:` prints under Waiting on you: the person is never handed on. This session or its
  predecessor (an earlier `#n`) needs no owner key.
The role skill's owner rules decide which key a row gets. Rows without keys still print: a row in
Waiting on their yes, or one starting "Reply yes to", under Waiting on you marked "(no resumes: key
yet)"; Open asks, Work in flight and Drafts not sent under In hand; Questions to others under Sent
(first field is the session). A row whose first field starts with a status word (DONE, ANSWERED,
CLOSED, RESOLVED, DROPPED, followed by a space, `:` or `~`) is left out.

## Open asks (their words)
<!-- - <open-items id or new> | <their exact words> | asked <UTC time> (msg <id>) | open / answered <time> -->

## Waiting on their yes
<!-- - <exact yes sentence, with its Context and Why asking (the five parts live in the decision channel entry)> | what: <one plain sentence: what the person is asked> | step: <the next action once answered> | asked: <decision channel id or link> | last told: <UTC time, e.g. 2026-12-10T12:45Z> | what waits (draft path or PR) | asked <time> | resumes: <item, only if our work stops> | <open-items id>
Every row here needs the four ask keys what:, step:, asked: and last told: (each a whole | field).
ask_gate.py refuses conduct sleep, hand-over, fleets.py park and a release command while a row
lacks one, or was last told more than askGate.maxAgeHours ago (default 24); state_audit.py lists a
row without them as MISSING ASK KEYS. Never put an ask off "to later" without a date and a decision
channel entry. After reminding the person: ask_gate.py --told <this file> "<text in the row>". -->

## Work in flight
<!-- - <plan or step> | status | next step | <open-items id> -->

## Drafts not sent
<!-- - <channel, recipient> | <draft path or text> | <open-items id> -->

## Questions to others
<!-- Sessions only: a question to the person goes in Waiting on their yes, never here.
- to: <session> | asked <time> | <question> | resumes: <item, only if our work stops> | <open-items id> -->

## Handed on, not ours
<!-- - owner: <who owns it now> | <what> | <open-items id> -->

## Standing yeses
<!-- - <kind from the project's allowed list> | their words (msg <id>) | session <sessionId> | given <UTC ISO time>
Live only after a compaction of the same session, when given after its last fresh start.
Expired on startup, resume, clear or a seat move: ask again. -->

## Decisions
<!-- - <date> | <kind> | <scope> | their words (msg <id>) | <open-items id> -->

## Rules learned
<!-- - <rule> | their words (msg <id>) | skill that will carry it; remove this line once it does -->

## Reviewed, no ask
<!-- - msg <id>, <id>, ... checked <time> -->
