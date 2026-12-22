// Work in a session from the page: send, stop with a confirmation, answer the permission requests of own
// sessions (card k109, docs/architecture.md 6.9 "Darin arbeiten", 6.8 k46/k102; SDK at the pin: docs/hermes-
// interfaces.md 8f.6). Run: node --test tests/desktop/*.test.mjs (Node >= 24; the pin's Hermes is read from
// .dev/hermes-agent, `make dev-env`). The page is loaded and mounted as in transcript-view.test.mjs (harness.mjs,
// fake-react.mjs). Not exercised: Electron, a real React, the real UI kit (a component renders as a node named
// after it, props kept: a ConfirmDialog is a node `ConfirmDialog` with its `open`, `onConfirm`, `onClose`,
// `title`, `description`), the Webapp, Windows.
//
// Decisions of the test writer (not of the maintainer); the worker takes these:
// - All of it is in the conversation view of a session (the page that opens on a click, k108): no control in
//   the overview list. The view has, for every session (own, followed, foreign):
//   * ONE text input: an element of type `Input`, `Textarea`, `input` or `textarea`, controlled (`value`,
//     and `onChange(event)` reading `event.target.value`), and a Send control: an element with `onClick`
//     whose text matches /send/i. Send is `disabled: true` while the input has no word in it (blanks only)
//     and while a send is in flight; a click on a disabled control does nothing (as in the DOM).
//   * Send posts `ctx.rest('/send', { method: 'POST', body: { host, session, text } })`: `host` the host
//     row's, `session` the short id, `text` as typed (no trim), exactly these three body keys: no basis, no
//     user_words (the backend fixes the basis). One request at a time. The answer is shown as text: a
//     `reply` (status `replied`), else the `note` (status `sent`); a failed request shows its error message
//     as text. The input is cleared on success only (a failure keeps the words for another try).
//   * A Stop control (an element with `onClick`, text /stop/i). A click opens a `ConfirmDialog` with
//     `open: true` whose text (title, description, children) names the session's id, name and folder, and
//     posts NOTHING. The dialog's `onConfirm` posts `ctx.rest('/stop', { method: 'POST', body: { host,
//     session, confirm: true } })` and returns that promise (a failure rejects, so the dialog shows it
//     inline); `onClose` (Cancel, Esc) posts nothing and the dialog is no longer open.
//   * For an OWN session (`tracking: 'own'`): the page asks `ctx.rest('/permissions')` (a read: no `method`
//     or `GET`) when the view opens and again after an overview frame showed that session changed (any
//     field but `ageS`), one question at a time; the answer is `{status: 'ok', permissions: [{id,
//     request_id, host, session, tool_name, tool_input, reason}]}`. Each request of THIS host and session
//     is shown as text: tool name, the tool input (the values of its fields appear as text) and the reason,
//     with an Allow control (/allow/i) and a Deny control (/deny/i). Allow opens a `ConfirmDialog` that
//     shows tool name and input and posts nothing; its `onConfirm` posts `ctx.rest('/answer', { method:
//     'POST', body: { request_id, decision: 'allow', confirm: true } })`. Deny posts at once `{ request_id,
//     decision: 'deny' }`. After an answer the view asks `/permissions` again; a failed answer shows its
//     message as text.
//   * For a FOLLOWED or FOREIGN session: no Allow or Deny control at all, and no dialog for an answer, even
//     when `/permissions` returns requests naming that session (k46/k102: their requests stay with their
//     starter). The page need not even ask.
// - Nothing is posted without a click: not when the page opens, not when a conversation opens, not on frames
//   and not on timers.
// - What a session, a reply or a request says is text (the k106/k108 rule): never markup, a link, an image or
//   Markdown, also in the dialogs' text.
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

const permission = over => ({
  id: 'ev-1', request_id: 'req-7', host: 'box1', session: '3f9a1c20', tool_name: 'Bash',
  tool_input: { command: 'rm -rf build' }, reason: 'the judge doubts a delete', ...over
})
const P1 = permission({})
const P2 = permission({ id: 'ev-2', request_id: 'req-8', tool_name: 'Write', tool_input: { file_path: '/srv/dev/alpha/x.txt' }, reason: 'a new file' })

