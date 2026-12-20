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
// Everything a session or a host reports (name, folder, state, waitingFor, errors) is content, not
// markup: it is rendered as React text children only, never as HTML, Markdown, a link or an image.
import { Badge, ROUTES_AREA, SIDEBAR_NAV_AREA, StatusDot } from '@hermes/plugin-sdk'
import { useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'claude_code_sessions'
const PATH = '/claude-sessions'
const POLL_MS = 15000 // the fallback's tick
const QUIET_MS = 30000 // no frame for longer than this: the socket is gone, the fallback asks
const AGE_TICK_MS = 30000 // the ages move on between frames, which come only on a change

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

function SessionRow({ session, since }) {
  const tracking = TRACKING[session.tracking] ?? { label: text(session.tracking) || 'foreign', variant: 'muted' }
  const state = [session.state, session.status].filter(Boolean).map(text).join(' · ')
  return jsxs('li', {
    className: 'flex min-w-0 flex-col gap-1 py-2',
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

function HostGroup({ row, generatedAt, since }) {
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
            children: sessions.map((s, i) => jsx(SessionRow, { session: s, since }, `${text(s.id)}:${i}`))
          })
        : null
    ]
  })
}

function OverviewPage({ ctx }) {
  const [view, setView] = useState({ data: null, error: null, at: 0 })
  const [, setTick] = useState(0)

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
      data ? data.hosts.map((row, i) => jsx(HostGroup, { row, generatedAt: data.generatedAt, since }, `${row.host}:${i}`)) : null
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
