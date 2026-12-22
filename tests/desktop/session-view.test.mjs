// One session on the page (cards k142, k133; docs/architecture.md 6.11 "Sitzung", "Die letzten 10 Nachrichten",
// "Schlüssel"). What 6.9 already required stays in transcript-view, work-in-session and attach-command.
// Run: node --test 'tests/desktop/*.test.mjs'
//
// Decisions of the test writer (not of the maintainer):
// - The errors of Stop and Allow are read from what `onConfirm` rejects with: the pin's ConfirmDialog
//   (components/ui/confirm-dialog.tsx) shows `err.message` as it is.
// - A ResizeObserver is played by the test: it says when the scrolling box changed its size.
// - A run of tool calls is a button with aria-expanded whose text holds "n step(s)" and, with failures,
//   "n failed" (the count of failed calls). Results between the calls do not end a run.
// - A read's answer is `{entries, mark, reset, omitted, more}`; an answer to `after=` leaves `omitted` and
//   `more` of the view as they were.
// - The speaker is a text of its own, "You" or "Claude", in the element of that message (visible or visually
//   hidden); an aria-label alone does not count.
// Not exercised: a real React, the real UI kit, a real browser (bubbles, scrolling of the request area, focus),
// Desktop, the Webapp, Windows.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { PX_PER_TEXT } from './fake-react.mjs'
import { settle } from './harness.mjs'
import {
  NOW, buttons, button, click, clickableAround, deferred, findButtons, frame, headingTexts, headings, inputName,
  inputs, isButton, norm, openPage, openSession, overviewOf, press, query, session, visibleText, within
} from './page.mjs'

const OWN = session({ name: 'Release notes', folder: '/home/ada/dev/shop-api', ageS: 1080, startedAt: NOW - 1080000 })
const U = (line, text) => ({ line, kind: 'user', text })
const A = (line, text) => ({ line, kind: 'assistant', text })
const T = (line, id, summary, over = {}) => ({ line, kind: 'tool', id, name: 'Bash', summary, input: `{"command":"input-of-${id}"}`, ...over })
const R = (line, id, isError = false) => ({ line, kind: 'result', toolUseId: id, text: `output-of-${id}`, isError })
const answer = (entries, mark, over = {}) => ({ status: 'ok', entries, mark, reset: false, omitted: false, more: false, ...over })

/** The page with the session open. `read(q)` answers GET /transcript; `permissions` is a list or a function. */
async function open({
  s = OWN, read = () => answer([U(1, 'hello')], 1), permissions = [], post = () => ({ status: 'ok' }),
  attach = () => ({ status: 'ok', command: 'ssh -t box1 -- claude attach x' })
} = {}) {
  const state = { permissions }
  const out = await openPage({
    overview: overviewOf(s),
    rest: async (path, opts) => {
      if (path === '/overview') return overviewOf(s)
      if (path.startsWith('/transcript')) return read(query(path))
      if (path === '/permissions') return { status: 'ok', permissions: typeof state.permissions === 'function' ? state.permissions() : state.permissions }
      if (path.startsWith('/attach')) return attach()
      if (opts?.method === 'POST') return post(path, opts.body)
      throw new Error(`unexpected ctx.rest(${path})`)
    }
  })
  await openSession(out.page, s)
  out.page.check()
  return { ...out, state }
}

const reads = h => h.restCalls.filter(c => c.path.startsWith('/transcript')).map(c => query(c.path))
const tick = async (h, ms = 5000) => {
  h.clock.advance(ms)
  await settle()
}
const count = (text, needle) => text.split(needle).length - 1
/** How often each entry text is on the screen. */
const times = (page, text) => page.textNodes().filter(n => n.text === text).length

// --- header ----------------------------------------------------------------------------------

test('"All sessions", the name as heading, "Stop session", state, host, folder as ~, origin with age, and the id', async () => {
  const { page } = await open()
  button(page, 'All sessions')
  button(page, 'Stop session')
  assert.ok(headingTexts(page).includes(OWN.name), `headings: ${headingTexts(page)}`)
  const text = visibleText(page)
  for (const part of ['Working', 'box1', '~/dev/shop-api', OWN.id]) assert.ok(text.includes(part), `"${part}" not in the view`)
  assert.equal(times(page, 'Started by Hermes 18 min ago'), 1, `origin line not as written: ${text}`)
  assert.ok(!text.includes('/home/ada'), 'the full home path is in the header')
})

for (const [tracking, owner] of [['followed', 'Followed by Hermes'], ['foreign', 'Started elsewhere']]) {
  test(`a ${tracking} session: "${owner} · started 18 min ago"`, async () => {
    const { page } = await open({ s: { ...OWN, tracking } })
    assert.equal(times(page, `${owner} · started 18 min ago`), 1, visibleText(page))
  })
}

test('the header says the state in the overview\'s words', async () => {
  const { page } = await open({ s: { ...OWN, state: 'blocked', status: 'idle', waitingFor: 'permission prompt' } })
  assert.ok(visibleText(page).includes('Needs your approval'))
})

test('the Stop dialog names the full folder, not the ~ form', async () => {
  const { page } = await open()
  await click(button(page, 'Stop session'))
  const dialog = page.elements().find(e => e.type === 'ConfirmDialog' && e.props.open)
  assert.ok(String(dialog.props.description).includes('/home/ada/dev/shop-api'), String(dialog.props.description))
})

test('"All sessions" goes back to the overview', async () => {
  const { page } = await open()
  await click(button(page, 'All sessions'))
  assert.ok(headingTexts(page).includes('Claude Code Sessions'))
  assert.deepEqual(inputs(page), [])
})

// --- input ------------------------------------------------------------------------------------

test('the input is named "Message to this session" and the button is "Send"', async () => {
  const { page } = await open()
  assert.deepEqual(inputs(page).map(i => inputName(page, i)), ['Message to this session'])
  button(page, 'Send')
})

// --- speakers --------------------------------------------------------------------------------

test('user and Claude text are told apart for a screen reader: "You" and "Claude" with their message', async () => {
  const { page } = await open({ read: () => answer([U(1, 'please do it'), A(2, 'it is done')], 2) })
  const blockOf = (text, other) => {
    let node = page.textNodes().find(n => n.text === text).parent
    while (node.parent && !page.text(node.parent).includes(other)) node = node.parent
    return node
  }
  const has = (node, word) => page.textNodes().some(n => n.text.replace(/:$/, '').trim() === word && within(node, n.parent))
  const mine = blockOf('please do it', 'it is done')
  const theirs = blockOf('it is done', 'please do it')
  assert.ok(has(mine, 'You') && !has(mine, 'Claude'), 'the user\'s text is not labelled "You"')
  assert.ok(has(theirs, 'Claude') && !has(theirs, 'You'), 'Claude\'s text is not labelled "Claude"')
})

// --- the last 10 messages, older on demand ---------------------------------------------------

/** A transcript like the backend's: `log` grows; a read answers what it holds at the moment of asking; with
 *  `hold`, the answer waits for `release()`. */