const query = path => new URL(path, 'http://page.test').searchParams
const deferred = () => {
  let resolve, reject
  const promise = new Promise((a, b) => ((resolve = a), (reject = b)))
  return { promise, resolve, reject }
}

/** The page as the maintainer would find it: `permissions()` answers GET /permissions, `post(path, body)` the
 *  POSTs; both can be replaced per test. */
async function start({ permissions = () => [], post = () => ({ status: 'ok' }) } = {}) {
  const loaded = await loadPlugin()
  const h = makeCtx()
  h.perm = { list: permissions }
  h.restHandler = async (path, opts) => {
    if (path === '/overview') return OVERVIEW
    if (path.startsWith('/transcript')) return { status: 'ok', host: 'box1', session: '3f9a1c20', entries: [], mark: 0, reset: false }
    if (path === '/permissions') return { status: 'ok', permissions: await h.perm.list(opts) }
    if (opts?.method === 'POST') return post(path, opts.body, opts)
    throw new Error(`unexpected ctx.rest(${path})`)
  }
  loaded.plugin.register(h.ctx)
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

const posts = h => h.restCalls.filter(c => c.opts?.method === 'POST')
const permissionReads = h => h.restCalls.filter(c => c.path === '/permissions')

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

/** Clicks like the DOM does: a disabled control gets no click. */
async function click(node) {
  if (node.props.disabled) return
  node.props.onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: {}, target: {}, button: 0 })
  await settle()
}

const openSession = async (page, s, others = [S1.name, S2.name, S3.name]) =>
  click(clickableAround(page, s.name, others.filter(n => n !== s.name)))

const controls = (page, re) => page.elements().filter(e => typeof e.props.onClick === 'function' && re.test(page.text(e)))
const control = (page, re, what) => {
  const found = controls(page, re)
  assert.ok(found.length >= 1, `no ${what} control (an element with onClick whose text matches ${re})`)
  return found[0]
}
const INPUT_TYPES = new Set(['Input', 'Textarea', 'input', 'textarea'])
const descendants = node => node.children.flatMap(c => (typeof c === 'string' ? [] : [c, ...descendants(c)]))
const clickablesIn = node => descendants(node).filter(e => typeof e.props.onClick === 'function')
/** The controls that belong to an input: the clickables inside its lowest ancestor that holds any. */
const siblingsOfInput = input => {
  let node = input.parent
  while (node && clickablesIn(node).length === 0) node = node.parent
  return node ? clickablesIn(node) : []
}
const REQUEST_CONTROL = /deny|allow|answer|reply|submit/i
/** An input that belongs to a permission request (its own controls are Deny/Allow/answer), not to Send. */
const isRequestInput = (page, input) => siblingsOfInput(input).some(c => REQUEST_CONTROL.test(page.text(c)))
const requestInputs = page => page.elements().filter(e => INPUT_TYPES.has(e.type) && isRequestInput(page, e))
const inputOf = page => {
  const found = page.elements().filter(e => INPUT_TYPES.has(e.type) && !isRequestInput(page, e))
  assert.equal(found.length, 1, `expected one text input of the send box in the conversation view, found ${found.length}`)
  return found[0]
}
async function type(page, value) {
  inputOf(page).props.onChange({ target: { value }, currentTarget: { value } })
  await settle()
}

/** The text a node or a prop value stands for: strings, numbers, and the children of element objects. */
function flat(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return ''
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  if (Array.isArray(value)) return value.map(flat).join(' ')
  if (value.$el) return flat(value.props?.children)
  return ''
}
const dialogs = page => page.elements().filter(e => e.type === 'ConfirmDialog' && e.props.open === true)
const dialogText = (page, d) => [flat(d.props.title), flat(d.props.description), page.text(d)].join(' ')
const theOpenDialog = page => {
  const found = dialogs(page)
  assert.equal(found.length, 1, `expected one open ConfirmDialog, found ${found.length}`)
  return found[0]
}

// --- nothing without a click ---------------------------------------------------------------

