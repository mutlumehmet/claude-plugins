// answer-buttons: five small buttons under Claude's last answer.
//   ✎ Plain English    asks for that answer again in plain words
//   ✂ Shorter          asks for the same answer, cut down
//   ✎✂ Plain & short   plain words, held to 2 or 3 sentences
//   ◷ Status           asks where things stand and where Claude left off
//   ? Prompt           turns the last answer into a question box: options
//                      explained, the recommended one first, with why
// The two Plain buttons send a built in prompt, or run the skill the plain_skill
// setting names. From the keyboard: /answer-buttons:shorter and
// /answer-buttons:plain-short, /answer-buttons:status and
// /answer-buttons:prompt (commands/), and that
// skill's own command. Every prompt is English, whatever language the chat is in.

import type { Register } from 'claude-code'

// Skills are commands, and a mod may not submit a '/' text, so the skill runs
// through $.command.run
export const PLAIN_ARGS = 'Re-explain your last answer.'
export const PLAIN_PROMPT =
  'Re-explain your last answer in plain English for someone who is not an expert in this area: ' +
  'first what the thing is, in its own terms, then one analogy labelled as one and where it stops being true, ' +
  'then where it actually is (a file, a command, a menu) and what breaks if it is wrong. Under 200 words. ' +
  'Keep any yes/no question and any copyable draft exactly as they were.'
export const PLAIN_SHORT_ARGS =
  'Re-explain your last answer in 2 or 3 sentences only: the thing itself, then one labelled analogy. ' +
  'Keep any yes/no question and any copyable draft exactly as they were.'
export const PLAIN_SHORT_PROMPT =
  'Re-explain your last answer in plain English, in 2 or 3 sentences only: the thing itself, then one ' +
  'labelled analogy. Keep any yes/no question and any copyable draft exactly as they were.'
export const SHORTER_PROMPT =
  'Make your last answer shorter: lead with what it means for me in 2 or 3 sentences, ' +
  'keep any yes/no question and any copyable draft exactly as they were, drop the rest. ' +
  'Reply in the same language as before.'
export const STATUS_PROMPT =
  'Where are we? Give me a status in plain English, in the same language as before, built from your own ' +
  'state rows (the hook block, if a hook gave you one) and this conversation, and this session\'s own notes ' +
  'or state files if it keeps any. ' +
  '1. In short: one or two sentences on what we are working on and where it stands. ' +
  '2. Waiting on you: one bullet per thing that needs my answer, decision or action: what it is, what is ' +
  'held until I act, and the exact word to reply or click to make; if nothing, say "Nothing is waiting on you." ' +
  '3. In progress: one bullet per thing running now, who or what is doing it, and what finishes it. ' +
  '4. Done since we last talked: up to five bullets, most important first. ' +
  '5. Next: one line. ' +
  'Bold the section names. Each bullet one line of at most about 25 words, plain words with any technical ' +
  'term explained in brackets the first time. No tables, file paths, hashes or ids unless I need one to act. ' +
  'Leave out an empty section, except Waiting on you. ' +
  'If a hook gave you a state block for this session, start with it unchanged and add only what it leaves out.'
export const PROMPT_PROMPT =
  'Turn your last answer into a question for me, asked with the AskUserQuestion tool (a question box), not as plain text. ' +
  '1. The question: one clear question about the decision in your last answer, written so it reads on its own without ' +
  'the chat above: name the thing being decided and what waits on the answer. ' +
  '2. Options: 2 to 4. Put your recommended option first and end its label with "(Recommended)". Each option\'s ' +
  'description says in one or two short sentences what choosing it means and its trade-off (what it costs, risks or rules out). ' +
  '3. Preview: give the recommended option a preview that starts with "Why recommended:" and the reason in 2 or 3 ' +
  'sentences, then "Suggestions:" with what to check or do alongside it, one per line. ' +
  '4. If the last answer holds no decision, ask what I want to do next instead, with 2 to 4 suggested next steps as ' +
  'options, the most useful one first and marked "(Recommended)", each explained as above. ' +
  'Write the question and options in the same language as before. Keep any copyable draft exactly as it was by quoting ' +
  'it in the preview. Do not take any action before I answer.'

// The final text of the last main conversation answer, and whether a turn is
// running. Module variables: a hot reload clears them, which only hides the
// buttons until the next answer.
let lastAnswer = ''
let isWorking = false
// The skill the Plain buttons run, from the plain_skill setting; empty sends the built in prompts
let plainSkill = ''
export function setPlainSkill(name: string | undefined) {
  plainSkill = String(name ?? '').trim().replace(/^\//, '')
}

// True for the text block that ends the last answer
export function isLastBlock(blockText: string, answer: string): boolean {
  const block = blockText.trim()
  return block.length > 0 && answer.trim().endsWith(block)
}

export const register: Register = (on, options) => {
  setPlainSkill(options?.plain_skill as string | undefined)
  on('turn.start', async ($, e, next) => {
    isWorking = true
    $.ui.invalidate('ui.render')
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    // Subagent turns end inside the main one; only the main answer counts
    if (!e.agentId) {
      isWorking = false
      lastAnswer = e.reason === 'answer' ? e.answer : ''
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })

  on('ui.render', { component: 'AssistantMessage' }, async ($, e, next) => {
    const own = await next(e)
    if (isWorking || e.surface === 'vscode' || e.surface === 'mobile') return own
    if (!isLastBlock(e.props.text, lastAnswer)) return own

    const { Box, Button } = $.ui.resolve(e)
    return (
      <Box flexDirection="column">
        {own}
        <Box gap={2}>
          <Button key="plain" plain dimColor onPress={() => (plainSkill ? $.command.run({ command: plainSkill, args: PLAIN_ARGS }) : $.prompt.submit({ text: PLAIN_PROMPT, asUser: true }))}>
            ✎ Plain English
          </Button>
          <Button key="shorter" plain dimColor onPress={() => $.prompt.submit({ text: SHORTER_PROMPT, asUser: true })}>
            ✂ Shorter
          </Button>
          <Button key="plain-short" plain dimColor onPress={() => (plainSkill ? $.command.run({ command: plainSkill, args: PLAIN_SHORT_ARGS }) : $.prompt.submit({ text: PLAIN_SHORT_PROMPT, asUser: true }))}>
            ✎✂ Plain & short
          </Button>
          <Button key="status" plain dimColor onPress={() => $.prompt.submit({ text: STATUS_PROMPT, asUser: true })}>
            ◷ Status
          </Button>
          <Button key="prompt" plain dimColor onPress={() => $.prompt.submit({ text: PROMPT_PROMPT, asUser: true })}>
            ? Prompt
          </Button>
        </Box>
      </Box>
    )
  })
}
