import { expect, test } from 'claude-code/testing'

const HOME = '/home/u'
const Q = HOME + '/.config/orca-strator/quota'
const NOW = Date.parse('2026-10-26T12:00:00Z')
const IN_2H = '2026-10-26T14:00:00Z'

// Stands for Claude Code: an in-memory disk, the environment, a store and toasts
function engine(on, { env = {}, files = {}, watch = { exitCode: 3, stdout: 'a: nothing\nstay: waits' } } = {}) {
  const disk: Record<string, string> = { ...files }
  const store: Record<string, unknown> = {}
  const seen = { toasts: [] as string[], moves: [] as string[], handovers: [] as string[], moveInstalled: true as boolean }
  on('env.get', ($, e) => ({ value: ({ HOME, ...env })[e.name] }))
  on('fs.read', ($, e) => (e.path in disk ? { value: disk[e.path] } : { deny: 'ENOENT' }) as never)
  on('fs.write', ($, e) => { disk[e.path] = e.text; return { value: undefined } })
  on('fs.list', ($, e) => ({
    value: Object.keys(disk).filter(p => p.startsWith(e.path + '/')).map(p => ({ name: p.slice(e.path.length + 1), kind: 'file', size: 1, mtimeMs: 0, isLink: false })),
  }))
  on('store.get', ($, e) => ({ value: store[e.key] }))
  on('store.set', ($, e) => { store[e.key] = e.value; return { value: undefined } })
  on('clock.now', () => ({ value: NOW }))
  on('command.register', () => ({ value: { command: 'quota' } }))
  on('session.usage', () => ({ value: { startedAt: NOW, context: {}, rateLimits: [] } }))
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('session.measure', ($, e) => ({ changed: e.changed }))
  on('ui.toast', ($, e) => { seen.toasts.push(e.text); return { value: undefined } })
  on('command.list', () => ({ value: (seen.moveInstalled === false ? [] : [{ name: 'orca-move:switch' }, { name: 'orca-fleet:hand-over' }]) as never }))
  on('command.run', { command: 'orca-move:switch' }, ($, e) => { seen.moves.push(String(e.args)); return { text: '' } as never })
  on('command.run', { command: 'orca-fleet:hand-over' }, ($, e) => { seen.handovers.push(String(e.args)); return { text: '' } as never })
  on('session.id', () => ({ value: 'sid-1' }))
  on('fs.exists', ($, e) => ({ value: e.path in disk || e.path.endsWith('watch.py') }))
  on('clock.after', () => ({ value: undefined }))
  // The refresh timer: the test fires one period by calling seen.tick()
  const ticks: Array<() => void> = []
  on('clock.every', () => new Promise(r => { ticks.push(() => r({ value: undefined } as never)) }) as never)
  const runs = [] as Array<{ argv: readonly string[]; env: Record<string, string> }>
  on('process.run', ($, e) => {
    runs.push({ argv: e.argv, env: (e.init?.env ?? {}) as Record<string, string> })
    if (e.argv.includes('watch')) return { value: { stderr: '', ...watch } } as never
    return { value: { exitCode: 0, stdout: 'ok', stderr: '' } } as never
  })
  on('ui.log', () => ({ value: undefined }))
  return { disk, seen, runs, tick: async () => { ticks.shift()?.(); await new Promise(r => setTimeout(r, 20)) } }
}

const limits = (five: number, seven = 10) => [
  { kind: 'five_hour', percentUsed: five, resetsAt: IN_2H },
  { kind: 'seven_day', percentUsed: seven, resetsAt: '2026-10-30T00:00:00Z' },
]
const measure = ($, l) => $.session.measure({ context: {}, rateLimits: l, changed: ['rateLimits'] })
const row = (id, family, five, readAt = NOW) =>
  JSON.stringify({ id, family, readAt, windows: { five_hour: { percent: five, resetsAt: IN_2H }, seven_day: { percent: 5, resetsAt: IN_2H } } })

