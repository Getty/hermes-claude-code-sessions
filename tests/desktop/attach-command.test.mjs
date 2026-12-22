// A foreign or followed session waits: the page shows the command that leads into it, with a copy button (card
// k110, docs/architecture.md 6.9 "Fremde Sitzung wartet"; SDK at the pin: docs/hermes-interfaces.md 8f.6). Run:
// node --test tests/desktop/*.test.mjs (Node >= 24; the pin's Hermes is read from .dev/hermes-agent). The page
// is loaded and mounted as in work-in-session.test.mjs (harness.mjs, fake-react.mjs). Not exercised: Electron,
// a real React, the real UI kit (a component renders as a node named after it, props kept), the Webapp's
// clipboard, Windows.
//
// Decisions of the test writer (not of the maintainer); the worker takes these:
// - Where: the conversation view of a session (the page that opens on a click, k108), next to the controls of
//   k109. The overview list gets nothing new (it shows no command for every blocked row: the view is the one
//   place that asks the backend for it).
// - When: the session's overview row has `tracking` 'followed' or 'foreign' AND `state` 'blocked'. Then the
//   view asks `ctx.rest('/attach?host=<host>&session=<id>')` (a read: no `method` or GET; the values
//   URL-encoded) once when it opens, and again only when the session changed from not blocked to blocked (a
//   frame that changes only `ageS` or the `waitingFor` text does not ask again). The answer is `{status: 'ok',
//   host, session, command}`; `command` is shown as text, in ONE text child, character for character, so a
//   copy gives what the page shows. Own sessions (`tracking: 'own'`, they have Allow/Deny: k46/k102) and sessions
//   whose state is not `blocked` get no request, no command, no Copy control and no hint. A session that stops
//   being blocked loses them again.
// - Copy: a control with `onClick` and the word "copy" in its (short) text. A click calls
//   `ctx.os.writeClipboard(<exactly that command>)` once. `true` shows "Copied" (text /copied/i); `false`, or a
//   rejected promise, shows text that tells the user to copy it by hand (/by hand/i), and not "Copied". Nothing
//   is copied without a click. The page never calls `navigator.clipboard` or `window.hermesDesktop` itself (the
//   SDK says: the bridge is `ctx.os`'s, 8f.6; the Webapp's `navigator.clipboard` is behind it).
// - The hint: text that contains "Ctrl+`" (the terminal opens with it), shown with the command. No terminal and
//   no link in the page (the raw bridge has none: card k39).
// - A failed /attach (404: the session is gone, 502: the host does not answer) shows its message as text and no
//   Copy control; the page keeps working.
// - What the command holds is text (the k106/k108 rule): never markup, a link, an image or Markdown.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { codeOnly, loadPlugin, makeCtx, pinConstant, settle } from './harness.mjs'
import { mount } from './fake-react.mjs'

const ROUTES_AREA = pinConstant('ROUTES_AREA')

const session = over => ({
  id: '3f9a1c20', name: 'hermes-alpha-1a2b', host: 'box1', folder: '/srv/dev/alpha', entry: 'alpha', state: 'working',
  status: 'busy', waitingFor: null, startedAt: 1796700000000, ageS: 125, tracking: 'own',
  sessionId: '0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90', kind: 'claude', ...over
})
const OWN_BLOCKED = session({ id: '3f9a1c20', name: 'Own waiting', state: 'blocked', status: 'idle', waitingFor: 'permission prompt' })
const FOLLOWED_BLOCKED = session({
  id: 'c07be455', name: 'Review the open cards', folder: '/srv/dev/beta', entry: 'beta', state: 'blocked', status: 'idle',
  waitingFor: 'permission prompt', ageS: 45, tracking: 'followed', sessionId: '7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26'
})
const FOREIGN_BLOCKED = session({
  id: '9d42e8a1', name: 'Lab question', host: 'box3', folder: '/srv/lab', entry: null, state: 'blocked', status: 'idle',
  waitingFor: 'input needed', ageS: 725, tracking: 'foreign', sessionId: 'a4c85f07-d319-4b6e-8120-3fe7b9d6c452'
})
const FOLLOWED_WORKING = session({ id: '11111111', name: 'Followed busy', tracking: 'followed', state: 'working', sessionId: 'b1' })
const FOREIGN_DONE = session({ id: '22222222', name: 'Foreign done', tracking: 'foreign', state: 'done', status: 'idle', sessionId: 'b2' })
const FOREIGN_IDLE = session({ id: '33333333', name: 'Foreign idle', tracking: 'foreign', state: 'working', status: 'idle', sessionId: 'b3' })
const ALL = [OWN_BLOCKED, FOLLOWED_BLOCKED, FOREIGN_BLOCKED, FOLLOWED_WORKING, FOREIGN_DONE, FOREIGN_IDLE]
const NAMES = ALL.map(s => s.name)

