// The column beside the chat, the number in the status bar and the one feed they share with the page (card k159;
// docs/hermes-interfaces.md 8f.9). Run: node --test 'tests/desktop/*.test.mjs'
//
// Decisions of the test writer (not of the maintainer):
// - A contribution is mounted by rendering it, as the app does when it shows its area; unmounting stands for the app
//   taking it off the screen.
// - Unload is the `onDispose` callbacks. The harness's ctx does not clear timers or sockets by itself, so what stops
//   is what the plugin stops.
// - "Text only" means: the exact string is a text child, and no img, a, iframe or script node and no
//   dangerouslySetInnerHTML is on the screen.
// Not exercised: a real Desktop or Webapp (docking, width, drag, reload, the look in light and dark), real React,
// Windows.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

import { loadPlugin, makeCtx, pinConstant, pinText, settle, REPO } from './harness.mjs'
import { mount } from './fake-react.mjs'
import {
  NOW, button, click, findButtons, hostRow, inputs, norm, overviewOf, overviewOfHosts, session, withClock
} from './page.mjs'

const PANE = 'claude-code-sessions:column'
const PAGE_PATH = '/claude-sessions'
const AREA = {
  column: 'panes',
  waiting: 'statusBar.right',
  palette: 'palette',
  page: pinConstant('ROUTES_AREA'),
  nav: pinConstant('SIDEBAR_NAV_AREA')
}

/** The plugin, registered. `rest` is played: /permissions from `permissions()`, POSTs recorded, /overview from
 *  `overview()` (without one it fails, so that only frames bring data). `host(h)` is the app's `host`. */
async function boot({ permissions = () => [], overview = null, stored = {}, host = null } = {}) {
  const { plugin, sdkNames, source } = await loadPlugin()
  const h = makeCtx()
  const posts = []
  const reveals = []
  h.restHandler = async (path, opts) => {
    if (opts?.method === 'POST') {
      posts.push({ path, body: opts.body })
      return { status: 'ok' }
    }
    if (path === '/permissions') return { status: 'ok', permissions: permissions() }
    if (path.startsWith('/overview') && overview) return overview()
    if (path.startsWith('/transcript')) return { status: 'ok', entries: [], mark: 0, reset: false, omitted: false, more: false }
    throw new Error('no answer')
  }
  globalThis.__hccsHost = host ? host(h) : { navigate: p => h.navigations.push(p), revealPane: id => reveals.push(id) }
  h.ctx.storage.get = (k, fallback) => (k in stored ? stored[k] : fallback)
  h.ctx.storage.set = (k, v) => void (stored[k] = v)
  h.ctx.storage.remove = k => void delete stored[k]
  const disposers = []
  h.ctx.onDispose = fn => void disposers.push(fn)
  plugin.register(h.ctx)
  const contribution = id => h.contributions.find(c => c.id === id)
  const open = async id => {
    const found = contribution(id)
    assert.ok(found, `nothing registered as ${id}: ${h.contributions.map(c => c.id)}`)
    const view = mount(found.render())
    await settle()
    return view
  }
  return {
    h, posts, reveals, stored, sdkNames, source, contribution, open,
    unload: () => disposers.forEach(f => f()),
    send: async data => {
      h.activeSockets.forEach(s => s.send(data))
      await settle()
    }
  }
}

const paths = b => b.h.activeSockets.map(s => s.path)
const asked = (b, prefix = '/overview') => b.h.restCalls.filter(c => c.path.startsWith(prefix)).map(c => c.path)

const OWN = session({ id: 'aa', name: 'own approval', state: 'blocked', status: 'waiting', waitingFor: 'permission prompt' })
const OWN2 = session({ id: 'ab', name: 'own second', state: 'blocked', status: 'waiting', waitingFor: 'permission prompt' })
const ASKS = session({ id: 'ac', name: 'own question', state: 'blocked', status: 'waiting', waitingFor: 'input needed' })
const FOREIGN = session({ id: 'bb', name: 'foreign waits', tracking: 'foreign', state: 'blocked', status: 'waiting', waitingFor: 'input needed' })
const FOLLOWED = session({ id: 'bc', name: 'followed waits', tracking: 'followed', state: 'blocked', status: 'waiting', waitingFor: 'permission prompt' })
const BUSY = session({ id: 'cc', name: 'busy one', host: 'box2' })
const DONE = session({ id: 'dd', name: 'finished one', state: 'done', status: 'idle' })
const STOPPED = session({ id: 'de', name: 'stopped one', state: 'stopped', status: 'idle' })
const FAILED = session({ id: 'ee', name: 'failed one', state: 'failed', status: 'idle' })
const request = (s, over = {}) => ({
  request_id: `req-${s.id}`, host: s.host, session: s.id, tool_name: 'Bash', tool_input: { command: `ls /srv/${s.id}` },
  reason: 'why', ...over
})
/** A frame as the backend sends it: the overview and, without their content, the open requests. */
const frameOf = (sessions, requests = []) => ({
  ...overviewOf(...sessions),
  requests: requests.map(({ request_id, host, session, tool_name }) => ({ request_id, host, session, tool_name }))
})

