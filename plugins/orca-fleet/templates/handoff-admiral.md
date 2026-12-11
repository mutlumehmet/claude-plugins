# Handover: <old name> to <new name> (<date>, <time>)

Written at <percent>% context. Start with `/orca-fleet:admiral <this file>`.

## Read first
1. The rules file (`<rules>`): who may merge what, and whether the person's yes in the Admiral window counts.
2. The Admiral orders file (`<admiral.files.orders>`), newest first.
3. The open-items file (`<openItems>`), rows <first id> to <last id>.
4. When `topicBoard` is set in the project config: open the topic board and set Window to your name on your rows now.

## Fleets
| Fleet | Label | Orchestrator | Address | Context | State | Waiting on the person |
|---|---|---|---|---|---|---|
| <v1> | <V1 build> | <v1 orchestrator #26> | uds:... | <n>% | running | <item> |

## Parked lanes
Filled from `fleets.py list`, every fleet (asleep and closed ones too) and lanes of no fleet.
| Fleet | Lane | Handoff note | Wakes on | Since |
|---|---|---|---|---|
| <v1> | <Lane v1 38 #4 · page access> | <path> | <the person answers the layout question> | <date time> |

## Shared
- Merge lock: <free, or held by whom for which PR>.
- Claims in flight: <migration 0198 by Lane 38 (v1)>.
- Checker pool: <Checker A #17 · demo checks, uds:..., queue n rows>; last `lane_load.py --checkers`: <its QA queue line>.
- Budgets: <CI spend, account limits>.

## Waiting on the person's yes in this window
Every yes this session asked for and did not get, and every drafted message not sent. One row each:
asked at, the exact yes sentence, what is held behind it (draft text or file path), channel and
recipient, open-items id. A line anywhere else in this note that says "no yes yet", "drafted",
"not sent" or "waiting" belongs here instead. The successor reads this section first and asks again.
The same row in the state file carries `what:`, `step:`, `asked:` (decision channel) and `last told:`
(UTC); `ask_gate.py --check` must exit 0 before this note is finished.
| Asked at | The exact yes sentence, with its five parts (Context, Why asking, Concept, Suggestion, Blocks; a plain yes/no needs the first two) | Held behind it (draft text or file path) | Channel and recipient | Open item |
|---|---|---|---|---|
| <18:20> | <"Context: the reporter's bug is fixed and live. Why asking: they are still waiting, and a reply to them needs your yes. Reply yes to send this reply on ticket ea7e1f43"> | <draft text, or path> | <support ticket ea7e1f43, the reporter> | <S9-1406> |

## Asked by the person in this window, not finished
Built from this session's own transcript: every message the person typed since the last note.
One row each, nothing compressed into another table. Every row has an open-items id.
| Asked at | What they asked, in their words | State now | Who owns it (session, lane, PR) | Open item |
|---|---|---|---|---|
| <11:38> | <"Ryan wants me to share screenshots on ticket system..."> | <cause found, fix sent, not taken> | <Orchestrator onboarding #3 (unread)> | <S9-1348> |

## Sent to other sessions, not yet confirmed
Every piece of work this session, or a subagent it started, passed to another session since the last
note, until the receiver replied that it took it (named the lane or PR). A row leaves only on that reply.
| What (open item id) | Sent to | Sent at | Receiver state then | Confirmed? |
|---|---|---|---|---|
| <S9-1348 ticket screenshot fix> | <Orchestrator onboarding #3, uds:...> | <11:38> | <waiting on the person> | <no> |

## My transcript (backup)
`~/.claude-<seat>/projects/<project slug>/<sessionId>.jsonl` (sessionId from `~/.claude-<seat>/sessions/<pid>.json`).
Subagent output: `<same folder>/<sessionId>/subagents/`. Any seat on this machine can read it.

## Loops
| Cron | Prompt | Owner | Why |
|---|---|---|---|
| `<what cron_lines.py admiral prints>` | `/orca-fleet:admiral rollup` | Admiral | roll-up (includes the topic board step and its `topics board:` line when `topicBoard` is set; the seat block goes in the roll-up log, not the chat) |

## Clashes and decisions in flight
<two fleets on the same files, an order of merges agreed, a pause in force>
