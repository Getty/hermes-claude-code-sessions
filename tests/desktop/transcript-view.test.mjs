// Open a session on the page and read along (card k108, docs/architecture.md 6.9 "Mitlesen", docs/hermes-
// interfaces.md 8f). Run: node --test tests/desktop/*.test.mjs (Node >= 24; the pin's Hermes is read from
// .dev/hermes-agent, `make dev-env`). The page is loaded and mounted as in plugin.test.mjs (harness.mjs,
// fake-react.mjs). Not exercised: Electron, a real React, the real UI kit, the Webapp, Windows.
//
// Decisions of the test writer (not of the maintainer); the worker takes these:
// - A session tile is clickable: the element with an `onClick` function that is the nearest one around the
//   session's name text, and it holds no other session's name. The click opens the conversation in the page
//   itself (no `ctx.navigate`, no second route: routes are one segment without params, 8f.6). The
//   overview's own socket stays open while the conversation is shown (its frames drive the read-along).
// - The conversation view has a back control: an element with an `onClick` whose text is "All sessions". It
//   returns to the overview (every host group and session row again) and ends all reading.
// - The request is `ctx.rest('/transcript?host=<host>&session=<id>')` with both values percent-encoded,
//   `host` = the host row's `host`, `session` = the session's short `id`; later ones add `after=<mark>`,
//   the `mark` of the last good answer. The answer is
//   `{status:'ok', host, session, entries, mark, reset, omitted}`, the entries of card k131 (kinds `user`,
//   `assistant`, `command`, `bash`, `peer`, `tool`, `result`, `notice`; fields in
//   tests/unit/test_transcript_messages.py); entries are appended in order, and a `reset: true` answer
//   replaces what is shown.
// - Entries are text children only, whatever the kind (no markup, no markdown, no link, no image, no
//   innerHTML); user, assistant, notice, peer text and a command's or bash's output are shown as they are.
//   A `command` shows `<name> <args>` (name carries its slash) and its output; a `bash` its command and
//   output; a `peer` "from <from>" and its text.
// - (k131) A `tool` is a row collapsed by default: its name and `summary` are shown, its `input` and its
//   `result` are not in the page. The row is the nearest element with an `onClick` around the summary; a
//   click shows the input and the paired result's text (paired by `result.toolUseId` = `tool.id`, also when
//   the result came in a later read), a second click hides them again. The row shows an error mark
//   (text matching /error/i) when the paired result has `isError`, collapsed too, and none otherwise. A
//   `result` is no row of its own; one whose tool was never shown (call left out) is not shown at all.
// - (k142) `omitted: true` with `more: false` (the cap) in a first or `reset` answer says "Older messages are
//   only in Claude Code itself."; it stays while the conversation grows and goes with a reset answer that has
//   none. "Show older messages" (`more: true`) and `messages=` are in session-view.test.mjs.
// - (k142) Tool calls sit in a run row ("n steps"), closed: `openRun` opens it before a test reads a call.
// - (k131) The conversation starts at the bottom: the scrolling element is the nearest element with a `ref`
//   around the conversation's text (tests/desktop/fake-react.mjs gives it a stand-in DOM element, see
//   `page.dom`). After an answer is shown `scrollTop` is at the end (scrollHeight - clientHeight or more); an
//   answer that appends keeps it at the end only if the reader was at the end (within 8 px) before, and
//   leaves `scrollTop` alone when the reader had scrolled up (the page's `onScroll` is what tells it, if it
//   has one; the test calls it after every scroll of its own).
// - Asking: once when opened (no `after`); every 5 s through `ctx.setInterval` while the session's overview
//   state is `working`; once at once when an overview frame shows that session changed (any field but
//   `ageS`; the backend repeats the same frame every 10 s, which is no change), also when it stopped
//   working (the last read), and then never again until the next change. One question at a time: while an
//   answer is pending no second one goes out. A failed or malformed answer changes nothing shown (an error
//   text is shown for a failed one) and the next question still uses the last good mark.
// - (k131 review round, decisions [Vorschlag, k128] of the main agent) A `reset: true` answer puts the reader back
//   at the end, also one who had scrolled up (the content was replaced; the old position means nothing). The
//   page keeps a bounded tail while reading along: at most `KEEP_ENTRIES = 300` entries in the view; when it
//   drops older ones (entries of the answers that came first) it shows the omitted note (text matching
//   /older/i), also when the backend said `omitted: false`. Up to 300 entries nothing is dropped and no note
//   is shown. The test writer counts entries by their unique text; a tool row and its result count as one.
// - Nothing is read before a session is opened, and nothing after the view is closed (back) or the page is
//   unmounted; the view's timers are cleared then.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { loadPlugin, makeCtx, pinConstant, settle } from './harness.mjs'
import { mount } from './fake-react.mjs'

const ROUTES_AREA = pinConstant('ROUTES_AREA')