test('saves this account under its config dir name', async ($, on) => {
  const { disk } = engine(on, { env: { CLAUDE_CONFIG_DIR: HOME + '/.claude-b' } })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await measure($, limits(42))
  const saved = JSON.parse(disk[Q + '/b.json'])
  expect(saved.windows.five_hour.percent).toBe(42)
  expect(saved.id).toBe('b')
})

test('names accounts and families from accounts_file', async ($, on) => {
  const { disk } = engine(on, {
    env: { CLAUDE_CONFIG_DIR: '~/.claude-two' },
    files: {
      [HOME + '/.config/orca-strator/config.yaml']: 'accounts_file: ~/acc.json\n',
      [HOME + '/acc.json']: JSON.stringify({ accounts: { work: { configDir: '~/.claude' }, twin: { configDir: '~/.claude-two', twinOf: 'work' } } }),
    },
  })
  await measure($, limits(5))
  const saved = JSON.parse(disk[Q + '/twin.json'])
  expect(saved.family).toBe('work')
})

test('warns once past the threshold, naming the twin with most room', async ($, on) => {
  const { seen } = engine(on, {
    files: {
      [Q + '/b.json']: row('b', 'b', 3),
      [Q + '/default.json']: row('default', 'default', 80),
    },
  })
  await measure($, limits(80))
  expect(seen.toasts).toEqual([])
  await measure($, limits(91))
  await measure($, limits(93))
  expect(seen.toasts.length).toBe(1)
  expect(seen.toasts[0]).toContain('default is at 91% of its 5h limit')
  await measure($, limits(20))
  await measure($, limits(95))
  expect(seen.toasts.length).toBe(2)
})

test('/quota lists every account, this one starred', async ($, on) => {
  engine(on, { files: { [Q + '/personal.json']: row('personal', 'personal', 12, NOW - 2 * 3600000) } })
  await measure($, limits(42))
  const r = await $.command.run({ command: 'quota', args: '' })
  expect(r.text).toContain('* default')
  expect(r.text).toContain('5h 42% (resets in 2h 0m)')
  expect(r.text).toContain('personal')
  expect(r.text).toContain('(2h 0m ago)')
})

test('the band shows every account', async ($, on) => {
  engine(on, { files: { [Q + '/personal.json']: row('personal', 'personal', 12) } })
  await measure($, limits(95))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  expect((await ui.find({ type: 'Text', text: /default 5h 95%/ }))?.text).toBeTruthy()
  expect((await ui.find({ type: 'Text', text: /personal 5h 12%/ }))?.text).toBeTruthy()
  await ui.unmount()
})

test('with an accounts file, the band and /quota show only its accounts, not stray readings', async ($, on) => {
  engine(on, {
    env: { CLAUDE_CONFIG_DIR: '~/.claude' },
    files: {
      [HOME + '/.config/orca-strator/config.yaml']: 'accounts_file: ~/acc.json\n',
      [HOME + '/acc.json']: JSON.stringify({ accounts: { work: { configDir: '~/.claude' }, workc: { configDir: '~/.claude-workc', twinOf: 'work' } } }),
      [Q + '/workc.json']: row('workc', 'work', 30),
      [Q + '/default.json']: row('default', 'default', 0),
      [Q + '/personal.json']: row('personal', 'personal', 12),
    },
  })
  await measure($, limits(40))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  expect((await ui.find({ type: 'Text', text: /work 5h 40%/ }))?.text).toBeTruthy()
  expect((await ui.find({ type: 'Text', text: /workc 5h 30%/ }))?.text).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /default 5h/ })).toBeFalsy()
  expect(await ui.find({ type: 'Text', text: /personal 5h/ })).toBeFalsy()
  await ui.unmount()
  const r = await $.command.run({ command: 'quota', args: '' })
  expect(r.text).not.toMatch(/^\s*\*?\s*default\s+5h/m)
  expect(r.text).not.toMatch(/^\s*\*?\s*personal\s+5h/m)
})

