// The overview as tiles (cards k141, k112; docs/architecture.md 6.11 "Übersicht"). It replaces the two columns of
// k130. Run: node --test 'tests/desktop/*.test.mjs'
//
// Decisions of the test writer (not of the maintainer):
// - A host section is found by its heading (the host's name): the largest element around it that holds no
//   other host's heading. A tile is the one button that carries the session's name.
// - `waitingFor`: 'permission prompt' is an approval, 'input needed' a question (claude_code_sessions/watcher.py);
//   any other text on a blocked session is "Waiting".
// - "Last answer" and the ages: a whole number with the unit of the largest part, as before ("45 s", "2 min").
// Not exercised: a real browser (the grid, the marks and colours are CSS), Desktop, the Webapp, Windows.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { settle } from './harness.mjs'
import {
  NOW, buttons, click, deferred, frame, headings, hostRow, inputs, norm, openPage, overviewOfHosts, session,
  tile, visibleText, withClock, within
} from './page.mjs'

const DOWN = 'ssh: connect to host box3 port 22: Connection refused'
const S = (id, name, over) => session({ id, name, ...over })
const PERM = S('a0000001', 'Release notes', { state: 'blocked', status: 'idle', waitingFor: 'permission prompt', folder: '/home/ada/dev/shop-api', ageS: 180, startedAt: NOW - 180000 })
const WORK1 = S('a0000002', 'Fix flaky test', { tracking: 'own' })
const WORK2 = S('a0000003', 'Upgrade runtime', { tracking: 'followed', folder: '/Users/ada/dev/tools' })
const DONE = S('a0000004', 'Old migrations', { state: 'done', status: 'idle', ageS: 7300, startedAt: NOW - 7300000 })
const ASK = S('b0000001', 'Image cleanup', { host: 'box2', state: 'blocked', status: 'idle', waitingFor: 'input needed', folder: '/srv/images', ageS: 45, startedAt: NOW - 45000 })
const BUSY = S('b0000002', '', { host: 'box2', state: null, status: 'busy', tracking: 'foreign', folder: 'C:/Users/ada/dev/app' })
const STOP = S('b0000003', 'Deploy script', { host: 'box2', state: 'stopped', status: 'idle', tracking: 'foreign', folder: '/root/dev/deploy' })
const ALL = [PERM, WORK1, WORK2, DONE, ASK, BUSY, STOP]
const HOSTS = [
  hostRow('box1', [PERM, WORK1, WORK2, DONE]),
  hostRow('box2', [ASK, BUSY, STOP]),
  hostRow('box3', [], { reachable: false, error: DOWN, lastGoodAt: NOW - 14 * 60000 })
]
const OVERVIEW = overviewOfHosts(...HOSTS)

const show = (payload = OVERVIEW) => openPage({ overview: payload })

/** The section of a host: the largest element around its heading that holds no other heading of a host. */
function sectionOf(page, name, names = ['box1', 'box2', 'box3']) {
  const all = headings(page).filter(h => names.includes(norm(page.text(h))))
  const mine = all.find(h => norm(page.text(h)) === name)
  assert.ok(mine, `no heading "${name}"`)
  const others = all.filter(h => h !== mine)
  let node = mine
  while (node.parent && !others.some(o => within(node.parent, o))) node = node.parent
  return node
}
const sectionText = (page, name, names) => visibleText(page, sectionOf(page, name, names))
const filterButton = (page, word) => {
  const found = buttons(page).filter(b => new RegExp(`^${word} \\d+$`).test(norm(page.text(b))))
  assert.equal(found.length, 1, `expected one filter "${word} n", found ${found.length}`)
  return found[0]
}
const pick = async (page, word) => click(filterButton(page, word))
const shownNames = page => ALL.filter(s => s.name && page.text().includes(s.name)).map(s => s.name)

// --- heading, filter ------------------------------------------------------------------------

test('the heading is "Claude Code Sessions"', async () => {
  const { page } = await show()
  assert.ok(headings(page).some(h => norm(page.text(h)) === 'Claude Code Sessions'))
})

test('the filter is the SDK\'s segmented control: "All 7", "Needs you 2", "Working 3", All pressed', async () => {
  const { page } = await show()
  const options = ['All', 'Needs you', 'Working'].map(w => filterButton(page, w))
  assert.deepEqual(options.map(o => norm(page.text(o))), ['All 7', 'Needs you 2', 'Working 3'])
  assert.deepEqual(options.map(o => o.props['aria-pressed']), [true, false, false])
  for (const o of options) {
    let node = o
    while (node && node.props['data-slot'] !== 'segmented-control') node = node.parent
    assert.ok(node, 'the filter is not a SegmentedControl of the SDK')
  }
})

