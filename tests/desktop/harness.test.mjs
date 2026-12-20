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
  settle,
  unsupportedImports
} from './harness.mjs'
import { jsx, mount, useEffect, useState } from './fake-react.mjs'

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