const overviewOf = (...sessions) => {
  const hosts = []
  for (const s of sessions) {
    let row = hosts.find(h => h.host === s.host)
    if (!row) hosts.push((row = { host: s.host, reachable: true, error: null, lastGoodAt: 1796700125000, sessions: [] }))
    row.sessions.push(s)
  }
  return { status: 'ok', generatedAt: 1796700125000, hosts }
}

const COMMANDS = {
  c07be455: "ssh -t box1 -- 'bash -lc '\"'\"'claude attach c07be455'\"'\"''",
  '9d42e8a1': "ssh -t box3 -- 'bash -lc '\"'\"'claude attach 9d42e8a1'\"'\"''"
}
const query = path => new URL(path, 'http://page.test').searchParams

/** The page; `attach(host, id, path)` answers GET /attach (a value, or a thrown error), per test. */
async function start({ overview = overviewOf(...ALL), attach } = {}) {
  const loaded = await loadPlugin()
  const h = makeCtx()
  h.current = overview
  h.attach = attach ?? ((host, id) => ({ status: 'ok', host, session: id, command: COMMANDS[id] ?? `ssh -t ${host} -- claude attach ${id}` }))
  h.restHandler = async (path, opts) => {
    if (path === '/overview') return h.current
    if (path.startsWith('/transcript')) return { status: 'ok', host: 'box1', session: 'x', entries: [], mark: 0, reset: false }
    if (path === '/permissions') return { status: 'ok', permissions: [] }
    if (path.startsWith('/attach')) {
      const q = query(path)
      return h.attach(q.get('host'), q.get('session'), path, opts)
    }
    throw new Error(`unexpected ctx.rest(${path})`)
  }
  loaded.plugin.register(h.ctx)
  const route = h.contributions.find(c => c.area === ROUTES_AREA)
  const page = mount(route.render())
  await settle()
  frame(h, overview)
  await settle()
  return { h, page, loaded }
}

function frame(h, data) {
  h.current = data
  const open = h.activeSockets.filter(s => s.path === '/events')
  assert.ok(open.length >= 1, 'no open /events socket to send the frame to')
  for (const s of open) s.send(data)
}

const attachReads = h => h.restCalls.filter(c => c.path.startsWith('/attach'))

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
  if (node.props.disabled) return
  node.props.onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: {}, target: {}, button: 0 })
  await settle()
}

const open = async (page, s) => click(clickableAround(page, s.name, NAMES.filter(n => n !== s.name)))

/** The Copy control: an element with onClick, the word copy in a short text of its own. */
const copyControls = page =>
  page.elements().filter(e => typeof e.props.onClick === 'function' && /copy/i.test(page.text(e)) && page.text(e).trim().length < 40)
const copyControl = page => {
  const found = copyControls(page)
  assert.ok(found.length >= 1, 'no Copy control (an element with onClick and "copy" in its short text)')
  return found[0]
}
const hasCommandText = (page, command) => page.textNodes().some(n => n.text === command)
const hasHint = page => page.text().includes('Ctrl+`')

// --- who gets the command -------------------------------------------------------------------

for (const [label, s] of [['followed', FOLLOWED_BLOCKED], ['foreign', FOREIGN_BLOCKED]]) {
  test(`a blocked ${label} session shows its command as one text, a Copy control and the Ctrl+\` hint`, async () => {
    const { h, page } = await start()
    await open(page, s)
    page.check()
    const reads = attachReads(h)
    assert.equal(reads.length, 1, 'one request for the command when the view opens')
    assert.ok(reads[0].opts === undefined || !reads[0].opts.method || reads[0].opts.method === 'GET', 'the request is a read')
    const q = query(reads[0].path)
    assert.equal(new URL(reads[0].path, 'http://page.test').pathname, '/attach')
    assert.deepEqual([q.get('host'), q.get('session')], [s.host, s.id])
    assert.ok(hasCommandText(page, COMMANDS[s.id]), `the command is not one text child: ${COMMANDS[s.id]}`)
    copyControl(page)
    assert.ok(hasHint(page), 'no hint that the terminal opens with Ctrl+`')
  })
}