function transcript(n = 40) {
  const log = Array.from({ length: n }, (_, i) => (i % 2 ? A : U)(i + 1, `entry ${i + 1}.`))
  const t = {
    log,
    hold: false,
    held: [],
    add() {
      const line = log.length + 1
      log.push(A(line, `entry ${line}.`))
    },
    read(q) {
      const messages = Number(q.get('messages') ?? 10)
      const mark = log.length
      const got = q.has('after')
        ? answer(log.filter(e => e.line > Number(q.get('after'))), mark)
        : answer(log.slice(-messages), mark, { omitted: log.length > messages, more: log.length > messages && messages < 100 })
      if (!t.hold) return got
      const d = deferred()
      t.held.push({ q, d, got })
      return d.promise
    },
    async release(i = 0) {
      const [one] = t.held.splice(i, 1)
      one.d.resolve(one.got)
      await settle()
    }
  }
  return t
}
const older = page => findButtons(page, 'Show older messages')[0]
const linesShown = page => page.textNodes().map(n => n.text.match(/^entry (\d+)\.$/)?.[1]).filter(Boolean).map(Number)
const range = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => from + i)

test('the first read asks for 10 messages, without a mark', async () => {
  const t = transcript()
  const { h, page } = await open({ read: t.read })
  assert.equal(reads(h).length, 1)
  assert.equal(reads(h)[0].get('messages'), '10')
  assert.ok(!reads(h)[0].has('after'))
  assert.deepEqual(linesShown(page), range(31, 40))
})

test('no "Show older messages" unless the answer says more', async () => {
  const { page } = await open({ read: () => answer([U(1, 'all there is')], 1) })
  assert.deepEqual(findButtons(page, 'Show older messages'), [])
  assert.ok(!/older/i.test(visibleText(page)))
})

test('"Show older messages" asks 30, 50, 70, 90, 100, replaces the view, and ends with where the rest is', async () => {
  const t = transcript(130)
  const { h, page } = await open({ read: t.read })
  for (const n of [30, 50, 70, 90, 100]) {
    await click(older(page))
    const q = reads(h).at(-1)
    assert.equal(q.get('messages'), String(n))
    assert.ok(!q.has('after'), 'an older read starts from the mark')
    assert.deepEqual(linesShown(page), range(131 - n, 130), `after asking ${n}`)
  }
  assert.equal(older(page), undefined, 'the button stays at the cap')
  assert.ok(visibleText(page).includes('Older messages are only in Claude Code itself.'))
})

test('a short conversation ends without the sentence about Claude Code', async () => {
  const t = transcript(25)
  const { page } = await open({ read: t.read })
  await click(older(page))
  assert.deepEqual(linesShown(page), range(1, 25))
  assert.equal(older(page), undefined)
  assert.ok(!visibleText(page).includes('only in Claude Code'))
})

test('reading along keeps the button, goes from the mark and carries the current number for a reset', async () => {
  const t = transcript()
  const { h, page } = await open({ read: t.read })
  t.add()
  await tick(h)
  assert.equal(reads(h).at(-1).get('after'), '40')
  assert.equal(reads(h).at(-1).get('messages'), '10')
  assert.ok(older(page), 'the button went with a read from the mark')
  await click(older(page))
  await tick(h)
  assert.equal(reads(h).at(-1).get('after'), '41')
  assert.equal(reads(h).at(-1).get('messages'), '30')
})

test('while an older read is out the button is disabled and no second question goes', async () => {
  const t = transcript()
  const { h, page } = await open({ read: t.read })
  t.hold = true
  await click(older(page))
  assert.equal(older(page).props.disabled, true)
  const n = reads(h).filter(q => !q.has('after')).length
  await click(older(page))
  assert.equal(reads(h).filter(q => !q.has('after')).length, n)
  await t.release()
  assert.notEqual(older(page).props.disabled, true)
})

test('a failed older read leaves the view, says so, and the next click asks the same number', async () => {
  const t = transcript()
  let fail = false
  const { h, page } = await open({
    read: q => {
      if (fail && !q.has('after')) throw new Error('ssh to box1 timed out')
      return t.read(q)
    }
  })
  fail = true
  await click(older(page))
  assert.deepEqual(linesShown(page), range(31, 40))
  assert.ok(visibleText(page).includes('ssh to box1 timed out'))
  assert.notEqual(older(page).props.disabled, true)
  fail = false
  await click(older(page))
  assert.equal(reads(h).at(-1).get('messages'), '30')
  assert.deepEqual(linesShown(page), range(11, 40))
  assert.ok(!visibleText(page).includes('timed out'), 'the error stays after a read that worked')
})

/** The scrolling element around the conversation: the nearest one with a `ref`. */
function scroller(page) {
  let node = page.textNodes().find(n => n.text === 'entry 40.').parent
  while (node && !node.props.ref) node = node.parent
  assert.ok(node, 'no element with a ref around the conversation')
  return { node, dom: page.dom(node) }
}
const scrollTo = (s, top) => {
  s.dom.scrollTop = top
  s.node.props.onScroll?.({ target: s.dom, currentTarget: s.dom })
}

for (const top of [0, 150]) {
  test(`older messages come in above without a jump: the distance to the end is kept (reader at ${top})`, async () => {
    const t = transcript()
    const { page } = await open({ read: t.read })
    const s = scroller(page)
    scrollTo(s, top)
    const toEnd = s.dom.scrollHeight - s.dom.scrollTop
    const height = s.dom.scrollHeight
    await click(older(page))
    const after = scroller(page).dom
    assert.ok(after.scrollHeight > height, 'nothing came in above')
    assert.equal(after.scrollHeight - after.scrollTop, toEnd)
  })
}

test('an older read that also brings new messages keeps a reader who scrolled up at the same entry', async () => {
  const t = transcript()
  const { page } = await open({ read: t.read })
  /** Where `entry 31.` is on the screen: the texts before it in the box, in the fake's px, minus scrollTop. */
  const onScreen = () => {
    const s = scroller(page)
    const texts = page.textNodes().filter(n => within(s.node, n.parent))
    return texts.findIndex(n => n.text === 'entry 31.') * PX_PER_TEXT - s.dom.scrollTop
  }
  scrollTo(scroller(page), 150)
  const before = onScreen()
  t.add() // entry 41 is there when the older read is answered, and the view has not read it yet
  await click(older(page))
  assert.deepEqual(linesShown(page), range(12, 41))
  assert.equal(onScreen(), before, 'the entry the reader was at moved')
})

for (const [name, first] of [['the older read answers first', 0], ['the read along answers first', 1]]) {
  test(`new messages while an older read is out: nothing lost, nothing twice (${name})`, async () => {
    const t = transcript()
    const { h, page } = await open({ read: t.read })
    t.hold = true
    await click(older(page))
    t.add() // entry 41 arrives after the older read was taken
    await tick(h)
    if (t.held.length > 1) await t.release(first)
    while (t.held.length) await t.release()
    t.hold = false
    t.add()
    await tick(h)
    await tick(h)
    assert.deepEqual(linesShown(page), range(11, 42))
  })
}

// --- runs of tool calls ----------------------------------------------------------------------

