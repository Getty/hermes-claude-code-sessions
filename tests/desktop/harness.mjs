// Desktop test harness (card k106; docs/hermes-interfaces.md 8f.8): loads claude_code_sessions/desktop/plugin.js
// the way Hermes Desktop's loader does and gives the tests a fake plugin context and a small renderer.
//
// What is the same as the loader (apps/desktop/src/contrib/runtime-loader.ts of the pin):
//   - only `@hermes/plugin-sdk`, `react`, `react/jsx-runtime`, `react/jsx-dev-runtime` may be imported
//     (the list is read from sdk/runtime.ts; the test is on import syntax in code, not in strings or
//     comments, like `unsupportedImports`, :345-369); anything else fails the load;
//   - the file is at most 512 KiB; the default export needs an `id` and a `register` function (:436-438);
//   - specifiers are rewritten to stand-ins, the rest of the source is untouched.
// What is read from the pin instead of copied by hand: the area constants (sdk/areas.ts, app/routes.ts),
// the names an SDK import may use (sdk/index.ts), the members of PluginContext (contrib/plugin.ts), the
// reserved route paths (app/routes.ts). A name the pin does not have fails the load.
// What is NOT the same: no Electron, no real React, no real UI kit (components render as nodes named
// after the component). Not exercised on Windows, not in a real Desktop or Webapp.
import { existsSync, readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

export const REPO = new URL('../../', import.meta.url)
export const PIN = new URL('.dev/hermes-agent/apps/desktop/src/', REPO)
export const PACKAGE_DIR = new URL('claude_code_sessions/', REPO)
// HCCS_DESKTOP_PLUGIN points the tests at another file: only for checking the harness itself against a
// throwaway reference page; unset, it is the package's own file.
export const PLUGIN_URL = process.env.HCCS_DESKTOP_PLUGIN
  ? pathToFileURL(process.env.HCCS_DESKTOP_PLUGIN)
  : new URL('desktop/plugin.js', PACKAGE_DIR)
const REACT_URL = new URL('./fake-react.mjs', import.meta.url).href
const JSX_URL = new URL('./fake-jsx-runtime.mjs', import.meta.url).href
const SDK_BASE_URL = new URL('./fake-sdk-base.mjs', import.meta.url).href
const MAX_BYTES = 512 * 1024
const PARTS = Object.fromEntries(['SegmentedControl', 'EmptyState', 'ErrorState', 'Loader', 'Skeleton', 'DisclosureCaret',
  'RowButton', 'PanelHeader', 'LogView', 'CopyButton', 'ConfirmDialog'].map(n => [n, true]))

export function pinText(rel) {
  const url = new URL(rel, PIN)
  if (!existsSync(url)) {
    throw new Error(`the pinned Hermes is missing (${rel}): run \`make dev-env\``)
  }
  return readFileSync(url, 'utf8')
}

/** `export const NAME = '...'` from the pin's area files. */
export function pinConstant(name) {
  for (const file of ['sdk/areas.ts', 'app/routes.ts']) {
    const found = pinText(file).match(new RegExp(`export const ${name} = '([^']+)'`))
    if (found) {
      return found[1]
    }
  }
  throw new Error(`the harness cannot read ${name} from the pin as a string constant (sdk/areas.ts, app/routes.ts)`)
}

/** The import specifiers the loader maps (sdk/runtime.ts `sdkImportMap`). */
export function allowedSpecifiers() {
  const block = pinText('sdk/runtime.ts').split('export function sdkImportMap')[1].split('\n}\n')[0]
  const found = [...block.matchAll(/(?:'([^']+)'|(\w+)):\s*shimUrl\(/g)].map(m => m[1] ?? m[2])
  if (!found.includes('@hermes/plugin-sdk') || !found.includes('react')) {
    throw new Error(`could not read the import map from the pin: ${found}`)
  }
  return found
}

/** Paths the app reserves (app/routes.ts APP_ROUTES), which a contributed page cannot take. */
export function reservedPaths() {
  const head = pinText('app/routes.ts').split('export const APP_ROUTES')[0]
  return [...head.matchAll(/export const \w+_ROUTE = '(\/[^']*)'/g)].map(m => m[1])
}

/** The members of `PluginContext` (contrib/plugin.ts). */
export function ctxMembers() {
  const body = pinText('contrib/plugin.ts').split('export interface PluginContext {')[1].split('\n}\n')[0]
  const names = [...body.matchAll(/^ {2}(?:readonly )?(\w+)[?:(]/gm)].map(m => m[1])
  if (names.length < 15 || !names.includes('socket') || !names.includes('rest')) {
    throw new Error(`could not read PluginContext from the pin: ${names}`)
  }
  return new Set(names)
}

/** 1 where `src` is code: not inside a comment, a string or the text of a template literal.
 *  (Regex literals are not told apart; the plugin file has none that matter.) */
export function codeMask(src) {
  const mask = new Uint8Array(src.length)
  const tpl = []
  let braces = 0
  let inTpl = false
  let i = 0
  while (i < src.length) {
    const c = src[i]
    const d = src[i + 1]
    if (!inTpl) {
      if (c === '/' && d === '/') {
        while (i < src.length && src[i] !== '\n') i++
      } else if (c === '/' && d === '*') {
        const end = src.indexOf('*/', i + 2)
        i = end < 0 ? src.length : end + 2
      } else if (c === "'" || c === '"') {
        i++
        while (i < src.length && src[i] !== c && src[i] !== '\n') i += src[i] === '\\' ? 2 : 1
        i++
      } else if (c === '`') {
        inTpl = true
        i++
      } else if (c === '}' && tpl.length && tpl[tpl.length - 1] === braces) {
        tpl.pop()
        inTpl = true
        i++
      } else {
        if (c === '{') braces++
        if (c === '}') braces--
        mask[i] = 1
        i++
      }
    } else if (c === '\\') {
      i += 2
    } else if (c === '`') {
      inTpl = false
      i++
    } else if (c === '$' && d === '{') {
      tpl.push(braces)
      inTpl = false
      i += 2
    } else {
      i++
    }
  }
  return mask
}

const IMPORT_RE = () => /(from\s*|import\s*\(\s*|import\s+)(['"])([^'"]+)\2/g

/** Every import specifier in code, in order. */
export function importSpecifiers(source) {
  const mask = codeMask(source)
  return [...source.matchAll(IMPORT_RE())].filter(m => mask[m.index]).map(m => m[3])
}

/** Specifiers outside the loader's map: the loader refuses a file that has one. */
export function unsupportedImports(source, allowed = allowedSpecifiers()) {
  return [...new Set(importSpecifiers(source).filter(s => !allowed.includes(s)))]
}

/** The code of `source` with comments, strings and template text blanked out, for "does the code use X". */
export function codeOnly(source) {
  const mask = codeMask(source)
  return [...source].map((ch, i) => (mask[i] || ch === '\n' ? ch : ' ')).join('')
}

function sdkImportedNames(source) {
  const mask = codeMask(source)
  const names = []
  for (const m of source.matchAll(/import\s*(\*\s*as\s+\w+|\{([^}]*)\}|\w+)\s*from\s*(['"])@hermes\/plugin-sdk\3/g)) {
    if (!mask[m.index]) continue
    if (m[2] === undefined) {
      throw new Error('the harness takes `import { Name } from "@hermes/plugin-sdk"` only')
    }
    for (const part of m[2].split(',')) {
      const name = part.trim().split(/\s+as\s+/)[0].trim()
      if (name) names.push(name)
    }
  }
  return names
}

/** The value names sdk/index.ts of the pin exports (comments and type-only exports left out). */
export function sdkExports() {
  const index = pinText('sdk/index.ts').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')
  const names = new Set()
  for (const m of index.matchAll(/^export\s*\{([^}]*)\}/gm)) {
    for (const part of m[1].split(',')) {
      const entry = part.trim()
      if (entry && !entry.startsWith('type ')) names.add(entry.split(/\s+as\s+/).at(-1))
    }
  }
  for (const m of index.matchAll(/^export\s+(?:const|function|class|let)\s+(\w+)/gm)) names.add(m[1])
  return names
}

function fakeSdkSource(names) {
  const exported = sdkExports()
  const lines = [`import { component, host, helpers, parts } from '${SDK_BASE_URL}'`, 'export { host }']
  for (const name of names) {
    if (!exported.has(name)) {
      throw new Error(`plugin.js imports ${name} from @hermes/plugin-sdk, which sdk/index.ts of the pin does not export`)
    }
    if (name === 'host') continue
    if (/^[A-Z][A-Z0-9_]+$/.test(name)) {
      lines.push(`export const ${name} = ${JSON.stringify(pinConstant(name))}`)
    } else if (name in PARTS) {
      lines.push(`export const ${name} = parts.${name}`)
    } else if (/^[A-Z]/.test(name)) {
      lines.push(`export const ${name} = component(${JSON.stringify(name)})`)
    } else if (name in { cn: 1, relativeTime: 1, coarseElapsed: 1, fmtDateTime: 1 }) {
      lines.push(`export const ${name} = helpers.${name}`)
    } else {
      throw new Error(`the harness has no stand-in for the SDK function ${name}: ask the test writer`)
    }
  }
  return lines.join('\n')
}

let counter = 0

/** Loads the plugin file as the loader does. Returns `{ plugin, source, sdkNames }`; throws what the
 *  loader would refuse. */
export async function loadPlugin({ url = PLUGIN_URL } = {}) {
  if (!existsSync(url)) {
    throw new Error('claude_code_sessions/desktop/plugin.js does not exist')
  }
  const source = readFileSync(url, 'utf8')
  if (Buffer.byteLength(source) > MAX_BYTES) {
    throw new Error('plugin.js is larger than the loader\'s 512 KiB')
  }
  const bad = unsupportedImports(source)
  if (bad.length) {
    throw new Error(`the loader refuses these import specifiers: ${bad.join(', ')}`)
  }
  const sdkNames = sdkImportedNames(source)
  const sdkUrl = `data:text/javascript;base64,${Buffer.from(fakeSdkSource(sdkNames)).toString('base64')}`
  const targets = {
    '@hermes/plugin-sdk': sdkUrl,
    react: REACT_URL,
    'react/jsx-runtime': JSX_URL,
    'react/jsx-dev-runtime': JSX_URL
  }
  const mask = codeMask(source)
  const rewritten = source.replace(IMPORT_RE(), (whole, pre, quote, spec, offset) =>
    targets[spec] && mask[offset] ? `${pre}${quote}${targets[spec]}${quote}` : whole
  )
  const mod = await import(`data:text/javascript;base64,${Buffer.from(`${rewritten}\n//# fresh-${++counter}`).toString('base64')}`)
  const plugin = mod.default
  if (!plugin?.id || typeof plugin.register !== 'function') {
    throw new Error('plugin.js has no valid default HermesPlugin export (an id and a register function)')
  }
  return { plugin, source, sdkNames }
}

/** A clock the page's timers run on; `advance(ms)` runs what is due, in order. */
export function fakeClock() {
  let now = 0
  let seq = 0
  const timers = []
  const add = (fn, ms, repeat) => {
    if (!(ms > 0)) throw new Error(`timer with ${ms} ms`)
    const t = { at: now + ms, fn, ms, repeat, active: true, seq: seq++ }
    timers.push(t)
    return () => {
      t.active = false
    }
  }
  return {
    setTimeout: (fn, ms) => add(fn, ms, false),
    setInterval: (fn, ms) => add(fn, ms, true),
    advance(ms) {
      const end = now + ms
      for (;;) {
        const due = timers.filter(t => t.active && t.at <= end).sort((a, b) => a.at - b.at || a.seq - b.seq)[0]
        if (!due) break
        now = due.at
        if (due.repeat) due.at += due.ms
        else due.active = false
        due.fn()
      }
      now = end
    },
    active: () => timers.filter(t => t.active)
  }
}

/** A fake `PluginContext`: every member the pin's interface has, recorded. A member the interface does not
 *  have throws. `restHandler(path, opts)` answers `ctx.rest`; `sockets[i].send(data)` is a frame. */
export function makeCtx(stored = {}) {
  const clock = fakeClock()
  const members = ctxMembers()
  const state = {
    contributions: [],
    sockets: [],
    restCalls: [],
    restHandler: async () => {
      throw new Error('no restHandler set')
    },
    disposers: [],
    stored,
    clipboard: [],
    navigations: [],
    clock
  }
  globalThis.__hccsHost = new Proxy(
    { navigate: p => state.navigations.push(p), notify() {}, notifyError() {} },
    { get: (t, k) => (k in t ? t[k] : () => undefined) }
  )
  const add = c => {
    // like contrib/registry.ts: the same area and id replace the entry
    const same = state.contributions.findIndex(o => o.area === c.area && o.id === c.id)
    if (same >= 0) state.contributions.splice(same, 1)
    state.contributions.push(c)
    return () => {
      const i = state.contributions.indexOf(c)
      if (i >= 0) state.contributions.splice(i, 1)
    }
  }
  const target = {
    source: 'plugin:claude-code-sessions',
    register: add,
    registerMany: cs => {
      const off = cs.map(add)
      return () => off.forEach(f => f())
    },
    onDispose: f => state.disposers.push(f),
    setTimeout: clock.setTimeout,
    setInterval: clock.setInterval,
    rest: async (path, opts) => {
      state.restCalls.push({ path, opts })
      return state.restHandler(path, opts)
    },
    socket: (path, onMessage) => {
      const s = { path, onMessage, disposed: false, send: data => onMessage(data) }
      state.sockets.push(s)
      return () => {
        s.disposed = true
      }
    },
    os: {
      writeClipboard: async text => {
        state.clipboard.push(text)
        return true
      }
    },
    storage: {
      get: (k, fallback) => (k in state.stored ? state.stored[k] : fallback),
      set: (k, v) => void (state.stored[k] = v),
      remove: k => void delete state.stored[k]
    }
  }
  for (const name of members) {
    if (!(name in target)) {
      target[name] = () => () => {}
    }
  }
  const ctx = new Proxy(target, {
    get(t, prop) {
      if (typeof prop === 'string' && !(prop in t) && prop !== 'then') {
        throw new Error(`ctx.${prop} is not a member of PluginContext at the pin (contrib/plugin.ts)`)
      }
      return t[prop]
    }
  })
  state.ctx = ctx
  Object.defineProperty(state, 'activeSockets', { get: () => state.sockets.filter(s => !s.disposed) })
  return state
}

/** Let promises and the renderer's microtask run. */
export async function settle(times = 3) {
  for (let i = 0; i < times; i++) {
    await new Promise(resolve => setImmediate(resolve))
  }
}