test('Needs you shows the approval and the question only, hosts without a hit go, and All brings them back', async () => {
  const { page } = await show()
  await pick(page, 'Needs you')
  assert.equal(filterButton(page, 'Needs you').props['aria-pressed'], true)
  assert.deepEqual(shownNames(page), [PERM.name, ASK.name])
  assert.ok(!headings(page).some(h => norm(page.text(h)) === 'box3'), 'a host without a hit stays')
  await pick(page, 'All')
  assert.deepEqual(shownNames(page), ALL.filter(s => s.name).map(s => s.name))
  assert.ok(headings(page).some(h => norm(page.text(h)) === 'box3'))
})

test('Working shows the working ones, also a busy session without a state', async () => {
  const { page } = await show()
  await pick(page, 'Working')
  assert.deepEqual(shownNames(page), [WORK1.name, WORK2.name])
  assert.ok(tile(page, BUSY), 'the busy session without a state is missing')
})

test('a filter without any hit says so in a sentence', async () => {
  const { page } = await show(overviewOfHosts(hostRow('box1', [DONE])))
  await pick(page, 'Needs you')
  assert.ok(visibleText(page).includes('Nothing needs you right now.'))
  assert.ok(!page.text().includes(DONE.name))
  await pick(page, 'Working')
  assert.ok(visibleText(page).includes('No session is working right now.'))
  assert.ok(!visibleText(page).includes('Nothing needs you right now.'))
})

test('the filter stays while frames come and the counts follow them', async () => {
  const { page, h } = await show()
  await pick(page, 'Needs you')
  frame(h, overviewOfHosts(hostRow('box1', [PERM, { ...WORK1, state: 'failed' }])))
  await settle()
  assert.equal(filterButton(page, 'Needs you').props['aria-pressed'], true)
  assert.equal(norm(page.text(filterButton(page, 'Needs you'))), 'Needs you 2')
  assert.equal(norm(page.text(filterButton(page, 'All'))), 'All 2')
  assert.deepEqual(shownNames(page), [PERM.name, WORK1.name])
})

// --- host sections ---------------------------------------------------------------------------

test('each host is a section under its name, in the payload order, with Connected or Unreachable and its count', async () => {
  const { page } = await show()
  const names = headings(page).map(h => norm(page.text(h))).filter(n => /^box\d$/.test(n))
  assert.deepEqual(names, ['box1', 'box2', 'box3'])
  assert.match(sectionText(page, 'box1'), /\bConnected\b/)
  assert.match(sectionText(page, 'box1'), /\b4 sessions\b/)
  assert.match(sectionText(page, 'box2'), /\b3 sessions\b/)
  assert.match(sectionText(page, 'box3'), /\bUnreachable\b/)
  assert.ok(!/\bConnected\b/.test(sectionText(page, 'box3')))
  for (const s of ALL.filter(s => s.name)) {
    assert.ok(within(sectionOf(page, s.host), tile(page, s)), `${s.name} is not under ${s.host}`)
  }
})

test('one session is "1 session"; a reachable host without any says "No sessions."', async () => {
  const { page } = await show(overviewOfHosts(hostRow('box1', [WORK1]), hostRow('box2', [])))
  assert.match(sectionText(page, 'box1'), /\b1 session\b/)
  assert.match(sectionText(page, 'box2'), /No sessions\./)
  assert.ok(!sectionText(page, 'box1').includes('No sessions.'))
})

// --- tiles -----------------------------------------------------------------------------------

test('a tile is a real button with state, age, name, folder and whose it is, and holds no control of its own', async () => {
  const { page } = await show()
  const expect = [
    [PERM, ['Needs your approval', '3 min', 'Release notes', '~/dev/shop-api', 'Started by Hermes']],
    [WORK2, ['Working', '2 min', 'Upgrade runtime', '~/dev/tools', 'Followed by Hermes']],
    [ASK, ['Has a question', '45 s', 'Image cleanup', '/srv/images', 'Started by Hermes']],
    [STOP, ['Stopped', '2 min', 'Deploy script', '~/dev/deploy', 'Started elsewhere']],
    [DONE, ['Finished', '2 h', 'Old migrations', '/srv/dev/alpha', 'Started by Hermes']]
  ]
  for (const [s, parts] of expect) {
    const t = tile(page, s)
    assert.ok(t.type === 'button', `${s.name}: the tile is a ${t.type}, not a native button`)
    assert.equal(typeof t.props.onClick, 'function')
    assert.ok(!t.props.disabled)
    const text = visibleText(page, t)
    for (const part of parts) assert.ok(text.includes(part), `${s.name}: "${part}" not in "${text}"`)
    const inner = page.elements().filter(e => e !== t && within(t, e))
    assert.ok(!inner.some(e => typeof e.props.onClick === 'function' || ['button', 'Button', 'a', 'input'].includes(e.type)), `${s.name}: a control inside the tile`)
  }
})

