// Claude sessions: one page in Hermes Desktop and the Webapp with every Claude Code session on every
// registered host (card k106, docs/architecture.md 6.9; SDK at the pin: docs/hermes-interfaces.md 8f.6).
//
// Loaded uncompiled by Desktop's plugin loader: imports only '@hermes/plugin-sdk', 'react' and
// 'react/jsx-runtime', no JSX syntax, no colours of its own (the UI kit's tones and theme classes).
//
// Nothing runs until the page is open: `register` only adds the page and its sidebar entry. The
// mounted page opens `ctx.socket('/events')` (the backend pushes the whole overview once, then on
// every change, and repeats the latest one after 10 s without a frame) and asks `ctx.rest('/overview')`
// at once and then on a 15 s tick whenever no frame came in the last 30 s, because a socket is a no-op
// on an OAuth remote and can drop for good; a frame quiets it again. Unmounting lets go of the socket
// and every timer; the backend stops asking the hosts when nobody looks.
//
// A click on a session opens its conversation in the page (card k108): `ctx.rest('/transcript?…')` once,
// then only what came after the mark of the last good answer, every 5 s while the session works and at
// once when an overview frame shows it changed; one question at a time. Nothing is read without an open
// conversation; back and unmounting end every read and timer of it.
//
// Everything a session or a host reports (name, folder, state, waitingFor, errors, the transcript) is
// content, not markup: it is rendered as React text children only, never as HTML, Markdown, a link or an
// image.
import { Badge, Button, ROUTES_AREA, SIDEBAR_NAV_AREA, StatusDot } from '@hermes/plugin-sdk'
import { useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'claude_code_sessions'
const PATH = '/claude-sessions'
const POLL_MS = 15000 // the fallback's tick
const QUIET_MS = 30000 // no frame for longer than this: the socket is gone, the fallback asks
const AGE_TICK_MS = 30000 // the ages move on between frames, which come only on a change
const READ_MS = 5000 // an open conversation of a working session is read on this often

function isOverview(data) {
  return (
    data !== null &&
    typeof data === 'object' &&
    !Array.isArray(data) &&
    Array.isArray(data.hosts) &&
    data.hosts.every(h => h !== null && typeof h === 'object' && typeof h.host === 'string' && Array.isArray(h.sessions))
  )
}

function text(value) {
  return value === null || value === undefined ? '' : String(value)
}

function errorText(err) {
  return text(err && typeof err === 'object' && 'message' in err ? err.message : err) || 'request failed'
}

/** Seconds as a number with the unit of their largest part: "45 s", "2 min", "1 h", "3 d". */
function age(seconds) {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min`
  if (s < 86400) return `${Math.floor(s / 3600)} h`
  return `${Math.floor(s / 86400)} d`
}

const TRACKING = {
  own: { label: 'own', variant: 'default' },
  followed: { label: 'followed', variant: 'outline' },
  foreign: { label: 'foreign', variant: 'muted' }
}

function tone(session) {
  switch (session.state) {
    case 'blocked':
      return 'warn'
    case 'failed':
      return 'bad'
    case 'working':
      return 'good'
    case 'done':
    case 'stopped':
      return 'muted'
    default:
      return session.status === 'busy' ? 'good' : 'muted'
  }
}

function SessionRow({ session, since, onOpen }) {
  const tracking = TRACKING[session.tracking] ?? { label: text(session.tracking) || 'foreign', variant: 'muted' }
  const state = [session.state, session.status].filter(Boolean).map(text).join(' · ')
  return jsxs('li', {
    className: 'flex min-w-0 cursor-pointer flex-col gap-1 py-2',
    role: 'button',
    tabIndex: 0,
    title: 'Open the conversation',
    onClick: () => onOpen(session),
    onKeyDown: event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        onOpen(session)
      }
    },
    children: [
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap items-center gap-2',
        children: [
          jsx(StatusDot, { tone: tone(session) }),
          jsx('span', { className: 'min-w-0 break-all text-sm font-medium', children: text(session.name || session.id) }),
          jsx('span', { className: 'font-mono text-xs text-muted-foreground', children: text(session.id) }),
          jsx(Badge, { variant: tracking.variant, children: tracking.label }),
          session.waitingFor ? jsx(Badge, { variant: 'warn', children: `waiting for ${text(session.waitingFor)}` }) : null
        ]
      }),
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground',
        children: [
          jsx('span', { className: 'min-w-0 break-all font-mono', children: text(session.folder) }),
          session.entry ? jsx('span', { children: `entry ${text(session.entry)}` }) : null,
          state ? jsx('span', { children: state }) : null,
          typeof session.ageS === 'number' ? jsx('span', { children: age(session.ageS + since) }) : null
        ]
      })
    ]
  })
}

function HostGroup({ row, generatedAt, since, onOpen }) {
  const sessions = row.sessions.filter(s => s !== null && typeof s === 'object')
  const reachable = row.reachable !== false
  const lastGood =
    typeof row.lastGoodAt === 'number' && typeof generatedAt === 'number'
      ? `last answer ${age((generatedAt - row.lastGoodAt) / 1000 + since)} ago`
      : 'no answer yet'
  return jsxs('section', {
    className: 'flex flex-col gap-1',
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx(StatusDot, { tone: reachable ? 'good' : 'bad' }),
          jsx('h2', { className: 'text-sm font-semibold', children: text(row.host) }),
          reachable
            ? jsx('span', {
                className: 'text-xs text-muted-foreground',
                children: sessions.length === 1 ? '1 session' : `${sessions.length} sessions`
              })
            : jsx(Badge, { variant: 'destructive', children: 'unreachable' })
        ]
      }),
      reachable
        ? null
        : jsxs('div', {
            className: 'flex flex-col gap-0.5 text-xs',
            children: [
              jsx('span', { className: 'whitespace-pre-wrap break-words text-destructive', children: text(row.error) }),
              jsx('span', { className: 'text-muted-foreground', children: lastGood })
            ]
          }),
      reachable && sessions.length === 0
        ? jsx('div', { className: 'text-xs text-muted-foreground', children: 'No sessions.' })
        : null,
      sessions.length
        ? jsx('ul', {
            className: 'flex flex-col divide-y divide-border/50',
            children: sessions.map((s, i) => jsx(SessionRow, { session: s, since, onOpen }, `${text(s.id)}:${i}`))
          })
        : null
    ]
  })
}

/** The session `id` of host `host` in an overview, or null. */
function findSession(data, host, id) {
  const row = data ? data.hosts.find(h => h.host === host) : null
  return (row && row.sessions.find(s => s !== null && typeof s === 'object' && s.id === id)) || null
}

/** What a frame shows of a session, without its age (which moves on in every frame). */
function signature(session) {
  if (!session) return ''
  const { ageS: _age, ...shown } = session
  return JSON.stringify(shown)
}

function isWorking(session) {
  // An interactive session has no state; busy is its working.
  return !!session && (session.state === 'working' || (!session.state && session.status === 'busy'))
}

function isEntry(e) {
  return (
    e !== null &&
    typeof e === 'object' &&
    Number.isInteger(e.line) &&
    (((e.kind === 'user' || e.kind === 'assistant') && typeof e.text === 'string') ||
      (e.kind === 'tool' && typeof e.name === 'string'))
  )
}

function isTranscript(data) {
  return (
    data !== null &&
    typeof data === 'object' &&
    !Array.isArray(data) &&
    Array.isArray(data.entries) &&
    Number.isInteger(data.mark) &&
    data.mark >= 0 &&
    data.entries.every(isEntry)
  )
}

const SPEAKER = { user: 'User', assistant: 'Claude' }

function Entry({ entry }) {
  if (entry.kind === 'tool') {
    return jsxs('li', {
      className: 'flex min-w-0 items-baseline gap-2 text-xs text-muted-foreground',
      children: [
        jsx('span', { children: 'Tool' }),
        jsx('span', { className: 'min-w-0 break-all font-mono', children: text(entry.name) })
      ]
    })
  }
  return jsxs('li', {
    className: 'flex min-w-0 flex-col gap-0.5',
    children: [
      jsx('span', { className: 'text-xs font-semibold text-muted-foreground', children: SPEAKER[entry.kind] }),
      jsx('div', { className: 'whitespace-pre-wrap break-words text-sm', children: text(entry.text) })
    ]
  })
}

/** The conversation of one session, read from its transcript and read on while it changes. */
function Conversation({ ctx, host, id, session }) {
  const [view, setView] = useState({ entries: [], error: null, loaded: false })
  const reader = useRef(null)
  const sig = signature(session)
  const seen = useRef(sig)
  const working = isWorking(session)

  useEffect(() => {
    const r = { gone: false, mark: null, pending: false, again: false }
    const ask = () => {
      if (r.gone || r.pending) return
      r.pending = true
      const from = r.mark
      const after = from === null ? '' : `&after=${from}`
      ctx
        .rest(`/transcript?host=${encodeURIComponent(host)}&session=${encodeURIComponent(id)}${after}`)
        .then(
          data => {
            if (r.gone || !isTranscript(data)) return // a malformed answer changes nothing
            r.mark = data.mark
            const fresh = from === null || data.reset === true
            setView(v => ({ entries: fresh ? data.entries : [...v.entries, ...data.entries], error: null, loaded: true }))
          },
          err => {
            if (!r.gone) setView(v => ({ ...v, error: errorText(err) }))
          }
        )
        .finally(() => {
          r.pending = false
          if (r.again && !r.gone) {
            r.again = false
            ask()
          }
        })
    }
    r.tick = ask
    // A change that comes while a question is out is asked after it: the answer may predate the change.
    r.change = () => {
      if (r.pending) r.again = true
      else ask()
    }
    reader.current = r
    ask()
    return () => {
      r.gone = true
      reader.current = null
    }
  }, [ctx, host, id])

  useEffect(() => {
    if (seen.current === sig) return
    seen.current = sig
    if (reader.current) reader.current.change()
  }, [sig])

  useEffect(() => {
    if (!working) return undefined
    return ctx.setInterval(() => {
      if (reader.current) reader.current.tick()
    }, READ_MS)
  }, [ctx, host, id, working])

  const { entries, error, loaded } = view
  return jsxs('div', {
    className: 'flex min-w-0 flex-col gap-3',
    children: [
      error ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: error }) : null,
      !loaded && !error ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Reading the transcript…' }) : null,
      loaded && entries.length === 0
        ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Nothing said yet.' })
        : null,
      entries.length
        ? jsx('ol', {
            className: 'flex flex-col gap-3',
            children: entries.map((e, i) => jsx(Entry, { entry: e }, `${e.line}:${i}`))
          })
        : null
    ]
  })
}

function ConversationPage({ ctx, open, session, onBack }) {
  const shown = session || open
  const state = session ? [session.state, session.status].filter(Boolean).map(text).join(' · ') : 'no longer listed'
  return jsxs('div', {
    className: 'flex h-full min-h-0 flex-col gap-4 overflow-auto p-4',
    children: [
      jsx('div', {
        children: jsx(Button, { variant: 'ghost', size: 'xs', onClick: onBack, children: 'Back to all sessions' })
      }),
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap items-center gap-2',
        children: [
          jsx(StatusDot, { tone: session ? tone(session) : 'muted' }),
          jsx('h1', { className: 'min-w-0 break-all text-base font-semibold', children: text(shown.name || shown.id) }),
          jsx('span', { className: 'font-mono text-xs text-muted-foreground', children: text(open.id) }),
          jsx('span', { className: 'text-xs text-muted-foreground', children: `on ${text(open.host)}` }),
          state ? jsx('span', { className: 'text-xs text-muted-foreground', children: state }) : null
        ]
      }),
      jsx(Conversation, { ctx, host: open.host, id: open.id, session }, `${open.host}\n${open.id}`)
    ]
  })
}

function OverviewPage({ ctx }) {
  const [view, setView] = useState({ data: null, error: null, at: 0 })
  const [, setTick] = useState(0)
  const [open, setOpen] = useState(null) // { host, id, name } of the conversation shown, or null

  useEffect(() => {
    let gone = false
    let frames = 0 // valid frames so far
    let lastFrame = 0 // Date.now() of the last valid frame
    const take = data => {
      if (gone || !isOverview(data)) return false
      setView({ data, error: null, at: Date.now() })
      return true
    }
    const poll = () => {
      if (frames && Date.now() - lastFrame <= QUIET_MS) return // the socket carries the page
      const seen = frames
      ctx.rest('/overview').then(
        data => {
          if (frames === seen) take(data) // a frame since is newer
        },
        err => {
          if (!gone && frames === seen) setView(v => ({ ...v, error: errorText(err) }))
        }
      )
    }
    const stopPolling = ctx.setInterval(poll, POLL_MS)
    const closeSocket = ctx.socket('/events', data => {
      if (take(data)) {
        frames += 1
        lastFrame = Date.now()
      }
    })
    const stopTick = ctx.setInterval(() => setTick(n => n + 1), AGE_TICK_MS)
    poll()
    return () => {
      gone = true
      closeSocket()
      stopPolling()
      stopTick()
    }
  }, [ctx])

  const { data, error } = view
  if (open) {
    return jsx(ConversationPage, { ctx, open, session: findSession(data, open.host, open.id), onBack: () => setOpen(null) })
  }
  const since = data ? Math.max(0, Math.floor((Date.now() - view.at) / 1000)) : 0
  return jsxs('div', {
    className: 'flex h-full min-h-0 flex-col gap-4 overflow-auto p-4',
    children: [
      jsx('h1', { className: 'text-base font-semibold', children: 'Claude sessions' }),
      error ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: error }) : null,
      !data && !error ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Asking the hosts…' }) : null,
      data && data.hosts.length === 0
        ? jsx('div', {
            className: 'text-sm text-muted-foreground',
            children: 'No hosts registered yet; add one with claude_hosts add.'
          })
        : null,
      data
        ? data.hosts.map((row, i) =>
            jsx(
              HostGroup,
              {
                row,
                generatedAt: data.generatedAt,
                since,
                onOpen: s => setOpen({ host: text(row.host), id: text(s.id), name: s.name ? text(s.name) : null })
              },
              `${row.host}:${i}`
            )
          )
        : null
    ]
  })
}

export default {
  id: ID,
  register(ctx) {
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(OverviewPage, { ctx }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'Claude sessions', codicon: 'server-process' } }
    ])
  }
}
