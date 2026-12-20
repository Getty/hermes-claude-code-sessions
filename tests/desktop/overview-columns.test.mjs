// The overview in two columns (card k130, part 2 of k128). Run: node --test tests/desktop/*.test.mjs
//
// Design [Vorschlag, k128] -- the main agent's choice, not the maintainer's requirement; the worker takes it:
// - Per host one block of two columns. Left a host cell of fixed width: status dot, host name, the session
//   count or the "unreachable" badge. Right one row per agent: the existing session row (name, id, tracking,
//   waitingFor, folder, entry, state, age); click, Enter and Space still open the conversation. The host cell
//   stretches over the rows of its host with flex (the block is a flex row, the cell is not a table row-span).
// - From two agents up the host name is written upright, reading bottom to top: the element carrying the name
//   has the inline style `writingMode: 'vertical-rl'` and `transform: 'rotate(180deg)'` (inline, because Desktop
//   loads the plugin uncompiled and its compiled Tailwind may lack arbitrary classes like `[writing-mode:...]`).
//   With zero or one agent the name is horizontal (no vertical writing mode, no rotation). The full name stays
//   readable: no `truncate` / `text-ellipsis` / `overflow-hidden` on it and a `title` carrying the name.
// - A host without sessions shows "No sessions." in the right column; an unreachable host keeps its error text
//   and "last answer ... ago" in the right column; their host cells are like the others (name horizontal).
// - Hosts keep the payload order, rows keep the host's session order.
// - Colours only through theme classes: no `color`, `background`, `#hex`, `rgb(` in any inline style.
//
// How these tests find things (the structure they pin, written down so the worker can match it):
// - the name element: the element that has the host name as a text child of its own;
// - the host cell: the nearest ancestor of the name element (or the name element itself) with an inline
//   `style.width` (the fixed width: the same value for every host); the block: the cell's parent, a flex
//   container (class `flex`, not `grid`, not `table`) that does not centre or top-align its children
//   (`items-start|center|end`), so the cell stretches; the right column: what in the block is not the cell.
//
// Not exercised: a real browser (the vertical text and the stretching are CSS, only their props are
// checked), Desktop, the Webapp, Windows.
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
const A1 = session({ id: 'a1a1a1a1', name: 'Alpha one', folder: '/srv/a1' })
const A2 = session({ id: 'a2a2a2a2', name: 'Alpha two', folder: '/srv/a2', state: 'blocked', waitingFor: 'permission prompt', tracking: 'followed', entry: 'beta', ageS: 45 })
const A3 = session({ id: 'a3a3a3a3', name: 'Alpha three', folder: '/srv/a3', state: 'done', tracking: 'foreign', entry: null, ageS: 3725 })
const B1 = session({ id: 'b1b1b1b1', name: 'Bravo only', host: 'solo', folder: '/srv/b1' })
const DOWN = 'ssh: connect to host dead port 22: Connection refused'
const LONG = 'a-very-long-host-name-that-must-not-be-cut-off.example.invalid'
const L1 = session({ id: 'c1c1c1c1', name: 'Long one', host: LONG, folder: '/srv/l1' })
const L2 = session({ id: 'c2c2c2c2', name: 'Long two', host: LONG, folder: '/srv/l2' })

const host = (name, sessions, over = {}) => ({ host: name, reachable: true, error: null, lastGoodAt: 1796700125000, sessions, ...over })
const OVERVIEW = {
  status: 'ok',
  generatedAt: 1796700125000,
  hosts: [
    host('trio', [A1, A2, A3]),
    host('solo', [B1]),
    host('empty', []),
    host('dead', [], { reachable: false, error: DOWN, lastGoodAt: 1796700000000 }),
    host(LONG, [L1, L2])
  ]
}