const session = over => ({
  id: '3f9a1c20', name: 'hermes-alpha-1a2b', host: 'box1', folder: '/srv/dev/alpha', entry: 'alpha', state: 'working',
  status: 'busy', waitingFor: null, startedAt: 1796700000000, ageS: 125, tracking: 'own',
  sessionId: '0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90', kind: 'claude', ...over
})
const S1 = session({})
const S2 = session({
  id: 'c07be455', name: 'Review the open cards', folder: '/srv/dev/beta', entry: 'beta', state: 'blocked', status: 'idle',
  waitingFor: 'permission prompt', ageS: 45, tracking: 'followed', sessionId: '7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26'
})
const S3 = session({
  id: '9d42e8a1', name: 'Lab cleanup', host: 'box3', folder: '/srv/lab', entry: null, state: 'done', status: 'idle',
  ageS: 3725, tracking: 'foreign', sessionId: 'a4c85f07-d319-4b6e-8120-3fe7b9d6c452'
})
const overviewOf = (...sessions) => {
  const hosts = []
  for (const s of sessions) {
    let row = hosts.find(h => h.host === s.host)
    if (!row) hosts.push((row = { host: s.host, reachable: true, error: null, lastGoodAt: 1796700125000, sessions: [] }))
    row.sessions.push(s)
  }
  return { status: 'ok', generatedAt: 1796700125000, hosts }
}
const OVERVIEW = overviewOf(S1, S2, S3)

const U1 = { line: 2, kind: 'user', text: 'Fix the build in the lockfile' }
const A1 = { line: 3, kind: 'assistant', text: 'I will look at the lockfile.' }
const T1 = { line: 4, kind: 'tool', id: 't1', name: 'Bash', summary: 'Run the build', input: '{"command":"make build"}' }
const A2 = { line: 6, kind: 'assistant', text: 'It was a stale lock.' }
const FIRST = [U1, A1, T1, A2]
const U2 = { line: 8, kind: 'user', text: 'and the tests?' }
const A3 = { line: 9, kind: 'assistant', text: 'All green now.' }
const A4 = { line: 12, kind: 'assistant', text: 'Pushed nothing, as asked.' }

const answer = (entries, mark, over = {}) => ({ status: 'ok', host: 'box1', session: '3f9a1c20', entries, mark, reset: false, ...over })
const query = path => new URL(path, 'http://page.test').searchParams

async function boot({ transcript = () => answer(FIRST, 7) } = {}) {
  const loaded = await loadPlugin()
  const h = makeCtx()
  h.restHandler = async path => {
    if (path === '/overview') return OVERVIEW
    if (path.startsWith('/transcript')) return transcript(query(path), path)
    if (path === '/permissions') return { status: 'ok', permissions: [] } // k109: an own session's view asks for its open requests
    throw new Error(`unexpected ctx.rest(${path})`)
  }
  loaded.plugin.register(h.ctx)
  return { ...loaded, h }
}

/** The page, mounted, with the overview shown (one frame). */
async function start(opts) {
  const { h } = await boot(opts)
  const route = h.contributions.find(c => c.area === ROUTES_AREA)
  const page = mount(route.render())
  await settle()
  frame(h, OVERVIEW)
  await settle()
  return { h, page }
}

function frame(h, data) {
  const open = h.activeSockets.filter(s => s.path === '/events')
  assert.ok(open.length >= 1, 'no open /events socket to send the frame to')
  for (const s of open) s.send(data)
}

const reads = h => h.restCalls.filter(c => c.path.startsWith('/transcript'))
const afters = h => reads(h).map(c => query(c.path).get('after'))

/** The nearest element with an onClick around the text, which must not hold the text of `others`. */
function clickableAround(page, label, others = []) {
  const named = page.textNodes().find(n => n.text.includes(label))
  assert.ok(named, `the page does not show "${label}"`)
  let node = named.parent
  while (node && typeof node.props.onClick !== 'function') node = node.parent
  assert.ok(node, `"${label}" is not inside a clickable element`)
  const inside = page.text(node)
  for (const other of others) assert.ok(!inside.includes(other), `the clickable around "${label}" also holds "${other}"`)
  return node
}

async function click(node) {
  node.props.onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: {}, target: {}, button: 0 })
  await settle()
}

const openSession = async (page, s, others = [S2.name, S3.name]) =>
  click(clickableAround(page, s.name, others.filter(n => n !== s.name)))

async function backControl(page) {
  const found = page.elements().find(e => typeof e.props.onClick === 'function' && /All sessions/.test(page.text(e)))
  assert.ok(found, 'no back control (a clickable element whose text says "All sessions")')
  return found
}

/** Opens the one row of a run of tool calls. */
async function openRun(page) {
  const rows = page.elements().filter(e => typeof e.props.onClick === 'function' && /\b\d+ steps?\b/.test(page.text(e)))
  assert.equal(rows.length, 1, `expected one run row, found ${rows.length}`)
  await click(rows[0])
}

