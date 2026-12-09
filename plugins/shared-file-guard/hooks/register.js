// shared-file-guard: refuses a Bash command that would write a shared file
// (STATUS.md, CLAUDE.md and MEMORY.md by default; the watched_files setting) when this
// session never read it, or another session changed it since this session
// last saw it. The Edit and Write tools already refuse a stale file on their
// own, so the guard only records what they saw; the gap it closes is the
// shell: heredocs, python scripts, sed -i, tee, mv and cp.
//
// It fails open: if the hook crashes, the command runs as it would without
// the mod, because blocking every Bash call on a bug would be worse than the
// race it guards against.

// Basenames that count as shared, from the watched_files setting: names, * matching any run of
// name characters (such as *register*.md)
const DEFAULT_WATCHED = 'STATUS.md,CLAUDE.md,MEMORY.md'
let SHARED = /$^/
// Path-like tokens in a shell command that end in a shared basename
let TOKEN = /$^/g

export function configure(options) {
  const names = String(options?.watched_files || DEFAULT_WATCHED).split(',').map((x) => x.trim()).filter(Boolean)
  const alt = (star) => names.map((n) => n.split('*').map((part) => part.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join(star)).join('|')
  SHARED = new RegExp('(^|/)(' + alt('[^/\\s\'"]*') + ')$', 'i')
  TOKEN = new RegExp('[~\\w./-]*(?:' + alt('[\\w.-]*') + ')', 'gi')
}

// Anything that can change a file. -i counts only after sed or perl (an in place edit); for grep
// it means ignore case. Redirects to a file descriptor or /dev/null are removed before this runs.
// Interpreters count as writes, because a script can open the file for writing.
const WRITES = /(>|\btee\b|\b(?:sed|perl)\b[^|;&]*\s-i(?:\b|['"])|--in-place|\bmv\b|\bcp\b|\brm\b|\btruncate\b|\bdd\b|\bpython3?\b|\bnode\b|\bperl\b|\bruby\b|\bosascript\b|\bgit\s+(checkout|restore|reset|stash|apply|merge|rebase|pull|mv|rm)\b)/

// What this session last saw of each shared file: absolute path -> "mtimeMs:size"
const seen = new Map()
let isOn = true

export function register(on, options) {
  configure(options)
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'shared-file-guard',
      description: 'Show which shared files this session has seen, or turn the guard off|on',
      argumentHint: '[off|on]',
    })
    return next(e)
  })

  on('command.run', { command: 'shared-file-guard' }, async ($, e) => {
    const arg = String(e.args ?? '').trim()
    if (arg === 'off') isOn = false
    if (arg === 'on') isOn = true
    const files = [...seen.keys()]
    return {
      text: 'Guard ' + (isOn ? 'on' : 'off') + '. Shared files this session has seen: ' + (files.length ? files.join(', ') : 'none yet'),
    }
  })

  // Read, Edit and Write: let them run, then remember the version they left
  on('tool.call', { tool: ['Read', 'Edit', 'Write'] }, async ($, e, next) => {
    const result = await next(e)
    if (!result.deny && !result.isError && e.file_path && SHARED.test(e.file_path)) {
      await remember($, e.file_path)
    }
    return result
  })

  // Bash: check before a write, remember after any command that touched one
  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    if (isOn) {
      const shrink = await shrinkProblems($, e.command)
      if (shrink) {
        $.ui.log('shared-file-guard held a commit: ' + shrink.join('; '))
        return {
          deny:
            'shared-file-guard refused this commit, so nothing ran. ' + shrink.join('; ') + '. ' +
            'A shared file this much shorter is usually a script that truncated it (for example open(path, "w") before reading it). ' +
            'Restore it (git restore --staged --worktree <path>, or git checkout HEAD -- <path>), redo your change as an append or an edit, and commit again. ' +
            'If the shrink is intended, put SHARED_FILE_SHRINK_OK=<path> (comma separated for several) before git commit in the same command.',
        }
      }
    }
    const paths = await sharedPaths($, e.command)
    if (!paths.length) return next(e)

    // Only a shared file named in the same part of the command as the write is checked, so
    // "sed -i ... other.txt && grep x CLAUDE.md" is a write to other.txt and a read of CLAUDE.md
    const writing = commandParts(e.command).filter(looksLikeWrite).join('\n')
    const targets = writing ? await sharedPaths($, writing) : []
    if (isOn && targets.length) {
      const problems = []
      for (const p of targets) {
        const now = await version($, p)
        if (now === null) continue // does not exist yet: creating it is fine
        const before = seen.get(p)
        if (before === undefined) problems.push(p + ' has not been read in this session')
        else if (before !== now) problems.push(p + ' changed since this session last read it (another session or process wrote it)')
      }
      if (problems.length) {
        $.ui.log('shared-file-guard held a write: ' + problems.join('; '))
        return {
          deny:
            'shared-file-guard refused this command, so nothing ran. ' + problems.join('; ') + '. ' +
            'Read the file again with the Read tool, merge your change into what is there now, then write it. ' +
            'If the user wants to skip the check, they can run /shared-file-guard off.',
        }
      }
    }

    const result = await next(e)
    // Whatever the command did, the file as it is now is what this session has seen
    for (const p of paths) await remember($, p)
    return result
  })
}

