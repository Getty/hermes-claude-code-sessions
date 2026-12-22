// A session without a transcript is not an error (card k153), a real read error is one sentence with its raw
// text folded away and a Retry, and a send of unknown outcome keeps the words (page part of k155).
// Run: node --test tests/desktop/no-transcript-k153.test.mjs
//
// Decisions of the test writer (not of the maintainer):
// - The conversation is the scrolling element (the one with `onScroll`); "No messages yet" and what the session
//   waits for stand in it. The header's state word does not count for that.
// - What it waits for: "an approval" / "Needs your approval", "an answer" / "Has a question", else the
//   session's own `waitingFor`.
// - The sentence of a read error says that the conversation "could not be read" (or "cannot be read"); the
//   first read and the read-along use the same one. The button's label is "Retry".
// - The raw text is the backend's words (the detail of an HTTP error), as elsewhere on the page.
// - A send of status `unknown` says "may have arrived" and "check the conversation" in the page's own words
//   (the answer's `note` is written for the model).
// Not exercised: a real React, the real UI kit, a browser, Desktop, the Webapp, Windows.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { settle } from './harness.mjs'
import {
  button, click, deferred, findButtons, frame, inputName, inputs, norm, openPage, openSession, overviewOf, query, session, visibleText
} from './page.mjs'

const OWN = session({ name: 'Release notes' })
const blocked = (waitingFor, over = {}) => ({ ...OWN, state: 'blocked', status: 'idle', waitingFor, ...over })
const answer = (entries, mark, over = {}) => ({ status: 'ok', entries, mark, reset: false, omitted: false, more: false, ...over })
const missing = () => answer([], 0, { missing: true })
const U = { line: 1, kind: 'user', text: 'please write the release notes' }
const A = { line: 2, kind: 'assistant', text: 'I will start with the changes file.' }
const COMMAND = 'ssh -t box1 -- claude attach 3f9a1c20'
const DETAIL = 'box1: ssh: connect to host box1 port 22: Connection timed out'
const HTTP_ERROR = `502: ${JSON.stringify({ detail: DETAIL })}`
const SENTENCE = /(could not|cannot) be read/i
const REQUEST = {
  id: 'ev-1', request_id: 'req-7', host: 'box1', session: OWN.id, tool_name: 'Bash',
  tool_input: { command: 'rm -rf build' }, reason: 'the judge doubts a delete'
}

async function open({ s = OWN, read = missing, permissions = [], post = () => ({ status: 'ok' }) } = {}) {
  const state = { s }
  const out = await openPage({
    overview: overviewOf(s),
    rest: async (path, opts) => {
      if (path === '/overview') return overviewOf(state.s)
      if (path.startsWith('/transcript')) return read(query(path))
      if (path === '/permissions') return { status: 'ok', permissions }
      if (path.startsWith('/attach')) return { status: 'ok', command: COMMAND }
      if (opts?.method === 'POST') return post(path, opts.body)
      throw new Error(`unexpected ctx.rest(${path})`)
    }
  })
  await openSession(out.page, s)
  out.page.check()
  const change = async next => {
    state.s = next
    frame(out.h, overviewOf(next))
    await settle()
    out.page.check()
  }
  return { ...out, change }
}

const reads = h => h.restCalls.filter(c => c.path.startsWith('/transcript')).map(c => query(c.path))
const tick = async (h, page) => {
  h.clock.advance(5000)
  await settle()
  page.check()
}
const conversation = page => {
  const found = page.elements().find(e => typeof e.props.onScroll === 'function')
  assert.ok(found, 'no scrolling conversation')
  return visibleText(page, found)
}
const alerts = page => page.elements().filter(e => e.props.role === 'alert')

function noError(page) {
  assert.deepEqual(alerts(page).map(a => norm(page.text(a))), [], 'an alert on the page')
  assert.ok(!SENTENCE.test(page.text()), `an error on the page: ${visibleText(page)}`)
  assert.equal(findButtons(page, 'Retry').length, 0, 'a Retry without an error')
}

// --- no transcript yet -------------------------------------------------------------------------

test('a missing transcript says "No messages yet", without an alert or an error', async () => {
  const { page } = await open()
  assert.match(conversation(page), /No messages yet/)
  assert.ok(!visibleText(page).includes('Nothing said yet'), 'two empty notes')
  noError(page)
})

for (const [name, s, says] of [
  ['a permission prompt', blocked('permission prompt'), /an approval|needs your approval/i],
  ['a question', blocked('input needed'), /an answer|has a question/i],
  ['no reason while idle', blocked(null), /an answer|has a question/i],
  ['something else', blocked('trust dialog', { status: 'waiting' }), /trust dialog/]
]) {
  test(`a waiting session without a transcript says in the conversation what it waits for: ${name}`, async () => {
    const { page } = await open({ s })
    const text = conversation(page)
    assert.match(text, /No messages yet/)
    assert.match(text, says)
    noError(page)
  })
}