/** No element that could carry markup, a link or an image, and no prop that sets HTML. */
function assertNoMarkup(page) {
  const forbiddenTypes = new Set(['img', 'a', 'iframe', 'script', 'object', 'embed', 'MessageTextContent', 'SandboxedFrame'])
  for (const el of page.elements()) {
    assert.ok(!forbiddenTypes.has(el.type), `the page renders a ${el.type}`)
    for (const [key, value] of Object.entries(el.props)) {
      assert.ok(!['dangerouslySetInnerHTML', 'innerHTML', 'srcDoc'].includes(key), `${el.type} has ${key}`)
      if (typeof value === 'string' && /^(href|src|to|url|action)$/i.test(key)) {
        assert.ok(!/evil\.example|onerror/.test(value), `${el.type} ${key}=${value}`)
      }
    }
  }
}

const deferred = () => {
  let resolve, reject
  const promise = new Promise((a, b) => ((resolve = a), (reject = b)))
  return { promise, resolve, reject }
}

// --- nothing before a click ----------------------------------------------------------------

test('without a click nothing of any session is read, however long the page is open', async () => {
  const { h, page } = await start()
  h.clock.advance(120000)
  await settle()
  frame(h, OVERVIEW)
  await settle()
  page.check()
  assert.equal(reads(h).length, 0)
})

// --- opening -------------------------------------------------------------------------------

test('clicking a session opens its conversation in the page: one read, no navigation, the text shown in order', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  page.check()
  assert.equal(reads(h).length, 1)
  const q = query(reads(h)[0].path)
  assert.equal(new URL(reads(h)[0].path, 'http://page.test').pathname, '/transcript')
  assert.equal(q.get('host'), 'box1')
  assert.equal(q.get('session'), '3f9a1c20')
  assert.equal(q.has('after'), false, 'the first read has no mark')
  assert.deepEqual(h.navigations, [], 'the conversation is a view in the page, not another route')
  assert.deepEqual(h.contributions.filter(c => c.area === ROUTES_AREA).length, 1)
  const text = page.text()
  const at = s => text.indexOf(s)
  for (const s of [U1.text, A1.text, '1 step', A2.text]) assert.ok(at(s) >= 0, `${s} is not shown`)
  assert.ok(at(U1.text) < at(A1.text) && at(A1.text) < at('1 step') && at('1 step') < at(A2.text), 'in file order')
  assert.ok(text.includes(S1.name), 'the view says which session it is')
})

test('the overview socket stays open while a conversation is shown: its frames are the read-along trigger', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  assert.ok(h.activeSockets.some(s => s.path === '/events'))
})

test('host and session go into the query percent-encoded, whatever their characters', async () => {
  const nasty = session({ id: 'a b&after=9#x', host: 'box&session=evil', name: 'Nasty one' })
  const { h, page } = await start()
  frame(h, overviewOf(nasty))
  await settle()
  await openSession(page, nasty, [])
  assert.equal(reads(h).length, 1)
  const path = reads(h)[0].path
  const q = query(path)
  assert.deepEqual(q.getAll('host'), ['box&session=evil'])
  assert.deepEqual(q.getAll('session'), ['a b&after=9#x'])
  assert.equal(q.has('after'), false)
  assert.ok(!path.includes('#') && !path.includes(' '), `raw characters in ${path}`)
})

test('a conversation with no entries yet opens without trouble', async () => {
  const { h, page } = await start({ transcript: () => answer([], 0) })
  await openSession(page, S1)
  page.check()
  assert.equal(reads(h).length, 1)
  assert.ok(page.text().includes(S1.name))
})

// --- session text is text ------------------------------------------------------------------

test('what the session said ends up as text children: no markup, no markdown, no link, no image', async () => {
  const nasty = [
    { line: 1, kind: 'user', text: '<img src=x onerror=alert(1)>' },
    { line: 2, kind: 'assistant', text: '[click](http://evil.example/x) ![i](http://evil.example/p.png) **bold** <script>alert(2)</script>' },
    { line: 3, kind: 'tool', id: 'x1', name: '<b>Bash</b> [x](http://evil.example)', summary: '', input: '' }
  ]
  const { h, page } = await start({ transcript: () => answer(nasty, 3) })
  await openSession(page, S1)
  await openRun(page)
  page.check()
  const texts = page.textNodes().map(n => n.text)
  for (const e of nasty) {
    const literal = e.text ?? e.name
    assert.ok(texts.some(t => t.includes(literal)), `${literal} is not shown as a text child`)
  }
  assertNoMarkup(page)
})

// --- reading on ----------------------------------------------------------------------------

