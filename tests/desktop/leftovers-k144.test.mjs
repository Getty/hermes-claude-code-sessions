// Small leftovers of the sessions page (card k144, from the review of k141/k142): a Deny on a list that just
// shifted, the keyboard focus on opening a session and going back, and what the Allow dialog makes of
// indentation and of a long text.
// Run: node --test tests/desktop/leftovers-k144.test.mjs
//
// Decisions of the test writer (not of the maintainer):
// - The list of requests is anchored at the bottom of the view, so a request's index says nothing about its
//   place on screen. Whenever the set or the order of the shown request ids changes, every request shown holds
//   Deny (and "Answer") for 500 ms: a click at 200 ms posts nothing, one at 1000 ms posts. "The two buttons" that
//   carry `aria-disabled` while held are Deny and Answer; nothing is asserted about "Allow…". The first list a
//   view shows holds nothing; an empty list that gets a request does. The test's time is `Date.now`, and the
//   timers are those of `ctx` or the global `setTimeout`, both run by the test's clock.
// - "Dimmed" is an inline `opacity` below 1, an `opacity-N` class that is there only while held, or an
//   `aria-disabled:opacity-N` class that the pinned Hermes itself uses (another one is not in its CSS).
// - The dialog's text is read flattened from what is rendered in its description. The text the session wrote
//   stands unchanged (every space and tab, no non-breaking space) inside one element that is
//   `whitespace-pre-wrap break-words`; nothing in the description may keep lines from wrapping.
// - The element that holds the text is itself the one that scrolls: overflow auto or scroll, a max height in
//   window units (vh), and, when it overflows, `tabIndex` 0 like the cut case had it. It is what is measured,
//   with `scrollHeight > clientHeight + 1`; the test says its sizes (`layout.measure` of fake-react.mjs), so
//   the text's length decides nothing. The hint is the exact sentence, a sibling of that element.
// Not exercised: a real React, the real UI kit, a real browser (focus, layout, CSS, where a list or a long line
// really ends up), Desktop, the Webapp, Windows.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { layout } from './fake-react.mjs'
import { pinText, settle } from './harness.mjs'
import {
  button, click, findButtons, flatText, frame, headings, inputName, inputs, openPage, openSession,
  overviewOf, session, tile, within, withClock
} from './page.mjs'

const OWN = session({ name: 'Release notes', state: 'blocked', status: 'idle', waitingFor: 'permission prompt' })
const OTHER = session({ id: 'c07be455', name: 'Review the open cards', state: 'working', tracking: 'followed' })

const request = (n, over = {}) => ({
  id: `ev-${n}`, request_id: `req-${n}`, host: 'box1', session: OWN.id, tool_name: 'Bash',
  tool_input: { command: `echo ${n}` }, reason: `reason ${n}`, ...over
})

/** The page with OTHER and OWN; `state.permissions` is what /permissions answers. */
async function start(permissions = []) {
  const state = { permissions }
  const rest = async (path, opts) => {
    if (opts?.method === 'POST') return { status: 'ok' }
    if (path === '/overview') return overviewOf(OTHER, OWN)
    if (path.startsWith('/transcript')) return { status: 'ok', entries: [], mark: 0, reset: false, omitted: false, more: false }
    if (path === '/permissions') return { status: 'ok', permissions: state.permissions }
    throw new Error(`unexpected ctx.rest(${path})`)
  }
  const opened = await openPage({ overview: overviewOf(OTHER, OWN), rest })
  return { ...opened, state }
}
const posts = h => h.restCalls.filter(c => c.opts?.method === 'POST').map(c => c.opts.body)

// --- (1) Deny on a list that just changed -------------------------------------------------------

/** The global timers, run by the page's test clock for as long as `body` runs. */
async function onClock(clock, body) {
  const real = { setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout }
  globalThis.setTimeout = (fn, ms, ...args) => clock().setTimeout(() => fn(...args), Math.max(1, ms || 0))
  globalThis.clearTimeout = off => off?.()
  try {
    await body()
  } finally {
    Object.assign(globalThis, real)
  }
}

