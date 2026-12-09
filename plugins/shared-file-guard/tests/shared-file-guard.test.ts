import { expect, mock, test } from 'claude-code/testing'
// @ts-ignore: plain JS module
import { commandParts } from '../hooks/register.js'

// A fake disk: path -> { mtimeMs, size }. A Bash command that the stub runs
// can change it, and the test can change it to play another session.
function engine(on, disk: Map<string, { mtimeMs: number; size: number }>, ran: string[], writes: Record<string, string> = {}) {
  mock.env(on, { HOME: '/home/t' })
  on('session.cwd', () => ({ value: '/work' }))
  on('command.register', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('fs.stat', ($, e) => {
    const f = disk.get(e.path)
    return f ? { value: { kind: 'file', size: f.size, mtimeMs: f.mtimeMs, isLink: false } } : { deny: 'ENOENT' }
  })
  on('tool.call', ($, e) => {
    ran.push(e.tool === 'Bash' ? e.command : e.tool)
    const target = writes[e.command ?? '']
    if (target) disk.set(target, { mtimeMs: (disk.get(target)?.mtimeMs ?? 0) + 1000, size: 99 })
    return { result: 'ok' }
  })
}

const S = '/work/STATUS.md'
const fresh = () => new Map([[S, { mtimeMs: 1000, size: 10 }]])

test('grep -i only reads; sed -i still counts as a write', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  // sed first: once grep has run, the file counts as read and a later write is allowed
  const sed = await $.tool.call({ tool: 'Bash', command: "sed -i '' 's/a/b/' STATUS.md" })
  expect(sed.deny).toContain('has not been read in this session')
  const grep = await $.tool.call({ tool: 'Bash', command: 'grep -n -i "next" STATUS.md' })
  expect(grep).toEqual({ result: 'ok' })
})

test('a shell write to a shared file this session never read is refused', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  const out = await $.tool.call({ tool: 'Bash', command: "python3 - <<'EOF'\nopen('STATUS.md','w').write('x')\nEOF" })
  expect(out.deny).toContain('has not been read in this session')
  expect(ran).toEqual([])
})

test('after a Read, the same write runs', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  await $.tool.call({ tool: 'Read', file_path: S })
  const out = await $.tool.call({ tool: 'Bash', command: "sed -i '' 's/a/b/' STATUS.md" })
  expect(out).toEqual({ result: 'ok' })
})

test('a write after another session changed the file is refused', async ($, on) => {
  const ran: string[] = []
  const disk = fresh()
  engine(on, disk, ran)
  await $.tool.call({ tool: 'Read', file_path: S })
  disk.set(S, { mtimeMs: 5000, size: 12 }) // the other session writes
  const out = await $.tool.call({ tool: 'Bash', command: 'cat new.txt >> /work/STATUS.md' })
  expect(out.deny).toContain('changed since this session last read it')
  expect(ran).toEqual(['Read'])
})

test("this session's own shell write does not block its next one", async ($, on) => {
  const ran: string[] = []
  const cmd1 = "printf 'a' >> STATUS.md"
  engine(on, fresh(), ran, { [cmd1]: S })
  await $.tool.call({ tool: 'Read', file_path: S })
  await $.tool.call({ tool: 'Bash', command: cmd1 })
  const out = await $.tool.call({ tool: 'Bash', command: "printf 'b' >> STATUS.md" })
  expect(out).toEqual({ result: 'ok' })
})

test('reading through the shell counts as a read, and a redirect to /dev/null is not a write', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  const read = await $.tool.call({ tool: 'Bash', command: 'grep -n Last STATUS.md 2>/dev/null' })
  expect(read).toEqual({ result: 'ok' })
  const write = await $.tool.call({ tool: 'Bash', command: "echo x | tee -a ~/../../work/STATUS.md" })
  expect(write).toEqual({ result: 'ok' })
})

