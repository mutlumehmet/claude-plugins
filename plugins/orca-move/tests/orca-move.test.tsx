import { expect, test } from 'claude-code/testing'

const HOME = '/home/u'
const ID = '1a2b3c4d-0000-4000-8000-000000000000'
const EXIT = HOME + '/.config/orca-strator/moves/1a2b3c4d.exit'
const BG = HOME + '/.config/orca-strator/moves/1a2b3c4d.bg'
const RC = HOME + '/.config/orca-strator/moves/1a2b3c4d.rc'

// Stands for Claude Code: a disk, the prompt box, the timer (released by hand), commands and toasts
function engine(on, { files = {}, draft = '' } = {}) {
  const disk: Record<string, string> = { ...files }
  const seen = { commands: [] as string[], toasts: [] as string[], prompts: [] as string[], draft, sid: ID }
  let release: (() => void) | null = null
  on('env.get', ($, e) => ({ value: ({ HOME })[e.name] }))
  on('session.id', () => ({ value: seen.sid }))
  on('fs.exists', ($, e) => ({ value: e.path in disk }))
  on('fs.read', ($, e) => (e.path in disk ? { value: disk[e.path] } : { deny: 'ENOENT' }) as never)
  on('fs.write', ($, e) => { disk[e.path] = e.text; return { value: undefined } })
  on('prompt.read', () => ({ value: { text: seen.draft, cursor: seen.draft.length } }))
  on('command.run', ($, e) => { seen.commands.push(e.args ? e.command + ' ' + e.args : e.command); return { value: { text: '' } } })
  on('prompt.submit', ($, e) => { seen.prompts.push(e.text); return { drop: 'test' } as never })
  on('ui.toast', ($, e) => { seen.toasts.push(e.text); return { value: undefined } })
  on('clock.every', () => new Promise(r => { release = () => r({ value: undefined } as never) }) as never)
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  const tick = async () => {
    const r = release
    release = null
    r?.()
    for (let i = 0; i < 20 && !release; i++) await new Promise(res => setTimeout(res, 5))
    await new Promise(res => setTimeout(res, 20))
  }
  return { disk, seen, tick }
}

const start = $ => $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

test('does nothing without a move request', async ($, on) => {
  const { seen, tick } = engine(on)
  await start($)
  await tick()
  expect(seen.commands).toEqual([])
})

test('exits when asked and the prompt box is empty', async ($, on) => {
  const { disk, seen, tick } = engine(on, { files: { [EXIT]: ID + '\n' } })
  await start($)
  await tick()
  expect(seen.commands).toEqual(['exit'])
  expect(disk[EXIT]).toBe('')
})

test('waits while the prompt box holds a draft, says so once, then exits once it is clear', async ($, on) => {
  const { seen, tick } = engine(on, { files: { [EXIT]: ID + '\n' }, draft: 'half a sentence' })
  await start($)
  await tick()
  await tick()
  expect(seen.commands).toEqual([])
  expect(seen.toasts.length).toBe(1)
  expect(seen.toasts[0]).toContain('clear the prompt box')
  seen.draft = ''
  await tick()
  expect(seen.commands).toEqual(['exit'])
})

test("ignores a request written for another session", async ($, on) => {
  const { seen, tick } = engine(on, { files: { [EXIT]: '1a2b3c4d-9999-4000-8000-000000000000\n' } })
  await start($)
  await tick()
  expect(seen.commands).toEqual([])
})

test('tells orca-quota where move.py lives', async ($, on) => {
  const { disk } = engine(on)
  await start($)
  expect(disk[HOME + '/.config/orca-strator/moves/move-py']).toMatch(/\/skills\/switch\/scripts\/move\.py\n$/)
})

test('asks the session once to stop its background work, then exits when it has', async ($, on) => {
  const { disk, seen, tick } = engine(on, { files: { [EXIT]: ID + '\n', [BG]: '["b1"]\n' } })
  await start($)
  await tick()
  await tick()
  expect(seen.commands).toEqual([])
  expect(seen.prompts.length).toBe(1)
  expect(seen.prompts[0]).toContain('TaskStop')
  delete disk[BG]
  await tick()
  expect(seen.commands).toEqual(['exit'])
})

test('relinks a copied session: /rename and /remote-control with its kept name, once', async ($, on) => {
  const ask = JSON.stringify({ sessionId: ID, name: 'Lane v1 3 #2 \u00b7 x', rename: true, remoteControl: true })
  const { disk, seen, tick } = engine(on, { files: { [RC]: ask + '\n' } })
  await start($)
  await tick()
  await tick()
  expect(seen.commands).toEqual(['rename Lane v1 3 #2 \u00b7 x', 'remote-control Lane v1 3 #2 \u00b7 x'])
  expect(disk[RC]).toBe('')
})

test('follows a new session id without a new start (a copy) and sees its own requests', async ($, on) => {
  const NEW = '5e6f7a8b-0000-4000-8000-000000000000'
  const NEW_EXIT = HOME + '/.config/orca-strator/moves/5e6f7a8b.exit'
  const { seen, tick } = engine(on, { files: { [NEW_EXIT]: NEW + '\n' } })
  await start($)
  await tick()
  expect(seen.commands).toEqual([])
  seen.sid = NEW
  await tick()
  expect(seen.commands).toEqual(['exit'])
})

test('a new move request is seen after an /exit that did not end the process', async ($, on) => {
  const { disk, seen, tick } = engine(on, { files: { [EXIT]: ID + '\n' } })
  await start($)
  await tick()
  expect(seen.commands).toEqual(['exit'])
  disk[EXIT] = ID + '\n'  // the process stayed; a later move asks again
  await tick()
  expect(seen.commands).toEqual(['exit'])  // still inside the grace period
  for (let i = 0; i < 40 && seen.commands.length < 2; i++) await tick()
  expect(seen.commands).toEqual(['exit', 'exit'])
})

test('a second move after a stayed /exit nudges about background work again', async ($, on) => {
  const { disk, seen, tick } = engine(on, { files: { [EXIT]: ID + '\n', [BG]: '["b1"]\n' } })
  await start($)
  await tick()
  expect(seen.prompts.length).toBe(1)
  delete disk[BG]
  await tick()
  expect(seen.commands).toEqual(['exit'])
  // the process stayed; background work runs again and a new move asks
  disk[BG] = '["b2"]\n'
  disk[EXIT] = ID + '\n'
  for (let i = 0; i < 40 && seen.prompts.length < 2; i++) await tick()
  expect(seen.prompts.length).toBe(2)
  expect(seen.commands).toEqual(['exit'])  // no exit before the work stops
})