test('without a click nothing is posted: not on opening, not on frames, not on timers', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  inputOf(page) // the view is up, with the means to act: and still nothing happens by itself
  frame(h, OVERVIEW)
  await settle()
  h.clock.advance(120000)
  await settle()
  page.check()
  assert.deepEqual(posts(h), [])
  assert.deepEqual(dialogs(page), [], 'no dialog opens by itself')
})

// --- send ----------------------------------------------------------------------------------

test('the conversation view has one text input and a Send control, for every kind of session', async () => {
  for (const s of [S1, S2, S3]) {
    const { page } = await start()
    await openSession(page, s)
    page.check()
    inputOf(page)
    control(page, /send/i, 'Send')
  }
})

test('Send posts the typed words to /send with host, session and text, shows the reply and clears the input', async () => {
  const { h, page } = await start({
    post: () => ({ status: 'replied', host: 'box1', id: '3f9a1c20', name: S1.name, reply: 'Tests laufen jetzt.' })
  })
  await openSession(page, S1)
  const words = '  Mach die Tests gruen\nund dann  '
  await type(page, words)
  assert.equal(inputOf(page).props.value, words, 'the input shows what was typed')
  await click(control(page, /send/i, 'Send'))
  page.check()
  const [call] = posts(h)
  assert.equal(posts(h).length, 1)
  assert.equal(call.path, '/send')
  assert.equal(call.opts.method, 'POST')
  assert.deepEqual(call.opts.body, { host: 'box1', session: '3f9a1c20', text: words })
  assert.ok(page.text().includes('Tests laufen jetzt.'), 'the reply is shown')
  assert.equal(inputOf(page).props.value, '', 'the input is cleared after a send')
})

test('a send to a session of another host names that host', async () => {
  const { h, page } = await start()
  await openSession(page, S3)
  await type(page, 'Hallo Labor')
  await click(control(page, /send/i, 'Send'))
  assert.deepEqual(posts(h).map(c => [c.path, c.opts.body]), [['/send', { host: 'box3', session: '9d42e8a1', text: 'Hallo Labor' }]])
})

test('a sent message without a reply shows the note', async () => {
  const { page } = await start({ post: () => ({ status: 'sent', note: 'Sent, no reply within the time limit (session idle). It will be in the transcript later.' }) })
  await openSession(page, S1)
  await type(page, 'Stand?')
  await click(control(page, /send/i, 'Send'))
  assert.ok(page.text().includes('Sent, no reply within the time limit (session idle). It will be in the transcript later.'))
  assert.equal(inputOf(page).props.value, '')
})

test('nothing is sent from an empty input or one with only blanks', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  await click(control(page, /send/i, 'Send'))
  await type(page, '  \n ')
  await click(control(page, /send/i, 'Send'))
  assert.deepEqual(posts(h), [])
  assert.equal(control(page, /send/i, 'Send').props.disabled, true, 'Send is disabled without a word')
})

test('Send is disabled while the request is out: one click, one post; then the reply and a free control', async () => {
  const slow = deferred()
  const { h, page } = await start({ post: () => slow.promise })
  await openSession(page, S1)
  await type(page, 'erste')
  await click(control(page, /send/i, 'Send'))
  assert.equal(posts(h).length, 1)
  assert.equal(control(page, /send/i, 'Send').props.disabled, true, 'Send must be disabled in flight')
  await click(control(page, /send/i, 'Send'))
  assert.equal(posts(h).length, 1, 'a second click posted again')
  slow.resolve({ status: 'replied', reply: 'fertig' })
  await settle()
  page.check()
  assert.ok(page.text().includes('fertig'))
  await type(page, 'zweite')
  assert.notEqual(control(page, /send/i, 'Send').props.disabled, true, 'Send is usable again')
  await click(control(page, /send/i, 'Send'))
  assert.equal(posts(h).length, 2)
})

test('a failed send shows the error as text and keeps the words for another try', async () => {
  let fail = true
  const { h, page } = await start({
    post: () => {
      if (fail) throw new Error('502: ssh to box1 failed: timeout <b>so</b>')
      return { status: 'sent', note: 'ok jetzt' }
    }
  })
  await openSession(page, S1)
  await type(page, 'bitte nochmal')
  await click(control(page, /send/i, 'Send'))
  page.check()
  assert.ok(page.textNodes().some(n => n.text.includes('502: ssh to box1 failed: timeout <b>so</b>')), 'the error is shown as a text child')
  assert.equal(inputOf(page).props.value, 'bitte nochmal')
  fail = false
  await click(control(page, /send/i, 'Send'))
  assert.equal(posts(h).length, 2)
  assert.equal(inputOf(page).props.value, '')
})