test('a session without a name is its id; a Windows home folder is ~ too', async () => {
  const { page } = await show()
  const text = visibleText(page, tile(page, BUSY))
  assert.ok(text.includes(BUSY.id) && text.includes('~/dev/app') && text.includes('Working'), text)
  assert.ok(!page.text().includes('C:/Users/ada'), 'the home path is on the overview')
  assert.ok(!page.text().includes('/home/ada') && !page.text().includes('/Users/ada'))
})

test('a folder that only looks like a home stays as it is', async () => {
  const { page } = await show(overviewOfHosts(hostRow('box1', [{ ...WORK1, folder: '/srv/home/ada/x' }, { ...WORK2, folder: '/rootfs/x' }])))
  assert.ok(page.text().includes('/srv/home/ada/x') && page.text().includes('/rootfs/x'))
})

const STATES = [
  [{ state: 'blocked', status: 'idle', waitingFor: 'permission prompt' }, 'Needs your approval', true],
  [{ state: 'blocked', status: 'waiting', waitingFor: 'input needed' }, 'Has a question', true],
  [{ state: 'blocked', status: 'idle', waitingFor: null }, 'Has a question', true],
  [{ state: 'blocked', status: 'waiting', waitingFor: null }, 'Waiting', true],
  [{ state: 'blocked', status: 'waiting', waitingFor: 'sandbox request' }, 'Waiting', true],
  [{ state: 'failed', status: 'idle' }, 'Failed', true],
  [{ state: 'working', status: 'idle' }, 'Working', false],
  [{ state: null, status: 'busy' }, 'Working', false],
  [{ state: 'done', status: 'idle' }, 'Finished', false],
  [{ state: 'stopped', status: 'idle' }, 'Stopped', false],
  [{ state: 'hibernating', status: 'idle' }, 'hibernating', false],
  [{ state: null, status: 'idle' }, 'idle', false]
]

for (const [over, word, needs] of STATES) {
  test(`${JSON.stringify(over)} is "${word}"${needs ? ' and needs you' : ''}`, async () => {
    const s = session({ name: 'The one', ...over })
    const { page } = await show(overviewOfHosts(hostRow('box1', [s])))
    const text = visibleText(page, tile(page, s))
    assert.ok(text.includes(word), `"${word}" not in "${text}"`)
    assert.equal(norm(page.text(filterButton(page, 'Needs you'))), `Needs you ${needs ? 1 : 0}`)
  })
}

test('per host: approval, question, waiting, failed, working, then the rest in the list\'s order', async () => {
  const of = (name, over) => S(name, name, over)
  const list = [
    of('rest-done', { state: 'done', status: 'idle' }),
    of('working', {}),
    of('failed', { state: 'failed', status: 'idle' }),
    of('rest-stopped', { state: 'stopped', status: 'idle' }),
    of('waiting', { state: 'blocked', status: 'waiting' }),
    of('question', { state: 'blocked', status: 'idle', waitingFor: 'input needed' }),
    of('approval', { state: 'blocked', status: 'idle', waitingFor: 'permission prompt' })
  ]
  const { page } = await show(overviewOfHosts(hostRow('box1', list)))
  const order = buttons(page).map(b => list.find(s => page.text(b).includes(s.name))?.name).filter(Boolean)
  assert.deepEqual(order, ['approval', 'question', 'waiting', 'failed', 'working', 'rest-done', 'rest-stopped'])
})

test('a click on a tile opens that session', async () => {
  const { page, h } = await show()
  h.restHandler = async path => (path === '/permissions' ? { permissions: [] } : { entries: [], mark: 0 })
  await click(tile(page, ASK))
  const read = h.restCalls.find(c => c.path.startsWith('/transcript'))
  assert.ok(read, 'no read of the conversation')
  assert.equal(new URL(read.path, 'http://page.test').searchParams.get('session'), ASK.id)
})

// --- unreachable -----------------------------------------------------------------------------