/** OWN's view with `first` requests, under a clock that runs from before the page exists. */
async function withRequests(first, body) {
  let h
  await onClock(() => h.clock, () => withClock({ clock: { advance: ms => h?.clock.advance(ms) } }, async pass => {
    const opened = await start(first)
    h = opened.h
    await openSession(opened.page, OWN)
    let seen = 0
    const reads = () => h.restCalls.filter(c => c.path === '/permissions').length
    /** /permissions answers `list` from now on, and a frame shows the session changed. */
    const become = async list => {
      opened.state.permissions = list
      const before = reads()
      frame(h, overviewOf(OTHER, { ...OWN, startedAt: OWN.startedAt + ++seen }))
      await settle()
      assert.ok(reads() > before, 'the list was not read again: the test proves nothing')
    }
    await body({ ...opened, pass, become })
  }))
}
const denies = page => findButtons(page, 'Deny')
const answers = page => findButtons(page, 'Answer')
const whyFields = page => inputs(page).filter(i => inputName(page, i).startsWith('Why not'))
const say = async (field, value) => {
  field.props.onChange({ target: { value } })
  await settle()
}
const ids = h => posts(h).map(b => b.request_id)

const saysHeld = b => String(b.props['aria-disabled']) === 'true'
const PIN_DIMS = () => pinText('components/ui/button.tsx') + pinText('components/ui/input.tsx')
/** The opacity classes of a button that apply to it as it is now. */
const opacityClasses = b => (b.props.className ?? '').split(/\s+/)
  .filter(c => /^opacity-\d+$/.test(c) || (saysHeld(b) && /^aria-disabled:opacity-\d+$/.test(c)))

/** Every button of `name` says it is held, is dimmed, and can still hold the focus. */
function assertHeld(page, name, count) {
  const found = findButtons(page, name)
  assert.equal(found.length, count, `${count} "${name}" buttons expected`)
  for (const b of found) {
    assert.ok(saysHeld(b), `"${name}" does not say aria-disabled while held`)
    assert.ok(!b.props.disabled, `"${name}" is \`disabled\` while held: it drops the focus`)
  }
}
function assertFree(page, name) {
  for (const b of findButtons(page, name)) assert.ok(!saysHeld(b), `"${name}" still says aria-disabled`)
}

/** After the change just made: every shown Deny is held for a moment, visibly, and comes back by itself. */
async function assertHolds({ h, page, pass }, shown) {
  await pass(200)
  assertHeld(page, 'Deny', shown.length)
  for (let i = 0; i < shown.length; i++) await click(denies(page)[i])
  assert.deepEqual(posts(h), [], 'a Deny on a list that had just changed was sent')
  await pass(800)
  assertFree(page, 'Deny')
  for (let i = 0; i < shown.length; i++) await click(denies(page)[i])
  assert.deepEqual(ids(h), shown.map(n => `req-${n}`))
}

for (const [name, from, to] of [
  ['a request added below', [1], [1, 2]],
  ['a request added above', [2], [1, 2]],
  ['the request above removed', [1, 2, 3], [2, 3]],
  ['the request below removed', [1, 2, 3], [1, 2]],
  ['two requests reordered', [1, 2], [2, 1]],
  ['the only request replaced', [1], [2]],
  ['a first request on an empty list', [], [1]]
]) {
  test(`${name}: every Deny is held for a moment and comes back by itself`, async () => {
    await withRequests(from.map(n => request(n)), async view => {
      await view.pass(5000)
      await view.become(to.map(n => request(n)))
      await assertHolds(view, to)
    })
  })
}

test('a request that comes back after the list was empty is held', async () => {
  await withRequests([request(1)], async view => {
    await view.pass(5000)
    await view.become([])
    await view.pass(5000)
    await view.become([request(1)])
    await assertHolds(view, [1])
  })
})