test('a reply with markup is shown as text only', async () => {
  const hostile = '<img src=x onerror=alert(1)> [click](http://evil.example/x) **b** <script>alert(2)</script>'
  const { page } = await start({ post: () => ({ status: 'replied', reply: hostile }) })
  await openSession(page, S1)
  await type(page, 'hi')
  await click(control(page, /send/i, 'Send'))
  page.check()
  assert.ok(page.textNodes().some(n => n.text.includes(hostile)), 'the reply is not shown as a text child')
  noMarkup(page)
})

function noMarkup(page) {
  const forbidden = new Set(['img', 'a', 'iframe', 'script', 'object', 'embed', 'MessageTextContent', 'SandboxedFrame'])
  for (const el of page.elements()) {
    assert.ok(!forbidden.has(el.type), `the page renders a ${el.type}`)
    for (const [key, value] of Object.entries(el.props)) {
      assert.ok(!['dangerouslySetInnerHTML', 'innerHTML', 'srcDoc'].includes(key), `${el.type} has ${key}`)
      if (typeof value === 'string' && /^(href|src|to|url|action)$/i.test(key)) {
        assert.ok(!/evil\.example|onerror/.test(value), `${el.type} ${key}=${value}`)
      }
    }
  }
}

// --- stop ----------------------------------------------------------------------------------

for (const s of [S1, S2, S3]) {
  test(`Stop of a ${s.tracking} session opens a dialog naming id, name and folder and posts nothing`, async () => {
    const { h, page } = await start()
    await openSession(page, s)
    assert.deepEqual(dialogs(page), [], 'a dialog is open before the click')
    await click(control(page, /stop/i, 'Stop'))
    page.check()
    const text = dialogText(page, theOpenDialog(page))
    for (const part of [s.id, s.name, s.folder]) assert.ok(text.includes(part), `the dialog does not name ${part}: ${text}`)
    assert.deepEqual(posts(h), [], 'a click on Stop must only ask')
  })
}

test('only the dialog\'s yes stops: it posts /stop with host, session and confirm true', async () => {
  const { h, page } = await start()
  await openSession(page, S3)
  await click(control(page, /stop/i, 'Stop'))
  await theOpenDialog(page).props.onConfirm()
  await settle()
  const [call] = posts(h)
  assert.equal(posts(h).length, 1)
  assert.equal(call.path, '/stop')
  assert.equal(call.opts.method, 'POST')
  assert.deepEqual(call.opts.body, { host: 'box3', session: '9d42e8a1', confirm: true })
})

test('Cancel of the stop dialog posts nothing and closes it', async () => {
  const { h, page } = await start()
  await openSession(page, S1)
  await click(control(page, /stop/i, 'Stop'))
  theOpenDialog(page).props.onClose()
  await settle()
  page.check()
  assert.deepEqual(dialogs(page), [], 'the dialog is still open after Cancel')
  assert.deepEqual(posts(h), [])
})

test('a failed stop rejects out of onConfirm, so the dialog can show the error', async () => {
  const { h, page } = await start({
    post: () => {
      throw new Error('502: claude stop failed')
    }
  })
  await openSession(page, S1)
  await click(control(page, /stop/i, 'Stop'))
  await assert.rejects(async () => theOpenDialog(page).props.onConfirm(), /claude stop failed/)
  assert.equal(posts(h).length, 1)
})

test('the stop dialog shows a hostile session name as text', async () => {
  const nasty = session({ id: 'a1b2c3d4', name: '<img src=x onerror=alert(1)> [x](http://evil.example)', folder: '/srv/<b>dev</b>' })
  const { h, page } = await start()
  frame(h, overviewOf(nasty))
  await settle()
  await openSession(page, nasty, [])
  await click(control(page, /stop/i, 'Stop'))
  const text = dialogText(page, theOpenDialog(page))
  assert.ok(text.includes(nasty.name) && text.includes(nasty.folder))
  noMarkup(page)
})