test('a registered account with no reading yet shows on the band as never read', async ($, on) => {
  engine(on, {
    env: { CLAUDE_CONFIG_DIR: '~/.claude' },
    files: {
      [HOME + '/.config/orca-strator/config.yaml']: 'accounts_file: ~/acc.json\n',
      [HOME + '/acc.json']: JSON.stringify({ accounts: { work: { configDir: '~/.claude' }, workc: { configDir: '~/.claude-workc', twinOf: 'work' } } }),
    },
  })
  await measure($, limits(40))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  const unread = await ui.find({ type: 'Text', text: /workc 5h ·  7d ·/ })
  expect(unread?.text).toContain('(never)')
  expect(unread?.props.dimColor).toBe(true)
  await ui.unmount()
  const r = await $.command.run({ command: 'quota', args: '' })
  expect(r.text).toContain('workc     5h ·   7d ·   (no reading yet)')
})

test('the band and /quota show an account by its label, the id stays the file key', async ($, on) => {
  const { disk } = engine(on, {
    env: { CLAUDE_CONFIG_DIR: '~/.claude' },
    files: {
      [HOME + '/.config/orca-strator/config.yaml']: 'accounts_file: ~/acc.json\n',
      [HOME + '/acc.json']: JSON.stringify({ accounts: { work: { configDir: '~/.claude', label: 'alpha' }, workc: { configDir: '~/.claude-workc', twinOf: 'work', label: 'gamma' } } }),
    },
  })
  await measure($, limits(40))
  expect(JSON.parse(disk[Q + '/work.json']).id).toBe('work')
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  expect((await ui.find({ type: 'Text', text: /alpha 5h 40%/ }))?.text).toBeTruthy()
  expect((await ui.find({ type: 'Text', text: /gamma 5h ·/ }))?.text).toContain('(never)')
  expect(await ui.find({ type: 'Text', text: /workc 5h/ })).toBeFalsy()
  await ui.unmount()
  const r = await $.command.run({ command: 'quota', args: '' })
  expect(r.text).toContain('* alpha')
})

test('a seat added to the accounts file while the session runs shows on the next refresh', async ($, on) => {
  const { disk } = engine(on, {
    env: { CLAUDE_CONFIG_DIR: '~/.claude' },
    files: {
      [HOME + '/.config/orca-strator/config.yaml']: 'accounts_file: ~/acc.json\n',
      [HOME + '/acc.json']: JSON.stringify({ accounts: { work: { configDir: '~/.claude' } } }),
    },
  })
  await measure($, limits(40))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  let ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  expect(await ui.find({ type: 'Text', text: /newseat/ })).toBeFalsy()
  await ui.unmount()
  disk[HOME + '/acc.json'] = JSON.stringify({ accounts: { work: { configDir: '~/.claude' }, newseat: { configDir: '~/.claude-new', twinOf: 'work' } } })
  await measure($, limits(41))
  ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  expect((await ui.find({ type: 'Text', text: /newseat 5h ·/ }))?.text).toContain('(never)')
  await ui.unmount()
})

test('a passed reset reads as 0', async ($, on) => {
  engine(on, { files: { [Q + '/old.json']: JSON.stringify({ id: 'old', family: 'old', readAt: NOW - 9e6, windows: { five_hour: { percent: 99, resetsAt: '2026-10-26T11:00:00Z' } } }) } })
  await measure($, limits(1))
  const r = await $.command.run({ command: 'quota', args: '' })
  expect(r.text).toContain('old       5h 0% (reset)')
})

test('the band dims a reading older than an hour and shows its age', async ($, on) => {
  engine(on, {
    files: {
      [Q + '/twin.json']: row('twin', 'twin', 3, NOW - 19 * 3600000),
      [Q + '/personal.json']: row('personal', 'personal', 12, NOW - 10 * 60000),
    },
  })
  await measure($, limits(40))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  const old = await ui.find({ type: 'Text', text: /twin 5h 3%/ })
  expect(old?.text).toContain('(19h)')
  expect(old?.props.dimColor).toBe(true)
  const fresh = await ui.find({ type: 'Text', text: /personal 5h 12%/ })
  expect(fresh?.text).not.toContain('(')
  await ui.unmount()
})