test('a session that waits without saying why does not print null', async () => {
  const { page } = await open({ s: blocked(null, { status: 'waiting' }) })
  const text = conversation(page)
  assert.match(text, /No messages yet/)
  assert.match(text, /waiting|waits|blocked/i)
  assert.ok(!/\b(null|undefined)\b/.test(text), text)
})

for (const [name, s] of [
  ['working', OWN],
  ['working, with a waitingFor left over', { ...OWN, waitingFor: 'trust dialog' }],
  ['idle interactive, with a waitingFor left over', { ...OWN, state: null, status: 'idle', waitingFor: 'trust dialog' }]
]) {
  test(`a session without a transcript says nothing of waiting: ${name}`, async () => {
    const { page } = await open({ s })
    const text = conversation(page)
    assert.match(text, /No messages yet/)
    assert.ok(!/wait|approval|question|blocked|trust dialog/i.test(text), text)
  })
}

for (const [waitingFor, says] of [['permission prompt', /an approval|permission prompt/i], ['trust dialog', /trust dialog/]]) {
  test(`an interactive session without a state that waits says for what: ${waitingFor}`, async () => {
    const { page } = await open({ s: { ...OWN, state: null, status: 'waiting', waitingFor } })
    const text = conversation(page)
    assert.match(text, /No messages yet/)
    assert.match(text, says)
    noError(page)
  })
}

test('without a transcript the permission request, the message box and Stop are there', async () => {
  const { page } = await open({ s: blocked('permission prompt'), permissions: [REQUEST] })
  assert.match(conversation(page), /No messages yet/)
  button(page, 'Allow…')
  button(page, 'Deny')
  button(page, 'Stop session')
  button(page, 'Send')
  assert.ok(box(page), 'no message box') // the request's own "Why not" field is there besides it
})

test('without a transcript a waiting followed session keeps its attach command', async () => {
  const { page } = await open({ s: blocked('permission prompt', { tracking: 'followed' }) })
  const text = conversation(page)
  assert.match(text, /No messages yet/)
  assert.match(text, /an approval|needs your approval/i)
  assert.ok(visibleText(page).includes(COMMAND), visibleText(page))
  button(page, 'Stop session')
})

test('the messages show when the transcript appears on a tick', async () => {
  let there = false
  const { h, page } = await open({ read: () => (there ? answer([U, A], 2) : missing()) })
  await tick(h, page)
  assert.match(conversation(page), /No messages yet/, 'gone while still missing')
  noError(page)
  there = true
  await tick(h, page)
  const text = conversation(page)
  assert.ok(text.includes(U.text) && text.includes(A.text), text)
  assert.ok(!/No messages yet/.test(text), text)
})

test('the messages show when the transcript appears with a state change', async () => {
  let there = false
  const { page, change } = await open({
    s: blocked('trust dialog', { status: 'waiting' }),
    read: () => (there ? answer([U, A], 2) : missing())
  })
  assert.match(conversation(page), /No messages yet/)
  there = true
  await change({ ...OWN, state: 'done', status: 'idle' })
  const text = conversation(page)
  assert.ok(text.includes(U.text) && text.includes(A.text), text)
  assert.ok(!/No messages yet|trust dialog/.test(text), text)
})

test('an older read answered with missing is a failed older read: the messages stay', async () => {
  const { page } = await open({
    read: q => (q.get('messages') === '10' ? answer([U, A], 2, { more: true, omitted: true }) : missing())
  })
  await click(button(page, 'Show older messages'))
  page.check()
  const text = conversation(page)
  assert.ok(text.includes(U.text) && text.includes(A.text), `the messages are gone: ${text}`)
  assert.ok(text.includes('The older messages could not be read'), text)
  assert.ok(!/No messages yet/.test(text), text)
})

// --- a read that failed ------------------------------------------------------------------------

/** One sentence on the screen, the raw text only in a closed <details> with a summary, one Retry. */
function failedRead(page) {
  const shown = visibleText(page)
  assert.ok(!shown.includes(DETAIL), `the raw error is on the screen: ${shown}`)
  const sentences = page.textNodes().filter(n => SENTENCE.test(n.text))
  assert.equal(sentences.length, 1, `expected one sentence about the failed read: ${shown}`)
  const folded = page.elements().filter(e => e.type === 'details' && page.text(e).includes(DETAIL))
  assert.equal(folded.length, 1, 'the raw error is not in a <details>')
  assert.ok(!folded[0].props.open, 'the <details> is open')
  assert.ok(folded[0].children.some(c => c.type === 'summary'), 'the <details> has no summary')
  assert.equal(findButtons(page, 'Retry').length, 1, 'no Retry button')
  return norm(sentences[0].text)
}

function noFailure(page) {
  assert.ok(!page.text().includes(DETAIL), 'the raw error stays')
  noError(page)
}

test('a failed first read: one sentence, the raw text folded away, Retry asks again and success replaces it', async () => {
  let fail = true
  const { h, page } = await open({
    s: { ...OWN, state: 'done', status: 'idle' },
    read: () => {
      if (fail) throw new Error(HTTP_ERROR)
      return answer([U, A], 2)
    }
  })
  failedRead(page)
  assert.ok(!/No messages yet|Nothing said yet/.test(visibleText(page)), 'an error is not an empty conversation')
  await click(button(page, 'Retry'))
  assert.equal(reads(h).length, 2)
  assert.ok(!reads(h)[1].has('after'))
  failedRead(page)
  fail = false
  await click(button(page, 'Retry'))
  assert.equal(reads(h).length, 3)
  assert.ok(conversation(page).includes(A.text))
  noFailure(page)
})