test('a held Deny is dimmed, and not any more once the hold is over', async () => {
  await withRequests([request(1)], async ({ page, pass, become }) => {
    await pass(5000)
    await become([request(1), request(2)])
    await pass(200)
    for (const b of denies(page)) {
      const inline = Number(b.props.style?.opacity ?? 1) < 1
      const classes = opacityClasses(b)
      assert.ok(inline || classes.length, 'a held Deny looks as it always does')
      if (!inline) {
        assert.ok(classes.some(c => !c.startsWith('aria-disabled:') || PIN_DIMS().includes(c)),
          `the pinned Hermes does not ship ${classes.join(' ')}`)
      }
    }
    await pass(800)
    for (const b of denies(page)) {
      assert.ok(Number(b.props.style?.opacity ?? 1) === 1 && opacityClasses(b).length === 0, 'a free Deny stays dimmed')
    }
  })
})

test('a click on a held Deny posts nothing and keeps the typed words and the focus', async () => {
  await withRequests([request(2)], async ({ h, page, pass, become }) => {
    await say(whyFields(page)[0], 'not this one')
    page.focus(denies(page)[0])
    await pass(5000)
    await become([request(1), request(2)])
    await pass(200)
    assert.equal(page.focused(), denies(page)[1], 'the hold took the focus off the button')
    await click(denies(page)[1])
    assert.deepEqual(posts(h), [])
    assert.equal(whyFields(page)[1].props.value, 'not this one', 'the typed words are gone')
    await pass(800)
    await click(denies(page)[1])
    assert.deepEqual(posts(h), [{ request_id: 'req-2', decision: 'deny', message: 'not this one' }])
  })
})

test('"Answer" is held like Deny: visibly, posting nothing, keeping the typed answer', async () => {
  const question = request(1, { tool_name: 'AskUserQuestion', tool_input: { questions: [{ question: 'Which one?', options: [] }] } })
  await withRequests([question], async ({ h, page, pass, become }) => {
    await say(inputs(page).find(i => inputName(page, i) === 'Your answer'), 'the left one')
    await pass(5000)
    await become([question, request(2)])
    await pass(200)
    assertHeld(page, 'Answer', 1)
    await click(answers(page)[0])
    assert.deepEqual(posts(h), [])
    assert.equal(inputs(page).find(i => inputName(page, i) === 'Your answer').props.value, 'the left one')
    await pass(800)
    assertFree(page, 'Answer')
    await click(answers(page)[0])
    assert.deepEqual(posts(h), [{ request_id: 'req-1', decision: 'deny', message: 'the left one' }])
  })
})

test('a clock set back ends the hold', async () => {
  await withRequests([request(1)], async ({ h, page, pass, become }) => {
    await pass(5000)
    await become([request(1), request(2)])
    const now = Date.now
    Date.now = () => now() - 3600000
    await click(denies(page)[0])
    assert.deepEqual(ids(h), ['req-1'], 'a clock set back holds Deny until it has caught up')
    await pass(1000)
    assertFree(page, 'Deny')
  })
})

test('guard: the first list a view shows is denied at once, also after going back and opening again', async () => {
  await withRequests([request(1), request(2)], async ({ h, page, pass }) => {
    assertFree(page, 'Deny')
    await click(denies(page)[0])
    await pass(5000)
    await click(button(page, 'All sessions'))
    await openSession(page, OWN)
    assertFree(page, 'Deny')
    await click(denies(page)[1])
    assert.deepEqual(ids(h), ['req-1', 'req-2'])
  })
})

test('guard: a repeated identical list holds nothing', async () => {
  await withRequests([request(1), request(2)], async ({ h, page, pass, become }) => {
    await pass(5000)
    await become([request(1), request(2)])
    assertFree(page, 'Deny')
    await click(denies(page)[0])
    assert.deepEqual(ids(h), ['req-1'])
  })
})

test('a repeated identical list does not make a hold last longer', async () => {
  await withRequests([request(1)], async ({ h, page, pass, become }) => {
    await pass(5000)
    await become([request(1), request(2)])
    await pass(300)
    await become([request(1), request(2)])
    await click(denies(page)[0])
    assert.deepEqual(posts(h), [], 'a Deny 300 ms after the change was sent')
    await pass(300)
    assertFree(page, 'Deny')
    await click(denies(page)[0])
    assert.deepEqual(ids(h), ['req-1'])
  })
})