const runs = page => buttons(page).filter(b => b.props['aria-expanded'] !== undefined && /\b\d+ steps?\b/.test(page.text(b)))
const theRun = page => {
  assert.equal(runs(page).length, 1, `expected one run row, found ${runs(page).map(r => norm(page.text(r)))}`)
  return runs(page)[0]
}
const callRow = (page, summary) => {
  const row = clickableAround(page, summary)
  assert.ok(row.props['aria-expanded'] !== undefined, `the call "${summary}" has no disclosure of its own`)
  return row
}
const SIX = [A(1, 'before'), ...[1, 2, 3, 4, 5, 6].flatMap(i => [T(1 + i, `t${i}`, `step-summary-${i}`), R(1 + i, `t${i}`, i === 4)]), A(9, 'after')]

test('consecutive calls are one row: "6 steps", "1 failed", closed; no call, input or output shown', async () => {
  const { page } = await open({ read: () => answer(SIX, 9) })
  const run = theRun(page)
  assert.equal(run.props['aria-expanded'], false)
  assert.equal(norm(page.text(run)), '6 steps 1 failed')
  const text = visibleText(page)
  assert.ok(!text.includes('step-summary-1') && !text.includes('input-of-t1') && !text.includes('output-of-t1'))
  assert.ok(text.indexOf('before') < text.indexOf('6 steps') && text.indexOf('6 steps') < text.indexOf('after'))
})

test('opened, each call shows name and summary, and its own disclosure shows input and result', async () => {
  const { page } = await open({ read: () => answer(SIX, 9) })
  await click(theRun(page))
  assert.equal(theRun(page).props['aria-expanded'], true)
  const text = visibleText(page)
  for (let i = 1; i <= 6; i++) assert.ok(text.includes(`step-summary-${i}`))
  assert.equal(count(text, 'Bash'), 6)
  assert.ok(!text.includes('input-of-t2'))
  await click(callRow(page, 'step-summary-2'))
  const opened = visibleText(page)
  assert.ok(opened.includes('input-of-t2') && opened.includes('output-of-t2') && !opened.includes('input-of-t1'))
  await click(theRun(page))
  assert.ok(!visibleText(page).includes('step-summary-2'))
})

test('"1 step" without failures says nothing of failing; a call without a result yet is not a failure', async () => {
  const { page } = await open({ read: () => answer([T(1, 'only', 'the-one')], 1) })
  assert.equal(norm(page.text(theRun(page))), '1 step')
  await click(theRun(page))
  assert.ok(!/fail|error/i.test(visibleText(page, callRow(page, 'the-one'))))
  assert.ok(!/\bfailed\b/i.test(visibleText(page)))
})

test('two failed calls are "2 failed"', async () => {
  const { page } = await open({ read: () => answer([T(1, 'a', 'one'), R(2, 'a', true), T(3, 'b', 'two'), R(4, 'b', true)], 4) })
  assert.equal(norm(page.text(theRun(page))), '2 steps 2 failed')
})

test('text between calls ends a run', async () => {
  const { page } = await open({ read: () => answer([T(1, 'a', 'one'), A(2, 'now the other'), T(3, 'b', 'two'), T(3, 'c', 'three')], 3) })
  assert.deepEqual(runs(page).map(r => norm(page.text(r))), ['1 step', '2 steps'])
})

for (const opened of [true, false]) {
  test(`a run that grows while ${opened ? 'open stays open' : 'closed stays closed'}`, async () => {
    const answers = [answer([A(1, 'go'), T(2, 'a', 'one')], 2), answer([T(3, 'b', 'two'), R(4, 'b', true)], 4)]
    const { h, page } = await open({ read: () => answers.shift() })
    if (opened) await click(theRun(page))
    await tick(h)
    assert.equal(norm(page.text(theRun(page))), '2 steps 1 failed')
    assert.equal(theRun(page).props['aria-expanded'], opened)
    assert.equal(visibleText(page).includes('two'), opened)
  })
}

test('an open run and an open call stay open when the view drops its oldest entries (k133)', async () => {
  const fill = (from, n) => Array.from({ length: n }, (_, i) => A(from + i, `filler ${from + i}.`))
  const first = [...fill(1, 290), T(291, 'a', 'kept-step'), R(292, 'a'), ...fill(293, 8)] // 300 entries
  const answers = [answer(first, 300), answer(fill(301, 5), 305), answer(fill(306, 5), 310)]
  const { h, page } = await open({ read: () => answers.shift() })
  await click(theRun(page))
  await click(callRow(page, 'kept-step'))
  for (let i = 0; i < 2; i++) {
    await tick(h)
    assert.ok(!page.text().includes('filler 1.'), 'nothing was dropped: the test proves nothing')
    assert.equal(theRun(page).props['aria-expanded'], true, 'the run collapsed')
    assert.ok(visibleText(page).includes('input-of-a'), 'the call collapsed')
  }
})

test('an open run stays open when older messages come in above it', async () => {
  const log = [...Array.from({ length: 20 }, (_, i) => A(i + 1, `old ${i + 1}.`)), T(21, 'a', 'kept-step'), A(22, 'end')]
  const { page } = await open({ read: q => answer(log.slice(q.get('messages') === '10' ? -2 : 0), 22, { more: q.get('messages') === '10' }) })
  await click(theRun(page))
  await click(callRow(page, 'kept-step'))
  await click(older(page))
  assert.ok(visibleText(page).includes('old 1.'))
  assert.equal(theRun(page).props['aria-expanded'], true)
  assert.ok(visibleText(page).includes('input-of-a'))
})

test('several entries of one transcript line (same line, same kind, no id) all show, once, without a key clash', async () => {
  const same = [A(5, 'first block'), A(5, 'second block'), T(5, '', 'nameless-one'), T(5, '', 'nameless-two'), A(5, 'third block')]
  const answers = [answer(same, 5), answer([A(6, 'later')], 6)]
  const { h, page } = await open({ read: () => answers.shift() })
  await click(theRun(page))
  await tick(h)
  for (const t of ['first block', 'second block', 'third block', 'nameless-one', 'nameless-two', 'later']) {
    assert.equal(times(page, t), 1, `"${t}" is shown ${times(page, t)} times`)
  }
})

// --- the permission request ------------------------------------------------------------------

const request = over => ({
  id: 'ev-1', request_id: 'req-7', host: 'box1', session: OWN.id, tool_name: 'Bash',
  tool_input: { command: 'git push origin v2.4.0' }, reason: 'pushing a tag publishes the release', ...over
})
const asking = (p, over = {}) => open({ permissions: [p], read: () => answer([U(1, 'go'), A(2, 'last words')], 2), ...over })

test('"Allow this command?", the reason and the command as it is, between the conversation and the input', async () => {
  const { page } = await asking(request())
  assert.ok(headingTexts(page).includes('Allow this command?'), `headings: ${headingTexts(page)}`)
  assert.equal(times(page, 'git push origin v2.4.0'), 1, 'the command is not shown as itself (no "command:" before it)')
  assert.ok(visibleText(page).includes('pushing a tag publishes the release'))
  const all = page.all()
  const at = (pred, what) => {
    const i = all.findIndex(pred)
    assert.ok(i >= 0, `${what} not found`)
    return i
  }
  const last = at(n => n === 'last words', 'the conversation')
  const asked = at(n => n === 'Allow this command?', 'the heading')
  const input = at(n => n === inputs(page).find(i => inputName(page, i) === 'Message to this session'), 'the input')
  assert.ok(last < asked && asked < input, `order: conversation ${last}, request ${asked}, input ${input}`)
  button(page, 'Allow…')
  button(page, 'Deny')
})

