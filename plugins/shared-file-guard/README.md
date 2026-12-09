# shared-file-guard

A Claude Code mod for running several sessions on the same project. It refuses a shell command that
would write a shared file (STATUS.md, CLAUDE.md, MEMORY.md, or the files you name) when this session
never read it, or another session changed it since. Part of [claude-plugins](../../README.md).

## What it does

- The Edit and Write tools already refuse a file that changed since it was read. This closes the
  shell gap: heredocs, `python3` scripts, `sed -i`, `tee`, `mv` and `cp`.
- The refusal names the file and tells Claude to read it again, merge, then write.
- A `cat` or `grep` counts as a read; a session's own writes do not block its next one; creating a
  file that does not exist yet is allowed.
- `/shared-file-guard` lists the files this session has seen; `/shared-file-guard off|on`.
- It also refuses a `git commit` that makes a listed shared file much shorter than it is in `HEAD`
  (see Shrink check below): the mark of a script that emptied the file before writing it.
- If the mod fails, the command runs as normal.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `watched_files` | `STATUS.md,CLAUDE.md,MEMORY.md` | Comma separated file names; `*` matches any run of name characters, such as `*register*.md` |

## Shrink check

A script that opens a file for writing before reading it (`open(p, 'w').write(open(p).read() + row)`)
empties it first, so a long shared log becomes one or two lines, and the next commit records that.
The shrink check stops that commit.

It is off until a project lists its files, in `.claude/shared-file-guard.json` at the repo root
(committed, so every session and worktree of the project gets it):

```json
{
  "shrinkGuard": {
    "files": ["docs/ledger-*.md", "notes/state/**", "CHANGELOG.md"],
    "maxLines": 20,
    "maxPercent": 10
  }
}
```

| Key | Required | Default | What it does |
|---|---|---|---|
| `files` | yes | none | Paths relative to the repo root. `*` matches any run of name characters, `**` any run of folders, `?` one character |
| `maxLines` | no | `20` | Most lines a listed file may lose in one commit |
| `maxPercent` | no | `10` | Most lines it may lose, as a percent of its length in `HEAD` |

- Before a Bash command that runs `git commit`, the mod compares each listed file the commit carries
  with `HEAD` and refuses when it loses more than `maxLines` lines or more than `maxPercent` percent,
  whichever is smaller. A deleted listed file counts as 0 lines. Unlisted files are never checked.
- It sees what the commit will carry: the index, plus the working copy of files the same command
  stages on the way (`git add <path> && git commit`, a glob such as `git add notes/*.md`,
  `git commit -a`, `git commit <path>`). It follows `cd <dir> &&`, `git -C <dir>`, a `( ... )`
  subshell, and `env`, `command` or `VAR=value` before `git`.
- The refusal names each file with both line counts and says how to restore it.
- An intended shrink: put `SHARED_FILE_SHRINK_OK=<path>` before `git commit` in the same command
  (comma separated for several; relative to the repo root, or absolute). Only the files named pass.
- `/shared-file-guard off` turns this check off too.

## What it reads and does

- **Reads**: which shared files (the project's status, instructions, memory and register files) this session read and when they last changed on disk, and the command line of each shell command. Before a `git commit`, the project's `.claude/shared-file-guard.json` and the listed files as they are in `HEAD`, the index and the working copy (through `git rev-parse`, `git diff --name-only` and `git show`, run locally).
- **Does**: refuses a shell write to a shared file that another session changed since this one read it, and a commit that makes a listed file much shorter, and logs a line saying so. It never stages, restores or changes a file itself.
- **Hooks**: `tool.call` on Read, Edit and Write only records what was read. `tool.call` on Bash may refuse that one command; it never changes it. `command.run` answers its own `/shared-file-guard` command and no other.
- **Privacy**: see [PRIVACY.md](../../PRIVACY.md).
- **Never**: sends anything anywhere (no network calls, no telemetry).

## Install

Needs Claude Code 2.1.287 or later (mods). Tested on 2.1.289.

```
/plugin marketplace add mutlumehmet/claude-plugins
/plugin install shared-file-guard@mehmetmutlu
```

A mod runs inside Claude Code with your permissions. Read the code before you install any mod.
Settings are asked for at install, or later with `/plugin configure shared-file-guard@mehmetmutlu`.

## Known gaps

- Paths built inside a script, and relative paths after a `cd` in the same command, are not seen.
- It compares date and size, not a hash.
- The shrink check reads the command line, so a commit run inside a script, or a path staged by a
  script before the commit, is only seen through the index.
- Merges, rebases and cherry-picks that commit on their own are not checked.
- On a short file the percent limit is small (a 15 line file may lose 1 line), so ordinary trims of
  short listed files can need the override; raise `maxPercent` or list fewer short files if that
  happens often.
- It checks then writes, it does not lock. Two sessions that pass the check within the same few
  milliseconds can still overwrite each other. A hook runs before the command, not around it, so it
  cannot hold a lock while the shell writes.

## About

[![Mehmet Mutlu: work that's shipped, at mehmetmutlu.dev](../../docs/images/site-banner.png)](https://www.mehmetmutlu.dev)

Made by Mehmet Mutlu, part of [claude-plugins](../../README.md). More of his work at [mehmetmutlu.dev](https://www.mehmetmutlu.dev).

## License

[MIT](../../LICENSE)