// --- permission requests of own sessions ---------------------------------------------------

test('an own session\'s open requests are asked when the view opens (a read) and shown as text with Allow and Deny', async () => {
  const { h, page } = await start({ permissions: () => [P1, P2] })
  await openSession(page, S1)
  page.check()
  assert.equal(permissionReads(h).length, 1)
  assert.ok([undefined, 'GET'].includes(permissionReads(h)[0].opts?.method), 'asking for requests is a read')
  const text = page.text()
  for (const part of ['Allow this command?', 'rm -rf build', 'the judge doubts a delete', 'Allow Write?', '/srv/dev/alpha/x.txt', 'a new file']) {
    assert.ok(text.includes(part), `the view does not show ${part}`)
  }
  assert.equal(controls(page, /allow/i).length, 2)
  assert.equal(controls(page, /deny/i).length, 2)
})

test('a request that names another session is not shown in this view', async () => {
  const { page } = await start({ permissions: () => [permission({ session: '99999999', request_id: 'req-x' })] })
  await openSession(page, S1)
  control(page, /send/i, 'Send') // the work view is up
  assert.equal(controls(page, /allow|deny/i).length, 0)
  assert.ok(!page.text().includes('rm -rf build'))
})

test('Allow opens a dialog with tool and input as text and posts nothing', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  await click(control(page, /allow/i, 'Allow'))
  page.check()
  const text = dialogText(page, theOpenDialog(page))
  assert.ok(text.includes('Bash') && text.includes('rm -rf build'), `the dialog does not show tool and input: ${text}`)
  assert.deepEqual(posts(h), [])
})

test('only the dialog\'s yes allows: it posts /answer with the request, allow and confirm true', async () => {
  const { h, page } = await start({ permissions: () => [P1, P2] })
  await openSession(page, S1)
  await click(controls(page, /allow/i)[1])
  assert.ok(dialogText(page, theOpenDialog(page)).includes('/srv/dev/alpha/x.txt'), 'the dialog is for the clicked request')
  await theOpenDialog(page).props.onConfirm()
  await settle()
  const [call] = posts(h)
  assert.equal(posts(h).length, 1)
  assert.equal(call.path, '/answer')
  assert.equal(call.opts.method, 'POST')
  assert.deepEqual(call.opts.body, { request_id: 'req-8', decision: 'allow', confirm: true })
})

test('Cancel of the allow dialog posts nothing', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  await click(control(page, /allow/i, 'Allow'))
  theOpenDialog(page).props.onClose()
  await settle()
  assert.deepEqual(dialogs(page), [])
  assert.deepEqual(posts(h), [])
})

test('Deny posts at once, with no dialog and no confirm', async () => {
  const { h, page } = await start({ permissions: () => [P1, P2] })
  await openSession(page, S1)
  await click(controls(page, /deny/i)[0])
  page.check()
  assert.deepEqual(dialogs(page), [], 'Deny needs no dialog')
  const [call] = posts(h)
  assert.equal(posts(h).length, 1)
  assert.equal(call.path, '/answer')
  assert.equal(call.opts.method, 'POST')
  assert.deepEqual(call.opts.body, { request_id: 'req-7', decision: 'deny' })
})

test('after an answer the view asks again and the answered request is gone', async () => {
  let open = [P1, P2]
  const { h, page } = await start({
    permissions: () => open,
    post: (path, body) => {
      open = open.filter(p => p.request_id !== body.request_id)
      return { status: 'ok', id: 'ev-1', decision: body.decision }
    }
  })
  await openSession(page, S1)
  await click(controls(page, /deny/i)[0])
  await settle()
  assert.ok(permissionReads(h).length >= 2, 'the view did not ask again after the answer')
  page.check()
  assert.equal(controls(page, /deny/i).length, 1)
  assert.ok(!page.text().includes('rm -rf build') && page.text().includes('/srv/dev/alpha/x.txt'))
})