test('while the session works the page asks every 5 s, from the mark, and appends what came', async () => {
  const answers = [answer(FIRST, 7), answer([U2, A3], 9), answer([A4], 12)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  assert.deepEqual(afters(h), [null])
  h.clock.advance(4999)
  await settle()
  assert.equal(reads(h).length, 1, 'not before 5 s')
  h.clock.advance(1)
  await settle()
  assert.deepEqual(afters(h), [null, '7'])
  h.clock.advance(5000)
  await settle()
  assert.deepEqual(afters(h), [null, '7', '9'])
  page.check()
  const text = page.text()
  const order = [U1.text, A1.text, A2.text, U2.text, A3.text, A4.text].map(s => text.indexOf(s))
  assert.ok(order.every(i => i >= 0), `something is missing: ${order}`)
  assert.deepEqual(order, [...order].sort((a, b) => a - b), 'old entries stay, new ones come after them')
})

test('only one question is out at a time: a slow answer is waited for', async () => {
  const slow = deferred()
  const answers = [answer(FIRST, 7), slow.promise, answer([A4], 12)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  h.clock.advance(5000)
  await settle()
  assert.equal(reads(h).length, 2)
  h.clock.advance(30000) // the second answer is still pending
  await settle()
  assert.equal(reads(h).length, 2, 'a question was sent on top of the one still pending')
  slow.resolve(answer([U2, A3], 9))
  await settle()
  h.clock.advance(5000)
  await settle()
  assert.deepEqual(afters(h), [null, '7', '9'])
  page.check()
})

test('a frame that repeats the overview without a change reads nothing; a change in that session reads at once', async () => {
  const { h, page } = await start({ transcript: () => answer([A4], 12) })
  await openSession(page, S1)
  const n = reads(h).length
  const aged = overviewOf({ ...S1, ageS: S1.ageS + 10 }, S2, S3)
  aged.generatedAt += 10000
  for (let i = 0; i < 3; i++) {
    frame(h, aged)
    await settle()
  }
  assert.equal(reads(h).length, n, 'ageS and generatedAt moving on are no change')
  frame(h, overviewOf({ ...S1, status: 'idle' }, S2, S3))
  await settle()
  assert.equal(reads(h).length, n + 1, 'a change shown by a frame asks once, without waiting for the 5 s')
  assert.equal(afters(h).at(-1), '12')
  h.clock.advance(5000)
  await settle()
  assert.equal(reads(h).length, n + 2, 'the session still works: the 5 s go on')
  page.check()
})

test('a change of another session asks nothing', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  const n = reads(h).length
  frame(h, overviewOf(S1, { ...S2, waitingFor: 'input needed' }, S3))
  await settle()
  assert.equal(reads(h).length, n)
})

test('when the session stops working one last read follows the frame and then the 5 s are over', async () => {
  const { h, page } = await start({ transcript: () => answer([A4], 12) })
  await openSession(page, S1)
  const n = reads(h).length
  frame(h, overviewOf({ ...S1, state: 'done', status: 'idle' }, S2, S3))
  await settle()
  assert.equal(reads(h).length, n + 1, 'the last read')
  h.clock.advance(60000)
  await settle()
  assert.equal(reads(h).length, n + 1, 'no 5 s reading of a session that is not working')
  page.check()
})

test('a session that is not working is read once on opening and again only when a frame shows a change', async () => {
  const { h, page } = await start()
  await openSession(page, S3, [S1.name, S2.name])
  assert.equal(reads(h).length, 1)
  assert.equal(query(reads(h)[0].path).get('host'), 'box3')
  assert.equal(query(reads(h)[0].path).get('session'), '9d42e8a1')
  h.clock.advance(60000)
  await settle()
  assert.equal(reads(h).length, 1)
  frame(h, overviewOf(S1, S2, { ...S3, state: 'working', status: 'busy' }))
  await settle()
  assert.equal(reads(h).length, 2)
  h.clock.advance(5000)
  await settle()
  assert.equal(reads(h).length, 3, 'it works again: the 5 s are back')
  page.check()
})

test('a session that left the overview is not read on the 5 s any more', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  frame(h, overviewOf(S2, S3))
  await settle()
  page.check()
  const n = reads(h).length
  assert.ok(n <= 2, 'at most one last read')
  h.clock.advance(60000)
  await settle()
  assert.equal(reads(h).length, n)
})

// --- reset, errors, junk -------------------------------------------------------------------

