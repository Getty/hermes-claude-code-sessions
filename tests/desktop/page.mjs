// What the page tests share: boot the page on the harness, and find things the way a reader does, by text,
// role and ARIA attributes. No class names, no nesting (the worker is free inside the spec, 6.11).
import assert from 'node:assert/strict'

import { loadPlugin, makeCtx, pinConstant, settle } from './harness.mjs'
import { mount } from './fake-react.mjs'

export const ROUTES_AREA = pinConstant('ROUTES_AREA')
export const NOW = 1796700125000

export const norm = t => t.replace(/\s+/g, ' ').trim()

export const session = over => ({
  id: '3f9a1c20', name: 'hermes-alpha-1a2b', host: 'box1', folder: '/srv/dev/alpha', entry: 'alpha', state: 'working',
  status: 'busy', waitingFor: null, startedAt: NOW - 125000, ageS: 125, tracking: 'own',
  sessionId: '0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90', kind: 'claude', ...over
})
export const hostRow = (name, sessions, over = {}) => ({ host: name, reachable: true, error: null, lastGoodAt: NOW, sessions, ...over })
export const overviewOfHosts = (...hosts) => ({ status: 'ok', generatedAt: NOW, hosts })
export const overviewOf = (...sessions) => {
  const hosts = []
  for (const s of sessions) {
    let row = hosts.find(h => h.host === s.host)
    if (!row) hosts.push((row = hostRow(s.host, [])))
    row.sessions.push(s)
  }
  return overviewOfHosts(...hosts)
}

export const deferred = () => {
  let resolve, reject
  const promise = new Promise((a, b) => ((resolve = a), (reject = b)))
  return { promise, resolve, reject }
}
export const query = path => new URL(path, 'http://page.test').searchParams

/** The page, mounted, with `rest(path, opts)` behind ctx.rest and, unless `overview` is null, one frame. */
export async function openPage({ overview = null, rest = async () => { throw new Error('no rest answer') } } = {}) {
  const loaded = await loadPlugin()
  const h = makeCtx()
  h.restHandler = rest
  loaded.plugin.register(h.ctx)
  const page = mount(h.contributions.find(c => c.area === ROUTES_AREA).render())
  await settle()
  if (overview) {
    frame(h, overview)
    await settle()
  }
  return { h, page, ...loaded }
}

export function frame(h, data) {
  const open = h.activeSockets.filter(s => s.path === '/events')
  assert.ok(open.length >= 1, 'no open /events socket to send the frame to')
  for (const s of open) s.send(data)
}

// --- finding -------------------------------------------------------------------------------

const BUTTON_TYPES = new Set(['button', 'Button'])
export const isButton = e => BUTTON_TYPES.has(e.type) || e.props.role === 'button'
export const buttons = page => page.elements().filter(isButton)
export const label = (page, e) => norm(e.props['aria-label'] ?? page.text(e))
const matches = (value, want) => (want instanceof RegExp ? want.test(value) : value === want)
export const findButtons = (page, want) => buttons(page).filter(b => matches(label(page, b), want))
export function button(page, want) {
  const found = findButtons(page, want)
  assert.ok(found.length >= 1, `no button ${want}; buttons are: ${buttons(page).map(b => JSON.stringify(label(page, b))).join(', ')}`)
  return found[0]
}
export const headings = page => page.elements().filter(e => /^h[1-6]$/.test(e.type) || e.props.role === 'heading')
export const headingTexts = page => headings(page).map(h => norm(page.text(h)))

export const within = (root, node) => {
  for (let n = node; n; n = n.parent) if (n === root) return true
  return false
}

/** The texts of a rendered node in document order, joined as they are: nothing added between them. */
export const flatText = node => (typeof node === 'string' ? node : node.children.map(flatText).join(''))

/** The flattened text of the open dialog's description, whether the page gave it a string or elements. */
export function descriptionText(page) {
  const found = page.elements().filter(e => e.props['data-slot'] === 'dialog-description')
  assert.equal(found.length, 1, `expected one open dialog with a description, found ${found.length}`)
  return flatText(found[0])
}