test('the request names host and session URL-encoded', async () => {
  const odd = session({ id: 'abcdef01', host: 'box1', tracking: 'foreign', state: 'blocked', name: 'Odd', sessionId: 'z' })
  const { h, page } = await start({ overview: overviewOf(odd) })
  await open(page, odd)
  const [read] = attachReads(h)
  assert.equal(read.path, '/attach?host=box1&session=abcdef01')
})

test('an own session gets no request, no command, no Copy control and no hint, blocked or not', async () => {
  const { h, page } = await start()
  await open(page, OWN_BLOCKED)
  page.check()
  assert.deepEqual(attachReads(h), [])
  assert.deepEqual(copyControls(page), [])
  assert.ok(!hasHint(page))
})

for (const s of [FOLLOWED_WORKING, FOREIGN_DONE, FOREIGN_IDLE]) {
  test(`${s.tracking} ${s.name} (state ${s.state}, status ${s.status}) is not waiting: nothing is asked or shown`, async () => {
    const { h, page } = await start()
    await open(page, s)
    page.check()
    assert.deepEqual(attachReads(h), [])
    assert.deepEqual(copyControls(page), [])
    assert.ok(!hasHint(page))
  })
}

test('the overview list asks for no command and shows none', async () => {
  const { h, page } = await start()
  page.check()
  assert.deepEqual(attachReads(h), [])
  assert.deepEqual(copyControls(page), [])
  assert.ok(!hasHint(page))
})

// --- following the state --------------------------------------------------------------------

test('frames that change only the age or the waiting text do not ask again', async () => {
  const { h, page } = await start()
  await open(page, FOLLOWED_BLOCKED)
  frame(h, overviewOf(...ALL.map(s => (s === FOLLOWED_BLOCKED ? { ...s, ageS: 99, waitingFor: 'input needed' } : s))))
  await settle()
  h.clock.advance(60000)
  await settle()
  page.check()
  assert.equal(attachReads(h).length, 1)
  assert.ok(hasCommandText(page, COMMANDS.c07be455))
})

test('a session that stops being blocked loses the command, and asks again when it blocks again', async () => {
  const { h, page } = await start()
  await open(page, FOLLOWED_BLOCKED)
  frame(h, overviewOf(...ALL.map(s => (s === FOLLOWED_BLOCKED ? { ...s, state: 'working', status: 'busy', waitingFor: null } : s))))
  await settle()
  assert.ok(!hasCommandText(page, COMMANDS.c07be455), 'the command stays after the session went on')
  assert.deepEqual(copyControls(page), [])
  assert.ok(!hasHint(page))
  frame(h, overviewOf(...ALL))
  await settle()
  assert.equal(attachReads(h).length, 2)
  assert.ok(hasCommandText(page, COMMANDS.c07be455))
})

test('a session that becomes blocked while its view is open gets the command then', async () => {
  const working = { ...FOREIGN_BLOCKED, state: 'working', status: 'busy', waitingFor: null }
  const { h, page } = await start({ overview: overviewOf(working) })
  await open(page, working)
  assert.deepEqual(attachReads(h), [])
  frame(h, overviewOf(FOREIGN_BLOCKED))
  await settle()
  page.check()
  assert.equal(attachReads(h).length, 1)
  assert.ok(hasCommandText(page, COMMANDS['9d42e8a1']))
})

test('another session\'s view shows its own command, not the previous one', async () => {
  const { page } = await start()
  await open(page, FOLLOWED_BLOCKED)
  assert.ok(hasCommandText(page, COMMANDS.c07be455))
  const back = page.elements().find(e => typeof e.props.onClick === 'function' && /All sessions/.test(page.text(e)))
  assert.ok(back, 'no way back to the list')
  await click(back)
  await open(page, FOREIGN_BLOCKED)
  assert.ok(hasCommandText(page, COMMANDS['9d42e8a1']))
  assert.ok(!hasCommandText(page, COMMANDS.c07be455))
})

// --- copy -------------------------------------------------------------------------------------

test('nothing is copied until the click', async () => {
  const { h, page } = await start()
  await open(page, FOLLOWED_BLOCKED)
  h.clock.advance(120000)
  await settle()
  assert.deepEqual(h.clipboard, [])
})

test('a click copies exactly the shown command through ctx.os.writeClipboard and says Copied', async () => {
  const { h, page } = await start()
  await open(page, FOLLOWED_BLOCKED)
  assert.ok(!/copied/i.test(page.text()), 'Copied before any click')
  await click(copyControl(page))
  page.check()
  assert.deepEqual(h.clipboard, [COMMANDS.c07be455])
  assert.ok(/copied/i.test(page.text()), 'no feedback after a successful copy')
  assert.ok(!/by hand/i.test(page.text()))
})