async function show(payload = OVERVIEW) {
  const loaded = await loadPlugin()
  const h = makeCtx()
  h.restHandler = async () => {
    throw new Error('no rest answer')
  }
  loaded.plugin.register(h.ctx)
  const route = h.contributions.find(c => c.area === ROUTES_AREA)
  assert.ok(route, 'no ROUTES_AREA contribution')
  const page = mount(route.render())
  await settle()
  h.sockets[0].send(payload)
  await settle()
  page.check()
  return { page, h }
}

const classes = el => String(el.props.className ?? '').split(/\s+/).filter(Boolean)
const styleOf = el => (el.props.style && typeof el.props.style === 'object' ? el.props.style : {})
const hasWidth = el => styleOf(el).width !== undefined && styleOf(el).width !== null && styleOf(el).width !== ''

/** The element with the host name as a text child of its own (exactly the name, apart from whitespace). */
function nameElement(page, name) {
  const found = page.textNodes().filter(n => n.text.trim() === name)
  assert.equal(found.length, 1, `expected exactly one element with "${name}" as its own text, found ${found.length}`)
  return found[0].parent
}

/** The host cell: the name element or its nearest ancestor with an inline fixed width. */
function cellOf(page, name) {
  let node = nameElement(page, name)
  while (node && !hasWidth(node)) node = node.parent
  assert.ok(node, `the name "${name}" is in no element with an inline style.width: no fixed-width host cell`)
  return node
}

function blockOf(page, name) {
  const cell = cellOf(page, name)
  assert.ok(cell.parent, `the host cell of "${name}" has no parent block`)
  return cell.parent
}

const within = (root, node) => {
  for (let n = node; n; n = n.parent) if (n === root) return true
  return false
}

/** The right column's text: the block's text without the cell's. */
const rightText = (page, block, cell) =>
  block.children.filter(c => c !== cell).map(c => page.text(c)).join(' ')

/** The smallest element holding both the session's name and folder: its row. */
function rowOf(page, s) {
  const named = page.textNodes().find(n => n.text.includes(s.name))
  assert.ok(named, `the page does not show ${s.name}`)
  let node = named.parent
  while (node && !page.text(node).includes(s.folder)) node = node.parent
  assert.ok(node, `name and folder of ${s.name} are not shown together`)
  return node
}


// --- the block: two columns -----------------------------------------------------------------

test('each host is one flex block: a fixed-width host cell beside the right column', async () => {
  const { page } = await show()
  for (const h of OVERVIEW.hosts) {
    const cell = cellOf(page, h.host)
    const block = blockOf(page, h.host)
    assert.ok(classes(block).includes('flex'), `the block of ${h.host} is not a flex container (class "${block.props.className}")`)
    assert.ok(!classes(block).some(c => /^(grid|table|inline-grid)$/.test(c)), `the block of ${h.host} is a grid or table`)
    assert.ok(!classes(block).some(c => /^items-(start|center|end|baseline)$/.test(c)) || classes(cell).includes('self-stretch'),
      `the host cell of ${h.host} would not stretch over its rows`)
    assert.ok(!classes(cell).some(c => /^self-(start|center|end|baseline)$/.test(c)), `the host cell of ${h.host} aligns itself instead of stretching`)
    assert.ok(block.children.length >= 2 && block.children.includes(cell), `${h.host}: the cell has no sibling column`)
  }
})

test('every host cell has the same fixed width and does not shrink', async () => {
  const { page } = await show()
  const widths = OVERVIEW.hosts.map(h => styleOf(cellOf(page, h.host)).width)
  assert.ok(widths.every(w => w === widths[0]), `host cells differ in width: ${JSON.stringify(widths)}`)
  assert.ok(typeof widths[0] === 'number' || /^\d+(\.\d+)?(px|rem|em|ch)$/.test(widths[0]), `not a fixed width: ${widths[0]}`)
  for (const h of OVERVIEW.hosts) {
    const c = cellOf(page, h.host)
    const stays = styleOf(c).flexShrink === 0 || styleOf(c).flexShrink === '0' || classes(c).includes('shrink-0')
    assert.ok(stays, `the cell of ${h.host} may shrink below its width (no flexShrink 0 / shrink-0)`)
  }
})