test('nothing of a Bash input is hidden: description, timeout and the rest are shown', async () => {
  const input = { command: 'make release', description: 'Build and publish', timeout: 600000, run_in_background: true, dangerouslyDisableSandbox: true }
  const { page } = await asking(request({ tool_input: input }))
  assert.equal(times(page, 'make release'), 1)
  const text = visibleText(page)
  for (const part of ['description', 'Build and publish', 'timeout', '600000', 'run_in_background', 'dangerouslyDisableSandbox', 'true']) {
    assert.ok(text.includes(part), `"${part}" is hidden`)
  }
  await click(button(page, 'Allow…'))
  const dialog = page.elements().find(e => e.type === 'ConfirmDialog' && e.props.open && /allow/i.test(String(e.props.title)))
  for (const part of ['make release', '600000', 'dangerouslyDisableSandbox']) assert.ok(String(dialog.props.description).includes(part), `the dialog hides ${part}`)
})

test('another tool is "Allow <tool>?" with its input', async () => {
  const { page } = await asking(request({ tool_name: 'Write', tool_input: { file_path: '/etc/hosts', content: 'new content' } }))
  assert.ok(headingTexts(page).includes('Allow Write?'), `headings: ${headingTexts(page)}`)
  const text = visibleText(page)
  assert.ok(text.includes('/etc/hosts') && text.includes('new content') && text.includes('file_path'))
})

test('a question is "Claude asks", with "Answer" and no Allow', async () => {
  const { page } = await asking(request({ tool_name: 'AskUserQuestion', tool_input: { questions: [{ question: 'Which one?', options: [{ label: 'left' }] }] } }))
  assert.ok(headingTexts(page).includes('Claude asks'), `headings: ${headingTexts(page)}`)
  assert.ok(visibleText(page).includes('Which one?'))
  button(page, 'Answer')
  assert.deepEqual(findButtons(page, /allow/i), [])
})

test('an open request stays one request, however often the view is refreshed', async () => {
  const { h, page } = await asking(request())
  const blocked = over => overviewOf({ ...OWN, state: 'blocked', status: 'idle', waitingFor: 'permission prompt', ...over })
  for (const data of [blocked(), blocked({ waitingFor: 'input needed' }), blocked(), overviewOf(OWN), blocked()]) {
    frame(h, data)
    await settle()
    await tick(h)
    page.check()
    assert.equal(headingTexts(page).filter(t => t === 'Allow this command?').length, 1)
    assert.equal(findButtons(page, 'Allow…').length, 1)
    assert.equal(inputs(page).filter(i => inputName(page, i) === 'Message to this session').length, 1)
    assert.equal(times(page, 'last words'), 1)
  }
})

test('a followed waiting session refreshed again and again shows its command and one input, once', async () => {
  const s = { ...OWN, tracking: 'followed', state: 'blocked', status: 'idle', waitingFor: 'permission prompt' }
  const { h, page } = await open({ s })
  for (const waitingFor of ['input needed', 'permission prompt', 'input needed']) {
    frame(h, overviewOf({ ...s, waitingFor }))
    await settle()
    page.check()
    assert.equal(findButtons(page, /copy/i).length, 1)
    assert.equal(inputs(page).length, 1)
  }
  assert.deepEqual(findButtons(page, /^(allow…|deny|answer)$/i), [])
})

test('a request with markup in tool name, reason and command is text', async () => {
  const evil = '<img src=x onerror=alert(1)> [x](http://evil.example)'
  const { page } = await asking(request({ tool_name: '<b>T</b>', reason: `why ${evil}`, tool_input: { note: evil } }))
  assert.ok(headingTexts(page).includes('Allow <b>T</b>?'), `headings: ${headingTexts(page)}`)
  assert.ok(visibleText(page).includes(`why ${evil}`))
  assert.ok(!page.elements().some(e => ['a', 'img', 'script', 'iframe'].includes(e.type) || 'dangerouslySetInnerHTML' in e.props))
})

// --- several requests --------------------------------------------------------------------------

const places = page => page.textNodes().map(n => n.text).filter(t => /^\d+ of \d+$/.test(t))

test('several open requests are numbered "1 of 3", "2 of 3", "3 of 3"; another session\'s is not counted', async () => {
  const mine = [1, 2, 3].map(n => request({ request_id: `req-${n}`, tool_input: { command: `cmd ${n}` } }))
  const other = request({ request_id: 'req-9', session: 'ffffffff' })
  const { page } = await open({ permissions: [mine[0], other, mine[1], mine[2]] })
  assert.deepEqual(places(page), ['1 of 3', '2 of 3', '3 of 3'])
  assert.equal(findButtons(page, 'Allow…').length, 3)
})

test('a single open request has no number; after one of two is answered, none is left either', async () => {
  const two = [1, 2].map(n => request({ request_id: `req-${n}`, tool_input: { command: `cmd ${n}` } }))
  const { page, state } = await open({ permissions: two })
  assert.deepEqual(places(page), ['1 of 2', '2 of 2'])
  state.permissions = [two[1]]
  await click(button(page, 'Deny'))
  assert.equal(findButtons(page, 'Allow…').length, 1)
  assert.deepEqual(places(page), [])
})

// --- HTTP errors in the backend's words --------------------------------------------------------

const DETAIL = 'box1: ssh: connect to host box1 port 22: Connection timed out'
const BODY = JSON.stringify({ detail: DETAIL })
// How `ctx.rest` words an HTTP failure at the pin: `<status>: <body>` (electron/api-transport.ts), and on
// Desktop the IPC bridge puts its envelope around it (src/lib/gateway-rpc.ts, app/messaging/relay-link.tsx).
const FORMS = {
  'as the backend client throws it': `502: ${BODY}`,
  'as Desktop\'s IPC bridge hands it over': `Error invoking remote method 'hermes:api': Error: 502: ${BODY}`
}
const failing = message => () => Promise.reject(new Error(message))
const shows = (page, words) => {
  const text = visibleText(page)
  assert.ok(text.includes(words), `"${words}" is not on the page: ${text}`)
  assert.ok(!/502|"detail"|[{}]|invoking remote method/.test(text), `raw error on the page: ${text}`)
}
const theDialog = page => page.elements().find(e => e.type === 'ConfirmDialog' && e.props.open)
const write = async (page, name, value) => {
  inputs(page).find(i => inputName(page, i) === name).props.onChange({ target: { value } })
  await settle()
}
const SURFACES = {
  'the overview': async message => shows((await openPage({ rest: failing(message) })).page, DETAIL),
  'the first read of a conversation': async message => shows((await open({ read: failing(message) })).page, DETAIL),
  'an older read': async message => {
    const { page } = await open({
      read: q => (q.get('messages') === '10' ? answer([U(5, 'newest')], 5, { more: true }) : failing(message)())
    })
    await click(older(page))
    shows(page, DETAIL)
  },
  'Send': async message => {
    const { page } = await open({ post: failing(message) })
    await write(page, 'Message to this session', 'hi')
    await click(button(page, 'Send'))
    shows(page, DETAIL)
  },
  'Deny': async message => {
    const { page } = await open({ permissions: [request()], post: failing(message) })
    await click(button(page, 'Deny'))
    shows(page, DETAIL)
  },
  'the attach command': async message => {
    const s = { ...OWN, tracking: 'followed', state: 'blocked', waitingFor: 'permission prompt' }
    shows((await open({ s, attach: failing(message) })).page, DETAIL)
  },
  'the Allow dialog': async message => {
    const { page } = await open({ permissions: [request()], post: failing(message) })
    await click(button(page, 'Allow…'))
    await assert.rejects(async () => theDialog(page).props.onConfirm(), { message: DETAIL })
  },
  'the Stop dialog': async message => {
    const { page } = await open({ post: failing(message) })
    await click(button(page, 'Stop session'))
    await assert.rejects(async () => theDialog(page).props.onConfirm(), { message: DETAIL })
  }
}