const at = (text, needle) => {
  const i = text.indexOf(needle)
  assert.ok(i >= 0, `"${needle}" is not on the screen: ${text}`)
  return i
}
const openDialogs = view => view.elements().filter(e => e.type === 'ConfirmDialog' && e.props.open)
const slotButton = (view, slot) => view.elements().find(e => e.props['data-slot'] === slot)
const statusButton = bar => bar.elements().find(e => e.type === 'button')
const held = node => node.props['aria-disabled'] === true

// --- what is registered --------------------------------------------------------------------------

test('registering adds the column, the status item, the palette entry and the page, and runs nothing', async () => {
  const b = await boot()
  assert.deepEqual(b.h.contributions.map(c => [c.id, c.area]).sort(), [
    ['column', AREA.column], ['nav', AREA.nav], ['page', AREA.page], ['show-column', AREA.palette], ['waiting', AREA.waiting]
  ])
  assert.deepEqual(b.contribution('column').data, {
    placement: 'main', dock: { pane: 'workspace', pos: 'right' }, width: '300px', minWidth: '240px', maxWidth: '480px',
    uncloseable: true
  })
  assert.equal(b.contribution('waiting').order, 90)
  const palette = b.contribution('show-column').data
  assert.equal(typeof palette.run, 'function')
  assert.ok(palette.label.length > 0)
  assert.equal(b.h.sockets.length, 0)
  assert.equal(b.h.restCalls.length, 0)
  assert.equal(b.h.clock.active().length, 0)
})

test('the area ids written as literals are the ones of the pinned Hermes', () => {
  assert.equal(AREA.column, pinConstant('PANES_AREA'))
  assert.match(pinText('sdk/areas.ts'), /right: 'statusBar\.right'/)
  assert.match(pinText('app/command-palette/contrib.ts'), /PALETTE_AREA = 'palette'/)
})

// --- one feed ------------------------------------------------------------------------------------

test('column and status item share one standby socket and one fallback poll', async () => {
  const b = await boot({ overview: () => overviewOf(BUSY) })
  await withClock(b.h, async go => {
    await b.open('column')
    await b.open('waiting')
    assert.deepEqual(paths(b), ['/events?view=standby'])
    assert.deepEqual(asked(b), ['/overview?view=standby'])
    await go(15000)
    assert.deepEqual(asked(b), ['/overview?view=standby', '/overview?view=standby'], 'one question a tick, not one each')
  })
})

test('page, column and status item together are one socket, of the page; closing the page goes back to standby', async () => {
  const b = await boot({ overview: () => overviewOf(BUSY) })
  await withClock(b.h, async go => {
    const col = await b.open('column')
    const bar = await b.open('waiting')
    const page = await b.open('page')
    assert.deepEqual(paths(b), ['/events'])
    assert.equal(asked(b).at(-1), '/overview')
    let before = asked(b).length
    await go(15000)
    assert.deepEqual(asked(b).slice(before), ['/overview'])
    page.unmount()
    await settle()
    assert.deepEqual(paths(b), ['/events?view=standby'])
    before = asked(b).length
    await go(15000)
    assert.deepEqual(asked(b).slice(before), ['/overview?view=standby'])
    col.unmount()
    bar.unmount()
  })
})

test('frames that come keep the fallback quiet; after 30 s of silence it asks again, once a tick', async () => {
  const b = await boot()
  await withClock(b.h, async go => {
    await b.open('column')
    await b.open('waiting')
    await b.send(frameOf([BUSY]))
    const before = asked(b).length
    await go(30000)
    assert.equal(asked(b).length, before)
    await go(15000)
    assert.equal(asked(b).length, before + 1)
  })
})

