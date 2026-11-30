# State: <name base>

One file per fleet role (a handover keeps it). The SessionStart hook prints its open sections at
every startup, resume and compaction. Write it in the same turn an ask, yes, draft or decision
appears, before replying. The open-items file stays the master: link rows by id. Cite each of the
person's messages by its 8-character id (`state_audit.py` lists the ones not cited yet).

## Open asks (their words)
<!-- - <open-items id or new> | <their exact words> | asked <UTC time> (msg <id>) | open / answered <time> -->

## Waiting on their yes
<!-- - <exact yes sentence> | what waits (draft path or PR) | asked <time> | <open-items id> -->

## Work in flight
<!-- - <plan or step> | status | next step | <open-items id> -->

## Drafts not sent
<!-- - <channel, recipient> | <draft path or text> | <open-items id> -->

## Questions to others
<!-- - <who> | asked <time> | <question> | blocks <what> | <open-items id> -->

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
