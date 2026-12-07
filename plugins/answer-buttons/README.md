# answer-buttons

A Claude Code mod that draws five small buttons under Claude's last answer. Part of
[claude-plugins](../../README.md).

![answer-buttons: a question, the five buttons under the answer, Shorter pressed, and the short version with the buttons again](../../docs/images/answer-buttons-film.gif)

The film is drawn by the mod's own code from a scripted session; the window is a mock up.

## What it does

| Button | What it sends |
|---|---|
| `✎ Plain English` | Asks for the answer again in plain words: what the thing is, one labelled analogy and where it stops being true, where it is, and what breaks if it is wrong |
| `✂ Shorter` | Asks for the same answer cut to its point in 2 or 3 sentences, keeping any yes/no question and any copyable draft word for word |
| `✎✂ Plain & short` | Plain words, held to 2 or 3 sentences |
| `◷ Status` | Asks where things stand: a short plain English summary, then bullets for Waiting on you (with the exact reply), In progress, Done since we last talked and Next. A session that got a state block from a hook (for example orca-fleet's state prompt hook) opens with that block unchanged |
| `? Prompt` | Asks Claude to turn its last answer into a question box: one clear question that reads on its own, 2 to 4 options each with what it means and its trade-off, the recommended one first and marked (Recommended), and a preview for it giving "Why recommended" first, then suggestions. When the answer holds no decision, the box asks what to do next, with suggested next steps as options |

Every button sends an English prompt, whatever language the conversation is in.

The buttons show only under the last answer, never while Claude is working. From the keyboard:
`/answer-buttons:shorter`, `/answer-buttons:plain-short`, `/answer-buttons:status` and `/answer-buttons:prompt`.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `plain_skill` | empty | A skill the two Plain buttons run instead of the built in prompt, such as `my-plugin:plain-english` |

## What it reads and does

- **Reads**: whether Claude is answering and which answer is the latest, to draw the buttons under it.
- **Does**: on a press, sends a fixed prompt as your message (Plain English, Shorter, Plain & short, Status, Prompt), or runs the skill named in `plain_skill`.
- **Hooks**: `turn.start` and `turn.complete` only track whether a turn is running. `ui.render` on the answer adds the button row under the last answer and leaves the answer itself unchanged.
- **Commands it runs**: only when you press a Plain button and the `plain_skill` setting names a skill, it runs that one skill (`/<plain_skill>` with a fixed argument written in this mod's code, asking it to re-explain your last answer, or to do so in 2 or 3 sentences). With `plain_skill` empty it runs no command at all. It never runs a command on its own, only on your press.
- **What goes into the prompts it submits**: one of five fixed sentences written in this mod's code (ask Claude to re-explain the last answer in plain English, to say it shorter, both, to report where the work stands, or to turn the last answer into a question box with explained options and a recommendation), sent as your own message in the same session. It reads the conversation only to find which answer is the latest, and copies none of its text into the prompt.
- **Privacy**: see [PRIVACY.md](../../PRIVACY.md).
- **Never**: sends anything anywhere (no network calls, no telemetry).

## Install

Needs Claude Code 2.1.287 or later (mods). Tested on 2.1.289.

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install answer-buttons@mehmetmutlu
```

A mod runs inside Claude Code with your permissions. Read the code before you install any mod.
Settings are asked for at install, or later with `/plugin configure answer-buttons@mehmetmutlu`.

## Known gaps

- Nothing is drawn in the VS Code chat panel; use the commands there.
- A reply that ends with a hidden block may get no buttons.
- The film above was drawn before 0.6.0 and still shows the old Recommend button in the place Prompt now takes.

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev).

## License

[MIT](../../LICENSE)