test('the last one to leave ends the socket and every timer', async () => {
  const b = await boot()
  const col = await b.open('column')
  const bar = await b.open('waiting')
  const page = await b.open('page')
  page.unmount()
  col.unmount()
  await settle()
  assert.equal(b.h.activeSockets.length, 1, 'the status item is still there')
  assert.ok(b.h.clock.active().length > 0)
  bar.unmount()
  await settle()
  assert.equal(b.h.activeSockets.length, 0)
  assert.equal(b.h.clock.active().length, 0)
})

test('who joins later has the data at once, without a frame or an answer of its own', async () => {
  const b = await boot()
  await b.open('waiting')
  await b.send(frameOf([OWN, BUSY]))
  const col = mount(b.contribution('column').render())
  assert.ok(col.text().includes('busy one'), col.text())
  const page = mount(b.contribution('page').render())
  assert.ok(page.text().includes('own approval'), page.text())
})

test('unload ends socket and timers and nothing starts afterwards', async () => {
  const b = await boot({ overview: () => overviewOf(BUSY) })
  const col = await b.open('column')
  const bar = await b.open('waiting')
  const page = await b.open('page')
  b.unload()
  assert.equal(b.h.activeSockets.length, 0)
  assert.equal(b.h.clock.active().length, 0)
  const sockets = b.h.sockets.length
  const calls = asked(b).length
  page.unmount()
  col.unmount()
  bar.unmount()
  await b.open('waiting')
  await b.open('page')
  assert.equal(b.h.sockets.length, sockets)
  assert.equal(asked(b).length, calls)
  assert.equal(b.h.clock.active().length, 0)
})

// --- what the column shows -----------------------------------------------------------------------

test('approvals first, then questions, then working ones; finished, stopped and failed are not there', async () => {
  const b = await boot()
  const col = await b.open('column')
  await b.send(frameOf([BUSY, DONE, ASKS, STOPPED, FAILED, OWN]))
  const text = col.text()
  assert.ok(at(text, 'own approval') < at(text, 'own question'))
  assert.ok(at(text, 'own question') < at(text, 'busy one'))
  for (const s of [DONE, STOPPED, FAILED]) assert.ok(!text.includes(s.name), text)
  assert.match(norm(text), /Needs you 2/)
  assert.match(norm(text), /Working 1/)
})

test('followed and foreign waiting sessions show that they wait, say whose they are and have no answer controls', async () => {
  // also when a request of theirs is named: the controls are for sessions Hermes started (k46)
  const b = await boot({ permissions: () => [request(FOREIGN), request(FOLLOWED)] })
  const col = await b.open('column')
  await b.send(frameOf([FOREIGN, FOLLOWED], [request(FOREIGN), request(FOLLOWED)]))
  const text = col.text()
  at(text, 'foreign waits')
  at(text, 'followed waits')
  at(text, 'Started elsewhere')
  at(text, 'Followed by Hermes')
  for (const label of ['Allow…', 'Deny', 'Answer']) assert.equal(findButtons(col, label).length, 0, label)
  assert.equal(inputs(col).length, 0)
  assert.equal(asked(b, '/permissions').length, 0)
})

test('a request counts before the listing does: the listed session still says working', async () => {
  const still = { ...OWN, state: 'working', status: 'busy', waitingFor: null }
  const b = await boot({ permissions: () => [request(OWN)] })
  const col = await b.open('column')
  await b.send(frameOf([still]))
  assert.equal(findButtons(col, 'Deny').length, 0)
  await b.send(frameOf([still], [request(OWN)]))
  assert.match(col.text(), /Needs your approval/)
  assert.equal(findButtons(col, 'Deny').length, 1)
  assert.equal(findButtons(col, 'Allow…').length, 1)
})

test('a request of a session the listing lacks stands for the session, on an unreachable host too', async () => {
  const b = await boot({ permissions: () => [request(OWN)] })
  const col = await b.open('column')
  await b.send({ ...overviewOfHosts(hostRow('box1', [], { reachable: false, error: 'timed out' })), requests: [request(OWN)] })
  assert.match(col.text(), /Needs your approval/)
  assert.equal(findButtons(col, 'Deny').length, 1)
  at(col.text(), 'box1 does not answer.')
})

