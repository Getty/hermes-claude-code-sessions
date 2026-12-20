// The overview page of claude_code_sessions/desktop/plugin.js (card k106, docs/architecture.md 6.9,
// docs/hermes-interfaces.md 8f). Run: node --test tests/desktop/*.test.mjs (Node >= 24; the pin's Hermes is
// read from .dev/hermes-agent, `make dev-env`).
//
// The page is loaded the way Desktop's loader loads it (harness.mjs) and mounted on a small renderer with a
// fake plugin context. Not exercised: Electron, a real React, the real UI kit, the Webapp, Windows.
//
// Decisions of the test writer (not of the maintainer); the worker takes these:
// - The payload of `ctx.socket('/events')` frames and of `ctx.rest('/overview')` is the overview object of
//   tests/unit/test_overview.py: `{status, generatedAt, hosts: [{host, reachable, error, lastGoodAt,
//   sessions: [{id, name, host, folder, entry, state, status, waitingFor, startedAt, ageS, tracking,
//   sessionId, kind}]}]}`. A frame replaces what the page shows.
// - Nothing is opened or asked at `register` time (a socket held open is a viewer: the backend then runs
//   ssh). The page opens `ctx.socket('/events', ...)` when it mounts and disposes it when it unmounts.
// - Timers are the context's (`ctx.setInterval` / `ctx.setTimeout`), which the host clears on unload.
//   The fallback polls `ctx.rest('/overview')` every 15 s while no frame has arrived; a first fetch at
//   mount is allowed, the interval is exact. The page keeps that 15 s interval running and calls
//   `ctx.rest` on a tick only when no valid frame arrived in the last 30 s (the backend repeats the latest
//   frame every 10 s while the socket is open, so a quiet socket is a live one; docs/architecture.md 6.9).
// - Texts: the state, `waitingFor` and tracking (`own`, `followed`, `foreign`) are shown as their words
//   (any case), an unreachable host with a word like "unreachable" and its error text, the age as a number
//   with the unit of the largest part (seconds below a minute, minutes, hours: "45 s", "2 min", "1 h").
// - A page shows the rows of a host together under the host's name, hosts in the payload's order.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { basename } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

import { PACKAGE_DIR, codeOnly, loadPlugin, makeCtx, pinConstant, reservedPaths, settle, unsupportedImports } from './harness.mjs'
import { mount } from './fake-react.mjs'

const ROUTES_AREA = pinConstant('ROUTES_AREA')
const SIDEBAR_NAV_AREA = pinConstant('SIDEBAR_NAV_AREA')
const PATH = '/claude-sessions'

