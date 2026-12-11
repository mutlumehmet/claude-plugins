# orca-peers

Part of **Orca Strator**, a set of small plugins for running many Claude Code sessions at once. Each one installs on its own. **Most people install the bundle, [`orca-strator`](../orca-strator), which includes this one, then type `/orca`.**

![orca-peers: reads every account, drops ended sessions, lists each one with the address to message it](../../docs/images/orca-peers-flow.png)

| Skill | What it does |
|---|---|
| [`peers`](skills/peers) | Lists every live Claude Code session on this machine, in every account, with how full its context is and the address to message it across accounts. A title ending in the sleep mark (💤, an orca-fleet fleet that sleeps) shows as such, and `--json` rows carry `asleep`; fleet grouping ignores the mark. An account with a `label` in the accounts file is listed by that label; `--json` keeps the id in `account` and adds `label` |

## Mailbox (optional, off by default)

The hooks module can also bring comments waiting in a Notion list to the session they are for, so a comment left in Notion reaches the right window in a minute or two. It does nothing unless `~/.config/orca-strator/mailbox.json` exists:

```json
{ "server": "claude.ai Notion", "list": "collection://<data source id>", "maker": "<id of the bot that writes the list>",
  "folder": "<only sessions started inside this folder>", "alert": "<window to tell when a comment gets no answer>",
  "rules": "<text added to every comment it hands over>" }
```

Something else (a bot) writes one line per comment, with these properties: Window, Comment, Comment id, Page, State (Waiting, Taken, Replied), Taken by, Reply, and a created by property called Made by. Once a minute, one session per computer reads the open lines through the session's own Notion connection (no key of its own) and shares the list in `~/.config/orca-strator/mailbox-lines.json` (ids and states only, never the words). The newest running session of a line's window claims it, renews the claim every minute, and gets the comment as a quoted prompt that asks it to write its answer in Reply. The line is finished only when the bot has posted the answer and set Replied. A turn that ends without an answer gets one more try, then the line goes back to Waiting and the `alert` window is told; so is an answer the bot never posts, and anything still open after 30 minutes. Lines the bot did not make are never read.

## Install

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install orca-peers@mehmetmutlu
```

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev). If it saves you time, you can [sponsor me on GitHub](https://github.com/sponsors/mutlumehmet) or [buy me a coffee](https://buymeacoffee.com/mutlumehmet).