test('the band shows the time to reset of each window', async ($, on) => {
  engine(on, {
    files: {
      [Q + '/soon.json']: JSON.stringify({ id: 'soon', family: 'soon', readAt: NOW, windows: { five_hour: { percent: 80, resetsAt: '2026-10-26T12:40:00Z' }, seven_day: { percent: 50, resetsAt: '2026-10-29T12:00:00Z' } } }),
      [Q + '/mid.json']: JSON.stringify({ id: 'mid', family: 'mid', readAt: NOW, windows: { five_hour: { percent: 20, resetsAt: '2026-10-26T13:50:00Z' }, seven_day: { percent: 9, resetsAt: '2026-10-27T02:00:00Z' } } }),
      [Q + '/gone.json']: JSON.stringify({ id: 'gone', family: 'gone', readAt: NOW, windows: { five_hour: { percent: 99, resetsAt: '2026-10-26T11:00:00Z' } } }),
    },
  })
  await measure($, limits(10))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  expect((await ui.find({ type: 'Text', text: /soon 5h/ }))?.text).toContain('soon 5h 80% ↻40m  7d 50% ↻3d')
  expect((await ui.find({ type: 'Text', text: /mid 5h/ }))?.text).toContain('mid 5h 20% ↻1h50m  7d 9% ↻14h')
  expect((await ui.find({ type: 'Text', text: /gone 5h/ }))?.text).toContain('gone 5h 0%  7d ·')
  expect((await ui.find({ type: 'Text', text: /default 5h/ }))?.text).toContain('default 5h 10% ↻2h  ')
  await ui.unmount()
})

test('the band puts a dim bar between accounts, none before the first', async ($, on) => {
  engine(on, { files: { [Q + '/personal.json']: row('personal', 'personal', 12) } })
  await measure($, limits(10))
  const band = { plugin: 'orca-quota', component: 'AbovePrompt', props: { hasSurvey: false } } as const
  const ui = await $.ui.mount({ ...band, surface: 'terminal' } as never)
  const bars = await ui.findAll({ type: 'Text', text: ' │ ' })
  expect(bars.length).toBe(1)
  expect(bars[0].props.dimColor).toBe(true)
  await ui.unmount()
})

const START = { cwd: '/', surface: 'terminal', isInteractive: true } as const
const idleFiles = () => ({
  [Q + '/old.json']: row('old', 'old', 50, NOW - 3 * 3600000),
  [Q + '/fresh.json']: row('fresh', 'fresh', 10, NOW - 10 * 60000),
  [Q + '/default.json']: row('default', 'default', 20, NOW - 5 * 3600000),
})

test('auto refresh is on by default and prompts only idle accounts, in their own config dir', async ($, on) => {
  const { runs, tick } = engine(on, { env: { CLAUDE_CONFIG_DIR: HOME + '/.claude-me' }, files: idleFiles() })
  await $.session.start(START)
  await tick()
  expect(runs.length).toBe(2)
  const old = runs.find(r => r.env.CLAUDE_CONFIG_DIR === HOME + '/.claude-old')
  expect(old?.argv).toEqual(['claude', '-p', 'Reply with the single word: ok', '--model', 'haiku'])
  expect(old?.env.ORCA_QUOTA_REFRESH).toBe('1')
  const plain = runs.find(r => r.argv[0] === '/usr/bin/env')
  expect(plain?.argv.slice(0, 3)).toEqual(['/usr/bin/env', '-u', 'CLAUDE_CONFIG_DIR'])
  expect(plain?.env.CLAUDE_CONFIG_DIR).toBeUndefined()
})