test('a failed answer shows its message as text', async () => {
  const { page } = await start({
    permissions: () => [P1],
    post: () => {
      throw new Error('403: The request req-7 belongs to the session 3f9a1c20, which this Hermes did not start on box1 or no longer tracks')
    }
  })
  await openSession(page, S1)
  await click(control(page, /deny/i, 'Deny'))
  page.check()
  assert.ok(page.text().includes('belongs to the session 3f9a1c20, which this Hermes did not start'))
})

test('the view asks again when an overview frame shows the session changed, once, and not for a changed age', async () => {
  const { h, page } = await start({ permissions: () => [] })
  await openSession(page, S1)
  assert.equal(permissionReads(h).length, 1)
  frame(h, overviewOf(session({ ageS: 999 }), S2, S3))
  await settle()
  assert.equal(permissionReads(h).length, 1, 'a changed age is no change')
  frame(h, overviewOf(session({ state: 'blocked', waitingFor: 'permission prompt' }), S2, S3))
  await settle()
  assert.equal(permissionReads(h).length, 2, 'a session that now waits for a permission must be asked about')
})

test('request text is text: tool name, input and reason with markup stay text, also in the dialog', async () => {
  const hostile = permission({
    tool_name: '<b>Bash</b>', tool_input: { command: '<img src=x onerror=alert(1)> [x](http://evil.example)' },
    reason: '**why** <script>alert(2)</script>'
  })
  const { page } = await start({ permissions: () => [hostile] })
  await openSession(page, S1)
  page.check()
  const texts = page.textNodes().map(n => n.text).join('\n')
  for (const literal of ['<b>Bash</b>', '<img src=x onerror=alert(1)> [x](http://evil.example)', '**why** <script>alert(2)</script>']) {
    assert.ok(texts.includes(literal), `${literal} is not shown as a text child`)
  }
  noMarkup(page)
  await click(control(page, /allow/i, 'Allow'))
  assert.ok(dialogText(page, theOpenDialog(page)).includes('<img src=x onerror=alert(1)>'))
  noMarkup(page)
})

// --- followed and foreign sessions: the door stays shut (k46, k102) ------------------------------

for (const s of [S2, S3]) {
  test(`a ${s.tracking} session's view has no Allow, no Deny and no answer dialog, even if /permissions names it`, async () => {
    const offered = permission({ host: s.host, session: s.id, request_id: 'req-other', tool_input: { command: 'echo other' } })
    const { h, page } = await start({ permissions: () => [offered, P1] })
    await openSession(page, s)
    await click(control(page, /stop/i, 'Stop')) // the view is up and complete: a Stop is there, an answer is not
    theOpenDialog(page).props.onClose()
    await settle()
    page.check()
    assert.deepEqual(controls(page, /allow|deny|answer|permit|approve|grant/i), [], 'an answer control is offered')
    assert.deepEqual(dialogs(page), [])
    assert.deepEqual(posts(h), [])
  })
}

test('the overview list itself has no work controls: no input, no Send, no Stop, no Allow, no Deny', async () => {
  const { page } = await start({ permissions: () => [P1] })
  assert.deepEqual(page.elements().filter(e => INPUT_TYPES.has(e.type)), [])
  assert.deepEqual(controls(page, /send|stop|allow|deny/i), [])
})

test('back from the conversation ends it: no input, no dialog, no further read of permissions', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  await click(control(page, /stop/i, 'Stop'))
  const back = page.elements().find(e => typeof e.props.onClick === 'function' && /All sessions/.test(page.text(e)))
  assert.ok(back, 'no back control')
  await click(back)
  page.check()
  assert.deepEqual(page.elements().filter(e => INPUT_TYPES.has(e.type)), [])
  assert.deepEqual(dialogs(page), [])
  const reads = permissionReads(h).length
  frame(h, overviewOf(session({ state: 'blocked' }), S2, S3))
  h.clock.advance(60000)
  await settle()
  assert.equal(permissionReads(h).length, reads, 'the closed view still asks')
  assert.deepEqual(posts(h), [])
})