test('guard: leaving the view during a hold leaves no timer behind', async () => {
  await withRequests([request(1)], async ({ h, page, pass, become }) => {
    await pass(5000)
    await become([request(2)])
    page.unmount()
    assert.deepEqual(h.clock.active(), [])
  })
})

// --- (2) keyboard focus ------------------------------------------------------------------------

/** The focus is on the back control or the heading of the session view (or inside one of them). */
function assertInSessionView(page) {
  const at = page.focused()
  assert.ok(at, 'nothing holds the focus after the session was opened')
  const back = button(page, 'All sessions')
  const title = headings(page).find(e => page.text(e).includes(OWN.name))
  assert.ok(within(back, at) || within(title, at), `the focus is on <${at.type}> "${page.text(at)}", not on the back control or heading`)
}

test('opening a session moves the focus to its back control or heading', async () => {
  const { page } = await start()
  await openSession(page, OWN)
  assertInSessionView(page)
})

test('going back returns the focus to the row of the session that was open', async () => {
  const { page } = await start()
  await openSession(page, OWN)
  await click(button(page, 'All sessions'))
  const at = page.focused()
  assert.ok(at, 'nothing holds the focus after going back')
  assert.equal(at, tile(page, OWN), `the focus is on "${page.text(at)}"`)
})

test('guard: opening the page takes no focus', async () => {
  const { page } = await start()
  assert.equal(page.focused(), null)
})

test('guard: frames, reads and timers leave the focus where the reader has it, in the session view', async () => {
  const { h, page, state } = await start([request(1)])
  await openSession(page, OWN)
  const field = () => inputs(page).find(i => inputName(page, i) === 'Message to this session')
  const refresh = async n => {
    state.permissions = [request(1), request(n)]
    frame(h, overviewOf(OTHER, { ...OWN, state: 'working', status: 'busy', waitingFor: null, startedAt: n }))
    await settle()
    h.clock.advance(60000)
    await settle()
  }
  page.focus(field())
  await refresh(2)
  assert.equal(page.focused(), field(), 'a refresh moved the focus away from the message box')
  page.blur()
  await refresh(3)
  assert.equal(page.focused(), null, 'a refresh took the focus')
})

test('guard: a frame that reorders the overview after going back leaves the focus where the reader has it', async () => {
  const { h, page } = await start()
  await openSession(page, OWN)
  await click(button(page, 'All sessions'))
  page.focus(tile(page, OTHER))
  frame(h, overviewOf({ ...OTHER, state: 'blocked', status: 'idle', waitingFor: 'input needed' }, { ...OWN, state: 'done', waitingFor: null }))
  await settle()
  h.clock.advance(60000)
  await settle()
  assert.equal(page.focused(), tile(page, OTHER))
})

// --- (3) the Allow dialog: the text as sent, wrapping, and long text -----------------------------

async function dialogFor(p) {
  const opened = await start([p])
  await openSession(opened.page, OWN)
  await click(button(opened.page, 'Allow…'))
  const description = opened.page.elements().find(e => e.props['data-slot'] === 'dialog-description')
  assert.ok(description, 'no open dialog with a description')
  return { ...opened, description }
}

const classed = (n, name) => (n.props.className ?? '').split(/\s+/).includes(name)
const elementsIn = n => (typeof n === 'string' ? [] : [n, ...n.children.flatMap(elementsIn)])

/** The one element of the description that draws `content`: wrapping, with every space and tab of it. */
function holder(description, content) {
  const all = flatText(description)
  assert.ok(all.includes(content), `the dialog does not hold the text as sent: ${JSON.stringify(all.slice(0, 400))}`)
  assert.ok(!all.includes('\u00a0'), 'the dialog text has non-breaking spaces: a line may not wrap at them')
  const found = elementsIn(description).filter(e => classed(e, 'whitespace-pre-wrap') && flatText(e).includes(content))
  assert.equal(found.length, 1, 'the text does not stand in one element with whitespace-pre-wrap')
  assert.ok(classed(found[0], 'break-words'), 'a long word does not break: it is cut off sideways')
  for (const e of elementsIn(description)) {
    const unwrapped = /(^|\s)(whitespace-(nowrap|pre)|truncate|overflow-x-(auto|hidden|scroll))(\s|$)/
    assert.doesNotMatch(e.props.className ?? '', unwrapped, 'a part of the dialog keeps its lines from wrapping')
    assert.ok(!e.props.style?.whiteSpace || e.props.style.whiteSpace === 'pre-wrap', 'an inline white-space in the dialog')
  }
  return found[0]
}