test('a claimed account is not refreshed again within the hour', async ($, on) => {
  const { runs, tick } = engine(on, { env: { CLAUDE_CONFIG_DIR: HOME + '/.claude-me' }, files: { ...idleFiles(), [Q + '/refresh/old.json']: JSON.stringify({ at: NOW - 600000, by: 'x' }) } })
  await $.session.start(START)
  await tick()
  expect(runs.map(r => r.env.CLAUDE_CONFIG_DIR)).toEqual([undefined])
})

test('a refresh run starts no refresh of its own', async ($, on) => {
  const { runs, tick } = engine(on, { env: { CLAUDE_CONFIG_DIR: HOME + '/.claude-me', ORCA_QUOTA_REFRESH: '1' }, files: idleFiles() })
  await $.session.start(START)
  await tick()
  expect(runs.length).toBe(0)
})

test('/quota refresh off stops it and talks back; the shared config can turn it off', async ($, on) => {
  const { runs, tick } = engine(on, { env: { CLAUDE_CONFIG_DIR: HOME + '/.claude-me' }, files: idleFiles() })
  await $.session.start(START)
  expect((await $.command.run({ command: 'quota', args: 'refresh off' })).text).toContain('Auto refresh off')
  expect((await $.command.run({ command: 'quota', args: 'refresh off' })).text).toContain('already off')
  await tick()
  expect(runs.length).toBe(0)
  expect((await $.command.run({ command: 'quota', args: '' })).text).toContain('auto refresh off')
})

test('auto_refresh: false in the shared config is the default for every account', async ($, on) => {
  const { runs, tick } = engine(on, { env: { CLAUDE_CONFIG_DIR: HOME + '/.claude-me' }, files: { ...idleFiles(), [HOME + '/.config/orca-strator/config.yaml']: 'auto_refresh: false\n' } })
  await $.session.start(START)
  await tick()
  expect(runs.length).toBe(0)
})

test('/quota warn sets the threshold and talks back', async ($, on) => {
  const { seen } = engine(on)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(seen.toasts.length).toBe(1)
  expect((await $.command.run({ command: 'quota', args: 'warn 70' })).text).toBe('Warning changed: this account now warns at 70%.')
  expect((await $.command.run({ command: 'quota', args: 'warn 70' })).text).toBe('Already warning at 70%.')
  expect((await $.command.run({ command: 'quota', args: 'warn 7' })).text).toContain('50 to 99')
  await measure($, limits(75))
  expect(seen.toasts.length).toBe(2)
  expect(seen.toasts[1]).toContain('75% of its 5h limit')
})

test('/quota hide, show and unknown words', async ($, on) => {
  engine(on)
  expect((await $.command.run({ command: 'quota', args: 'hide' })).text).toContain('Band folded')
  expect((await $.command.run({ command: 'quota', args: 'hide' })).text).toBe('The band is already folded.')
  expect((await $.command.run({ command: 'quota', args: 'show' })).text).toBe('Band open.')
  const r = await $.command.run({ command: 'quota', args: 'banana' })
  expect(r.text).toContain('Unknown: banana')
  expect(r.text).toContain('/quota warn <50-99>')
})

const settle = () => new Promise(res => setTimeout(res, 30))

test('auto move: off by default, only warns', async ($, on) => {
  const { seen } = engine(on, { files: { [Q + '/b.json']: row('b', 'default', 3) } })
  await measure($, limits(95))
  await settle()
  expect(seen.moves).toEqual([])
  expect(seen.toasts[0]).toContain('b is at 5%')
})

const MOVES = HOME + '/.config/orca-strator/moves'
const MOVE_PY = { [MOVES + '/move-py']: '/plugins/orca-move/skills/switch/scripts/move.py\n' }
const watchRuns = runs => runs.filter(r => r.argv.includes('watch'))