function looksLikeWrite(command) {
  const cleaned = String(command)
    .replace(/\d*>&\d/g, ' ')
    .replace(/&>\s*\/dev\/null/g, ' ')
    .replace(/\d*>\s*\/dev\/null/g, ' ')
  return WRITES.test(cleaned)
}

// Absolute paths of the shared files a command names that exist on disk now
// The parts of a shell command that run separately: split at unquoted &&, ||, ; and |. A command
// with a heredoc stays whole, because the script inside it can write anywhere.
// keepHeredoc false splits it too, for callers that only look for one kind of command.
export function commandParts(command, keepHeredoc = true) {
  const text = String(command)
  if (keepHeredoc && /<<-?\s*['"]?\w/.test(text)) return [text]
  const parts = []
  let cur = '', quote = null
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (quote) {
      if (c === quote) quote = null
      cur += c
      continue
    }
    if (c === "'" || c === '"') {
      quote = c
      cur += c
      continue
    }
    if ((c === '&' || c === '|') && text[i + 1] === c) {
      parts.push(cur)
      cur = ''
      i++
      continue
    }
    if (c === ';' || c === '|' || c === '\n') {
      parts.push(cur)
      cur = ''
      continue
    }
    cur += c
  }
  parts.push(cur)
  return parts.map((x) => x.trim()).filter(Boolean)
}

async function sharedPaths($, command) {
  const tokens = String(command).match(TOKEN) ?? []
  if (!tokens.length) return []
  const home = await $.env.get('HOME')
  const cwd = await $.session.cwd()
  const out = new Set()
  for (const t of tokens) {
    let p = t
    if (p.startsWith('~/')) p = home + p.slice(1)
    else if (!p.startsWith('/')) p = cwd + '/' + p
    p = normalize(p)
    if (SHARED.test(p) && (await version($, p)) !== null) out.add(p)
  }
  return [...out]
}

function normalize(p) {
  const parts = []
  for (const part of p.split('/')) {
    if (part === '' || part === '.') continue
    if (part === '..') parts.pop()
    else parts.push(part)
  }
  return '/' + parts.join('/')
}

async function version($, path) {
  try {
    const s = await $.fs.stat(path)
    return s.kind === 'file' ? s.mtimeMs + ':' + s.size : null
  } catch {
    return null
  }
}

async function remember($, path) {
  const p = normalize(path)
  const v = await version($, p)
  if (v !== null) seen.set(p, v)
}

// Shrink check: refuse a git commit that makes a listed shared file much shorter than it is in
// HEAD. The list lives in the project, in .claude/shared-file-guard.json at the repo root:
//   { "shrinkGuard": { "files": ["docs/ledger-*.md", "state/**"], "maxLines": 20, "maxPercent": 10 } }
// A commit is refused when a listed file loses more than maxLines lines or more than maxPercent of
// its lines in HEAD, whichever is smaller. No config file, or no files in it: nothing is checked.

const CONFIG_FILE = '.claude/shared-file-guard.json'

// Globs relative to the repo root: ** any run of folders, * any run of name characters, ? one
export function globToRegExp(glob) {
  let out = ''
  const g = String(glob).replace(/^\.?\//, '')
  for (let i = 0; i < g.length; i++) {
    const c = g[i]
    if (c === '*' && g[i + 1] === '*') {
      i++
      if (g[i + 1] === '/') {
        i++
        out += '(?:.*/)?'
      } else out += '.*'
    } else if (c === '*') out += '[^/]*'
    else if (c === '?') out += '[^/]'
    else out += c.replace(/[.+^${}()|[\]\\]/g, '\\$&')
  }
  return new RegExp('^' + out + '$')
}

// The words of one shell command part, with quotes removed; quoted text stays one word
export function words(part) {
  const out = []
  // NAME="a b" and NAME='a b' are one word with the quotes removed, as the shell sees them
  const re = /([A-Za-z_][A-Za-z0-9_]*=)(?:"((?:[^"\\]|\\.)*)"|'([^']*)')|"((?:[^"\\]|\\.)*)"|'([^']*)'|(\S+)/g
  let m
  while ((m = re.exec(part))) {
    if (m[1]) out.push({ text: m[1] + (m[2] ?? m[3]), quoted: false })
    else out.push({ text: m[4] ?? m[5] ?? m[6], quoted: m[6] === undefined })
  }
  return out
}

// git options that take the next word as their value
const GIT_GLOBAL_VALUE = new Set(['-C', '-c', '--git-dir', '--work-tree', '--namespace'])
const COMMIT_VALUE = new Set(['-m', '--message', '-F', '--file', '-c', '-C', '--reuse-message', '--reedit-message', '--author', '--date', '--fixup', '--squash', '-t', '--template', '--cleanup', '--trailer', '--pathspec-from-file'])

// Parse one command part as a git call: { dir, sub, args, env }, or null when it is not git
export function parseGit(part) {
  // A subshell, (cd dir && git commit), is read as if it were not one
  const w = words(String(part).trim().replace(/^\(+\s*/, '').replace(/\s*\)+$/, ''))
  const env = {}
  let i = 0
  for (;;) {
    if (i < w.length && !w[i].quoted && /^[A-Za-z_][A-Za-z0-9_]*=/.test(w[i].text)) {
      const eq = w[i].text.indexOf('=')
      env[w[i].text.slice(0, eq)] = w[i].text.slice(eq + 1)
      i++
    } else if (i < w.length && ['env', 'command', 'exec', 'nice', 'time'].includes(w[i].text)) i++
    else break
  }
  if (i >= w.length || !/(^|\/)git$/.test(w[i].text)) return null
  i++
  let dir = null
  while (i < w.length && w[i].text.startsWith('-')) {
    const t = w[i].text
    if (GIT_GLOBAL_VALUE.has(t)) {
      if (t === '-C') dir = dir ? dir + '/' + w[i + 1]?.text : w[i + 1]?.text
      i += 2
    } else i++
  }
  if (i >= w.length) return null
  return { dir, sub: w[i].text, args: w.slice(i + 1), env }
}

// The paths a git add or git commit names, after its options; '-A' style flags are reported apart
function pathspecs(args, valueOpts) {
  const paths = []
  const flags = []
  let rest = false
  for (let i = 0; i < args.length; i++) {
    const t = args[i].text
    if (rest) paths.push(t)
    else if (t === '--') rest = true
    else if (t.startsWith('--')) {
      if (valueOpts.has(t)) i++
      flags.push(t.split('=')[0])
    } else if (t.startsWith('-') && t.length > 1) {
      // A short flag cluster such as -am: a value-taking letter swallows the rest or the next word
      for (let k = 1; k < t.length; k++) {
        flags.push('-' + t[k])
        if (valueOpts.has('-' + t[k])) {
          if (k === t.length - 1) i++
          break
        }
      }
    } else paths.push(t)
  }
  return { paths, flags }
}

async function git($, dir, args) {
  const ran = await $.process.run(['git', '-C', dir, ...args], { timeoutMs: 15000 })
  return ran.exitCode === 0 ? ran.stdout : null
}

function lineCount(text) {
  if (!text) return 0
  const n = text.split('\n').length
  return text.endsWith('\n') ? n - 1 : n
}

// Lines of problems for a command that commits, or null when there is nothing to refuse
async function shrinkProblems($, command) {
  try {
    const parts = commandParts(command, false)
    if (!parts.some((p) => parseGit(p)?.sub === 'commit')) return null
    let dir = await $.session.cwd()
    const home = await $.env.get('HOME')
    const resolve = (base, p) => {
      if (p.startsWith('~/')) p = home + p.slice(1)
      return normalize(p.startsWith('/') ? p : base + '/' + p)
    }
    // What the command stages before its commit: the worktree copy of these paths is what lands
    const staged = []
    let stageAll = false
    const problems = []
    // Variables set earlier in the same command (export X=1 && git commit, or X=1; git commit)
    const shellEnv = {}
    for (const part of parts) {
      const w = words(String(part).trim().replace(/^\(+\s*/, ''))
      const assigns = w[0]?.text === 'export' ? w.slice(1) : w
      if (assigns.length && assigns.every((x) => /^[A-Za-z_][A-Za-z0-9_]*=/.test(x.text))) {
        for (const x of assigns) shellEnv[x.text.slice(0, x.text.indexOf('='))] = x.text.slice(x.text.indexOf('=') + 1)
        continue
      }
      if (w[0]?.text === 'cd' && w[1]) {
        dir = resolve(dir, w[1].text)
        continue
      }
      const call = parseGit(part)
      if (!call) continue
      const at = call.dir ? resolve(dir, call.dir) : dir
      if (call.sub === 'add') {
        const { paths, flags } = pathspecs(call.args, new Set(['--chmod', '--pathspec-from-file']))
        if (flags.some((f) => ['-A', '--all', '-u', '--update'].includes(f)) || paths.includes('.') || !paths.length) stageAll = true
        for (const p of paths) staged.push(resolve(at, p))
        continue
      }
      if (call.sub !== 'commit') continue
      const { paths, flags } = pathspecs(call.args, COMMIT_VALUE)
      if (flags.includes('-a') || flags.includes('--all')) stageAll = true
      for (const p of paths) staged.push(resolve(at, p))
      const found = await checkCommit($, at, { ...shellEnv, ...call.env }, staged, stageAll)
      if (found) problems.push(...found)
    }
    return problems.length ? problems : null
  } catch (err) {
    // Fail open, like the rest of the guard
    $.ui.log('shared-file-guard shrink check skipped: ' + String(err?.message ?? err), { to: 'debug' })
    return null
  }
}

async function checkCommit($, dir, env, staged, stageAll) {
  const top = (await git($, dir, ['rev-parse', '--show-toplevel']))?.trim()
  if (!top) return null
  let config
  try {
    config = JSON.parse(await $.fs.read(top + '/' + CONFIG_FILE))?.shrinkGuard
  } catch {
    return null
  }
  const globs = Array.isArray(config?.files) ? config.files.filter((x) => typeof x === 'string' && x) : []
  if (!globs.length) return null
  const res = globs.map(globToRegExp)
  const listed = (p) => res.some((r) => r.test(p))
  const maxLines = Number.isFinite(config.maxLines) ? config.maxLines : 20
  const maxPercent = Number.isFinite(config.maxPercent) ? config.maxPercent : 10
  if ((await git($, top, ['rev-parse', '--verify', '-q', 'HEAD'])) === null) return null // first commit

  // Each changed file and where its new copy comes from: the index, or the worktree when the
  // command stages it on the way (git add ... && git commit, git commit -a, git commit <path>)
  const fromIndex = ((await git($, top, ['diff', '--cached', '--name-only', '--no-renames', 'HEAD'])) ?? '').split('\n').filter(Boolean)
  const fromWork = ((await git($, top, ['diff', '--name-only', '--no-renames', 'HEAD'])) ?? '').split('\n').filter(Boolean)
  // A staged path may be a shell glob (git add state/*.md): the hook sees it before the shell
  // expands it, so it is matched as a glob against the file and each folder above it
  const inStaged = (rel) => stageAll || staged.some((s) => {
    const abs = top + '/' + rel
    if (/[*?[]/.test(s)) {
      if (!s.startsWith(top + '/')) return false
      const re = globToRegExp(s.slice(top.length + 1).replace(/\[[^\]]*\]/g, '?'))
      const steps = rel.split('/')
      return steps.some((_, k) => re.test(steps.slice(0, k + 1).join('/')))
    }
    return abs === s || abs.startsWith(s.replace(/\/$/, '') + '/')
  })
  const candidates = new Map()
  for (const rel of fromIndex) if (listed(rel)) candidates.set(rel, 'index')
  for (const rel of fromWork) if (listed(rel) && inStaged(rel)) candidates.set(rel, 'worktree')
  if (!candidates.size) return null

  const allowed = String(env.SHARED_FILE_SHRINK_OK ?? (await $.env.get('SHARED_FILE_SHRINK_OK')) ?? '')
    .split(',').map((x) => x.trim()).filter(Boolean)
    .map((x) => normalize(x.startsWith('/') ? x : top + '/' + x))

  const problems = []
  for (const [rel, source] of candidates) {
    if (allowed.includes(top + '/' + rel)) continue
    const before = await git($, top, ['show', 'HEAD:' + rel])
    if (before === null) continue // new in this commit
    let after
    if (source === 'index') after = (await git($, top, ['show', ':' + rel])) ?? ''
    else {
      try {
        after = await $.fs.read(top + '/' + rel)
      } catch {
        after = '' // deleted from the worktree
      }
    }
    const was = lineCount(before)
    const now = lineCount(after)
    const limit = Math.min(maxLines, Math.floor((was * maxPercent) / 100))
    if (was - now > limit) problems.push(rel + ' would go from ' + was + ' lines to ' + now + ' (limit: at most ' + limit + ' fewer)')
  }
  return problems.length ? problems : null
}