test('a ~ path resolves against HOME', async ($, on) => {
  const ran: string[] = []
  const disk = new Map([['/home/t/Projects/x/CLAUDE.md', { mtimeMs: 1, size: 1 }]])
  engine(on, disk, ran)
  const out = await $.tool.call({ tool: 'Bash', command: 'mv /tmp/new ~/Projects/x/CLAUDE.md' })
  expect(out.deny).toContain('/home/t/Projects/x/CLAUDE.md has not been read')
})

test('creating a shared file that does not exist yet, and touching other files, are allowed', async ($, on) => {
  const ran: string[] = []
  engine(on, new Map(), ran)
  expect(await $.tool.call({ tool: 'Bash', command: "echo '# Status' > STATUS.md" })).toEqual({ result: 'ok' })
  expect(await $.tool.call({ tool: 'Bash', command: 'echo hi > notes.md' })).toEqual({ result: 'ok' })
})

test('/shared-file-guard off lets a stale write through', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  on('session.start', () => ({ cwd: '/work' }))
  await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
  const reply = await $.command.run({ command: 'shared-file-guard', args: 'off' })
  expect(reply.text).toContain('Guard off')
  const out = await $.tool.call({ tool: 'Bash', command: "sed -i '' 's/a/b/' STATUS.md" })
  expect(out).toEqual({ result: 'ok' })
})

test('watched_files adds names, with * for any run of name characters', { options: { watched_files: 'STATUS.md,jobs.json,*register*.md' } }, async ($, on) => {
  const ran: string[] = []
  const disk = new Map([
    ['/work/jobs.json', { mtimeMs: 1000, size: 10 }],
    ['/work/findings-register.md', { mtimeMs: 1000, size: 10 }],
    ['/work/CLAUDE.md', { mtimeMs: 1000, size: 10 }],
  ])
  engine(on, disk, ran)
  const jobs = await $.tool.call({ tool: 'Bash', command: 'echo x >> jobs.json' })
  expect(jobs.deny).toContain('/work/jobs.json')
  const reg = await $.tool.call({ tool: 'Bash', command: 'echo x >> findings-register.md' })
  expect(reg.deny).toContain('/work/findings-register.md')
  // CLAUDE.md is not in this list, so it is not watched
  const claude = await $.tool.call({ tool: 'Bash', command: 'echo x >> CLAUDE.md' })
  expect(claude).toEqual({ result: 'ok' })
})

test('commandParts splits at unquoted &&, ||, ; and |, and keeps a heredoc whole', () => {
  expect(commandParts("sed -i '' 's/a/b/' x.txt && grep -i y STATUS.md")).toEqual(["sed -i '' 's/a/b/' x.txt", 'grep -i y STATUS.md'])
  expect(commandParts("echo 'a && b' >> STATUS.md")).toEqual(["echo 'a && b' >> STATUS.md"])
  expect(commandParts('cat a | tee STATUS.md; git status')).toEqual(['cat a', 'tee STATUS.md', 'git status'])
  const heredoc = "python3 - <<'EOF'\nopen('STATUS.md','w'); x = 1\nEOF"
  expect(commandParts(heredoc)).toEqual([heredoc])
})

test('a write and a read of a shared file in different parts of one command is not refused', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  const out = await $.tool.call({ tool: 'Bash', command: "sed -i '' 's/a/b/' notes.txt && grep -n x STATUS.md" })
  expect(out).toEqual({ result: 'ok' })
  const pull = await $.tool.call({ tool: 'Bash', command: 'git pull -q && grep -c x STATUS.md' })
  expect(pull).toEqual({ result: 'ok' })
})

test('a write to the shared file in its own part is still refused', async ($, on) => {
  const ran: string[] = []
  engine(on, fresh(), ran)
  const out = await $.tool.call({ tool: 'Bash', command: 'grep -n x notes.txt && cat a | tee STATUS.md' })
  expect(out.deny).toContain('has not been read in this session')
  expect(ran).toEqual([])
})