test('an unreachable host is named and the others still show their sessions', async () => {
  const b = await boot()
  const col = await b.open('column')
  await b.send(overviewOfHosts(hostRow('box7', [], { reachable: false, error: 'no route' }), hostRow('box2', [BUSY])))
  at(col.text(), 'box7 does not answer.')
  at(col.text(), 'busy one')
})

test('with nothing to show the column is one line', async () => {
  const b = await boot({ overview: () => new Promise(() => {}) }) // no answer yet
  const col = await b.open('column')
  const lines = () => col.textNodes().map(n => norm(n.text)).filter(Boolean)
  assert.deepEqual(lines(), ['Asking the hosts…'])
  await b.send(frameOf([DONE]))
  assert.deepEqual(lines(), ['No session waits or works.'])
  await b.send(overviewOfHosts())
  assert.deepEqual(lines(), ['No hosts yet.'])
})

test('before any data, a failed question is said', async () => {
  const b = await boot()
  const col = await b.open('column')
  at(col.text(), 'The hosts could not be asked.')
  at(col.text(), 'no answer')
})

test('long names and names with markup are plain text children', async () => {
  const name = `<img src=x onerror=alert(1)> **bold** [link](http://example.invalid) ${'x'.repeat(400)}`
  const host = '<b>box</b>'
  const b = await boot()
  const col = await b.open('column')
  await b.send(overviewOfHosts(
    hostRow(host, [{ ...FOREIGN, name, host }]),
    hostRow('<i>gone</i>', [], { reachable: false, error: 'down' })
  ))
  const texts = col.textNodes().map(n => n.text)
  assert.ok(texts.includes(name), 'the name is not one text child as it is')
  assert.ok(texts.some(t => t.includes(host)))
  assert.ok(texts.includes('<i>gone</i> does not answer.'))
  for (const e of col.elements()) {
    assert.ok(!['img', 'a', 'iframe', 'script'].includes(e.type), e.type)
    assert.equal(e.props.dangerouslySetInnerHTML, undefined)
  }
})

// --- answering -----------------------------------------------------------------------------------

test('Allow asks first: nothing is posted until the dialog says yes, and then with confirm true', async () => {
  const b = await boot({ permissions: () => [request(OWN)] })
  const col = await b.open('column')
  await b.send(frameOf([OWN], [request(OWN)]))
  await click(button(col, 'Allow…'))
  assert.equal(openDialogs(col).length, 1)
  assert.equal(b.posts.length, 0)
  await click(slotButton(col, 'dialog-cancel'))
  assert.equal(openDialogs(col).length, 0)
  assert.equal(b.posts.length, 0)
  await click(button(col, 'Allow…'))
  await click(slotButton(col, 'dialog-confirm'))
  assert.deepEqual(b.posts, [{ path: '/answer', body: { request_id: 'req-aa', decision: 'allow', confirm: true } }])
})

test('the open Allow dialog outlasts the request', async () => {
  let open = [request(OWN)]
  const b = await boot({ permissions: () => open })
  const col = await b.open('column')
  await b.send(frameOf([OWN], open))
  await click(button(col, 'Allow…'))
  open = []
  await b.send(frameOf([{ ...OWN, state: 'working', status: 'busy', waitingFor: null }]))
  assert.equal(openDialogs(col).length, 1)
})

test('a question of the session is answered, never allowed (k55)', async () => {
  const asking = request(ASKS, {
    tool_name: 'AskUserQuestion',
    tool_input: { questions: [{ question: 'Which port?', header: 'Port', options: [{ label: '80' }] }] }
  })
  const b = await boot({ permissions: () => [asking] })
  await withClock(b.h, async go => {
    const col = await b.open('column')
    await b.send(frameOf([ASKS], [asking]))
    await go(1000)
    assert.match(col.text(), /Has a question/)
    assert.equal(findButtons(col, 'Allow…').length, 0)
    const field = inputs(col)[0]
    assert.ok(field, 'no field for the answer')
    field.props.onChange({ target: { value: '8080' } })
    await settle()
    await click(button(col, 'Answer'))
    assert.deepEqual(b.posts, [{ path: '/answer', body: { request_id: 'req-ac', decision: 'deny', message: '8080' } }])
  })
})

// --- the hold on Deny ----------------------------------------------------------------------------

