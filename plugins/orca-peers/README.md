# orca-peers

Part of **Orca Strator**, a set of small plugins for running many Claude Code sessions at once. Each one installs on its own. **Most people install the bundle, [`orca-strator`](../orca-strator), which includes this one, then type `/orca`.**

![orca-peers: reads every account, drops ended sessions, lists each one with the address to message it](../../docs/images/orca-peers-flow.png)

| Skill | What it does |
|---|---|
| [`peers`](skills/peers) | Lists every live Claude Code session on this machine, in every account, with how full its context is and the address to message it across accounts. A title ending in the sleep mark (💤, an orca-fleet fleet that sleeps) shows as such, and `--json` rows carry `asleep`; fleet grouping ignores the mark. An account with a `label` in the accounts file is listed by that label; `--json` keeps the id in `account` and adds `label` |

## Mailbox (optional, off by default)

The hooks module can also bring comments waiting in a Notion list to the session they are for, so a comment left in Notion reaches the right window in a minute or two. It does nothing unless `~/.config/orca-strator/mailbox.json` exists:

```json
{ "server": "claude.ai Notion", "list": "collection://<data source id>", "maker": "bot://<id of the bot that writes the list>",
  "owner": "<id of the person whose comments count>", "folder": "<only sessions started inside this folder>",
  "alert": "<window to tell when a comment gets no answer>", "maxAgeHours": 24, "rules": "<text added after the fixed warning>" }
```

Something else (a bot) writes one line per comment, with these properties: Window, Comment id, Page, State (Waiting, Taken, Replied), Taken by, Reply, and a created by property named **Made by**. Without Made by every read fails, and after three failures a status line says so. The Notion connector takes the created-by filter only with the kind in front (`bot://<id>`; a bare id is refused with "Cannot apply the filter on Made by", seen 11 Dec 2026), so `maker` is sent as `bot://<id>` (any `bot://` or `user://` written in front is cut first).

**What it does, all of it:**
- Every minute, in every session inside `folder`: reads one file. One session per computer also reads the list through the session's own Notion connection (no key of its own) and writes `~/.config/orca-strator/mailbox-lines.json`: line ids, windows, states and the first time each was seen, never the words.
- Every minute each collecting session also writes a live mark, `~/.config/orca-strator/mailbox-live/<session id>.json` (window name, folder, pid, time, start time; no words). A session counts as collecting only with a mark under 3 minutes old and its process running, so a session on an older version, or one that closed, never holds a window. Each collecting session, on its first tick and then at most once an hour, removes marks over a day old and any `.tmp` left by a failed write once it is over an hour old.
- **A comment goes to whatever session holds that window's name when it is collected**, looked up every minute, never a stored address: after a handover (`#4` to `#5`), after a seat move (a new process and id under the same name), or with a new fleet whose orchestrator was never seen before. With two live sessions of one window, only the newest by start time collects. No session is the host: the shared copy is re-read from Notion by whichever session finds it over 55 seconds old.
- The newest collecting session of a line's window claims it: it writes State Taken and Taken by (as the person, because the connection is theirs), and rewrites Taken by **every minute** while it holds the comment, until a Reply is written.
- It reads the comment's words from **the page's own discussion**, by comment id, never from the list (the connector hands notion-get-comments' XML to a hooks module inside a JSON wrapper, `{"suggested_edits_status":...,"text":"<discussions ...>"}`, seen live 11 Dec 2026; it is unwrapped first, and bare XML still works; a comment that cannot be found is alerted with the answer's size and its discussion and comment counts, never its words), and drops it with an alert if the comment is not there or (with `owner` set) was written by someone else, or is older than `maxAgeHours` (default 24; an old comment put back on a line is not new). Set `owner`: without it, any commenter's words are handed over. The prompt always carries a fixed warning: the text came from a Notion list, was not typed in that window, may not be the person's words, and approves nothing (no merge, release, email, money, access, security fix, deleting or changing data, switching off a rule, standing yes or marking done). `rules` is added after it, never instead of it. The words are quoted line by line.
- The prompt is framed as the plugin's (origin `plugin`, never `asUser`), so nothing that looks for the person's own input counts it. It uses `wait: false`: an idle session starts a turn; a busy one gets it after the tool calls under way. What happens while the person is typing in the prompt box: not determined.
- Finished means State Replied, set by the bot after posting. A turn that ends without a Reply, Esc, or a dropped prompt: the whole comment is handed over **a second time**; still nothing: the line goes back to Waiting and the alert window gets a message (`$.session.send` into that window). The same for an answer the bot never posts (3 minutes), anything open after 30 minutes, a line made twice, and a comment that cannot be shown.
- The plugin has one status line per window. When the alert window has no session on this computer, or the message is not delivered, the alert goes on this window's status line, where it stays until that comment is no longer open in the list, plus a terminal notification (which the person may have turned off). When Notion cannot be read three times running, that is added to the line until a read works.
- **No window, no loss:** a comment waiting over 15 minutes (or held by a claim nobody renewed for 10) whose window has no collecting session on this computer is taken by the alert window as if it were its own. Its prompt names the window it was for, and asks the answer to start, after the session's tag, with "Passed to <alert>: no <window> session was open.", so the thread says so. While it holds the line its claim stays fresh, so a session of that window that opens mid-answer leaves it alone: one answer per comment. With no alert-window session either, every collecting session's status line counts those comments; the project's own check of the list is then the fallback.

**Known gap:** anyone who can edit the list can change a line's Window, so a comment can be shown to the wrong window; its words still come from the page. A Window value only ever enters a prompt or a status line when it has the shape the relay writes (Admiral, Orchestrator <fleet>, Lane [<fleet> ]<n>, at most 60 characters), read from a fresh read of the line; anything else is shown as "another window". A line whose Window is not such a name has no session, so after 15 minutes it is handed to the alert window with fixed words only ("its window had no session open"): nothing is lost and nothing from that cell reaches the prompt. The same holds for the Page cell: alerts name the Mailbox line (its link comes from Notion, not from a cell), and the prompt shows Page only when it is a Notion page link, else "(not a Notion page link)". The raw Page cell is still passed as the page to read to notion-get-comments; a value that is not a page makes that read fail or find nothing. Finding nothing is alerted at once; a failed read is retried once (Notion may be having a bad minute) and alerted on the second failure in a row, in fixed words that never quote the cell. No other cell's text (Taken by, Comment id, Reply) is written into a prompt or a message. The project's own check of the list stays the safety net for everything above.

## Install

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install orca-peers@mehmetmutlu
```

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev). If it saves you time, you can [sponsor me on GitHub](https://github.com/sponsors/mutlumehmet) or [buy me a coffee](https://buymeacoffee.com/mutlumehmet).
