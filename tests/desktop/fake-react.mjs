// Stand-in for 'react' and 'react/jsx-runtime' in the desktop tests (card k106): elements as plain
// objects and a small renderer with hooks, enough to mount the plugin's page and read what it shows.
//
// Keys are taken as React takes them where it matters here: an element's state is found again by its key
// (not by its place), a changed key remounts it, and two siblings of one array with the same key are an error
// (React only warns, but then keeps and repeats children: the session view of k142 multiplied its permission
// request on every refresh). A render error is thrown by the next read of the page, not only by `check()`.
//
// What it is NOT: React. No moving of DOM nodes, no batching beyond one microtask, no Suspense, no
// context providers (a context gives its default). A hook the page needs and this file lacks fails the
// link with "does not provide an export named": ask the test writer (tests/ is not the worker's).
//
// Refs (card k131): a host node with a `ref` prop (a ref object or a function) gets a stand-in for its DOM
// element, one per ref object, kept across renders: `{ scrollTop, scrollHeight, clientHeight }`. At every
// render, before the effects run, `scrollHeight` is set to PX_PER_TEXT for each text in the node's subtree
// (what the real DOM does when the content grows) and `clientHeight` stays what the test set (300 at
// first). `scrollTop` is a plain property the page and the test both write (no clamping, no scroll event:
// a test that plays a user scrolling sets it and calls the node's `onScroll` itself). `page.dom(node)`
// returns the stand-in of a node that has a ref. It knows one query, `querySelector('ol > li')` (any other
// throws): the first such item as `{ offsetTop, isConnected }`, `offsetTop` being PX_PER_TEXT for each text
// before it in the ref's subtree. An item is the same one across renders as long as its keys are.
// An element that appears with its sizes already decided (card k144, a dialog's text): `layout.measure` is
// asked for every node with a `ref`, at every render and before the effects; what it returns (`scrollHeight`,
// `clientHeight`) replaces the numbers above, null leaves them. A test that sets it sets it back.
//
// Focus (card k144): the page moves it with `ref.current.focus()` (or a ref callback's element) or with
// `autoFocus` on an element that appears; there is no `document`. As in a browser, only a button, a field, a
// link or an element with `tabIndex` takes it, not a disabled one, and it is lost when its element leaves the
// tree. `page.focused()` is the element that holds it or null; a test plays the reader with `page.focus(node)`
// and `page.blur()`. A click in a test moves no focus.
//
// `mount(element)` returns the handle the tests use; SDK components (see fake-sdk-base.mjs) render as
// host nodes whose `type` is the component's name, so a test can see which one the page used.

export const Fragment = Symbol.for('react.fragment')

export function jsx(type, props, key) {
  return { $el: true, type, props: props ?? {}, key: key ?? props?.key ?? null }
}
export const jsxs = jsx
export const jsxDEV = jsx

export function createElement(type, props, ...children) {
  const p = { ...(props ?? {}) }
  if (children.length) {
    p.children = children.length === 1 ? children[0] : children
  }
  return jsx(type, p, props?.key ?? null)
}

let currentFiber = null

function hook(init) {
  const fiber = currentFiber
  if (!fiber) {
    throw new Error('a hook was called outside a component render')
  }
  const i = fiber.i++
  if (!(i in fiber.hooks)) {
    fiber.hooks[i] = init()
  }
  return fiber.hooks[i]
}

function depsChanged(prev, next) {
  if (prev === undefined || next === undefined) {
    return true
  }
  return prev.length !== next.length || next.some((d, i) => !Object.is(d, prev[i]))
}

export function useState(initial) {
  const fiber = currentFiber
  const h = hook(() => ({ value: typeof initial === 'function' ? initial() : initial }))
  h.set ??= v => {
    const next = typeof v === 'function' ? v(h.value) : v
    if (!Object.is(next, h.value)) {
      h.value = next
      fiber.root.schedule()
    }
  }
  return [h.value, h.set]
}

export function useReducer(reducer, initial, init) {
  const [state, setState] = useState(() => (init ? init(initial) : initial))
  const h = hook(() => ({}))
  h.dispatch ??= action => setState(s => reducer(s, action))
  return [state, h.dispatch]
}

export function useRef(initial) {
  return hook(() => ({ current: initial }))
}

export function useMemo(fn, deps) {
  const h = hook(() => ({ has: false, deps: undefined, value: undefined }))
  if (!h.has || depsChanged(h.deps, deps)) {
    h.value = fn()
    h.deps = deps
    h.has = true
  }
  return h.value
}

export function useCallback(fn, deps) {
  return useMemo(() => fn, deps)
}

export function useEffect(fn, deps) {
  const fiber = currentFiber
  const h = hook(() => ({ deps: undefined, cleanup: null, ran: false }))
  if (!h.ran || depsChanged(h.deps, deps)) {
    fiber.root.effects.push({ h, fn, deps })
  }
}
export const useLayoutEffect = useEffect