for (const [form, message] of Object.entries(FORMS)) {
  for (const [where, run] of Object.entries(SURFACES)) {
    test(`an HTTP error ${form}: ${where} says the backend's detail only`, () => run(message))
  }
}

for (const message of [
  'ssh to box1 timed out',
  '500: Internal Server Error',
  '422: {"detail":[{"loc":["query","messages"],"msg":"too big"}]}',
  '502: {"error":"no detail here"}',
  '502: {"detail": "cut off'
]) {
  test(`a text that is no JSON detail shows as it is: ${message}`, async () => {
    const { page } = await open({ read: failing(message) })
    assert.equal(times(page, message), 1, visibleText(page))
  })
}

test('markup in an error detail stays text', async () => {
  const evil = '<img src=x onerror=alert(1)> [x](http://evil.example) <script>1</script>'
  const { page } = await open({ read: failing(`502: ${JSON.stringify({ detail: evil })}`) })
  assert.equal(times(page, evil), 1, visibleText(page))
  assert.ok(!page.elements().some(e => ['a', 'img', 'script', 'iframe'].includes(e.type) || 'dangerouslySetInnerHTML' in e.props))
})

// --- staying at the end ------------------------------------------------------------------------

const talk = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => A(from + i, `said ${from + i}.`))
const STEPPED = [...talk(1, 20), T(21, 'a', 'the-step'), R(22, 'a'), A(23, 'last said.')]

function box(page) {
  let node = page.textNodes().find(n => n.text === 'last said.').parent
  while (node && !node.props.ref) node = node.parent
  assert.ok(node, 'no element with a ref around the conversation')
  return { node, dom: page.dom(node) }
}
const endOf = dom => dom.scrollHeight - dom.clientHeight
/** The reader opens the run of steps and the call in it, at the end of the conversation. */
async function openRows(page) {
  await click(theRun(page))
  await click(callRow(page, 'the-step'))
  assert.ok(visibleText(page).includes('input-of-a'))
}

/** Plays ResizeObserver: `resize()` calls back whoever watches, as a change of a watched box's size does. */
async function withResizeObserver(body) {
  const before = globalThis.ResizeObserver
  const watching = new Set()
  globalThis.ResizeObserver = class {
    constructor(callback) {
      this.callback = callback
    }
    observe() {
      watching.add(this)
    }
    unobserve() {
      watching.delete(this)
    }
    disconnect() {
      watching.delete(this)
    }
  }
  try {
    await body({ watching, resize: () => [...watching].forEach(o => o.callback([], o)) })
  } finally {
    globalThis.ResizeObserver = before
  }
}

test('at the end, opening a row leaves the reader where the row is, also when more arrives afterwards', async () => {
  const answers = [answer(STEPPED, 23), answer([A(24, 'arrived later.')], 24)]
  const { h, page } = await open({ read: () => answers.shift() })
  const s = box(page)
  s.dom.scrollTop = endOf(s.dom)
  s.node.props.onScroll?.({ target: s.dom, currentTarget: s.dom })
  const at = s.dom.scrollTop
  await openRows(page)
  assert.equal(s.dom.scrollTop, at, 'opening the row moved the reader')
  await tick(h)
  assert.ok(visibleText(page).includes('arrived later.'))
  assert.equal(s.dom.scrollTop, at, 'the next answer threw the reader away from the opened row')
})

test('at the end, an opened row stays in view when the conversation box changes its size', async () => {
  await withResizeObserver(async ({ resize }) => {
    const { page } = await open({ read: () => answer(STEPPED, 23) })
    const s = box(page)
    s.dom.scrollTop = endOf(s.dom)
    s.node.props.onScroll?.({ target: s.dom, currentTarget: s.dom })
    const at = s.dom.scrollTop
    await openRows(page)
    page.check()
    assert.ok(box(page).dom.scrollHeight - s.dom.clientHeight - at > 8, 'the opened row did not grow the content')
    s.dom.clientHeight -= 100 // a permission request appears below, or the window shrinks
    resize()
    assert.equal(s.dom.scrollTop, at, 'the reader was thrown to the end, away from the opened row')
  })
})

test('a reader at the end stays there when the box gets smaller, and new messages still follow', async () => {
  await withResizeObserver(async ({ watching, resize }) => {
    const answers = [answer(STEPPED, 23), answer([A(24, 'arrived later.')], 24)]
    const { h, page } = await open({ read: () => answers.shift() })
    assert.ok(watching.size >= 1, 'nothing watches the size of the conversation')
    const s = box(page)
    const goTo = top => {
      s.dom.scrollTop = top
      s.node.props.onScroll?.({ target: s.dom, currentTarget: s.dom })
    }
    goTo(500)
    s.dom.clientHeight -= 100
    resize()
    assert.equal(s.dom.scrollTop, 500, 'a reader who scrolled up was moved')
    goTo(endOf(s.dom)) // back at the end, where a browser stops
    s.dom.clientHeight -= 100
    resize()
    assert.ok(s.dom.scrollTop >= endOf(s.dom), `${s.dom.scrollTop} is not at the end ${endOf(s.dom)}`)
    await tick(h)
    assert.ok(s.dom.scrollTop >= endOf(s.dom), `${s.dom.scrollTop} is not at the new end ${endOf(s.dom)}`)
    await click(button(page, 'All sessions'))
    assert.equal(watching.size, 0, 'the closed view is still watched')
  })
})

test('after opening a row, a reader who goes back to the end is followed again', async () => {
  const answers = [answer(STEPPED, 23), answer([A(24, 'arrived later.')], 24)]
  const { h, page } = await open({ read: () => answers.shift() })
  await openRows(page)
  const s = box(page)
  s.dom.scrollTop = endOf(s.dom)
  s.node.props.onScroll?.({ target: s.dom, currentTarget: s.dom })
  await tick(h)
  assert.ok(s.dom.scrollTop >= endOf(s.dom), `${s.dom.scrollTop} is not at the new end ${endOf(s.dom)}`)
})