test('the host cell holds the status dot, the name and the count or the unreachable badge; the rows are not in it', async () => {
  const { page } = await show()
  const counts = { trio: /3 sessions/, solo: /1 session\b/, empty: /0 sessions/, [LONG]: /2 sessions/ }
  for (const h of OVERVIEW.hosts) {
    const cell = cellOf(page, h.host)
    const text = page.text(cell)
    const inside = [cell, ...page.elements().filter(e => within(cell, e))]
    assert.ok(inside.some(e => e.type === 'StatusDot'), `${h.host}: no status dot in the host cell`)
    assert.ok(text.includes(h.host))
    if (h.reachable) assert.match(text, counts[h.host], `${h.host}: session count in the host cell, got "${text}"`)
    else assert.match(text, /unreachable/i, `${h.host}: unreachable badge in the host cell`)
    for (const s of h.sessions) assert.ok(!text.includes(s.name), `a session row of ${h.host} sits inside its host cell`)
    assert.ok(!text.includes('No sessions.') && !text.includes(DOWN), `${h.host}: right-column text sits in the host cell`)
  }
})

test('the right column of a host holds one distinct row per agent, in the host order, and no row of another host', async () => {
  const { page } = await show()
  for (const h of OVERVIEW.hosts) {
    const cell = cellOf(page, h.host)
    const block = blockOf(page, h.host)
    const rows = h.sessions.map(s => rowOf(page, s))
    assert.equal(new Set(rows).size, rows.length, `${h.host}: two agents share one row element`)
    for (const [i, s] of h.sessions.entries()) {
      assert.ok(within(block, rows[i]) && !within(cell, rows[i]), `the row of ${s.name} is not in the right column of ${h.host}`)
      const t = page.text(rows[i])
      for (const o of OVERVIEW.hosts.flatMap(x => x.sessions).filter(x => x !== s)) assert.ok(!t.includes(o.name), `the row of ${s.name} also holds ${o.name}`)
    }
    const right = rightText(page, block, cell)
    const at = h.sessions.map(s => right.indexOf(s.name))
    assert.ok(at.every(i => i >= 0) && [...at].sort((a, b) => a - b).join() === at.join(), `${h.host}: rows out of order (${at})`)
    for (const o of OVERVIEW.hosts.filter(x => x !== h).flatMap(x => x.sessions)) {
      assert.ok(!right.includes(o.name), `the block of ${h.host} also shows ${o.name}`)
    }
  }
})

test('the row keeps name, id, tracking, waitingFor, folder, entry, state and age', async () => {
  const { page } = await show()
  const t = s => page.text(rowOf(page, s))
  assert.match(t(A2), /Alpha two/); assert.match(t(A2), /a2a2a2a2/); assert.match(t(A2), /followed/i)
  assert.match(t(A2), /waiting for permission prompt/i); assert.match(t(A2), /\/srv\/a2/); assert.match(t(A2), /entry beta/)
  assert.match(t(A2), /blocked/i); assert.match(t(A2), /45 s/)
  assert.match(t(A3), /foreign/i); assert.match(t(A3), /done/i); assert.match(t(A3), /1 h/)
  assert.ok(!/entry/.test(t(A3)), 'an agent without an entry shows no entry')
})

test('hosts keep the payload order, one block each, one after the other', async () => {
  const { page } = await show()
  const blocks = OVERVIEW.hosts.map(h => blockOf(page, h.host))
  assert.equal(new Set(blocks).size, blocks.length, 'two hosts share one block')
  const all = page.elements()
  const idx = blocks.map(b => all.indexOf(b))
  assert.ok(idx.every((i, k) => i >= 0 && (k === 0 || idx[k - 1] < i)), `blocks out of payload order: ${idx}`)
  for (const [k, b] of blocks.entries()) {
    for (const [j, o] of blocks.entries()) if (j !== k) assert.ok(!within(b, o), `block ${k} contains block ${j}`)
  }
})