test('a reset answer replaces what is shown and the next question uses its mark', async () => {
  const fresh = [{ line: 1, kind: 'user', text: 'a new conversation in the same file' }]
  const answers = [answer(FIRST, 7), answer(fresh, 3, { reset: true }), answer([A4], 4)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  h.clock.advance(5000)
  await settle()
  page.check()
  const text = page.text()
  assert.ok(text.includes(fresh[0].text))
  for (const old of [U1.text, A1.text, A2.text]) assert.ok(!text.includes(old), `${old} is still shown after a reset`)
  h.clock.advance(5000)
  await settle()
  assert.deepEqual(afters(h), [null, '7', '3'])
})

test('a failed question shows its error, keeps what is shown, and the next one asks again from the last good mark', async () => {
  let n = 0
  const { h, page } = await start({
    transcript: () => {
      n += 1
      if (n === 2) throw new Error('ssh to box1 failed: unreachable')
      return n === 1 ? answer(FIRST, 7) : answer([U2], 9)
    }
  })
  await openSession(page, S1)
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.match(page.text(), /ssh to box1 failed: unreachable/)
  assert.ok(page.text().includes(A2.text), 'the conversation stays')
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.deepEqual(afters(h), [null, '7', '7'])
  assert.ok(page.text().includes(U2.text))
})

test('a first read that fails shows the error and is tried again without a mark', async () => {
  let n = 0
  const { h, page } = await start({
    transcript: () => {
      n += 1
      if (n === 1) throw new Error('no transcript yet')
      return answer(FIRST, 7)
    }
  })
  await openSession(page, S1)
  page.check()
  assert.match(page.text(), /no transcript yet/)
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.deepEqual(afters(h), [null, null])
  assert.ok(page.text().includes(U1.text))
})

test('answers that are not a conversation change nothing and break nothing', async () => {
  const junk = [null, undefined, 'x', 42, {}, { entries: 'no' }, { entries: [], mark: 'x' }, { status: 'error', error: 'nope' },
    { entries: [null, 3, {}, { line: 1 }, { kind: 'user' }, { line: 'x', kind: 'user', text: 'no line' }], mark: 99, reset: false }]
  const answers = [answer(FIRST, 7), ...junk]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  for (let i = 0; i < junk.length; i++) {
    h.clock.advance(5000)
    await settle()
    page.check()
  }
  assert.ok(page.text().includes(U1.text) && page.text().includes(A2.text), 'the conversation is still shown')
  assert.ok(afters(h).slice(1).every(a => a === '7'), `a junk answer moved the mark: ${afters(h)}`)
})

// --- closing -------------------------------------------------------------------------------

test('back returns to the overview, the conversation is gone and nothing is read any more', async () => {
  const { h, page } = await start()
  const baseline = h.clock.active().length
  await openSession(page, S1)
  await click(await backControl(page))
  page.check()
  const text = page.text()
  for (const s of [S1, S2, S3]) assert.ok(text.includes(s.name) && text.includes(s.folder), `${s.name} is not back in the overview`)
  assert.ok(!text.includes(U1.text) && !text.includes(A2.text), 'the conversation is still shown')
  const n = reads(h).length
  h.clock.advance(120000)
  await settle()
  frame(h, overviewOf({ ...S1, status: 'idle' }, S2, S3))
  await settle()
  assert.equal(reads(h).length, n, 'a closed conversation is read on')
  assert.equal(h.clock.active().length, baseline, 'a timer of the closed view is still running')
})

test('unmounting the page with a conversation open lets go of every socket, timer and question', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  page.unmount()
  assert.equal(h.activeSockets.length, 0)
  assert.equal(h.clock.active().length, 0)
  const n = reads(h).length
  h.clock.advance(120000)
  await settle()
  assert.equal(reads(h).length, n)
})

test('an answer that arrives after back is not shown and breaks nothing', async () => {
  const slow = deferred()
  const { h, page } = await start({ transcript: () => slow.promise })
  await openSession(page, S1)
  await click(await backControl(page))
  slow.resolve(answer(FIRST, 7))
  await settle()
  page.check()
  assert.ok(!page.text().includes(U1.text))
  assert.equal(reads(h).length, 1)
})

test('another session opened after back starts from scratch: its own question, none of the first one\'s text', async () => {
  const { h, page } = await start({
    transcript: q => (q.get('session') === '3f9a1c20' ? answer(FIRST, 7) : answer([{ line: 1, kind: 'user', text: 'cleanup question' }], 1, { host: 'box3', session: '9d42e8a1' }))
  })
  await openSession(page, S1)
  await click(await backControl(page))
  await openSession(page, S3, [S1.name, S2.name])
  page.check()
  const q = query(reads(h).at(-1).path)
  assert.equal(q.get('session'), '9d42e8a1')
  assert.equal(q.has('after'), false, 'the mark of the first session was carried over')
  assert.ok(page.text().includes('cleanup question'))
  assert.ok(!page.text().includes(U1.text) && !page.text().includes(A2.text))
})

// --- k131: every kind, rendered clean ------------------------------------------------------

const norm = t => t.replace(/\s+/g, ' ')
const shown = page => norm(page.text())
const C1 = { line: 20, kind: 'command', name: '/review', args: 'the lockfile', output: 'Reviewed 3 files' }
const B1 = { line: 22, kind: 'bash', command: 'ls -l /srv', output: 'file-a file-b' }
const P1 = { line: 24, kind: 'peer', from: 'p5-tickets', text: 'tests are green now' }
const N1 = { line: 26, kind: 'notice', text: '[Request interrupted by user]' }
const TOOL = { line: 30, kind: 'tool', id: 'toolu_1', name: 'Edit', summary: '/srv/dev/alpha/lock.json', input: '{"old_string":"OLD-LOCK","new_string":"NEW-LOCK"}' }
const RESULT = { line: 31, kind: 'result', toolUseId: 'toolu_1', text: 'The file was updated: 1 change', isError: false }
const BAD = { line: 33, kind: 'tool', id: 'toolu_2', name: 'Bash', summary: 'Run the failing step', input: '{"command":"false"}' }
const BAD_RESULT = { line: 34, kind: 'result', toolUseId: 'toolu_2', text: 'exit status 1 from the step', isError: true }

