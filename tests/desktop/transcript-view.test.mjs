// Open a session on the page and read along (card k108, docs/architecture.md 6.9 "Mitlesen", docs/hermes-
// interfaces.md 8f). Run: node --test tests/desktop/*.test.mjs (Node >= 24; the pin's Hermes is read from
// .dev/hermes-agent, `make dev-env`). The page is loaded and mounted as in plugin.test.mjs (harness.mjs,
// fake-react.mjs). Not exercised: Electron, a real React, the real UI kit, the Webapp, Windows.
//
// Decisions of the test writer (not of the maintainer); the worker takes these:
// - A session row is clickable: the element with an `onClick` function that is the nearest one around the
//   session's name text, and it holds no other session's name. The click opens the conversation in the page
//   itself (no `ctx.navigate`, no second route: routes are one segment without params, 8f.6). The
//   overview's own socket stays open while the conversation is shown (its frames drive the read-along).
// - The conversation view has a back control: an element with an `onClick` whose text matches /back/i. It
//   returns to the overview (every host group and session row again) and ends all reading.
// - The request is `ctx.rest('/transcript?host=<host>&session=<id>')` with both values percent-encoded,
//   `host` = the host row's `host`, `session` = the session's short `id`; later ones add `after=<mark>`,
//   the `mark` of the last good answer. The answer is
//   `{status:'ok', host, session, entries:[{line, kind:'user'|'assistant', text} | {line, kind:'tool',
//   name}], mark, reset}` (tests/unit/test_transcript_entries.py); entries are appended in order, and a
//   `reset: true` answer replaces what is shown.
// - Entries are text children only (user and assistant text, the tool's name); a tool call shows its name
//   and nothing else is there to show.
// - Asking: once when opened (no `after`); every 5 s through `ctx.setInterval` while the session's overview
//   state is `working`; once at once when an overview frame shows that session changed (any field but
//   `ageS`; the backend repeats the same frame every 10 s, which is no change), also when it stopped
//   working (the last read), and then never again until the next change. One question at a time: while an
//   answer is pending no second one goes out. A failed or malformed answer changes nothing shown (an error
//   text is shown for a failed one) and the next question still uses the last good mark.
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
const T1 = { line: 4, kind: 'tool', name: 'Bash' }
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
  const found = page.elements().find(e => typeof e.props.onClick === 'function' && /back/i.test(page.text(e)))
  assert.ok(found, 'no back control (a clickable element whose text says "back")')
  return found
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
  for (const s of [U1.text, A1.text, T1.name, A2.text]) assert.ok(at(s) >= 0, `${s} is not shown`)
  assert.ok(at(U1.text) < at(A1.text) && at(A1.text) < at(T1.name) && at(T1.name) < at(A2.text), 'in file order')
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
    { line: 3, kind: 'tool', name: '<b>Bash</b> [x](http://evil.example)' }
  ]
  const { h, page } = await start({ transcript: () => answer(nasty, 3) })
  await openSession(page, S1)
  page.check()
  const texts = page.textNodes().map(n => n.text)
  for (const e of nasty) {
    const literal = e.text ?? e.name
    assert.ok(texts.some(t => t.includes(literal)), `${literal} is not shown as a text child`)
  }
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