// --- the name: upright from two agents up ----------------------------------------------------

test('from two agents up the host name is written upright, reading bottom to top, as inline style', async () => {
  const { page } = await show()
  for (const name of ['trio', LONG]) {
    const style = styleOf(nameElement(page, name))
    assert.equal(style.writingMode, 'vertical-rl', `${name}: inline style.writingMode`)
    assert.equal(style.transform, 'rotate(180deg)', `${name}: inline style.transform`)
  }
})

test('with zero or one agent the name is horizontal: no vertical writing mode, no rotation', async () => {
  const { page } = await show()
  for (const name of ['solo', 'empty', 'dead']) {
    const cell = cellOf(page, name)
    for (let n = nameElement(page, name); n && n !== cell.parent; n = n.parent) {
      const s = styleOf(n)
      assert.ok(!/vertical|sideways/.test(String(s.writingMode ?? '')), `${name}: vertical writing mode on a ${n.type}`)
      assert.ok(!/rotate/.test(String(s.transform ?? '')), `${name}: rotation on a ${n.type}`)
      assert.ok(!classes(n).some(c => /writing-mode|vertical|rotate|-rotate-/.test(c)), `${name}: vertical/rotate class on a ${n.type}`)
    }
  }
})

test('the name switches with the count: the same host goes upright at two agents and back at one', async () => {
  const { page, h } = await show({ ...OVERVIEW, hosts: [host('trio', [A1])] })
  assert.notEqual(styleOf(nameElement(page, 'trio')).writingMode, 'vertical-rl')
  h.sockets[0].send({ ...OVERVIEW, hosts: [host('trio', [A1, A2])] })
  await settle()
  assert.equal(styleOf(nameElement(page, 'trio')).writingMode, 'vertical-rl')
  h.sockets[0].send({ ...OVERVIEW, hosts: [host('trio', [A2])] })
  await settle()
  assert.notEqual(styleOf(nameElement(page, 'trio')).writingMode, 'vertical-rl')
})

test('the full host name stays readable: carried as a title, not cut off, not hidden', async () => {
  const { page } = await show()
  for (const h of OVERVIEW.hosts) {
    const el = nameElement(page, h.host)
    assert.equal(el.props.title, h.host, `${h.host}: title carries the name`)
    assert.ok(!classes(el).some(c => /^(truncate|text-ellipsis|overflow-hidden|whitespace-nowrap)$/.test(c)), `${h.host}: class cuts the name (${el.props.className})`)
    const s = styleOf(el)
    assert.ok(!s.textOverflow && !/hidden|clip/.test(String(s.overflow ?? '')) && s.maxHeight === undefined && s.maxWidth === undefined, `${h.host}: inline style cuts the name`)
  }
  const long = nameElement(page, LONG)
  assert.ok(classes(long).some(c => /^(break-all|break-words|\[overflow-wrap:anywhere\])$/.test(c)) || styleOf(long).overflowWrap || styleOf(long).wordBreak,
    'a long host name has no way to wrap inside the fixed width (break-all / break-words / overflowWrap)')
})

// --- hosts without sessions, unreachable hosts ---------------------------------------------

test('a host without sessions shows "No sessions." in the right column, not in the cell', async () => {
  const { page } = await show()
  const cell = cellOf(page, 'empty')
  const block = blockOf(page, 'empty')
  assert.ok(!page.text(cell).includes('No sessions.'))
  assert.match(rightText(page, block, cell), /No sessions\./)
})

test('an unreachable host keeps its error and "last answer ... ago" in the right column; the others stay', async () => {
  const { page } = await show()
  const cell = cellOf(page, 'dead')
  const block = blockOf(page, 'dead')
  const right = rightText(page, block, cell)
  assert.ok(right.includes(DOWN), `the error is not in the right column: "${right}"`)
  assert.match(right, /last answer .+ ago/)
  assert.ok(!right.includes('No sessions.'), 'an unreachable host is not "without sessions"')
  assert.ok(!page.text(cell).includes(DOWN))
  assert.ok(page.text().includes(A1.name) && page.text().includes(L2.name))
})