test('a command shows as /name args with its output, a bash line as its command and output', async () => {
  const { page } = await start({ transcript: () => answer([C1, B1], 22) })
  await openSession(page, S1)
  page.check()
  const text = shown(page)
  assert.ok(text.includes('/review the lockfile'), `no "/review the lockfile" in: ${text}`)
  assert.ok(text.includes('Reviewed 3 files'))
  assert.ok(text.includes('ls -l /srv') && text.includes('file-a file-b'))
})

test('a command without output and a bash line without output show without trouble', async () => {
  const { page } = await start({ transcript: () => answer([{ line: 1, kind: 'command', name: '/clear', args: '' }, { line: 2, kind: 'bash', command: 'true' }], 2) })
  await openSession(page, S1)
  page.check()
  assert.ok(shown(page).includes('/clear') && shown(page).includes('true'))
})

test('a peer message shows who it is from, a notice shows its text', async () => {
  const { page } = await start({ transcript: () => answer([P1, N1], 26) })
  await openSession(page, S1)
  page.check()
  const text = shown(page)
  assert.ok(text.includes('from p5-tickets') && text.includes(P1.text), `no peer message in: ${text}`)
  assert.ok(text.includes(N1.text))
})

test('every kind is text children only: nothing a session said becomes markup, a link or an image', async () => {
  const evil = '<img src=x onerror=alert(1)> [x](http://evil.example/x) ![i](http://evil.example/p.png) <script>1</script>'
  const all = [
    { line: 1, kind: 'user', text: 'u ' + evil },
    { line: 2, kind: 'command', name: '/c' + evil, args: 'a ' + evil, output: 'o ' + evil },
    { line: 3, kind: 'bash', command: 'b ' + evil, output: 'bo ' + evil },
    { line: 4, kind: 'peer', from: 'f ' + evil, text: 'p ' + evil },
    { line: 5, kind: 'notice', text: 'n ' + evil },
    { line: 6, kind: 'tool', id: 'x', name: 'T', summary: 's ' + evil, input: 'i ' + evil },
    { line: 7, kind: 'result', toolUseId: 'x', text: 'r ' + evil, isError: false }
  ]
  const { page } = await start({ transcript: () => answer(all, 7) })
  await openSession(page, S1)
  await openRun(page)
  await click(clickableAround(page, 's <img'))
  page.check()
  assertNoMarkup(page)
  const texts = page.textNodes().map(n => n.text).join('\n')
  for (const lead of ['u ', 'a ', 'o ', 'b ', 'bo ', 'f ', 'p ', 'n ', 's ', 'i ', 'r ']) {
    assert.ok(texts.includes(lead + evil), `"${lead}…" is not shown as text`)
  }
})

// --- tool calls: collapsed, expandable, paired with their result ---------------------------

test('a tool call is collapsed: name and summary shown, input and result not in the page', async () => {
  const { page } = await start({ transcript: () => answer([A1, TOOL, RESULT, A2], 40) })
  await openSession(page, S1)
  await openRun(page)
  page.check()
  const text = shown(page)
  assert.ok(text.includes('Edit') && text.includes(TOOL.summary))
  assert.ok(!text.includes('OLD-LOCK') && !text.includes(RESULT.text), 'input or result shown while collapsed')
  assert.ok(!text.includes('toolu_1'), 'the id is no text of the page')
  assert.ok(text.includes(A1.text) && text.includes(A2.text))
})

test('a click on the tool row shows its input and its result, a second click hides them again', async () => {
  const { page } = await start({ transcript: () => answer([A1, TOOL, RESULT, A2], 40) })
  await openSession(page, S1)
  await openRun(page)
  const row = () => clickableAround(page, TOOL.summary, [A1.text, A2.text])
  await click(row())
  page.check()
  assert.ok(shown(page).includes('OLD-LOCK') && shown(page).includes('NEW-LOCK'), 'input not shown after a click')
  assert.ok(shown(page).includes(RESULT.text), 'result not shown after a click')
  await click(row())
  page.check()
  assert.ok(!shown(page).includes('OLD-LOCK') && !shown(page).includes(RESULT.text), 'still shown after the second click')
})