test('a refused copy (false) says to copy it by hand and does not say Copied', async () => {
  const { h, page } = await start()
  const calls = []
  h.ctx.os.writeClipboard = async text => (calls.push(text), false)
  await open(page, FOREIGN_BLOCKED)
  await click(copyControl(page))
  page.check()
  assert.deepEqual(calls, [COMMANDS['9d42e8a1']])
  assert.ok(/by hand/i.test(page.text()), 'no hint to copy it by hand')
  assert.ok(!/copied/i.test(page.text()))
  assert.ok(hasCommandText(page, COMMANDS['9d42e8a1']), 'the command stays on the page to copy by hand')
})

test('a copy that throws is the same as a refused one', async () => {
  const { h, page } = await start()
  h.ctx.os.writeClipboard = async () => {
    throw new Error('no bridge')
  }
  await open(page, FOLLOWED_BLOCKED)
  await click(copyControl(page))
  page.check()
  assert.ok(/by hand/i.test(page.text()))
  assert.ok(!/copied/i.test(page.text()))
})

test('a second click copies again and a later success replaces the failure', async () => {
  const { h, page } = await start()
  let ok = false
  h.ctx.os.writeClipboard = async text => (h.clipboard.push(text), ok)
  await open(page, FOLLOWED_BLOCKED)
  await click(copyControl(page))
  assert.ok(/by hand/i.test(page.text()))
  ok = true
  await click(copyControl(page))
  assert.deepEqual(h.clipboard, [COMMANDS.c07be455, COMMANDS.c07be455])
  assert.ok(/copied/i.test(page.text()))
  assert.ok(!/by hand/i.test(page.text()))
})

// --- what the command and its failures say is text --------------------------------------------

test('a command with markup characters is one text child and copies as it is', async () => {
  const hostile = "ssh -F '/a b/<img src=x onerror=alert(1)>' -t box1 -- 'x $(id) `id`; [x](http://evil.example) **b**'"
  const { h, page } = await start({ attach: (host, id) => ({ status: 'ok', host, session: id, command: hostile }) })
  await open(page, FOLLOWED_BLOCKED)
  page.check()
  assert.ok(hasCommandText(page, hostile), 'the command is not shown as one text child, character for character')
  const forbidden = new Set(['img', 'a', 'iframe', 'script', 'object', 'embed', 'MessageTextContent', 'SandboxedFrame'])
  for (const el of page.elements()) {
    assert.ok(!forbidden.has(el.type), `the page renders a ${el.type} node`)
    for (const key of ['dangerouslySetInnerHTML', 'innerHTML', 'srcDoc', 'href', 'src']) assert.ok(!(key in el.props), `${el.type} has ${key}`)
  }
  await click(copyControl(page))
  assert.deepEqual(h.clipboard, [hostile])
})

test('a failed /attach shows its message as text, no Copy control, and the page keeps working', async () => {
  const msg = '<b>box1 lists no session</b> [x](http://evil.example)'
  const { h, page } = await start({
    attach: () => {
      throw new Error(msg)
    }
  })
  await open(page, FOLLOWED_BLOCKED)
  page.check()
  assert.ok(page.textNodes().some(n => n.text.includes(msg)), 'the error is not shown as a text child')
  assert.deepEqual(copyControls(page), [])
  assert.ok(!hasHint(page) || !hasCommandText(page, COMMANDS.c07be455))
  assert.deepEqual(h.clipboard, [])
})

test('an answer without a command string is an error, not an empty command', async () => {
  const { page } = await start({ attach: (host, id) => ({ status: 'ok', host, session: id }) })
  await open(page, FOLLOWED_BLOCKED)
  page.check()
  assert.deepEqual(copyControls(page), [])
})

// --- what the page may use ---------------------------------------------------------------------

test('the page copies through ctx.os.writeClipboard only: no window.hermesDesktop, no navigator.clipboard, no terminal', async () => {
  const { loaded } = await start()
  const code = codeOnly(loaded.source)
  assert.ok(/os\s*\.\s*writeClipboard/.test(code), 'the page does not call ctx.os.writeClipboard')
  assert.ok(!/hermesDesktop/.test(code), 'the page reaches for window.hermesDesktop')
  assert.ok(!/navigator\s*\.\s*clipboard/.test(code), 'the page calls navigator.clipboard itself')
  assert.ok(!/\b(pty|terminal)\w*\s*\(/i.test(code), 'the page starts a terminal')
})
