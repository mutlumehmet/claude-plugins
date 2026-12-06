# State: <name base>

One file per fleet role (a handover keeps it). The SessionStart hook prints its open sections at
every startup, resume and compaction. Write it in the same turn an ask, yes, draft or decision
appears, before replying. The open-items file stays the master: link rows by id. Cite each of the
person's messages by its 8-character id (`state_audit.py` lists the ones not cited yet).

A state question ("what's the state?") is answered by `scripts/state_answer.py`, which reads only
this file. Three optional keys, each its own `|` field anywhere in a row, decide where a row prints:
- `resumes: <item>`: this session's own work item that stops until the answer comes. Only rows
  with it print under **Waiting on you**. Leave it out when the work goes on without the answer.
- `to: <session>`: the question or work went to another session, which answers it, not the person.
  Prints under "Sent to other sessions", never as waiting on you.
- `owner: <who>`: the row belongs to someone else (another session, fleet, person, release or
  reviewer). Prints under "Handed on, not ours:". This session or its predecessor (an earlier `#n`)
  needs no owner key.
The role skill's owner rules decide which key a row gets. Rows without keys still work: Open asks,
Waiting on their yes, Work in flight and Drafts not sent print under In hand, and Questions to
others under Sent to other sessions (first field is who). A field starting with "answered", "done"
or "closed" leaves the row out.

## Open asks (their words)
<!-- - <open-items id or new> | <their exact words> | asked <UTC time> (msg <id>) | open / answered <time> -->

## Waiting on their yes
<!-- - <exact yes sentence> | what waits (draft path or PR) | asked <time> | resumes: <item, only if our work stops> | <open-items id> -->

## Work in flight
<!-- - <plan or step> | status | next step | <open-items id> -->

## Drafts not sent
<!-- - <channel, recipient> | <draft path or text> | <open-items id> -->

## Questions to others
<!-- - to: <session or person> | asked <time> | <question> | resumes: <item, only if our work stops> | <open-items id> -->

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