const session = (over) => ({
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
const DOWN = 'ssh: connect to host box2 port 22: Connection refused'
const OVERVIEW = {
  status: 'ok',
  generatedAt: 1796700125000,
  hosts: [
    { host: 'box1', reachable: true, error: null, lastGoodAt: 1796700125000, sessions: [S1, S2] },
    { host: 'box2', reachable: false, error: DOWN, lastGoodAt: 1796700000000, sessions: [] },
    { host: 'box3', reachable: true, error: null, lastGoodAt: 1796700125000, sessions: [S3] }
  ]
}

async function boot({ rest = async () => OVERVIEW } = {}) {
  const loaded = await loadPlugin()
  const h = makeCtx()
  h.restHandler = rest
  loaded.plugin.register(h.ctx)
  return { ...loaded, h }
}

function openPage(h) {
  const route = h.contributions.find(c => c.area === ROUTES_AREA)
  assert.ok(route, 'no ROUTES_AREA contribution')
  assert.equal(typeof route.render, 'function')
  return mount(route.render())
}

function indexOfText(page, needle) {
  return page.textNodes().findIndex(n => n.text.includes(needle))
}

/** The smallest element around the session's name that also holds its folder: its row. */
function rowOf(page, s) {
  const named = page.textNodes().find(n => n.text.includes(s.name))
  assert.ok(named, `the page does not show ${s.name}`)
  let node = named.parent
  while (node && !page.text(node).includes(s.folder)) node = node.parent
  assert.ok(node, `name and folder of ${s.name} are not shown together`)
  return node
}

// --- as the loader sees it -----------------------------------------------------------------

test('the file loads with the SDK and react as its only imports', async () => {
  const { source } = await loadPlugin()
  assert.deepEqual(unsupportedImports(source), [])
  assert.ok(source.includes('@hermes/plugin-sdk'))
})

test('the default export is a HermesPlugin whose id is the manifest name and whose name is the display label', async () => {
  const { plugin } = await loadPlugin()
  assert.equal(plugin.id, 'claude-code-sessions')
  assert.equal(plugin.name, 'Claude Code Sessions')
  assert.equal(typeof plugin.register, 'function')
  const manifest = JSON.parse(readFileSync(new URL('dashboard/manifest.json', PACKAGE_DIR), 'utf8'))
  assert.equal(manifest.name, plugin.id, 'ctx.rest builds /api/plugins/<id>: id must be the manifest name')
  assert.equal(manifest.label, plugin.name)
  // k129: the repository's package folder keeps its Python name; Hermes' folder name is made by the install
  assert.equal(basename(fileURLToPath(PACKAGE_DIR)), 'claude_code_sessions')
})

test('register adds the page and a sidebar entry that points to it', async () => {
  const { h } = await boot()
  const pages = h.contributions.filter(c => c.area === ROUTES_AREA)
  const navs = h.contributions.filter(c => c.area === SIDEBAR_NAV_AREA)
  assert.equal(pages.length, 1)
  assert.equal(navs.length, 1)
  assert.equal(pages[0].data.path, PATH)
  assert.match(PATH, /^\/[a-z0-9-]+$/, 'one segment, no params')
  assert.ok(!reservedPaths().includes(PATH), 'the app reserves this path')
  assert.equal(navs[0].data.path, PATH)
  assert.equal(navs[0].data.label, 'Claude Code Sessions')
  assert.ok(typeof navs[0].data.codicon === 'string' && navs[0].data.codicon.length > 0)
})

test('the page heading is the display label', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  assert.ok(page.text().includes('Claude Code Sessions'), 'no heading "Claude Code Sessions"')
  assert.ok(!page.text().includes('Claude sessions'), 'the old heading is still there')
})

test('the source never reaches for markup, markdown, the network or eval', async () => {
  const { source } = await loadPlugin()
  const code = codeOnly(source)
  for (const banned of [/dangerouslySetInnerHTML/, /innerHTML/, /outerHTML/, /insertAdjacentHTML/, /srcDoc/, /MessageTextContent/,
    /\beval\s*\(/, /new\s+Function/, /\bfetch\s*\(/, /XMLHttpRequest/, /new\s+WebSocket/, /document\.write/]) {
    assert.doesNotMatch(code, banned, `${banned} in plugin.js`)
  }
})

// --- nobody looks, nothing runs ------------------------------------------------------------

test('register opens no socket, asks nothing and starts no timer: nobody looks yet', async () => {
  const { h } = await boot()
  assert.equal(h.sockets.length, 0)
  assert.equal(h.restCalls.length, 0)
  assert.equal(h.clock.active().length, 0)
})

test('the page opens ctx.socket("/events") when it mounts and lets go of it, and of every timer, when it unmounts', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  assert.deepEqual(h.activeSockets.map(s => s.path), ['/events'])
  page.unmount()
  assert.equal(h.activeSockets.length, 0, 'a socket left open keeps the backend asking every host')
  assert.equal(h.clock.active().length, 0, 'a timer left running polls for a page nobody sees')
  const before = h.restCalls.length
  h.clock.advance(120000)
  await settle()
  assert.equal(h.restCalls.length, before)
})

// --- what the page shows -------------------------------------------------------------------

test('a frame shows one group per host in order, each with its sessions', async () => {
  const { h } = await boot({ rest: async () => { throw new Error('no rest answer') } })
  const page = openPage(h)
  await settle()
  h.sockets[0].send(OVERVIEW)
  await settle()
  page.check()
  const at = s => indexOfText(page, s)
  assert.ok(at('box1') >= 0 && at('box1') < at(S1.name), 'box1 comes before its sessions')
  assert.ok(at(S1.name) < at(S2.name) && at(S2.name) < at('box2'), 'its sessions come before the next host')
  assert.ok(at('box2') < at(DOWN) && at(DOWN) < at('box3') && at('box3') < at(S3.name))
})

test('each session row shows name, folder, state, waitingFor, age and tracking', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  h.sockets[0].send(OVERVIEW)
  await settle()
  const others = [S1, S2, S3]
  const expect = [
    [S1, [/working/i, /own/i, /\b2\s*(min|m)\b|2:05|125\s*s/i]],
    [S2, [/blocked/i, /permission prompt/i, /followed/i, /\b45\s*(s|sec)\b|0:45/i]],
    [S3, [/done/i, /foreign/i, /\b1\s*(h|hour)\b|1:02/i]]
  ]
  for (const [s, patterns] of expect) {
    const row = rowOf(page, s)
    const text = page.text(row)
    for (const p of patterns) assert.match(text, p, `${s.name}: ${p} in "${text}"`)
    for (const o of others.filter(o => o !== s)) assert.ok(!text.includes(o.name), `the row of ${s.name} also holds ${o.name}`)
  }
})

test('an unreachable host is shown as such with its error and the others stay', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  h.sockets[0].send(OVERVIEW)
  await settle()
  const text = page.text()
  assert.match(text, /unreachable|not reachable|nicht erreichbar/i)
  assert.ok(text.includes(DOWN))
  assert.ok(text.includes(S1.name) && text.includes(S3.name))
})