test('without ResizeObserver the session opens, rows open and new messages follow', async () => {
  const before = globalThis.ResizeObserver
  delete globalThis.ResizeObserver
  try {
    const answers = [answer(STEPPED, 23), answer([A(24, 'arrived later.')], 24)]
    const { h, page } = await open({ read: () => answers.shift() })
    const s = box(page)
    await tick(h)
    page.check()
    assert.ok(s.dom.scrollTop >= endOf(s.dom))
    await openRows(page)
  } finally {
    if (before) globalThis.ResizeObserver = before
  }
})

// --- plan approval -----------------------------------------------------------------------------

const PLAN = 'line1\nline2'
const LONG_PLAN = Array.from({ length: 200 }, (_, i) => `step ${i + 1}: do <b>thing</b> ${i + 1}`).join('\n')
// The reason the watcher stores for a plan (watcher.py, _EXIT_PLAN_MODE_DOUBT): written for the agent, not the user.
const PLAN_DOUBT = "not put to the judge: approving a plan (ExitPlanMode) is the user's consent; the whole plan is in claude_inbox list"
const planRequest = (plan = PLAN) => request({ tool_name: 'ExitPlanMode', reason: PLAN_DOUBT, tool_input: { plan } })

test('a plan approval is "Approve this plan?" and shows the whole plan as text, line breaks kept', async () => {
  for (const plan of [PLAN, LONG_PLAN]) {
    const { page } = await asking(planRequest(plan))
    assert.ok(headingTexts(page).includes('Approve this plan?'), `headings: ${headingTexts(page)}`)
    assert.ok(!visibleText(page).includes('Allow ExitPlanMode'), 'the tool name is still the question')
    const shown = page.textNodes().filter(n => n.text.includes(plan))
    assert.equal(shown.length, 1, 'the plan is not there as one readable text with its line breaks')
    assert.match(shown[0].parent.props.className, /whitespace-pre-wrap/, 'the line breaks of the plan collapse on screen')
    assert.ok(!page.elements().some(e => e.type === 'b' || 'dangerouslySetInnerHTML' in e.props))
    button(page, 'Allow…')
    button(page, 'Deny')
    page.unmount()
  }
})

test('the internal reason of a plan approval is not shown, on the page or in its dialog', async () => {
  const { page } = await asking(planRequest())
  assert.ok(!visibleText(page).includes('not put to the judge'), visibleText(page))
  await click(button(page, 'Allow…'))
  assert.ok(!visibleText(page).includes('not put to the judge'))
  assert.ok(!String(theDialog(page).props.description).includes('not put to the judge'))
})

test('a question does not show an internal "not put to the judge" reason either', async () => {
  const { page } = await asking(request({
    tool_name: 'AskUserQuestion', reason: 'not put to the judge: a question is the user\'s to answer',
    tool_input: { questions: [{ question: 'Which one?', options: [{ label: 'left' }] }] }
  }))
  assert.ok(visibleText(page).includes('Which one?'))
  assert.ok(!visibleText(page).includes('not put to the judge'), visibleText(page))
})

test('a plan is allowed only after "Approve this plan?" asked, which shows the whole plan and says "Allow"', async () => {
  for (const plan of [PLAN, LONG_PLAN]) {
    const { h, page } = await asking(planRequest(plan))
    const posts = () => h.restCalls.filter(c => c.opts?.method === 'POST')
    await click(button(page, 'Allow…'))
    assert.deepEqual(posts(), [], 'posted before the dialog was confirmed')
    assert.equal(theDialog(page).props.title, 'Approve this plan?')
    assert.equal(theDialog(page).props.confirmLabel, 'Allow')
    assert.ok(String(theDialog(page).props.description).includes(plan), String(theDialog(page).props.description))
    await theDialog(page).props.onConfirm()
    assert.deepEqual(posts().map(c => [c.path, c.opts.body]), [['/answer', { request_id: 'req-7', decision: 'allow', confirm: true }]])
    page.unmount()
  }
})

test('Deny of a plan carries the words as typed', async () => {
  const { h, page } = await asking(planRequest())
  await write(page, 'Why not (optional, goes with Deny)', 'do line2 first')
  await click(button(page, 'Deny'))
  const posts = h.restCalls.filter(c => c.opts?.method === 'POST')
  assert.deepEqual(posts.map(c => [c.path, c.opts.body]), [['/answer', { request_id: 'req-7', decision: 'deny', message: 'do line2 first' }]])
})

// --- what is asked scrolls, the answer stays in reach ------------------------------------------
// Decisions of the test writer: "bounded" is a max-height (class or style), "scrolls" is overflow auto or
// scroll, and the name needs a role that carries one (region, group, or a <section>). That it really scrolls
// on screen is not seen here.

const nameOf = (page, e) => {
  if (e.props['aria-label']) return norm(e.props['aria-label'])
  const by = e.props['aria-labelledby']
  const named = by ? page.elements().find(o => o.props.id === by) : null
  return named ? norm(page.text(named)) : ''
}
const scrolls = e => /(^|\s)overflow(-y)?-(auto|scroll)(\s|$)/.test(e.props.className ?? '') ||
  ['auto', 'scroll'].includes(e.props.style?.overflowY ?? e.props.style?.overflow)
const bounded = e => /(^|\s)max-h-(?!none|full)/.test(e.props.className ?? '') || e.props.style?.maxHeight !== undefined

/** The named, keyboard-focusable, bounded scrolling element around `words`. */
function scrollRegionOf(page, words) {
  const found = page.textNodes().find(n => n.text.includes(words))
  assert.ok(found, `the page does not show "${words}"`)
  let node = found.parent
  while (node && !(scrolls(node) && bounded(node))) node = node.parent
  assert.ok(node, `"${words.slice(0, 40)}" is not inside a bounded scrolling element`)
  assert.equal(Number(node.props.tabIndex), 0, 'the scrolling part cannot be reached with the keyboard')
  assert.ok(node.type === 'section' || ['region', 'group'].includes(node.props.role), `<${node.type}> without a role cannot carry a name`)
  assert.ok(nameOf(page, node), 'the scrolling part has no accessible name')
  return node
}
const outside = (page, region, names) => {
  for (const name of names) assert.ok(!within(region, button(page, name)), `"${name}" scrolls away with the content`)
}

test('a long plan scrolls in a named, focusable, bounded region; "Allow…" and "Deny" are outside it', async () => {
  const { page } = await asking(planRequest(LONG_PLAN))
  outside(page, scrollRegionOf(page, LONG_PLAN), ['Allow…', 'Deny'])
})

test('reason and input of another request scroll in such a region too; "Allow…" and "Deny" are outside it', async () => {
  const command = Array.from({ length: 80 }, (_, i) => `echo ${i}`).join('\n')
  const { page } = await asking(request({ tool_input: { command, description: 'say numbers' } }))
  const region = scrollRegionOf(page, command)
  for (const words of ['pushing a tag publishes the release', 'say numbers']) {
    assert.ok(page.textNodes().some(n => n.text.includes(words) && within(region, n.parent)), `"${words}" is outside the scrolling part`)
  }
  outside(page, region, ['Allow…', 'Deny'])
})

// --- answers that repeat -----------------------------------------------------------------------

const BEFORE = [U(1, 'go on'), A(2, 'on it'), T(3, 'a', 'step-a'), T(3, 'b', 'step-b'), R(4, 'a'), R(5, 'b', true), A(6, 'done now')]