test('the result is paired by id: two calls each show their own result, whatever the order', async () => {
  const second = { line: 32, kind: 'tool', id: 'toolu_3', name: 'Read', summary: '/srv/dev/alpha/other.txt', input: '{}' }
  const secondResult = { line: 33, kind: 'result', toolUseId: 'toolu_3', text: 'text of the other file', isError: false }
  const { page } = await start({ transcript: () => answer([TOOL, second, secondResult, RESULT], 40) })
  await openSession(page, S1)
  await openRun(page)
  await click(clickableAround(page, TOOL.summary, [second.summary]))
  page.check()
  assert.ok(shown(page).includes(RESULT.text))
  assert.ok(!shown(page).includes(secondResult.text), 'the other call\'s result is shown under this one')
})

test('a result that comes in a later read is paired with the call shown before', async () => {
  const answers = [answer([A1, TOOL], 31), answer([RESULT, A2], 33)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  await openRun(page)
  await click(clickableAround(page, TOOL.summary, [A1.text]))
  assert.ok(!shown(page).includes(RESULT.text))
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(shown(page).includes(RESULT.text), 'the late result is not shown under its call')
  assert.ok(shown(page).includes(A2.text))
})

test('a result is no row of its own and one without a call on the page is not shown', async () => {
  const orphan = { line: 5, kind: 'result', toolUseId: 'toolu_gone', text: 'text of a result whose call is out of the window', isError: false }
  const { page } = await start({ transcript: () => answer([orphan, A1, TOOL, RESULT], 40) })
  await openSession(page, S1)
  page.check()
  assert.ok(!shown(page).includes(orphan.text) && !shown(page).includes(RESULT.text))
  assert.ok(shown(page).includes(A1.text))
})

test('a failed result marks its row as an error, also collapsed; a good one does not', async () => {
  const { page } = await start({ transcript: () => answer([TOOL, RESULT, BAD, BAD_RESULT], 40) })
  await openSession(page, S1)
  await openRun(page)
  page.check()
  assert.match(page.text(clickableAround(page, BAD.summary, [TOOL.summary])), /error/i)
  assert.doesNotMatch(page.text(clickableAround(page, TOOL.summary, [BAD.summary])), /error/i)
  await click(clickableAround(page, BAD.summary, [TOOL.summary]))
  assert.ok(shown(page).includes(BAD_RESULT.text))
})

// --- the note about older messages ----------------------------------------------------------

const noteShown = page => page.text().includes('Older messages are only in Claude Code itself.')

test('omitted: true at the cap (no more) says that older messages are only in Claude Code', async () => {
  const { page } = await start({ transcript: () => answer(FIRST, 7, { omitted: true, more: false }) })
  await openSession(page, S1)
  page.check()
  assert.ok(noteShown(page), `no note about older messages in: ${shown(page)}`)
})

test('no note when nothing was left out', async () => {
  for (const over of [{ omitted: false }, {}]) {
    const { page } = await start({ transcript: () => answer(FIRST, 7, over) })
    await openSession(page, S1)
    page.check()
    assert.ok(!/older/i.test(page.text()), `a note without omitted: ${JSON.stringify(over)}`)
    page.unmount()
  }
})

test('the note stays while the conversation grows and a reset answer decides anew', async () => {
  const answers = [answer(FIRST, 7, { omitted: true, more: false }), answer([U2], 9, { omitted: false }),
    answer([A4], 3, { reset: true, omitted: false }), answer([A3], 5, { reset: true, omitted: true, more: false })]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(noteShown(page), 'the note went when a read from the mark said omitted: false')
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(!/older/i.test(page.text()), 'the note stays after a reset answer without omitted')
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(noteShown(page), 'a reset answer with omitted: true shows it again')
})

// --- starting at the bottom ------------------------------------------------------------------

const MANY = Array.from({ length: 30 }, (_, i) => ({ line: i + 1, kind: i % 2 ? 'assistant' : 'user', text: `message number ${i}` }))
const MORE = Array.from({ length: 6 }, (_, i) => ({ line: 31 + i, kind: 'assistant', text: `later message ${i}` }))

/** The scrolling element: the nearest one with a `ref` around the conversation's text. */
function scroller(page, label = MANY[0].text) {
  const named = page.textNodes().find(n => n.text.includes(label))
  assert.ok(named, `the page does not show "${label}"`)
  let node = named.parent
  while (node && !node.props.ref) node = node.parent
  assert.ok(node, 'no element with a ref around the conversation: nothing can be scrolled')
  return { node, dom: page.dom(node) }
}
const bottom = dom => dom.scrollHeight - dom.clientHeight
const scrollTo = ({ node, dom }, top) => {
  dom.scrollTop = top
  node.props.onScroll?.({ target: dom, currentTarget: dom })
}

test('a session opens scrolled to the bottom', async () => {
  const { page } = await start({ transcript: () => answer(MANY, 30) })
  await openSession(page, S1)
  page.check()
  const { dom } = scroller(page)
  assert.ok(bottom(dom) > 1000, `the fake content does not overflow: ${bottom(dom)}`)
  assert.ok(dom.scrollTop >= bottom(dom), `scrollTop ${dom.scrollTop} is not at the end ${bottom(dom)}`)
})

test('a read that appends keeps a reader at the bottom at the bottom', async () => {
  const answers = [answer(MANY, 30), answer(MORE, 36)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  const before = scroller(page).dom.scrollHeight
  h.clock.advance(5000)
  await settle()
  page.check()
  const { dom } = scroller(page)
  assert.ok(dom.scrollHeight > before, 'the answer did not grow the content')
  assert.ok(dom.scrollTop >= bottom(dom), `scrollTop ${dom.scrollTop} is not at the new end ${bottom(dom)}`)
})

test('a reader a few pixels from the bottom counts as at the bottom', async () => {
  const answers = [answer(MANY, 30), answer(MORE, 36)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  const s = scroller(page)
  scrollTo(s, bottom(s.dom) - 5)
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(s.dom.scrollTop >= bottom(s.dom), `scrollTop ${s.dom.scrollTop} is not at the new end ${bottom(s.dom)}`)
})

test('a reader who scrolled up stays where they are when more arrives', async () => {
  const answers = [answer(MANY, 30), answer(MORE, 36)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  const s = scroller(page)
  scrollTo(s, 500)
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(shown(page).includes(MORE[5].text), 'the new messages are not shown')
  assert.equal(s.dom.scrollTop, 500)
})

test('a reader 100 px above the bottom is a reader who scrolled up', async () => {
  const answers = [answer(MANY, 30), answer(MORE, 36)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  const s = scroller(page)
  const top = bottom(s.dom) - 100
  scrollTo(s, top)
  h.clock.advance(5000)
  await settle()
  assert.equal(s.dom.scrollTop, top)
})

test('a reader who scrolled up and came back to the bottom is followed again', async () => {
  const answers = [answer(MANY, 30), answer(MORE.slice(0, 3), 33), answer(MORE.slice(3), 36)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  const s = scroller(page)
  scrollTo(s, 500)
  h.clock.advance(5000)
  await settle()
  assert.equal(s.dom.scrollTop, 500)
  scrollTo(s, bottom(s.dom))
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(s.dom.scrollTop >= bottom(s.dom), `scrollTop ${s.dom.scrollTop} is not at the end ${bottom(s.dom)}`)
})

// --- a reset puts the reader back at the end -------------------------------------------------------

test('a reset answer scrolls a reader who had scrolled up to the end', async () => {
  const fresh = Array.from({ length: 30 }, (_, i) => ({ line: i + 1, kind: 'user', text: `fresh message ${i}` }))
  const answers = [answer(MANY, 30), answer(fresh, 30, { reset: true })]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  scrollTo(scroller(page), 500)
  h.clock.advance(5000)
  await settle()
  page.check()
  assert.ok(shown(page).includes(fresh[29].text), 'the reset answer is not shown')
  const { dom } = scroller(page, fresh[0].text)
  assert.ok(dom.scrollTop >= bottom(dom), `scrollTop ${dom.scrollTop} is not at the end ${bottom(dom)} after a reset`)
})

// --- the page keeps a bounded tail ------------------------------------------------------------------

const KEEP = 300
const batch = (from, n) => Array.from({ length: n }, (_, i) => ({
  line: from + i + 1, kind: i % 2 ? 'assistant' : 'user', text: `entry-${String(from + i).padStart(4, '0')}-end`
}))
const kept = page => [...page.text().matchAll(/entry-(\d{4})-end/g)].map(m => Number(m[1]))

test('up to 300 entries nothing is dropped and no note is shown', async () => {
  const answers = [answer(batch(0, 100), 100), answer(batch(100, 100), 200), answer(batch(200, 100), 300)]
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  for (let i = 0; i < 2; i++) {
    h.clock.advance(5000)
    await settle()
  }
  page.check()
  assert.deepEqual(kept(page), Array.from({ length: KEEP }, (_, i) => i))
  assert.ok(!/older/i.test(page.text()), 'a note about older messages although nothing was dropped')
})

test('reading along keeps at most 300 entries, the newest, and shows the note about older ones', async () => {
  const answers = [0, 100, 200, 300, 400].map(from => answer(batch(from, 100), from + 100))
  const { h, page } = await start({ transcript: () => answers.shift() })
  await openSession(page, S1)
  for (let i = 0; i < 4; i++) {
    h.clock.advance(5000)
    await settle()
  }
  page.check()
  const present = kept(page)
  assert.ok(present.length <= KEEP, `${present.length} entries are in the view`)
  assert.ok(present.length >= KEEP - 50, `the view dropped far more than needed: ${present.length}`)
  assert.equal(present[present.length - 1], 499, 'the newest entry is not shown')
  assert.ok(!present.includes(0), 'the oldest entry is still in the view')
  assert.deepEqual(present, [...present].sort((a, b) => a - b), 'the order changed')
  assert.ok(/older/i.test(page.text()), `no note about older messages in: ${shown(page)}`)
})
