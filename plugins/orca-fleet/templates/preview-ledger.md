# Preview ledger

One row per merged change that people can see. A checker checks each once on staging after the
merge; a release waits until every row it carries has passed.

**Source** is what the change is checked against: the design file or link, the person's own words
(with where and when they said them), or a ticket's original report and screenshot. Never the pull
request text: a PR describes what its author built, so checking against it only proves the author
agrees with themselves. **Compared** is the evidence of the comparison, source against live: a
screenshot pair or a measurement. A pass with either cell blank, or with the PR as its Source, is
refused by `scripts/ledger_check.py check`. A design Source is written `design: <file or link>` (or
is a file or link listed in `designSources`); a pass against it says `matches design`, or
`differs: <what> (token: <name>)` / `(decision: <id>)` for a colour, font or spacing difference the
token table or a decision allows. Content, order or meaning that differs is a fail. A ticket's
screenshot is not a design: the fixed screen is meant to differ from it. A ledger started before these columns keeps its old
rows; start a new table with this header for new rows (the check gates the newest table).

A session rehearsal (the whole session guide run in order on the session's fixtures, see the
conduct skill) is one row whose first cell reads `Rehearsal: <session name> <YYYY-MM-DD HH:MM>`
(UTC); `scripts/ledger_check.py rehearsal --session "<name>"` looks for it.

| PR | Merged | What to check, where | Source | Compared | Checked by | Result |
|---|---|---|---|---|---|---|
| #<n> | <date> | <screen, steps, and the step before and after> | <design / the person's words + where / original report + screenshot> | <screenshot pair or measurement: source vs live> | <checker> | <pass / fail: what was seen / open> |