test('an answer that repeats entries already shown does not show them or count their steps twice', async () => {
  const answers = [answer(BEFORE, 6), answer([...BEFORE, A(7, 'and more')], 7), answer(BEFORE.slice(2), 7)]
  const { h, page } = await open({ read: () => answers.shift() })
  await tick(h)
  await tick(h)
  assert.equal(answers.length, 0, 'not every answer was read: the test proves nothing')
  for (const words of ['go on', 'on it', 'done now', 'and more']) assert.equal(times(page, words), 1, `"${words}" shown ${times(page, words)} times`)
  assert.equal(norm(page.text(theRun(page))), '2 steps 1 failed')
})

test('the same words said again on another line, or twice on one line, are shown each time', async () => {
  const answers = [
    answer([U(1, 'again'), A(2, 'ok.'), U(3, 'again'), A(4, 'ok.')], 4),
    answer([A(4, 'ok.'), U(5, 'again'), A(6, 'ok.'), A(7, 'twice'), A(7, 'twice')], 7)
  ]
  const { h, page } = await open({ read: () => answers.shift() })
  assert.deepEqual([times(page, 'again'), times(page, 'ok.')], [2, 2])
  await tick(h)
  assert.deepEqual([times(page, 'again'), times(page, 'ok.'), times(page, 'twice')], [3, 3, 2])
})

// --- an input that reaches the page cut ---------------------------------------------------------
// The backend sends an input over its limit as `{"truncated": "<its beginning>"}` (judge.py, _bounded_input).

const CUT = 'This input is cut: the rest is not shown here. Allow approves all of it.'
const KEPT = '{"command": "echo the beginning of a very long command'

/** The text of the open dialog's description, a string or elements (without hooks). */
function dialogDescription(page) {
  const read = n => {
    if (n === null || n === undefined || typeof n === 'boolean') return ''
    if (Array.isArray(n)) return n.map(read).join('')
    if (!n.$el) return String(n)
    return read(typeof n.type === 'function' ? n.type(n.props) : n.props.children)
  }
  return read(theDialog(page).props.description)
}

for (const tool of ['Bash', 'Write']) {
  test(`a cut ${tool} input: the box and the Allow dialog say "${CUT}" and show what was kept`, async () => {
    const { page } = await asking(request({ tool_name: tool, tool_input: { truncated: KEPT } }))
    const box = visibleText(page)
    assert.equal(count(box, CUT), 1, `the box does not say that the input is cut: ${box}`)
    assert.ok(box.includes(KEPT), `the kept text is not shown: ${box}`)
    await click(button(page, 'Allow…'))
    const description = dialogDescription(page)
    assert.ok(description.includes(CUT), `the dialog does not say that the input is cut: ${description}`)
    assert.ok(description.includes(KEPT), `the dialog does not show the kept text: ${description}`)
  })
}

for (const [name, tool_input] of [
  ['a whole input', { command: 'git push origin v2.4.0' }],
  ['a field "truncated" beside others', { command: 'head -c 10 log', truncated: 'yes' }],
  ['a field "truncated" that is no string', { truncated: true }]
]) {
  test(`${name}: nothing says the input is cut`, async () => {
    const { page } = await asking(request({ tool_input }))
    assert.ok(!visibleText(page).includes('input is cut'), visibleText(page))
    await click(button(page, 'Allow…'))
    assert.ok(!dialogDescription(page).includes('input is cut'), dialogDescription(page))
  })
}

// A plan over the event's limit is stored cut, with the flag `plan_cut` (watcher.py, _plan_input; k94).
const PLAN_START = '# Plan\n1. move the files\n[cut here: PLANMARK]'

for (const cut of [true, false]) {
  const name = cut ? `a cut plan: the box and the Allow dialog say "${CUT}"` : 'a whole plan: nothing says the input is cut'
  test(`${name}, and plan_cut is not listed`, async () => {
    const tool_input = { plan: PLAN_START, planFilePath: 'plans/p.md', ...(cut ? { plan_cut: true } : {}) }
    const { page } = await asking(request({ tool_name: 'ExitPlanMode', tool_input }))
    const box = visibleText(page)
    await click(button(page, 'Allow…'))
    const description = dialogDescription(page)
    for (const [where, said] of [['box', box], ['dialog', description]]) {
      assert.ok(said.includes('PLANMARK'), `the ${where} does not show the plan: ${said}`)
      assert.equal(count(said, CUT), cut ? 1 : 0, `the ${where}: ${said}`)
      if (!cut) assert.ok(!said.includes('input is cut'), `the ${where}: ${said}`)
      assert.ok(!said.includes('plan_cut'), `the ${where} lists plan_cut as a field: ${said}`)
    }
  })
}

// --- blocked, and nothing says why --------------------------------------------------------------

const UNSAID = 'It is blocked and does not say why. Its own terminal shows more. Open it there:'

for (const tracking of ['followed', 'foreign']) {
  test(`a ${tracking} session blocked without status and waitingFor: its terminal box says so`, async () => {
    const { page } = await open({ s: { ...OWN, tracking, state: 'blocked', status: null, waitingFor: null } })
    const text = visibleText(page)
    assert.ok(text.includes(UNSAID), text)
    assert.ok(!text.includes('It waits for'), `the box still names something it waits for: ${text}`)
    assert.ok(text.includes('Waiting'), 'the header does not say "Waiting"')
    assert.equal(times(page, 'ssh -t box1 -- claude attach x'), 1)
    button(page, 'Copy')
  })
}

// --- an answer the backend did not take ---------------------------------------------------------
// /answer resolves (HTTP 200) with a status other than "ok" when nothing was answered. For "not_pending" the
// page always says "This request is no longer waiting.": the answer's `note` is written for the model. Any other status shows the answer's `error`, else its `note`, else that sentence.

const GONE = 'This request is no longer waiting.'
const NOTE = 'The request no longer waits (answered, or the permission hook gave up after at most 600 s).'
const UNTAKEN = [
  ['not_pending with a note', { status: 'not_pending', id: 'ev-1', note: NOTE }, GONE],
  ['not_pending with an error and a note', { status: 'not_pending', error: 'request gone', note: NOTE }, GONE],
  ['not_pending without a text', { status: 'not_pending', id: 'ev-1' }, GONE],
  ['another status with an error and a note', { status: 'rejected', error: 'This session is not followed any more.', note: NOTE }, 'This session is not followed any more.'],
  ['another status with a note only', { status: 'queued', note: 'The answer is queued.' }, 'The answer is queued.'],
  ['another status without a text', { status: 'queued' }, GONE]
]
const permissionReads = h => h.restCalls.filter(c => c.path === '/permissions').length

/** One open request; the post answers `result`, and from then on the list is empty. */
async function answering(result, p = request()) {
  let out
  out = await asking(p, {
    post: () => {
      out.state.permissions = []
      return result
    }
  })
  return out
}