// --- review findings, 1st (k109) -----------------------------------------------------------
//
// Decisions of the test writer (not of the maintainer):
// - /send is posted with `timeoutMs` (ctx.rest option) of at least 340000: the backend's worst case measured by
//   the reviewer is ~340 s (listing ~30 s + wait 300 s + close ~9 s); the page uses 360 s.
// - The backend answers a send that did not go out as HTTP 200 with `status: 'not_sent'` and `error` (the unit
//   tests pin that). The page shows the error (or note) as text and KEEPS the typed words; on `sent` and
//   `replied` it clears them. An HTTP error (rejected request) keeps them as well.
// - A request of the tool `AskUserQuestion` (k55) has no Allow control. It has an answer field (an Input or
//   Textarea inside the request) with a submit control whose text matches /answer|reply|submit|deny/i and
//   contains no "send" (Send is the send box's). The submit posts `{ request_id, decision: 'deny', message:
//   <typed answer, as typed> }` and nothing else; with an empty or blank answer it posts nothing.
// - Any other request keeps Allow (via the dialog) and Deny; Deny may carry a message: an input inside the
//   request, whose typed text goes as `message` with Deny when it has a word in it; without a word the body
//   is the plain `{ request_id, decision: 'deny' }` (the earlier test).

const ASK = permission({
  id: 'ev-6', request_id: 'req-9', tool_name: 'AskUserQuestion', reason: 'the session asks the user',
  tool_input: { questions: [{ question: 'Welche Datenbank soll es sein?', options: [{ label: 'Postgres' }, { label: 'SQLite' }] }] }
})
const requestBox = (page, marker) => {
  const named = page.textNodes().find(n => n.text.includes(marker))
  assert.ok(named, `the page does not show "${marker}"`)
  let node = named.parent
  while (node && clickablesIn(node).length === 0) node = node.parent
  assert.ok(node, `"${marker}" is not in a request with controls`)
  return node
}
const typeInto = async (input, value) => {
  input.props.onChange({ target: { value }, currentTarget: { value } })
  await settle()
}

test('/send is posted with a timeoutMs above the backend worst case (340 s)', async () => {
  const { h, page } = await start({ post: () => ({ status: 'replied', reply: 'ok' }) })
  await openSession(page, S1)
  await type(page, 'hi')
  await click(control(page, /send/i, 'Send'))
  const [call] = posts(h)
  assert.equal(call.path, '/send')
  assert.equal(typeof call.opts.timeoutMs, 'number', '/send is posted without timeoutMs: the SDK default of 30 s would fail a send that went out')
  assert.ok(call.opts.timeoutMs >= 340000, `timeoutMs ${call.opts.timeoutMs} is below the backend worst case of 340000`)
})

test('a send the backend reports as not_sent shows the error as text and keeps the typed words', async () => {
  const { page } = await start({ post: () => ({ status: 'not_sent', host: 'box1', id: '3f9a1c20', error: 'sending not confirmed <b>x</b>' }) })
  await openSession(page, S1)
  await type(page, 'dieser Text darf nicht verloren gehen')
  await click(control(page, /send/i, 'Send'))
  page.check()
  assert.ok(page.textNodes().some(n => n.text.includes('sending not confirmed <b>x</b>')), 'the reason is not shown as text')
  assert.equal(inputOf(page).props.value, 'dieser Text darf nicht verloren gehen', 'the words were cleared although nothing went out')
})

test('after not_sent the same words can be sent again, and a reply then clears them', async () => {
  let answer = { status: 'not_sent', error: 'sending not confirmed' }
  const { h, page } = await start({ post: () => answer })
  await openSession(page, S1)
  await type(page, 'nochmal')
  await click(control(page, /send/i, 'Send'))
  answer = { status: 'replied', reply: 'jetzt da' }
  await click(control(page, /send/i, 'Send'))
  assert.equal(posts(h).length, 2)
  assert.deepEqual(posts(h)[1].opts.body, { host: 'box1', session: '3f9a1c20', text: 'nochmal' })
  assert.equal(inputOf(page).props.value, '')
})

test('a request of AskUserQuestion has no Allow, shows the question and offers an answer field', async () => {
  const { page } = await start({ permissions: () => [ASK] })
  await openSession(page, S1)
  page.check()
  assert.ok(page.text().includes('Welche Datenbank soll es sein?'), 'the question is not shown')
  assert.deepEqual(controls(page, /allow/i), [], 'an Allow the backend always refuses is offered')
  assert.equal(requestInputs(page).length, 1, 'no answer field in the request')
})

