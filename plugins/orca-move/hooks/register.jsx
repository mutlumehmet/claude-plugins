// orca-move: the one part of a move that has to happen inside Claude Code. The switch skill
// writes ~/.config/orca-strator/moves/<first 8 of the session id>.exit and starts a helper that
// waits for this process to end. This mod watches for that request; once it is there it runs
// /exit through Claude Code itself (queued until the session is idle), so nothing is ever typed
// into the prompt. It exits only while the prompt box is empty: a draft would be lost, so instead
// it says so once and waits for the person to clear it or run /exit themselves. At start it also
// writes where its move.py lives to moves/move-py, for orca-quota's auto move of a whole account.

const CHECK_MS = 2000

let id = ''
let dir = ''
let told = false
let leaving = false
let nudgedAt = 0
let leftChecks = 0
// /exit was queued but this process is still here after this many checks (about a minute after
// queueing; a queued /exit waits for a busy turn to end, so it may run later): the person chose
// "Stay", or a box declined it. Stop waiting, so the next move request is seen, with a fresh nudge
// and toast. The old request is not re-armed (its .exit was blanked). A second /exit queued behind
// a first that has not run yet is harmless. Counted in checks, not clock time, so a sleeping Mac
// does not cut it short.
const EXIT_GRACE_CHECKS = Math.max(2, Math.ceil(60000 / CHECK_MS))
// After the nudge, how long to wait for the background work to stop before exiting anyway
const NUDGE_WAIT_MS = 90000

export function register(on) {
  on('session.start', async ($, e, next) => {
    const home = (await $.env.get('HOME')) || ''
    dir = home + '/.config/orca-strator/moves'
    id = await $.session.id()
    told = false
    leaving = false
    nudgedAt = 0
    // Tells orca-quota where move.py lives, so its auto move can run move-all for the whole account
    try {
      await $.fs.write(dir + '/move-py', $.plugin.root + '/skills/switch/scripts/move.py\n')
    } catch {}
    $.clock.every(CHECK_MS, () => { void check($) })
    return next(e)
  })
}

async function check($) {
  if (leaving) {
    if (++leftChecks < EXIT_GRACE_CHECKS) return
    leaving = false
    nudgedAt = 0
    told = false
  }
  // A "Copy to <account> and continue" switches this same process to a new session id with no
  // session.start: read the id every time, or a copy never sees its own requests.
  try { id = (await $.session.id()) || id } catch {}
  if (!id) return
  if (await relink($)) return
  const file = dir + '/' + id.slice(0, 8) + '.exit'
  if (!(await $.fs.exists(file))) return
  let asked = ''
  try {
    asked = String(await $.fs.read(file)).trim()
  } catch {
    return
  }
  if (asked !== id) return
  const box = await $.prompt.read()
  if (box.text.trim()) {
    if (!told) {
      told = true
      $.ui.toast('orca-move is waiting to move this session: clear the prompt box, or run /exit yourself.', { timeoutMs: 15000 })
    }
    return
  }
  // Background work makes Claude Code's exit ask "Exit and stop tasks / Move to background / Stay".
  // The Stop hook (move.py stop-hook) keeps moves/<id>.bg listing this session's running tasks:
  // ask the session once to stop them (it writes them in the move note), then exit when the list
  // is gone, or after NUDGE_WAIT_MS anyway.
  const bg = dir + '/' + id.slice(0, 8) + '.bg'
  if (await $.fs.exists(bg)) {
    if (!nudgedAt) {
      nudgedAt = Date.now()
      void $.prompt.submit({ text: 'orca-move: this session is moving seats now. Stop your background work with TaskStop (the Stop hook lists each task and writes it in the move note for after-move), then end your turn with no other work.' })
      return
    }
    if (Date.now() - nudgedAt < NUDGE_WAIT_MS) return
  }
  leaving = true
  leftChecks = 0
  await $.fs.write(file, '')
  try {
    await $.command.run({ command: 'exit' })
  } catch {
    leaving = false
    await $.fs.write(file, id + '\n')
  }
}

// G8: move.py relink asks for /rename and /remote-control in this session (a copy resumed through
// the account-copy box comes back unlinked and named "(Branch N)"). Run with an empty prompt box only.
async function relink($) {
  const file = dir + '/' + id.slice(0, 8) + '.rc'
  if (!(await $.fs.exists(file))) return false
  let ask = null
  try {
    const text = String(await $.fs.read(file)).trim()
    ask = text ? JSON.parse(text) : null
  } catch {
    ask = null
  }
  if (!ask || ask.sessionId !== id) return false
  const box = await $.prompt.read()
  if (box.text.trim()) return true
  await $.fs.write(file, '')
  const name = typeof ask.name === 'string' ? ask.name : ''
  try {
    if (ask.rename && name) await $.command.run({ command: 'rename', args: name })
    if (ask.remoteControl) await $.command.run({ command: 'remote-control', args: name })
  } catch {}
  return true
}
