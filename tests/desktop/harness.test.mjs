// Self-checks of the desktop harness (card k106): a harness that cannot fail proves nothing about the plugin.
// Run: node --test tests/desktop/*.test.mjs
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  allowedSpecifiers,
  codeOnly,
  ctxMembers,
  fakeClock,
  makeCtx,
  pinConstant,
  reservedPaths,
  sdkExports,
  settle,
  unsupportedImports
} from './harness.mjs'
import { jsx, mount, useEffect, useState } from './fake-react.mjs'
import { parts } from './fake-sdk-base.mjs'

test('the import allowlist is the pin\'s own', () => {
  assert.deepEqual([...allowedSpecifiers()].sort(), ['@hermes/plugin-sdk', 'react', 'react/jsx-dev-runtime', 'react/jsx-runtime'])
})

test('the area constants come from the pin', () => {
  assert.equal(pinConstant('ROUTES_AREA'), 'routes')
  assert.equal(pinConstant('SIDEBAR_NAV_AREA'), 'sidebar.nav')
  assert.throws(() => pinConstant('NO_SUCH_AREA'), /cannot read/)
})

test('the reserved paths and the context members are read from the pin', () => {
  assert.ok(reservedPaths().length > 3 && reservedPaths().every(p => p.startsWith('/')))
  for (const name of ['register', 'registerMany', 'rest', 'socket', 'setInterval', 'setTimeout', 'os', 'storage']) {
    assert.ok(ctxMembers().has(name), name)
  }
})

test('the loader\'s import check refuses a package, a relative path and a URL, and lets the SDK and react through', () => {
  const ok = "import { a } from '@hermes/plugin-sdk'\nimport { useState } from 'react'\nimport { jsx } from \"react/jsx-runtime\"\n"
  assert.deepEqual(unsupportedImports(ok), [])
  assert.deepEqual(unsupportedImports("import x from 'lodash'"), ['lodash'])
  assert.deepEqual(unsupportedImports("import { x } from './local.js'"), ['./local.js'])
  assert.deepEqual(unsupportedImports("import 'https://example.test/x.js'"), ['https://example.test/x.js'])
  assert.deepEqual(unsupportedImports("const m = await import('left-pad')"), ['left-pad'])
})

test('the import check reads code, not strings or comments', () => {
  assert.deepEqual(unsupportedImports("const t = \"from 'lodash'\"\n// import x from 'lodash'\n/* import 'y' */\nconst u = `import z from 'q'`"), [])
  assert.deepEqual(unsupportedImports('const u = `${await import(\'inner\')}`'), ['inner'])
})

