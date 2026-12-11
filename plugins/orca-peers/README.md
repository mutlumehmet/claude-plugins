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
  "owner": "<id of the person whose comments count>", "folder": "<only sessions started inside this folder>",
  "alert": "<window to tell when a comment gets no answer>", "maxAgeHours": 24, "rules": "<text added after the fixed warning>" }
```

Something else (a bot) writes one line per comment, with these properties: Window, Comment id, Page, State (Waiting, Taken, Replied), Taken by, Reply, and a created by property named **Made by**. Without Made by every read fails, and after three failures a status line says so.

**What it does, all of it:**
- Every minute, in every session inside `folder`: reads one file. One session per computer also reads the list through the session's own Notion connection (no key of its own) and writes `~/.config/orca-strator/mailbox-lines.json`: line ids, windows, states and the first time each was seen, never the words.
- The newest running session of a line's window claims it: it writes State Taken and Taken by (as the person, because the connection is theirs), and rewrites Taken by **every minute** while it holds the comment, until a Reply is written.
- It reads the comment's words from **the page's own discussion**, by comment id, never from the list, and drops it with an alert if the comment is not there or (with `owner` set) was written by someone else, or is older than `maxAgeHours` (default 24; an old comment put back on a line is not new). Set `owner`: without it, any commenter's words are handed over. The prompt always carries a fixed warning: the text came from a Notion list, was not typed in that window, may not be the person's words, and approves nothing (no merge, release, email, money, access, security fix, deleting or changing data, switching off a rule, standing yes or marking done). `rules` is added after it, never instead of it. The words are quoted line by line.
- The prompt is framed as the plugin's (origin `plugin`, never `asUser`), so nothing that looks for the person's own input counts it. It uses `wait: false`: an idle session starts a turn; a busy one gets it after the tool calls under way. What happens while the person is typing in the prompt box: not determined.
- Finished means State Replied, set by the bot after posting. A turn that ends without a Reply, Esc, or a dropped prompt: the whole comment is handed over **a second time**; still nothing: the line goes back to Waiting and the alert window gets a message (`$.session.send` into that window). The same for an answer the bot never posts (3 minutes), anything open after 30 minutes, a line made twice, and a comment that cannot be shown.
- The plugin has one status line per window. When the alert window has no session on this computer, or the message is not delivered, the alert goes on this window's status line, where it stays until that comment is no longer open in the list, plus a terminal notification (which the person may have turned off). When Notion cannot be read three times running, that is added to the line until a read works. The alert window's line also counts comments waiting over 15 minutes whose window has no session on this computer.

**Known gap:** anyone who can edit the list can change a line's Window, so a comment can be shown to the wrong window; its words still come from the page. The project's own check of the list stays the safety net for everything above.

## Install

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install orca-peers@mehmetmutlu
```

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev). If it saves you time, you can [sponsor me on GitHub](https://github.com/sponsors/mutlumehmet) or [buy me a coffee](https://buymeacoffee.com/mutlumehmet).
