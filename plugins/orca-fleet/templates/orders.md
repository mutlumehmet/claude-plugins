# Orders from the orchestrator

Newest entry first. Every session reads this at start and after every "orders updated" message.
Each entry: date and time, who wrote it, what changed, what every session must do now.

## <date>, <time> (<orchestrator name>): <headline>
<what changed and what each session does now>
<when work starts: its Done when list, copied from the brief (3 to 8 lines), or "Done when: being agreed, see <open item>">
<when a lane gets a different job, its new label: "Lane 38 is now `invoice export`"; it takes the label at its next handover>

Build orders, one line each (`lane_load.py` reads these; a line whose first field starts with DONE,
MERGED, DROPPED, CLOSED or MOVED is left out):
- <item id> <what> | lane: <Lane n> | files: <paths or folders, comma separated> | waits: <reason, only if it waits> | stack on <branch, only if stacked>
`waits:` is one of: `overlap with <branch>`, `single-writer: <name>` (merge-lock, fixture <record>,
production <step>, or a config `singleWriter` name), `hold: <rule>`, `budget`, `seat`. A lane holds
at most `maxQueuedBuildsPerLane` (default 0) queued builds behind its current one; an order with an
allowed `waits:` reason is not counted.

Checks handed to a checker, one line each (`lane_load.py --checkers` counts them; start the line with
DONE when the check has a result, and change the name when the check moves):
- <item id> <what to check> | checker: <Checker X>