test('a failed read-along keeps the messages and has the same sentence, details and Retry', async () => {
  const first = await open({ read: () => { throw new Error(HTTP_ERROR) } })
  const sentence = failedRead(first.page)

  let fail = false
  const later = { line: 3, kind: 'assistant', text: 'The notes are written.' }
  const { h, page, change } = await open({
    read: q => {
      if (fail) throw new Error(HTTP_ERROR)
      return q.has('after') ? answer([later], 3) : answer([U, A], 2)
    }
  })
  fail = true
  await change({ ...OWN, state: 'done', status: 'idle' }) // no ticks from here on: only Retry asks again
  assert.equal(failedRead(page), sentence)
  assert.ok(conversation(page).includes(U.text) && conversation(page).includes(A.text), 'the messages are gone')
  const before = reads(h).length
  fail = false
  await click(button(page, 'Retry'))
  assert.equal(reads(h).length, before + 1)
  assert.equal(reads(h).at(-1).get('after'), '2')
  const text = conversation(page)
  assert.ok(text.includes(A.text) && text.includes(later.text), text)
  noFailure(page)
})

const loaders = page => page.elements().filter(e => e.type === 'Loader')
const MALFORMED = { status: 'ok' }

test('a malformed 200 while nothing is loaded is a read error with Retry, not a loader, also after Retry', async () => {
  let good = false
  const { h, page } = await open({
    s: { ...OWN, state: 'done', status: 'idle' },
    read: () => (good ? answer([U, A], 2) : MALFORMED)
  })
  for (const when of ['first read', 'after Retry']) {
    assert.equal(loaders(page).length, 0, `${when}: still loading`)
    assert.match(visibleText(page), SENTENCE, when)
    if (when === 'first read') await click(button(page, 'Retry'))
  }
  assert.equal(reads(h).length, 2)
  good = true
  await click(button(page, 'Retry'))
  assert.ok(conversation(page).includes(A.text))
  noError(page)
})

test('a malformed 200 from the mark changes nothing', async () => {
  const { h, page } = await open({ read: q => (q.has('after') ? MALFORMED : answer([U, A], 2)) })
  await tick(h, page)
  assert.equal(reads(h).length, 2)
  assert.ok(conversation(page).includes(A.text))
  noError(page)
})

test('the old error goes while Retry asks', async () => {
  const held = deferred()
  let asked = 0
  const { page } = await open({
    s: { ...OWN, state: 'done', status: 'idle' },
    read: () => {
      if (asked++) return held.promise
      throw new Error(HTTP_ERROR)
    }
  })
  await click(button(page, 'Retry'))
  page.check()
  noFailure(page)
  held.resolve(answer([U, A], 2))
  await settle()
  assert.ok(conversation(page).includes(A.text))
})

test('Retry while a read is out asks again after it', async () => {
  const held = deferred()
  let asked = 0
  const { h, page } = await open({
    read: () => {
      asked++
      if (asked === 1) throw new Error(HTTP_ERROR)
      return asked === 2 ? held.promise : answer([U, A], 2)
    }
  })
  await tick(h, page) // the read-along is out, the error of the first read still shows
  assert.equal(reads(h).length, 2)
  await click(button(page, 'Retry'))
  assert.equal(reads(h).length, 2, 'two questions at once')
  held.reject(new Error(HTTP_ERROR))
  await settle()
  assert.equal(reads(h).length, 3, 'the Retry was lost')
  assert.ok(conversation(page).includes(A.text))
  noFailure(page)
})

// --- a send of unknown outcome (k155) ------------------------------------------------------------

const box = page => inputs(page).find(i => inputName(page, i) === 'Message to this session')
const send = async (page, words) => {
  box(page).props.onChange({ target: { value: words } })
  await settle()
  await click(button(page, 'Send'))
  page.check()
}

for (const [name, data] of [
  ['with error and note', { status: 'unknown', error: 'the output ended', note: 'Do not send again blindly; read `result` first.' }],
  ['with the status alone', { status: 'unknown' }]
]) {
  test(`/send answering unknown ${name}: may have arrived, check before sending again, the words stay`, async () => {
    const { h, page } = await open({ read: () => answer([U], 1), post: () => data })
    await send(page, 'ship it')
    const text = visibleText(page)
    assert.match(text, /may have (arrived|been delivered)/i)
    assert.match(text, /check the conversation/i)
    assert.ok(!/\bnot sent\b|\bSent\./i.test(text), `claims an outcome: ${text}`)
    assert.equal(box(page).props.value, 'ship it')
    assert.notEqual(button(page, 'Send').props.disabled, true)
    assert.equal(h.restCalls.filter(c => c.path === '/send').length, 1, 'sent again by itself')
  })
}