test('an unreachable host that never answered says so in the right column', async () => {
  const { page } = await show({ ...OVERVIEW, hosts: [host('dead', [], { reachable: false, error: DOWN, lastGoodAt: null })] })
  const cell = cellOf(page, 'dead')
  assert.match(rightText(page, blockOf(page, 'dead'), cell), /no answer yet/)
})

// --- the row still opens the conversation ----------------------------------------------------

function clickableAround(page, s) {
  let node = page.textNodes().find(n => n.text.includes(s.name)).parent
  while (node && typeof node.props.onClick !== 'function') node = node.parent
  assert.ok(node, `${s.name} is not inside a clickable element`)
  return node
}

test('the row is a button that opens on Enter and Space', async () => {
  const { page, h } = await show()
  h.restHandler = async () => ({ status: 'ok', entries: [], more: false, cursor: 0 })
  const row = clickableAround(page, A2)
  assert.equal(row.props.role, 'button')
  assert.equal(row.props.tabIndex, 0)
  assert.ok(!page.text(row).includes(A1.name) && !page.text(row).includes('trio'), 'the clickable row also holds another agent or the host')
  for (const key of ['Enter', ' ']) {
    const before = h.restCalls.length
    row.props.onKeyDown({ key, preventDefault() {}, stopPropagation() {}, target: {}, currentTarget: {} })
    await settle()
    assert.ok(h.restCalls.slice(before).some(c => c.path.startsWith('/transcript')), `key "${key}": no /transcript read`)
    page.check()
    const back = page.elements().find(e => typeof e.props.onClick === 'function' && /back/i.test(page.text(e)))
    assert.ok(back, `key "${key}": the conversation did not open`)
    back.props.onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: {}, target: {}, button: 0 })
    await settle()
  }
})

test('the host cell is not clickable and sits in no clickable element', async () => {
  const { page } = await show()
  for (const { host: name } of OVERVIEW.hosts) {
    for (let n = cellOf(page, name); n; n = n.parent) {
      assert.notEqual(typeof n.props.onClick, 'function', `the host cell of ${name} is, or sits in, a clickable ${n.type}`)
    }
  }
})

// --- colours only through theme classes -------------------------------------------------------

test('inline styles carry layout only: no colour, background, hex, rgb or hsl anywhere', async () => {
  const { page } = await show()
  const styled = page.elements().filter(e => e.props.style !== undefined)
  assert.ok(styled.length > 0, 'no inline style at all: the fixed width and the vertical name are inline style')
  for (const el of styled) {
    for (const [k, v] of Object.entries(styleOf(el))) {
      assert.ok(!/color|background|fill|stroke|shadow|border|outline/i.test(k), `${el.type} inline style ${k}`)
      assert.ok(!/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(|hwb\(|lab\(|lch\(|oklch\(|oklab\(|var\(/i.test(String(v)), `${el.type} inline style ${k}: ${v}`)
    }
  }
})

test('the cells and rows colour only with theme classes', async () => {
  const { page } = await show()
  for (const el of page.elements()) {
    for (const c of classes(el)) {
      assert.ok(!/^(text|bg|border|fill|stroke|ring|from|to|via|divide|outline|decoration|shadow)-\[/.test(c), `${el.type} uses an arbitrary colour class ${c}`)
      assert.ok(!/^(text|bg|border|divide)-(red|blue|green|yellow|orange|amber|gray|grey|slate|zinc|neutral|stone|black|white|rose|pink|purple|violet|indigo|sky|cyan|teal|emerald|lime|fuchsia)\b/.test(c), `${el.type} uses a palette colour class ${c}`)
    }
  }
})
