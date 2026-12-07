# join-checker

Part of [`orca-fleet`](../../README.md), an Orca Strator plugin.

![orca-fleet: conduct runs the fleet and its crons, lanes and checkers report to it, and a session near full context hands over to a fresh one](../../../../docs/images/orca-fleet-flow.png)

Makes this session a checker: it works through the preview ledger oldest first, checks each merged change once where the row says, as the project's test accounts, compares the live screen (and the step before and after it) with the row's Source (the design, the person's own words or the original report, never the PR text), writes pass or fail with the screenshot pair in Compared, runs `scripts/ledger_check.py check`, and reports fails to the orchestrator at once. On request it rehearses a whole session guide on the config's `fixtures` and records a `Rehearsal:` row.

## Use

```
/orca-fleet:join-checker
/orca-fleet:join-checker notes/handoff-checker-a-2.md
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