export function useId() {
  return hook(() => ({ id: `:r${Math.random().toString(36).slice(2, 6)}:` })).id
}

export function useContext(context) {
  return context._default
}

export function createContext(def) {
  return { _default: def, Provider: ({ children }) => children }
}

export function useSyncExternalStore(subscribe, getSnapshot) {
  const [, bump] = useState(0)
  useEffect(() => subscribe(() => bump(n => n + 1)), [subscribe])
  return getSnapshot()
}

export const memo = c => c

function expand(node, path, root, parent) {
  if (node == null || typeof node === 'boolean') {
    return []
  }
  if (typeof node === 'string' || typeof node === 'number') {
    return [String(node)]
  }
  if (Array.isArray(node)) {
    const seen = new Set()
    for (const c of node) {
      if (c && c.key != null) {
        const key = String(c.key)
        if (seen.has(key)) {
          throw new Error(`duplicate sibling key ${JSON.stringify(key)}: React repeats or drops such children`)
        }
        seen.add(key)
      }
    }
    return node.flatMap((c, i) => expand(c, c && c.key != null ? `${path}.k:${c.key}` : `${path}.${i}`, root, parent))
  }
  if (!node.$el) {
    throw new Error(`not a renderable child: ${Object.prototype.toString.call(node)}`)
  }
  if (node.type === Fragment) {
    return expand(node.props.children, path, root, parent)
  }
  if (node.key != null) {
    path = `${path}#${node.key}` // a changed key is another element: its state starts anew
  }
  if (typeof node.type === 'function') {
    const id = `${path}<${node.type.name || 'anon'}>`
    let fiber = root.fibers.get(id)
    if (!fiber || fiber.type !== node.type) {
      fiber = { type: node.type, hooks: [], i: 0, root }
      root.fibers.set(id, fiber)
    }
    root.visited.add(id)
    fiber.i = 0
    currentFiber = fiber
    let out
    try {
      out = node.type(node.props)
    } finally {
      currentFiber = null
    }
    return expand(out, id + '/', root, parent)
  }
  const { children, ...props } = node.props
  const n = { type: node.type, props, children: [], parent, path: `${path}/${node.type}` }
  Object.defineProperty(n, 'closest', { value: selector => closest(n, selector) })
  n.children = expand(children, `${path}/${node.type}`, root, n)
  return [n]
}

/** `Element.closest` for a list of `tag`, `[attr]`, `tag[attr="value"]`; anything else throws. The SDK's
 *  `Button` node is a <button> on the screen. */