test('a later frame replaces what the page shows', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  h.sockets[0].send(OVERVIEW)
  await settle()
  h.sockets[0].send({ ...OVERVIEW, hosts: [{ ...OVERVIEW.hosts[0], sessions: [S1] }] })
  await settle()
  page.check()
  const text = page.text()
  assert.ok(text.includes(S1.name))
  assert.ok(!text.includes(S2.name) && !text.includes(S3.name) && !text.includes('box2'))
})

test('a frame that is not an overview changes nothing and breaks nothing', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  h.sockets[0].send(OVERVIEW)
  await settle()
  for (const junk of [null, undefined, 'x', 42, {}, { hosts: 'no' }, { hosts: [null, 3, { host: 7 }] }, []]) {
    h.sockets[0].send(junk)
    await settle()
    page.check()
  }
  assert.ok(page.text().includes(S1.name), 'the last good overview is still shown')
})

// --- session text is text ------------------------------------------------------------------

test('session text ends up as a text child: no markup, no markdown, no link, no image', async () => {
  const nasty = {
    name: '<img src=x onerror=alert(1)>',
    folder: '[link](http://evil.example/x)',
    waitingFor: '**bold** <script>alert(2)</script>'
  }
  const evil = session({ id: 'deadbeef', ...nasty, state: 'blocked' })
  const payload = {
    ...OVERVIEW,
    hosts: [
      { host: 'box1', reachable: true, error: null, lastGoodAt: 1, sessions: [evil] },
      { host: 'box2', reachable: false, error: '<b>down</b> [x](http://evil.example)', lastGoodAt: null, sessions: [] }
    ]
  }
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  h.sockets[0].send(payload)
  await settle()
  page.check()
  const texts = page.textNodes().map(n => n.text)
  for (const literal of [nasty.name, nasty.folder, nasty.waitingFor, '<b>down</b> [x](http://evil.example)']) {
    assert.ok(texts.some(t => t.includes(literal)), `${literal} is not a text child`)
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

// --- push first, the fallback second -------------------------------------------------------

test('with no frame the page asks ctx.rest("/overview") every 15 s, and shows the answer', async () => {
  const { h } = await boot()
  const page = openPage(h)
  await settle()
  assert.ok(h.restCalls.every(c => c.path === '/overview'))
  const n0 = h.restCalls.length
  h.clock.advance(14999)
  await settle()
  assert.equal(h.restCalls.length, n0, 'not before 15 s')
  h.clock.advance(1)
  await settle()
  assert.equal(h.restCalls.length, n0 + 1)
  h.clock.advance(15000)
  await settle()
  assert.equal(h.restCalls.length, n0 + 2)
  page.check()
  assert.ok(page.text().includes(S1.name) && page.text().includes(S3.name), 'the REST answer is shown')
})

/** Moves the page's timers and `Date.now` together, one second at a time, so that an implementation that
 *  measures the silence by the clock and one that counts its own timer ticks see the same time. */
function withClock(h, body) {
  const real = Date.now
  let t = 1796700125000
  Date.now = () => t
  const advance = async ms => {
    for (let left = ms; left > 0; left -= 1000) {
      t += Math.min(1000, left)
      h.clock.advance(Math.min(1000, left))
      await settle()
    }
  }
  return body(advance).finally(() => {
    Date.now = real
  })
}

test('while frames keep coming the page does not poll', async () => {
  const { h } = await boot()
  await withClock(h, async advance => {
    const page = openPage(h)
    await settle()
    h.sockets[0].send(OVERVIEW)
    await settle()
    const before = h.restCalls.length
    for (let i = 0; i < 12; i++) {
      await advance(10000) // the backend repeats the latest frame every 10 s while nothing changes
      h.sockets[0].send(OVERVIEW)
      await settle()
    }
    assert.equal(h.restCalls.length, before, '120 s of regular frames: no ctx.rest')
    page.check()
  })
})

test('after 30 s without a frame the page asks ctx.rest("/overview") again', async () => {
  const { h } = await boot()
  await withClock(h, async advance => {
    const page = openPage(h)
    await settle()
    h.sockets[0].send(OVERVIEW)
    await advance(10000)
    h.sockets[0].send(OVERVIEW)
    await settle()
    const before = h.restCalls.length
    await advance(29000)
    assert.equal(h.restCalls.length, before, 'not within 30 s of the last frame')
    await advance(31000) // 60 s after the last frame: the socket is gone for good
    assert.ok(h.restCalls.length > before, 'the page stayed frozen: no ctx.rest after 60 s of silence')
    assert.ok(h.restCalls.slice(before).every(c => c.path === '/overview'))
    page.check()
  })
})

test('a frame after the polling began stops the polling again', async () => {
  const { h } = await boot()
  await withClock(h, async advance => {
    const page = openPage(h)
    await settle()
    h.sockets[0].send(OVERVIEW)
    await settle()
    const first = h.restCalls.length
    await advance(60000)
    const polled = h.restCalls.length
    assert.ok(polled > first, 'the polling did not begin after 60 s without a frame')
    h.sockets[0].send(OVERVIEW) // the socket is back
    await settle()
    await advance(29000)
    assert.equal(h.restCalls.length, polled, 'a frame has come, the page is quiet again')
    for (let i = 0; i < 6; i++) {
      await advance(10000)
      h.sockets[0].send(OVERVIEW)
      await settle()
    }
    assert.equal(h.restCalls.length, polled, 'and stays quiet while frames keep coming')
    page.check()
  })
})

test('a failing poll shows its error, does not crash and is tried again', async () => {
  let up = false
  const { h } = await boot({ rest: async () => { if (!up) throw new Error('backend down'); return OVERVIEW } })
  const page = openPage(h)
  await settle()
  page.check()
  assert.match(page.text(), /backend down/)
  up = true
  h.clock.advance(15000)
  await settle()
  page.check()
  assert.ok(page.text().includes(S1.name))
})