test('only AskUserQuestion loses Allow: another request next to it keeps it', async () => {
  const { page } = await start({ permissions: () => [P1, ASK] })
  await openSession(page, S1)
  assert.equal(controls(page, /allow/i).length, 1)
  assert.ok(clickablesIn(requestBox(page, 'rm -rf build')).some(c => /allow/i.test(page.text(c))))
  assert.ok(!clickablesIn(requestBox(page, 'Welche Datenbank')).some(c => /allow/i.test(page.text(c))))
})

test('the answer to a question is posted as deny with the typed answer as message', async () => {
  const { h, page } = await start({ permissions: () => [ASK] })
  await openSession(page, S1)
  const box = requestBox(page, 'Welche Datenbank')
  const [field] = descendants(box).filter(e => INPUT_TYPES.has(e.type))
  assert.ok(field, 'no answer field inside the request')
  await typeInto(field, '  Postgres, wegen JSON ')
  const submit = clickablesIn(requestBox(page, 'Welche Datenbank')).find(c => REQUEST_CONTROL.test(page.text(c)) && !/send/i.test(page.text(c)))
  assert.ok(submit, 'no submit control for the answer')
  await click(submit)
  const [call] = posts(h)
  assert.equal(posts(h).length, 1)
  assert.equal(call.path, '/answer')
  assert.equal(call.opts.method, 'POST')
  assert.deepEqual(call.opts.body, { request_id: 'req-9', decision: 'deny', message: '  Postgres, wegen JSON ' })
  assert.deepEqual(dialogs(page), [], 'a deny needs no dialog')
})

for (const blank of ['', '   \n ']) {
  test(`an empty answer (${JSON.stringify(blank)}) posts nothing`, async () => {
    const { h, page } = await start({ permissions: () => [ASK] })
    await openSession(page, S1)
    const box = requestBox(page, 'Welche Datenbank')
    const [field] = descendants(box).filter(e => INPUT_TYPES.has(e.type))
    assert.ok(field, 'no answer field inside the request')
    if (blank) await typeInto(field, blank)
    for (const c of clickablesIn(requestBox(page, 'Welche Datenbank'))) await click(c)
    assert.deepEqual(posts(h), [], 'an empty answer was posted')
  })
}

test('Deny of another request carries the typed message', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  const box = requestBox(page, 'rm -rf build')
  const [field] = descendants(box).filter(e => INPUT_TYPES.has(e.type))
  assert.ok(field, 'no optional message field inside the request')
  await typeInto(field, 'nicht im Build-Ordner')
  await click(clickablesIn(requestBox(page, 'rm -rf build')).find(c => /deny/i.test(page.text(c))))
  assert.deepEqual(posts(h).map(c => c.opts.body), [{ request_id: 'req-7', decision: 'deny', message: 'nicht im Build-Ordner' }])
})

test('Deny with a blank message field posts no message', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  const box = requestBox(page, 'rm -rf build')
  const [field] = descendants(box).filter(e => INPUT_TYPES.has(e.type))
  assert.ok(field, 'no optional message field inside the request')
  await typeInto(field, '  ')
  await click(clickablesIn(requestBox(page, 'rm -rf build')).find(c => /deny/i.test(page.text(c))))
  assert.deepEqual(posts(h).map(c => c.opts.body), [{ request_id: 'req-7', decision: 'deny' }])
})

test('Allow of another request still posts no message, even with text in its message field', async () => {
  const { h, page } = await start({ permissions: () => [P1] })
  await openSession(page, S1)
  const [field] = descendants(requestBox(page, 'rm -rf build')).filter(e => INPUT_TYPES.has(e.type))
  if (field) await typeInto(field, 'nur fuers Ablehnen')
  await click(control(page, /allow/i, 'Allow'))
  await theOpenDialog(page).props.onConfirm()
  await settle()
  assert.deepEqual(posts(h).map(c => c.opts.body), [{ request_id: 'req-7', decision: 'allow', confirm: true }])
})