/** `go` moves time; `deny(name)` is the Deny of the session `name` (the one after its name on the screen). */
async function holding(sessions, open, body) {
  const b = await boot({ permissions: () => open.list })
  await withClock(b.h, async go => {
    const col = await b.open('column')
    await b.send(frameOf(sessions, open.list))
    const denies = () => findButtons(col, 'Deny')
    await body({ b, col, go, denies })
  })
}
const pressHeld = async (b, node) => {
  assert.ok(held(node), 'Deny is not held')
  const before = b.posts.length
  await click(node)
  assert.equal(b.posts.length, before, 'a held Deny posted')
}

test('Deny is held for 500 ms when the request first appears', async () => {
  await holding([OWN], { list: [request(OWN)] }, async ({ b, go, denies }) => {
    await pressHeld(b, denies()[0])
    await go(500)
    await click(denies()[0])
    assert.deepEqual(b.posts.map(p => p.body), [{ request_id: 'req-aa', decision: 'deny' }])
  })
})

test('Deny is held when another session comes on top', async () => {
  const open = { list: [request(OWN)] }
  await holding([OWN], open, async ({ b, go, denies }) => {
    await go(1000)
    assert.ok(!held(denies()[0]))
    const top = session({ id: 'ab', name: 'on top', host: 'box0', tracking: 'foreign', state: 'blocked', waitingFor: 'permission prompt' })
    await b.send(frameOf([top, OWN], open.list))
    await pressHeld(b, denies()[0])
    await go(500)
    assert.ok(!held(denies()[0]))
  })
})

test('Deny is held when a session above it leaves', async () => {
  const top = session({ id: 'ab', name: 'on top', host: 'box0', tracking: 'foreign', state: 'blocked', waitingFor: 'permission prompt' })
  const open = { list: [request(OWN)] }
  await holding([top, OWN], open, async ({ b, go, denies }) => {
    await go(1000)
    await b.send(frameOf([OWN], open.list))
    await pressHeld(b, denies()[0])
  })
})

test('Deny of a session is held when the requests of the one above it change, though the order stays', async () => {
  const open = { list: [request(OWN), request(OWN2)] }
  await holding([OWN, OWN2], open, async ({ b, go, denies }) => {
    await go(1000)
    assert.equal(denies().length, 2)
    assert.ok(!held(denies()[1]))
    open.list = [request(OWN), request(OWN, { request_id: 'req-more' }), request(OWN2)]
    await b.send(frameOf([OWN, OWN2], open.list))
    assert.equal(denies().length, 3)
    await pressHeld(b, denies()[2])
    await go(500)
    assert.ok(!held(denies()[2]))
  })
})

// --- to the page ---------------------------------------------------------------------------------

test('a click opens the session on the page, also on a page already there, and back leads to the overview', async () => {
  const b = await boot()
  const col = await b.open('column')
  await b.send(frameOf([FOREIGN, BUSY, DONE]))
  await click(findButtons(col, /foreign waits/)[0])
  assert.deepEqual(b.h.navigations, [PAGE_PATH])
  const page = await b.open('page')
  assert.equal(findButtons(page, 'All sessions').length, 1)
  assert.ok(page.text().includes('foreign waits') && !page.text().includes('finished one'), page.text())
  await click(findButtons(col, /busy one/)[0])
  assert.ok(page.text().includes('busy one') && !page.text().includes('foreign waits'), page.text())
  await click(button(page, 'All sessions'))
  assert.ok(page.text().includes('finished one'))
  page.unmount()
  const again = await b.open('page')
  assert.equal(findButtons(again, 'All sessions').length, 0, 'the choice was used up')
})

test('words typed for one session do not go along to the one chosen in the column', async () => {
  const b = await boot()
  const col = await b.open('column')
  await b.send(frameOf([FOREIGN, BUSY]))
  await click(findButtons(col, /foreign waits/)[0])
  const page = await b.open('page')
  inputs(page)[0].props.onChange({ target: { value: 'for the first only' } })
  await settle()
  await click(findButtons(col, /busy one/)[0])
  assert.equal(inputs(page)[0].props.value, '')
})

// --- status item ---------------------------------------------------------------------------------