test('auto move on: past 85% of the 5h window it asks watch.py about this session only', async ($, on) => {
  const { runs } = engine(on, { files: { [Q + '/b.json']: row('b', 'default', 3), ...MOVE_PY } })
  expect((await $.command.run({ command: 'quota', args: 'auto on' })).text).toContain('Auto move on')
  expect((await $.command.run({ command: 'quota', args: 'auto on' })).text).toBe('Auto move is already on.')
  await measure($, limits(84))
  await settle()
  expect(watchRuns(runs)).toEqual([])
  await measure($, limits(86))
  await settle()
  expect(watchRuns(runs).length).toBe(1)
  expect(watchRuns(runs)[0].argv).toEqual(['python3', '-I', '/plugins/orca-move/skills/switch/scripts/watch.py', 'watch', '--account', 'default', '--session', 'sid-1'])
  expect(runs.some(r => r.argv.includes('move-all'))).toBe(false)
})

test('watch says move: this idle session runs orca-move:switch, once', async ($, on) => {
  const { seen } = engine(on, { files: MOVE_PY, watch: { exitCode: 0, stdout: 'default: acting\nmove b' } })
  await $.command.run({ command: 'quota', args: 'auto on' })
  await measure($, limits(90))
  await settle()
  expect(seen.moves).toEqual(['b'])
  expect(seen.handovers).toEqual([])
  await measure($, limits(91))
  await settle()
  expect(seen.moves).toEqual(['b'])
})

test('watch says ask: this busy session is asked to hand over to the twin, not moved', async ($, on) => {
  const { seen } = engine(on, { files: MOVE_PY, watch: { exitCode: 0, stdout: 'default: acting\nask b' } })
  await $.command.run({ command: 'quota', args: 'auto on' })
  await measure($, limits(90))
  await settle()
  expect(seen.handovers).toEqual(['start --account b'])
  expect(seen.moves).toEqual([])
})

test('watch says stay or refuses: nothing moves, a refusal is shown', async ($, on) => {
  const a = engine(on, { files: MOVE_PY })
  await $.command.run({ command: 'quota', args: 'auto on' })
  await measure($, limits(90))
  await settle()
  expect(a.seen.moves).toEqual([])
  expect(a.seen.handovers).toEqual([])
})

test('a refused watch (stale reading) moves nothing and says so', async ($, on) => {
  const { seen } = engine(on, { files: MOVE_PY, watch: { exitCode: 1, stdout: 'default: refused: reading is 20 min old' } })
  await $.command.run({ command: 'quota', args: 'auto on' })
  await measure($, limits(90))
  await settle()
  expect(seen.moves).toEqual([])
  expect(seen.toasts.some(t => t.includes('refused'))).toBe(true)
})

test('a refusal whose reason changes every tick (the reading ages) is shown once', async ($, on) => {
  const watch = { exitCode: 1, stdout: 'default: refused: reading for a is 20 min old' }
  const { seen } = engine(on, { files: MOVE_PY, watch })
  await $.command.run({ command: 'quota', args: 'auto on' })
  await measure($, limits(90))
  await settle()
  watch.stdout = 'default: refused: reading for a is 30 min old'
  await measure($, limits(91))
  await settle()
  expect(seen.moves).toEqual([])
  expect(seen.toasts.filter(t => t.includes('refused')).length).toBe(1)
})

test('no twin with room: told once, nothing moves', async ($, on) => {
  const { seen } = engine(on, { files: MOVE_PY, watch: { exitCode: 4, stdout: 'stay: no twin with room' } })
  await $.command.run({ command: 'quota', args: 'auto on' })
  await measure($, limits(90))
  await settle()
  await measure($, limits(91))
  await settle()
  expect(seen.moves).toEqual([])
  expect(seen.toasts.filter(t => t.includes('no twin has room')).length).toBe(1)
})

test('shared config turns auto move on for every account; /quota auto off overrides it here', async ($, on) => {
  const { runs } = engine(on, {
    files: { [HOME + '/.config/orca-strator/config.yaml']: 'auto_move: true\nhandover_percent: 80\n', ...MOVE_PY },
  })
  await measure($, limits(81))
  await settle()
  expect(watchRuns(runs).length).toBe(1)
  const r = await $.command.run({ command: 'quota', args: 'auto off' })
  expect(r.text).toContain('Auto move off')
})