// Shrink check. A fake repo at /repo: what HEAD, the index and the worktree hold, and the
// project's .claude/shared-file-guard.json.
type Repo = { head: Record<string, string>; index: Record<string, string>; work: Record<string, string>; config?: unknown }
const lines = (n: number) => Array.from({ length: n }, (_, i) => 'row ' + i).join('\n') + '\n'
const CONFIG = { shrinkGuard: { files: ['docs/ledger-*.md', 'state/**'] } }

function repoEngine(on, repo: Repo, ran: string[], cwd = '/repo') {
  mock.env(on, { HOME: '/home/t' })
  on('session.cwd', () => ({ value: cwd }))
  on('ui.log', () => ({ value: undefined }))
  on('fs.stat', () => ({ deny: 'ENOENT' }))
  on('fs.read', ($, e) => {
    if (e.path === '/repo/.claude/shared-file-guard.json') return repo.config === undefined ? { deny: 'ENOENT' } : { value: JSON.stringify(repo.config) }
    const rel = e.path.replace(/^\/repo\//, '')
    return rel in repo.work ? { value: repo.work[rel] } : { deny: 'ENOENT' }
  })
  on('process.run', ($, e) => {
    const [git, dashC, dir, ...args] = e.argv
    const ok = (stdout: string) => ({ value: { exitCode: 0, stdout, stderr: '' } })
    const fail = { value: { exitCode: 128, stdout: '', stderr: 'fatal' } }
    if (git !== 'git' || dashC !== '-C' || !dir.startsWith('/repo')) return fail
    const changed = (side: Record<string, string>) =>
      [...new Set([...Object.keys(repo.head), ...Object.keys(side)])].filter((k) => repo.head[k] !== side[k]).join('\n')
    if (args[0] === 'rev-parse' && args[1] === '--show-toplevel') return ok('/repo\n')
    if (args[0] === 'rev-parse') return ok('abc\n')
    if (args[0] === 'diff' && args[1] === '--cached') return ok(changed(repo.index))
    if (args[0] === 'diff') return ok(changed(repo.work))
    if (args[0] === 'show') {
      const [rev, path] = [args[1].slice(0, args[1].indexOf(':')), args[1].slice(args[1].indexOf(':') + 1)]
      const side = rev === 'HEAD' ? repo.head : repo.index
      return path in side ? ok(side[path]) : fail
    }
    return fail
  })
  on('tool.call', ($, e) => {
    ran.push(e.command)
    return { result: 'ok' }
  })
}

const L = 'docs/ledger-preview.md'
const base = (): Repo => ({ head: { [L]: lines(1286) }, index: { [L]: lines(1286) }, work: { [L]: lines(1286) }, config: CONFIG })

test('a commit that truncates a listed file to 2 lines is refused, naming the file and both counts', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.index[L] = lines(2)
  repo.work[L] = lines(2)
  repoEngine(on, repo, ran)
  const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m "add row"' })
  expect(out.deny).toContain('docs/ledger-preview.md would go from 1286 lines to 2')
  expect(out.deny).toContain('SHARED_FILE_SHRINK_OK=')
  expect(ran).toEqual([])
})

test('the truncated worktree copy is caught when the same command stages it (add &&, -am, a heredoc message)', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.work[L] = lines(2)
  repoEngine(on, repo, ran)
  const add = await $.tool.call({ tool: 'Bash', command: 'git add docs/ledger-preview.md && git commit -m "$(cat <<\'EOF\'\nrow\nEOF\n)"' })
  expect(add.deny).toContain('from 1286 lines to 2')
  const am = await $.tool.call({ tool: 'Bash', command: 'cd /repo/docs && git commit -am "x"' })
  expect(am.deny).toContain('from 1286 lines to 2')
  const dashC = await $.tool.call({ tool: 'Bash', command: "git -C /repo commit -a -m 'x'" })
  expect(dashC.deny).toContain('from 1286 lines to 2')
  // Not staged by this command and not in the index: this commit does not carry it
  const other = await $.tool.call({ tool: 'Bash', command: 'git add notes.txt && git commit -m x' })
  expect(other).toEqual({ result: 'ok' })
})