for (const [name, result, words] of UNTAKEN) {
  test(`Deny answered with ${name}: the page says so, still after the list was read again`, async () => {
    const { h, page } = await answering(result)
    const before = permissionReads(h)
    await click(button(page, 'Deny'))
    assert.ok(permissionReads(h) > before, 'the list was not read again')
    assert.deepEqual(findButtons(page, 'Deny'), [], 'the request that is gone is still offered')
    assert.equal(times(page, words), 1, visibleText(page))
    if (result.status === 'not_pending') assert.ok(!visibleText(page).includes(NOTE), visibleText(page))
  })

  test(`Allow answered with ${name}: the dialog stays with it as its error, the list is read again`, async () => {
    const { h, page } = await answering(result)
    const before = permissionReads(h)
    await click(button(page, 'Allow…'))
    // The pin's ConfirmDialog shows what `onConfirm` rejects with and stays open; a resolve closes it as done.
    await assert.rejects(async () => theDialog(page).props.onConfirm(), { message: words })
    await settle()
    assert.ok(permissionReads(h) > before, 'the list was not read again')
    assert.ok(theDialog(page), 'the dialog is gone, and its error with it')
  })
}

test('an answer to a question that is not pending any more is said too', async () => {
  const question = request({ tool_name: 'AskUserQuestion', tool_input: { questions: [{ question: 'Which one?', options: [] }] } })
  const { page } = await answering({ status: 'not_pending', note: NOTE }, question)
  await write(page, 'Your answer', 'the left one')
  await click(button(page, 'Answer'))
  assert.equal(times(page, GONE), 1, visibleText(page))
  assert.ok(!visibleText(page).includes(NOTE), visibleText(page))
})

test('an answer with status "ok" says nothing of that', async () => {
  const { page } = await answering({ status: 'ok' })
  await click(button(page, 'Deny'))
  assert.ok(!visibleText(page).includes(GONE), visibleText(page))
})

// --- a read of the requests that failed ---------------------------------------------------------

for (const [name, later] of [['no request', []], ['a request', [request()]]]) {
  test(`the error of a failed /permissions read goes once a later read brings ${name}`, async () => {
    let fail = true
    const { h, page } = await open({
      permissions: () => {
        if (fail) throw new Error('ssh to box1 timed out')
        return later
      }
    })
    assert.equal(times(page, 'ssh to box1 timed out'), 1, visibleText(page))
    fail = false
    const before = permissionReads(h)
    frame(h, overviewOf({ ...OWN, state: 'blocked', status: 'idle', waitingFor: 'permission prompt' }))
    await settle()
    assert.ok(permissionReads(h) > before, 'the list was not read again: the test proves nothing')
    assert.equal(findButtons(page, 'Allow…').length, later.length)
    assert.ok(!visibleText(page).includes('timed out'), 'the error stays after a read that worked')
  })
}

// --- keys inside the Allow dialog ---------------------------------------------------------------
// The pin's ConfirmDialog confirms on an Enter or Space keydown that bubbles up to it from anywhere inside
// its content. Something in the description that can hold the focus (to be scrolled or read with the keys)
// must keep those two keys to itself, and leave their default alone (Space scrolls).

const KEYS = [['Enter', 'Enter'], ['Space', ' ']]
const dialogContent = page => page.elements().find(e => e.props['data-slot'] === 'dialog-content')
const inDescription = page => page.elements().filter(e => {
  for (let n = e.parent; n; n = n.parent) if (n.props['data-slot'] === 'dialog-description') return true
  return false
})
const FOCUSABLE = ['a', 'button', 'Button', 'input', 'Input', 'textarea', 'Textarea', 'select', 'summary']
const focusable = page => inDescription(page).filter(e => e.props.tabIndex !== undefined || FOCUSABLE.includes(e.type))
const allowDialog = async p => {
  const out = await asking(p)
  await click(button(out.page, 'Allow…'))
  assert.ok(dialogContent(out.page), 'no open dialog')
  return out
}
const posted = h => h.restCalls.filter(c => c.opts?.method === 'POST')

for (const [name, p] of [
  ['a cut Bash input', request({ tool_input: { truncated: KEPT } })],
  ['a cut Write input', request({ tool_name: 'Write', tool_input: { truncated: KEPT } })]
]) {
  for (const [keyName, key] of KEYS) {
    test(`${name}: ${keyName} on the scroll area in the Allow dialog posts nothing and keeps its default`, async () => {
      const { h, page } = await allowDialog(p)
      const area = focusable(page).find(e => norm(page.text(e)).includes(KEPT))
      assert.ok(area, 'the kept text is not in a focusable area of the dialog')
      const event = await press(area, key)
      assert.deepEqual(posted(h), [], `${keyName} in the text allowed the request`)
      assert.equal(event.defaultPrevented, false, `${keyName} cannot do its own work in the text`)
      page.unmount()
    })
  }
}

for (const [name, p] of [
  ['a command', request()],
  ['a cut input', request({ tool_input: { truncated: KEPT } })],
  ['a long plan', planRequest(LONG_PLAN)]
]) {
  test(`Allow dialog of ${name}: Enter and Space on anything focusable in its description post nothing`, async () => {
    const { h, page } = await allowDialog(p)
    for (let i = 0; i < focusable(page).length; i++) {
      for (const [keyName, key] of KEYS) {
        const event = await press(focusable(page)[i], key)
        const where = `<${focusable(page)[i]?.type}> ${keyName}`
        assert.deepEqual(posted(h), [], `${where} allowed the request`)
        assert.equal(event.defaultPrevented, false, `${where}: its default is prevented`)
      }
    }
    page.unmount()
  })
}

for (const [keyName, key] of KEYS) {
  test(`${keyName} on the Allow dialog itself (where its Allow button holds the focus) posts once`, async () => {
    const held = deferred()
    const { h, page } = await asking(request({ tool_input: { truncated: KEPT } }), { post: () => held.promise })
    await click(button(page, 'Allow…'))
    await press(dialogContent(page), key)
    await press(dialogContent(page), key)
    held.resolve({ status: 'ok' })
    await settle()
    if (dialogContent(page)) await press(dialogContent(page), key)
    assert.deepEqual(posted(h).map(c => [c.path, c.opts.body]), [['/answer', { request_id: 'req-7', decision: 'allow', confirm: true }]])
    page.unmount()
  })
}

// --- the terminal box says what the tile says ---------------------------------------------------

for (const tracking of ['followed', 'foreign']) {
  for (const status of ['busy', 'waiting']) {
    test(`a ${tracking} session blocked, status ${status}, no waitingFor: no "It waits for an answer"`, async () => {
      const { page } = await open({ s: { ...OWN, tracking, state: 'blocked', status, waitingFor: null } })
      const text = visibleText(page)
      assert.ok(!text.includes('Has a question'), 'the header calls it a question: the case is not the one meant')
      assert.ok(!text.includes('It waits for'), text)
      assert.ok(text.includes(UNSAID), text)
    })
  }
  for (const [name, over] of [['idle and no waitingFor', { status: 'idle', waitingFor: null }], ['waitingFor "input needed"', { status: 'waiting', waitingFor: 'input needed' }]]) {
    test(`a ${tracking} session with ${name} is a question: "It waits for an answer"`, async () => {
      const { page } = await open({ s: { ...OWN, tracking, state: 'blocked', ...over } })
      const text = visibleText(page)
      assert.ok(text.includes('Has a question'), text)
      assert.ok(text.includes('It waits for an answer. Only its own terminal can give that; open it there:'), text)
    })
  }
}