/** The raw error is not on the screen until "Details" (a button, or the summary of a <details>) is opened. */
async function behindDetails(page, raw) {
  assert.ok(!visibleText(page).includes(raw), 'the raw error is on the screen before "Details"')
  const summary = page.elements().find(e => e.type === 'summary' && norm(page.text(e)) === 'Details')
  if (summary) {
    assert.equal(summary.parent.type, 'details')
    assert.ok(!summary.parent.props.open)
    assert.ok(page.text(summary.parent).includes(raw), 'the error is not in the Details')
    return
  }
  const open = buttons(page).find(b => norm(page.text(b)) === 'Details')
  assert.ok(open, 'no "Details"')
  await click(open)
  assert.ok(visibleText(page).includes(raw), '"Details" shows no error')
}

test('an unreachable host says it in a sentence with the last answer; the raw error is behind Details', async () => {
  const { page } = await show()
  const text = sectionText(page, 'box3')
  assert.ok(text.includes('This host does not answer. Last answer 14 min ago.'), text)
  assert.ok(!text.includes('No sessions.'))
  await behindDetails(page, DOWN)
})

test('a host that never answered says so', async () => {
  const { page } = await show(overviewOfHosts(hostRow('box3', [], { reachable: false, error: DOWN, lastGoodAt: null })))
  assert.ok(visibleText(page).includes('This host does not answer. It has not answered yet.'))
  await behindDetails(page, DOWN)
})

test('the error of a host is text: no markup, no link', async () => {
  const evil = '<b>down</b> [x](http://evil.example) <img src=x onerror=alert(1)>'
  const { page } = await show(overviewOfHosts(hostRow('box3', [], { reachable: false, error: evil, lastGoodAt: null })))
  await behindDetails(page, evil)
  assert.ok(page.textNodes().some(n => n.text.includes(evil)))
  assert.ok(!page.elements().some(e => ['a', 'img', 'script'].includes(e.type) || 'dangerouslySetInnerHTML' in e.props))
})

// --- empty and loading -----------------------------------------------------------------------

test('no hosts: "No hosts yet." and that Hermes can be asked to take one up', async () => {
  const { page } = await show(overviewOfHosts())
  const text = visibleText(page)
  assert.ok(text.includes('No hosts yet.'), text)
  assert.match(text, /ask hermes[^.]*host/i)
  assert.ok(!text.includes('No sessions.'))
})

test('before the first data: a labelled loader, not a text; it goes when the data comes', async () => {
  const slow = deferred()
  const { page, h } = await openPage({ rest: () => slow.promise })
  const loaders = () => page.elements().filter(e => ['loader', 'skeleton'].includes(e.props['data-slot']))
  const found = loaders()
  assert.ok(found.length >= 1, 'no Loader or Skeleton while nothing has come yet')
  const labelled = found.some(e => {
    for (let n = e; n; n = n.parent) if (n.props['aria-label']) return true
    return false
  })
  assert.ok(labelled, 'the loader has no aria-label')
  const words = page.textNodes().filter(n => {
    for (let p = n.parent; p; p = p.parent) if (/^h\d$/.test(p.type) || p.type === 'button') return false
    return true
  })
  assert.ok(norm(words.map(n => n.text).join(' ')).length <= 30, `a wall of text while loading: ${words.map(n => n.text)}`)
  frame(h, OVERVIEW)
  await settle()
  assert.deepEqual(loaders(), [])
  assert.deepEqual(inputs(page), [])
})

// --- age (k112) ------------------------------------------------------------------------------

const young = overviewOfHosts(
  hostRow('box1', [session({ name: 'Young', ageS: 55, startedAt: NOW - 55000 })]),
  hostRow('box3', [], { reachable: false, error: DOWN, lastGoodAt: NOW - 115000 })
)

test('a repeated frame does not make an age or a last answer go backwards', async () => {
  const { page, h } = await openPage()
  await withClock(h, async advance => {
    frame(h, young)
    await settle()
    assert.match(visibleText(page), /\b55 s\b/)
    assert.match(visibleText(page), /Last answer 1 min ago/)
    await advance(31000)
    assert.match(visibleText(page), /\b1 min\b.*Young|Young.*\b1 min\b/, 'the age does not move on between frames')
    frame(h, structuredClone(young)) // the backend repeats the same data
    await settle()
    assert.ok(!/\b55 s\b/.test(visibleText(page)), 'the age went backwards on a repeated frame')
    assert.match(visibleText(page), /Last answer 2 min ago/)
  })
})