function closest(node, selector) {
  const wanted = selector.split(',').map(one => {
    const m = one.trim().match(/^([a-z]+)?(?:\[([\w-]+)(?:=["']?([\w-]*)["']?)?\])?$/)
    if (!m || !one.trim()) throw new Error(`the fake DOM does not know closest(${JSON.stringify(selector)})`)
    return m.slice(1)
  })
  const tagOf = n => (n.type === 'Button' ? 'button' : n.type)
  // An HTML attribute name has no case: `[tabindex]` is the `tabIndex` prop.
  const attrOf = (n, attr) => n.props[Object.keys(n.props).find(k => k.toLowerCase() === attr.toLowerCase())]
  const is = n => wanted.some(([tag, attr, value]) =>
    (!tag || tagOf(n) === tag) && (!attr || (attrOf(n, attr) !== undefined && (value === undefined || String(attrOf(n, attr)) === value))))
  for (let n = node; n; n = n.parent) if (is(n)) return n
  return null
}

function textOf(node) {
  return typeof node === 'string' ? node : node.children.map(textOf).join(' ')
}

function release(fiber) {
  for (const h of fiber.hooks) {
    if (h && typeof h.cleanup === 'function') {
      h.cleanup()
      h.cleanup = null
    }
  }
}

export const PX_PER_TEXT = 100

export const layout = { measure: null }

function textsIn(node) {
  return typeof node === 'string' ? 1 : node.children.reduce((n, c) => n + textsIn(c), 0)
}

/** The host node `path` under `node` with the number of texts before it, or null. */
function place(node, path) {
  let before = 0
  const visit = n => {
    if (typeof n === 'string') {
      before++
      return false
    }
    return n.path === path || n.children.some(visit)
  }
  return visit(node) ? before : null
}

function firstItem(node) {
  if (typeof node === 'string') return null
  if (node.type === 'ol') {
    const li = node.children.find(c => c.type === 'li')
    if (li) return li
  }
  for (const c of node.children) {
    const found = firstItem(c)
    if (found) return found
  }
  return null
}

function querySelector(dom, selector) {
  if (selector !== 'ol > li') throw new Error(`the fake DOM does not know querySelector(${JSON.stringify(selector)})`)
  const li = firstItem(dom.node)
  if (!li) return null
  const { path } = li
  return {
    get offsetTop() {
      return PX_PER_TEXT * (place(dom.node, path) ?? 0)
    },
    get isConnected() {
      return place(dom.node, path) !== null
    }
  }
}

const FOCUSABLE = new Set(['button', 'Button', 'input', 'Input', 'textarea', 'Textarea'])
const takesFocus = n => !n.props.disabled &&
  (FOCUSABLE.has(n.type) || (n.type === 'a' && !!n.props.href) || n.props.tabIndex !== undefined)

export function mount(element) {
  const doms = new Map()
  const root = { fibers: new Map(), visited: new Set(), effects: [], scheduled: false, unmounted: false, error: null, tree: [] }
  root.schedule = () => {
    if (root.scheduled || root.unmounted) {
      return
    }
    root.scheduled = true
    queueMicrotask(() => {
      root.scheduled = false
      if (!root.unmounted) {
        try {
          render()
        } catch (e) {
          root.error = e
        }
      }
    })
  }

  let focused = null // the path of the element that holds the focus
  let present = new Map() // path -> node of the tree as it is
  const give = n => {
    const now = n && present.get(n.path)
    if (now && takesFocus(now)) focused = now.path
  }

  function render() {
    root.visited = new Set()
    root.effects = []
    root.tree = expand(element, 'r', root, null)
    for (const [id, fiber] of [...root.fibers]) {
      if (!root.visited.has(id)) {
        release(fiber)
        root.fibers.delete(id)
      }
    }
    const before = present
    present = new Map()
    const index = nodes => {
      for (const n of nodes) {
        if (typeof n === 'string') continue
        present.set(n.path, n)
        index(n.children)
      }
    }
    index(root.tree)
    if (focused !== null && !present.has(focused)) focused = null
    for (const [path, n] of present) {
      if (n.props.autoFocus && !before.has(path)) give(n)
    }
    const attach = nodes => {
      for (const n of nodes) {
        if (typeof n === 'string') {
          continue
        }
        const ref = n.props.ref
        if (ref && (typeof ref === 'object' || typeof ref === 'function')) {
          let dom = doms.get(ref)
          if (!dom) {
            dom = { scrollTop: 0, scrollHeight: 0, clientHeight: 300 }
            Object.defineProperty(dom, 'node', { writable: true })
            Object.defineProperty(dom, 'focus', { value: () => give(dom.node) })
            Object.defineProperty(dom, 'blur', { value: () => { if (focused === dom.node.path) focused = null } })
            Object.defineProperty(dom, 'querySelector', { value: selector => querySelector(dom, selector) })
            doms.set(ref, dom)
          }
          dom.scrollHeight = PX_PER_TEXT * textsIn(n)
          Object.assign(dom, layout.measure?.(n))
          n.dom = dom
          dom.node = n
          if (typeof ref === 'function') {
            ref(dom)
          } else {
            ref.current = dom
          }
        }
        attach(n.children)
      }
    }
    attach(root.tree)
    for (const { h, fn, deps } of root.effects) {
      if (typeof h.cleanup === 'function') {
        h.cleanup()
      }
      h.cleanup = fn() ?? null
      h.deps = deps
      h.ran = true
    }
  }

  render()

  const check = () => {
    if (root.error) {
      throw root.error
    }
  }

  const walk = (nodes, out = []) => {
    for (const n of nodes) {
      out.push(n)
      if (typeof n !== 'string') {
        walk(n.children, out)
      }
    }
    return out
  }

  return {
    /** The rendered host tree: `{ type, props, children, parent }`, text as strings. */
    get tree() {
      check()
      return root.tree
    },
    /** Every node and text, in document order. */
    all: () => (check(), walk(root.tree)),
    /** Every element node. */
    elements: () => (check(), walk(root.tree)).filter(n => typeof n !== 'string'),
    /** Every text, in document order, with its parent element. */
    texts: () => (check(), walk(root.tree)).flatMap(n => (typeof n === 'string' ? [n] : [])),
    textNodes: () => {
      check()
      const out = []
      const visit = n => {
        if (typeof n === 'string') {
          return
        }
        for (const c of n.children) {
          if (typeof c === 'string') {
            out.push({ text: c, parent: n })
          } else {
            visit(c)
          }
        }
      }
      root.tree.forEach(n => (typeof n === 'string' ? out.push({ text: n, parent: null }) : visit(n)))
      return out
    },
    /** The stand-in DOM element of a node that has a `ref` prop (see the top of this file). */
    dom: node => {
      const found = node.props.ref && doms.get(node.props.ref)
      if (!found) {
        throw new Error('this node has no ref')
      }
      return found
    },
    focused: () => (check(), focused === null ? null : present.get(focused)),
    focus: node => {
      if (!takesFocus(node)) throw new Error(`<${node.type}> takes no focus`)
      give(node)
    },
    blur: () => {
      focused = null
    },
    text: node => (check(), node === undefined ? root.tree.map(textOf).join(' ') : textOf(node)),
    /** Throws what a re-render threw (state set from an effect or a socket callback). */
    check,
    unmount() {
      root.unmounted = true
      for (const fiber of root.fibers.values()) {
        release(fiber)
      }
      root.fibers.clear()
    }
  }
}