test('an append of one row and a small edit of -3 lines pass', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.head['state/lane-1.md'] = lines(200)
  repo.index[L] = lines(1287)
  repo.index['state/lane-1.md'] = lines(197)
  repoEngine(on, repo, ran)
  const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m "row and edit"' })
  expect(out).toEqual({ result: 'ok' })
})

test('the limit is 20 lines or 10 percent, whichever is smaller, and deleting a listed file counts', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.head['state/small.md'] = lines(50) // limit 5
  repo.index['state/small.md'] = lines(44)
  repo.head['state/gone.md'] = lines(30)
  repoEngine(on, repo, ran)
  const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })
  expect(out.deny).toContain('state/small.md would go from 50 lines to 44 (limit: at most 5 fewer)')
  expect(out.deny).toContain('state/gone.md would go from 30 lines to 0')
})

test('SHARED_FILE_SHRINK_OK lets an intended shrink through for the named file only', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.index[L] = lines(2)
  repo.head['state/a.md'] = lines(100)
  repo.index['state/a.md'] = lines(10)
  repoEngine(on, repo, ran)
  const both = await $.tool.call({ tool: 'Bash', command: 'SHARED_FILE_SHRINK_OK=docs/ledger-preview.md git commit -m x' })
  expect(both.deny).toContain('state/a.md')
  expect(both.deny).not.toContain('ledger-preview.md would go')
  repo.index['state/a.md'] = lines(100)
  const one = await $.tool.call({ tool: 'Bash', command: 'export SHARED_FILE_SHRINK_OK=/repo/docs/ledger-preview.md && git commit -m x' })
  expect(one).toEqual({ result: 'ok' })
})

test('unlisted files, repos with no config, and commands that do not commit are never checked', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.head['src/app.ts'] = lines(500)
  repo.index['src/app.ts'] = lines(1)
  repoEngine(on, repo, ran)
  expect(await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })).toEqual({ result: 'ok' })
  repo.index[L] = lines(2)
  expect(await $.tool.call({ tool: 'Bash', command: 'git status && echo "git commit" ' })).toEqual({ result: 'ok' })
  repo.config = undefined
  expect(await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })).toEqual({ result: 'ok' })
})

test('a shell glob in git add, a quoted assignment, a subshell and env or command before git are all seen', async ($, on) => {
  const ran: string[] = []
  const repo = base()
  repo.work[L] = lines(2)
  repoEngine(on, repo, ran)
  for (const command of [
    'git add docs/*.md && git commit -m x',
    'git add docs/ledger-?review.md && git commit -m x',
    'GIT_AUTHOR_NAME="A B" git commit -am x',
    '(cd /repo && git commit -am x)',
    'env X=1 git commit -am x',
    'command git commit -am x',
    '/usr/bin/git commit -am x',
  ]) {
    const out = await $.tool.call({ tool: 'Bash', command })
    expect(out.deny).toContain('from 1286 lines to 2')
  }
  expect(await $.tool.call({ tool: 'Bash', command: 'git add src/*.ts && git commit -m x' })).toEqual({ result: 'ok' })
  expect(await $.tool.call({ tool: 'Bash', command: 'SHARED_FILE_SHRINK_OK="docs/ledger-preview.md" git commit -am x' })).toEqual({ result: 'ok' })
  expect(await $.tool.call({ tool: 'Bash', command: "SHARED_FILE_SHRINK_OK='/repo/docs/ledger-preview.md' git commit -am x" })).toEqual({ result: 'ok' })
  expect(ran.length).toBe(3)
})
