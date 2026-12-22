// Card k145: in the Allow and the Stop dialog a key answers the button that holds the focus. The pin's
// ConfirmDialog confirms on Enter and Space from anywhere in its content (but not, in the redesigned shell,
// for a destructive one), so Enter on a focused Cancel sent Allow. See the fake in fake-sdk-base.mjs for the
// dialog and `press` (page.mjs) for the key. The scroll area of a cut input: session-view.test.mjs.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { shell } from './fake-sdk-base.mjs'
import { settle } from './harness.mjs'
import { button, click, deferred, norm, openPage, openSession, overviewOf, press, session } from './page.mjs'

const S = session({ tracking: 'own' })
const REQUEST = {
  id: 'ev-1', request_id: 'req-7', host: S.host, session: S.id, tool_name: 'Bash',
  tool_input: { command: 'rm -rf build' }, reason: 'the judge doubts a delete'
}

const DIALOGS = [
  { name: 'Allow', opener: 'Allow…', yes: 'Allow', sent: ['/answer', { request_id: 'req-7', decision: 'allow', confirm: true }] },
  { name: 'Stop', opener: 'Stop session', yes: 'Stop', sent: ['/stop', { host: S.host, session: S.id, confirm: true }] }
]
const KEYS = [['Enter', 'Enter'], ['Space', ' ']]

const content = page => page.elements().find(e => e.props['data-slot'] === 'dialog-content')
const slot = (page, name) => page.elements().find(e => e.props['data-slot'] === name)

/** The session's page with the dialog open in the shell; `posted()` is what was sent. */
async function opened(t, portal, dialog, post = () => ({ status: 'ok' })) {
  shell.portal = portal
  t.after(() => (shell.portal = false))
  const { h, page } = await openPage({
    overview: overviewOf(S),
    rest: async (path, opts) => {
      if (path === '/overview') return overviewOf(S)
      if (path.startsWith('/transcript')) return { status: 'ok', entries: [], mark: 0, reset: false }
      if (path === '/permissions') return { status: 'ok', permissions: [REQUEST] }
      if (opts?.method === 'POST') return post()
      throw new Error(`unexpected ctx.rest(${path})`)
    }
  })
  t.after(() => page.unmount())
  await openSession(page, S)
  await click(button(page, dialog.opener))
  assert.ok(content(page), 'no open dialog')
  const posted = () => h.restCalls.filter(c => c.opts?.method === 'POST').map(c => [c.path, c.opts.body])
  return { page, posted }
}

for (const portal of [false, true]) {
  for (const dialog of DIALOGS) {
    const where = `${dialog.name} dialog, ${portal ? 'portal' : 'classic'} shell`
    // The redesign's dialogs have no corner X.
    const dismissers = [['Cancel', 'dialog-cancel'], ...(portal ? [] : [['Close (X)', 'dialog-close-button']])]

    for (const [control, name] of dismissers) {
      for (const [keyName, key] of KEYS) {
        test(`${where}: ${keyName} on the focused ${control} closes it and posts nothing`, async t => {
          const { page, posted } = await opened(t, portal, dialog)
          await press(slot(page, name), key)
          assert.deepEqual(posted(), [], `${keyName} on ${control} sent ${dialog.yes}`)
          assert.equal(content(page), undefined, 'the dialog is still open')
        })
      }
    }

    for (const [keyName, key] of KEYS) {
      test(`${where}: ${keyName} on the focused ${dialog.yes} button posts exactly once`, async t => {
        const held = deferred()
        const { page, posted } = await opened(t, portal, dialog, () => held.promise)
        const yes = slot(page, 'dialog-confirm')
        assert.equal(norm(page.text(yes)), dialog.yes)
        await press(yes, key)
        const busy = slot(page, 'dialog-confirm')
        assert.ok(busy.props.disabled && slot(page, 'dialog-cancel').props.disabled, 'the buttons are not busy')
        await press(busy, key)
        held.resolve({ status: 'ok' })
        await settle()
        if (content(page)) await press(slot(page, 'dialog-confirm'), key)
        assert.deepEqual(posted(), [dialog.sent])
      })
    }

    for (const name of [...dismissers.map(d => d[1]), 'dialog-confirm']) {
      test(`${where}: a held Enter presses no dialog button (${name.slice(7)})`, async t => {
        const { page, posted } = await opened(t, portal, dialog)
        await press(slot(page, name), 'Enter', { repeat: true })
        assert.deepEqual(posted(), [])
        assert.ok(content(page), 'the held key closed the dialog')
      })
    }

    // Cancel gives the focus back to what opened the dialog; the key is still down there.
    test(`${where}: Enter held on Cancel sends nothing, also after the opener opens the dialog again`, async t => {
      const { page, posted } = await opened(t, portal, dialog)
      await press(slot(page, 'dialog-cancel'), 'Enter')
      await press(button(page, dialog.opener), 'Enter', { repeat: true })
      assert.ok(content(page), 'the opener did not open the dialog again: the test proves nothing')
      for (const name of ['dialog-confirm', 'dialog-cancel', 'dialog-confirm']) {
        if (content(page)) await press(slot(page, name), 'Enter', { repeat: true })
      }
      assert.deepEqual(posted(), [])
    })

    for (const name of ['dialog-cancel', 'dialog-confirm']) {
      test(`${where}: Escape on the focused ${name.slice(7)} button closes it and posts nothing`, async t => {
        const { page, posted } = await opened(t, portal, dialog)
        await press(slot(page, name), 'Escape')
        assert.deepEqual(posted(), [])
        assert.equal(content(page), undefined, 'the dialog is still open')
      })
    }
  }
}