/** What is on the screen: without `hidden` elements and without the body of a closed <details>. */
export function visibleText(page, node) {
  const read = n => {
    if (typeof n === 'string') return n
    if (n.props.hidden || n.props.style?.display === 'none') return ''
    const kids = n.type === 'details' && !n.props.open ? n.children.filter(c => c.type === 'summary') : n.children
    return kids.map(read).join(' ')
  }
  page.check()
  return norm((node ? [node] : page.tree).map(read).join(' '))
}

/** The nearest element with an onClick around the text. */
export function clickableAround(page, text) {
  const named = page.textNodes().find(n => n.text.includes(text))
  assert.ok(named, `the page does not show "${text}"`)
  let node = named.parent
  while (node && typeof node.props.onClick !== 'function') node = node.parent
  assert.ok(node, `"${text}" is not inside a clickable element`)
  return node
}

/** Clicks like the DOM does: a disabled control gets no click. */
export async function click(node) {
  if (node.props.disabled) return
  node.props.onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: {}, target: {}, button: 0 })
  await settle()
}

/** A keydown of `key` on `target` with the focus on it, as the DOM and React run it: `onKeyDownCapture` from
 *  the root down, `onKeyDown` from the target up, either ended by `stopPropagation`. Then, if nothing prevented
 *  the default, Enter or Space on a button clicks it (a browser does Space on keyup: the same here). The path
 *  follows the rendered tree, which for a dialog is React's path, not the DOM's (it is portalled). Returns the
 *  event, with `defaultPrevented`. `repeat`: the key is held, this is one of its repeated keydowns. */
export async function press(target, key, { repeat = false } = {}) {
  let stopped = false
  const event = {
    type: 'keydown', key, repeat, target, currentTarget: null, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true },
    stopPropagation() { stopped = true },
    isPropagationStopped: () => stopped,
    isDefaultPrevented() { return this.defaultPrevented }
  }
  const up = []
  for (let node = target; node; node = node.parent) up.push(node)
  for (const [handler, path] of [['onKeyDownCapture', [...up].reverse()], ['onKeyDown', up]]) {
    for (const node of path) {
      if (stopped) break
      event.currentTarget = node
      node.props[handler]?.(event)
    }
  }
  if ((key === 'Enter' || key === ' ') && !event.defaultPrevented && BUTTON_TYPES.has(target.type) && !target.props.disabled) {
    target.props.onClick?.({ preventDefault() {}, stopPropagation() {}, currentTarget: target, target, button: 0 })
  }
  await settle()
  return event
}

/** A session's tile: the button that carries its name (or, without one, its id). */
export const tile = (page, s) => {
  const found = buttons(page).filter(b => page.text(b).includes(s.name || s.id))
  assert.equal(found.length, 1, `expected one button (tile) for ${s.name || s.id}, found ${found.length}`)
  return found[0]
}
export const openSession = async (page, s) => click(tile(page, s))

export const INPUT_TYPES = new Set(['Input', 'Textarea', 'input', 'textarea'])
export const inputs = page => page.elements().filter(e => INPUT_TYPES.has(e.type))

/** An input's accessible name: aria-label, or the <label htmlFor> that names its id. */
export function inputName(page, input) {
  if (input.props['aria-label']) return norm(input.props['aria-label'])
  const found = page.elements().find(e => e.type === 'label' && input.props.id && e.props.htmlFor === input.props.id)
  return found ? norm(page.text(found)) : ''
}

/** Moves the page's timers and `Date.now` together, one second at a time. */
export async function withClock(h, body) {
  const real = Date.now
  let t = NOW
  Date.now = () => t
  try {
    await body(async ms => {
      for (let left = ms; left > 0; left -= 1000) {
        t += Math.min(1000, left)
        h.clock.advance(Math.min(1000, left))
        await settle()
      }
    })
  } finally {
    Date.now = real
  }
}
