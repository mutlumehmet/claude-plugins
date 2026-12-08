# conduct

Part of [`orca-fleet`](../../README.md), an Orca Strator plugin.

![orca-fleet: conduct runs the fleet and its crons, lanes and checkers report to it, and a session near full context hands over to a fresh one](../../../../docs/images/orca-fleet-flow.png)

Makes this session the orchestrator of a fleet. It takes over from a handoff note (or starts fresh), recreates its crons from the config (`scripts/cron_lines.py`: a status cron, plus a nudge cron only when the config sets one), tells every lane and checker to report to it, and keeps the orders file. The status cron calls it back as `conduct status` (context use of every session, with handover flags, and the merge queue), and that round ends with the nudge round (wakes idle lanes with work left); `conduct nudge` runs the nudge round alone.

## Use

```
/orca-fleet:conduct                              start fresh, or from the newest handoff note
/orca-fleet:conduct notes/handoff-sprint-4.md    take over from this note
/orca-fleet:conduct status                       the status round (the cron runs it)
/orca-fleet:conduct nudge                        the nudge round (runs at the end of every status round; type it to run it alone)
/orca-fleet:conduct sleep                        park this fleet: no crons, sleep mark on the title
/orca-fleet:conduct wake                         bring it back: crons recreated, mark removed
```

The project config, templates, and what it reads and writes: see the [plugin README](../../README.md).

## Install

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install orca-fleet@mehmetmutlu
```

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev). If it saves you time, you can [sponsor me on GitHub](https://github.com/sponsors/mutlumehmet) or [buy me a coffee](https://buymeacoffee.com/mutlumehmet).