test('a newer frame counts from its own generatedAt', async () => {
  const { page, h } = await openPage()
  await withClock(h, async advance => {
    frame(h, young)
    await advance(31000)
    frame(h, { ...young, generatedAt: NOW + 31000, hosts: [hostRow('box1', [session({ name: 'Young', ageS: 3600, startedAt: NOW + 31000 - 3600000 })])] })
    await settle()
    assert.match(visibleText(page), /\b1 h\b/)
  })
})

// --- an overtaken /overview answer (k112) ----------------------------------------------------

const OLD = overviewOfHosts(hostRow('box1', [session({ name: 'Old picture' })]))
const NEW = { ...overviewOfHosts(hostRow('box1', [session({ name: 'New picture' })])), generatedAt: NOW + 5000 }

test('an /overview answer that a socket frame overtook is dropped', async () => {
  const slow = deferred()
  const { page, h } = await openPage({ rest: () => slow.promise })
  frame(h, NEW)
  await settle()
  slow.resolve(OLD)
  await settle()
  assert.ok(page.text().includes('New picture'))
  assert.ok(!page.text().includes('Old picture'), 'the older answer replaced the newer frame')
})

test('an /overview failure that a socket frame overtook shows no error', async () => {
  const slow = deferred()
  const { page, h } = await openPage({ rest: () => slow.promise })
  frame(h, NEW)
  await settle()
  slow.reject(new Error('gateway timed out'))
  await settle()
  assert.ok(page.text().includes('New picture') && !page.text().includes('gateway timed out'))
})

// --- theme only ------------------------------------------------------------------------------

test('no colour of its own: none in inline styles, no palette or arbitrary colour classes', async () => {
  const { page } = await show()
  for (const el of page.elements()) {
    for (const [k, v] of Object.entries(el.props.style ?? {})) {
      assert.ok(!/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(|oklch\(|oklab\(/i.test(String(v)), `${el.type} inline style ${k}: ${v}`)
      if (/colou?r|background/i.test(k)) assert.match(String(v), /^(var\(--|color-mix\(|transparent$|currentColor$|inherit$)/, `${el.type} ${k}: ${v}`)
    }
    for (const c of String(el.props.className ?? '').split(/\s+/)) {
      assert.ok(!/^(text|bg|border|divide|ring|fill|stroke)-(\[#|\[rgb|(red|blue|green|yellow|orange|amber|gray|slate|zinc|neutral|stone|black|white)\b)/.test(c), `${el.type} class ${c}`)
    }
  }
})

// --- blocked, and nothing says why (cards k141, k142) ------------------------------------------
// Neither `status` nor `waitingFor`: a foreign session is "Waiting" without asking for the reader; an own or
// followed one asks for them.

const SILENT = { state: 'blocked', status: null, waitingFor: null }

for (const [tracking, needs] of [['own', true], ['followed', true], ['foreign', false]]) {
  test(`blocked without status and waitingFor, ${tracking}: "Waiting"${needs ? ' and needs you' : ', not under "Needs you"'}`, async () => {
    const s = session({ name: 'The one', tracking, ...SILENT })
    const { page } = await show(overviewOfHosts(hostRow('box1', [s])))
    const text = visibleText(page, tile(page, s))
    assert.ok(text.includes('Waiting'), `"Waiting" not in "${text}"`)
    assert.equal(norm(page.text(filterButton(page, 'Needs you'))), `Needs you ${needs ? 1 : 0}`)
    assert.equal(norm(page.text(filterButton(page, 'Working'))), 'Working 0')
    await pick(page, 'Needs you')
    assert.equal(page.text().includes(s.name), needs)
    assert.equal(visibleText(page).includes('Nothing needs you right now.'), !needs)
  })
}

test('a foreign session blocked without a reason comes after the working ones, with the rest in the list\'s order', async () => {
  const of = (name, over) => S(name, name, over)
  const list = [
    of('rest-done', { state: 'done', status: 'idle' }),
    of('silent-foreign', { ...SILENT, tracking: 'foreign' }),
    of('rest-stopped', { state: 'stopped', status: 'idle' }),
    of('working', {}),
    of('failed', { state: 'failed', status: 'idle' }),
    of('silent-own', { ...SILENT })
  ]
  const { page } = await show(overviewOfHosts(hostRow('box1', list)))
  const order = buttons(page).map(b => list.find(s => page.text(b).includes(s.name))?.name).filter(Boolean)
  assert.deepEqual(order, ['silent-own', 'failed', 'working', 'rest-done', 'silent-foreign', 'rest-stopped'])
})