const NESTED_PLAN = '# Plan\n\n1. Build\n   - compile\n      - with  flags\n2. Ship\n\ttag it'
const SCRIPT = 'for f in *; do\n  if [ -d "$f" ]; then\n    echo  "$f"\n  fi\ndone\nmake <<EOF\n\trecipe\nEOF'
const PUSHED = `${' '.repeat(300)}rm  -rf  build\techo  done`
const FILE = 'def f():\n    return  1'
for (const [name, p, content] of [
  ['a plan with nested steps', request(1, { tool_name: 'ExitPlanMode', tool_input: { plan: NESTED_PLAN } }), NESTED_PLAN],
  ['a command with indented lines', request(1, { tool_input: { command: SCRIPT } }), SCRIPT],
  ['a command behind 300 spaces', request(1, { tool_input: { command: PUSHED } }), PUSHED],
  ['a file to write', request(1, { tool_name: 'Write', tool_input: { file_path: 'a.py', content: FILE } }), FILE],
  ['a cut input', request(1, { tool_input: { truncated: SCRIPT } }), SCRIPT],
  ['a cut input behind 300 spaces', request(1, { tool_input: { truncated: PUSHED } }), PUSHED]
]) {
  test(`the Allow dialog holds ${name} unchanged, in a wrapping element`, async () => {
    const { description } = await dialogFor(p)
    holder(description, content)
  })
}

test('guard: the request box keeps the spaces as sent, and Allow posts no changed input', async () => {
  const p = request(1, { tool_input: { command: SCRIPT } })
  const { h, page } = await dialogFor(p)
  const inDialog = e => e !== null && (e.props['data-slot'] === 'dialog-description' || inDialog(e.parent))
  const box = page.textNodes().filter(n => n.text === SCRIPT && !inDialog(n.parent))
  assert.equal(box.length, 1, 'the box does not hold the command exactly as sent')
  await page.elements().find(e => e.type === 'ConfirmDialog' && e.props.open).props.onConfirm()
  assert.deepEqual(posts(h), [{ request_id: 'req-1', decision: 'allow', confirm: true }])
  assert.equal(p.tool_input.command, SCRIPT)
})

const HINT = 'This is long: scroll to read on.'
const LINES = Array.from({ length: 80 }, (_, i) => `step ${i + 1}: check part ${i + 1}`).join('\n')
const ONE_LINE = `printf '%s' ${'abcdefghi '.repeat(300)}`
// 19 lines that each fit a row of 60 characters, and in a narrow window take two.
const TALL = [...Array.from({ length: 18 }, (_, i) => `echo ${String(i).padStart(2, '0')} `.padEnd(59, 'x')), 'rm -rf build'].join('\n')

const plan = content => request(1, { tool_name: 'ExitPlanMode', tool_input: { plan: content } })
const command = content => request(1, { tool_input: { command: content } })
const cut = content => request(1, { tool_input: { truncated: content } })

const inDescription = n => n !== null && (n.props['data-slot'] === 'dialog-description' || inDescription(n.parent))
const scrollsItself = n => /(^|\s)overflow(-y)?-(auto|scroll)(\s|$)/.test(n.props.className ?? '') ||
  ['auto', 'scroll'].includes(n.props.style?.overflowY ?? n.props.style?.overflow)

/** The Allow dialog of `p`, whose scrolling text has the sizes `size` from the moment it appears. */
async function withDialog(p, size, body) {
  layout.measure = n => (inDescription(n) && scrollsItself(n) ? { ...size } : null)
  try {
    await body({ ...await dialogFor(p), size })
  } finally {
    layout.measure = null
  }
}

const hints = description => elementsIn(description).filter(e => e.children.includes(HINT))