test('the status item counts the waiting sessions, not working, failed or finished ones', async () => {
  const b = await boot()
  const bar = await b.open('waiting')
  await b.send(frameOf([OWN, FOREIGN, BUSY, FAILED, DONE]))
  assert.match(bar.text(), /2 waiting/)
  assert.equal(statusButton(bar).props['aria-label'], '2 Claude Code sessions wait for you')
  await b.send(frameOf([OWN, BUSY]))
  assert.equal(statusButton(bar).props['aria-label'], '1 Claude Code session waits for you')
  await b.send(frameOf([BUSY, DONE]))
  assert.ok(!/waiting/.test(bar.text()), bar.text())
  assert.ok(statusButton(bar), 'it stays: it is the way back to a hidden column')
})

test('a click on the status item reveals the column; so does the palette entry', async () => {
  const b = await boot()
  const bar = await b.open('waiting')
  await click(statusButton(bar))
  assert.deepEqual(b.reveals, [PANE])
  b.contribution('show-column').data.run()
  assert.deepEqual(b.reveals, [PANE, PANE])
  assert.equal(b.h.contributions.filter(c => c.id === 'column').length, 1, 'it was there: not added twice')
})

// --- it never opens itself; hidden stays hidden --------------------------------------------------

test('without a click the app is asked for nothing: no reveal, no undismiss, no navigation', async () => {
  const touched = []
  const host = () => new Proxy({}, { get: (_t, name) => (...args) => void touched.push([name, args]) })
  for (const stored of [{}, { columnHidden: true }]) {
    let open = []
    const b = await boot({ host, stored, permissions: () => open })
    await b.open('waiting')
    if (!stored.columnHidden) await b.open('column')
    open = [request(OWN)]
    await b.send(frameOf([OWN, FOREIGN, BUSY], open))
    await b.open('page')
    assert.deepEqual(touched, [])
    assert.equal(!!b.contribution('column'), !stored.columnHidden)
  }
})

test('the column\'s X hides it, that survives a new register, and the status item brings it back', async () => {
  const stored = {}
  const first = await boot({ stored })
  const col = await first.open('column')
  const bar = await first.open('waiting')
  await click(button(col, 'Hide this column'))
  assert.equal(first.contribution('column'), undefined)
  col.unmount()
  assert.deepEqual(paths(first), ['/events?view=standby'], 'the status item still has its feed')
  bar.unmount()

  const second = await boot({ stored })
  assert.equal(second.contribution('column'), undefined, 'hidden is remembered')
  await click(statusButton(await second.open('waiting')))
  assert.ok(second.contribution('column'))
  assert.deepEqual(second.reveals, [PANE])

  const third = await boot({ stored })
  assert.ok(third.contribution('column'), 'shown again is remembered too')
})

// --- an older Desktop ----------------------------------------------------------------------------

test('without host.revealPane the plugin registers, the page works and a reveal leads to the page', async () => {
  const b = await boot({ host: h => ({ navigate: p => h.navigations.push(p) }), stored: { columnHidden: true } })
  const bar = await b.open('waiting')
  await click(statusButton(bar))
  assert.ok(b.contribution('column'), 'the column is added again')
  assert.deepEqual(b.h.navigations, [PAGE_PATH])
  const page = await b.open('page')
  await b.send(frameOf([BUSY]))
  at(page.text(), 'busy one')
})

const OLDEST = 'v0.23.6'
function atOldest(path) {
  try {
    return execFileSync('git', ['-C', fileURLToPath(new URL('.dev/hermes-agent', REPO)), 'show', `${OLDEST}:${path}`],
      { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] })
  } catch {
    return null
  }
}

test('every name imported from the SDK is in the oldest supported Desktop, and no area constant is imported', async t => {
  const { sdkNames } = await loadPlugin()
  for (const name of ['PANES_AREA', 'STATUSBAR_AREAS', 'PALETTE_AREA']) assert.ok(!sdkNames.includes(name), name)
  const index = atOldest('apps/desktop/src/sdk/index.ts')
  if (index === null) return t.skip(`the pinned clone has no tag ${OLDEST}`)
  const code = index.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')
  const exported = new Set()
  for (const m of code.matchAll(/^export\s*\{([^}]*)\}/gm)) {
    for (const part of m[1].split(',')) exported.add(part.trim().split(/\s+as\s+/).at(-1))
  }
  for (const m of code.matchAll(/^export\s+(?:const|function|class|let)\s+(\w+)/gm)) exported.add(m[1])
  assert.deepEqual(sdkNames.filter(n => !exported.has(n)), [])
})