test('codeOnly blanks strings and comments but keeps the code', () => {
  const out = codeOnly("fetch('/x') // innerHTML\nconst s = 'dangerouslySetInnerHTML'")
  assert.match(out, /fetch\(/)
  assert.doesNotMatch(out, /innerHTML/i)
})

test('the fake clock runs due timers in order and a disposed one never', () => {
  const clock = fakeClock()
  const seen = []
  const off = clock.setInterval(() => seen.push('i'), 15000)
  clock.setTimeout(() => seen.push('t'), 20000)
  clock.advance(14999)
  assert.deepEqual(seen, [])
  clock.advance(1)
  assert.deepEqual(seen, ['i'])
  clock.advance(15000)
  assert.deepEqual(seen, ['i', 't', 'i'])
  off()
  clock.advance(60000)
  assert.equal(seen.length, 3)
})

test('the renderer runs effects, re-renders on state and cleans up on unmount', async () => {
  const log = []
  let setter
  const Page = () => {
    const [n, setN] = useState(0)
    setter = setN
    useEffect(() => {
      log.push(`on ${n}`)
      return () => log.push(`off ${n}`)
    }, [n])
    return jsx('div', { children: `n=${n}` })
  }
  const page = mount(jsx(Page, {}))
  assert.equal(page.text(), 'n=0')
  setter(1)
  await settle()
  page.check()
  assert.equal(page.text(), 'n=1')
  page.unmount()
  assert.deepEqual(log, ['on 0', 'off 0', 'on 1', 'off 1'])
})

test('the fake context refuses a member the pin\'s PluginContext lacks, and records socket and rest', async () => {
  const h = makeCtx()
  assert.throws(() => h.ctx.noSuchThing, /not a member of PluginContext/)
  const dispose = h.ctx.socket('/events', () => {})
  assert.equal(h.activeSockets.length, 1)
  dispose()
  assert.equal(h.activeSockets.length, 0)
  h.restHandler = async () => ({ ok: 1 })
  assert.deepEqual(await h.ctx.rest('/overview'), { ok: 1 })
  assert.equal(h.restCalls[0].path, '/overview')
})

// --- keys and the SDK parts (k141, k142) -----------------------------------------------------

test('two siblings with one key fail the render, also a later one, and every read of the page then throws', async () => {
  const Item = () => jsx('li', { children: 'x' })
  assert.throws(() => mount(jsx('ul', { children: [jsx(Item, {}, 'a'), jsx(Item, {}, 'a')] })), /duplicate sibling key "a"/)
  let grow
  function List() {
    const [twice, setTwice] = useState(false)
    grow = () => setTwice(true)
    return jsx('ul', { children: [jsx(Item, {}, 'a'), twice ? jsx('li', {}, 'a') : null] })
  }
  const page = mount(jsx(List, {}))
  grow()
  await settle()
  for (const read of [() => page.check(), () => page.text(), () => page.elements(), () => page.textNodes(), () => page.all()]) {
    assert.throws(read, /duplicate sibling key/)
  }
})

test('state follows the key: a moved element keeps it, a changed key starts anew', async () => {
  let set
  function Item({ name }) {
    const [first] = useState(name)
    return jsx('li', { children: first })
  }
  function List() {
    const [s, setS] = useState({ order: ['a', 'b'], single: '1' })
    set = setS
    return jsx('div', {
      children: [jsx('ul', { children: s.order.map(n => jsx(Item, { name: n }, n)) }), jsx('p', { children: jsx(Item, { name: `single ${s.single}` }, s.single) })]
    })
  }
  const page = mount(jsx(List, {}))
  set({ order: ['b', 'a'], single: '2' })
  await settle()
  assert.equal(page.text().replace(/\s+/g, ' '), 'b a single 2')
})

test('the SDK fakes are the pin\'s: only exported names, only props the part takes, native buttons', async () => {
  for (const name of ['SegmentedControl', 'EmptyState', 'ErrorState', 'Loader', 'Skeleton', 'DisclosureCaret', 'RowButton', 'PanelHeader', 'LogView', 'CopyButton']) {
    assert.ok(sdkExports().has(name), `${name} is not exported by the pin`)
  }
  assert.ok(!sdkExports().has('Tile') && !sdkExports().has('status'), 'a word of a comment counts as an export')
  assert.throws(() => mount(jsx(parts.EmptyState, { title: 't', children: 'lost' })), /takes no prop children/)
  let picked
  const page = mount(jsx(parts.SegmentedControl, { options: [{ id: 'a', label: 'A' }, { id: 'b', label: 'B' }], value: 'a', onChange: v => (picked = v) }))
  const buttons = page.elements().filter(e => e.type === 'button')
  assert.deepEqual(buttons.map(b => b.props['aria-pressed']), [true, false])
  buttons[1].props.onClick()
  assert.equal(picked, 'b')
  assert.equal(mount(jsx(parts.RowButton, { children: 'row' })).elements()[0].type, 'button')
})

test('the fake ConfirmDialog confirms on Enter and Space bubbling from its description, unless stopped or busy', async () => {
  const { parts } = await import('./fake-sdk-base.mjs')
  const { jsx, mount } = await import('./fake-react.mjs')
  const { press } = await import('./page.mjs')
  let confirmed = 0
  let release
  const description = jsx('div', { children: [
    jsx('span', { id: 'plain', children: 'a' }),
    jsx('span', { id: 'stops', onKeyDown: e => e.stopPropagation(), children: jsx('b', { id: 'inner', children: 'b' }) })
  ] })
  const page = mount(jsx(parts.ConfirmDialog, {
    open: true,
    onClose() {},
    onConfirm: () => (confirmed++, new Promise(resolve => (release = resolve))),
    description
  }))
  const by = id => page.elements().find(e => e.props.id === id)
  for (const key of ['Enter', ' ']) assert.equal((await press(by('inner'), key)).defaultPrevented, false)
  assert.equal((await press(by('plain'), 'a')).defaultPrevented, false)
  assert.equal(confirmed, 0)
  assert.equal((await press(by('plain'), ' ')).defaultPrevented, true)
  assert.equal(confirmed, 1)
  assert.equal((await press(by('plain'), 'Enter')).defaultPrevented, false, 'confirmed while busy')
  release()
  await new Promise(resolve => setImmediate(resolve))
  await press(by('plain'), 'Enter')
  assert.equal(confirmed, 1, 'confirmed again after it was done')
  page.unmount()
})

test('the fake press runs capture, bubble, then the button click unless the default was prevented', async () => {
  const { jsx, mount } = await import('./fake-react.mjs')
  const { press } = await import('./page.mjs')
  const seen = []
  let mode = null
  const page = mount(jsx('div', {
    onKeyDownCapture: e => {
      seen.push(['capture', e.target.closest('[tabindex="0"], button')?.type ?? null])
      if (mode === 'stop') e.stopPropagation()
    },
    onKeyDown: () => seen.push('outer'),
    children: [
      jsx('button', { id: 'b', onClick: () => seen.push('click'), onKeyDown: e => {
        seen.push('inner')
        if (mode === 'prevent') e.preventDefault()
      } }),
      jsx('button', { id: 'off', disabled: true, onClick: () => seen.push('click') }),
      jsx('span', { id: 's', tabIndex: 0, onClick: () => seen.push('click') })
    ]
  }))
  const by = id => page.elements().find(e => e.props.id === id)
  const run = async (id, key, how = null) => {
    seen.length = 0
    mode = how
    await press(by(id), key)
    return seen.slice()
  }
  for (const key of ['Enter', ' ']) assert.deepEqual(await run('b', key), [['capture', 'button'], 'inner', 'outer', 'click'])
  assert.deepEqual(await run('b', 'Enter', 'stop'), [['capture', 'button'], 'click'])
  assert.deepEqual(await run('b', 'Enter', 'prevent'), [['capture', 'button'], 'inner', 'outer'])
  assert.deepEqual(await run('b', 'a'), [['capture', 'button'], 'inner', 'outer'])
  assert.deepEqual(await run('off', 'Enter'), [['capture', 'button'], 'outer'])
  assert.deepEqual(await run('s', 'Enter'), [['capture', 'span'], 'outer'])
  assert.equal(by('s').closest('button'), null)
  assert.throws(() => by('s').closest('div > span'), /does not know/)
  page.unmount()
})