/** The text's element scrolls in a height the window bounds, and the hint stands next to it, once. */
function assertHint({ description }, content) {
  const text = holder(description, content)
  assert.equal(hints(description).length, 1, 'the text overflows and the dialog does not say so')
  assert.ok(!flatText(text).includes(HINT), 'the hint stands inside the scrolling element: it scrolls out of view')
  assert.equal(hints(description)[0].parent, text.parent,
    'the hint does not stand next to the scrolling element')
  assert.equal(text.props.tabIndex, 0, 'the scrolling text cannot be reached with the keyboard')
}

for (const [name, p, content] of [
  ['a plan', plan(LINES), LINES],
  ['a command', command(SCRIPT), SCRIPT],
  ['a cut input', cut(SCRIPT), SCRIPT]
]) {
  test(`the text of the Allow dialog of ${name} scrolls by itself, bounded by the window's height`, async () => {
    const { description } = await dialogFor(p)
    const text = holder(description, content)
    assert.ok(scrollsItself(text), 'the element of the text does not scroll')
    const bound = `${text.props.style?.maxHeight ?? ''} ${(text.props.className ?? '').match(/(^|\s)max-h-\S+/)?.[0] ?? ''}`
    assert.match(bound, /\d(d|s|l)?vh/, 'the element of the text has no height bounded by the window')
  })
}

for (const [name, p, content] of [
  ['19 lines, the last one below the edge', command(TALL), TALL],
  ['a short command', command('echo 1'), 'echo 1'],
  ['a short plan', plan('one\ntwo\nthree'), 'one\ntwo\nthree'],
  ['a short cut input', cut('echo 1'), 'echo 1'],
  ['a command of 3000 characters in one line', command(ONE_LINE), ONE_LINE]
]) {
  test(`an overflowing text in the Allow dialog gives the hint: ${name}`, async () => {
    await withDialog(p, { scrollHeight: 640, clientHeight: 360 }, view => assertHint(view, content))
  })
}

for (const [name, p, content] of [
  ['80 lines of a plan', plan(LINES), LINES],
  ['a command of 3000 characters', command(ONE_LINE), ONE_LINE],
  ['a cut input of 80 lines', cut(LINES), LINES],
  ['a short command', command('echo 1'), 'echo 1']
]) {
  test(`a text that is wholly in view has no hint: ${name}`, async () => {
    await withDialog(p, { scrollHeight: 360, clientHeight: 360 }, ({ description }) => {
      holder(description, content)
      assert.ok(!flatText(description).includes(HINT), 'the hint says there is more, and all is in view')
    })
  })
}

test('one pixel more than the box is rounding, two are an overflow', async () => {
  await withDialog(command(TALL), { scrollHeight: 361, clientHeight: 360 }, ({ description }) => {
    assert.ok(!flatText(description).includes(HINT), 'a rounding pixel gives the hint')
  })
  await withDialog(command(TALL), { scrollHeight: 362, clientHeight: 360 }, view => assertHint(view, TALL))
})

test('the hint follows the size of the window while the dialog is open', async () => {
  await withResizeObserver(async resize => {
    await withDialog(command(TALL), { scrollHeight: 360, clientHeight: 360 }, async ({ page, size }) => {
      const description = () => page.elements().find(e => e.props['data-slot'] === 'dialog-description')
      /** The window changes: the text's element gets `clientHeight`, and the observers are told. */
      const become = async clientHeight => {
        size.clientHeight = clientHeight
        page.dom(holder(description(), TALL)).clientHeight = clientHeight
        resize()
        await settle()
      }
      assert.ok(!flatText(description()).includes(HINT))
      await become(200)
      assertHint({ description: description() }, TALL)
      await become(360)
      assert.ok(!flatText(description()).includes(HINT), 'the hint stays although all is in view again')
    })
  })
})

/** Plays ResizeObserver, as session-view.test.mjs does: `resize()` calls back whoever watches. */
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
    disconnect() {
      watching.delete(this)
    }
  }
  try {
    await body(() => [...watching].forEach(o => o.callback([], o)))
  } finally {
    globalThis.ResizeObserver = before
  }
}
